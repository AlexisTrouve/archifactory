"""E2E at scale: the viewer holds on every large model present on this machine — load, routing quality, drag time.

WHAT : for each model under examples/private (git-ignored; skipped where there is none): the page loads in Edge
       with no console error and no request off the machine, the first render is timed, every track is
       orthogonal and routed; a block of the biggest district is dragged with the mouse, the re-route is timed
       against the phase-3 budget (500 ms) and the routing quality re-checked; the direct calls, when the model
       has some, are drawn in their colour. Numbers are printed (`pytest -s`) for the report.
WHY  : bakery proves the behaviour; only a real model at scale proves the viewer stays usable. The public suite
       must not name a private module: the elements are chosen from what the page shows.
HOW  : same driver as the other E2E tests; the code is not embedded (the models alone are tens of MB).
"""
from __future__ import annotations

import pytest

from e2e.driver import PRIVATE_MODELS, Viewer, build_page

pytestmark = pytest.mark.skipif(not PRIVATE_MODELS, reason="no private model (examples/private is git-ignored)")

FIRST_RENDER_BUDGET_MS = 5000
# The re-route after a drag: ~0.95 s on a 287-block map before phase 3, ~0.1 s since the root lattice is re-routed
# incrementally (routing.js). The phase-3 target is the bound.
RELAYOUT_BUDGET_MS = 500
CALL_RGB = (0xFF, 0x6B, 0x6B)   # render.js KIND.call


@pytest.fixture(scope="module", params=PRIVATE_MODELS, ids=[p.name.replace(".archifactory.json", "") for p in PRIVATE_MODELS])
def page(request, pages_dir):
    sub = pages_dir / ("scale-" + request.param.stem)
    sub.mkdir(exist_ok=True)
    return build_page(request.param, sub)


@pytest.fixture()
def viewer(edge, page):
    v = Viewer(edge, page.as_uri())
    yield v
    v.close()


def red_pixels(v: Viewer) -> int:
    """Pixels of the canvas within a small distance of the call colour (what the eye would call the red track)."""
    return v.ev("""([r, g, b]) => {
        const cv = document.getElementById('cv'), d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
        let n = 0;
        for (let i = 0; i < d.length; i += 4)
            if (Math.abs(d[i] - r) < 24 && Math.abs(d[i + 1] - g) < 24 && Math.abs(d[i + 2] - b) < 24) n++;
        return n; }""", list(CALL_RGB))


def test_loads_clean_and_fast(viewer):
    perf = viewer.ev("__af.perf")
    blocks = len(viewer.ev("__af.nodes('m')"))
    print(f"\nperf: {perf} ; {blocks} blocks")
    assert perf["firstRenderMs"] < FIRST_RENDER_BUDGET_MS
    audit = viewer.ev("__af.audit()")["all"]
    print(f"audit: {audit['segs']} segments, {audit['diag']} diagonal, {audit['unrouted']} unrouted")
    assert audit["diag"] == 0 and audit["unrouted"] == 0
    assert viewer.errors == [] and viewer.external == []


def test_drag_reroutes_in_time(viewer):
    """A block of each of the three biggest districts, framed, dragged with the mouse where it has room."""
    districts = sorted((d for d in viewer.ev("__af.nodes('q')") if not d["solo"]), key=lambda d: (-d["kids"], d["id"]))
    blocks = viewer.ev("__af.nodes('m')")

    def drag_one(mid: str) -> bool:
        viewer.ev("([id, f]) => __af.frameNode(id, f)", [mid, 4])
        viewer.settle(100)
        return viewer.drag_somewhere(mid)

    for d in districts[:3]:
        n0 = viewer.ev("__af.perf.relayouts || 0")
        # the first block of the district that has room to move (a packed one is refused in every direction)
        mid = next((b for b in sorted(b["id"] for b in blocks if b["parent"] == d["id"]) if drag_one(b)), None)
        assert mid, f"no block of {d['id']} could be dragged anywhere"
        perf = viewer.ev("__af.perf")
        assert perf["relayouts"] > n0
        print(f"\ndrag {mid}: {perf['lastRelayoutMs']:.1f} ms ({perf['lastRelayoutScope']})")
        assert perf["lastRelayoutMs"] < RELAYOUT_BUDGET_MS
    audit = viewer.ev("__af.audit()")["all"]
    assert audit["diag"] == 0 and audit["unrouted"] == 0, audit
    assert viewer.errors == []


def test_direct_calls_are_drawn_red(viewer):
    districts = [d for d in viewer.ev("__af.nodes('q')") if not d["solo"]]
    # the district whose frame shows the most call segments
    best = None
    for d in districts:
        viewer.ev("([id, f]) => __af.frameNode(id, f)", [d["id"], 1.2])
        viewer.settle(30)
        f = viewer.frame()
        if f["kinds"]["call"] and (best is None or f["kinds"]["call"] > best[1]):
            best = (d["id"], f["kinds"]["call"])
    if best is None:
        pytest.skip("this model draws no direct call")
    viewer.ev("([id, f]) => __af.frameNode(id, f)", [best[0], 1.2])
    viewer.settle(100)
    f = viewer.frame()
    print(f"\n{best[0]}: segments by kind {f['kinds']}, red pixels {red_pixels(viewer)}")
    assert f["colors"]["call"].lower() == "#ff6b6b"
    assert red_pixels(viewer) > 0
    assert viewer.errors == []
