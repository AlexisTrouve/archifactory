"""Generic C++ adapter: a source scan + directory blocks -> archifactory `extracted` layer.

WHAT : `Extraction(scan, blocks, source)` builds the neutral layer of ANY C++ code base: blocks (directories),
       their classes, free functions and members, UML relations, and two kinds of stations between blocks:
         - `call`    : a function of block A calls a method or a free function DECLARED in block B != A;
         - `include` : a file of block A includes a header of block B != A (a compile-time dependency).
WHY  : without GroveEngine there are no topics, views nor packets: what links two parts of a C++ program is that
       one calls the other and includes its headers. Both are what a reader of the map wants to see ("who depends
       on whom, through what"), and both are anchored on a line of code like every other station.
HOW  : the code of a function belongs to the block of its FILE (where the line is, not where its class is
       declared); the callee belongs to the block that DECLARES it (its class's block, or the block of the free
       function's first definition). Calls are resolved by adapters.common.code_index (static types: `auto`,
       templates, virtual dispatch and overload sets are not followed; an ambiguous name is skipped). An include
       is resolved to a scanned file: relative to the including file first, then by unique path suffix; system
       and third-party headers resolve to nothing and are counted. Ids come from archifactory.ids; everything is
       sorted, so the same code gives the same layer.
"""
from __future__ import annotations

import collections
import posixpath

from archifactory import ids

from .blocks import Blocks
from .classmodel import REL_KIND, ClassModel

ADAPTER = "archifactory-cpp/0.1"


def _origin(file: str, line: int, end: int | None = None) -> dict:
    o = {"file": file, "line": max(1, int(line))}
    if end and end > o["line"]:
        o["endLine"] = int(end)
    return o


