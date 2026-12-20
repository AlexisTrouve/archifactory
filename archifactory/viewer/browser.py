"""Which browser the captures and the E2E tests drive (Playwright, headless).

WHAT : `launch(playwright)` starts the browser named by `ARCHIFACTORY_BROWSER`: `msedge` (default), `chrome`, or
       `chromium` (Playwright's own build, installed by `python -m playwright install chromium`).
WHY  : the viewer was judged in Edge on the author's machine; a CI runner has no Edge but can install
       Playwright's Chromium in one command. One switch, read in one place, rather than a channel per caller.
HOW  : `msedge` / `chrome` are Playwright CHANNELS of the installed browser; `chromium` launches without a channel.
"""
from __future__ import annotations

import os

BROWSERS = ("msedge", "chrome", "chromium")


def browser_name() -> str:
    name = os.environ.get("ARCHIFACTORY_BROWSER", "msedge")
    if name not in BROWSERS:
        raise ValueError(f"ARCHIFACTORY_BROWSER={name!r}: expected one of {', '.join(BROWSERS)}")
    return name


def launch(playwright):
    name = browser_name()
    if name == "chromium":
        return playwright.chromium.launch(headless=True)
    return playwright.chromium.launch(channel=name, headless=True)
