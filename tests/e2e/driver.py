"""Driver of the viewer in a real Edge (headless): open a model, wheel, click, drag — and measure.

WHAT : `Viewer` wraps a Playwright page on a built viewer page. It records every console error, page error
       and request that leaves the machine, and offers the gestures the tests make: wheel at a point, zoom
       on a box until a level is reached, click a chain in the list, drag a block with the mouse.
WHY  : an E2E test that does not click does not exist (the project's testing rule): every gesture
       below goes through page.mouse / page.click, i.e. real pointer and wheel events on the canvas.
       What the frame DREW is read back through window.__af (the viewer's proof hooks).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from archifactory.validate import load
from archifactory.viewer.bundle import build_bundle, standalone_html

WHEEL_FACTOR = 0.0015          # the page maps a wheel deltaY to a zoom factor exp(-deltaY * 0.0015)
LOCAL_SCHEMES = ("file:", "data:", "blob:", "about:")

ROOT = Path(__file__).resolve().parents[2]
BAKERY = ROOT / "examples" / "synthetic" / "bakery.archifactory.json"
# Private models (git-ignored): the public tests run on whatever sits there, without naming any of it.
PRIVATE_MODELS = sorted((ROOT / "examples" / "private").glob("*.archifactory.json"))


def build_page(model_path: Path, out_dir: Path, source_root=None, designed: dict | None = None) -> Path:
    model = load(model_path)
    if designed is not None:
        model["designed"] = designed
    bundle = build_bundle(model, source_root, name=model_path.name)
    out = out_dir / (model_path.name.replace(".archifactory.json", "") + ".html")
    out.write_text(standalone_html(bundle), encoding="utf-8")
    return out


class Viewer:
    def __init__(self, browser, url: str, width: int = 1600, height: int = 900, accept_downloads: bool = False):
        self.context = browser.new_context(viewport={"width": width, "height": height}, accept_downloads=accept_downloads)
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.external: list[str] = []
        self.page.on("console", lambda m: m.type == "error" and self.errors.append(m.text))
        self.page.on("pageerror", lambda e: self.errors.append("pageerror: " + str(e)))
        self.page.on("request", self._request)
        self.page.goto(url)
        self.page.wait_for_function("window.__af && window.__af.ready", timeout=30000)
        self.settle()
        self.stage = self.page.locator("#cv").bounding_box()

    def _request(self, req) -> None:
        url = req.url
        if url.startswith(LOCAL_SCHEMES) or url.startswith("http://127.0.0.1:"):
            return
        self.external.append(url)

    def close(self) -> None:
        self.context.close()

    # ---------- reading ----------
    def ev(self, js: str, arg=None):
        return self.page.evaluate(js, arg) if arg is not None else self.page.evaluate(js)

    def frame(self) -> dict:
        return self.ev("__af.frame()")

    def settle(self, extra_ms: int = 30) -> None:
        self.page.wait_for_function("__af.settled()", timeout=5000)
        self.page.wait_for_timeout(extra_ms)

    def screen_rect(self, node_id: str) -> dict:
        return self.ev("id => __af.screenRect(id)", node_id)

    def center_of(self, node_id: str) -> tuple[float, float]:
        r = self.screen_rect(node_id)
        return self.stage["x"] + r["x"] + r["w"] / 2, self.stage["y"] + r["y"] + r["h"] / 2

    # ---------- gestures ----------
    def wheel_at(self, x: float, y: float, delta: float) -> None:
        self.page.mouse.move(x, y)
        self.page.mouse.wheel(0, delta)
        self.settle()

    def zoom_on(self, node_id: str, until_level: int, delta: float = -120, max_steps: int = 220, on_step=None) -> list[dict]:
        """Wheel IN with the cursor on a box (re-aimed each notch) until the frame reaches a level."""
        frames = []
        for _ in range(max_steps):
            x, y = self.center_of(node_id)
            x = min(max(x, self.stage["x"] + 5), self.stage["x"] + self.stage["width"] - 5)
            y = min(max(y, self.stage["y"] + 5), self.stage["y"] + self.stage["height"] - 5)
            self.wheel_at(x, y, delta)
            f = self.frame()
            frames.append(f)
            if on_step:
                on_step(f)
            if f["level"] >= until_level:
                return frames
        raise AssertionError(f"level {until_level} never reached zooming on {node_id}: last frame {json.dumps(frames[-1])[:400]}")

    def click_chain(self, chain_name: str) -> None:
        self.page.locator("#chains li.chain", has_text=chain_name).click()
        self.settle()

    def drag(self, node_id: str, dx: float, dy: float, grab: tuple[float, float] = (0.5, 0.5), steps: int = 12) -> None:
        r = self.screen_rect(node_id)
        x = self.stage["x"] + r["x"] + r["w"] * grab[0]
        y = self.stage["y"] + r["y"] + r["h"] * grab[1]
        m = self.page.mouse
        m.move(x, y)
        m.down()
        for i in range(1, steps + 1):
            m.move(x + dx * i / steps, y + dy * i / steps)
            self.page.wait_for_timeout(16)
        m.up()
        self.settle()

    def drag_somewhere(self, node_id: str, dist: float = 160) -> bool:
        """Drag a block with the mouse in the first direction where the map accepts it (a drop onto a neighbour
        or into another district's street is refused). True when it moved."""
        before = self.ev("id => __af.worldRect(id)", node_id)
        for dx, dy in ((0, dist), (dist, 0), (0, -dist), (-dist, 0), (dist * 0.6, dist * 0.6)):
            self.drag(node_id, dx, dy, grab=(0.5, 0.04))
            if self.ev("id => __af.worldRect(id)", node_id) != before:
                return True
        return False

    def shot(self, path: Path) -> None:
        # Edge headless sometimes answers "Unable to capture screenshot": retry a few times
        for attempt in range(4):
            try:
                self.page.screenshot(path=str(path))
                return
            except Exception:
                if attempt == 3:
                    raise
                self.page.wait_for_timeout(150)


def homothety_residual(prev: dict, cur: dict, k: float, cx: float, cy: float) -> float:
    """Largest distance (px) between a rect's corners and the pure homothety of the previous rect around the cursor."""
    worst = 0.0
    for (x0, y0), (x1, y1) in [((prev["x"], prev["y"]), (cur["x"], cur["y"])),
                               ((prev["x"] + prev["w"], prev["y"] + prev["h"]), (cur["x"] + cur["w"], cur["y"] + cur["h"]))]:
        px, py = cx + (x0 - cx) * k, cy + (y0 - cy) * k
        worst = max(worst, math.hypot(x1 - px, y1 - py))
    return worst


TEXT_KEYS = ("card", "title", "name", "det")


def continuity_sweep(v: Viewer, block_id: str, class_ids: list[str], dy: float = 30) -> dict:
    """Board 8's proof: wheel in through a block's card -> UML passage and back, at the block's centre.

    Returns the worst homothety residual, the text opacities seen, the max readable count, the diagonals and
    the block rect at the start and at the end of the round trip.
    """
    s_open = v.ev("id => __af.sOpen(id)", block_id)
    s_start = s_open * 0.36
    v.ev("([id, s]) => __af.centerAt(id, s)", [block_id, s_start])
    cx, cy = v.stage["width"] / 2, v.stage["height"] / 2
    v.page.mouse.move(v.stage["x"] + cx, v.stage["y"] + cy)
    v.settle(150)
    ids = [block_id] + class_ids
    rows = []

    def snap(direction: str) -> None:
        v.settle(30)
        rows.append((direction, v.ev("ids => __af.probe(ids)", ids)))

    snap("in")
    f = math.exp(dy * WHEEL_FACTOR)
    n_min = math.ceil(math.log(1.35 / 0.36) / math.log(f))
    i, done = 0, 0
    while i < 80 and (i < n_min or rows[-1][1]["items"][block_id]["t"] < 1 or i < done + 2):
        i += 1
        v.page.mouse.wheel(0, -dy)
        snap("in")
        if rows[-1][1]["items"][block_id]["t"] < 1:
            done = i
    for _ in range(i):
        v.page.mouse.wheel(0, dy)
        snap("out")
    worst, texts, max_readable, diag, ts = 0.0, set(), 0, 0, []
    for (d0, p0), (d1, p1) in zip(rows, rows[1:]):
        k = p1["s"] / p0["s"]
        for c in ids:
            worst = max(worst, homothety_residual(p0["items"][c]["rect"], p1["items"][c]["rect"], k, cx, cy))
    for _, p in rows:
        max_readable = max(max_readable, p["readable"])
        diag += p["diag"]
        texts.update(p["textAlpha"])
        ts.append(p["items"][block_id]["t"])
        for c in ids:
            for key in TEXT_KEYS:
                if key in p["items"][c]:
                    texts.add(p["items"][c][key])
    return {"worst": worst, "texts": texts, "max_readable": max_readable, "diag": diag, "steps": i,
            "t_max": max(ts), "t_min": min(ts),
            "start": rows[0][1]["items"][block_id]["rect"], "end": rows[-1][1]["items"][block_id]["rect"]}
