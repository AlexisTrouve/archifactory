"""E2E: `python -m archifactory.viewer capture` writes one shot per level, each shot AT its level.

WHAT : runs the capture command on the public SFML demo model and reads its JSON report: the shot named
       « uml » must have been taken at level 2, « membres » at 3, and so on.
WHY  : the README shows these captures as the zoom levels. On a real-sized model the UML level is only a few
       wheel notches wide and the viewer's open/close thresholds have hysteresis, so one notch back does not
       leave the members level: the « uml » shot came out as a second members shot.
HOW  : in a subprocess, because the command starts its own Playwright and a second sync Playwright cannot
       run inside this pytest session; the session browser fixture (`edge`) only gates the test, so a machine
       without the browser skips it with the reason.
"""
from __future__ import annotations

import json
import subprocess
import sys

from e2e.driver import ROOT

DEMO = ROOT / "examples" / "demo" / "sfml.archifactory.json"
LEVELS = ["quartiers", "blocs", "uml", "membres", "code"]


def test_each_capture_is_taken_at_its_level(edge, tmp_path):
    run = subprocess.run([sys.executable, "-m", "archifactory.viewer", "capture", str(DEMO),
                          "--out", str(tmp_path), "--prefix", "t"],
                         cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stderr[-2000:]
    shots = json.loads(run.stdout)["shots"]
    # « quartiers » is the home view: with few districts the home frame already shows them open (level 1)
    assert shots["quartiers"]["level"] <= 1
    assert {name: shots[name]["level"] for name in LEVELS[1:]} == {name: i for i, name in enumerate(LEVELS) if i}
    assert sorted(p.name for p in tmp_path.glob("t-*.png")) == sorted(
        [f"t-{i}-{name}.png" for i, name in enumerate(LEVELS)] + ["t-chaine.png"])
