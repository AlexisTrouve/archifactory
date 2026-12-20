"""The edit journal of a model: append-only JSONL next to it; the designed layer and the chains are its replay.

WHAT : `<model>.journal.jsonl` holds one line per entry {"seq", "at", "author", "op", "args"}:
         seq 0  `base`  — a snapshot of designed + chains taken when the journal was created;
         seq n  an op   — archifactory/ops.py (layout.place, district.*, decision.*, chain.*);
         seq n  `undo`  — {"target": seq}: cancels that line. Redo = an undo of that undo.
       `Session(model)` replays it (designed/chains = base + every op in force), materialises the document
       (anchors and decisions re-checked against the extracted layer of the model FILE) and is the single
       writer: `apply(ops, author)`, `undo(author)`, `redo(author)`, `save_model()`.
WHY  : what the human does on the map must survive a reload and a re-extraction; the journal says who did what
       and when, and an undo never rewrites the past (it is a line too). The extracted layer stays the
       adapter's: the journal never touches it, a re-extraction swaps it under the replay.
HOW  : - an op is normalised and tried on a copy of the state BEFORE its line is written: a refused op writes
         nothing (Refused, French message for the human);
       - an undo that would make a later op stop applying is refused (GroveEngine's design journal does the
         same); an op of the journal that no longer applies on replay is skipped and LISTED (conflicts), never
         dropped from the file;
       - the model file's designed/chains are a materialised cache of the replay, rewritten by save_model();
         every tool that rewrites the model (reextract, the GroveEngine adapter) reads the model through
         `load_model` and journals what it adds (`author: script`);
       - a torn last line (a crash mid-write) is ignored with a warning; the next write starts on a new line;
       - TWO processes may write one journal (the viewer's server for the human, the MCP server for an agent):
         every write holds an OS lock on `<journal>.lock` and first re-reads what the other wrote (`sync`), so a
         seq is never reused and an op is always checked against the latest state. Readers call `sync()` to see
         the other writer's lines (a cheap stat when nothing moved).
"""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import json
import os
import threading
import time
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from jsonschema import Draft202012Validator, FormatChecker

from archifactory import SCHEMA_PATH
from archifactory import ops as O
from archifactory.reextract import recheck_anchors, recheck_decisions
from archifactory.validate import load

JOURNAL_FORMAT = "archifactory-journal/1"
JOURNAL_SCHEMA_PATH = SCHEMA_PATH.parent / "archifactory-journal.schema.json"
AUTHORS = ("human", "agent", "script")


class Refused(Exception):
    """An op, an undo or a redo the session refuses; nothing was written. The message is for the human."""


def journal_path(model_path: str | Path) -> Path:
    """`x.archifactory.json` -> `x.archifactory.journal.jsonl`, in the same directory."""
    p = Path(model_path)
    stem = p.name[:-len(".json")] if p.name.endswith(".json") else p.name
    return p.with_name(stem + ".journal.jsonl")


