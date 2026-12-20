"""Validation of an archifactory document: JSON Schema first, then the rules a schema cannot say.

WHAT : `validate(doc)` returns a Report of errors (the document is wrong) and warnings (the document is
       legal but something needs a look: a designed reference that no longer resolves, an anchor not
       re-checked against the current extraction).
WHY  : JSON Schema 2020-12 checks shapes, not graphs. It cannot say "ids are unique across the file",
       "a flow goes from an OUT port to an IN port of the same carrier", or "an anchor marked ok points at
       something that exists". Those are the rules that keep the drawing honest, so they live here, once.
HOW  : one pass builds an index of every id; each rule is a small function appending messages. The
       designed layer may dangle (code mid-refactor) -> warning; the extracted layer may not -> error.
       CLI: `python -m archifactory.validate FILE...` exits 1 on any error.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from . import SCHEMA_PATH


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class DuplicateKeyError(ValueError):
    """Raised when a JSON object repeats a key: json.load would silently keep the last one."""


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise DuplicateKeyError(f"duplicate JSON key {key!r}")
        seen[key] = value
    return seen


def load(path: str | Path) -> dict:
    """Read a document, refusing duplicate keys (a hand edit that pasted a block twice)."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh, object_pairs_hook=_no_duplicate_keys)


_validator: Draft202012Validator | None = None


def schema_validator() -> Draft202012Validator:
    global _validator
    if _validator is None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        _validator = Draft202012Validator(schema, format_checker=FormatChecker())
    return _validator


