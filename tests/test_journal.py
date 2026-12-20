"""Phase 3 — the edit journal: what the human (or an agent) does to the map is an append-only list of operations.

WHAT : one JSONL line per operation next to the model (`<model>.journal.jsonl`), stamped (seq, time, author); the
       designed layer and the chains ARE the replay of that journal; undo / redo are lines of the journal too; a
       re-extraction (reextract CLI, GroveEngine adapter) keeps everything and MARKS what lost its element.
WHY  : the boards are worth nothing if a reload or a re-extraction forgets them; and an undo that rewrites the
       past would make the journal lie about what was decided, by whom, when.
HOW  : every test works on a COPY of the public bakery example (or the harbor fixture) in tmp_path, through the
       same Session object the local server uses.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from archifactory import journal as J
from archifactory.reextract import main as reextract_cli
from archifactory.validate import load, validate

ROOT = Path(__file__).resolve().parent.parent
BAKERY = ROOT / "examples" / "synthetic" / "bakery.archifactory.json"
HARBOR = ROOT / "tests" / "fixtures" / "harbor"
OVEN, SHOP, MILL, CLOCK = "module:OvenModule", "module:ShopModule", "module:MillModule", "module:ClockModule"


@pytest.fixture
def model(tmp_path) -> Path:
    path = tmp_path / "bakery.archifactory.json"
    shutil.copy(BAKERY, path)
    return path


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in J.journal_path(path).read_text(encoding="utf-8").splitlines()]


def district(doc: dict, did: str) -> dict | None:
    return next((d for d in doc["designed"]["districts"] if d["id"] == did), None)


def chain(doc: dict, cid: str) -> dict | None:
    return next((c for c in doc["chains"] if c["id"] == cid), None)


# ---------- format ----------

def test_journal_path_sits_next_to_the_model(model):
    assert J.journal_path(model) == model.parent / "bakery.archifactory.journal.jsonl"


def test_first_op_writes_a_base_snapshot_then_stamped_lines(model):
    original = load(model)
    s = J.Session(model)
    assert not J.journal_path(model).exists(), "opening must not write anything"
    s.apply([{"op": "layout.place", "placements": [{"unit": CLOCK, "x": 2, "y": 1}]}], "human")
    got = lines(model)
    assert [e["seq"] for e in got] == [0, 1]
    assert got[0]["op"] == "base" and got[0]["args"]["format"] == J.JOURNAL_FORMAT
    assert got[0]["args"]["designed"] == original["designed"] and got[0]["args"]["chains"] == original["chains"]
    assert got[1]["op"] == "layout.place" and got[1]["author"] == "human"
    assert got[1]["at"].endswith("Z") and "T" in got[1]["at"]
    for entry in got:
        assert J.check_entry(entry) == [], entry


def test_replay_gives_the_live_state_and_the_model_file_is_its_materialisation(model):
    s = J.Session(model)
    s.apply([{"op": "layout.place", "placements": [{"unit": CLOCK, "x": 2, "y": 1, "w": 6, "h": 3}]}], "human")
    s.apply([{"op": "district.create", "id": "district:horloge", "name": "Horloge", "members": [CLOCK]}], "human")
    s.save_model()
    again = J.Session(model)
    assert again.doc["designed"] == s.doc["designed"] and again.doc["chains"] == s.doc["chains"]
    on_disk = load(model)
    assert on_disk["designed"] == s.doc["designed"] and on_disk["chains"] == s.doc["chains"]
    assert validate(on_disk).errors == []


def test_a_refused_op_writes_nothing(model):
    s = J.Session(model)
    s.apply([{"op": "district.rename", "id": "district:production", "name": "Fournil"}], "human")
    before = J.journal_path(model).read_bytes()
    with pytest.raises(J.Refused, match="district:nulle-part"):
        s.apply([{"op": "district.assign", "id": "district:nulle-part", "module": OVEN}], "human")
    with pytest.raises(J.Refused):
        s.apply([{"op": "no.such.op"}], "human")
    assert J.journal_path(model).read_bytes() == before


# ---------- undo / redo: lines of the journal, never a rewrite ----------

def test_undo_and_redo_append_lines_and_never_rewrite_the_past(model):
    s = J.Session(model)
    s.apply([{"op": "district.rename", "id": "district:production", "name": "Fournil"}], "human")
    s.apply([{"op": "district.rename", "id": "district:vente", "name": "Boutique"}], "human")
    prefix = J.journal_path(model).read_bytes()
    s.undo("human")
    assert district(s.doc, "district:vente")["name"] == "Vente"
    assert district(s.doc, "district:production")["name"] == "Fournil"
    s.undo("human")
    assert district(s.doc, "district:production")["name"] == "Production"
    s.redo("human")
    assert district(s.doc, "district:production")["name"] == "Fournil"
    assert district(s.doc, "district:vente")["name"] == "Vente"
    assert J.journal_path(model).read_bytes().startswith(prefix)
    ops = [e["op"] for e in lines(model)]
    assert ops == ["base", "district.rename", "district.rename", "undo", "undo", "undo"]
    # replayed from the file, the same state
    assert J.Session(model).doc == s.doc


def test_nothing_to_undo_or_redo_is_refused(model):
    s = J.Session(model)
    with pytest.raises(J.Refused):
        s.undo("human")
    s.apply([{"op": "district.rename", "id": "district:vente", "name": "Boutique"}], "human")
    with pytest.raises(J.Refused):
        s.redo("human")


def test_undo_that_would_strand_a_later_op_is_refused(model):
    s = J.Session(model)
    s.apply([{"op": "district.create", "id": "district:horloge", "name": "Horloge", "members": []}], "human")
    first = s.history()[-1]["seq"]
    s.apply([{"op": "district.assign", "id": "district:horloge", "module": CLOCK}], "human")
    with pytest.raises(J.Refused, match="district.assign"):
        s.undo("human", target=first)


# ---------- every operation ----------

def test_layout_moves_a_block_and_frees_a_class_inside_its_block(model):
    s = J.Session(model)
    s.apply([{"op": "layout.place", "placements": [{"unit": OVEN, "x": 30, "y": 20, "w": 10, "h": 8}]}], "human")
    s.apply([{"op": "layout.place", "placements": [{"unit": "class:bakery::Heater", "x": 7, "y": 12, "free": True}]}], "human")
    placed = {p["unit"]: p for p in s.doc["designed"]["layout"]["placements"]}
    assert placed[OVEN] == {"unit": OVEN, "x": 30, "y": 20, "w": 10, "h": 8}
    assert placed["class:bakery::Heater"] == {"unit": "class:bakery::Heater", "x": 7, "y": 12, "free": True}
    with pytest.raises(J.Refused):
        s.apply([{"op": "layout.place", "placements": [{"unit": OVEN, "x": 1.5, "y": 0}]}], "human")
    assert validate(s.doc).errors == []


def test_districts_create_rename_assign_unassign_validate_delete(model):
    s = J.Session(model)
    s.apply([{"op": "district.create", "id": "district:horloge", "name": "Horloge", "members": [CLOCK]}], "human")
    assert district(s.doc, "district:horloge")["status"] == "validated"      # drawn by the human: his own
    s.apply([{"op": "district.assign", "id": "district:horloge", "module": SHOP}], "human")
    assert district(s.doc, "district:horloge")["members"] == [CLOCK, SHOP]
    assert district(s.doc, "district:vente")["members"] == []               # a block sits in ONE district
    s.apply([{"op": "district.unassign", "module": SHOP}], "human")
    assert SHOP not in district(s.doc, "district:horloge")["members"]
    s.apply([{"op": "district.rename", "id": "district:horloge", "name": "Le temps"}], "human")
    s.apply([{"op": "district.validate", "id": "district:vente"}], "human")
    assert district(s.doc, "district:vente")["status"] == "validated"
    s.apply([{"op": "district.delete", "id": "district:horloge"}], "human")
    assert district(s.doc, "district:horloge") is None
    with pytest.raises(J.Refused, match="human"):
        s.apply([{"op": "district.validate", "id": "district:production"}], "agent")
    s.apply([{"op": "district.create", "id": "district:propose", "name": "Proposé", "members": [SHOP]}], "agent")
    assert district(s.doc, "district:propose")["status"] == "proposed"
    assert district(s.doc, "district:propose")["author"] == "agent"
    assert validate(s.doc).errors == []


def test_decisions_are_recorded_and_never_touch_the_extracted_layer(model):
    s = J.Session(model)
    extracted = json.dumps(s.doc["extracted"], sort_keys=True)
    s.apply([{"op": "decision.add", "decision": {"kind": "rename", "about": [OVEN], "to": "BakingModule",
                                                   "title": "Le four s'appelle cuisson"}}], "human")
    s.apply([{"op": "decision.add", "decision": {"kind": "move", "about": ["class:bakery::Heater"], "to": MILL,
                                                   "title": "Le chauffage va au moulin"}}], "human")
    s.apply([{"op": "decision.add", "decision": {"kind": "cut", "about": ["flow:call:bakery::Shelf::put/OvenModule->ShopModule"],
                                                   "title": "Plus d'appel direct vers l'étagère"}}], "human")
    mine = [d for d in s.doc["designed"]["decisions"] if d["author"] == "human"]
    assert [d["kind"] for d in mine] == ["rename", "move", "cut"]
    assert all(d["status"] == "accepted" and d["id"].startswith("decision:") and d["date"] for d in mine)
    assert json.dumps(s.doc["extracted"], sort_keys=True) == extracted
    s.apply([{"op": "decision.status", "id": mine[0]["id"], "status": "rejected"}], "human")
    s.apply([{"op": "decision.remove", "id": mine[2]["id"]}], "human")
    kinds = {d["id"]: d for d in s.doc["designed"]["decisions"]}
    assert kinds[mine[0]["id"]]["status"] == "rejected" and mine[2]["id"] not in kinds
    with pytest.raises(J.Refused):        # a move goes to a BLOCK
        s.apply([{"op": "decision.add", "decision": {"kind": "move", "about": ["class:bakery::Heater"], "to": "Mill",
                                                       "title": "x"}}], "human")
    assert validate(s.doc).errors == []


def test_chains_create_steps_from_elements_reorder_remove_validate(model):
    s = J.Session(model)
    s.apply([{"op": "chain.create", "id": "chain:pain-chaud", "name": "Pain chaud"}], "human")
    s.apply([{"op": "chain.step.add", "chain": "chain:pain-chaud", "element": "member:bakery::Oven::heat", "title": "Chauffer"}], "human")
    s.apply([{"op": "chain.step.add", "chain": "chain:pain-chaud", "element": "flow:packet:oven.loaves/OvenModule->ShopModule"}], "human")
    s.apply([{"op": "chain.step.add", "chain": "chain:pain-chaud", "element": OVEN, "index": 0}], "human")
    c = chain(s.doc, "chain:pain-chaud")
    assert [st["anchors"][0]["element"] for st in c["steps"]] == [OVEN, "member:bakery::Oven::heat",
                                                                  "flow:packet:oven.loaves/OvenModule->ShopModule"]
    # the anchor is taken from the element: file:line + a symbol that is on that line
    assert c["steps"][1]["anchors"][0]["code"] == {"file": "src/Oven.cpp", "line": 10, "symbol": "heat"}
    assert c["steps"][2]["anchors"][0]["code"] == {"file": "src/modules/Oven/OvenModule.cpp", "line": 90, "symbol": "kLoavesPacket"}
    assert all(a["status"] == "ok" for st in c["steps"] for a in st["anchors"])
    first = c["steps"][0]["id"]
    s.apply([{"op": "chain.step.move", "chain": "chain:pain-chaud", "step": first, "index": 2}], "human")
    assert chain(s.doc, "chain:pain-chaud")["steps"][2]["id"] == first
    s.apply([{"op": "chain.step.remove", "chain": "chain:pain-chaud", "step": first}], "human")
    assert len(chain(s.doc, "chain:pain-chaud")["steps"]) == 2
    s.apply([{"op": "chain.rename", "id": "chain:pain-chaud", "name": "Le pain chaud"}], "human")
    with pytest.raises(J.Refused, match="human"):
        s.apply([{"op": "chain.validate", "chain": "chain:pain-chaud"}], "agent")
    s.apply([{"op": "chain.validate", "chain": "chain:pain-chaud"}], "human")
    c = chain(s.doc, "chain:pain-chaud")
    assert c["status"] == "validated" and c["provenance"]["validatedBy"] == "human" and c["name"] == "Le pain chaud"
    with pytest.raises(J.Refused, match="member:bakery::Nope"):
        s.apply([{"op": "chain.step.add", "chain": "chain:pain-chaud", "element": "member:bakery::Nope"}], "human")
    assert validate(s.doc).errors == []


# ---------- re-extraction ----------

def _without(extracted: dict, gone: set[str]) -> dict:
    """An extraction where the units in `gone` (and everything hanging on them) were deleted from the code."""
    ex = json.loads(json.dumps(extracted))
    ex["units"] = [u for u in ex["units"] if u["id"] not in gone and u["parent"] not in gone]
    kept = {u["id"] for u in ex["units"]}
    ex["relations"] = [r for r in ex["relations"] if r["from"] in kept and r["to"] in kept]
    ex["source"]["commit"] = "4567def"
    return ex


def test_reextraction_keeps_every_edit_and_marks_what_lost_its_element(model, tmp_path):
    s = J.Session(model)
    s.apply([{"op": "layout.place", "placements": [{"unit": CLOCK, "x": 2, "y": 1, "w": 6, "h": 3}]}], "human")
    s.apply([{"op": "district.create", "id": "district:horloge", "name": "Horloge", "members": [CLOCK]}], "human")
    s.apply([{"op": "decision.add", "decision": {"kind": "move", "about": ["class:bakery::Heater"], "to": MILL,
                                                   "title": "Le chauffage va au moulin"}}], "human")
    s.apply([{"op": "chain.create", "id": "chain:chauffe", "name": "Chauffe"}], "human")
    s.apply([{"op": "chain.step.add", "chain": "chain:chauffe", "element": "class:bakery::Heater"}], "human")
    s.save_model()
    designed_before = s.doc["designed"]
    new = tmp_path / "new.json"
    new.write_text(json.dumps({"extracted": _without(s.doc["extracted"], {"class:bakery::Heater"})}), encoding="utf-8")
    assert reextract_cli([str(model), str(new)]) == 0
    after = J.Session(model)
    assert after.doc["extracted"]["source"]["commit"] == "4567def"
    assert district(after.doc, "district:horloge")["members"] == [CLOCK]
    assert {p["unit"]: p for p in after.doc["designed"]["layout"]["placements"]}[CLOCK]["x"] == 2
    dec = next(d for d in after.doc["designed"]["decisions"] if d.get("kind") == "move")
    assert dec["gone"] == ["class:bakery::Heater"], dec          # marked, not lost
    anchor = chain(after.doc, "chain:chauffe")["steps"][0]["anchors"][0]
    assert anchor["status"] == "broken" and anchor["reason"] == "element-gone"
    assert len(after.doc["designed"]["decisions"]) == len(designed_before["decisions"])
    assert validate(after.doc).errors == []
    # the model file itself carries the same materialisation, the journal only grew
    assert load(model)["designed"] == after.doc["designed"]
    # and the element coming back clears the mark
    back = tmp_path / "back.json"
    back.write_text(json.dumps({"extracted": load(BAKERY)["extracted"]}), encoding="utf-8")
    assert reextract_cli([str(model), str(back)]) == 0
    dec = next(d for d in J.Session(model).doc["designed"]["decisions"] if d.get("kind") == "move")
    assert "gone" not in dec


def test_adapter_reextraction_keeps_the_journal_and_journals_its_proposals(tmp_path):
    pytest.importorskip("tree_sitter_cpp", reason="tree-sitter-cpp is not installed")
    from adapters.groveengine.__main__ import main as adapter

    out = tmp_path / "harbor.archifactory.json"
    assert adapter([str(HARBOR), "-o", str(out), "--jobs", "1"]) == 0
    s = J.Session(out)
    s.apply([{"op": "district.create", "id": "district:quai", "name": "Quai", "members": ["module:DockModule"]}], "human")
    s.apply([{"op": "district.unassign", "module": "module:CraneModule"}], "human")
    s.apply([{"op": "decision.add", "decision": {"kind": "cut", "about": ["flow:call:harbor::Dock::moor/CraneModule->DockModule"],
                                                   "title": "La grue ne tire plus le quai"}}], "human")
    s.save_model()
    n_before = len(lines(out))
    assert adapter([str(HARBOR), "-o", str(out), "--jobs", "1"]) == 0
    after = J.Session(out)
    assert district(after.doc, "district:quai")["members"] == ["module:DockModule"]
    assert any(d.get("kind") == "cut" for d in after.doc["designed"]["decisions"])
    # the block the human left alone got a proposal from the script: journaled, attributed, undoable
    new_lines = lines(out)[n_before:]
    assert new_lines and all(e["author"] == "script" and e["op"] == "district.create" for e in new_lines)
    held = {m for d in after.doc["designed"]["districts"] for m in d["members"]}
    assert "module:CraneModule" in held
    assert validate(load(out)).errors == []


def test_a_torn_last_line_is_ignored_not_rewritten(model):
    s = J.Session(model)
    s.apply([{"op": "district.rename", "id": "district:vente", "name": "Boutique"}], "human")
    path = J.journal_path(model)
    with open(path, "ab") as fh:
        fh.write(b'{"seq": 2, "op": "district.ren')          # a crash in the middle of a write
    again = J.Session(model)
    assert district(again.doc, "district:vente")["name"] == "Boutique"
    assert again.warnings and "2" in again.warnings[0]
