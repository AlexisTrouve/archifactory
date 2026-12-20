"""E2E phase 3: every edit gesture with the real mouse and keyboard, then a RELOAD, then a re-extraction.

WHAT : on a copy of a model served by `make_edit_server` (the code behind `python -m archifactory.viewer serve
       MODEL`), in a headless Edge: drag a block; drag a class inside its open block (past its edge: the block
       grows); create / fill / empty / rename / validate / delete districts with the side-panel forms; record the
       three architecture decisions (rename a responsibility, move a class to another block, cut a train) and see
       their marks on the map; create a chain, add steps by clicking the map, reorder, remove, validate; Ctrl+Z
       and Ctrl+Y. Then the page is RELOADED: positions (to the pixel), districts, decisions and chains are all
       back. Then the model is re-extracted (same code: nothing moves; a class deleted: its decision is marked
       `gone`, its step broken — nothing lost), and the page is reloaded and checked again.
WHY  : the boards are worth nothing if a reload forgets them; an E2E test that does not click does not exist.
HOW  : runs on the public bakery example, and on every private example present on this machine (git-ignored,
       skipped elsewhere): the elements are chosen from what the page shows, never named.
"""
from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path

import pytest

from archifactory.reextract import main as reextract_cli
from archifactory.validate import load, validate
from archifactory.viewer.server import make_edit_server

from e2e.driver import BAKERY, PRIVATE_MODELS, Viewer

MODELS = [BAKERY] + PRIVATE_MODELS


@pytest.fixture(params=MODELS, ids=[p.name.replace(".archifactory.json", "") for p in MODELS])
def served(request, tmp_path, edge):
    model = tmp_path / request.param.name
    shutil.copy(request.param, model)
    server = make_edit_server(model, None, 0, save_delay=0.1)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    v = Viewer(edge, f"http://127.0.0.1:{server.server_address[1]}/", width=1600, height=900)
    yield model, v
    v.close()
    server.shutdown()
    server.server_close()


# ---------- gestures ----------

def saved(v: Viewer) -> None:
    """Wait until every op the page sent is answered; an op the server refused fails the test with its reason."""
    v.page.wait_for_function("__af.edit().pending === 0", timeout=60000)
    v.settle(60)
    st = v.ev("__af.edit()")
    assert st["error"] is None, st["error"]


def click(v: Viewer, x: float, y: float) -> None:
    v.page.mouse.click(x, y)
    v.settle(40)


def frame(v: Viewer, node_id: str, fill: float) -> None:
    v.ev("([id, f]) => __af.frameNode(id, f)", [node_id, fill])
    v.settle(80)


def views_for(v: Viewer, node_id: str, ids: dict | None = None) -> list:
    """Views in which `node_id` can be clicked: a block / a district framed at several fills; a class inside its
    open block, zoomed further and further (its member cards and tracks cover more of it as it opens)."""
    n = next((x for x in v.ev("__af.nodes('c')") if x["id"] == node_id), None)
    if n is not None:
        s_open = v.ev("id => __af.sOpen(id)", n["parent"])
        return [("center", node_id, s_open * k) for k in (1.15, 1.6, 0.9, 2.4)]
    return [("frame", node_id, f) for f in (1.4, 1.8, 3, 5)]


def aim(v: Viewer, node_id: str) -> tuple[float, float]:
    """A stage point where a click hits `node_id` (its card, or its title band when it is open), the view set
    accordingly. The page only says what a click there WOULD hit: the click itself is the real mouse."""
    W, H = v.stage["width"], v.stage["height"]
    seen = []
    for how, nid, k in views_for(v, node_id):
        if how == "frame":
            frame(v, nid, k)
        else:
            v.ev("([id, s]) => __af.centerAt(id, s)", [nid, k])
            v.settle(80)
        r = v.screen_rect(node_id)
        for fy in (4, 10, 18, 28, 0.2, 0.5, 0.8):
            for fx in (0.15, 0.35, 0.6, 0.85):
                x, y = r["x"] + r["w"] * fx, r["y"] + (fy if fy >= 1 else r["h"] * fy)
                if not (2 < x < W - 2 and 2 < y < H - 2):
                    continue
                hit = v.ev("([x, y]) => __af.hitAt(x, y)", [x, y])
                seen.append((round(x), round(y), hit))
                if hit and hit["id"] == node_id and hit["t"] in ("card", "frame"):
                    return x, y
    raise AssertionError(f"no view makes {node_id} clickable: {r} {W}x{H}; hits {seen[:12]}")


