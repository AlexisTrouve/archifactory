"""Phase 4 — chain candidates: from a starting element, what the extracted graph says is nearby.

WHAT : archifactory.chains_explore.candidates(extracted, starts, ...) walks the extracted graph (flows, stations,
       station sites, calls, ownership and containment) both ways from one or more starting elements, with explicit
       bounds (distance, result count, fan-out per element), and returns a ranked list — distance, then link kind,
       then id — each candidate with its anchor file:line + symbol.
WHY  : a script cannot trace « deliver fresh bread », but it can say what is reachable and how; the agent chooses among
       these candidates instead of reading the whole model. Determinism lets a proposal be replayed and compared.
HOW  : the public bakery example (5 blocks, every link kind present).
"""
from __future__ import annotations

import random

import pytest

from archifactory import ops as O
from archifactory.chains_explore import LIMITS, candidates

FLOUR = "view:mill.flour"
BAKE, MILL_PROCESS = "member:bakery::OvenModule::bake", "member:bakery::MillModule::process"
OVEN_IN, MILL_OUT = "port:OvenModule/in/view:mill.flour", "port:MillModule/out/view:mill.flour"


def by_id(res: dict) -> dict:
    return {c["element"]: c for c in res["candidates"]}


def test_both_ways_from_a_carrier_ranked_by_distance_then_link(bakery):
    res = candidates(bakery["extracted"], [FLOUR])
    got = by_id(res)
    assert FLOUR not in got, "a start is not its own candidate"
    assert got[OVEN_IN]["distance"] == 1 and got[OVEN_IN]["direction"] == "aval" and got[OVEN_IN]["link"] == "station"
    assert got[MILL_OUT]["distance"] == 1 and got[MILL_OUT]["direction"] == "amont"
    assert got[BAKE]["distance"] == 2 and got[BAKE]["direction"] == "aval" and got[BAKE]["link"] == "site"
    assert got[BAKE]["path"] == [FLOUR, OVEN_IN, BAKE] and got[BAKE]["via"] == OVEN_IN
    assert got[MILL_PROCESS]["distance"] == 2 and got[MILL_PROCESS]["direction"] == "amont"
    assert got[BAKE]["block"] == "module:OvenModule" and got[BAKE]["kind"] == "member"
    keys = [(c["distance"], LIMITS["links"].index(c["link"]), c["element"]) for c in res["candidates"]]
    assert keys == sorted(keys)


def test_every_candidate_carries_the_anchor_a_step_would_take(bakery):
    index = O.index_extracted(bakery["extracted"])
    res = candidates(bakery["extracted"], [FLOUR], max_distance=6, limit=200)
    assert res["candidates"]
    for c in res["candidates"]:
        assert c["anchor"] == O.anchor_for(index, c["element"])["code"]
    assert by_id(res)[BAKE]["anchor"]["symbol"] == "bake"


def test_direction_filter_follows_the_trains_only_one_way(bakery):
    down = by_id(candidates(bakery["extracted"], [FLOUR], direction="downstream"))
    assert OVEN_IN in down and MILL_OUT not in down and MILL_PROCESS not in down
    assert {c["direction"] for c in down.values()} <= {"aval", "structure"}
    up = by_id(candidates(bakery["extracted"], [FLOUR], direction="upstream"))
    assert MILL_PROCESS in up and BAKE not in up


def test_calls_are_followed_from_a_member(bakery):
    got = by_id(candidates(bakery["extracted"], [BAKE], direction="downstream", max_distance=2))
    assert got["member:bakery::Shelf::put"]["link"] == "call" and got["member:bakery::Shelf::put"]["distance"] == 1
    assert got["port:OvenModule/out/packet:oven.loaves"]["distance"] == 1
    further = by_id(candidates(bakery["extracted"], [BAKE], direction="downstream", max_distance=4))
    assert further["member:bakery::ShopModule::onLoaves"]["path"] == [
        BAKE, "port:OvenModule/out/packet:oven.loaves", "flow:packet:oven.loaves/OvenModule->ShopModule",
        "port:ShopModule/in/packet:oven.loaves", "member:bakery::ShopModule::onLoaves"]


def test_several_starts_each_candidate_names_its_nearest_start(bakery):
    res = candidates(bakery["extracted"], [FLOUR, "topic:shop:sold"])
    got = by_id(res)
    assert got["member:bakery::ShopModule::sell"]["from"] == "topic:shop:sold"
    assert got[BAKE]["from"] == FLOUR
    assert res["from"] == [FLOUR, "topic:shop:sold"]


def test_kinds_filter_the_output_not_the_walk(bakery):
    res = candidates(bakery["extracted"], [FLOUR], kinds=["member"])
    assert res["candidates"] and {c["kind"] for c in res["candidates"]} == {"member"}
    assert by_id(res)[BAKE]["path"][1] == OVEN_IN, "the walk still went through the station"


def test_bounds_are_explicit_and_reported(bakery):
    full = candidates(bakery["extracted"], [FLOUR], max_distance=8, limit=200)
    small = candidates(bakery["extracted"], [FLOUR], max_distance=8, limit=3)
    assert small["candidates"] == full["candidates"][:3]
    assert small["total"] == full["total"] and small["truncated"]["results"] == full["total"] - 3
    narrow = candidates(bakery["extracted"], ["module:OvenModule"], fanout=1)
    assert narrow["truncated"]["fanout"] and narrow["truncated"]["fanout"][0]["element"] == "module:OvenModule"
    near = candidates(bakery["extracted"], [FLOUR], max_distance=1)
    assert {c["distance"] for c in near["candidates"]} == {1}
    for bad in ({"max_distance": 0}, {"max_distance": LIMITS["max_distance"] + 1}, {"limit": 0},
                {"limit": LIMITS["limit"] + 1}, {"fanout": 0}, {"direction": "sideways"}, {"kinds": ["planet"]}):
        with pytest.raises(ValueError):
            candidates(bakery["extracted"], [FLOUR], **bad)
    with pytest.raises(ValueError, match="member:bakery::Nope"):
        candidates(bakery["extracted"], ["member:bakery::Nope"])
    with pytest.raises(ValueError):
        candidates(bakery["extracted"], [])


def test_deterministic_whatever_the_order_of_the_extracted_lists(bakery):
    a = candidates(bakery["extracted"], [FLOUR], max_distance=8, limit=200)
    ex = dict(bakery["extracted"])
    rng = random.Random(7)
    for key in ("units", "carriers", "ports", "flows", "relations"):
        ex[key] = list(ex[key])
        rng.shuffle(ex[key])
    assert candidates(ex, [FLOUR], max_distance=8, limit=200) == a