class Extraction:
    """One extraction: the layer (`layer`) and what it counted on the way (`stats`)."""

    def __init__(self, model: ClassModel, blocks: Blocks, source: dict, includes: bool = True):
        self.cm, self.blocks, self.idx = model, blocks, model.index
        self.scan = model.scan
        self.stats = collections.Counter()
        self.units: dict[str, dict] = {}
        self.sites = collections.defaultdict(lambda: {"out": [], "in": []})   # (kind, name) -> dir -> (mid, loc, unit)
        self.carrier_origin: dict[tuple[str, str], dict] = {}
        self._build_units()
        self._collect_calls()
        if includes:
            self._collect_includes()
        self.layer = self._layer(source)
        self.folder_of = blocks.folder_of

    # ------------------------------------------------------------------ units
    def _build_units(self) -> None:
        units, blocks = self.units, self.blocks
        for mid in sorted(blocks.dir_of_mid):
            files = blocks.files_of(mid)
            own = [f for f in files if posixpath.dirname(f) == blocks.dir_of_mid[mid]] or files
            units[ids.module_id(mid)] = {
                "id": ids.module_id(mid), "kind": "module", "name": blocks.name_of_mid[mid], "parent": None,
                "stereotype": "directory", "origin": _origin(own[0], 1),
                "metrics": {"loc": sum(self.scan[f].get("lines", 0) for f in files), "files": len(files)},
            }
        self.class_block: dict[str, str] = {}
        definitions = collections.defaultdict(list)          # (class, method) -> scanned definitions
        for d in self.idx.functions:
            if d.cls is not None:
                definitions[(d.cls, d.name)].append(d)
        for c in sorted(self.cm.classes, key=lambda c: c["id"]):
            cid, mid = ids.class_id(c["id"]), c["module"]
            self.class_block[c["id"]] = mid
            units[cid] = {
                "id": cid, "kind": "class", "name": c["name"], "parent": ids.module_id(mid),
                "stereotype": "interface" if c["isAbstract"] else c["kind"], "attachment": "declared",
                "origin": _origin(c["loc"]["file"], c["loc"]["line"], c["loc"]["line"] + c["lines"] - 1),
            }
            for f in c["fields"]:
                uid = ids.member_id(c["id"], f["name"])
                units.setdefault(uid, {"id": uid, "kind": "member", "name": f["name"], "parent": cid,
                                       "memberKind": "field", "signature": f["type"]["text"],
                                       "origin": _origin(f["loc"]["file"], f["loc"]["line"])})
            for m in c["methods"]:
                uid = ids.member_id(c["id"], m["name"])
                if uid in units:
                    if units[uid]["kind"] == "member" and units[uid]["memberKind"] == "method":
                        units[uid]["overloads"] = units[uid].get("overloads", 1) + 1
                    continue
                defs = sorted(definitions.get((c["id"], m["name"]), ()), key=lambda d: (d.file, d.line))
                where = _origin(defs[0].file, defs[0].line, defs[0].end) if defs else \
                    _origin(m["loc"]["file"], m["loc"]["line"], m["loc"]["line"] + m["lines"] - 1)
                units[uid] = {"id": uid, "kind": "member", "name": m["name"], "parent": cid, "memberKind": "method",
                              "signature": m["signature"], "origin": where}
        self.free_block: dict[str, str] = {}
        self.free_defined_in = {q: {blocks.of(d.file) for d in defs} for q, defs in self.idx.free.items()}
        for q in sorted(self.idx.free):
            defs = sorted(self.idx.free[q], key=lambda d: (d.file, d.line))
            mid = blocks.of(defs[0].file)
            self.free_block[q] = mid
            uid = ids.function_id(q)
            d = defs[0]
            units[uid] = {"id": uid, "kind": "function", "name": q.rsplit("::", 1)[-1], "parent": ids.module_id(mid),
                          "stereotype": "function", "attachment": "declared",
                          "signature": "(" + ", ".join(t for _n, t in d.fact["params"]) + ")",
                          "origin": _origin(d.file, d.line, d.end)}
            same_block = [x for x in defs if blocks.of(x.file) == mid]
            if len(same_block) > 1:
                units[uid]["overloads"] = len(same_block)
            if len(same_block) < len(defs):
                self.stats["free functions defined in several blocks (first path kept)"] += 1
        self.stats["classes declared in several blocks (first path kept)"] = len(self.cm.duplicates)

    def _block_of_unit(self, uid: str) -> str | None:
        while uid in self.units and self.units[uid]["kind"] != "module":
            uid = self.units[uid]["parent"]
        return uid if uid in self.units else None

    def _unit_in(self, mid: str, *candidates: str) -> str:
        """The first candidate unit that lies inside block `mid`, else the block itself (a site must sit in it)."""
        for uid in candidates:
            if uid and self._block_of_unit(uid) == ids.module_id(mid):
                return uid
        return ids.module_id(mid)

    def _site(self, kind: str, name: str, direction: str, mid: str, loc: dict, unit: str) -> None:
        self.sites[(kind, name)][direction].append((mid, loc, unit))

    # ------------------------------------------------------------------ calls
    def _collect_calls(self) -> None:
        idx = self.idx
        for d in idx.functions:
            caller = self.blocks.of(d.file)
            me = ids.member_id(d.cls, d.name) if d.cls else (ids.function_id(d.q) if d.q in self.free_block else None)
            env = idx.env_of(d)
            for call in d.fact["calls"]:
                self.stats["calls scanned"] += 1
                callee = idx.callee(call, d, env)
                if callee is None:
                    continue
                self.stats["calls resolved"] += 1
                kind, q, _hops = callee
                if kind == "member":
                    cls, name = q.rsplit("::", 1)
                    target, unit = self.class_block.get(cls), ids.member_id(cls, name)
                    defined_in = self.cm.defined_in.get(cls, set())
                else:
                    target, unit = self.free_block.get(q), ids.function_id(q)
                    defined_in = self.free_defined_in.get(q, set())
                if len(defined_in) > 1:
                    # one definition per platform directory: a block that has its own calls itself; any other
                    # block calls whichever the build picks — no single block to draw the train to
                    if caller not in defined_in:
                        self.stats["calls to a per-platform definition (skipped)"] += 1
                    continue
                if target is None or target == caller or unit not in self.units:
                    continue
                self.stats["calls between blocks"] += 1
                where = self.units[unit]["origin"]
                self._site("call", q, "out", caller, _origin(d.file, call[0]), self._unit_in(caller, me))
                self._site("call", q, "in", target, _origin(where["file"], where["line"]), unit)
                self.carrier_origin.setdefault(("call", q), _origin(where["file"], where["line"]))

    # ------------------------------------------------------------------ includes
    def _collect_includes(self) -> None:
        files = sorted(self.scan)
        known = set(files)
        by_base = collections.defaultdict(list)
        for f in files:
            by_base[posixpath.basename(f)].append(f)
        first_class = {}                                     # header -> first class it declares (the in-site)
        for c in sorted(self.cm.classes, key=lambda c: (c["loc"]["file"], c["loc"]["line"])):
            first_class.setdefault(c["loc"]["file"], ids.class_id(c["id"]))
        for f in files:
            a = self.blocks.of(f)
            for path, line, how in self.scan[f].get("includes", ()):
                self.stats["includes scanned"] += 1
                header = self._resolve_include(f, path, how, known, by_base)
                if header is None:
                    self.stats["includes outside the project or ambiguous"] += 1
                    continue
                b = self.blocks.of(header)
                if b == a:
                    continue
                self.stats["includes between blocks"] += 1
                self._site("include", header, "out", a, _origin(f, line), ids.module_id(a))
                self._site("include", header, "in", b, _origin(header, 1), self._unit_in(b, first_class.get(header)))
                self.carrier_origin.setdefault(("include", header), _origin(header, 1))

    @staticmethod
    def _resolve_include(file: str, path: str, how: str, known: set[str], by_base: dict) -> str | None:
        path = path.replace("\\", "/")
        if how == "quote":
            rel = posixpath.normpath(posixpath.join(posixpath.dirname(file), path))
            if rel in known:
                return rel
        cands = [c for c in by_base.get(posixpath.basename(path), ()) if c == path or c.endswith("/" + path)]
        return cands[0] if len(cands) == 1 else None

    # ------------------------------------------------------------------ layer
    def _layer(self, source: dict) -> dict:
        carriers, ports, flows = {}, {}, {}
        for (kind, name), sides in sorted(self.sites.items()):
            car = ids.carrier_id(kind, name)
            carriers[car] = {"id": car, "kind": kind, "name": name, "origin": self.carrier_origin[(kind, name)]}
            for direction in ("out", "in"):
                for mid, loc, unit in sides[direction]:
                    pid = ids.port_id(mid, direction, car)
                    p = ports.setdefault(pid, {"id": pid, "unit": ids.module_id(mid), "kind": kind,
                                               "direction": direction, "carrier": car, "sites": []})
                    site = {"unit": unit, "origin": loc}
                    if site not in p["sites"]:
                        p["sites"].append(site)
            callees = {}
            for mid, loc, _u in sides["in"]:
                callees.setdefault(mid, loc)
            for a in sorted({m for m, _l, _u in sides["out"]}):
                for b, lb in sorted(callees.items()):
                    if a == b:
                        continue
                    fid = ids.flow_id(car, a, b)
                    # every line of A that makes the dependency is evidence of it, then the line it lands on
                    outs = sorted((loc for m, loc, _u in sides["out"] if m == a), key=lambda o: (o["file"], o["line"]))
                    evidence = _unique(outs + [lb])
                    flows[fid] = {"id": fid, "kind": kind, "carrier": car, "from": ids.port_id(a, "out", car),
                                  "to": ids.port_id(b, "in", car), "evidence": evidence}
        for p in ports.values():
            p["sites"].sort(key=lambda s: (s["origin"]["file"], s["origin"]["line"], s["unit"]))
        relations = {}
        for r in self.cm.relations:
            a, b = ids.class_id(r["from"]), ids.class_id(r["to"])
            kind = REL_KIND[r["kind"]]
            rid = ids.relation_id(kind, a, b, r["via"])
            rel = {"id": rid, "kind": kind, "from": a, "to": b,
                   "origin": _origin(r["evidence"][0]["file"], r["evidence"][0]["line"])}
            if r["via"]:
                rel["label"] = r["via"]
            relations[rid] = rel
        # Sorted by id: two extractions of the same code produce identical layers (clean diffs).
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
