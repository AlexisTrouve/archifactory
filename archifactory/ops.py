"""Edit operations on the designed layer and the chains — what a journal line DOES.

WHAT : `normalize(op, state, extracted, author, today)` turns a request ({"op": name, ...}) into the complete,
       self-sufficient arguments a journal line stores (generated ids, default statuses, the anchor computed from
       the element); `apply(state, name, args, author)` replays those arguments on a state {"designed", "chains"}.
       `anchor_for(extracted, element)` builds a chain anchor from an extracted element (file:line + symbol).
WHY  : the journal must replay the same way after a re-extraction in which an element disappeared: everything
       that needs the extracted layer (does the element exist? where is its code?) is resolved ONCE, when the
       op is accepted, and written into the line. Replay is then purely structural — it can fail only when the
       designed layer itself contradicts the op (a district deleted by an undone op…), never because the code
       moved. A decision or an anchor whose element is gone is MARKED by the materialisation, not refused.
HOW  : one small function per op, registered in OPS; each raises OpError with a French message (shown to the
       human as is) when the op does not apply. Validation (`district.validate`, `chain.validate`) is a human
       act: refused for any other author, like the schema's `validatedBy: human`.
       An agent (or a script) PROPOSES and never decides (phase 4): its decisions and districts are `proposed`,
       it cannot set a decision's status, each step it adds carries `proposedBy` until a human accepts it
       (`chain.step.accept`) or validates the chain, it removes only the steps it proposed, and any edit it makes
       to a validated chain sends that chain back to `proposed` — what the human vouched for is not what it is now.
"""
from __future__ import annotations

import re
import unicodedata

from archifactory import ids

SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
DECISION_KINDS = ("note", "rename", "move", "cut")
DECISION_STATUSES = ("proposed", "accepted", "rejected", "superseded")
UNIT_PREFIXES = ("module:", "class:", "function:", "member:")
MAX_STEP_ANCHORS = 8                      # a step is ONE post of the line: a few anchors, not a dump of the block
ANCHOR_PLACEHOLDER_COMMIT = "0000000"     # replaced by the materialisation's re-check (archifactory/reextract.py)


class OpError(Exception):
    """An operation that does not apply; the message is for the human (French)."""


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:48].strip("-") or "x"


