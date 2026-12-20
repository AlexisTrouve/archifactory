"""The tools an agent gets on one model: read by zones, ask for chain candidates, propose through the journal.

WHAT : `AgentTools(model, source_root)` holds a journal Session on the model and answers `call(name, arguments)`
       with a JSON-able dict, or raises ToolError (French message, shown to the agent as is). `SPECS` lists every
       tool with its description and input schema (what `tools/list` announces). Transport-free: the MCP server
       (archifactory/mcp/__main__.py) only wires these to stdio.
WHY  : the agent sees the architecture ONLY through these tools. They must never hand it the whole model (a 20 MB
       extraction would drown its context): every read is a zone (a block, an element, a district, a chain, a
       search, a few lines of code) and every list is paginated and capped; a final guard (`fit`) trims a list
       until the text fits MAX_CHARS. Every write is a journal op with `author: agent`: the journal makes it a
       proposal (archifactory/ops.py) — there is no tool to validate, accept or reject, and an argument the schema
       does not declare (a `status`) is refused, not ignored.
HOW  : arguments are checked against the tool's input schema (jsonschema, additionalProperties false); `limit`s
       above their cap are clamped and the answer says the limit it used. Before each call the session catches up
       with the journal (`sync`): the human may be editing the same model in the viewer meanwhile.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from jsonschema import Draft202012Validator

from archifactory import chains_explore as CE
from archifactory import ops as O
from archifactory.journal import Refused, Session

MAX_CHARS = 24000             # one answer, serialised: a few thousand tokens, never a model
LIST_CAP = 50                 # items of one paginated list
CANDIDATE_CAP = 50
CODE_BEFORE_CAP, CODE_AFTER_CAP = 40, 80
CODE_CACHE = 64               # files kept in memory by read_code


class ToolError(Exception):
    """A call the tool refuses; the message is for the agent."""


# ---------- schemas ----------

def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


STR = {"type": "string", "minLength": 1}
INT = {"type": "integer"}
PAGE = {"offset": {"type": "integer", "minimum": 0, "description": "Premier élément de la page (0 par défaut)."},
        "limit": {"type": "integer", "minimum": 1, "description": f"Taille de la page (plafonnée à {LIST_CAP})."}}
IDS = {"type": "array", "items": STR, "minItems": 1}

SPECS: list[dict] = [
    {"name": "overview", "description": "Vue d'ensemble bornée du modèle : source, comptes, quartiers, chaînes, propositions en attente, "
     "et les premiers blocs (ids). Ne contient jamais le modèle entier : lire ensuite par zone (read_block, read_element, search).",
     "inputSchema": _obj({})},
    {"name": "search", "description": "Recherche par nom ou id (sous-chaîne, insensible à la casse) dans les unités (blocs, classes, "
     "fonctions, membres), cargaisons (topic/view/packet/call/include), gares et trains. Nom exact d'abord, puis préfixe, puis contenu.",
     "inputSchema": _obj({"query": STR, "kinds": {"type": "array", "items": {"enum": list(CE.KINDS)}, "minItems": 1}, **PAGE}, ["query"])},
    {"name": "read_block", "description": "Un bloc (module) : en-tête, quartier, comptes, puis une page de ses classes/fonctions "
     "(part=classes), de ses gares (part=ports) ou des trains qui le touchent (part=flows).",
     "inputSchema": _obj({"block": STR, "part": {"enum": ["classes", "ports", "flows"]}, **PAGE}, ["block"])},
    {"name": "read_element", "description": "Un élément extrait par id (classe, membre, fonction, bloc, cargaison, gare, train) : son "
     "code (fichier:ligne), l'ancre qu'une étape prendrait, et ses voisins paginés (membres, gares dont il est le site, relations, trains).",
     "inputSchema": _obj({"id": STR, **PAGE}, ["id"])},
    {"name": "read_district", "description": "Un quartier : nom, statut, auteur, blocs membres.", "inputSchema": _obj({"id": STR}, ["id"])},
    {"name": "read_chain", "description": "Une chaîne de responsabilité : statut, provenance, étapes ordonnées avec leurs ancres "
     "(élément, fichier:ligne, symbole, ok/broken) ; une étape encore proposée porte proposedBy.",
     "inputSchema": _obj({"id": STR}, ["id"])},
    {"name": "read_code", "description": "Quelques lignes du code source au commit du modèle (fichier relatif au dépôt). "
     f"before ≤ {CODE_BEFORE_CAP}, after ≤ {CODE_AFTER_CAP}. Disponible si le serveur a été lancé avec --source-root.",
     "inputSchema": _obj({"file": STR, "line": {"type": "integer", "minimum": 1},
                          "before": {"type": "integer", "minimum": 0}, "after": {"type": "integer", "minimum": 0}}, ["file", "line"])},
    {"name": "chain_candidates", "description": "Candidats d'une chaîne : parcours borné du graphe extrait (trains, gares, sites de gares, "
     "appels, possession, appartenance) depuis un ou plusieurs éléments de départ, dans les deux sens ou un seul "
     "(downstream = le sens des données). Classés par distance puis type de lien ; chacun avec son ancre fichier:ligne+symbole, "
     f"l'élément d'où on l'atteint et le chemin. Bornes : max_distance ≤ {CE.LIMITS['max_distance']}, limit ≤ {CANDIDATE_CAP}, "
     f"fanout ≤ {CE.LIMITS['fanout']} voisins développés par élément (coupes signalées).",
     "inputSchema": _obj({"start": IDS, "max_distance": INT, "limit": {"type": "integer", "minimum": 1}, "fanout": INT,
                          "direction": {"enum": list(CE.DIRECTIONS)}, "kinds": {"type": "array", "items": {"enum": list(CE.KINDS)}, "minItems": 1}},
                         ["start"])},
    {"name": "create_chain", "description": "Propose une nouvelle chaîne de responsabilité (statut proposed, auteur agent). Renvoie son id.",
     "inputSchema": _obj({"name": STR, "summary": {"type": "string"}}, ["name"])},
    {"name": "add_chain_step", "description": f"Ajoute une étape à une chaîne : un titre (le poste, en mots du métier) et 1 à "
     f"{O.MAX_STEP_ANCHORS} éléments extraits (ids) sur lesquels elle s'ancre — l'ancre fichier:ligne+symbole est prise de "
     "l'élément. index = position (fin par défaut). L'étape reste « proposée » jusqu'à la revue humaine.",
     "inputSchema": _obj({"chain": STR, "elements": {**IDS, "maxItems": O.MAX_STEP_ANCHORS}, "title": STR,
                          "text": {"type": "string"}, "index": {"type": "integer", "minimum": 0}}, ["chain", "elements", "title"])},
    {"name": "move_chain_step", "description": "Déplace une étape d'une chaîne à la position index (0 = première).",
     "inputSchema": _obj({"chain": STR, "step": STR, "index": {"type": "integer", "minimum": 0}}, ["chain", "step", "index"])},
    {"name": "remove_chain_step", "description": "Retire une étape que l'agent a proposée (jamais une étape posée par l'humain).",
     "inputSchema": _obj({"chain": STR, "step": STR}, ["chain", "step"])},
    {"name": "propose_decision", "description": "Propose une décision d'architecture (statut proposed) : kind note (title requis), "
     "rename (to = nouveau nom), move (about = une classe, to = bloc cible), cut (about = trains, gares ou cargaisons à supprimer). "
     "Ne touche jamais le code.",
     "inputSchema": _obj({"kind": {"enum": list(O.DECISION_KINDS)}, "about": IDS, "to": STR, "title": STR,
                          "text": {"type": "string"}}, ["kind", "about"])},
    {"name": "propose_district", "description": "Propose un quartier (statut proposed) regroupant des blocs (ids module:…).",
     "inputSchema": _obj({"name": STR, "members": {"type": "array", "items": STR}, "summary": {"type": "string"}}, ["name", "members"])},
]
SPEC_BY_NAME = {s["name"]: s for s in SPECS}
_validators = {s["name"]: Draft202012Validator(s["inputSchema"]) for s in SPECS}


# ---------- bounds ----------

def _size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False))


def fit(result: dict, key: str) -> dict:
    """Trim result[key] (a list) from its tail until the serialised answer fits MAX_CHARS; say how many went."""
    items = result.get(key)
    if _size(result) <= MAX_CHARS or not isinstance(items, list):
        return result
    lo, hi = 0, len(items)                 # largest prefix that fits (binary search: answers stay fast)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _size({**result, key: items[:mid], "truncated_for_size": len(items) - mid}) <= MAX_CHARS:
            lo = mid
        else:
            hi = mid - 1
    return {**result, key: items[:lo], "truncated_for_size": len(items) - lo}


def _page(items: list, offset: int, limit: int) -> dict:
    out = {"total": len(items), "offset": offset, "limit": limit, "items": items[offset:offset + limit]}
    if offset + limit < len(items):
        out["next_offset"] = offset + limit
    return out


def _at(origin: dict | None) -> str | None:
    return f"{origin['file']}:{origin['line']}" if origin else None


# ---------- the tools ----------

class AgentTools:
    def __init__(self, model: str | Path, source_root: str | Path | None = None):
        # no source_root for the session: anchors are re-checked against the code by the viewer and reextract; the
        # agent's session only needs the extracted layer (a re-check per call would read the checkout each time)
        self.session = Session(model, None)
        self.source_root = Path(source_root) if source_root else None
        self._code: dict[str, list[str] | None] = {}

    # ----- plumbing -----
    def call(self, name: str, arguments: dict | None) -> dict:
        spec = SPEC_BY_NAME.get(name)
        if spec is None:
            raise ToolError(f"outil inconnu : {name} (outils : {', '.join(SPEC_BY_NAME)}). "
                            "Valider, accepter ou rejeter est un acte humain, fait sur la carte.")
        args = arguments or {}
        errors = sorted(_validators[name].iter_errors(args), key=lambda e: list(e.absolute_path))
        if errors:
            raise ToolError("arguments invalides : " + " ; ".join(
                f"{'/'.join(map(str, e.absolute_path)) or name}: {e.message}" for e in errors[:5]))
        self.session.sync()
        try:
            result = getattr(self, "_" + name)(**args)
        except (Refused, O.OpError, ValueError) as exc:
            raise ToolError(str(exc)) from None
        if _size(result) > MAX_CHARS:
            raise ToolError(f"réponse trop grande (> {MAX_CHARS} caractères) : réduisez limit")
        return result

    @property
    def doc(self) -> dict:
        return self.session.doc

    @property
    def index(self) -> dict:
        return self.session.index

    def _get(self, eid: str) -> dict:
        obj = self.index.get(eid)
        if obj is None:
            raise ToolError(f"élément introuvable dans l'extraction : {eid} (chercher son id avec search)")
        return obj

    def _write(self, ops: list[dict]) -> list[dict]:
        return self.session.apply(ops, "agent")

    def _chain_out(self, cid: str) -> dict:
        c = next((x for x in self.doc["chains"] if x["id"] == cid), None)
        if c is None:
            raise ToolError(f"chaîne inconnue : {cid}")
        steps = c["steps"][:60]
        return {"id": c["id"], "name": c["name"], "summary": c.get("summary"), "status": c["status"],
                "provenance": c["provenance"], "steps_total": len(c["steps"]),
                "steps": [{"id": s["id"], "title": s["title"], "text": s.get("text"), "proposedBy": s.get("proposedBy"),
                           "anchors": [{"element": a["element"], "code": a["code"], "status": a["status"],
                                        **({"reason": a["reason"]} if a.get("reason") else {})} for a in s["anchors"]]}
                          for s in steps]}

    def _unit_row(self, u: dict) -> dict:
        return {"id": u["id"], "kind": u["kind"], "name": u["name"], "at": _at(u.get("origin"))}

    # ----- reads -----
    def _overview(self) -> dict:
        ex, ds = self.doc["extracted"], self.doc["designed"]
        units = ex["units"]
        modules = sorted(u["id"] for u in units if u["kind"] == "module")
        pending_steps = sum(1 for c in self.doc["chains"] for s in c["steps"] if s.get("proposedBy"))
        count = {k: sum(1 for u in units if u["kind"] == k) for k in ("module", "class", "function", "member")}
        return fit({"model": self.session.model_path.name, "source": {k: ex["source"].get(k) for k in ("repository", "commit")},
                    "counts": {"units": len(units), **{k + ("es" if k == "class" else "s"): v for k, v in count.items()}, "carriers": len(ex["carriers"]),
                               "ports": len(ex["ports"]), "flows": len(ex["flows"]), "relations": len(ex["relations"])},
                    "districts": [{"id": d["id"], "name": d["name"], "status": d["status"], "author": d["author"],
                                   "blocks": len(d["members"])} for d in ds["districts"][:60]],
                    "chains": [{"id": c["id"], "name": c["name"], "status": c["status"], "steps": len(c["steps"])}
                               for c in self.doc["chains"][:60]],
                    "pending": {"chains": sum(1 for c in self.doc["chains"] if c["status"] == "proposed"),
                                "steps": pending_steps,
                                "decisions": sum(1 for d in ds["decisions"] if d["status"] == "proposed"),
                                "districts": sum(1 for d in ds["districts"] if d["status"] == "proposed")},
                    "blocks_total": len(modules), "blocks": modules[:120]}, "blocks")

    def _search(self, query: str, kinds: list[str] | None = None, offset: int = 0, limit: int = 20) -> dict:
        q, limit = query.lower(), min(limit, LIST_CAP)
        ex = self.doc["extracted"]
        rows = []
        for coll in ("units", "carriers", "ports", "flows"):
            for o in ex[coll]:
                kind = CE.element_kind(o["id"])
                if kinds and kind not in kinds:
                    continue
                name = (o.get("name") or O.element_title(self.index, o["id"])).lower()
                if name == q:
                    score = 0
                elif name.startswith(q):
                    score = 1
                elif q in name:
                    score = 2
                elif q in o["id"].lower():
                    score = 3
                else:
                    continue
                rows.append((score, len(o["id"]), o["id"]))
        rows.sort()
        out = []
        for _, _, eid in rows[offset:offset + limit]:
            obj = self.index[eid]
            origin = obj.get("origin") or (obj["sites"][0]["origin"] if obj.get("sites") else None) \
                or (obj["evidence"][0] if obj.get("evidence") else None)
            out.append({"id": eid, "kind": obj.get("kind") if CE.element_kind(eid) in ("module", "class", "function", "member")
                        else CE.element_kind(eid), "name": O.element_title(self.index, eid),
                        "block": CE.block_of(self.index, eid), "at": _at(origin)})
        res = {"query": query, "total": len(rows), "offset": offset, "limit": limit, "results": out}
        if offset + limit < len(rows):
            res["next_offset"] = offset + limit
        return fit(res, "results")

    def _read_block(self, block: str, part: str = "classes", offset: int = 0, limit: int = 30) -> dict:
        m = self._get(block)
        if m.get("kind") != "module":
            raise ToolError(f"{block} n'est pas un bloc (module:…)")
        ex, limit = self.doc["extracted"], min(limit, LIST_CAP)
        inside = sorted((u for u in ex["units"] if u.get("parent") == block), key=lambda u: (u["name"], u["id"]))
        ports = sorted((p for p in ex["ports"] if p["unit"] == block), key=lambda p: p["id"])
        port_ids = {p["id"] for p in ports}
        flows = sorted((f for f in ex["flows"] if f["from"] in port_ids or f["to"] in port_ids), key=lambda f: f["id"])
        district = next((d["id"] for d in self.doc["designed"]["districts"] if block in d["members"]), None)
        members = {}
        for u in ex["units"]:
            if u["kind"] == "member":
                members[u["parent"]] = members.get(u["parent"], 0) + 1
        if part == "classes":
            items = [{**self._unit_row(u), "members": members.get(u["id"], 0),
                      **({"attachment": u["attachment"]} if u.get("attachment") else {})} for u in inside]
        elif part == "ports":
            items = [{"id": p["id"], "kind": p["kind"], "direction": p["direction"], "carrier": p["carrier"],
                      "sites": len(p["sites"]), "first_site": f"{_at(p['sites'][0]['origin'])} {p['sites'][0]['unit']}" if p["sites"] else None}
                     for p in ports]
        else:
            items = [{"id": f["id"], "kind": f["kind"], "carrier": f["carrier"], "from": self.index[f["from"]]["unit"],
                      "to": self.index[f["to"]]["unit"]} for f in flows]
        head = {"block": {"id": m["id"], "name": m["name"], "doc": m.get("doc"), "at": _at(m.get("origin")),
                          "metrics": m.get("metrics")},
                "district": district, "counts": {"classes": len(inside), "ports": len(ports), "flows": len(flows)}, "part": part}
        return fit({**head, **_page(items, offset, limit)}, "items")

    def _read_element(self, id: str, offset: int = 0, limit: int = 30) -> dict:  # noqa: A002 (the schema's name)
        obj, limit = self._get(id), min(limit, LIST_CAP)
        ex = self.doc["extracted"]
        kind = CE.element_kind(id)
        out: dict = {"element": {k: v for k, v in obj.items() if k not in ("sites", "evidence")},
                     "kind": obj.get("kind") if kind in ("module", "class", "function", "member") else kind,
                     "block": CE.block_of(self.index, id), "anchor": O.anchor_for(self.index, id)["code"]}
        if kind == "module":
            out["hint"] = "un bloc se lit page par page avec read_block"

        def page(name: str, items: list) -> None:
            p = _page(items, offset, limit)
            out[name], out[name + "_total"] = p["items"], p["total"]

        if kind in ("class", "function", "member", "module"):
            if kind == "class":
                page("members", [self._unit_row(u) for u in sorted(ex["units"], key=lambda u: u["id"]) if u.get("parent") == id])
            page("ports", [{"id": p["id"], "direction": p["direction"], "carrier": p["carrier"],
                            "at": _at(next(s["origin"] for s in p["sites"] if s["unit"] == id))}
                           for p in sorted(ex["ports"], key=lambda p: p["id"]) if any(s["unit"] == id for s in p["sites"])])
            page("relations", [{"id": r["id"], "kind": r["kind"], "from": r["from"], "to": r["to"], "at": _at(r.get("origin"))}
                               for r in sorted(ex["relations"], key=lambda r: r["id"]) if id in (r["from"], r["to"])])
        elif kind == "port":
            page("sites", [{"unit": s["unit"], "at": _at(s["origin"])} for s in obj["sites"]])
            page("flows", [f["id"] for f in sorted(ex["flows"], key=lambda f: f["id"]) if id in (f["from"], f["to"])])
        elif kind == "carrier":
            page("ports", [p["id"] for p in sorted(ex["ports"], key=lambda p: p["id"]) if p["carrier"] == id])
            page("flows", [f["id"] for f in sorted(ex["flows"], key=lambda f: f["id"]) if f["carrier"] == id])
        elif kind == "flow":
            page("evidence", [_at(e) for e in obj["evidence"]])
        return fit(out, next((k for k in ("members", "ports", "relations", "sites", "flows", "evidence") if k in out), "x"))

    def _read_district(self, id: str) -> dict:  # noqa: A002
        d = next((x for x in self.doc["designed"]["districts"] if x["id"] == id), None)
        if d is None:
            raise ToolError(f"quartier inconnu : {id}")
        return fit({**{k: d.get(k) for k in ("id", "name", "summary", "status", "author")},
                    "members_total": len(d["members"]), "members": d["members"][:100]}, "members")

    def _read_chain(self, id: str) -> dict:  # noqa: A002
        return fit(self._chain_out(id), "steps")

    def _read_code(self, file: str, line: int, before: int = 10, after: int = 30) -> dict:
        if self.source_root is None:
            raise ToolError("pas de dépôt : relancer le serveur avec --source-root CHECKOUT pour lire le code")
        if file.startswith(("/", "\\")) or ".." in Path(file).parts or ":" in file:
            raise ToolError(f"chemin relatif au dépôt attendu : {file}")
        commit = self.doc["extracted"]["source"]["commit"]
        if file not in self._code:
            if len(self._code) >= CODE_CACHE:
                self._code.pop(next(iter(self._code)))
            # stdin=DEVNULL: the server's stdin is the MCP pipe, read by another thread; on Windows a child that
            # inherits a pipe under a pending synchronous read blocks at start-up (the call never returns)
            r = subprocess.run(["git", "-C", str(self.source_root), "-c", "core.quotepath=off", "show", f"{commit}:{file}"],
                               stdin=subprocess.DEVNULL, capture_output=True, check=False)
            self._code[file] = r.stdout.decode("utf-8", "replace").splitlines() if r.returncode == 0 else None
        text = self._code[file]
        if text is None:
            raise ToolError(f"{file} introuvable au commit {commit[:10]} dans {self.source_root.name}")
        lo = max(1, line - min(before, CODE_BEFORE_CAP))
        hi = min(len(text), line + min(after, CODE_AFTER_CAP))
        return {"file": file, "commit": commit, "total_lines": len(text),
                "lines": [{"n": n, "text": text[n - 1]} for n in range(lo, hi + 1)]}

    def _chain_candidates(self, start: list[str], max_distance: int = 4, limit: int = 25, fanout: int = 40,
                          direction: str = "both", kinds: list[str] | None = None) -> dict:
        res = CE.candidates(self.doc["extracted"], start, max_distance=max_distance, limit=min(limit, CANDIDATE_CAP),
                            fanout=fanout, direction=direction, kinds=kinds)
        return fit(res, "candidates")

    # ----- writes: journal ops with author agent (ops.py makes them proposals) -----
    def _create_chain(self, name: str, summary: str | None = None) -> dict:
        op = {"op": "chain.create", "name": name, **({"summary": summary} if summary else {})}
        entry = self._write([op])[0]
        return {"chain": self._chain_out(entry["args"]["id"])}

    def _add_chain_step(self, chain: str, elements: list[str], title: str, text: str | None = None,
                        index: int | None = None) -> dict:
        op = {"op": "chain.step.add", "chain": chain, "elements": elements, "title": title}
        if text:
            op["text"] = text
        if index is not None:
            op["index"] = index
        entry = self._write([op])[0]
        out = self._chain_out(chain)
        step = next(s for s in out["steps"] if s["id"] == entry["args"]["step"]["id"])
        return {"step": step, "chain": {k: out[k] for k in ("id", "status", "steps_total")},
                "order": [s["id"] for s in out["steps"]]}

    def _move_chain_step(self, chain: str, step: str, index: int) -> dict:
        self._write([{"op": "chain.step.move", "chain": chain, "step": step, "index": index}])
        return {"chain": self._chain_out(chain)}

    def _remove_chain_step(self, chain: str, step: str) -> dict:
        self._write([{"op": "chain.step.remove", "chain": chain, "step": step}])
        return {"chain": self._chain_out(chain)}

    def _propose_decision(self, kind: str, about: list[str], to: str | None = None, title: str | None = None,
                          text: str | None = None) -> dict:
        d = {"kind": kind, "about": about, **{k: v for k, v in (("to", to), ("title", title), ("text", text)) if v}}
        entry = self._write([{"op": "decision.add", "decision": d}])[0]
        did = entry["args"]["decision"]["id"]
        return {"decision": next(x for x in self.doc["designed"]["decisions"] if x["id"] == did)}

    def _propose_district(self, name: str, members: list[str], summary: str | None = None) -> dict:
        op = {"op": "district.create", "name": name, "members": members, **({"summary": summary} if summary else {})}
        entry = self._write([op])[0]
        return {"district": next(x for x in self.doc["designed"]["districts"] if x["id"] == entry["args"]["id"])}
