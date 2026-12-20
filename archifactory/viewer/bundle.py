"""Viewer bundle: a model plus the code text it points at, read from a checkout at `source.commit`.

WHAT : `build_bundle(model, source_root)` returns {"model", "code", "validation", "name"} — everything the
       static viewer needs, with no network at run time. `standalone_html(bundle)` inlines the viewer's
       scripts and the bundle into ONE html file that opens from file://.
WHY  : the model never copies code (docs/langage.md §3 « Code »: the text is read in the repository at
       `source.commit`). The viewer runs in a browser that cannot run git, so the build step reads the
       lines once and embeds them next to the model — never inside it, so the model stays schema-valid.
       When the text cannot be read, the bundle says WHY, and the code level of the viewer shows that reason.
HOW  : one `git cat-file --batch` process reads every file at the commit (one process, not one per file:
       580 files on a real project); only the line ranges the viewer can show are kept (member / function bodies,
       chain anchor lines, station sites), merged per file — ~44 k lines there instead of 7 MB of source.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from archifactory.validate import validate

VIEWER_DIR = Path(__file__).resolve().parent
BODY_CAP = 400          # lines kept per unit body: a 2 000-line function is read in the checkout, not here
CONTEXT = 3             # lines around an anchor or a station site, so the line is read in its context


def _git(root: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    # -c core.quotepath=off keeps non-ASCII paths readable; no shell, arguments passed as a list.
    return subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", *args],
                          input=stdin, capture_output=True, check=False)


def wanted_ranges(model: dict) -> dict[str, list[tuple[int, int]]]:
    """Line ranges (1-based, inclusive) the viewer may display, merged per file."""
    ex = model["extracted"]
    raw: dict[str, list[tuple[int, int]]] = {}

    def add(file: str, a: int, b: int) -> None:
        raw.setdefault(file, []).append((max(1, a), max(1, b)))

    for unit in ex["units"]:
        if unit["kind"] in ("member", "function"):
            o = unit["origin"]
            add(o["file"], o["line"], min(o.get("endLine", o["line"]), o["line"] + BODY_CAP - 1))
    for port in ex["ports"]:
        for site in port["sites"]:
            o = site["origin"]
            add(o["file"], o["line"] - CONTEXT, o["line"] + CONTEXT)
    for chain in model["chains"]:
        for step in chain["steps"]:
            for anchor in step["anchors"]:
                c = anchor["code"]
                add(c["file"], c["line"] - CONTEXT, c["line"] + CONTEXT)
    merged: dict[str, list[tuple[int, int]]] = {}
    for file, ranges in raw.items():
        out: list[tuple[int, int]] = []
        for a, b in sorted(ranges):
            if out and a <= out[-1][1] + 1:
                out[-1] = (out[-1][0], max(out[-1][1], b))
            else:
                out.append((a, b))
        merged[file] = out
    return merged


def read_code(model: dict, source_root: str | Path | None) -> dict:
    """The code text at `source.commit`, or the reason it is absent (shown by the viewer's code level)."""
    src = model["extracted"]["source"]
    commit, repo = src["commit"], src["repository"]
    if source_root is None:
        return {"status": "absent", "commit": commit,
                "reason": f"aucun checkout de « {repo} » fourni au build (--source-root) : "
                          f"le modèle ne copie jamais le code, seul son emplacement est connu."}
    root = Path(source_root)
    if not root.is_dir() or _git(root, "rev-parse", "--git-dir").returncode != 0:
        return {"status": "absent", "commit": commit,
                "reason": f"{root} n'est pas un dépôt git : le texte au commit {commit} ne peut pas être lu."}
    if _git(root, "cat-file", "-e", f"{commit}^{{commit}}").returncode != 0:
        return {"status": "absent", "commit": commit,
                "reason": f"le commit {commit} n'existe pas dans {root.name} : extraire de nouveau, ou fournir le bon checkout."}
    ranges = wanted_ranges(model)
    files = sorted(ranges)
    batch = _git(root, "cat-file", "--batch", stdin="".join(f"{commit}:{f}\n" for f in files).encode("utf-8"))
    data, pos = batch.stdout, 0
    out: dict[str, list] = {}
    missing: dict[str, str] = {}
    for file in files:
        # --batch answers "<sha> <type> <size>\n<content>\n" or "<name> missing\n", in request order.
        end = data.index(b"\n", pos)
        header = data[pos:end].decode("utf-8", "replace")
        pos = end + 1
        if header.endswith("missing") or not re.match(r"^[0-9a-f]+ blob \d+$", header):
            missing[file] = f"fichier absent au commit {commit[:9]}"
            continue
        size = int(header.rsplit(" ", 1)[1])
        text = data[pos:pos + size].decode("utf-8", "replace")
        pos += size + 1
        lines = text.split("\n")
        runs = []
        for a, b in ranges[file]:
            chunk = [ln.rstrip("\r") for ln in lines[a - 1:b]]
            if chunk:
                runs.append([a, chunk])
        out[file] = runs
    return {"status": "ok", "commit": commit, "files": out, "missing": missing}


def build_bundle(model: dict, source_root: str | Path | None = None, name: str = "model") -> dict:
    """Model + embedded code + validation report: the single input of the viewer."""
    report = validate(model)
    return {
        "bundle": "archifactory-viewer/1",
        "name": name,
        "model": model,
        "code": read_code(model, source_root),
        "validation": {"errors": report.errors, "warnings": report.warnings},
    }


_SCRIPT_TAG = re.compile(r'<script src="(js/[a-z_]+\.js)"></script>')


def standalone_html(bundle: dict) -> str:
    """One self-contained html file: viewer scripts inlined, bundle embedded as JSON."""
    html = (VIEWER_DIR / "index.html").read_text(encoding="utf-8")

    def inline(m: re.Match) -> str:
        js = (VIEWER_DIR / m.group(1)).read_text(encoding="utf-8")
        return "<script>\n" + js.replace("</script", "<\\/script") + "\n</script>"

    html = _SCRIPT_TAG.sub(inline, html)
    # "<" escaped as \u003c: no "</script>" or "<!--" inside the data block can end it early.
    payload = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    marker = '<script id="af-bundle" type="application/json">null</script>'
    assert marker in html, "index.html lost its bundle slot"
    return html.replace(marker, f'<script id="af-bundle" type="application/json">{payload}</script>')
