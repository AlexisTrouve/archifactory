"""Which C++ files of a project are read, and how they are read — at the commit the grove-map describes.

WHAT : `list_sources(root, commit)` lists the C/C++ files of the tree (minus tests / vendored / build trees);
       `read_sources(root, files, commit)` yields (path, bytes). With a commit, both go through git
       (`ls-tree`, `cat-file --batch`): nothing in the checkout is touched, and the working tree may be
       elsewhere. Without git (or without a commit) the directory itself is walked and read.
WHY  : the source scan is MERGED with grove-map facts by file:line. If grove-map was produced at commit A
       and the checkout sits at B, every line would disagree; reading the files AT A keeps both halves of
       the extraction on the same code. The exclusion list mirrors grove_map's defaults (sources.py of the
       grove_map tool) so both halves also see the same FILES.
HOW  : paths are repository-relative with forward slashes. `git cat-file --batch` streams every blob in
       one process (4 000 files in about a second on Windows, where one process per file costs minutes).
"""
from __future__ import annotations

import fnmatch
import os
import subprocess
from collections.abc import Iterator

CPP_EXTS = (".cpp", ".cc", ".cxx", ".c", ".h", ".hpp", ".hh", ".hxx", ".inl", ".ipp")
# Same defaults as grove_map (GroveEngine tools/grove_map/sources.py): unit tests, vendored code, build outputs.
DEFAULT_EXCLUDES = ("tests/*", "test/*", "*/tests/*", "*/test/*", "*/tu/*", "third_party/*", "*/third_party/*",
                    "external/*", "extern/*", "vendor/*", "build/*", "build-*/*", "cmake-build-*/*", "*/build/*",
                    ".git/*", "_deps/*", "*/_deps/*")


def _git(root: str, *args: str) -> bytes:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, check=True).stdout


def git_head(root: str) -> str | None:
    try:
        return _git(root, "rev-parse", "HEAD").decode().strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def has_commit(root: str, commit: str) -> bool:
    try:
        return _git(root, "cat-file", "-t", commit).decode().strip() == "commit"
    except (OSError, subprocess.CalledProcessError):
        return False


def _selected(files: list[str], excludes=DEFAULT_EXCLUDES) -> list[str]:
    return sorted(f for f in files if f.endswith(CPP_EXTS) and not any(fnmatch.fnmatch(f, g) for g in excludes))


def list_sources(root: str, commit: str | None = None, excludes=DEFAULT_EXCLUDES) -> list[str]:
    """C/C++ files of the tree at `commit` (git) or on disk (directory walk)."""
    if commit:
        out = _git(root, "ls-tree", "-r", "--name-only", "-z", commit)
        return _selected([f for f in out.decode("utf-8", errors="replace").split("\0") if f], excludes)
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for f in filenames:
            files.append(os.path.relpath(os.path.join(dirpath, f), root).replace(os.sep, "/"))
    return _selected(files, excludes)


def read_sources(root: str, files: list[str], commit: str | None = None) -> Iterator[tuple[str, bytes]]:
    """(path, content) for each file; at `commit` through one `git cat-file --batch` process."""
    if not commit:
        for f in files:
            with open(os.path.join(root, f), "rb") as fh:
                yield f, fh.read()
        return
    proc = subprocess.Popen(["git", "-C", root, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for f in files:
            proc.stdin.write(f"{commit}:{f}\n".encode("utf-8"))
            proc.stdin.flush()
            header = proc.stdout.readline().decode("utf-8", errors="replace").split()
            if len(header) < 3 or header[1] != "blob":
                continue  # listed by ls-tree, so only a submodule entry lands here: nothing to read
            data = proc.stdout.read(int(header[2]))
            proc.stdout.read(1)  # the newline cat-file puts after each blob
            yield f, data
    finally:
        proc.stdin.close()
        proc.wait()
