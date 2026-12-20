"""The whole GroveEngine extraction of a project, from its root to a valid archifactory document.

WHAT : `extract_project(root, grove_map=None, ...)` -> Extraction (grove-map + source scan merged);
       `build_document(extracted, previous=None)` -> (document, re-extraction summary, new districts).
WHY  : one entry point (`python -m adapters.groveengine ROOT -o MODEL`) for a script or an agent: the grove-map
       facts, the scan of the SAME commit, the ownership rules, the proposed districts, and — when MODEL already
       exists — the designed layer and the chains carried over, with their anchors re-checked.
HOW  : the scan reads the files at the grove-map's commit through git (sources.py) when the checkout has that
       commit, so lines agree; otherwise it reads the working tree and says so (`commit_note`). Existing
       districts are kept as they are; only the blocks none of them holds get a proposal (adapters/common).
"""
from __future__ import annotations

import json
from pathlib import Path

from adapters.common.cpp_scan import scan_tree
from adapters.common.document import build_document
from adapters.common.sources import git_head, has_commit, list_sources

from .convert import Extraction


def load_grove_map(root: str | Path, grove_map: str | Path | None = None) -> tuple[dict, Path]:
    path = Path(grove_map) if grove_map else Path(root) / "grove-map.json"
    if not path.exists():
        raise FileNotFoundError(f"grove-map not found at {path}: run GroveEngine's grove_map on the project "
                                f"or pass --grove-map PATH")
    return json.loads(path.read_text(encoding="utf-8")), path


def scan_project(root: str | Path, gm: dict, jobs: int | None = None) -> tuple[dict[str, dict], str, int]:
    """Scan the project's C++ at the grove-map's commit: (facts by file, a note saying what was read, file count)."""
    root = str(root)
    sha = (gm["repo"].get("sha") or "").lower()
    commit = sha if sha and has_commit(root, sha) else None
    files = list_sources(root, commit)
    head = git_head(root)
    note = (f"sources read at the grove-map commit {sha[:9]}" if commit else
            f"grove-map commit {sha[:9] or '?'} absent from {root}: working tree read "
            f"(HEAD {head[:9] if head else 'n/a'}) — lines may disagree")
    return scan_tree(root, files, commit, jobs), note, len(files)


def extract_project(root: str | Path, grove_map: str | Path | None = None, modules=None,
                    repository: str | None = None, jobs: int | None = None) -> Extraction:
    gm, _ = load_grove_map(root, grove_map)
    scan, note, count = scan_project(root, gm, jobs)
    x = Extraction(gm, modules, repository, scan)
    x.commit_note = note
    x.stats["files scanned"] = count
    return x


__all__ = ["build_document", "extract_project", "load_grove_map", "scan_project"]
