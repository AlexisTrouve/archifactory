"""GroveEngine adapter on a hand-made grove-map: ownership deduction, sites, flows, slices, stable ids."""
import random

from adapters.groveengine import convert
from archifactory import FORMAT
from archifactory.validate import validate


def _doc(extracted):
    return {"format": FORMAT, "extracted": extracted,
            "designed": {"districts": [], "layout": {"placements": [], "portSides": []}, "decisions": []},
            "chains": []}


def _by_id(items):
    return {o["id"]: o for o in items}


def test_full_conversion_validates(mini_grove_map):
    report = validate(_doc(convert(mini_grove_map)))
    assert report.errors == [] and report.warnings == []


def test_source_fingerprint(mini_grove_map):
    src = convert(mini_grove_map)["source"]
    assert src["commit"] == "abcdef1234567"           # normalised to lowercase hex
    assert src["repository"] == "mini"
    assert "scope" not in src                          # whole map: no slice


def test_ownership_is_deduced_through_composition(mini_grove_map):
    units = _by_id(convert(mini_grove_map)["units"])
    assert units["class:ns::Alpha"]["attachment"] == "declared"
    assert units["class:ns::Helper"]["parent"] == "module:Alpha"
    assert units["class:ns::Helper"]["attachment"] == "deduced"
    assert units["class:ns::Deep"]["parent"] == "module:Alpha"          # two hops: Alpha > Helper > Deep
    assert "class:ns::Shared" not in units                               # owned by Alpha AND Beta: no block


def test_overloads_share_one_stable_member_id(mini_grove_map):
    units = _by_id(convert(mini_grove_map)["units"])
    configure = units["member:ns::Alpha::configure"]
    assert configure["overloads"] == 2
    assert configure["origin"] == {"file": "src/modules/Alpha/Alpha.cpp", "line": 40, "endLine": 44}


def test_ports_flows_and_sites(mini_grove_map):
    ex = convert(mini_grove_map)
    ports, flows = _by_id(ex["ports"]), _by_id(ex["flows"])
    out = ports["port:Alpha/out/topic:a:thing"]
    assert out["direction"] == "out" and out["kind"] == "topic"
    assert out["sites"] == [{"unit": "member:ns::Alpha::process",
                             "origin": {"file": "src/modules/Alpha/Alpha.cpp", "line": 15}}]
    assert out["outsidePeers"] == ["(unattributed)"]                     # the free tool subscribing
    # the view reader site is pinned by LINE SPAN (no function name in a view edge)
    assert ports["port:Alpha/in/view:beta.state"]["sites"][0]["unit"] == "member:ns::Alpha::process"
    assert ports["port:Beta/out/view:beta.state"]["sites"][0]["unit"] == "member:ns::Beta::process"
    assert set(flows) == {"flow:topic:a:thing/Alpha->Beta", "flow:topic:a:thing/Alpha->Gamma",
                          "flow:view:beta.state/Beta->Alpha"}
    assert _by_id(ex["carriers"])["topic:a:thing"]["constant"] == "ns::kThing"
    assert {r["kind"] for r in ex["relations"]} == {"own", "inh"}         # include edges never become relations


def test_slice_keeps_offmap_peers_and_does_not_move_classes(mini_grove_map):
    full = convert(mini_grove_map)
    part = convert(mini_grove_map, ["Alpha", "Beta"])
    assert part["source"]["scope"] == {"modules": ["Alpha", "Beta"]}
    assert _by_id(part["ports"])["port:Alpha/out/topic:a:thing"]["outsidePeers"] == ["(unattributed)", "Gamma"]
    assert "flow:topic:a:thing/Alpha->Gamma" not in _by_id(part["flows"])
    # Stable ids: a unit present in both extractions is the same object under the same id.
    full_units = _by_id(full["units"])
    for uid, unit in _by_id(part["units"]).items():
        assert full_units[uid] == unit
    assert validate(_doc(part)).ok


def test_ids_do_not_depend_on_input_order(mini_grove_map):
    reference = convert(mini_grove_map)
    shuffled = dict(mini_grove_map)
    rng = random.Random(7)
    for key in ("modules", "topics", "edges", "classes", "classRelations"):
        shuffled[key] = rng.sample(mini_grove_map[key], len(mini_grove_map[key]))
    assert convert(shuffled) == reference
