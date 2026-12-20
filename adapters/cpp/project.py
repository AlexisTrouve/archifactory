"""The whole generic C++ extraction of a project, from its root directory to an extracted layer.

WHAT : `extract(root, depth=None, excludes=(), repository=None, jobs=None, includes=True)` -> Extraction
       (adapters/cpp/convert.py), with `commit_note` saying what was read and `folder_of` for the districts.
WHY  : one entry point (`python -m adapters.cpp ROOT -o MODEL`) for a script or an agent, on any C++ tree.
HOW  : when ROOT is the top of a git work tree, the files are listed and read AT HEAD through git (the checkout
       is never touched; the viewer later reads the code at the same commit, so lines agree), and the source
       commit is HEAD. Otherwise the directory is walked and the "commit" is a content fingerprint (SHA-1 of the
       sorted paths and file hashes): the same tree always gives the same fingerprint, any edit changes it.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import subprocess
from pathlib import Path

from adapters.common.cpp_scan import scan_tree
from adapters.common.sources import DEFAULT_EXCLUDES, list_sources

from .blocks import Blocks
from .classmodel import build_class_model
from .convert import ADAPTER, Extraction

# grove_map's defaults (unit tests, vendored code, build trees) + what generic projects add: tests written next to
# their code (leveldb's `*_test.cc`), benchmarks, and the usual names of vendored dependencies.
GENERIC_EXCLUDES = DEFAULT_EXCLUDES + (
    "*_test.cc", "*_test.cpp", "*_test.cxx", "*_tests.cc", "*_tests.cpp", "*_unittest.cc", "*_unittest.cpp",
    "*_bench.cc", "*_bench.cpp", "extlibs/*", "*/extlibs/*", "deps/*", "*/deps/*", "3rdparty/*", "*/3rdparty/*")


def _git(root: str, *args: str) -> str | None:
    try:
        return subprocess.run(["git", "-C", root, *args], capture_output=True, check=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _git_revision(root: str) -> tuple[str, str] | None:
    """(HEAD, its commit time in UTC) when `root` is the top of a git work tree, else None."""
    top = _git(root, "rev-parse", "--show-toplevel")
    if not top or Path(top).resolve() != Path(root).resolve():
        return None
    head = _git(root, "rev-parse", "HEAD")
    when = _git(root, "show", "-s", "--format=%ct", "HEAD")
    if not head or not when:
        return None
    stamp = _dt.datetime.fromtimestamp(int(when), _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return head.lower(), stamp


def extract(root: str | Path, depth: int | None = None, excludes=(), repository: str | None = None,
            jobs: int | None = None, includes: bool = True) -> Extraction:
    root = str(Path(root))
    rev = _git_revision(root)
    commit = rev[0] if rev else None
    files = list_sources(root, commit, GENERIC_EXCLUDES + tuple(excludes))
    if not files:
        raise FileNotFoundError(f"no C/C++ source under {root} (after the exclusions)")
    scan = scan_tree(root, files, commit, jobs)
    if rev:
        sha, generated, note = rev[0], rev[1], f"sources read at HEAD {rev[0][:9]}"
    else:
        sha = hashlib.sha1("".join(f"{f}\0{scan[f]['sha1']}\n" for f in sorted(scan)).encode()).hexdigest()
        generated = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        note = f"{root} is not the top of a git work tree: working tree read, content fingerprint {sha[:9]}"
    blocks = Blocks(sorted(scan), depth)
    source = {"repository": repository or Path(root).resolve().name, "commit": sha, "generatedAt": generated,
              "extractor": f"{ADAPTER} (source scan, tree-sitter-cpp)"}
    x = Extraction(build_class_model(scan, blocks), blocks, source, includes)
    x.commit_note = note
    x.stats["files scanned"] = len(scan)
    return x
