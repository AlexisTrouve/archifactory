"""From a fresh extracted layer to a written, valid archifactory document — shared by every adapter's CLI.

WHAT : `build_document(extracted, previous=None)` -> (document, re-extraction summary, new districts);
       `write_extraction(out, extracted)` does the whole CLI step: keep what the model file (or its edit journal)
       already holds, propose districts for the blocks none holds, write, journal the proposals, validate.
WHY  : re-running an adapter must always be safe: the designed layer and the chains are human / agent work,
       never lost (docs/langage.md §5 and §9). That rule is the same whatever adapter produced the layer, so it
       lives once.
HOW  : `previous` is the edit journal's replay when one sits next to the model (archifactory/journal.py); the
       proposed districts are then journal lines with author `script`, so the human can undo them like any edit.
"""
from __future__ import annotations

from pathlib import Path

from archifactory import FORMAT
from archifactory.journal import Session, journal_path, load_model, write_doc
from archifactory.reextract import Summary, recheck_anchors, reextract
from archifactory.validate import Report, validate

from .districts import propose_districts


def empty_designed() -> dict:
    return {"districts": [], "layout": {"placements": [], "portSides": []}, "decisions": []}


def build_document(extracted: dict, previous: dict | None = None, folder_of=None) -> tuple[dict, Summary, list[dict]]:
    """A full document: the fresh extracted layer, the previous designed/chains kept, districts completed.

    `folder_of` is the adapter's folder group of a block (districts.propose_districts)."""
    if previous is not None:
        doc, summary = reextract(previous, extracted)
    else:
        doc = {"format": FORMAT, "extracted": extracted, "designed": empty_designed(), "chains": []}
        summary = recheck_anchors(doc)
    added = propose_districts(doc["extracted"], doc["designed"]["districts"], folder_of)
    doc["designed"]["districts"].extend(added)
    return doc, summary, added


def write_extraction(out: str | Path, extracted: dict, folder_of=None) -> tuple[dict, Summary, list[dict], Report]:
    """Write `extracted` into the model `out`, keeping its designed layer and chains; returns what happened."""
    out = Path(out)
    previous = load_model(out) if out.exists() else None
    doc, summary, added = build_document(extracted, previous, folder_of)
    write_doc(out, doc)
    if added and journal_path(out).exists():
        # The proposals are the script's edits: journaled (author script), so the replay keeps them and the
        # human can undo or redo them like any other line; the model file is then the journal's materialisation.
        session = Session(out)
        session.apply([{"op": "district.create", **{k: d[k] for k in ("id", "name", "members", "summary") if k in d}}
                       for d in added], "script")
        session.save_model()
        doc = session.doc
    return doc, summary, added, validate(doc)
