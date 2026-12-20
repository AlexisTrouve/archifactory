"""Root conftest: the E2E browser fixtures for every test directory (tests/e2e, examples/private).

WHY : pytest only honours `pytest_plugins` in the root conftest; the fixtures are session-scoped and must exist
      once (tests/e2e/browser.py).
"""
pytest_plugins = ["e2e.browser"]
