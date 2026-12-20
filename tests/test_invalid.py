"""One broken document per important rule: each mutation of the valid bakery must be REJECTED.

WHAT : a table of (rule, mutation, expected message fragment). Each mutation breaks exactly one rule.
WHY  : a schema that accepts everything also passes the "examples validate" tests; only rejections prove
       the rules exist. The fragment check proves it is rejected for the RIGHT reason.
"""
import json

import pytest

from archifactory.validate import DuplicateKeyError, load, validate


def _unit(doc, uid):
    return next(u for u in doc["extracted"]["units"] if u["id"] == uid)


def _port(doc, pid):
    return next(p for p in doc["extracted"]["ports"] if p["id"] == pid)


def _anchor(doc, chain, step, i=0):
    c = next(c for c in doc["chains"] if c["id"] == chain)
    return next(s for s in c["steps"] if s["id"] == step)["anchors"][i]


TICK_OUT = "port:ClockModule/out/topic:clock:tick"


def m_port_without_direction(d):
    del _port(d, TICK_OUT)["direction"]


def m_port_unknown_direction(d):
    _port(d, TICK_OUT)["direction"] = "both"


def m_port_without_sites(d):
    _port(d, TICK_OUT)["sites"] = []


def m_step_with_empty_anchors(d):
    d["chains"][0]["steps"][0]["anchors"] = []


def m_step_without_anchors(d):
    del d["chains"][0]["steps"][0]["anchors"]


def m_anchor_without_symbol(d):
    del _anchor(d, "chain:cuire-le-pain", "tick")["code"]["symbol"]


def m_duplicate_unit_id(d):
    d["extracted"]["units"].append(dict(_unit(d, "class:bakery::Oven")))


def m_duplicate_chain_id(d):
    d["chains"][1]["id"] = d["chains"][0]["id"]


def m_duplicate_step_id(d):
    d["chains"][0]["steps"][1]["id"] = d["chains"][0]["steps"][0]["id"]


def m_index_based_id(d):
    _unit(d, "class:bakery::Oven")["id"] = "unit:3"


def m_port_id_breaks_stable_rule(d):
    port = _port(d, TICK_OUT)
    port["id"] = "port:ClockModule/out/topic:clock:tock"
    for f in d["extracted"]["flows"]:
        if f["from"] == TICK_OUT:
            f["from"] = port["id"]
    d["designed"]["layout"]["portSides"][0]["port"] = port["id"]


def m_flow_from_in_port(d):
    f = next(f for f in d["extracted"]["flows"] if f["id"].startswith("flow:view:"))
    f["from"], f["to"] = f["to"], f["from"]


def m_flow_wrong_carrier(d):
    next(f for f in d["extracted"]["flows"] if f["id"].startswith("flow:view:"))["carrier"] = "topic:clock:tick"


def m_port_kind_differs_from_carrier(d):
    _port(d, TICK_OUT)["kind"] = "view"


def m_flow_to_missing_port(d):
    d["extracted"]["flows"][0]["to"] = "port:ShopModule/in/call:bakery::Nothing"


def m_site_outside_its_block(d):
    _port(d, TICK_OUT)["sites"][0]["unit"] = "member:bakery::Oven::heat"


def m_member_without_member_kind(d):
    del _unit(d, "member:bakery::Oven::heat")["memberKind"]


def m_member_inside_module(d):
    _unit(d, "member:bakery::Oven::heat")["parent"] = "module:OvenModule"


def m_unknown_parent(d):
    _unit(d, "class:bakery::Oven")["parent"] = "module:Nowhere"


def m_origin_without_line(d):
    del _unit(d, "class:bakery::Oven")["origin"]["line"]


def m_source_without_commit(d):
    del d["extracted"]["source"]["commit"]


def m_source_commit_not_a_fingerprint(d):
    d["extracted"]["source"]["commit"] = "main"


def m_ok_anchor_on_missing_element(d):
    _anchor(d, "chain:vendre", "encaisser").update(status="ok")
    del _anchor(d, "chain:vendre", "encaisser")["reason"]


def m_broken_anchor_without_reason(d):
    del _anchor(d, "chain:vendre", "encaisser")["reason"]


def m_ok_anchor_with_reason(d):
    _anchor(d, "chain:cuire-le-pain", "tick")["reason"] = "code-gone"


def m_validated_chain_without_human(d):
    del d["chains"][0]["provenance"]["validatedBy"]


def m_chain_unknown_status(d):
    d["chains"][1]["status"] = "chosen"


def m_district_unknown_status(d):
    d["designed"]["districts"][0]["status"] = "maybe"


def m_module_in_two_districts(d):
    d["designed"]["districts"][1]["members"].append("module:OvenModule")


def m_block_placed_twice(d):
    d["designed"]["layout"]["placements"].append({"unit": "module:OvenModule", "x": 40, "y": 0})


def m_port_side_off_grid_axis(d):
    d["designed"]["layout"]["portSides"][0]["side"] = "NE"


def m_extracted_layer_missing_section(d):
    del d["extracted"]["relations"]


def m_designed_layer_missing(d):
    del d["designed"]


