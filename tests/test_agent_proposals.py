"""Phase 4 — what an agent may write to the journal, and how the human reviews it.

WHAT : an agent PROPOSES (chains, steps, decisions, districts) and never decides: it cannot validate a chain or a
       district, accept or reject a decision, nor remove a step it did not propose. Every step an agent adds carries
       `proposedBy` until a human accepts it (`chain.step.accept`) or validates its chain; an agent that edits a
       validated chain sends it back to review. A step may hold several anchors (one per element). Two processes
       (the viewer's server and the MCP server) write the SAME journal: each sees the other's lines, seqs never clash.
WHY  : the split of the chain work (script proposes, agent chooses, human validates): the map must say what is
       still a proposal, and nothing an agent does may look decided.
HOW  : copies of the public bakery example in tmp_path, through archifactory.journal.Session.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from archifactory import journal as J
from archifactory.validate import validate

ROOT = Path(__file__).resolve().parent.parent
BAKERY = ROOT / "examples" / "synthetic" / "bakery.archifactory.json"
OVEN, MILL = "module:OvenModule", "module:MillModule"
HEAT, BAKE, PUT = "member:bakery::Oven::heat", "member:bakery::OvenModule::bake", "member:bakery::Shelf::put"
LOAVES = "flow:packet:oven.loaves/OvenModule->ShopModule"


@pytest.fixture
def model(tmp_path) -> Path:
    path = tmp_path / "bakery.archifactory.json"
    shutil.copy(BAKERY, path)
    return path


def chain(doc: dict, cid: str) -> dict:
    return next(c for c in doc["chains"] if c["id"] == cid)


def agent_chain(s: J.Session) -> None:
    s.apply([{"op": "chain.create", "id": "chain:agent", "name": "Proposée par l'agent"},
             {"op": "chain.step.add", "chain": "chain:agent", "element": HEAT, "title": "Chauffer"},
             {"op": "chain.step.add", "chain": "chain:agent", "elements": [BAKE, LOAVES], "title": "Cuire et livrer"}], "agent")


def test_agent_steps_are_marked_proposed_and_may_hold_several_anchors(model):
    s = J.Session(model)
    agent_chain(s)
    c = chain(s.doc, "chain:agent")
    assert c["status"] == "proposed" and c["provenance"] == {"proposedBy": "agent", "chosenBy": "agent"}
    assert [st.get("proposedBy") for st in c["steps"]] == ["agent", "agent"]
    assert [a["element"] for a in c["steps"][1]["anchors"]] == [BAKE, LOAVES]
    assert c["steps"][1]["anchors"][1]["code"]["symbol"] == "kLoavesPacket"
    assert validate(s.doc).errors == []
    s.apply([{"op": "chain.step.add", "chain": "chain:agent", "element": PUT, "title": "Ranger"}], "human")
    assert "proposedBy" not in chain(s.doc, "chain:agent")["steps"][2], "a human step is not a proposal"


def test_step_add_refuses_an_empty_or_unknown_element_list(model):
    s = J.Session(model)
    s.apply([{"op": "chain.create", "id": "chain:x", "name": "x"}], "agent")
    with pytest.raises(J.Refused, match="member:bakery::Nope"):
        s.apply([{"op": "chain.step.add", "chain": "chain:x", "elements": [HEAT, "member:bakery::Nope"], "title": "t"}], "agent")
    with pytest.raises(J.Refused):
        s.apply([{"op": "chain.step.add", "chain": "chain:x", "elements": [], "title": "t"}], "agent")


def test_human_accepts_a_step_and_validating_the_chain_accepts_them_all(model):
    s = J.Session(model)
    agent_chain(s)
    first, second = (st["id"] for st in chain(s.doc, "chain:agent")["steps"])
    with pytest.raises(J.Refused, match="human"):
        s.apply([{"op": "chain.step.accept", "chain": "chain:agent", "step": first}], "agent")
    s.apply([{"op": "chain.step.accept", "chain": "chain:agent", "step": first}], "human")
    assert [st.get("proposedBy") for st in chain(s.doc, "chain:agent")["steps"]] == [None, "agent"]
    s.apply([{"op": "chain.validate", "chain": "chain:agent"}], "human")
    c = chain(s.doc, "chain:agent")
    assert c["status"] == "validated" and all("proposedBy" not in st for st in c["steps"])
    assert validate(s.doc).errors == []
    # undo of the validation brings the pending step back: the journal replays, it does not forget
    s.undo("human")
    assert [st.get("proposedBy") for st in chain(s.doc, "chain:agent")["steps"]] == [None, "agent"]


def test_an_agent_cannot_validate_accept_or_reject(model):
    s = J.Session(model)
    agent_chain(s)
    with pytest.raises(J.Refused, match="human"):
        s.apply([{"op": "chain.validate", "chain": "chain:agent"}], "agent")
    with pytest.raises(J.Refused, match="human"):
        s.apply([{"op": "district.validate", "id": "district:vente"}], "agent")
    with pytest.raises(J.Refused, match="proposed"):
        s.apply([{"op": "decision.add", "decision": {"kind": "note", "about": [OVEN], "title": "x", "status": "accepted"}}], "agent")
    s.apply([{"op": "decision.add", "decision": {"kind": "note", "about": [OVEN], "title": "Une note"}}], "agent")
    did = s.doc["designed"]["decisions"][-1]["id"]
    assert s.doc["designed"]["decisions"][-1]["status"] == "proposed"
    for status in ("accepted", "rejected"):
        with pytest.raises(J.Refused, match="human"):
            s.apply([{"op": "decision.status", "id": did, "status": status}], "agent")
    with pytest.raises(J.Refused, match="proposed"):
        s.apply([{"op": "district.create", "name": "Q", "members": [OVEN], "status": "validated"}], "agent")


def test_an_agent_removes_only_its_own_steps_and_reopens_a_validated_chain(model):
    s = J.Session(model)
    s.apply([{"op": "chain.create", "id": "chain:h", "name": "Humaine"},
             {"op": "chain.step.add", "chain": "chain:h", "element": HEAT, "title": "Chauffer"},
             {"op": "chain.validate", "chain": "chain:h"}], "human")
    human_step = chain(s.doc, "chain:h")["steps"][0]["id"]
    with pytest.raises(J.Refused, match="agent"):
        s.apply([{"op": "chain.step.remove", "chain": "chain:h", "step": human_step}], "agent")
    s.apply([{"op": "chain.step.add", "chain": "chain:h", "element": BAKE, "title": "Cuire"}], "agent")
    c = chain(s.doc, "chain:h")
    assert c["status"] == "proposed" and "validatedBy" not in c["provenance"], "an agent edit re-opens the review"
    assert validate(s.doc).errors == []
    mine = c["steps"][1]["id"]
    s.apply([{"op": "chain.step.move", "chain": "chain:h", "step": mine, "index": 0}], "agent")
    s.apply([{"op": "chain.step.remove", "chain": "chain:h", "step": mine}], "agent")
    assert [st["id"] for st in chain(s.doc, "chain:h")["steps"]] == [human_step]


def test_two_sessions_on_one_journal_see_each_other_and_never_reuse_a_seq(model):
    viewer, agent = J.Session(model), J.Session(model)
    viewer.apply([{"op": "layout.place", "placements": [{"unit": OVEN, "x": 9, "y": 9}]}], "human")
    agent.apply([{"op": "chain.create", "id": "chain:a", "name": "A"}], "agent")      # writes after the viewer: seq 2
    viewer.apply([{"op": "chain.step.add", "chain": "chain:a", "element": HEAT, "title": "t"}], "human")
    seqs = [json.loads(x)["seq"] for x in J.journal_path(model).read_text(encoding="utf-8").splitlines()]
    assert seqs == [0, 1, 2, 3]
    assert agent.sync() is True and chain(agent.doc, "chain:a")["steps"][0]["title"] == "t"
    assert agent.sync() is False, "nothing changed since: no replay"
    assert viewer.doc == agent.doc
