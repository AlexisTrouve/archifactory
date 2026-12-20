"""Captures of the viewer: one PNG per zoom level, plus one with a chain highlighted.

WHAT : `capture(model_path, source_root, out_dir, prefix)` builds the standalone page, opens it in a headless browser
       and writes `<prefix>-0-quartiers.png` … `<prefix>-4-code.png` and `<prefix>-chaine.png`; it returns
       the frame measures of each shot (readable count, level, diagonals, lit elements) and the perf numbers.
WHY  : the levels are judged by eye on the real model (docs/captures/); the same gestures as the E2E tests
       (real wheel events) so a capture shows what a user sees, not a state forced through the hooks.
HOW  : the dive target is a member anchored by the first chain (else the first member of the model); the wheel
       is aimed at that member's box itself (the zoom is a homothety around the cursor, so it converges on it
       even while the member is still folded in « … N autres »), until the next level shows, then a few
       notches more so the level is seen settled, not on its threshold (stepped back if that overshoots).
       Browser: Edge by default, ARCHIFACTORY_BROWSER=chromium|chrome otherwise (archifactory/viewer/browser.py).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from archifactory.validate import load
from archifactory.viewer.browser import launch
from archifactory.viewer.bundle import build_bundle, standalone_html

LEVELS = ["quartiers", "blocs", "uml", "membres", "code"]
EXTRA_NOTCHES = 4        # past the threshold: the shot shows the level, not the instant it switches


def _dive_target(model: dict) -> str:
    units = {u["id"]: u for u in model["extracted"]["units"]}
    for chain in model["chains"]:
        for step in chain["steps"]:
            for anchor in step["anchors"]:
                if units.get(anchor["element"], {}).get("kind") == "member":
                    return anchor["element"]
    return next(u["id"] for u in model["extracted"]["units"] if u["kind"] in ("member", "function"))



def capture(model_path: Path, source_root, out_dir: Path, prefix: str, width: int = 1600, height: int = 900) -> dict:
    from playwright.sync_api import sync_playwright

    model = load(model_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        page_file = Path(tmp) / "viewer.html"
        page_file.write_text(standalone_html(build_bundle(model, source_root, name=model_path.name)), encoding="utf-8")
        with sync_playwright() as pw:
            browser = launch(pw)
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto(page_file.as_uri())
            page.wait_for_function("window.__af && window.__af.ready", timeout=30000)
            stage = page.locator("#cv").bounding_box()

            def settle() -> None:
                page.wait_for_function("__af.settled()", timeout=5000)
                page.wait_for_timeout(30)

            def shot(name: str) -> dict:
                settle()
                page.wait_for_timeout(200)
                page.screenshot(path=str(out_dir / f"{prefix}-{name}.png"))
                f = page.evaluate("__af.frame()")
                return {k: f[k] for k in ("level", "readable", "diag", "lit", "runs", "codeAbsent")}

            def wheel_toward(node_id: str, delta: int = -120) -> None:
                r = page.evaluate("id => __af.screenRect(id)", node_id)
                x = min(max(r["x"] + r["w"] / 2, 5), stage["width"] - 5) + stage["x"]
                y = min(max(r["y"] + r["h"] / 2, 5), stage["height"] - 5) + stage["y"]
                page.mouse.move(x, y)
                page.mouse.wheel(0, delta)
                settle()

            def back_into(node_id: str, level: int) -> None:
                # The viewer opens and closes with hysteresis, and on a real-sized model a level can be only a
                # few notches wide: one notch back may not leave the next level. Step back in third-notches
                # until the frame sits in `level` again (bounded: a level that cannot be reached is shot as is).
                for _ in range(60):
                    if page.evaluate("__af.frame().level") <= level:
                        return
                    wheel_toward(node_id, 40)

            report = {"perf": page.evaluate("__af.perf"), "shots": {}}
            settle()
            report["shots"][LEVELS[0]] = shot(f"0-{LEVELS[0]}")
            target = _dive_target(model)
            for level in range(1, 5):
                for _ in range(260):
                    if page.evaluate("__af.frame().level") >= level:
                        break
                    wheel_toward(target)
                back_into(target, level)            # the threshold notch itself may cross two levels
                for _ in range(EXTRA_NOTCHES if level < 4 else 0):
                    wheel_toward(target)
                    if page.evaluate("__af.frame().level") > level:
                        back_into(target, level)    # too far: step back into the level
                        break
                report["shots"][LEVELS[level]] = shot(f"{level}-{LEVELS[level]}")
            if model["chains"]:
                page.evaluate("__af.home()")
                page.locator("#chains li.chain").first.click()
                report["shots"]["chaine"] = shot("chaine")
            browser.close()
    report["target"] = target
    return report