def validate(doc: dict) -> Report:
    report = Report()
    for err in sorted(schema_validator().iter_errors(doc), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "<root>"
        report.errors.append(f"schema: {where}: {err.message}")
    if report.errors:
        # The graph rules assume the shapes are right; running them on a malformed doc only adds noise.
        return report
    _check_graph(doc, report)
    return report


def _check_graph(doc: dict, report: Report) -> None:
    ex = doc["extracted"]
    err, warn = report.errors.append, report.warnings.append

    # ---- 1. ids unique across the WHOLE document (anchors may target any extracted id) ----
    index: dict[str, dict] = {}
    def register(obj: dict, where: str) -> None:
        if obj["id"] in index:
            err(f"duplicate id {obj['id']!r} ({where})")
        else:
            index[obj["id"]] = obj
    for section in ("units", "carriers", "ports", "flows", "relations"):
        for obj in ex[section]:
            register(obj, f"extracted.{section}")
    for d in doc["designed"]["districts"]:
        register(d, "designed.districts")
    for d in doc["designed"]["decisions"]:
        register(d, "designed.decisions")
    for c in doc["chains"]:
        register(c, "chains")
        step_ids = [s["id"] for s in c["steps"]]
        for sid in {s for s in step_ids if step_ids.count(s) > 1}:
            err(f"duplicate step id {sid!r} in {c['id']}")

    def kind_of(i: str) -> str | None:
        o = index.get(i)
        return o.get("kind") if o else None

    # ---- 2. unit tree: parents exist and nest the zoom levels module > class > member ----
    allowed_parent = {"module": set(), "class": {"module", "class"}, "function": {"module"}, "member": {"class"}}
    for u in ex["units"]:
        p = u["parent"]
        if p is None:
            continue
        pk = kind_of(p)
        if pk is None:
            err(f"unit {u['id']}: parent {p!r} does not exist")
        elif pk not in allowed_parent[u["kind"]]:
            err(f"unit {u['id']}: a {u['kind']} cannot sit inside a {pk}")

    def block_of(unit: str) -> str | None:
        """Walk up to the module that contains a unit (None when it is outside every block)."""
        seen = set()
        while unit and unit not in seen:
            seen.add(unit)
            o = index.get(unit)
            if o is None or o.get("kind") not in ("module", "class", "function", "member"):
                return None
            if o["kind"] == "module":
                return unit
            unit = o["parent"]
        return None

    # ---- 3. carriers / ports / flows: typed, directed, consistent ----
    carriers = {c["id"]: c for c in ex["carriers"]}
    for p in ex["ports"]:
        if kind_of(p["unit"]) != "module":
            err(f"port {p['id']}: unit {p['unit']!r} is not an extracted module")
        car = carriers.get(p["carrier"])
        if car is None:
            err(f"port {p['id']}: carrier {p['carrier']!r} does not exist")
        elif car["kind"] != p["kind"]:
            err(f"port {p['id']}: kind {p['kind']} but carrier is a {car['kind']}")
        expected = f"port:{p['unit'][len('module:'):]}/{p['direction']}/{p['carrier']}"
        if p["id"] != expected:
            err(f"port {p['id']}: id must be {expected!r} (stable id rule)")
        for s in p["sites"]:
            if kind_of(s["unit"]) is None:
                err(f"port {p['id']}: site unit {s['unit']!r} does not exist")
            elif block_of(s["unit"]) != p["unit"]:
                err(f"port {p['id']}: site unit {s['unit']!r} is not inside {p['unit']}")
    ports = {p["id"]: p for p in ex["ports"]}
    for f in ex["flows"]:
        a, b = ports.get(f["from"]), ports.get(f["to"])
        if a is None or b is None:
            err(f"flow {f['id']}: port {f['from'] if a is None else f['to']!r} does not exist")
            continue
        if a["direction"] != "out" or b["direction"] != "in":
            err(f"flow {f['id']}: must go from an out-port to an in-port")
        if not (a["carrier"] == b["carrier"] == f["carrier"]):
            err(f"flow {f['id']}: both ports must carry {f['carrier']}")
        if not (a["kind"] == b["kind"] == f["kind"]):
            err(f"flow {f['id']}: kind mismatch between flow and ports")
        if a["unit"] == b["unit"]:
            err(f"flow {f['id']}: a train never leaves and enters the same block")
    for r in ex["relations"]:
        for end in (r["from"], r["to"]):
            if kind_of(end) not in ("class", "function", "member"):
                err(f"relation {r['id']}: end {end!r} is not an extracted class/function/member")

    # ---- 4. designed layer: may dangle (warning) but never contradicts itself (error) ----
    designed = doc["designed"]
    owner: dict[str, str] = {}
    for d in designed["districts"]:
        for m in d["members"]:
            if kind_of(m) != "module":
                warn(f"district {d['id']}: {m!r} is not an extracted module (dangling)")
            if m in owner:
                err(f"{m} belongs to two districts: {owner[m]} and {d['id']}")
            owner[m] = d["id"]
    placed = set()
    for pl in designed["layout"]["placements"]:
        if pl["unit"] in placed:
            err(f"layout: {pl['unit']} placed twice")
        placed.add(pl["unit"])
        if kind_of(pl["unit"]) is None:
            warn(f"layout: {pl['unit']} is not extracted any more (dangling placement kept)")
    sided = set()
    for ps in designed["layout"]["portSides"]:
        if ps["port"] in sided:
            err(f"layout: port {ps['port']} given two sides")
        sided.add(ps["port"])
        if ps["port"] not in ports:
            warn(f"layout: port {ps['port']} is not extracted any more (dangling side kept)")
    for pin in designed["layout"].get("pins", []):
        if pin not in index:
            warn(f"layout: pin {pin!r} is not extracted any more")
    for dec in designed["decisions"]:
        for ref in dec["about"]:
            if ref not in index:
                warn(f"decision {dec['id']}: {ref!r} does not resolve")

    # ---- 5. chains: an anchor marked ok MUST resolve; anchors should be checked at this extraction ----
    commit = ex["source"]["commit"]
    extracted_ids = {o["id"] for s in ("units", "carriers", "ports", "flows", "relations") for o in ex[s]}
    for c in doc["chains"]:
        for s in c["steps"]:
            for a in s["anchors"]:
                where = f"{c['id']}/{s['id']} -> {a['element']}"
                if a["status"] == "ok" and a["element"] not in extracted_ids:
                    err(f"anchor {where}: marked ok but the element is not extracted (should be broken)")
                if a["checkedAt"] != commit:
                    warn(f"anchor {where}: checked at {a['checkedAt']}, extraction is {commit} (re-check needed)")


def main(argv: list[str]) -> int:
    worst = 0
    for path in argv:
        try:
            rep = validate(load(path))
        except DuplicateKeyError as exc:
            rep = Report(errors=[str(exc)])
        for w in rep.warnings:
            print(f"{path}: warning: {w}")
        for e in rep.errors:
            print(f"{path}: error: {e}")
        print(f"{path}: {'OK' if rep.ok else 'INVALID'} ({len(rep.errors)} errors, {len(rep.warnings)} warnings)")
        worst = worst or (0 if rep.ok else 1)
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
