"""Chain candidates: what the extracted graph says lies near a starting element (phase 4).

WHAT : `candidates(extracted, starts, max_distance, limit, fanout, direction, kinds)` walks the extracted layer as a
       graph and returns the elements reachable from the starts, ranked by distance, then link kind, then id; each
       with the anchor a chain step would take (file:line + symbol, archifactory.ops.anchor_for), the start it is
       nearest to, the element it was reached from and the whole path.
WHY  : the split of the chain work: a script cannot trace « deliver fresh bread » (it does not know what feeding
       means), but it can say what the code links to a starting point and how; an agent then CHOOSES, orders and
       names the steps among those candidates, and the human validates. A deterministic, bounded walk keeps the
       agent's reading small (never the whole model) and makes a proposal reproducible.
HOW  : nodes are extracted ids (units, carriers, stations, trains); edges are typed links, each with a cost:
         flow     station out -> train -> station in                         (1)
         carried  carrier <-> train                                          (1)
         station  station out -> carrier -> station in                       (1)
         site     member that writes -> station out ; station in -> member that reads   (1)
         call     relation `call`, caller -> callee                          (1)
         member   member <-> its class (or function <-> nothing: functions sit in blocks)  (1)
         own, agg ownership relations ; uses, assoc, inh other UML relations (2)
         block    class / function / station <-> its block                    (2)
       The first five are DIRECTED (the way the data or the call goes): `direction` "downstream" follows them
       forward only, "upstream" backward only, "both" either way; the structural links are always walked both ways.
       A Dijkstra from all the starts at once (distance = sum of link costs, bounded by max_distance); ties are
       broken by hops, link rank and id, and every adjacency list is sorted, so the result does not depend on the
       order of the extracted lists. `fanout` caps the neighbours expanded from one element (a block with 300
       stations would flood the walk); every cut is reported, as are the results beyond `limit`.
"""
from __future__ import annotations

import heapq

from archifactory import ids
from archifactory import ops as O

# link kind -> (cost, directed). The order of this table is the tie-break rank (« type de lien »).
LINK_COST = {"flow": (1, True), "carried": (1, False), "station": (1, True), "site": (1, True), "call": (1, True),
             "member": (1, False), "own": (2, False), "agg": (2, False), "uses": (2, False), "assoc": (2, False),
             "inh": (2, False), "block": (2, False)}
KINDS = ("module", "class", "function", "member", "carrier", "port", "flow")
DIRECTIONS = ("both", "downstream", "upstream")
LIMITS = {"max_distance": 8, "limit": 200, "fanout": 200, "starts": 16, "links": list(LINK_COST),
          "defaults": {"max_distance": 4, "limit": 40, "fanout": 40, "direction": "both"}}
FANOUT_REPORT = 20                      # cut elements listed in the answer (the count is always exact)


def element_kind(eid: str) -> str:
    prefix = eid.split(":", 1)[0]
    if prefix in ids.CARRIER_KINDS:
        return "carrier"
    return prefix


def _graph(extracted: dict) -> dict[str, list[tuple]]:
    """id -> sorted [(cost, rank, neighbour, link, forward)]: `forward` True when the edge goes the way of the data."""
    adj: dict[str, list[tuple]] = {}
    rank = {k: i for i, k in enumerate(LINK_COST)}

    def edge(a: str, b: str, link: str) -> None:
        cost, _ = LINK_COST[link]
        adj.setdefault(a, []).append((cost, rank[link], b, link, True))
        adj.setdefault(b, []).append((cost, rank[link], a, link, False))

    units = {u["id"]: u for u in extracted["units"]}
    for u in units.values():
        adj.setdefault(u["id"], [])
        parent = u.get("parent")
        if parent:
            edge(u["id"], parent, "member" if u["kind"] == "member" else "block")
    for c in extracted["carriers"]:
        adj.setdefault(c["id"], [])
    for p in extracted["ports"]:
        edge(p["id"], p["unit"], "block")
        if p["direction"] == "out":
            edge(p["id"], p["carrier"], "station")
        else:
            edge(p["carrier"], p["id"], "station")
        for unit in sorted({s["unit"] for s in p["sites"]}):
            if p["direction"] == "out":
                edge(unit, p["id"], "site")
            else:
                edge(p["id"], unit, "site")
    for f in extracted["flows"]:
        edge(f["from"], f["id"], "flow")
        edge(f["id"], f["to"], "flow")
        edge(f["carrier"], f["id"], "carried")
    for r in extracted["relations"]:
        if r["kind"] in LINK_COST and r["from"] in units and r["to"] in units:
            edge(r["from"], r["to"], r["kind"])
    for eid in adj:
        adj[eid] = sorted(set(adj[eid]))
    return adj


