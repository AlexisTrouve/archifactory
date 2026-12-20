"""The class model of a project without grove-map: built from the source scan, in the shape CodeIndex reads.

WHAT : `build_class_model(scan, blocks)` -> ClassModel: `classes` (grove-map/3-shaped records: id, loc, fields
       with a type record, methods with a return-type record, resolved bases), `relations` (own / agg / assoc /
       inh / uses between classes, each with the line that proves it), the `index` (adapters.common.code_index)
       and `defined_in` (qualified name -> every block that defines it; more than one = one per platform).
WHY  : the call resolver (CodeIndex) already follows `m_engine->tick()` through fields and return types; it only
       needs a class model. Producing the same record shape from the scan reuses it unchanged instead of writing a
       second resolver. grove-map's ownership cascade is not needed here: every class has a file, so its block is
       DECLARED by its directory.
HOW  : 1. collect: classes in path order; a qualified name defined again in ANOTHER block (one implementation per
          platform directory) keeps its first definition and is counted — the static map cannot hold both;
       2. resolve: a first CodeIndex resolves the base names (C++ lookup from the class's namespace outwards);
       3. relate: a field held by value -> own, by unique_ptr -> own, by shared/weak_ptr or in a container ->
          agg, by pointer / reference -> assoc; a base -> inh; a method parameter or return type -> uses (one per
          pair of classes). A name that stays ambiguous gives no relation (missed rather than invented).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from adapters.common.code_index import CodeIndex

_WRAPPER = re.compile(r"^(?:std::)?(unique_ptr|shared_ptr|weak_ptr)<")
_IDENT = re.compile(r"[A-Za-z_][\w:]*")
_FIELD_REL = {"value": "composes", "unique_ptr": "owns", "shared_ptr": "aggregates", "weak_ptr": "aggregates",
              "container": "aggregates", "raw_ptr": "associates", "reference": "associates"}
REL_KIND = {"composes": "own", "owns": "own", "aggregates": "agg", "associates": "assoc", "inherits": "inh",
            "uses": "uses"}


def holding(text: str) -> str:
    """How a declared type holds its object: value, raw_ptr, reference, unique_ptr, shared_ptr, weak_ptr, container."""
    t = re.sub(r"\b(?:const|volatile|mutable|static|constexpr|inline)\b", "", text or "").replace(" ", "")
    if t.endswith("*"):
        return "raw_ptr"
    if t.endswith("&"):
        return "reference"
    m = _WRAPPER.match(t)
    if m:
        return m.group(1)
    return "container" if "<" in t else "value"


def _type_record(text: str | None) -> dict | None:
    return None if not text else {"text": text, "refs": [], "holding": holding(text)}


@dataclass
class ClassModel:
    classes: list[dict]
    relations: list[dict]
    index: CodeIndex
    scan: dict
    defined_in: dict[str, set[str]] = field(default_factory=dict)

    @property
    def duplicates(self) -> set[str]:
        return {q for q, blocks in self.defined_in.items() if len(blocks) > 1}


def build_class_model(scan: dict[str, dict], blocks) -> ClassModel:
    classes: dict[str, dict] = {}
    defined_in: dict[str, set[str]] = {}
    for file in sorted(scan):
        for c in scan[file].get("classes", ()):
            q = c["q"]
            defined_in.setdefault(q, set()).add(blocks.of(file))
            if q in classes:
                continue
            classes[q] = {
                "id": q, "name": c["name"], "kind": c["kind"], "module": blocks.of(file), "ns": c["ns"],
                "loc": {"file": file, "line": c["line"]}, "lines": c["end"] - c["line"] + 1,
                "isModule": False, "isAbstract": any(m["pure"] for m in c["methods"]),
                "template": c["template"], "outer": c["outer"], "baseNames": c["bases"], "bases": [],
                "fields": [{"name": f["name"], "type": _type_record(f["type"]), "static": f["static"],
                            "loc": {"file": file, "line": f["line"]}} for f in c["fields"]],
                "methods": [{"name": m["name"], "signature": "(" + ", ".join(m["params"]) + ")",
                             "params": m["params"], "returnType": _type_record(m["returns"]),
                             "loc": {"file": file, "line": m["line"]}, "lines": m["end"] - m["line"] + 1}
                            for m in c["methods"]],
            }
    gm = {"classes": list(classes.values())}
    first = CodeIndex(gm, scan)                      # name lookup only: resolves the base names below
    for c in classes.values():
        c["bases"] = [{"id": b} for b in (first.resolve_class(n, _scope(c)) for n in c["baseNames"]) if b and b != c["id"]]
    index = CodeIndex(gm, scan)                      # the resolver the adapter uses, bases included
    return ClassModel(list(classes.values()), _relations(classes, index), index, scan, defined_in)


def _scope(c: dict) -> str:
    """Namespace a name written inside class `c` is looked up from (its outer class counts as a scope)."""
    return c["outer"] or c["ns"]


def _relations(classes: dict[str, dict], index: CodeIndex) -> list[dict]:
    out: dict[tuple, dict] = {}

    def add(kind: str, a: str, b: str | None, via: str, loc: dict) -> None:
        if b and b in classes and b != a:
            out.setdefault((kind, a, b, via), {"from": a, "to": b, "kind": kind, "via": via, "evidence": [loc]})

    for cid, c in sorted(classes.items()):
        scope = _scope(c)
        for b in c["bases"]:
            add("inherits", cid, b["id"], "", c["loc"])
        for f in c["fields"]:
            rec = f["type"]
            if rec["holding"] == "container":
                for name in _IDENT.findall(rec["text"]):
                    add("aggregates", cid, index.resolve_type(name, scope), f["name"], f["loc"])
            else:
                add(_FIELD_REL[rec["holding"]], cid, index.resolve_type(rec["text"], scope), f["name"], f["loc"])
        # a class already owned / pointed at / inherited needs no extra `uses` line on the same pair
        used = {b for (_k, a, b, _v) in out if a == cid}
        for m in c["methods"]:
            for text in m["params"] + ([m["returnType"]["text"]] if m["returnType"] else []):
                target = index.resolve_type(text, scope)
                if target and target not in used:
                    used.add(target)
                    add("uses", cid, target, "", m["loc"])
    return list(out.values())
