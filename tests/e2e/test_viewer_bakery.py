"""E2E: the viewer on the public bakery example, in a real headless Edge — wheel, click, drag, export.

WHAT : every board-6/7/8 behaviour the phase-1 viewer promises, checked on what a frame DREW:
       home frame clean (no console error, no request off the machine, no diagonal, <= 15 readable);
       a chain lit at every level while the wheel dives quarters -> blocks -> UML -> members -> code;
       the block -> UML opening continuous (homothety residual <= 0.5 px) with instant texts (alpha in {0,1})
       and a round trip that brings the block back to the pixel; a dragged block re-routes its tracks and its
       position exports as a designed layer the validator accepts and the viewer reproduces; a broken anchor
       shows as broken; the page opens from ?model= over the stdlib server and from the file picker.
WHY  : an E2E test that does not click does not exist; reading the code proves nothing about the pixels.
HOW  : tests/e2e/driver.py drives the page with page.mouse (real pointer + wheel events on the canvas) and
       reads back window.__af, the viewer's measured frame state.
"""
from __future__ import annotations

import json
import threading

import pytest

from archifactory.validate import load, validate
from archifactory.viewer.__main__ import make_server

from e2e.driver import BAKERY, ROOT, Viewer, build_page, continuity_sweep

BUDGET = 15
OVEN = "module:OvenModule"
CLOCK = "module:ClockModule"


@pytest.fixture(scope="module")
def bakery_page(pages_dir):
    return build_page(BAKERY, pages_dir)


@pytest.fixture()
def viewer(edge, bakery_page):
    v = Viewer(edge, bakery_page.as_uri(), accept_downloads=True)
    yield v
    v.close()


def assert_clean_frame(f: dict, where: str) -> None:
    assert f["readable"] <= BUDGET, f"{where}: {f['readable']} readable > {BUDGET}: {f['names']}"
    assert f["diag"] == 0, f"{where}: {f['diag']} diagonal segment(s)"
    assert set(f["textAlpha"]) <= {0, 1}, f"{where}: text drawn at alpha {f['textAlpha']}"


def test_home_frame_is_clean(viewer):
    f = viewer.frame()
    assert_clean_frame(f, "home")
    assert f["level"] == 0
    audit = viewer.ev("__af.audit()")["all"]
    assert audit["segs"] > 0 and audit["diag"] == 0 and audit["unrouted"] == 0, audit
    assert viewer.errors == [] and viewer.external == []


def test_chain_lit_at_every_level_down_to_code(viewer):
    viewer.click_chain("Bake the bread")
    assert viewer.ev("__af.selection()")["chain"] == "chain:cuire-le-pain"
    seen: dict[int, dict] = {}

    def check(f):
        assert_clean_frame(f, f"level {f['level']}")
        assert f["lit"] > 0, f"level {f['level']}: the chosen chain is not lit"
        seen.setdefault(f["level"], f)

    check(viewer.frame())
    viewer.zoom_on("district:production", 1, on_step=check)
    viewer.zoom_on(OVEN, 2, on_step=check)
    viewer.zoom_on("class:bakery::OvenModule", 3, on_step=check)
    viewer.zoom_on("member:bakery::OvenModule::bake", 4, on_step=check)
    assert sorted(seen) == [0, 1, 2, 3, 4], f"levels seen: {sorted(seen)}"
    # bakery ships no checkout: the code level must say why instead of drawing nothing
    assert viewer.frame()["codeAbsent"] is True
    assert viewer.errors == [] and viewer.external == []


def test_block_opening_is_continuous_with_instant_texts(viewer):
    r = continuity_sweep(viewer, OVEN, ["class:bakery::OvenModule", "class:bakery::Oven", "class:bakery::Heater"])
    assert r["t_max"] == 1 and r["t_min"] == 0, r
    assert r["worst"] <= 0.5, f"geometry jumps by {r['worst']:.3f} px during the opening"
    assert r["texts"] <= {0, 1}, f"text opacities seen: {r['texts']}"
    assert r["max_readable"] <= BUDGET and r["diag"] == 0
    for k in ("x", "y", "w", "h"):
        assert abs(r["start"][k] - r["end"][k]) <= 0.5, f"round trip moved the block: {r['start']} -> {r['end']}"
    assert viewer.errors == []


def test_drag_reroutes_and_exports_a_designed_layer(viewer, pages_dir):
    before = viewer.ev("id => __af.worldRect(id)", CLOCK)
    routes_before = viewer.ev("__af.routes('root')")
    relayouts = viewer.ev("__af.perf.relayouts || 0")
    viewer.drag(CLOCK, 140, 90)
    after = viewer.ev("id => __af.worldRect(id)", CLOCK)
    assert (after["x"], after["y"]) != (before["x"], before["y"]), "the block did not move"
    assert viewer.ev("__af.perf.relayouts") > relayouts, "no re-route after the drag"
    assert viewer.ev("__af.routes('root')") != routes_before, "tracks unchanged after the drag"
    assert viewer.frame()["diag"] == 0
    assert viewer.ev("__af.audit()")["all"]["diag"] == 0

    with viewer.page.expect_download() as dl:
        viewer.page.click("#exportBtn")
    path = pages_dir / "bakery.designed.json"
    dl.value.save_as(path)
    designed = json.loads(path.read_text(encoding="utf-8"))
    model = load(BAKERY)
    model["designed"] = designed
    report = validate(model)
    assert report.errors == [], report.errors
    # the exported layer, reopened, puts the block exactly where it was dropped
    sub = pages_dir / "reopen"
    sub.mkdir(exist_ok=True)
    again = Viewer(viewer.page.context.browser, build_page(BAKERY, sub, designed=designed).as_uri())
    try:
        assert again.ev("id => __af.worldRect(id)", CLOCK) == after
    finally:
        again.close()


def test_broken_anchor_is_visible(viewer):
    viewer.click_chain("Sell")
    note = viewer.page.locator("#chainNote")
    assert note.is_visible() and "2" in note.inner_text()
    assert viewer.page.locator("#chains li.step.broken").count() == 1
    broken = [s for c in viewer.ev("__af.chains()") if c["id"] == "chain:vendre" for s in c["steps"] if s["broken"]]
    assert len(broken) == 1 and broken[0]["n"] == 2


def test_serve_opens_a_model_by_query(edge):
    server = make_server(ROOT, None, 0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        v = Viewer(edge, f"http://127.0.0.1:{port}/?model=examples/synthetic/bakery.archifactory.json")
        try:
            assert v.ev("__af.nodes('m')").__len__() == 4
            assert_clean_frame(v.frame(), "served")
            assert v.errors == [] and v.external == []
        finally:
            v.close()
    finally:
        server.shutdown()
        server.server_close()


def test_open_by_file_picker_and_refuse_garbage(edge, tmp_path):
    from archifactory.viewer.bundle import VIEWER_DIR
    page = edge.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto((VIEWER_DIR / "index.html").as_uri())
        assert page.locator("#empty").is_visible()
        page.set_input_files("#file", str(BAKERY))
        page.wait_for_function("window.__af && window.__af.ready", timeout=10000)
        assert page.evaluate("__af.nodes('m').length") == 4
        bad = tmp_path / "bad.archifactory.json"
        bad.write_text("{ not json", encoding="utf-8")
        page.set_input_files("#file", str(bad))
        page.wait_for_function("!document.getElementById('error').hidden", timeout=5000)
        assert errors == []
    finally:
        page.close()
