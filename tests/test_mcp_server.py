"""Phase 5 — the MCP server: an agent reads the model by zones and proposes through the journal.

WHAT : `python -m archifactory.mcp MODEL [--source-root CHECKOUT]` is spoken to as an MCP client would, over stdio
       JSON-RPC in a real subprocess: initialize, tools/list, tools/call of EVERY tool. Checked: the answers are
       bounded (never the whole model, a list never longer than its cap, a text never longer than MAX_CHARS), what
       the agent writes lands in the journal as `author: agent` and proposed, and no path lets it validate.
WHY  : the agent sees the architecture only through these tools; a tool that dumps 20 MB or lets it validate its
       own chain breaks the split (script proposes, agent chooses, human validates).
HOW  : a copy of the public bakery example; for read_code, a throw-away git repository holding one source file at
       the model's commit.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="the MCP SDK (pip install mcp) is not installed")

from archifactory import journal as J                      # noqa: E402
from archifactory.mcp.tools import MAX_CHARS, fit           # noqa: E402
from archifactory.validate import load, validate            # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BAKERY = ROOT / "examples" / "synthetic" / "bakery.archifactory.json"
HEAT, BAKE, LOAVES = "member:bakery::Oven::heat", "member:bakery::OvenModule::bake", "flow:packet:oven.loaves/OvenModule->ShopModule"


class Client:
    """A minimal MCP client: newline-delimited JSON-RPC 2.0 on the server's stdin / stdout."""

    def __init__(self, *args: str):
        self.p = subprocess.Popen([sys.executable, "-m", "archifactory.mcp", *args], cwd=ROOT,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.n = 0

    def send(self, payload: dict) -> None:
        self.p.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
        self.p.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        while True:
            line = self.p.stdout.readline()
            assert line, "server closed stdout: " + self.p.stderr.read().decode("utf-8", "replace")[-2000:]
            msg = json.loads(line)
            if msg.get("id") == self.n:
                return msg

    def call(self, name: str, args: dict | None = None) -> tuple[bool, str, object]:
        """(is_error, raw text, parsed JSON or None)."""
        res = self.request("tools/call", {"name": name, "arguments": args or {}})["result"]
        text = "".join(c["text"] for c in res["content"] if c["type"] == "text")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        return bool(res.get("isError")), text, data

    def close(self) -> None:
        self.p.stdin.close()
        self.p.wait(timeout=30)


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-c", "core.hooksPath=", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                         cwd=cwd, capture_output=True, text=True, check=True)
    return out.stdout.strip()


@pytest.fixture
def served(tmp_path):
    """A bakery copy whose source.commit is a real commit of a throw-away repo holding src/Oven.cpp."""
    repo = tmp_path / "src-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Oven.cpp").write_text("".join(f"// line {i}\n" if i != 10 else "void Oven::heat() {}\n"
                                                   for i in range(1, 41)), encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", "src/Oven.cpp")
    git(repo, "commit", "-q", "-m", "fixture")
    commit = git(repo, "rev-parse", "HEAD")
    model = tmp_path / "bakery.archifactory.json"
    doc = load(BAKERY)
    doc["extracted"]["source"]["commit"] = commit
    J.write_doc(model, doc)
    c = Client(str(model), "--source-root", str(repo))
    init = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "pytest", "version": "0"}})
    c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    yield c, model, init
    c.close()


def test_initialize_and_the_tool_list(served):
    c, _model, init = served
    assert init["result"]["serverInfo"]["name"] == "archifactory"
    assert "tools" in init["result"]["capabilities"]
    tools = {t["name"]: t for t in c.request("tools/list")["result"]["tools"]}
    assert set(tools) == {"overview", "search", "read_block", "read_element", "read_district", "read_chain", "read_code",
                          "chain_candidates", "create_chain", "add_chain_step", "move_chain_step", "remove_chain_step",
                          "propose_decision", "propose_district"}
    assert not any("valid" in n or "accept" in n for n in tools), "no tool validates or accepts"
    for t in tools.values():
        assert t["description"] and t["inputSchema"]["type"] == "object"


