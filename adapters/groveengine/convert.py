"""GroveEngine adapter: grove-map.json (grove-map/3) [+ a source scan] -> archifactory `extracted` layer.

WHAT : `convert(gm, modules=None, repository=None, scan=None)` turns the facts of a GroveEngine C++ code base
       into the neutral extracted layer: blocks (modules), their classes, free functions and members, stations
       (topic / view / packet / direct-call ports with every code site), trains (flows between two blocks),
       UML relations. `scan` is the output of cpp_scan.scan_tree on the same commit; without it the layer
       holds only what grove-map says (phase 0 behaviour, minus its ownership mistakes).
WHY  : archifactory reads ONE neutral format. grove-map resolves GroveEngine's pub/sub wiring well but sees
       code only through the FILE it sits in, and has no packets, no free functions, no calls between
       blocks. The scan fills those holes here, without touching GroveEngine.
HOW  : 1. ownership (ownership.py): every class gets at most one block, by a named rule;
       2. code owner: a line of code belongs to the module of its file, else to the owner of the innermost
          function (method -> its class's block; free function -> its file's block, else the one block
          that calls it), else to the owner of the innermost class;
       3. SITES are collected uniformly — (carrier kind, name, direction, module, code location):
          topics from grove-map (unattributed sites re-attributed by rule 2), views from grove-map for module
          files and from the scan for shared files, packets from the scan (`outbox` = out, `inbox` = in),
          direct calls from resolved call sites (code_index.py) whose callee lives in another block;
       4. a port per (module, direction, carrier) in scope; a flow per (out module, in module) pair of a
          carrier (+ grove-map's pattern-subscription topic edges); peers off the slice go to outsidePeers.
       Ids come from archifactory.ids; everything is sorted, so the same input gives byte-identical output.
       A direct call is only counted between two PRODUCTION blocks (tests drive code directly by design),
       and never on a carrier payload type (reading a view's rows is the view contract, not a call).
"""
from __future__ import annotations

import collections
import os
from collections.abc import Iterable

from archifactory import ids

from adapters.common.code_index import CodeIndex, FnDef
from adapters.common.ownership import Owners, class_owners, is_secondary

ADAPTER = "archifactory-groveengine/0.2"
UNATTRIBUTED = "(unattributed)"
_REL_KIND = {"composes": "own", "owns": "own", "aggregates": "agg", "associates": "assoc",
             "inherits": "inh", "uses": "uses"}


def _origin(loc: dict, lines: int | None = None) -> dict:
    o = {"file": loc["file"], "line": max(1, int(loc["line"]))}
    if lines and lines > 1:
        o["endLine"] = o["line"] + int(lines) - 1
    return o


def convert(gm: dict, modules: Iterable[str] | None = None, repository: str | None = None,
            scan: dict[str, dict] | None = None) -> dict:
    return Extraction(gm, modules, repository, scan).layer


