"""E2E fixtures (a pytest plugin, loaded once by the root conftest.py): one headless browser for the session, and a
directory for the built viewer pages. A plugin rather than tests/e2e/conftest.py so the private E2E tests
(examples/private, git-ignored) share the SAME session browser: a second Playwright sync instance cannot start.

WHY : the viewer is judged in a real browser — Edge by default, Playwright's Chromium with
      ARCHIFACTORY_BROWSER=chromium (CI) — on what it draws. Where Playwright or that browser is missing,
      the E2E tests are skipped with the reason — the rest of the suite still runs.
"""
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def edge():
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")
    from archifactory.viewer.browser import browser_name, launch

    pw = sync_api.sync_playwright().start()
    try:
        browser = launch(pw)
    except Exception as exc:  # browser absent on this machine: say so, do not fail the suite
        pw.stop()
        pytest.skip(f"{browser_name()} cannot be launched (set ARCHIFACTORY_BROWSER=chromium after "
                    f"`python -m playwright install chromium`): {exc}")
    yield browser
    browser.close()
    pw.stop()


@pytest.fixture(scope="session")
def pages_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("viewer-pages")
