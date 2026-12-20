"""Re-extraction: swap the extracted layer, keep what humans and agents wrote, re-verify every anchor.

WHAT : `reextract(doc, new_extracted, source_root=None)` returns a NEW document whose `extracted` layer
       is the fresh one and whose `designed` and `chains` layers are carried over untouched, except the
       anchor statuses, which are recomputed. It also returns a summary of what changed.
WHY  : the extracted layer is disposable (the code is the truth), the designed layer and the chains are
       not (they are decisions). Deleting a district because a module was renamed, or silently keeping
       an anchor "ok" on a function that no longer exists, would both lie to the human.
HOW  : nothing designed is deleted — dangling references are reported by validate() as warnings.
       An anchor is `ok` when (1) its element id is still extracted and, if the source tree is given,
       (2) its symbol is still found in its file: the line is then moved to the nearest occurrence.
       Otherwise it is `broken` with the reason (`element-gone` / `code-gone`). A broken anchor whose
       element comes back is ok again. A chain's status is NEVER changed here: validation is a human act.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

_EXTRACTED_SECTIONS = ("units", "carriers", "ports", "flows", "relations")


@dataclass
class Summary:
    broken: list[str] = field(default_factory=list)      # "<chain>/<step> -> <element>: <reason>"
    repaired: list[str] = field(default_factory=list)    # was broken, ok again
    moved: list[str] = field(default_factory=list)       # code line re-found elsewhere in the file
    decisions_gone: list[str] = field(default_factory=list)  # "<decision> -> <ref>": a decision whose element is gone


def extracted_ids(extracted: dict) -> set[str]:
    return {o["id"] for s in _EXTRACTED_SECTIONS for o in extracted[s]}


def _find_symbol(source_root: Path, file: str, line: int, symbol: str) -> int | None:
    """Line (1-based) of the occurrence of `symbol` nearest to `line`, or None when file/symbol is gone."""
    path = source_root / file
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return None
    word = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(symbol) + r"(?![A-Za-z0-9_])")
    hits = [i + 1 for i, text in enumerate(lines) if word.search(text)]
    if not hits:
        return None
    return min(hits, key=lambda n: (abs(n - line), n))


def recheck_anchors(doc: dict, source_root: str | Path | None = None) -> Summary:
    """Recompute every anchor status IN PLACE against doc['extracted'] (and the source tree if given)."""
    summary = Summary()
    present = extracted_ids(doc["extracted"])
    commit = doc["extracted"]["source"]["commit"]
    root = Path(source_root) if source_root is not None else None
    for chain in doc["chains"]:
        for step in chain["steps"]:
            for a in step["anchors"]:
                where = f"{chain['id']}/{step['id']} -> {a['element']}"
                was_broken = a["status"] == "broken"
                reason = None
                if a["element"] not in present:
                    reason = "element-gone"
                elif root is not None:
                    code = a["code"]
                    found = _find_symbol(root, code["file"], code["line"], code["symbol"])
                    if found is None:
                        reason = "code-gone"
                    elif found != code["line"]:
                        summary.moved.append(f"{where}: {code['file']}:{code['line']} -> {found}")
                        code["line"] = found
                a["checkedAt"] = commit
                if reason:
                    a["status"], a["reason"] = "broken", reason
                    summary.broken.append(f"{where}: {reason}")
                else:
                    a["status"] = "ok"
                    a.pop("reason", None)
                    if was_broken:
                        summary.repaired.append(where)
    return summary


def recheck_decisions(doc: dict) -> list[str]:
    """Mark IN PLACE each decision whose elements are gone: `gone` lists the references (about, and the target
    block of a move) that resolve nowhere; it disappears when they all resolve again. A decision is never deleted
    because the code changed: it may be exactly what the refactor was about. Returns "<decision> -> <ref>" lines."""
    ds = doc["designed"]
    present = (extracted_ids(doc["extracted"]) | {d["id"] for d in ds["districts"]}
               | {d["id"] for d in ds["decisions"]} | {c["id"] for c in doc["chains"]})
    out = []
    for dec in ds["decisions"]:
        refs = list(dec["about"]) + ([dec["to"]] if dec.get("kind") == "move" and dec.get("to") else [])
        gone = [r for r in refs if r not in present]
        if gone:
            dec["gone"] = gone
            out.extend(f"{dec['id']} -> {r}" for r in gone)
        else:
            dec.pop("gone", None)
    return out


def reextract(doc: dict, new_extracted: dict, source_root: str | Path | None = None) -> tuple[dict, Summary]:
    out = {
        "format": doc["format"],
        "extracted": copy.deepcopy(new_extracted),
        "designed": copy.deepcopy(doc["designed"]),
        "chains": copy.deepcopy(doc["chains"]),
    }
    summary = recheck_anchors(out, source_root)
    summary.decisions_gone = recheck_decisions(out)
    return out, summary


def main(argv: list[str] | None = None) -> int:
    """CLI: python -m archifactory.reextract DOC NEW_EXTRACTED [--source-root DIR] [-o OUT]

    NEW_EXTRACTED is either a bare extracted layer or a full document (its `extracted` key is used).
    """
    import argparse
    import sys

    from .journal import load_model, write_doc
    from .validate import load

    ap = argparse.ArgumentParser(prog="python -m archifactory.reextract")
    ap.add_argument("doc")
    ap.add_argument("new_extracted")
    ap.add_argument("--source-root", help="checkout of the extracted commit: also re-find each anchor's symbol")
    ap.add_argument("-o", "--out", help="output file (default: overwrite DOC)")
    args = ap.parse_args(argv)
    new = load(args.new_extracted)
    # The previous designed/chains are what the edit journal says (archifactory/journal.py), not the file's cache;
    # written in place, the journal stays next to the model and its replay runs on the new extraction.
    out, summary = reextract(load_model(args.doc), new.get("extracted", new), args.source_root)
    write_doc(args.out or args.doc, out)
    for label, items in (("broken", summary.broken), ("repaired", summary.repaired), ("moved", summary.moved),
                         ("decision gone", summary.decisions_gone)):
        for item in items:
            print(f"{label}: {item}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
