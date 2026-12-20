"""Public demo: SFML 2.6.2 drawn as a factory — fetch at a pinned commit, extract, chain, build the viewer.

WHAT : python examples/demo/fetch_and_build.py [--workdir DIR] [--fresh] [--capture]
         1. fetches SFML at the pinned commit into DIR/SFML (default examples/demo/work, git-ignored), checks HEAD;
         2. extracts it with the generic C++ adapter into examples/demo/sfml.archifactory.json (kept designed /
            chains / journal when it exists: re-running is safe and gives the same extracted layer);
         3. applies the hand-built chain of examples/demo/sfml-chain.json once (journal lines, author `agent`);
         4. builds the self-contained viewer page DIR/sfml.html (opens from file://, embeds the code it shows);
         5. with --capture, writes docs/captures/demo-*.png (Playwright; ARCHIFACTORY_BROWSER picks the browser).
WHY  : the private example that grew the tool cannot be shown. SFML is known, zlib-licensed, mid-sized (374 C++
       files once tests, examples and vendored headers are left out) and LAYERED in a way its documentation
       states (System <- Window <- Graphics, Audio and Network on System): a reader can check the map at a glance.
HOW  : `git init` + `git fetch --depth 1 origin <sha>` (GitHub serves a pinned commit directly), detached checkout;
       everything else is the repository's own CLIs, called in-process. Nothing outside DIR and the two demo
       files is written (plus docs/captures with --capture).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))

from adapters.cpp.__main__ import main as extract_cli  # noqa: E402
from archifactory.journal import Session, journal_path  # noqa: E402
from archifactory.viewer.__main__ import main as viewer_cli  # noqa: E402

URL = "https://github.com/SFML/SFML.git"
PIN = "5383d2b3948f805af55c9f8a4587ac72ec5981d1"          # tag 2.6.2
# Left out of the map: example programs, build tooling, Doxygen pages (tests and extlibs/ are default exclusions).
EXCLUDES = ("examples/*", "tools/*", "doc/*")
MODEL = HERE / "sfml.archifactory.json"
CHAIN = HERE / "sfml-chain.json"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def fetch(checkout: Path) -> None:
    """SFML at PIN in `checkout`; an existing checkout at another commit is refused, never overwritten."""
    if not (checkout / ".git").exists():
        checkout.mkdir(parents=True, exist_ok=True)
        _git(checkout, "init", "-q")
        _git(checkout, "remote", "add", "origin", URL)
        print(f"fetching SFML {PIN[:9]} …", file=sys.stderr)
        _git(checkout, "fetch", "-q", "--depth", "1", "origin", PIN)
        _git(checkout, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", "FETCH_HEAD")
    head = _git(checkout, "rev-parse", "HEAD")
    if head != PIN:
        raise SystemExit(f"{checkout} is at {head[:9]}, not the pinned {PIN[:9]}: remove it or pass another --workdir")


def add_chain(model: Path) -> None:
    """Apply the hand-built chain once; a re-run finds it in the journal's replay and leaves it alone."""
    spec = json.loads(CHAIN.read_text(encoding="utf-8"))
    session = Session(model)
    if any(c["id"] == spec["chain"] for c in session.doc["chains"]):
        return
    session.apply(spec["ops"], spec["author"])
    session.save_model()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python examples/demo/fetch_and_build.py")
    ap.add_argument("--workdir", type=Path, default=HERE / "work", help="where SFML and the page go (git-ignored)")
    ap.add_argument("--fresh", action="store_true", help="drop the demo model and its journal before extracting")
    ap.add_argument("--capture", action="store_true", help="also write docs/captures/demo-*.png")
    args = ap.parse_args(argv)

    checkout = args.workdir / "SFML"
    fetch(checkout)
    if args.fresh:
        for p in (MODEL, journal_path(MODEL)):
            p.unlink(missing_ok=True)
    cli = [str(checkout), "-o", str(MODEL), "--repository", "SFML"]
    for glob in EXCLUDES:
        cli += ["--exclude", glob]
    if extract_cli(cli) != 0:
        return 1
    add_chain(MODEL)
    page = args.workdir / "sfml.html"
    if viewer_cli(["build", str(MODEL), "--source-root", str(checkout), "-o", str(page)]) != 0:
        return 1
    print(f"viewer: {page}", file=sys.stderr)
    if args.capture:
        return viewer_cli(["capture", str(MODEL), "--source-root", str(checkout),
                           "--out", str(REPO / "docs" / "captures"), "--prefix", "demo"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