def m_move_decision_without_target(d):
    d["designed"]["decisions"].append({"id": "decision:bouger", "title": "x", "status": "accepted", "author": "human",
                                       "kind": "move", "about": ["class:bakery::Heater"]})


def m_move_decision_to_a_non_block(d):
    d["designed"]["decisions"].append({"id": "decision:bouger", "title": "x", "status": "accepted", "author": "human",
                                       "kind": "move", "about": ["class:bakery::Heater"], "to": "class:bakery::Oven"})


def m_decision_unknown_kind(d):
    d["designed"]["decisions"][0]["kind"] = "delete"


def m_placement_free_false(d):
    d["designed"]["layout"]["placements"][-1]["free"] = False


CASES = [
    (m_port_without_direction, "'direction' is a required property"),
    (m_port_unknown_direction, "'both' is not one of"),
    (m_port_without_sites, "should be non-empty"),
    (m_step_with_empty_anchors, "should be non-empty"),
    (m_step_without_anchors, "'anchors' is a required property"),
    (m_anchor_without_symbol, "'symbol' is a required property"),
    (m_duplicate_unit_id, "duplicate id 'class:bakery::Oven'"),
    (m_duplicate_chain_id, "duplicate id 'chain:cuire-le-pain'"),
    (m_duplicate_step_id, "duplicate step id"),
    (m_index_based_id, "does not match"),
    (m_port_id_breaks_stable_rule, "stable id rule"),
    (m_flow_from_in_port, "must go from an out-port to an in-port"),
    (m_flow_wrong_carrier, "both ports must carry"),
    (m_port_kind_differs_from_carrier, "but carrier is a topic"),
    (m_flow_to_missing_port, "does not exist"),
    (m_site_outside_its_block, "is not inside module:ClockModule"),
    (m_member_without_member_kind, "'memberKind' is a required property"),
    (m_member_inside_module, "does not match '^class:'"),
    (m_unknown_parent, "parent 'module:Nowhere' does not exist"),
    (m_origin_without_line, "'line' is a required property"),
    (m_source_without_commit, "'commit' is a required property"),
    (m_source_commit_not_a_fingerprint, "does not match"),
    (m_ok_anchor_on_missing_element, "marked ok but the element is not extracted"),
    (m_broken_anchor_without_reason, "'reason' is a required property"),
    (m_ok_anchor_with_reason, "should not be valid"),
    (m_validated_chain_without_human, "'validatedBy' is a required property"),
    (m_chain_unknown_status, "'chosen' is not one of"),
    (m_district_unknown_status, "'maybe' is not one of"),
    (m_module_in_two_districts, "belongs to two districts"),
    (m_block_placed_twice, "placed twice"),
    (m_port_side_off_grid_axis, "'NE' is not one of"),
    (m_extracted_layer_missing_section, "'relations' is a required property"),
    (m_designed_layer_missing, "'designed' is a required property"),
    (m_move_decision_without_target, "'to' is a required property"),
    (m_move_decision_to_a_non_block, "does not match '^module:'"),
    (m_decision_unknown_kind, "'delete' is not one of"),
    (m_placement_free_false, "True was expected"),
]


@pytest.mark.parametrize("mutate, fragment", CASES, ids=[c[0].__name__[2:] for c in CASES])
def test_invalid_document_is_rejected(bakery, mutate, fragment):
    mutate(bakery)
    report = validate(bakery)
    assert not report.ok, f"{mutate.__name__} was accepted"
    assert any(fragment in e for e in report.errors), report.errors


def test_duplicate_json_key_is_rejected_on_load(tmp_path, bakery):
    # json.load keeps the last of two equal keys silently; a pasted block must not vanish unnoticed.
    text = json.dumps(bakery)
    text = text.replace('"format": "archifactory/0"', '"format": "archifactory/0", "format": "archifactory/0"', 1)
    path = tmp_path / "dup.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(DuplicateKeyError):
        load(path)


def test_dangling_designed_reference_is_a_warning_not_an_error(bakery):
    # The code may be mid-refactor: designed work is kept and flagged, never refused.
    bakery["designed"]["districts"][1]["members"].append("module:GoneModule")
    report = validate(bakery)
    assert report.ok
    assert any("module:GoneModule" in w for w in report.warnings)


def test_phase3_shapes_are_valid(bakery):
    """Phase 3 (edit journal): a district or a chain may be empty while it is drawn; a class may be placed freely;
    a decision says what it changes and marks what is gone."""
    bakery["designed"]["districts"][1]["members"] = []
    bakery["chains"].append({"id": "chain:en-cours", "name": "En cours", "status": "proposed",
                             "provenance": {"proposedBy": "human"}, "steps": []})
    bakery["designed"]["layout"]["placements"].append({"unit": "class:bakery::Heater", "x": 3, "y": 9, "free": True})
    bakery["designed"]["decisions"].append({"id": "decision:bouger", "title": "x", "status": "accepted", "author": "human",
                                            "kind": "move", "about": ["class:bakery::Heater"], "to": "module:MillModule",
                                            "gone": ["class:bakery::Heater"]})
    assert validate(bakery).errors == []