def select(v: Viewer, node_id: str) -> None:
    """Click a box with the mouse until it is THE selection."""
    x, y = aim(v, node_id)
    click(v, v.stage["x"] + x, v.stage["y"] + y)
    assert v.ev("__af.picked()") == node_id, f"clicked {node_id} at ({x:.0f}, {y:.0f}), picked {v.ev('__af.picked()')}"
    v.page.wait_for_timeout(450)                    # the next click on it must not be a double click


def type_into(v: Viewer, selector: str, text: str, enter: bool = True) -> None:
    v.page.click(selector)
    v.page.keyboard.press("Control+A")
    v.page.keyboard.type(text)
    if enter:
        v.page.keyboard.press("Enter")


def designed(v: Viewer) -> dict:
    return v.ev("__af.designed()")


def districts(v: Viewer) -> dict:
    return {d["id"]: d for d in designed(v)["designed"]["districts"]}


# ---------- choosing elements from what the page shows ----------

def choose(v: Viewer) -> dict:
    mods = sorted(v.ev("__af.nodes('m')"), key=lambda n: n["name"])
    in_district = [m for m in mods if not m["parent"].startswith("solo:")]
    x = in_district[0]
    y = next(m for m in mods if m["id"] != x["id"])
    classes = v.ev("__af.nodes('c')")
    host = max((m for m in mods if any(c["parent"] == m["id"] for c in classes)), key=lambda m: (m["kids"], m["name"]))
    kids = [c for c in classes if c["parent"] == host["id"]]
    rects = {c["id"]: v.ev("id => __af.worldRect(id)", c["id"]) for c in kids}
    k = max(kids, key=lambda c: (rects[c["id"]]["y"], rects[c["id"]]["x"]))["id"]      # bottom-right card
    target = next(m["id"] for m in mods if m["id"] != host["id"])
    ds = designed(v)["designed"]["districts"]
    proposed = next((d["id"] for d in ds if d["status"] == "proposed" and d["members"]
                     and not ({x["id"], y["id"]} & set(d["members"]))), None)
    return {"X": x["id"], "Y": y["id"], "host": host["id"], "K": k, "target": target, "proposed": proposed}


def drag_some_block(v: Viewer, ids: dict) -> str:
    """Drag a block with the mouse somewhere it fits (a drop onto a neighbour is refused by the map)."""
    for mid in (ids["Y"], ids["X"], ids["host"]):
        frame(v, mid, 4)
        if v.drag_somewhere(mid):
            saved(v)
            return mid
    raise AssertionError("no block could be dragged anywhere")


def drag_class(v: Viewer, ids: dict) -> None:
    k = ids["K"]
    s_open = v.ev("id => __af.sOpen(id)", ids["host"])
    v.ev("([id, s]) => __af.centerAt(id, s)", [k, s_open * 1.15])
    v.settle(120)
    before = v.ev("id => __af.worldRect(id)", k)
    r = v.screen_rect(k)
    for dx, dy in ((r["w"] + 40, 0), (0, r["h"] + 40), (r["w"] + 40, r["h"] + 40)):
        v.drag(k, dx, dy, grab=(0.5, 0.7))
        if v.ev("id => __af.worldRect(id)", k) != before:
            saved(v)
            return
    raise AssertionError(f"the class {k} could not be moved inside its block")


