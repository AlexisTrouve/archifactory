"""Phase 2 — complete GroveEngine extraction on the synthetic `harbor` project (tests/fixtures/harbor).

WHAT : one test per gap grove-map/3 leaves (packets, direct calls between blocks, views read outside a module
       file, classes only linked by association or nesting, free functions, payloads stolen by test modules),
       plus the proposed districts and the single CLI entry point with re-extraction.
WHY  : each gap broke something real on a private code base (a chain's packet anchor broken, a block's nested
       ports drawn nowhere, a pointer into another block invisible). The fixture reproduces each one on public code.
HOW  : extract_project() on the fixture directory (not a git tree of its own commit: the working tree is read).
"""
import json
import shutil
from pathlib import Path

import pytest

from adapters.groveengine import convert
from adapters.groveengine.__main__ import main as cli
from adapters.groveengine.project import build_document, extract_project
from archifactory.validate import validate

HARBOR = Path(__file__).parent / "fixtures" / "harbor"


@pytest.fixture(scope="module")
def harbor():
    return extract_project(HARBOR, jobs=1)


def by_id(items):
    return {o["id"]: o for o in items}


def test_extraction_is_a_valid_document(harbor):
    doc, _summary, _added = build_document(harbor.layer)
    report = validate(doc)
    assert report.errors == [] and report.warnings == []


def test_packet_is_extracted_with_both_stations_and_a_train(harbor):
    ex = harbor.layer
    car = by_id(ex["carriers"])["packet:cargo.lots"]
    assert car["origin"] == {"file": "src/CargoTopics.h", "line": 3}         # the constant that names it
    ports = by_id(ex["ports"])
    out = ports["port:CraneModule/out/packet:cargo.lots"]                     # posted from a SHARED desk
    assert out["sites"] == [{"unit": "member:harbor::CraneDesk::take", "origin": {"file": "src/CraneDesk.h", "line": 9}}]
    assert ports["port:StoreModule/in/packet:cargo.lots"]["sites"][0]["unit"] == "member:harbor::StoreModule::process"
    assert "flow:packet:cargo.lots/CraneModule->StoreModule" in by_id(ex["flows"])


def test_direct_call_between_blocks_is_a_red_call_train(harbor):
    ex = harbor.layer
    flows = by_id(ex["flows"])
    assert {f for f in flows if f.startswith("flow:call:")} == {
        "flow:call:harbor::Dock::berthFree/CraneModule->DockModule",
        "flow:call:harbor::Dock::moor/CraneModule->DockModule"}
    out = by_id(ex["ports"])["port:CraneModule/out/call:harbor::Dock::moor"]
    assert out["sites"] == [{"unit": "member:harbor::TugLink::pull", "origin": {"file": "src/TugLink.h", "line": 8}}]
    callee = by_id(ex["ports"])["port:DockModule/in/call:harbor::Dock::moor"]
    assert callee["sites"][0]["unit"] == "member:harbor::Dock::moor"
    assert flows["flow:call:harbor::Dock::moor/CraneModule->DockModule"]["kind"] == "call"
    assert [(c["from"], c["to"], c["line"]) for c in harbor.direct_calls] == [
        ("CraneModule", "DockModule", 8), ("CraneModule", "DockModule", 8)]


def test_const_view_read_and_same_block_calls_are_not_violations(harbor):
    callees = {c["callee"] for c in harbor.direct_calls}
    assert "harbor::BerthBoard::count" not in callees          # const pointer from a view handle: the contract
    assert "harbor::Rope::tie" not in callees                  # same block
    assert "harbor::tides::planTides" not in callees           # free function of the caller's own block


def test_view_read_outside_a_module_file_gets_its_block(harbor):
    ex = harbor.layer
    ports = by_id(ex["ports"])
    reader = ports["port:CraneModule/in/view:dock.berths"]
    assert reader["sites"] == [{"unit": "member:harbor::CraneDesk::take", "origin": {"file": "src/CraneDesk.h", "line": 8}}]
    assert "flow:view:dock.berths/DockModule->CraneModule" in by_id(ex["flows"])
    assert "outsidePeers" not in ports["port:DockModule/out/view:dock.berths"]


def test_topic_site_outside_a_module_file_is_reattributed(harbor):
    ports = by_id(harbor.layer["ports"])
    sites = ports["port:CraneModule/in/topic:dock:arrived"]["sites"]
    assert {"unit": "member:harbor::TugLink::listen", "origin": {"file": "src/TugLink.h", "line": 10}} in sites
    assert "outsidePeers" not in ports["port:DockModule/out/topic:dock:arrived"]


