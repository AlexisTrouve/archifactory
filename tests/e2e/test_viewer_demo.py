"""E2E: the viewer on the public SFML demo model (examples/demo), in a real headless browser.

WHAT : the dive quarters -> blocks -> UML -> members on a real C++ project, with the frame's level checked
       against what is actually open: level 3 (« Membres ») only when a CLASS is open.
WHY  : a block of a real project holds more classes than its budget, so the classes are folded into buckets
       (« … 12 autres classes ») — an open bucket must not pass for an open class (the ladder would say
       « Membres » on a UML view). The bakery example never folds classes, so only a real-sized model checks it.
HOW  : tests/e2e/driver.py wheels on sf::Sprite::draw with real wheel events; after each notch the frame
       (__af.frame) and the open nodes (__af.open) are read back and compared.
"""
from __future__ import annotations

import pytest

from e2e.driver import ROOT, Viewer, build_page

DEMO = ROOT / "examples" / "demo" / "sfml.archifactory.json"
TARGET = "member:sf::Sprite::draw"


@pytest.fixture(scope="module")
def demo_page(pages_dir):
    return build_page(DEMO, pages_dir)


@pytest.fixture()
def viewer(edge, demo_page):
    v = Viewer(edge, demo_page.as_uri())
    yield v
    v.close()


def test_members_level_only_with_a_class_open(viewer):
    classes = {n["id"] for n in viewer.ev("__af.nodes('c')")}
    seen: dict[int, list] = {}

    def check(f: dict) -> None:
        opened = viewer.ev("__af.open()")
        seen.setdefault(f["level"], opened)
        assert f["diag"] == 0, f"level {f['level']}: diagonal segment(s)"
        if f["level"] == 3:
            assert classes & set(opened), f"level 3 with no class open (only buckets?): {opened}"

    viewer.zoom_on(TARGET, until_level=3, on_step=check)
    # every level from blocks to members is passed through (the home frame, level 0, precedes the first notch)
    assert {1, 2, 3} <= set(seen), f"levels seen: {sorted(seen)}"
    assert viewer.errors == [] and viewer.external == []
