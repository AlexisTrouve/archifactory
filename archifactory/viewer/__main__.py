"""Command line of the viewer: build a standalone page, serve the viewer locally, or capture its levels.

WHAT : python -m archifactory.viewer build MODEL [--source-root CHECKOUT] [-o OUT.html]
       python -m archifactory.viewer serve MODEL [--source-root CHECKOUT] [--port N]      (edit, phase 3)
       python -m archifactory.viewer serve --root DIR [--source-root CHECKOUT] [--port N] (browse, read-only)
       python -m archifactory.viewer capture MODEL [--source-root CHECKOUT] --out DIR --prefix NAME
WHY  : the viewer is static (no network at run time); the only work a browser cannot do — reading the code at
       `source.commit`, validating with the reference validator — happens here, in Python stdlib + git.
HOW  : `build` writes one html file (opens from file://). `serve MODEL` serves the viewer on 127.0.0.1 with
       that model's edit journal (archifactory/viewer/server.py): what the human does is journaled next to the
       model. `serve --root DIR` only browses: any `*.archifactory.json` under DIR is answered as a bundle, so
       `?model=<path>` loads it with its code. `capture` drives Edge headless (Playwright) through the zoom levels and writes PNGs.
"""
from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from archifactory.validate import load
from archifactory.viewer.bundle import VIEWER_DIR, build_bundle, standalone_html


def cmd_build(args: argparse.Namespace) -> int:
    model_path = Path(args.model)
    bundle = build_bundle(load(model_path), args.source_root, name=model_path.name)
    out = Path(args.output or model_path.with_suffix("").with_suffix(".html").name)
    out.write_text(standalone_html(bundle), encoding="utf-8")
    code = bundle["code"]
    print(f"{out}: {len(bundle['model']['extracted']['units'])} units, code {code['status']}"
          + (f" ({sum(len(r[1]) for runs in code['files'].values() for r in runs)} lines)" if code["status"] == "ok"
             else f" — {code['reason']}"))
    for err in bundle["validation"]["errors"]:
        print("  error:", err, file=sys.stderr)
    return 0


class _Handler(SimpleHTTPRequestHandler):
    """Static viewer files, plus `*.archifactory.json` under the model root answered as bundles."""

    def __init__(self, *a, model_root: Path, source_root: str | None, **kw):
        self.model_root, self.source_root = model_root, source_root
        super().__init__(*a, directory=str(VIEWER_DIR), **kw)

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        path = unquote(urlsplit(self.path).path)
        if path.endswith(".archifactory.json"):
            target = (self.model_root / path.lstrip("/")).resolve()
            # Refuse anything outside the declared root: the server must not become a file reader.
            if self.model_root not in target.parents or not target.is_file():
                self.send_error(404, "model not found under --root")
                return
            body = json.dumps(build_bundle(load(target), self.source_root, name=target.name),
                              ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("viewer: " + fmt % args + "\n")


def make_server(root: str | Path, source_root: str | None, port: int = 0) -> ThreadingHTTPServer:
    """A local server bound to 127.0.0.1 only (port 0 = any free port; read it from server_address)."""
    handler = partial(_Handler, model_root=Path(root).resolve(), source_root=source_root)
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def cmd_serve(args: argparse.Namespace) -> int:
    if args.model:
        from archifactory.viewer.server import serve  # the edit server imports this module: imported late
        return serve(args.model, args.source_root, args.port)
    server = make_server(args.root, args.source_root, args.port)
    host, port = server.server_address[:2]
    print(f"viewer on http://{host}:{port}/?model=<path under {Path(args.root).resolve()}>")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_capture(args: argparse.Namespace) -> int:
    from archifactory.viewer.capture import capture  # Playwright is only needed for this command
    report = capture(Path(args.model), args.source_root, Path(args.out), args.prefix)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m archifactory.viewer")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write a standalone html page for one model")
    b.add_argument("model")
    b.add_argument("--source-root", help="checkout of the extracted repository (code is read at source.commit)")
    b.add_argument("-o", "--output")
    b.set_defaults(func=cmd_build)
    s = sub.add_parser("serve", help="edit MODEL on 127.0.0.1 (journaled), or browse ?model=<path under --root>")
    s.add_argument("model", nargs="?", help="the model to edit: its journal is <model>.journal.jsonl")
    s.add_argument("--root", default=".")
    s.add_argument("--source-root")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(func=cmd_serve)
    c = sub.add_parser("capture", help="PNG of every zoom level and of a highlighted chain (Edge headless)")
    c.add_argument("model")
    c.add_argument("--source-root")
    c.add_argument("--out", required=True)
    c.add_argument("--prefix", required=True)
    c.set_defaults(func=cmd_capture)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
