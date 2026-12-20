"""Proposed districts for the blocks no district claims: folders first, then the density of the trains.

WHAT : `propose_districts(extracted, existing)` returns NEW `designed.districts` entries (status `proposed`,
       author `script`) covering every module of the extracted layer that no existing district holds.
       Existing districts are never touched, renamed or emptied: they are the human's (or an agent's) work.
WHY  : the first zoom level of the map is the district. A project extracted for the first time has none, and
       287 loose blocks are unreadable; a proposal the human can validate, rename or redraw is the start.
HOW  : 1. FOLDERS: a block's folder group is the parent of its module directory (`src/modules/Dock` ->
          `src/modules`, `benches/Store` -> `benches`). Two blocks of different folder groups never share a
          district (tests never land among the game's modules).
       2. DENSITY: inside a folder group, greedy modularity agglomeration on the trains between blocks
          (weight = number of flows, both directions, every carrier kind): merge the pair of communities with
          the best modularity gain, as long as the result keeps at most MAX_SIZE blocks (the rule of 15 with
          room for the district title). Deterministic: ties broken by name.
       3. LEFTOVERS: a block with no train inside its folder group joins the community it talks to most
          (if any has room); the truly isolated ones are packed alphabetically in groups of MAX_SIZE.
       Ids: `district:auto-<hub>` where the hub is the most connected block (made unique if needed), so a
       re-run on the same code proposes the same ids.
"""
from __future__ import annotations

import collections
import posixpath
import re

MAX_SIZE = 12


def _folder_group(unit: dict) -> str:
    module_dir = posixpath.dirname(unit["origin"]["file"])
    return posixpath.dirname(module_dir) or module_dir or "."


def _short(module: str) -> str:
    return re.sub(r"Module$", "", module) or module


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"


def _cluster(nodes: list[str], weight: dict[tuple[str, str], int]) -> list[list[str]]:
    """Greedy modularity agglomeration capped at MAX_SIZE blocks per community."""
    comm = {n: frozenset([n]) for n in nodes}          # representative -> members
    total = sum(weight.values()) or 1
    degree = collections.Counter()
    for (a, b), w in weight.items():
        degree[a] += w
        degree[b] += w

    def links(x: frozenset, y: frozenset) -> int:
        return sum(weight.get((min(a, b), max(a, b)), 0) for a in x for b in y)

    while True:
        best = None
        reps = sorted(comm)
        deg = {r: sum(degree[n] for n in comm[r]) for r in reps}
        for i, r in enumerate(reps):
            for s in reps[i + 1:]:
                if len(comm[r]) + len(comm[s]) > MAX_SIZE:
                    continue
                l = links(comm[r], comm[s])
                if not l:
                    continue
                gain = l / total - deg[r] * deg[s] / (2 * total * total)
                if gain > 0 and (best is None or gain > best[0]):
                    best = (gain, r, s)
        if best is None:
            break
        _, r, s = best
        comm[r] = comm[r] | comm.pop(s)

    groups = [sorted(m) for m in comm.values()]
    singles = sorted(g[0] for g in groups if len(g) == 1)
    groups = [g for g in groups if len(g) > 1]
    lonely = []
    for n in singles:   # a block alone after merging joins the group it talks to most, if that group has room
        scored = sorted(((links(frozenset([n]), frozenset(g)), i) for i, g in enumerate(groups)
                         if len(g) < MAX_SIZE), key=lambda t: (-t[0], t[1]))
        if scored and scored[0][0] > 0:
            groups[scored[0][1]].append(n)
        else:
            lonely.append(n)
    for i in range(0, len(lonely), MAX_SIZE):
        groups.append(lonely[i:i + MAX_SIZE])
    return [sorted(g) for g in groups]


def propose_districts(extracted: dict, existing: list[dict], folder_of=None) -> list[dict]:
    """New proposed districts for the blocks `existing` leaves alone.

    `folder_of(unit) -> folder group` overrides the default (parent of the directory of the block's origin file):
    an adapter whose blocks ARE directories knows each block's directory better than any of its files does."""
    folder_of = folder_of or _folder_group
    taken = {m for d in existing for m in d["members"]}
    used_ids = {d["id"] for d in existing}
    modules = {u["id"]: u for u in extracted["units"] if u["kind"] == "module" and u["id"] not in taken}
    if not modules:
        return []
    port_unit = {p["id"]: p["unit"] for p in extracted["ports"]}
    weight = collections.Counter()
    for f in extracted["flows"]:
        a, b = port_unit[f["from"]], port_unit[f["to"]]
        if a in modules and b in modules and a != b:
            weight[(min(a, b), max(a, b))] += 1
    by_folder = collections.defaultdict(list)
    for mid, u in modules.items():
        by_folder[folder_of(u)].append(mid)

    out = []
    for folder in sorted(by_folder):
        nodes = sorted(by_folder[folder])
        local = {k: w for k, w in weight.items() if k[0] in nodes and k[1] in nodes}
        for group in sorted(_cluster(nodes, local), key=lambda g: g[0]):
            inner = {k: w for k, w in local.items() if k[0] in group and k[1] in group}
            deg = collections.Counter()
            for (a, b), w in inner.items():
                deg[a] += w
                deg[b] += w
            ranked = sorted(group, key=lambda m: (-deg[m], m))
            names = [_short(modules[m]["name"]) for m in ranked]   # the block's display name (= its id for GroveEngine)
            if inner:
                name = " · ".join(names[:2]) + (f" +{len(names) - 2}" if len(names) > 2 else "")
            else:
                name = f"{folder} · {names[0] if len(names) == 1 else names[0] + '…' + sorted(names)[-1]}"
            did, n = f"district:auto-{_slug(names[0])}", 2
            while did in used_ids:
                did, n = f"district:auto-{_slug(names[0])}-{n}", n + 1
            used_ids.add(did)
            out.append({"id": did, "name": name,
                        "summary": f"Proposé par script : {len(group)} bloc(s) de {folder}, "
                                   f"{sum(inner.values())} train(s) entre eux.",
                        "status": "proposed", "author": "script", "members": group})
    return out
