"""Which block owns a class: a cascade of rules, strongest first, each one named.

WHAT : `class_owners(gm, header_producers)` returns an `Owners` record: class id -> module, the RULE that
       attached it, and the classes left unattached on purpose (owned by two blocks at once).
WHY  : grove-map/3 gives a module to a class only when its FILE sits in the module directory. In a real code
       base most of the code may live in shared `src/*.h` files (90 % of the classes came without a block on
       the first one measured); phase 0 deduced some through composition only, which left a packet's payload
       struct in the TEST module that composes it, and classes nested in a block's class nowhere.
HOW  : each rule only attaches classes no earlier rule attached, and only to ONE candidate block — two
       candidates at the same rule means "shared", and a shared class stays outside every block (drawing it
       inside one of them would be a lie). After each rule, ownership spreads through composition and
       nesting (`propagate`). Rules, in order:
         1. declared      — grove-map says the module (its file is in the module directory);
         2. composition   — owned / composed / aggregated by a class of exactly one block (breadth first);
            nested        — a nested class lives in the block of its outer class (spread with composition);
         3. include       — declared in a header that exactly one production block includes;
         4. carrier-header — declared in the header that names carriers mostly produced by one block
            (DockTopics.h names dock.* -> DockModule);
         5. association   — used / associated by classes of exactly one block;
         6. secondary     — what is left may be owned by a test / bench module (they come last: a test that
            composes a production struct must not steal it from the production block).
       Test / bench modules are "secondary": a module whose directory starts with one of SECONDARY_DIRS.
"""
from __future__ import annotations

import collections
from collections.abc import Iterable
from dataclasses import dataclass, field

SECONDARY_DIRS = ("benches", "bench", "tests", "test", "testing")
_OWNING = ("composes", "owns", "aggregates")
_LINKING = ("uses", "associates")


def is_secondary(module: dict) -> bool:
    return module.get("dir", "").replace("\\", "/").split("/")[0].lower() in SECONDARY_DIRS


@dataclass
class Owners:
    owner: dict[str, str] = field(default_factory=dict)     # class id -> module id
    rule: dict[str, str] = field(default_factory=dict)      # class id -> rule that attached it
    shared: set[str] = field(default_factory=set)           # reached by two blocks: left outside on purpose

    def attachment(self, cid: str) -> str:
        return "declared" if self.rule.get(cid) == "declared" else "deduced"


def _outer_of(cid: str, c: dict, classes: dict) -> str | None:
    """Outer class of a nested class: grove-map's `outer`, else the id prefix when it is a class."""
    if c.get("outer") in classes:
        return c["outer"]
    prefix = cid.rsplit("::", 1)[0] if "::" in cid else None
    return prefix if prefix in classes else None


def class_owners(gm: dict, header_producers: dict[str, collections.Counter] | None = None) -> Owners:
    modules = {m["id"]: m for m in gm["modules"]}
    production = {mid for mid, m in modules.items() if not is_secondary(m)}
    classes = {c["id"]: c for c in gm["classes"]}
    res = Owners()

    spread = collections.defaultdict(list)       # class -> classes it owns or nests (the propagation edges)
    for r in gm["classRelations"]:
        if r["kind"] in _OWNING and not r.get("external") and r["to"] in classes:
            spread[r["from"]].append((r["to"], "composition"))
    for cid, c in classes.items():
        outer = _outer_of(cid, c, classes)
        if outer:
            spread[outer].append((cid, "nested"))

    def free(cid: str) -> bool:
        return cid in classes and cid not in res.owner and cid not in res.shared

    def attach(cid: str, mid: str, rule: str) -> None:
        res.owner[cid], res.rule[cid] = mid, rule

    def propagate(frontier: Iterable[str], allowed: set[str], label: str | None = None) -> None:
        """Breadth first from attached classes; a class reached by two blocks at the same depth is shared.

        `label` names the rule for every class attached here (else composition / nested, per edge)."""
        frontier = sorted(frontier)
        while frontier:
            reach = collections.defaultdict(dict)    # class -> {module: rule}
            for cid in frontier:
                for to, rule in spread[cid]:
                    if free(to) and res.owner[cid] in allowed:
                        reach[to].setdefault(res.owner[cid], rule)
            frontier = []
            for to in sorted(reach):
                if len(reach[to]) == 1:
                    (mid, rule), = reach[to].items()
                    attach(to, mid, label or rule)
                    frontier.append(to)
                else:
                    res.shared.add(to)

    # 1. declared, then 2. composition / nesting — production blocks first
    for cid, c in classes.items():
        if c["module"] in modules:
            attach(cid, c["module"], "declared")
    propagate([c for c in res.owner if res.owner[c] in production], production)

    def by_candidates(candidates: dict[str, set[str]], rule: str) -> None:
        newly = []
        for cid in sorted(candidates):
            mods = candidates[cid] & production
            if free(cid) and len(mods) == 1:
                attach(cid, next(iter(mods)), rule)
                newly.append(cid)
        propagate(newly, production)

    # 3. include: the header is included by exactly one production block
    includers = collections.defaultdict(set)
    for mid in production:
        for inc in modules[mid].get("includes", ()):
            if inc.get("resolved"):
                includers[inc["resolved"]].add(mid)
    by_candidates({cid: includers.get(c["loc"]["file"], set()) for cid, c in classes.items()}, "include")

    # 4. carrier-header: the header names carriers mostly produced by one block (strict majority)
    if header_producers:
        cand = {}
        for cid, c in classes.items():
            counts = header_producers.get(c["loc"]["file"])
            if counts:
                (mid, n), = counts.most_common(1)
                if n * 2 > sum(counts.values()):
                    cand[cid] = {mid}
        by_candidates(cand, "carrier-header")

    # 5. association: used / associated by the classes of exactly one block (both directions of the link)
    users = collections.defaultdict(set)
    for r in gm["classRelations"]:
        if r["kind"] in _LINKING and not r.get("external"):
            for a, b in ((r["from"], r["to"]), (r["to"], r["from"])):
                if a in res.owner:
                    users[b].add(res.owner[a])
    by_candidates(users, "association")

    # 6. secondary: test / bench modules may own what nothing in production owns
    propagate([c for c in res.owner if res.owner[c] not in production], set(modules) - production, "secondary")
    return res