def test_classes_linked_by_association_or_nesting_are_attached(harbor):
    units = by_id(harbor.layer["units"])
    assert units["class:harbor::Rope"]["parent"] == "module:DockModule"
    assert units["class:harbor::Rope"]["attachment"] == "deduced"
    assert units["class:harbor::Dock::Pier"]["parent"] == "module:DockModule"
    assert harbor.own.rule["harbor::Rope"] == "association"
    assert harbor.own.rule["harbor::Dock::Pier"] == "nested"


def test_payload_composed_by_a_test_module_stays_with_production(harbor):
    units = by_id(harbor.layer["units"])
    assert units["class:harbor::CargoLot"]["parent"] == "module:StoreModule"
    assert harbor.own.rule["harbor::CargoLot"] == "include"
    # the same rule holds without any source scan: it is grove-map facts only
    gm = json.loads((HARBOR / "grove-map.json").read_text(encoding="utf-8"))
    assert by_id(convert(gm)["units"])["class:harbor::CargoLot"]["parent"] == "module:StoreModule"


def test_free_functions_are_units_of_their_block(harbor):
    units = by_id(harbor.layer["units"])
    plan = units["function:harbor::tides::planTides"]
    assert plan["parent"] == "module:DockModule" and plan["attachment"] == "deduced"     # called by DockModule only
    assert plan["origin"] == {"file": "src/Tides.cpp", "line": 3, "endLine": 5}
    assert plan["name"] == "tides::planTides" and plan["signature"] == "(int)"
    clamp = units["function:harbor::dock_util::clampBerth"]
    assert clamp["parent"] == "module:DockModule" and clamp["attachment"] == "declared"   # in a module file


def test_extraction_is_deterministic(harbor):
    again = extract_project(HARBOR, jobs=1)
    assert json.dumps(again.layer, sort_keys=True) == json.dumps(harbor.layer, sort_keys=True)


def test_districts_proposed_by_folder_and_existing_ones_kept(harbor):
    doc, _s, added = build_document(harbor.layer)
    members = [m for d in added for m in d["members"]]
    assert sorted(members) == sorted(u["id"] for u in harbor.layer["units"] if u["kind"] == "module")
    for d in added:
        assert d["status"] == "proposed" and d["author"] == "script"
        folders = {"benches" if m == "module:TestStore" else "src" for m in d["members"]}
        assert len(folders) == 1, d                          # a test bench never shares a district with the game
    mine = {"id": "district:quai", "name": "Quai", "status": "validated", "author": "human",
            "members": ["module:DockModule"]}
    previous = {**doc, "designed": {**doc["designed"], "districts": [mine]}}
    again, _s, added2 = build_document(harbor.layer, previous)
    assert again["designed"]["districts"][0] == mine
    assert "module:DockModule" not in {m for d in added2 for m in d["members"]}
    assert validate(again).ok


def test_cli_extracts_then_reextracts_keeping_designed_and_chains(tmp_path):
    out = tmp_path / "harbor.archifactory.json"
    assert cli([str(HARBOR), "-o", str(out), "--jobs", "1"]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert validate(doc).ok and doc["designed"]["districts"]
    commit = doc["extracted"]["source"]["commit"]
    doc["chains"] = [{"id": "chain:fret", "name": "Le fret", "status": "proposed", "provenance": {"proposedBy": "agent"},
                      "steps": [{"id": "lot", "title": "Le lot part", "anchors": [
                          {"element": "packet:cargo.lots", "code": {"file": "src/CraneDesk.h", "line": 9, "symbol": "kLotsPacket"},
                           "status": "broken", "reason": "element-gone", "checkedAt": commit}]}]}]
    doc["designed"]["districts"][0]["name"] = "Renommé par l'humain"
    out.write_text(json.dumps(doc), encoding="utf-8")
    assert cli([str(HARBOR), "-o", str(out), "--jobs", "1"]) == 0
    again = json.loads(out.read_text(encoding="utf-8"))
    assert again["designed"] == doc["designed"]
    assert again["chains"][0]["steps"][0]["anchors"][0]["status"] == "ok"   # the packet is extracted now


def test_cli_without_grove_map_names_the_option(tmp_path):
    shutil.copytree(HARBOR / "src", tmp_path / "src")
    with pytest.raises(FileNotFoundError, match="--grove-map"):
        cli([str(tmp_path), "-o", str(tmp_path / "m.json")])