def _unique(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def index_extracted(extracted: dict) -> dict[str, dict]:
    """id -> extracted object (units, carriers, ports, flows, relations)."""
    return {o["id"]: o for s in ("units", "carriers", "ports", "flows", "relations") for o in extracted[s]}


# ---------- anchors taken from an element ----------

def _last(name: str) -> str:
    return re.split(r"::", name)[-1] or name


def _carrier_symbol(index: dict, carrier_id: str) -> str:
    car = index.get(carrier_id)
    if car is None:
        return _last(carrier_id.split(":", 1)[1])
    return _last(car.get("constant") or car["name"])


def anchor_for(index: dict, element: str) -> dict:
    """{element, code: {file, line, symbol}} for an extracted element: the line the code says it lives on, and
    the identifier expected on that line (re-found by the re-check when lines move)."""
    obj = index.get(element)
    if obj is None:
        raise OpError(f"élément introuvable dans l'extraction : {element}")
    if element.startswith(UNIT_PREFIXES):
        origin, symbol = obj["origin"], _last(obj["name"])
    elif element.startswith("flow:"):
        origin, symbol = obj["evidence"][0], _carrier_symbol(index, obj["carrier"])
    elif element.startswith("port:"):
        origin, symbol = obj["sites"][0]["origin"], _carrier_symbol(index, obj["carrier"])
    elif element.startswith("rel:"):
        to = index.get(obj["to"])
        origin, symbol = obj["origin"], obj.get("label") or (_last(to["name"]) if to else _last(obj["to"]))
    else:                                                    # a carrier: where its name is defined
        origin, symbol = obj["origin"], _carrier_symbol(index, element)
    return {"element": element, "code": {"file": origin["file"], "line": origin["line"], "symbol": symbol}}


def element_title(index: dict, element: str) -> str:
    obj = index.get(element, {})
    if element.startswith("flow:"):
        return f"{obj.get('carrier', element)} : {element.rsplit('/', 1)[-1]}"
    return obj.get("name") or element.split(":", 1)[-1]


# ---------- lookups on the state ----------

def _district(state: dict, did: str) -> dict:
    d = next((x for x in state["designed"]["districts"] if x["id"] == did), None)
    if d is None:
        raise OpError(f"quartier inconnu : {did}")
    return d


def _chain(state: dict, cid: str) -> dict:
    c = next((x for x in state["chains"] if x["id"] == cid), None)
    if c is None:
        raise OpError(f"chaîne inconnue : {cid}")
    return c


def _decision(state: dict, did: str) -> dict:
    d = next((x for x in state["designed"]["decisions"] if x["id"] == did), None)
    if d is None:
        raise OpError(f"décision inconnue : {did}")
    return d


def _step_index(chain: dict, sid: str) -> int:
    for i, s in enumerate(chain["steps"]):
        if s["id"] == sid:
            return i
    raise OpError(f"étape inconnue : {sid} dans {chain['id']}")


def _need(args: dict, *keys: str) -> None:
    missing = [k for k in keys if args.get(k) in (None, "")]
    if missing:
        raise OpError("argument(s) manquant(s) : " + ", ".join(missing))


def _human_only(author: str, what: str) -> None:
    if author != "human":
        raise OpError(f"{what} est un acte humain (author human), pas {author}")


def _reopen(chain: dict, author: str) -> None:
    """A non-human edit of a validated chain sends it back to review: the human validated another chain."""
    if author != "human" and chain["status"] == "validated":
        chain["status"] = "proposed"
        chain["provenance"].pop("validatedBy", None)


def _designed_ids(state: dict) -> set[str]:
    ds = state["designed"]
    return {d["id"] for d in ds["districts"]} | {d["id"] for d in ds["decisions"]} | {c["id"] for c in state["chains"]}


# ---------- appliers (replay): structural only ----------

def _layout_place(state, a, author):
    placements = state["designed"]["layout"]["placements"]
    pos = {p["unit"]: i for i, p in enumerate(placements)}
    for p in a["placements"]:
        if p["unit"] in pos:
            placements[pos[p["unit"]]] = dict(p)
        else:
            pos[p["unit"]] = len(placements)
            placements.append(dict(p))


def _take_out(state, module):
    for d in state["designed"]["districts"]:
        if module in d["members"]:
            d["members"].remove(module)


def _district_create(state, a, author):
    if a["id"] in _designed_ids(state):
        raise OpError(f"id déjà pris : {a['id']}")
    for m in a["members"]:
        _take_out(state, m)
    d = {"id": a["id"], "name": a["name"]}
    if a.get("summary"):
        d["summary"] = a["summary"]
    d.update({"status": a["status"], "author": author, "members": list(a["members"])})
    state["designed"]["districts"].append(d)


def _district_rename(state, a, author):
    _district(state, a["id"])["name"] = a["name"]


def _district_delete(state, a, author):
    d = _district(state, a["id"])
    state["designed"]["districts"].remove(d)


def _district_assign(state, a, author):
    d = _district(state, a["id"])
    if a["module"] in d["members"]:
        raise OpError(f"{a['module']} est déjà dans {a['id']}")
    _take_out(state, a["module"])
    d["members"].append(a["module"])


def _district_unassign(state, a, author):
    if not any(a["module"] in d["members"] for d in state["designed"]["districts"]):
        raise OpError(f"{a['module']} n'est dans aucun quartier")
    _take_out(state, a["module"])


def _district_validate(state, a, author):
    _human_only(author, "valider un quartier")
    _district(state, a["id"])["status"] = "validated"


def _decision_add(state, a, author):
    dec = dict(a["decision"])
    if dec["id"] in _designed_ids(state):
        raise OpError(f"id déjà pris : {dec['id']}")
    dec["author"] = author
    state["designed"]["decisions"].append(dec)


def _decision_status(state, a, author):
    _human_only(author, "changer le statut d'une décision")
    _decision(state, a["id"])["status"] = a["status"]


def _decision_remove(state, a, author):
    state["designed"]["decisions"].remove(_decision(state, a["id"]))


def _chain_create(state, a, author):
    if a["id"] in _designed_ids(state):
        raise OpError(f"id déjà pris : {a['id']}")
    c = {"id": a["id"], "name": a["name"]}
    if a.get("summary"):
        c["summary"] = a["summary"]
    c.update({"status": "proposed", "provenance": {"proposedBy": author}, "steps": []})
    if author in ("human", "agent"):
        c["provenance"]["chosenBy"] = author
    state["chains"].append(c)


def _chain_rename(state, a, author):
    c = _chain(state, a["id"])
    c["name"] = a["name"]
    _reopen(c, author)


def _chain_remove(state, a, author):
    state["chains"].remove(_chain(state, a["id"]))


def _step_add(state, a, author):
    c = _chain(state, a["chain"])
    step = a["step"]
    if any(s["id"] == step["id"] for s in c["steps"]):
        raise OpError(f"étape déjà présente : {step['id']}")
    full = {"id": step["id"], "title": step["title"]}
    if step.get("text"):
        full["text"] = step["text"]
    # status / checkedAt are recomputed by the materialisation's re-check: placeholders here
    full["anchors"] = [{**an, "status": "ok", "checkedAt": ANCHOR_PLACEHOLDER_COMMIT} for an in step["anchors"]]
    if author != "human":                   # a proposal until a human accepts it (derived from the line's author)
        full["proposedBy"] = author
    index = a.get("index")
    c["steps"].insert(len(c["steps"]) if index is None else max(0, min(index, len(c["steps"]))), full)
    _reopen(c, author)


def _step_remove(state, a, author):
    c = _chain(state, a["chain"])
    i = _step_index(c, a["step"])
    if author != "human" and c["steps"][i].get("proposedBy") != author:
        raise OpError(f"un auteur {author} ne retire que les étapes qu'il a proposées ({a['step']} ne l'est pas)")
    del c["steps"][i]
    _reopen(c, author)


def _step_move(state, a, author):
    c = _chain(state, a["chain"])
    step = c["steps"].pop(_step_index(c, a["step"]))
    c["steps"].insert(max(0, min(a["index"], len(c["steps"]))), step)
    _reopen(c, author)


def _step_accept(state, a, author):
    _human_only(author, "accepter une étape")
    c = _chain(state, a["chain"])
    step = c["steps"][_step_index(c, a["step"])]
    if "proposedBy" not in step:
        raise OpError(f"l'étape {a['step']} n'est pas une proposition")
    del step["proposedBy"]


def _chain_validate(state, a, author):
    _human_only(author, "valider une chaîne")
    c = _chain(state, a["chain"])
    if not c["steps"]:
        raise OpError(f"{c['id']} n'a aucune étape : rien à valider")
    c["status"] = "validated"
    c["provenance"]["validatedBy"] = "human"
    for step in c["steps"]:                 # validating the line vouches for every post on it
        step.pop("proposedBy", None)


OPS = {
    "layout.place": _layout_place,
    "district.create": _district_create, "district.rename": _district_rename, "district.delete": _district_delete,
    "district.assign": _district_assign, "district.unassign": _district_unassign, "district.validate": _district_validate,
    "decision.add": _decision_add, "decision.status": _decision_status, "decision.remove": _decision_remove,
    "chain.create": _chain_create, "chain.rename": _chain_rename, "chain.remove": _chain_remove,
    "chain.step.add": _step_add, "chain.step.remove": _step_remove, "chain.step.move": _step_move,
    "chain.step.accept": _step_accept, "chain.validate": _chain_validate,
}


def apply(state: dict, name: str, args: dict, author: str) -> None:
    """Replay one normalised op on `state` IN PLACE (raises OpError when it does not apply)."""
    fn = OPS.get(name)
    if fn is None:
        raise OpError(f"opération inconnue : {name}")
    fn(state, args, author)


# ---------- normalisation (accept time): everything the replay will need, resolved once ----------

def _norm_placement(p: dict, index: dict) -> dict:
    unit = p.get("unit")
    if not isinstance(unit, str) or not unit.startswith(UNIT_PREFIXES):
        raise OpError(f"placement : unité invalide {unit!r}")
    if unit not in index:
        raise OpError(f"placement : {unit} n'est pas extrait")
    out = {"unit": unit}
    for k in ("x", "y", "w", "h"):
        v = p.get(k)
        if v is None and k in ("w", "h"):
            continue
        if not isinstance(v, int) or isinstance(v, bool) or (k in ("w", "h") and v < 1):
            raise OpError(f"placement de {unit} : {k} doit être un entier{' ≥ 1' if k in ('w', 'h') else ''} (reçu {v!r})")
        out[k] = v
    if p.get("free"):
        if not unit.startswith(("class:", "function:")):
            raise OpError(f"placement libre : seule une classe ou une fonction se place librement dans son bloc ({unit})")
        out["free"] = True
    return out


def _module(index: dict, mid) -> str:
    if not isinstance(mid, str) or not mid.startswith("module:") or mid not in index:
        raise OpError(f"bloc introuvable dans l'extraction : {mid}")
    return mid


def normalize(op: dict, state: dict, index: dict, author: str, today: str) -> tuple[str, dict]:
    """A request {"op": name, ...} -> (name, complete args to journal). Raises OpError when it cannot be accepted."""
    if not isinstance(op, dict) or not isinstance(op.get("op"), str):
        raise OpError("une opération est un objet {\"op\": nom, …}")
    name, a = op["op"], {k: v for k, v in op.items() if k != "op"}
    if name not in OPS:
        raise OpError(f"opération inconnue : {name}")
    taken = _designed_ids(state)

    if name == "layout.place":
        if not isinstance(a.get("placements"), list) or not a["placements"]:
            raise OpError("layout.place : placements (liste non vide) attendu")
        args = {"placements": [_norm_placement(p, index) for p in a["placements"]]}
    elif name == "district.create":
        _need(a, "name")
        if author != "human" and a.get("status") not in (None, "proposed"):
            raise OpError(f"un auteur {author} ne peut que proposer un quartier (status proposed)")
        did = a.get("id") or "district:" + slugify(a["name"])
        if not did.startswith("district:") or not SLUG.match(did[len("district:"):]):
            raise OpError(f"id de quartier invalide : {did}")
        if "id" not in a:
            did = _unique(did, taken)
        args = {"id": did, "name": a["name"], "members": [_module(index, m) for m in a.get("members", [])],
                "status": "validated" if author == "human" else "proposed"}
        if a.get("summary"):
            args["summary"] = a["summary"]
    elif name in ("district.rename", "chain.rename"):
        _need(a, "id", "name")
        args = {"id": a["id"], "name": a["name"]}
    elif name in ("district.delete", "district.validate", "chain.remove", "decision.remove"):
        _need(a, "id")
        args = {"id": a["id"]}
    elif name == "district.assign":
        _need(a, "id", "module")
        args = {"id": a["id"], "module": _module(index, a["module"])}
    elif name == "district.unassign":
        _need(a, "module")
        args = {"module": a["module"]}
    elif name == "decision.add":
        args = {"decision": _norm_decision(a.get("decision") or {}, index, author, today, taken)}
    elif name == "decision.status":
        _need(a, "id", "status")
        if a["status"] not in DECISION_STATUSES:
            raise OpError(f"statut de décision invalide : {a['status']}")
        args = {"id": a["id"], "status": a["status"]}
    elif name == "chain.create":
        _need(a, "name")
        cid = a.get("id") or _unique("chain:" + slugify(a["name"]), taken)
        if not cid.startswith("chain:") or not SLUG.match(cid[len("chain:"):]):
            raise OpError(f"id de chaîne invalide : {cid}")
        args = {"id": cid, "name": a["name"]}
        if a.get("summary"):
            args["summary"] = a["summary"]
    elif name == "chain.step.add":
        _need(a, "chain")
        chain = _chain(state, a["chain"])
        # one element (a click on the map) or several (an agent anchoring one post on a few places of the code)
        elements = a["elements"] if "elements" in a else [a.get("element")]
        if (not isinstance(elements, list) or not 1 <= len(elements) <= MAX_STEP_ANCHORS
                or not all(isinstance(e, str) and e for e in elements) or len(set(elements)) != len(elements)):
            raise OpError(f"étape : 1 à {MAX_STEP_ANCHORS} éléments distincts attendus (element ou elements)")
        anchors = [anchor_for(index, e) for e in elements]
        title = a.get("title") or element_title(index, elements[0])
        sid = _unique(slugify(a.get("step") or title), {s["id"] for s in chain["steps"]})
        args = {"chain": a["chain"], "step": {"id": sid, "title": title, "anchors": anchors}}
        if a.get("text"):
            args["step"]["text"] = a["text"]
        if a.get("index") is not None:
            if not isinstance(a["index"], int):
                raise OpError("index : entier attendu")
            args["index"] = a["index"]
    elif name in ("chain.step.remove", "chain.step.move", "chain.step.accept"):
        _need(a, "chain", "step")
        args = {"chain": a["chain"], "step": a["step"]}
        if name == "chain.step.move":
            if not isinstance(a.get("index"), int):
                raise OpError("index : entier attendu")
            args["index"] = a["index"]
    else:                                                     # chain.validate
        _need(a, "chain")
        args = {"chain": a["chain"]}
    return name, args


def _norm_decision(d: dict, index: dict, author: str, today: str, taken: set[str]) -> dict:
    kind = d.get("kind", "note")
    if kind not in DECISION_KINDS:
        raise OpError(f"sorte de décision inconnue : {kind} (attendu {', '.join(DECISION_KINDS)})")
    about = d.get("about")
    if not isinstance(about, list) or not about or len(set(about)) != len(about):
        raise OpError("décision : about = liste non vide d'éléments distincts")
    for ref in about:
        if ref not in index and ref not in taken:
            raise OpError(f"décision : élément introuvable {ref}")
    to = d.get("to")
    if kind == "rename":
        if not isinstance(to, str) or not to.strip():
            raise OpError("renommer : le nouveau nom (to) manque")
        title = d.get("title") or f"Renommer {element_title(index, about[0])} en {to}"
    elif kind == "move":
        if len(about) != 1 or not about[0].startswith(("class:", "function:")):
            raise OpError("déplacer : about = une classe ou une fonction")
        _module(index, to)
        if index[about[0]]["parent"] == to:
            raise OpError(f"{about[0]} est déjà dans {to}")
        title = d.get("title") or f"Déplacer {element_title(index, about[0])} vers {element_title(index, to)}"
    elif kind == "cut":
        for ref in about:
            if not ref.startswith(("flow:", "port:", *(k + ":" for k in ids.CARRIER_KINDS))):
                raise OpError(f"couper : un flux, une gare ou une cargaison attendu, pas {ref}")
        title = d.get("title") or f"Couper {element_title(index, about[0])}"
    else:
        title = d.get("title")
        if not title:
            raise OpError("note : un titre est attendu")
    did = d.get("id") or _unique(f"decision:{kind}-{slugify(title)}", taken)
    if not did.startswith("decision:") or not SLUG.match(did[len("decision:"):]):
        raise OpError(f"id de décision invalide : {did}")
    out = {"id": did, "kind": kind, "title": title}
    if d.get("text"):
        out["text"] = d["text"]
    if author != "human" and d.get("status") not in (None, "proposed"):
        raise OpError(f"un auteur {author} ne peut que proposer une décision (status proposed)")
    out["status"] = d.get("status") or ("accepted" if author == "human" else "proposed")
    if out["status"] not in DECISION_STATUSES:
        raise OpError(f"statut de décision invalide : {out['status']}")
    out.update({"date": today, "about": list(about)})
    if kind in ("rename", "move"):
        out["to"] = to
    return out