def write_doc(path: str | Path, doc: dict) -> None:
    """The one serialisation of a model file (same as the adapters): indent 1, LF, trailing newline. Written to a
    temporary file then renamed, so a crash never leaves half a model."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


_entry_validator = None


def check_entry(entry: dict) -> list[str]:
    """Schema errors of one journal line (archifactory/schema/archifactory-journal.schema.json)."""
    global _entry_validator
    if _entry_validator is None:
        schema = json.loads(JOURNAL_SCHEMA_PATH.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        _entry_validator = Draft202012Validator(schema, format_checker=FormatChecker())
    return [f"{'/'.join(map(str, e.absolute_path)) or '<line>'}: {e.message}" for e in _entry_validator.iter_errors(entry)]


def read_entries(path: Path) -> tuple[list[dict], list[str]]:
    """Every readable line, in order, and a warning per unreadable one (a torn write is never acknowledged)."""
    entries, warnings = [], []
    if not path.exists():
        return entries, warnings
    for no, raw in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        if not raw.strip():
            continue
        try:
            entries.append(json.loads(raw))
        except json.JSONDecodeError:
            nxt = entries[-1]["seq"] + 1 if entries else 0
            warnings.append(f"{path.name} ligne {no} illisible (écriture interrompue ?) : ignorée — seq attendu {nxt}")
    return entries, warnings


def project(entries: list[dict]) -> set[int]:
    """Seqs of the entries in force. An undo in force cancels its target; read from the end, because an undo
    always comes after what it targets (an undone undo brings its target back: that is redo)."""
    active, cancelled = set(), set()
    for e in reversed(entries):
        if e["seq"] in cancelled:
            continue
        active.add(e["seq"])
        if e["op"] == "undo":
            cancelled.add(e["args"]["target"])
    return active


def replay(entries: list[dict], active: set[int]) -> tuple[dict, list[dict]]:
    """State {designed, chains} = base + every op in force, in order; ops that no longer apply are listed."""
    base = entries[0]["args"]
    state = {"designed": copy.deepcopy(base["designed"]), "chains": copy.deepcopy(base["chains"])}
    conflicts = []
    for e in entries[1:]:
        if e["op"] == "undo" or e["seq"] not in active:
            continue
        try:
            O.apply(state, e["op"], e["args"], e["author"])
        except O.OpError as exc:
            conflicts.append({"seq": e["seq"], "op": e["op"], "message": str(exc)})
    return state, conflicts


def materialize(model: dict, state: dict, source_root=None) -> dict:
    """The full document: the model's extracted layer + the replayed designed/chains, anchors and decisions
    re-checked against that extraction (an element that is gone is marked, never removed)."""
    doc = {"format": model["format"], "extracted": model["extracted"],
           "designed": copy.deepcopy(state["designed"]), "chains": copy.deepcopy(state["chains"])}
    recheck_anchors(doc, source_root)
    recheck_decisions(doc)
    return doc


@contextlib.contextmanager
def _file_lock(path: Path, timeout: float = 30.0):
    """An exclusive OS lock on `path` (created if needed), shared with any other process writing the same journal.
    WHY a side file: the journal is opened in append mode and read whole; locking one byte of a separate file keeps
    both simple. The OS releases it if the process dies."""
    fh = open(path, "a+b")
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if os.name == "nt":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise Refused(f"journal verrouillé par un autre processus depuis {timeout:.0f} s : {path.name}") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Session:
    """The single writer of one model's journal (the local server holds one; tools open one per run)."""

    def __init__(self, model_path: str | Path, source_root=None):
        self.model_path = Path(model_path)
        self.path = journal_path(self.model_path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.source_root = source_root
        self.lock = threading.RLock()
        self.reload()

    def reload(self) -> None:
        """(Re)read the model file and the journal: after an external re-extraction, the replay runs on the new
        extracted layer."""
        with self.lock:
            self.model = load(self.model_path)
            self.stamp = self._file_stamp()
            self.index = O.index_extracted(self.model["extracted"])
            self._read_journal()

    def _read_journal(self) -> None:
        self.journal_stamp = self._journal_stamp()
        self.entries, self.warnings = read_entries(self.path)
        if self.entries and self.entries[0]["op"] != "base":
            raise ValueError(f"{self.path}: the first line must be the base snapshot")
        self._rebuild()

    def _journal_stamp(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return st.st_mtime_ns, st.st_size

    def sync(self) -> bool:
        """Catch up with another writer: a re-extracted model file is re-read whole, a journal another process
        appended to is re-read and replayed. True when the state may have changed."""
        with self.lock:
            if self.changed_on_disk():
                self.reload()
                return True
            if self._journal_stamp() != self.journal_stamp:
                self._read_journal()
                return True
            return False

    def _file_stamp(self) -> tuple[int, int]:
        st = self.model_path.stat()
        return st.st_mtime_ns, st.st_size

    def changed_on_disk(self) -> bool:
        """True when someone else rewrote the model file (a re-extraction) since this session read or wrote it."""
        return self._file_stamp() != self.stamp

    # ---------- state ----------
    def _rebuild(self) -> None:
        if self.entries:
            self.active = project(self.entries)
            self.state, self.conflicts = replay(self.entries, self.active)
        else:                                  # no journal yet: the model file IS the state
            self.active, self.conflicts = set(), []
            self.state = {"designed": copy.deepcopy(self.model["designed"]), "chains": copy.deepcopy(self.model["chains"])}
        self.doc = materialize(self.model, self.state, self.source_root)

    def can_undo(self) -> bool:
        return any(e["op"] not in ("undo", "base") and e["seq"] in self.active for e in self.entries)

    def can_redo(self) -> bool:
        ops = {e["seq"] for e in self.entries if e["op"] not in ("undo", "base")}
        return any(e["op"] == "undo" and e["seq"] in self.active and e["args"]["target"] in ops for e in self.entries)

    def history(self) -> list[dict]:
        """Every line with its projected status: active, cancelled, or conflict (in force but no longer applies)."""
        bad = {c["seq"]: c["message"] for c in self.conflicts}
        out = []
        for e in self.entries:
            h = {"seq": e["seq"], "at": e["at"], "author": e["author"], "op": e["op"],
                 "state": "conflict" if e["seq"] in bad else "active" if e["seq"] in self.active else "cancelled"}
            if e["op"] == "undo":
                h["target"] = e["args"]["target"]
            if e["seq"] in bad:
                h["message"] = bad[e["seq"]]
            out.append(h)
        return out

    # ---------- writing ----------
    def _entry(self, seq: int, author: str, op: str, args: dict) -> dict:
        return {"seq": seq, "at": _now(), "author": author, "op": op, "args": args}

    def _append(self, new: list[dict]) -> None:
        lines = []
        if not self.entries:
            base = self._entry(0, "script", "base", {"format": JOURNAL_FORMAT, "model": self.model_path.name,
                                                    "designed": self.model["designed"], "chains": self.model["chains"]})
            new = [base] + [{**e, "seq": e["seq"] + 1} for e in new]
        for e in new:
            errors = check_entry(e)
            assert not errors, (e, errors)          # a normalised op is always schema-valid: a bug otherwise
            lines.append(json.dumps(e, ensure_ascii=False, separators=(",", ":")))
        with open(self.path, "ab") as fh:
            if fh.tell() > 0:
                with open(self.path, "rb") as rd:           # a torn last line: start ours on a fresh line
                    rd.seek(-1, os.SEEK_END)
                    if rd.read(1) != b"\n":
                        fh.write(b"\n")
            fh.write(("\n".join(lines) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        self.journal_stamp = self._journal_stamp()
        self.entries.extend(new)
        self._rebuild()

    def _next_seq(self) -> int:
        return self.entries[-1]["seq"] + 1 if self.entries else 0

    def apply(self, ops: list[dict], author: str) -> list[dict]:
        """Accept a batch of ops atomically (all or none) and journal them. Returns the written entries."""
        if author not in AUTHORS:
            raise Refused(f"auteur inconnu : {author!r} (attendu {', '.join(AUTHORS)})")
        if not isinstance(ops, list) or not ops:
            raise Refused("aucune opération")
        with self.lock, _file_lock(self.lock_path):
            self.sync()                         # seq and checks against what the other writer already journaled
            trial = copy.deepcopy(self.state)
            today = dt.date.today().isoformat()
            seq, new = self._next_seq(), []
            for op in ops:
                try:
                    name, args = O.normalize(op, trial, self.index, author, today)
                    O.apply(trial, name, args, author)
                except O.OpError as exc:
                    raise Refused(f"{op.get('op') if isinstance(op, dict) else op} : {exc}") from None
                new.append(self._entry(seq, author, name, args))
                seq += 1
            self._append(new)
            return new

    def _try_undo(self, target: int, author: str) -> dict:
        entry = self._entry(self._next_seq(), author, "undo", {"target": target})
        trial = self.entries + [entry]
        _, conflicts = replay(trial, project(trial))
        before = {c["seq"] for c in self.conflicts}
        stranded = [c for c in conflicts if c["seq"] not in before]
        if stranded:
            c = stranded[0]
            raise Refused(f"annuler {target} casserait la ligne {c['seq']} ({c['op']} : {c['message']})")
        self._append([entry])
        return entry

    def undo(self, author: str, target: int | None = None) -> dict:
        """Cancel `target` (default: the latest op in force). Ctrl+Z."""
        with self.lock, _file_lock(self.lock_path):
            self.sync()
            if target is None:
                ops = [e for e in self.entries[1:] if e["op"] != "undo" and e["seq"] in self.active]
                if not ops:
                    raise Refused("rien à annuler")
                target = ops[-1]["seq"]
            elif not any(e["seq"] == target and e["seq"] in self.active and e["op"] != "base" for e in self.entries):
                raise Refused(f"la ligne {target} n'est pas en vigueur")
            return self._try_undo(target, author)

    def redo(self, author: str) -> dict:
        """Bring back the latest undone op: an undo of the latest undo in force that targets an op. Ctrl+Y."""
        with self.lock, _file_lock(self.lock_path):
            self.sync()
            ops = {e["seq"] for e in self.entries if e["op"] not in ("undo", "base")}
            undos = [e for e in self.entries if e["op"] == "undo" and e["seq"] in self.active and e["args"]["target"] in ops]
            if not undos:
                raise Refused("rien à rétablir")
            return self._try_undo(undos[-1]["seq"], author)

    def save_model(self) -> None:
        """Rewrite the model file with the current materialisation (its designed/chains are a cache of the replay)."""
        with self.lock:
            write_doc(self.model_path, self.doc)
            self.stamp = self._file_stamp()


def load_model(path: str | Path, source_root=None) -> dict:
    """A model as the journal says it is (the file alone when no journal sits next to it)."""
    if not journal_path(path).exists():
        return load(path)
    return Session(path, source_root).doc
