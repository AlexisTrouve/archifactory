"""Generic C++ adapter (adapters/cpp) on the synthetic `workshop` project (tests/fixtures/workshop).

WHAT : blocks are directories (public headers mirrored into their implementation directory), classes / members /
       free functions come from the source scan alone, stations are cross-block `call` and `include` dependencies,
       districts are proposed, and a re-extraction keeps the designed layer, the chains and the edit journal.
WHY  : the adapter must hold on ANY C++ project, without GroveEngine nor grove-map; each case of the fixture
       (its README lists them) is a rule a real code base exercises.
HOW  : extract() on the fixture directory (inside this repository, so not a git root of its own: the working tree
       is read and the commit is a content fingerprint).
"""
import copy
import json
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_cpp", reason="tree-sitter-cpp is not installed")

from adapters.cpp import extract  # noqa: E402
from adapters.cpp.__main__ import main as cli  # noqa: E402
from adapters.common.document import build_document  # noqa: E402
from archifactory import journal as J  # noqa: E402
from archifactory.chains_explore import element_kind  # noqa: E402
from archifactory.validate import validate  # noqa: E402

WORKSHOP = Path(__file__).parent / "fixtures" / "workshop"
CALL_TICK = "flow:call:workshop::Engine::tick/src.render->src.core"
INCLUDE_ENGINE = "flow:include:include/workshop/core/Engine.h/src.render->src.core"


@pytest.fixture(scope="module")
def workshop():
    return extract(WORKSHOP, jobs=1)


def by_id(items):
    return {o["id"]: o for o in items}


def test_extraction_is_a_valid_document_without_warnings(workshop):
    doc, _summary, _added = build_document(workshop.layer, folder_of=workshop.folder_of)
    report = validate(doc)
    assert report.errors == [] and report.warnings == []


def test_blocks_are_directories_with_public_headers_mirrored_and_tests_left_out(workshop):
    units = by_id(workshop.layer["units"])
    blocks = {u["id"]: u for u in units.values() if u["kind"] == "module"}
    assert set(blocks) == {"module:src.app", "module:src.core", "module:src.platform.unix",
                           "module:src.platform.win32", "module:src.render", "module:src.util"}
    # the name drops the directory prefix every block shares; the id keeps the full path (stable)
    assert blocks["module:src.core"]["name"] == "core"
    assert blocks["module:src.platform.unix"]["name"] == "platform/unix"
    # include/workshop/core/*.h + src/core/*: one block, its metrics count both trees
    assert blocks["module:src.core"]["metrics"]["files"] == 5
    assert units["class:workshop::Engine"]["parent"] == "module:src.core"
    assert units["class:workshop::Engine"]["attachment"] == "declared"
    files = {u["origin"]["file"] for u in units.values()}
    assert not any(f.startswith("tests/") or f.endswith("_test.cpp") for f in files)


def test_classes_members_and_stereotypes_come_from_the_scan(workshop):
    units = by_id(workshop.layer["units"])
    assert units["class:workshop::Drawable"]["stereotype"] == "interface"      # a pure virtual method
    assert units["class:workshop::Clock"]["stereotype"] == "struct"
    assert units["class:workshop::Canvas::Pixel"]["parent"] == "module:src.render"
    field = units["member:workshop::Renderer::m_engine"]
    assert field["memberKind"] == "field" and field["signature"] == "Engine*"
    frame = units["member:workshop::Renderer::frame"]
    assert frame["memberKind"] == "method"
    assert frame["origin"] == {"file": "src/render/Renderer.cpp", "line": 10, "endLine": 17}   # the definition
    tick = units["member:workshop::Engine::tick"]
    assert tick["origin"]["file"] == "src/core/Engine.cpp"


def test_free_functions_are_units_but_internal_helpers_are_not(workshop):
    units = by_id(workshop.layer["units"])
    clamp = units["function:workshop::math::clamp"]
    assert clamp["parent"] == "module:src.util" and clamp["signature"] == "(int, int, int)"
    assert units["function:main"]["parent"] == "module:src.app"
    assert "function:workshop::math::order" not in units                        # anonymous namespace
    assert units["function:workshop::math::keep"]["parent"] == "module:src.core"   # the PUBLIC namesake only
    # Math.cpp calls its own static keep(), not core's public one: no train util -> core
    assert not any(f["id"].startswith("flow:call:workshop::math::keep/") for f in workshop.layer["flows"])


def test_uml_relations_inheritance_composition_aggregation_association(workshop):
    rels = {(r["kind"], r["from"], r["to"]) for r in workshop.layer["relations"]}
    assert ("inh", "class:workshop::Sprite", "class:workshop::Drawable") in rels
    assert ("own", "class:workshop::Renderer", "class:workshop::Canvas") in rels
    assert ("agg", "class:workshop::Renderer", "class:workshop::Sprite") in rels
    assert ("assoc", "class:workshop::Renderer", "class:workshop::Engine") in rels


def test_calls_between_blocks_are_call_trains_and_calls_inside_a_block_are_not(workshop):
    ex = workshop.layer
    flows, ports = by_id(ex["flows"]), by_id(ex["ports"])
    calls = {f for f in flows if f.startswith("flow:call:")}
    assert calls == {CALL_TICK,
                     "flow:call:workshop::math::clamp/src.render->src.util",
                     "flow:call:workshop::Renderer::frame/src.app->src.render"}
    out = ports["port:src.render/out/call:workshop::Engine::tick"]
    assert out["sites"] == [{"unit": "member:workshop::Renderer::frame",
                             "origin": {"file": "src/render/Renderer.cpp", "line": 11}}]
    callee = ports["port:src.core/in/call:workshop::Engine::tick"]
    assert callee["sites"][0]["unit"] == "member:workshop::Engine::tick"
    assert flows[CALL_TICK]["evidence"][0] == {"file": "src/render/Renderer.cpp", "line": 11}
    assert ports["port:src.app/out/call:workshop::Renderer::frame"]["sites"][0]["unit"] == "function:main"


