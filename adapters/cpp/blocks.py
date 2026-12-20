"""Which block a C++ file belongs to, when nothing but the directory tree says it: blocks are DIRECTORIES.

WHAT : `Blocks(files, depth=None)` maps every scanned file to a block directory and gives each block a stable
       id (`src/core` -> `module:src.core`), a display name (the path minus the prefix every block shares) and a
       folder group for the proposed districts (the parent directory).
WHY  : a generic C++ project has no module declaration the adapter could trust. A directory is what its authors
       chose to group, it needs no build system to read, and it is stable (renaming it is a real architectural
       change, which SHOULD break the anchors). CMake targets were considered and left out: their sources are
       mostly computed (variables, globs, generator expressions, per-platform `if`s), so reading them "simply"
       would be wrong exactly on the projects that matter; a directory never is.
HOW  : 1. MIRRORED HEADERS: a file under an `include/` (or `inc/`) tree goes to the directory that mirrors it
          under `src/` (or `source/`, `lib/`) when that directory holds code: `include/SFML/Graphics/Sprite.hpp`
          joins `src/SFML/Graphics`; `include/<lib>/x.h` also tries `src/x` without the library level. Without a
          mirror the include directory stays a block of its own (a public API block, as in leveldb).
       2. DEPTH: `depth=N` collapses every block directory to its first N components (a coarser map).
       3. IDS: a directory path with `/` replaced by `.` (a module name may not hold `/`, docs/langage.md §2);
          files at the root form the block `(root)`. Two directories that would share an id are refused, named.
"""
from __future__ import annotations

import posixpath

INCLUDE_ROOTS = ("include", "inc")
SOURCE_ROOTS = ("src", "source", "lib")
ROOT_BLOCK = "(root)"


class Blocks:
    def __init__(self, files: list[str], depth: int | None = None):
        self.depth = depth
        code_dirs = {posixpath.dirname(f) for f in files if not _include_split(posixpath.dirname(f))}
        self.dir_of_file: dict[str, str] = {}
        for f in files:
            d = _mirror(posixpath.dirname(f), code_dirs)
            if depth:
                d = "/".join(d.split("/")[:depth]) if d else d
            self.dir_of_file[f] = d
        self.dirs = sorted(set(self.dir_of_file.values()))
        self.mid_of_dir: dict[str, str] = {}
        seen: dict[str, str] = {}
        for d in self.dirs:
            mid = d.replace("/", ".") if d else ROOT_BLOCK
            if mid in seen:
                raise ValueError(f"directories {seen[mid]!r} and {d!r} would both be block {mid!r}: "
                                 f"rename one, or use --depth")
            seen[mid] = d
            self.mid_of_dir[d] = mid
        self.dir_of_mid = {m: d for d, m in self.mid_of_dir.items()}
        prefix = _common_prefix(self.dirs)
        self.name_of_mid = {m: (d[len(prefix) + 1:] if prefix else d) or ROOT_BLOCK for m, d in self.dir_of_mid.items()}

    def of(self, file: str) -> str:
        """Block (module name, the id without `module:`) of a scanned file."""
        return self.mid_of_dir[self.dir_of_file[file]]

    def files_of(self, mid: str) -> list[str]:
        d = self.dir_of_mid[mid]
        return sorted(f for f, fd in self.dir_of_file.items() if fd == d)

    def folder_of(self, unit: dict) -> str:
        """District folder group of a block unit: the parent of its directory."""
        d = self.dir_of_mid[unit["id"][len("module:"):]]
        return posixpath.dirname(d) or "."


def _include_split(d: str) -> tuple[list[str], list[str]] | None:
    """`a/include/b/c` -> (["a"], ["b", "c"]); None when the directory is not under an include tree."""
    parts = d.split("/") if d else []
    for i, p in enumerate(parts):
        if p in INCLUDE_ROOTS:
            return parts[:i], parts[i + 1:]
    return None


def _mirror(d: str, code_dirs: set[str]) -> str:
    split = _include_split(d)
    if split is None:
        return d
    before, rest = split
    for root in SOURCE_ROOTS:
        for tail in (rest, rest[1:]) if rest else (rest,):
            cand = "/".join(before + [root] + tail)
            if cand in code_dirs:
                return cand
    return d


def _common_prefix(dirs: list[str]) -> str:
    """Directory prefix every block shares, kept only if every block still has a name after it."""
    if not dirs or "" in dirs:
        return ""
    split = [d.split("/") for d in dirs]
    common = []
    for parts in zip(*split):
        if len(set(parts)) != 1:
            break
        common.append(parts[0])
    while common and any(len(s) <= len(common) for s in split):
        common.pop()
    return "/".join(common)
