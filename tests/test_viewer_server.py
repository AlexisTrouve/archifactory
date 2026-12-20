"""Phase 3 — the local edit server: `python -m archifactory.viewer serve MODEL` serves the viewer and journals its ops.

WHAT : the server answers the viewer's bundle at /api/session (the journal's materialisation), accepts ops, undo and
       redo as POST /api/…, writes the model file's cache, follows an external re-extraction, and refuses what
       does not come from the local page (foreign Host / Origin, non-JSON bodies).
WHY  : the viewer runs in a browser: the only way its gestures reach the journal is this server, and a server on
       127.0.0.1 is still reachable by any web page the human opens — a page must not be able to edit his map.
HOW  : a real server on a free port, driven with urllib (stdlib only).
"""
from __future__ import annotations

import json
import shutil
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from archifactory import journal as J
from archifactory.reextract import main as reextract_cli
from archifactory.validate import load
from archifactory.viewer.server import make_edit_server

ROOT = Path(__file__).resolve().parent.parent
BAKERY = ROOT / "examples" / "synthetic" / "bakery.archifactory.json"


@pytest.fixture
def served(tmp_path):
    model = tmp_path / "bakery.archifactory.json"
    shutil.copy(BAKERY, model)
    server = make_edit_server(model, None, 0, save_delay=0.05)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield model, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def call(url: str, body=None, headers=None, method=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    h = {"Content-Type": "application/json"} if body is not None else {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def test_bound_to_loopback_only(served):
    model, base = served
    assert base.startswith("http://127.0.0.1:")


def test_session_is_a_bundle_of_the_materialised_model(served):
    model, base = served
    status, b = call(base + "/api/session")
    assert status == 200 and b["bundle"] and b["model"]["format"] == "archifactory/0"
    assert b["edit"]["journal"] == "bakery.archifactory.journal.jsonl" and b["edit"]["canUndo"] is False


def test_ops_undo_redo_round_trip_and_model_cache(served):
    model, base = served
    status, r = call(base + "/api/ops", {"author": "human", "ops": [
        {"op": "district.rename", "id": "district:vente", "name": "Boutique"}]})
    assert status == 200, r
    assert next(d for d in r["designed"]["districts"] if d["id"] == "district:vente")["name"] == "Boutique"
    assert r["canUndo"] is True and r["canRedo"] is False
    status, r = call(base + "/api/undo", {"author": "human"})
    assert status == 200 and next(d for d in r["designed"]["districts"] if d["id"] == "district:vente")["name"] == "Vente"
    assert r["canRedo"] is True
    status, r = call(base + "/api/redo", {"author": "human"})
    assert status == 200 and next(d for d in r["designed"]["districts"] if d["id"] == "district:vente")["name"] == "Boutique"
    # the journal holds 4 lines (base, op, undo, undo-of-undo); the model file's cache follows (debounced)
    assert [e["op"] for e in J.read_entries(J.journal_path(model))[0]] == ["base", "district.rename", "undo", "undo"]
    for _ in range(100):
        if next(d for d in load(model)["designed"]["districts"] if d["id"] == "district:vente")["name"] == "Boutique":
            break
        threading.Event().wait(0.05)
    else:
        pytest.fail("the model file cache was not rewritten")


def test_refused_op_is_409_with_the_reason(served):
    model, base = served
    status, r = call(base + "/api/ops", {"author": "human", "ops": [{"op": "district.assign", "id": "district:x", "module": "module:OvenModule"}]})
    assert status == 409 and "district:x" in r["error"]
    assert not J.journal_path(model).exists()


def test_foreign_pages_cannot_edit(served):
    model, base = served
    ok = {"author": "human", "ops": [{"op": "district.rename", "id": "district:vente", "name": "Pirate"}]}
    assert call(base + "/api/ops", ok, {"Origin": "https://evil.example"})[0] == 403
    assert call(base + "/api/ops", ok, {"Host": "evil.example"})[0] == 403
    # a "simple" cross-site form post (no preflight) is not JSON: refused
    req = urllib.request.Request(base + "/api/ops", data=json.dumps(ok).encode(), headers={"Content-Type": "text/plain"}, method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 415
    assert not J.journal_path(model).exists()


def test_external_reextraction_is_followed(served, tmp_path):
    model, base = served
    call(base + "/api/ops", {"author": "human", "ops": [
        {"op": "decision.add", "decision": {"kind": "move", "about": ["class:bakery::Heater"], "to": "module:MillModule"}}]})
    threading.Event().wait(0.3)                          # let the debounced cache write land first
    ex = load(BAKERY)["extracted"]
    ex["units"] = [u for u in ex["units"] if u["id"] != "class:bakery::Heater"]
    ex["relations"] = [r for r in ex["relations"] if "class:bakery::Heater" not in (r["from"], r["to"])]
    ex["source"]["commit"] = "89abcde"
    new = tmp_path / "new.json"
    new.write_text(json.dumps(ex), encoding="utf-8")
    assert reextract_cli([str(model), str(new)]) == 0
    status, b = call(base + "/api/session")
    assert b["model"]["extracted"]["source"]["commit"] == "89abcde"
    dec = next(d for d in b["model"]["designed"]["decisions"] if d.get("kind") == "move")
    assert dec["gone"] == ["class:bakery::Heater"]


def test_poll_sees_what_another_process_journaled(served):
    """Phase 5: the MCP server writes the same journal from another process; the page polls /api/poll with the line
    count it knows and gets the new designed / chains only when the journal moved."""
    model, base = served
    status, first = call(base + "/api/poll?lines=-1")
    assert status == 200 and first["changed"] is True
    known = call(base + "/api/session")[1]["edit"]["lines"]
    status, same = call(f"{base}/api/poll?lines={known}")
    assert status == 200 and same == {"changed": False, "lines": known}
    J.Session(model).apply([{"op": "chain.create", "id": "chain:agent", "name": "De l'agent"}], "agent")
    status, moved = call(f"{base}/api/poll?lines={known}")
    assert status == 200 and moved["changed"] is True and moved["lines"] > known
    assert any(c["id"] == "chain:agent" for c in moved["chains"]) and "designed" in moved and "canUndo" in moved
    status, _ = call(f"{base}/api/poll?lines=0", headers={"Host": "evil.example"})
    assert status == 403