def edit_everything(v: Viewer, ids: dict) -> dict:
    """Every phase-3 gesture, in order; returns what was created (ids read back from the page)."""
    made = {"dragged": drag_some_block(v, ids)}
    drag_class(v, ids)
    p = designed(v)["designed"]["layout"]["placements"]
    assert any(q["unit"] == ids["K"] and q.get("free") for q in p), "the class placement was not journaled"

    # districts: create with X, put Y in, take Y out, rename, validate a proposed one, create + delete another
    select(v, ids["X"])
    type_into(v, "#edDistrictName", "Atelier E2E")
    saved(v)
    atelier = next(d for d in districts(v).values() if d["name"] == "Atelier E2E")
    assert atelier["members"] == [ids["X"]] and atelier["status"] == "validated"
    made["district"] = atelier["id"]
    select(v, ids["Y"])
    v.page.select_option("#edDistrict", atelier["id"])
    v.page.click("[data-act=assign]")
    saved(v)
    assert districts(v)[atelier["id"]]["members"] == [ids["X"], ids["Y"]]
    select(v, ids["Y"])
    v.page.click("[data-act=unassign]")
    saved(v)
    assert districts(v)[atelier["id"]]["members"] == [ids["X"]]
    select(v, atelier["id"])
    type_into(v, "#edDistrictRename", "Atelier renommé")
    saved(v)
    assert districts(v)[atelier["id"]]["name"] == "Atelier renommé"
    if ids["proposed"]:
        select(v, ids["proposed"])
        v.page.click("[data-act=validateDistrict]")
        saved(v)
        assert districts(v)[ids["proposed"]]["status"] == "validated"
    select(v, ids["Y"])
    type_into(v, "#edDistrictName", "Jetable")
    saved(v)
    jetable = next(d["id"] for d in districts(v).values() if d["name"] == "Jetable")
    select(v, jetable)
    v.page.click("[data-act=deleteDistrict]")
    saved(v)
    assert jetable not in districts(v)

    # decisions: rename a responsibility, move a class, cut a train
    n_dec = len(designed(v)["designed"]["decisions"])
    select(v, ids["X"])
    type_into(v, "#edRename", "NouveauNomE2E")
    saved(v)
    select(v, ids["K"])
    v.page.select_option("#edMoveTo", ids["target"])
    v.page.click("[data-act=decMove]")
    saved(v)
    v.ev("__af.home()")
    v.settle(80)
    gares = v.ev("__af.gares()")
    assert gares, "no gare drawn at home"
    click(v, v.stage["x"] + gares[0]["x"], v.stage["y"] + gares[0]["y"])
    assert v.ev("__af.picked()") == "st"
    v.page.locator("[data-act=decCut]").first.click()
    saved(v)
    decs = v.ev("__af.decisions()")
    assert len(decs) == n_dec + 3 and [d["kind"] for d in decs[-3:]] == ["rename", "move", "cut"]
    made["cut"] = gares[0]["flows"][0]
    v.ev("__af.home()")
    v.settle(80)
    f = v.frame()
    assert f["decisionMarks"] > 0 and f["cutRuns"] > 0, f
    assert v.page.locator("#decList li").count() == n_dec + 3

    # chains: create, add 3 steps by clicking the map, reorder, remove one, validate
    type_into(v, "#edChainName", "Chaîne E2E")
    saved(v)
    chain = next(c for c in designed(v)["chains"] if c["name"] == "Chaîne E2E")
    made["chain"] = chain["id"]
    assert v.ev("__af.edit()")["picking"] == chain["id"]
    for nid in (ids["X"], ids["Y"], ids["K"]):
        x, y = aim(v, nid)
        click(v, v.stage["x"] + x, v.stage["y"] + y)
        saved(v)
        v.page.wait_for_timeout(450)
    steps = next(c for c in designed(v)["chains"] if c["id"] == chain["id"])["steps"]
    assert [s["anchors"][0]["element"] for s in steps] == [ids["X"], ids["Y"], ids["K"]], steps
    assert all(s["anchors"][0]["code"]["symbol"] for s in steps)
    v.page.keyboard.press("Escape")
    v.page.locator(f"#chains li.chain[data-chain='{chain['id']}']").wait_for()
    v.page.click("[data-act=stepUp][data-n='2']")
    saved(v)
    v.page.click("[data-act=stepRemove][data-n='2']")
    saved(v)
    steps = next(c for c in designed(v)["chains"] if c["id"] == chain["id"])["steps"]
    assert [s["anchors"][0]["element"] for s in steps] == [ids["Y"], ids["K"]]
    v.page.click(f"[data-act=chainValidate][data-chain='{chain['id']}']")
    saved(v)
    assert next(c for c in designed(v)["chains"] if c["id"] == chain["id"])["status"] == "validated"

    # Ctrl+Z / Ctrl+Y: lines of the journal
    v.page.mouse.click(v.stage["x"] + 3, v.stage["y"] + v.stage["height"] - 3)      # focus the page, not a field
    v.page.keyboard.press("Control+z")
    saved(v)
    assert next(c for c in designed(v)["chains"] if c["id"] == chain["id"])["status"] == "proposed"
    v.page.keyboard.press("Control+y")
    saved(v)
    assert next(c for c in designed(v)["chains"] if c["id"] == chain["id"])["status"] == "validated"
    return made