def test_includes_between_blocks_are_include_trains(workshop):
    ex = workshop.layer
    flows, ports, carriers = by_id(ex["flows"]), by_id(ex["ports"]), by_id(ex["carriers"])
    assert INCLUDE_ENGINE in flows and flows[INCLUDE_ENGINE]["kind"] == "include"
    assert "flow:include:include/workshop/core/Drawable.h/src.render->src.core" in flows   # angle-bracket include
    assert "flow:include:src/util/Math.h/src.render->src.util" in flows                     # relative "../" include
    assert carriers["include:include/workshop/core/Engine.h"]["origin"] == {"file": "include/workshop/core/Engine.h", "line": 1}
    # the in-station sits on the class the header declares, the out-station on the including block
    assert ports["port:src.core/in/include:include/workshop/core/Engine.h"]["sites"][0]["unit"] == "class:workshop::Engine"
    out_sites = ports["port:src.render/out/include:include/workshop/core/Engine.h"]["sites"]
    assert {"file": "src/render/Renderer.h", "line": 3} in [s["origin"] for s in out_sites]
    # same-block includes (Engine.cpp -> Clock.h) and system headers (<vector>) are not stations
    assert not any(f["from"].startswith("port:src.core/out/include:") for f in flows.values())
    assert not any(c.startswith("include:vector") for c in carriers)


def test_the_same_class_in_two_platform_directories_keeps_the_first_path(workshop):
    units = by_id(workshop.layer["units"])
    assert units["class:workshop::platform::ThreadImpl"]["parent"] == "module:src.platform.unix"
    assert workshop.stats["classes declared in several blocks (first path kept)"] == 1
    # win32 calling its OWN ThreadImpl is internal; core calling "a" ThreadImpl names no single block: no train
    assert not any("ThreadImpl" in f["id"] for f in workshop.layer["flows"])
    assert workshop.stats["calls to a per-platform definition (skipped)"] == 1


def test_export_macros_do_not_hide_a_class():
    from adapters.common.cpp_scan import scan_source
    src = b"namespace sf {\nclass SFML_GRAPHICS_API Sprite : public Drawable\n{\n    int m_x;\n};\n}\n"
    (sprite,) = scan_source(src)["classes"]
    assert (sprite["q"], sprite["bases"], sprite["line"], sprite["fields"][0]["line"]) == ("sf::Sprite", ["Drawable"], 2, 4)


def test_depth_collapses_deeper_directories_into_one_block():
    x = extract(WORKSHOP, jobs=1, depth=2)
    blocks = {u["id"] for u in x.layer["units"] if u["kind"] == "module"}
    assert "module:src.platform" in blocks and "module:src.platform.unix" not in blocks


def test_new_carrier_kind_include_is_part_of_the_language(workshop):
    assert element_kind("include:include/workshop/core/Engine.h") == "carrier"
    doc, _s, _a = build_document(workshop.layer, folder_of=workshop.folder_of)
    bad = copy.deepcopy(doc)
    bad["extracted"]["flows"][0]["kind"] = "wire"
    assert not validate(bad).ok


def test_districts_are_proposed_by_parent_folder(workshop):
    _doc, _s, added = build_document(workshop.layer, folder_of=workshop.folder_of)
    members = sorted(m for d in added for m in d["members"])
    assert members == sorted(u["id"] for u in workshop.layer["units"] if u["kind"] == "module")
    platform = next(d for d in added if "module:src.platform.unix" in d["members"])
    assert sorted(platform["members"]) == ["module:src.platform.unix", "module:src.platform.win32"]


def test_extraction_is_deterministic_and_the_fingerprint_is_stable(workshop):
    again = extract(WORKSHOP, jobs=2)
    a, b = copy.deepcopy(workshop.layer), copy.deepcopy(again.layer)
    a["source"].pop("generatedAt"), b["source"].pop("generatedAt")
    assert a == b
    assert len(a["source"]["commit"]) == 40 and a["source"]["repository"] == "workshop"


def test_cli_reextraction_keeps_designed_chains_and_journal(tmp_path):
    out = tmp_path / "workshop.archifactory.json"
    assert cli([str(WORKSHOP), "-o", str(out), "--jobs", "1"]) == 0
    s = J.Session(out)
    s.apply([{"op": "district.create", "id": "district:moteur", "name": "Moteur", "members": ["module:src.core"]}], "human")
    s.apply([{"op": "chain.create", "id": "chain:frame", "name": "Draw a frame"}], "human")
    s.apply([{"op": "chain.step.add", "chain": "chain:frame", "element": CALL_TICK}], "human")
    s.apply([{"op": "decision.add", "decision": {"kind": "cut", "about": [INCLUDE_ENGINE],
                                                   "title": "render reaches core through an interface"}}], "human")
    s.save_model()
    before = json.loads(out.read_text(encoding="utf-8"))
    n_lines = len(J.journal_path(out).read_text(encoding="utf-8").splitlines())
    assert cli([str(WORKSHOP), "-o", str(out), "--jobs", "1"]) == 0
    after = json.loads(out.read_text(encoding="utf-8"))
    assert after["designed"] == before["designed"]
    assert after["chains"][0]["steps"][0]["anchors"][0]["status"] == "ok"
    assert after["chains"][0]["steps"][0]["anchors"][0]["element"] == CALL_TICK
    # nothing to propose the second time (every block is held): the journal did not grow
    assert len(J.journal_path(out).read_text(encoding="utf-8").splitlines()) == n_lines
    assert validate(after).errors == []
