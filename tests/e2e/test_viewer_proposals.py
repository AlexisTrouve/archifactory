"""Phase 5 — the « Propositions » panel: what an agent proposed, reviewed with the mouse.

WHAT : an agent (a second journal writer, as the MCP server is) proposes a chain with two steps, a decision and a
       district while the page is open; the page shows them WITHOUT a reload (it polls the journal); the human
       accepts one step, rejects the other, accepts the decision, rejects the district, then accepts the chain —
       each click is a human line of the journal. A reload shows the same state and an empty panel.
WHY  : the human validates or corrects the agent's work on the map; a proposal that cannot be told apart from a decision,
       or a review that is not journaled, breaks the split « the agent chooses, the human validates ».
HOW  : real Edge (headless), real server on a copy of the public bakery example, real mouse clicks on the buttons.
"""
from __future__ import annotations

import json
import shutil
import threading

import pytest

from archifactory import journal as J
from archifactory.viewer.server import make_edit_server

from e2e.driver import BAKERY, Viewer

HEAT, BAKE, PUT = "member:bakery::Oven::heat", "member:bakery::OvenModule::bake", "member:bakery::Shelf::put"


@pytest.fixture
def served(tmp_path, edge):
    model = tmp_path / BAKERY.name
    shutil.copy(BAKERY, model)
    server = make_edit_server(model, None, 0, save_delay=0.1)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    v = Viewer(edge, f"http://127.0.0.1:{server.server_address[1]}/", width=1600, height=900)
    yield model, v
    v.close()
    server.shutdown()
    server.server_close()


def entries(model) -> list[dict]:
    return [json.loads(x) for x in J.journal_path(model).read_text(encoding="utf-8").splitlines()]


def saved(v: Viewer) -> None:
    v.page.wait_for_function("__af.edit().pending === 0", timeout=60000)
    v.settle(60)
    assert v.ev("__af.edit()")["error"] is None, v.ev("__af.edit()")["error"]


def item(v: Viewer, key: str):
    return v.page.locator(f"#proposals [data-prop='{key}']")


def click(v: Viewer, key: str, verdict: str) -> None:
    btn = item(v, key).locator(f":scope > .ctl [data-act=prop{verdict}]")
    btn.scroll_into_view_if_needed()
    btn.click()
    saved(v)


def test_review_the_agent_proposals_with_the_mouse(served):
    model, v = served
    assert v.page.locator("#proposals").inner_text().strip().startswith("Aucune proposition") or \
        v.page.locator("#proposals [data-prop]").count() >= 1           # bakery holds a proposed district already
    before = v.page.locator("#proposals [data-prop]").count()

    agent = J.Session(model)
    agent.apply([{"op": "chain.create", "id": "chain:agent", "name": "Pain de l'agent"},
                 {"op": "chain.step.add", "chain": "chain:agent", "element": HEAT, "title": "Chauffer"},
                 {"op": "chain.step.add", "chain": "chain:agent", "element": BAKE, "title": "Cuire"},
                 {"op": "decision.add", "decision": {"kind": "note", "about": ["module:OvenModule"], "title": "Note de l'agent"}},
                 {"op": "district.create", "id": "district:fournil", "name": "Fournil", "members": ["module:ClockModule"]}], "agent")
    steps = [s["id"] for s in next(c for c in agent.doc["chains"] if c["id"] == "chain:agent")["steps"]]
    dec = agent.doc["designed"]["decisions"][-1]["id"]

    # no reload: the page polls the journal
    item(v, "chain:chain:agent").wait_for(timeout=15000)
    assert v.page.locator("#proposals [data-prop]").count() == before + 5
    assert "agent" in item(v, "chain:chain:agent").inner_text()
    assert item(v, f"step:chain:agent:{steps[0]}").is_visible() and item(v, f"step:chain:agent:{steps[1]}").is_visible()

    click(v, f"step:chain:agent:{steps[0]}", "Accept")
    click(v, f"step:chain:agent:{steps[1]}", "Reject")
    click(v, f"decision:{dec}", "Accept")
    click(v, "district:district:fournil", "Reject")
    chain = next(c for c in v.ev("__af.designed()")["chains"] if c["id"] == "chain:agent")
    assert [s["id"] for s in chain["steps"]] == [steps[0]] and "proposedBy" not in chain["steps"][0]
    assert item(v, f"step:chain:agent:{steps[0]}").count() == 0 and item(v, f"step:chain:agent:{steps[1]}").count() == 0
    assert item(v, f"decision:{dec}").count() == 0 and item(v, "district:district:fournil").count() == 0
    click(v, "chain:chain:agent", "Accept")
    assert item(v, "chain:chain:agent").count() == 0

    review = [e for e in entries(model) if e["author"] == "human"]
    assert [(e["op"]) for e in review] == ["chain.step.accept", "chain.step.remove", "decision.status", "district.delete", "chain.validate"]
    assert review[2]["args"] == {"id": dec, "status": "accepted"}

    state = v.ev("__af.designed()")
    v.page.reload()
    v.page.wait_for_function("window.__af && window.__af.ready", timeout=60000)
    v.settle(80)
    assert v.ev("__af.designed()") == state
    assert v.page.locator("#proposals [data-prop]").count() == before
    final = next(c for c in state["chains"] if c["id"] == "chain:agent")
    assert final["status"] == "validated" and final["provenance"]["validatedBy"] == "human"
    assert next(d for d in state["designed"]["decisions"] if d["id"] == dec)["status"] == "accepted"
    assert "district:fournil" not in {d["id"] for d in state["designed"]["districts"]}
    assert v.errors == [] and v.external == []