def snapshot(v: Viewer, ids: dict, made: dict) -> dict:
    v.ev("__af.home()")
    v.settle(80)
    watch = sorted({made["dragged"], ids["K"], ids["host"], ids["X"]})
    boxes = v.ev("() => Object.fromEntries(['q', 'm'].flatMap(k => __af.nodes(k)).map(n => [n.id, __af.worldRect(n.id)]))")
    return {"designed": designed(v), "boxes": boxes, "root": v.ev("__af.worldRect('root')"),
            "world": {i: v.ev("id => __af.worldRect(id)", i) for i in watch},
            "screen": {i: v.ev("id => __af.screenRect(id)", i) for i in watch},
            "decisions": v.ev("__af.decisions()")}


def reload(v: Viewer) -> None:
    v.page.reload()
    v.page.wait_for_function("window.__af && window.__af.ready", timeout=120000)
    v.settle(80)


def drop_class(extracted: dict, cid: str) -> dict:
    """The extraction of the same code after `cid` (and what hangs on it) was deleted from it."""
    ex = json.loads(json.dumps(extracted))
    gone = {u["id"] for u in ex["units"] if u["id"] == cid or u["parent"] == cid}
    ex["units"] = [u for u in ex["units"] if u["id"] not in gone]
    ex["relations"] = [r for r in ex["relations"] if r["from"] not in gone and r["to"] not in gone]
    for p in ex["ports"]:
        p["sites"] = [s for s in p["sites"] if s["unit"] not in gone]
    dead = {p["id"] for p in ex["ports"] if not p["sites"]}
    ex["ports"] = [p for p in ex["ports"] if p["id"] not in dead]
    ex["flows"] = [f for f in ex["flows"] if f["from"] not in dead and f["to"] not in dead]
    ex["source"]["commit"] = "fedcba9876"
    return ex


def test_every_edit_survives_a_reload_and_a_reextraction(served, tmp_path):
    model, v = served
    ids = choose(v)
    made = edit_everything(v, ids)
    before = snapshot(v, ids, made)
    assert v.errors == [] and v.external == []

    reload(v)
    after = snapshot(v, ids, made)
    assert after == before, "a reload changed the edited map"

    # re-extraction of the same code: nothing moves, nothing is lost
    v.page.wait_for_timeout(300)                         # the server's debounced cache write lands first
    assert reextract_cli([str(model), str(model)]) == 0
    reload(v)
    assert snapshot(v, ids, made) == before

    # the class the edits are about is deleted from the code: kept, and marked
    new = tmp_path / "new-extraction.json"
    new.write_text(json.dumps({"extracted": drop_class(load(model)["extracted"], ids["K"])}), encoding="utf-8")
    assert reextract_cli([str(model), str(new)]) == 0
    reload(v)
    again = designed(v)
    assert {d["id"] for d in again["designed"]["districts"]} == {d["id"] for d in before["designed"]["designed"]["districts"]}
    move = next(d for d in again["designed"]["decisions"] if d.get("kind") == "move")
    assert move["gone"] == [ids["K"]]
    assert v.page.locator("#decList li.gone").count() >= 1
    chain = next(c for c in again["chains"] if c["id"] == made["chain"])
    assert [s["anchors"][0]["element"] for s in chain["steps"]] == [ids["Y"], ids["K"]]
    anchor = chain["steps"][1]["anchors"][0]
    assert anchor["status"] == "broken" and anchor["reason"] == "element-gone"
    v.page.locator(f"#chains li.chain[data-chain='{made['chain']}']").click()
    assert v.page.locator("#chains li.step.broken").count() == 1
    assert len(again["chains"]) == len(before["designed"]["chains"])
    assert validate(load(model)).errors == []
    assert v.errors == [] and v.external == []