def test_every_read_tool_answers_by_zone_and_bounded(served):
    c, _model, _ = served
    err, text, ov = c.call("overview")
    assert not err and ov["counts"]["units"] == 26 and "units" not in ov and len(text) <= MAX_CHARS
    assert {d["id"] for d in ov["districts"]} == {"district:production", "district:vente"}
    err, _, found = c.call("search", {"query": "oven", "limit": 5})
    assert not err and len(found["results"]) == 5 and found["total"] > 5 and found["limit"] == 5
    assert found["results"][0]["name"].lower() == "oven"           # the exact name first
    err, _, found = c.call("search", {"query": "e", "limit": 10_000})
    assert not err and found["limit"] == 50, "a limit above the cap is clamped, and says so"
    err, _, blk = c.call("read_block", {"block": "module:OvenModule"})
    assert not err and blk["block"]["id"] == "module:OvenModule" and blk["district"] == "district:production"
    assert {x["id"] for x in blk["items"]} >= {"class:bakery::Oven", "class:bakery::OvenModule"}
    err, _, ports = c.call("read_block", {"block": "module:OvenModule", "part": "ports", "limit": 2})
    assert not err and len(ports["items"]) == 2 and ports["total"] == 4 and ports["next_offset"] == 2
    err, _, el = c.call("read_element", {"id": BAKE})
    assert not err and el["element"]["id"] == BAKE and el["anchor"]["symbol"] == "bake"
    assert {p["id"] for p in el["ports"]} >= {"port:OvenModule/out/packet:oven.loaves"}
    err, _, d = c.call("read_district", {"id": "district:production"})
    assert not err and "module:OvenModule" in d["members"]
    err, _, ch = c.call("read_chain", {"id": "chain:cuire-le-pain"})
    assert not err and [s["id"] for s in ch["steps"]] == ["tick", "farine", "cuisson", "livrer"]
    err, _, code = c.call("read_code", {"file": "src/Oven.cpp", "line": 10, "before": 2, "after": 2})
    assert not err and code["lines"] == [{"n": n, "text": t} for n, t in
                                          ((8, "// line 8"), (9, "// line 9"), (10, "void Oven::heat() {}"), (11, "// line 11"), (12, "// line 12"))]
    err, _, code = c.call("read_code", {"file": "src/Oven.cpp", "line": 10, "after": 5000})
    assert not err and len(code["lines"]) <= 81
    err, text, _ = c.call("read_element", {"id": "member:bakery::Nope"})
    assert err and "member:bakery::Nope" in text


def test_chain_candidates_tool(served):
    c, _model, _ = served
    err, text, res = c.call("chain_candidates", {"start": ["view:mill.flour"], "limit": 4})
    assert not err and len(res["candidates"]) == 4 and res["truncated"]["results"] > 0 and len(text) <= MAX_CHARS
    assert res["candidates"][0]["anchor"]["file"]
    err, text, _ = c.call("chain_candidates", {"start": ["view:mill.flour"], "max_distance": 99})
    assert err and "max_distance" in text


def test_the_agent_proposes_through_the_journal_and_cannot_validate(served):
    c, model, _ = served
    err, _, made = c.call("create_chain", {"name": "Pain de l'agent", "summary": "du four au client"})
    assert not err and made["chain"]["status"] == "proposed"
    cid = made["chain"]["id"]
    err, _, r = c.call("add_chain_step", {"chain": cid, "elements": [HEAT], "title": "Chauffer"})
    assert not err
    err, _, r = c.call("add_chain_step", {"chain": cid, "elements": [BAKE, LOAVES], "title": "Cuire et livrer", "text": "un lot"})
    assert not err and [a["element"] for a in r["step"]["anchors"]] == [BAKE, LOAVES]
    second = r["step"]["id"]
    err, _, r = c.call("move_chain_step", {"chain": cid, "step": second, "index": 0})
    assert not err and r["chain"]["steps"][0]["id"] == second
    err, _, r = c.call("remove_chain_step", {"chain": cid, "step": second})
    assert not err and len(r["chain"]["steps"]) == 1
    err, _, r = c.call("propose_decision", {"kind": "cut", "about": ["flow:call:bakery::Shelf::put/OvenModule->ShopModule"]})
    assert not err and r["decision"]["status"] == "proposed"
    err, _, r = c.call("propose_district", {"name": "Fournil", "members": ["module:OvenModule"]})
    assert not err and r["district"]["status"] == "proposed"

    # no way to validate: no such tool, no status argument, no removal of a human step
    err, text, _ = c.call("validate_chain", {"chain": cid})
    assert err
    err, text, _ = c.call("propose_decision", {"kind": "note", "about": ["module:OvenModule"], "title": "x", "status": "accepted"})
    assert err and "status" in text
    err, text, _ = c.call("remove_chain_step", {"chain": "chain:cuire-le-pain", "step": "tick"})
    assert err and "agent" in text

    entries = [json.loads(x) for x in J.journal_path(model).read_text(encoding="utf-8").splitlines()]
    assert [e["op"] for e in entries] == ["base", "chain.create", "chain.step.add", "chain.step.add", "chain.step.move",
                                          "chain.step.remove", "decision.add", "district.create"]
    assert {e["author"] for e in entries[1:]} == {"agent"}
    doc = J.Session(model).doc
    assert validate(doc).errors == []
    assert next(ch for ch in doc["chains"] if ch["id"] == cid)["status"] == "proposed"


def test_the_server_sees_what_the_human_wrote_meanwhile(served):
    c, model, _ = served
    J.Session(model).apply([{"op": "chain.create", "id": "chain:humaine", "name": "Humaine"}], "human")
    err, _, ch = c.call("read_chain", {"id": "chain:humaine"})
    assert not err and ch["status"] == "proposed" and ch["steps"] == []


def test_fit_trims_a_list_until_the_text_fits():
    big = {"items": [{"x": "y" * 500, "n": i} for i in range(200)], "total": 200}
    out = fit(big, "items")
    assert len(json.dumps(out, ensure_ascii=False)) <= MAX_CHARS
    assert out["items"] == big["items"][:len(out["items"])] and out["truncated_for_size"] == 200 - len(out["items"])