class Extraction:
    """One extraction: the layer (`layer`) and what it counted on the way (`stats`, `direct_calls`)."""

    def __init__(self, gm: dict, modules: Iterable[str] | None = None, repository: str | None = None,
                 scan: dict[str, dict] | None = None):
        self.gm, self.scan = gm, scan
        self.all_modules = {m["id"]: m for m in gm["modules"]}
        self.scope = set(modules) if modules is not None else set(self.all_modules)
        missing = self.scope - set(self.all_modules)
        if missing:
            raise ValueError(f"modules not in grove-map: {sorted(missing)}")
        self.production = {mid for mid, m in self.all_modules.items() if not is_secondary(m)}
        self.file_module = {f: mid for mid, m in self.all_modules.items() for f in m["files"]}
        self.idx = CodeIndex(gm, scan)
        self.stats = collections.Counter()
        self.own: Owners = class_owners(gm, self._header_producers())
        self._index_code()
        self._own_free_functions()
        self.sites = collections.defaultdict(lambda: {"out": [], "in": []})   # (kind, name) -> direction -> sites
        self.carrier_origin: dict[tuple[str, str], dict] = {}
        self.carrier_constant: dict[tuple[str, str], str] = {}
        self.direct_calls: list[dict] = []
        self.units: dict[str, dict] = {}
        self._build_units()
        self._collect_topics()
        self._collect_views()
        self._collect_packets()
        self._collect_calls()
        self.layer = self._layer(repository)

    # ------------------------------------------------------------------ ownership inputs
    def _header_producers(self) -> dict[str, collections.Counter]:
        """header file -> Counter(module producing a carrier whose name constant is defined in that header)."""
        prod = collections.defaultdict(collections.Counter)
        for t in self.gm["topics"]:
            if t.get("definedAt"):
                for s in t["publishers"]:
                    if s.get("module") in self.production:
                        prod[t["definedAt"]["file"]][s["module"]] += 1
        if not self.scan:
            return prod
        by_value = collections.defaultdict(set)   # carrier name -> header files whose constants spell it
        for q, value in self.idx.constants.items():
            by_value[value].add(self.idx.const_file[q][0])
        for e in self.gm["edges"]:
            if e["kind"] == "view" and e["from"] in self.production:
                for f in by_value.get(e["via"], ()):
                    prod[f][e["from"]] += 1
        for d in self.idx.functions:
            mid = self.file_module.get(d.file)
            for op, _line, arg, _ty in d.fact["packets"]:
                name = self.idx.constant(arg, d.ns)
                if op == "outbox" and name and mid in self.production:
                    for f in by_value.get(name, ()):
                        prod[f][mid] += 1
        return prod

    # ------------------------------------------------------------------ code owner
    def _index_code(self) -> None:
        self.class_spans = collections.defaultdict(list)    # file -> [(a, b, class id)]
        for c in self.gm["classes"]:
            a = max(1, int(c["loc"]["line"]))
            self.class_spans[c["loc"]["file"]].append((a, a + max(1, c.get("lines") or 1) - 1, c["id"]))
        self.fn_spans = collections.defaultdict(list)       # file -> [(a, b, FnDef)]
        for d in self.idx.functions:
            self.fn_spans[d.file].append((d.line, d.end, d))
        self.calls_of: dict[int, list[tuple[int, tuple]]] = {}
        self.callers = collections.defaultdict(list)        # free function q -> caller definitions
        for d in self.idx.functions:
            env, out = self.idx.env_of(d), []
            for call in d.fact["calls"]:
                callee = self.idx.callee(call, d, env)
                self.stats["calls scanned"] += 1
                if callee is None:
                    continue
                self.stats["calls resolved"] += 1
                out.append((call[0], callee))
                if callee[0] == "function":
                    self.callers[callee[1]].append(d)
            self.calls_of[id(d)] = out

    @staticmethod
    def _innermost(spans: list, line: int):
        best = None
        for a, b, x in spans:
            if a <= line <= b and (best is None or b - a < best[0]):
                best = (b - a, x)
        return best[1] if best else None

    def code_owner(self, d: FnDef) -> str | None:
        """Block of a function's code: its file's module, else its class's block, else its free-function owner."""
        if d.file in self.file_module:
            return self.file_module[d.file]
        if d.cls is not None:
            return self.own.owner.get(d.cls)
        return self.free_owner.get(d.q)

    def site_owner(self, file: str, line: int) -> str | None:
        if file in self.file_module:
            return self.file_module[file]
        d = self._innermost(self.fn_spans.get(file, ()), line)
        if d is not None:
            return self.code_owner(d)
        cid = self._innermost(self.class_spans.get(file, ()), line)
        return self.own.owner.get(cid) if cid else None

    def _own_free_functions(self) -> None:
        """Free function -> block: its file's module (declared), else the ONE production block calling it."""
        self.free_owner: dict[str, str] = {}
        self.free_rule: dict[str, str] = {}
        for q, defs in self.idx.free.items():
            mods = {self.file_module[d.file] for d in defs if d.file in self.file_module}
            if len(mods) == 1:
                self.free_owner[q], self.free_rule[q] = mods.pop(), "declared"
        for _ in range(3):  # callers of callers: a helper only reachable through another helper
            changed = False
            for q in sorted(self.idx.free):
                if q in self.free_owner:
                    continue
                mods = {self.code_owner(c) for c in self.callers.get(q, ())} & self.production
                if len(mods) == 1:
                    self.free_owner[q], self.free_rule[q] = mods.pop(), "callers"
                    changed = True
            if not changed:
                break

    # ------------------------------------------------------------------ units
    def _build_units(self) -> None:
        units, scope = self.units, self.scope
        self.spans = collections.defaultdict(list)          # module -> [(file, a, b, unit)]
        self.by_function = collections.defaultdict(dict)    # module -> "Cls::fn" -> member
        for mid in sorted(scope):
            m = self.all_modules[mid]
            units[ids.module_id(mid)] = {
                "id": ids.module_id(mid), "kind": "module", "name": mid, "parent": None, "stereotype": "module",
                "metrics": {"loc": m["linesOfCode"], "files": len(m["files"])}, "origin": _origin(m["class"]),
            }
        for c in sorted(self.gm["classes"], key=lambda c: c["id"]):
            mid = self.own.owner.get(c["id"])
            if mid not in scope:
                continue
            cid = ids.class_id(c["id"])
            stereotype = "module" if c.get("isModule") else ("interface" if c.get("isAbstract") else c["kind"])
            units[cid] = {
                "id": cid, "kind": "class", "name": c["name"], "parent": ids.module_id(mid),
                "stereotype": stereotype, "attachment": self.own.attachment(c["id"]),
                "origin": _origin(c["loc"], c.get("lines")),
            }
            for f in c["fields"]:
                uid = ids.member_id(c["id"], f["name"])
                units.setdefault(uid, {
                    "id": uid, "kind": "member", "name": f["name"], "parent": cid, "memberKind": "field",
                    "signature": f["type"]["text"], "origin": _origin(f["loc"]),
                })
            for mt in c["methods"]:
                uid = ids.member_id(c["id"], mt["name"])
                where = mt.get("definedAt") or mt["loc"]
                if uid in units:   # overload: same stable id, counted
                    units[uid]["overloads"] = units[uid].get("overloads", 1) + 1
                else:
                    units[uid] = {
                        "id": uid, "kind": "member", "name": mt["name"], "parent": cid, "memberKind": "method",
                        "signature": mt.get("signature") or "()", "origin": _origin(where, mt.get("lines")),
                    }
                first = max(1, int(where["line"]))
                self.spans[mid].append((where["file"], first, first + max(1, mt.get("lines") or 1) - 1, uid))
                self.by_function[mid].setdefault(f"{c['name']}::{mt['name']}", uid)
        # scanned method bodies (in-class definitions grove-map gives no span for) pin sites to their member
        for d in self.idx.functions:
            if d.cls is not None:
                uid = ids.member_id(d.cls, d.name)
                mid = self.own.owner.get(d.cls)
                if uid in units and mid in scope:
                    self.spans[mid].append((d.file, d.line, d.end, uid))
        for q in sorted(self.free_owner):
            mid = self.free_owner[q]
            if mid not in scope:
                continue
            defs = sorted(self.idx.free[q], key=lambda d: (d.file, d.line))
            d = defs[0]
            uid = ids.function_id(q)
            units[uid] = {
                "id": uid, "kind": "function", "name": q.split("::", 1)[1] if "::" in q else q,
                "parent": ids.module_id(mid), "stereotype": "function",
                "attachment": "declared" if self.free_rule[q] == "declared" else "deduced",
                "signature": "(" + ", ".join(t for _n, t in d.fact["params"]) + ")",
                "origin": _origin({"file": d.file, "line": d.line}, d.end - d.line + 1),
            }
            if len(defs) > 1:
                units[uid]["overloads"] = len(defs)
            for x in defs:
                self.spans[mid].append((x.file, x.line, x.end, uid))
        self.module_class = {mid: next((u["id"] for u in units.values() if u["kind"] == "class"
                                        and u["parent"] == ids.module_id(mid) and u["stereotype"] == "module"),
                                       ids.module_id(mid)) for mid in scope}

    def site_unit(self, mid: str, loc: dict, function: str | None = None) -> str:
        """Innermost unit of `mid` holding a code site: member by function name, else by line span."""
        if function:
            parts = function.split("::")
            if len(parts) >= 2 and f"{parts[-2]}::{parts[-1]}" in self.by_function[mid]:
                return self.by_function[mid][f"{parts[-2]}::{parts[-1]}"]
        best = None
        for file, a, b, uid in self.spans[mid]:
            if file == loc["file"] and a <= loc["line"] <= b and (best is None or b - a < best[0]):
                best = (b - a, uid)
        return best[1] if best else self.module_class[mid]

    # ------------------------------------------------------------------ sites
    def _site(self, kind: str, name: str, direction: str, mid: str | None, loc: dict, function: str | None = None) -> None:
        self.sites[(kind, name)][direction].append((mid, {"file": loc["file"], "line": int(loc["line"])}, function))

    def _collect_topics(self) -> None:
        for t in self.gm["topics"]:
            key = ("topic", t["id"])
            for direction, group in (("out", t["publishers"]), ("in", t["subscribers"])):
                for s in group:
                    mid = s.get("module") or self.site_owner(s["loc"]["file"], s["loc"]["line"])
                    if not s.get("module") and mid:
                        self.stats["topic sites re-attributed"] += 1
                    self._site("topic", t["id"], direction, mid, s["loc"], s.get("function"))
            sites = t["publishers"] + t["subscribers"]
            if sites or t.get("definedAt"):
                self.carrier_origin[key] = t.get("definedAt") or sites[0]["loc"]
            if t.get("constant"):
                self.carrier_constant[key] = t["constant"]

    def _collect_views(self) -> None:
        """Module files: grove-map's view edges. Shared files: the scan, attributed to their code owner."""
        files_of = {mid: set(m["files"]) for mid, m in self.all_modules.items()}
        seen = set()
        for e in self.gm["edges"]:
            if e["kind"] != "view":
                continue
            key = ("view", e["via"])
            self.carrier_origin.setdefault(key, e["evidence"][0])
            ends = []
            if e["from"]:
                ends.append(("out", e["from"], e["evidence"][:1]))
            elif self.scan is None:
                ends.append(("out", None, e["evidence"][:1]))
            if e["to"]:
                own = [ev for ev in e["evidence"][1:] if ev["file"] in files_of[e["to"]]] or e["evidence"][-1:]
                ends.append(("in", e["to"], own))
            elif self.scan is None:
                ends.append(("in", None, e["evidence"][-1:]))
            for direction, mid, evs in ends:
                for ev in evs:
                    if (direction, mid, e["via"], ev["file"], ev["line"]) not in seen:
                        seen.add((direction, mid, e["via"], ev["file"], ev["line"]))
                        self._site("view", e["via"], direction, mid, ev)
        if self.scan is None:
            return
        for d in self.idx.functions:
            if d.file in self.file_module:
                continue
            for op, line, arg, _ty in d.fact["views"]:
                name = self.idx.constant(arg, d.ns)
                if name is None:
                    self.stats["view names unresolved"] += 1
                    continue
                mid = self.code_owner(d)
                self.stats["view sites from shared files" + ("" if mid else " (no owner)")] += 1
                self._site("view", name, "out" if op == "provide" else "in", mid, {"file": d.file, "line": line})
                self._carrier_from_constant("view", name, arg, d, line)

    def _carrier_from_constant(self, kind: str, name: str, arg: list, d: FnDef, line: int) -> None:
        key = (kind, name)
        if arg[0] == "sym":
            q = next((q for q in sorted(self.idx.const_short.get(arg[1].rsplit("::", 1)[-1], ()))
                      if self.idx.constants[q] == name), None)
            if q:
                file, cline = self.idx.const_file[q]
                self.carrier_origin.setdefault(key, {"file": file, "line": cline})
                self.carrier_constant.setdefault(key, arg[1])
        self.carrier_origin.setdefault(key, {"file": d.file, "line": line})

    def _collect_packets(self) -> None:
        if self.scan is None:
            return
        for d in self.idx.functions:
            for op, line, arg, _ty in d.fact["packets"]:
                name = self.idx.constant(arg, d.ns)
                if name is None:
                    self.stats["packet names unresolved"] += 1
                    continue
                mid = self.site_owner(d.file, line)
                self.stats["packet bindings"] += 1
                self._site("packet", name, "out" if op == "outbox" else "in", mid, {"file": d.file, "line": line})
                self._carrier_from_constant("packet", name, arg, d, line)

    def _payload_classes(self) -> set[str]:
        """Classes that ride a view or a packet (and the classes nested in them): reading them is the contract."""
        out = set()
        for d in self.idx.functions:
            for _op, _line, _arg, ty in d.fact["packets"] + d.fact["views"]:
                cid = self.idx.resolve_type(ty, d.ns) if ty else None
                if cid:
                    out.add(cid)
        return {c for c in self.idx.classes if c in out or any(c.startswith(p + "::") for p in out)}

    def _callee_site(self, kind: str, q: str) -> dict | None:
        if kind == "function":
            d = min(self.idx.free[q], key=lambda d: (d.file, d.line))
            return {"file": d.file, "line": d.line}
        cls, name = q.rsplit("::", 1)
        m = next((m for m in self.idx.classes[cls]["methods"] if m["name"] == name), None)
        return (m.get("definedAt") or m["loc"]) if m else None

    def _collect_calls(self) -> None:
        """A call from block A whose callee lives in block B != A: a direct call (a GroveEngine violation)."""
        if self.scan is None:
            return
        payload = self._payload_classes()
        for d in self.idx.functions:
            caller = self.code_owner(d)
            if caller not in self.production:
                continue
            for line, callee in self.calls_of[id(d)]:
                kind, q, hops = callee
                if kind == "member":
                    cls = q.rsplit("::", 1)[0]
                    target = self.own.owner.get(cls)
                    # only a chain that HOPS (pointer / reference / static call) onto the other block's object
                    # counts; on a view / packet payload the hop must be WRITABLE (a const pointer is the read
                    # the view contract grants — `Dock* m_direct` is not)
                    landing = {self.own.owner.get(h) for h, writable in hops if writable or cls not in payload}
                    if target not in landing:
                        continue
                else:
                    target = self.free_owner.get(q)
                if target is None or target == caller or target not in self.production:
                    continue
                where = self._callee_site(kind, q)
                if where is None:
                    continue
                self.direct_calls.append({"from": caller, "to": target, "callee": q,
                                          "file": d.file, "line": line})
                self._site("call", q, "out", caller, {"file": d.file, "line": line})
                self._site("call", q, "in", target, where, q)
                self.carrier_origin.setdefault(("call", q), where)
        self.stats["direct call sites"] = len(self.direct_calls)

    # ------------------------------------------------------------------ layer
    def _member_of_callee(self, mid: str, q: str) -> str | None:
        """In-port site unit of a direct call: the callee's own unit when it is extracted."""
        for uid in (ids.member_id(*q.rsplit("::", 1)), ids.function_id(q)):
            if uid in self.units and self._block_of(uid) == ids.module_id(mid):
                return uid
        return None

    def _block_of(self, uid: str) -> str | None:
        while uid in self.units and self.units[uid]["kind"] != "module":
            uid = self.units[uid]["parent"]
        return uid if uid in self.units else None

    def _layer(self, repository: str | None) -> dict:
        scope = self.scope
        carriers, ports, flows = {}, {}, {}
        for (kind, name), sides in sorted(self.sites.items()):
            car = ids.carrier_id(kind, name)
            for direction in ("out", "in"):
                for mid, loc, function in sides[direction]:
                    if mid not in scope:
                        continue
                    pid = ids.port_id(mid, direction, car)
                    p = ports.setdefault(pid, {"id": pid, "unit": ids.module_id(mid), "kind": kind,
                                               "direction": direction, "carrier": car, "sites": []})
                    unit = (self._member_of_callee(mid, name) if kind == "call" and direction == "in" else None) \
                        or self.site_unit(mid, loc, function)
                    site = {"unit": unit, "origin": _origin(loc)}
                    if site not in p["sites"]:
                        p["sites"].append(site)
            if not any(m in scope for d in ("out", "in") for m, _l, _f in sides[d]):
                continue
            carriers[car] = {"id": car, "kind": kind, "name": name,
                             "origin": _origin(self.carrier_origin.get((kind, name)) or
                                               (sides["out"] or sides["in"])[0][1])}
            if (kind, name) in self.carrier_constant:
                carriers[car]["constant"] = self.carrier_constant[(kind, name)]
            first = {d: {} for d in ("out", "in")}
            for d in ("out", "in"):
                for mid, loc, _f in sides[d]:
                    first[d].setdefault(mid, loc)
            for a, la in first["out"].items():
                for b, lb in first["in"].items():
                    if a in scope and b in scope and a != b:
                        fid = ids.flow_id(car, a, b)
                        evidence = [_origin(la), _origin(lb)]
                        if kind == "call":   # every call site of A on that callee is evidence of the violation
                            evidence = [_origin(loc) for m, loc, _f in sides["out"] if m == a] + [_origin(lb)]
                        flows[fid] = {"id": fid, "kind": kind, "carrier": car,
                                      "from": ids.port_id(a, "out", car), "to": ids.port_id(b, "in", car),
                                      "evidence": _unique(evidence)}
            for direction, other in (("out", "in"), ("in", "out")):
                for mid in first[direction]:
                    if mid not in scope:
                        continue
                    peers = {UNATTRIBUTED if b is None else b for b in first[other] if b != mid and b not in scope}
                    if peers:
                        ports[ids.port_id(mid, direction, car)]["outsidePeers"] = sorted(peers)
        # grove-map's topic edges also carry pattern subscriptions (".*"): kept when both ports exist
        for e in self.gm["edges"]:
            if e["kind"] == "topic" and e["from"] in scope and e["to"] in scope and e["from"] != e["to"]:
                car = ids.carrier_id("topic", e["via"])
                a, b = ids.port_id(e["from"], "out", car), ids.port_id(e["to"], "in", car)
                if a in ports and b in ports:
                    fid = ids.flow_id(car, e["from"], e["to"])
                    flows[fid] = {"id": fid, "kind": "topic", "carrier": car, "from": a, "to": b,
                                  "evidence": [_origin(ev) for ev in e["evidence"]]}

        relations: dict[str, dict] = {}
        for r in self.gm["classRelations"]:
            a, b = ids.class_id(r["from"]), ids.class_id(r["to"])
            if a in self.units and b in self.units and a != b and r["kind"] in _REL_KIND and r["evidence"]:
                kind = _REL_KIND[r["kind"]]
                rid = ids.relation_id(kind, a, b, r.get("via") or "")
                rel = {"id": rid, "kind": kind, "from": a, "to": b, "origin": _origin(r["evidence"][0])}
                if r.get("via"):
                    rel["label"] = r["via"]
                relations.setdefault(rid, rel)

        repo = self.gm["repo"]
        tool = repo.get("tool", "grove_map") + (" + source scan (tree-sitter-cpp)" if self.scan is not None else "")
        source = {
            "repository": repository or os.path.basename(repo["root"].rstrip("/\\")),
            "commit": repo["sha"].lower(),
            "generatedAt": repo["generatedAt"],
            "extractor": f"{ADAPTER} ({tool})",
        }
        if scope != set(self.all_modules):
            source["scope"] = {"modules": sorted(scope)}
        # Sorted by id: two extractions of the same code produce byte-identical layers (clean diffs).
        return {
            "source": source,
            "units": sorted(self.units.values(), key=lambda o: o["id"]),
            "carriers": sorted(carriers.values(), key=lambda o: o["id"]),
            "ports": sorted(ports.values(), key=lambda o: o["id"]),
            "flows": sorted(flows.values(), key=lambda o: o["id"]),
            "relations": sorted(relations.values(), key=lambda o: o["id"]),
        }


def _unique(items: list[dict]) -> list[dict]:
    out = []
    for o in items:
        if o not in out:
            out.append(o)
    return out