def block_of(index: dict, eid: str) -> str | None:
    """The block an element is drawn in: a unit's ancestor module, a station's unit, a train's source block."""
    obj = index.get(eid)
    if obj is None:
        return None
    if eid.startswith("flow:"):
        return block_of(index, obj["from"])
    if eid.startswith("port:"):
        return obj["unit"]
    seen = 0
    while obj is not None and obj.get("kind") != "module" and seen < 16:
        obj, seen = index.get(obj.get("parent") or ""), seen + 1
    return obj["id"] if obj is not None and obj.get("kind") == "module" else None


def _check(starts, max_distance, limit, fanout, direction, kinds, index) -> None:
    if not isinstance(starts, list) or not 1 <= len(starts) <= LIMITS["starts"]:
        raise ValueError(f"start : 1 à {LIMITS['starts']} éléments attendus")
    for name, value, top in (("max_distance", max_distance, LIMITS["max_distance"]), ("limit", limit, LIMITS["limit"]),
                             ("fanout", fanout, LIMITS["fanout"])):
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= top:
            raise ValueError(f"{name} doit être un entier entre 1 et {top} (reçu {value!r})")
    if direction not in DIRECTIONS:
        raise ValueError(f"direction : {', '.join(DIRECTIONS)} (reçu {direction!r})")
    if kinds is not None and (not isinstance(kinds, list) or not kinds or any(k not in KINDS for k in kinds)):
        raise ValueError(f"kinds : liste parmi {', '.join(KINDS)} (reçu {kinds!r})")
    missing = [s for s in starts if s not in index]
    if missing:
        raise ValueError("élément(s) de départ introuvable(s) dans l'extraction : " + ", ".join(map(str, missing)))


def _direction(path_dirs: list[bool | None]) -> str:
    directed = [d for d in path_dirs if d is not None]
    if not directed:
        return "structure"
    if all(directed):
        return "aval"
    if not any(directed):
        return "amont"
    return "mixte"


def candidates(extracted: dict, starts: list[str], max_distance: int = 4, limit: int = 40, fanout: int = 40,
               direction: str = "both", kinds: list[str] | None = None) -> dict:
    """Ranked candidates around `starts` (see the module doc). Raises ValueError on a bound out of range or an
    unknown start — the message names it."""
    index = O.index_extracted(extracted)
    _check(starts, max_distance, limit, fanout, direction, kinds, index)
    adj = _graph(extracted)

    # Dijkstra from every start at once; the key (distance, hops, rank, id) makes the order total
    best: dict[str, tuple] = {}
    heap = [(0, 0, -1, s, s, None, None) for s in sorted(set(starts))]
    heapq.heapify(heap)
    info: dict[str, dict] = {}
    cut: dict[str, int] = {}
    while heap:
        dist, hops, rank, eid, origin, prev, link_dir = heapq.heappop(heap)
        if eid in best:
            continue
        best[eid] = (dist, hops, rank)
        link, forward = link_dir if link_dir else (None, None)
        parent = info.get(prev)
        info[eid] = {"from": origin, "via": prev, "link": link,
                     "path": (parent["path"] if parent else []) + [eid],
                     "dirs": (parent["dirs"] if parent else []) + ([forward if LINK_COST[link][1] else None] if link else [])}
        allowed = []
        for cost, r, nb, lk, fwd in adj.get(eid, ()):
            if LINK_COST[lk][1] and direction != "both" and fwd != (direction == "downstream"):
                continue
            if dist + cost > max_distance or nb in best:
                continue
            allowed.append((cost, r, nb, lk, fwd))
        if len(allowed) > fanout:
            cut[eid] = len(allowed) - fanout
            allowed = allowed[:fanout]
        for cost, r, nb, lk, fwd in allowed:
            heapq.heappush(heap, (dist + cost, hops + 1, r, nb, origin, eid, (lk, fwd)))

    found = []
    for eid, (dist, hops, rank) in best.items():
        if eid in starts:
            continue
        kind = element_kind(eid)
        if kinds is not None and kind not in kinds:
            continue
        it = info[eid]
        obj = index.get(eid, {})
        found.append({"element": eid, "kind": obj.get("kind") if kind in ("module", "class", "function", "member") else kind,
                      "name": O.element_title(index, eid), "block": block_of(index, eid),
                      "distance": dist, "hops": hops, "link": it["link"], "direction": _direction(it["dirs"]),
                      "from": it["from"], "via": it["via"], "path": it["path"],
                      "anchor": O.anchor_for(index, eid)["code"]})
    found.sort(key=lambda c: (c["distance"], LIMITS["links"].index(c["link"]), c["element"]))
    cut_list = [{"element": e, "dropped": n} for e, n in sorted(cut.items(), key=lambda x: (best[x[0]], x[0]))]
    return {"from": list(starts),
            "params": {"max_distance": max_distance, "limit": limit, "fanout": fanout, "direction": direction,
                       "kinds": kinds},
            "total": len(found), "candidates": found[:limit],
            "truncated": {"results": max(0, len(found) - limit), "fanout": cut_list[:FANOUT_REPORT],
                          "fanout_elements": len(cut_list)}}
