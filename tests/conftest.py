"""Shared fixtures: the public synthetic example, and every private example found on this machine.

WHY : every test starts from a FRESH deep copy, so a mutation in one test never leaks into another.
      Private examples (examples/private/, git-ignored) describe proprietary code: the public suite only
      checks they validate; their content-specific tests live next to them, out of the published tree.
"""
import copy
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC = ROOT / "examples" / "synthetic" / "bakery.archifactory.json"
PRIVATE_EXAMPLES = sorted((ROOT / "examples" / "private").glob("*.archifactory.json"))
MINI_GROVE_MAP = ROOT / "tests" / "fixtures" / "mini-grove-map.json"

_cache: dict[Path, dict] = {}


def _load(path: Path) -> dict:
    if path not in _cache:
        _cache[path] = json.loads(path.read_text(encoding="utf-8"))
    return copy.deepcopy(_cache[path])


@pytest.fixture
def bakery() -> dict:
    return _load(SYNTHETIC)


@pytest.fixture
def mini_grove_map() -> dict:
    return _load(MINI_GROVE_MAP)


@pytest.fixture(params=PRIVATE_EXAMPLES or [None], ids=[p.name for p in PRIVATE_EXAMPLES] or ["none"])
def private_example(request) -> dict:
    if request.param is None:
        pytest.skip("no private example on this machine (examples/private is not published)")
    return _load(request.param)
