"""The local edit server: the viewer + the edit journal of ONE model, on 127.0.0.1.

WHAT : `make_edit_server(model, source_root, port)` -> a ThreadingHTTPServer bound to 127.0.0.1 that serves the
       viewer's static files and:
         GET  /api/session  the bundle of the journal's materialisation (+ "edit": journal name, undo/redo state);
         GET  /api/poll?lines=N  {"changed": false} or the new designed / chains when the journal has moved —
                            another process (the MCP server of an agent) writes the same journal (phase 5);
         POST /api/ops      {"author", "ops": [...]}  -> journaled atomically, or 409 with the reason;
         POST /api/undo     {"author"[, "target"]}     Ctrl+Z;   POST /api/redo {"author"}  Ctrl+Y.
       Each POST answers {"designed", "chains", "entries", "canUndo", "canRedo", "conflicts"}.
WHY  : the browser cannot write a file; the journal needs ONE writer (archifactory/journal.Session). A server on
       the loopback is still reachable by any web page the human visits (a cross-site POST, a DNS-rebound host):
       a request is accepted only with a local Host, a local Origin when the browser sends one, and a JSON body
       (a cross-site JSON POST needs a CORS preflight this server never grants).
HOW  : the model file's designed/chains are a cache of the replay, rewritten `save_delay` seconds after the last
       op (a 20 MB model is not rewritten on every drag); before writing or answering, a model file changed by
       someone else (a re-extraction) is re-read instead — the journal is replayed on the new extraction.
       The code text (bundle.read_code) is read once per extraction, not per request.
"""
from __future__ import annotations

import json
import sys
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from archifactory.journal import Refused, Session
from archifactory.validate import validate
from archifactory.viewer.bundle import read_code
from archifactory.viewer.__main__ import _Handler

LOCAL_HOSTS = ("127.0.0.1", "localhost")
MAX_BODY = 4 * 1024 * 1024        # an op batch is small; a client sending megabytes is not the viewer


class EditState:
    """The session, its debounced model writes, and the code read for the current extraction."""

    def __init__(self, model: Path, source_root, save_delay: float):
        self.session = Session(model, source_root)
        self.source_root, self.save_delay = source_root, save_delay
        self.timer: threading.Timer | None = None
        self.code, self.code_commit = None, None

    def fresh(self) -> Session:
        """The session caught up with the disk: a re-extraction, or the lines another writer (the MCP server of an
        agent) appended to the journal."""
        s = self.session
        s.sync()
        return s

    def poll(self, query: str) -> dict:
        """GET /api/poll?lines=N: the page says how many journal lines it has drawn; the answer carries the new
        designed / chains only when the journal moved (append-only: a line count is a version)."""
        try:
            known = int(parse_qs(query).get("lines", ["-1"])[0])
        except ValueError:
            known = -1
        s = self.fresh()
        with s.lock:
            if known == len(s.entries):
                return {"changed": False, "lines": known}
            return {"changed": True, "designed": s.doc["designed"], "chains": s.doc["chains"], **self.status()}

    def schedule_save(self) -> None:
        with self.session.lock:
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(self.save_delay, self.save)
            self.timer.daemon = True
            self.timer.start()

    def save(self) -> None:
        s = self.session
        with s.lock:
            self.timer = None
            if s.changed_on_disk():        # re-extracted meanwhile: never overwrite the new extraction
                s.reload()
            s.save_model()

    def flush(self) -> None:
        with self.session.lock:
            if self.timer:
                self.timer.cancel()
                self.save()

    def bundle(self) -> dict:
        s = self.fresh()
        with s.lock:
            commit = s.doc["extracted"]["source"]["commit"]
            if self.code is None or self.code_commit != (commit, id(s.model)):
                self.code, self.code_commit = read_code(s.doc, self.source_root), (commit, id(s.model))
            report = validate(s.doc)
            return {"bundle": "archifactory-viewer/1", "name": s.model_path.name, "model": s.doc, "code": self.code,
                    "validation": {"errors": report.errors, "warnings": report.warnings},
                    "edit": {**self.status(), "journal": s.path.name, "warnings": s.warnings}}

    def status(self) -> dict:
        s = self.session
        return {"canUndo": s.can_undo(), "canRedo": s.can_redo(), "conflicts": s.conflicts,
                "lines": len(s.entries)}

    def answer(self, entries: list[dict]) -> dict:
        s = self.session
        return {"designed": s.doc["designed"], "chains": s.doc["chains"], "entries": entries, **self.status()}


class _EditHandler(_Handler):
    """The viewer's static files, plus the /api/ routes of one model's session."""

    def __init__(self, *a, state: EditState, **kw):
        self.state = state
        super().__init__(*a, **kw)

    # ---------- the gate: only the local page may talk to the API ----------
    def _local(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        origin = self.headers.get("Origin")
        if host not in LOCAL_HOSTS:
            return False
        if origin is not None:
            o = urlsplit(origin)
            return o.scheme == "http" and o.hostname in LOCAL_HOSTS and o.port == self.server.server_address[1]
        return True

    def _json(self, status: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        path = unquote(urlsplit(self.path).path)
        if path.startswith("/api/"):
            if not self._local():
                return self._json(403, {"error": "requête refusée : hôte ou origine non locale"})
            if path == "/api/session":
                return self._json(200, self.state.bundle())
            if path == "/api/poll":
                return self._json(200, self.state.poll(urlsplit(self.path).query))
            return self._json(404, {"error": f"route inconnue : {path}"})
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = unquote(urlsplit(self.path).path)
        if not self._local():
            return self._json(403, {"error": "requête refusée : hôte ou origine non locale"})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._json(415, {"error": "corps JSON attendu (Content-Type: application/json)"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json(413, {"error": "corps trop grand"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError as exc:
            return self._json(400, {"error": f"JSON illisible : {exc}"})
        author = body.get("author", "human") if isinstance(body, dict) else "human"
        st = self.state
        s = st.fresh()
        try:
            if path == "/api/ops":
                entries = s.apply(body.get("ops"), author)
            elif path == "/api/undo":
                entries = [s.undo(author, body.get("target"))]
            elif path == "/api/redo":
                entries = [s.redo(author)]
            else:
                return self._json(404, {"error": f"route inconnue : {path}"})
        except Refused as exc:
            return self._json(409, {"error": str(exc), **st.status()})
        st.schedule_save()
        self._json(200, st.answer(entries))


class EditServer(ThreadingHTTPServer):
    def __init__(self, address, handler, state: EditState):
        super().__init__(address, handler)
        self.state = state

    def server_close(self) -> None:
        # the last ops are already journaled; this only brings the model file's cache up to date
        self.state.flush()
        super().server_close()


def make_edit_server(model: str | Path, source_root=None, port: int = 0, save_delay: float = 1.0) -> EditServer:
    """The edit server of one model, bound to 127.0.0.1 only (port 0 = any free port)."""
    model = Path(model).resolve()
    state = EditState(model, source_root, save_delay)
    handler = partial(_EditHandler, state=state, model_root=model.parent, source_root=source_root)
    return EditServer(("127.0.0.1", port), handler, state)


def serve(model: str | Path, source_root=None, port: int = 8765) -> int:
    server = make_edit_server(model, source_root, port)
    host, p = server.server_address[:2]
    print(f"archifactory: {Path(model).name} on http://{host}:{p}/ — edits journaled in "
          f"{server.state.session.path.name}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
