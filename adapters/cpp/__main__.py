"""CLI: python -m adapters.cpp PROJECT_ROOT [--depth N] [--exclude GLOB]... [--no-includes] -o MODEL.json

WHAT : extracts any C++ project (blocks = directories) into a VALID archifactory document. When MODEL.json exists,
       its designed layer and chains are kept (re-extraction: anchors re-checked, districts kept) — with an edit
       journal next to it, « kept » means its replay; blocks no district holds get a proposed district.
WHY  : one entry point a script or an agent runs without Python glue; re-running it is always safe.
HOW  : thin argparse wrapper over project.py and adapters/common/document.py; prints what it counted and what
       broke on stderr; exits 1 when the document does not validate (it is still written, to be read in place).
"""
import argparse
import collections
import sys
import time
from pathlib import Path

from adapters.common.document import write_extraction

from .project import extract


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m adapters.cpp")
    ap.add_argument("root", help="project directory (the top of a git work tree is read at HEAD)")
    ap.add_argument("--depth", type=int, help="collapse block directories to their first N path components")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="extra path glob to leave out (repeatable), e.g. 'examples/*'")
    ap.add_argument("--no-includes", action="store_true", help="no include stations, only call stations")
    ap.add_argument("--repository", help="repository name stored in source (default: basename of ROOT)")
    ap.add_argument("--jobs", type=int, help="parser processes (default: CPU count)")
    ap.add_argument("-o", "--out", required=True, help="model file; kept designed/chains if it exists")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    x = extract(args.root, args.depth, args.exclude, args.repository, args.jobs, not args.no_includes)
    out = Path(args.out)
    doc, summary, added, report = write_extraction(out, x.layer, x.folder_of)

    ex = doc["extracted"]
    err = sys.stderr
    print(f"{x.commit_note}; {time.perf_counter() - t0:.1f} s", file=err)
    print("units:", dict(collections.Counter(u["kind"] for u in ex["units"])), file=err)
    print("ports:", dict(collections.Counter(p["kind"] for p in ex["ports"])),
          "flows:", dict(collections.Counter(f["kind"] for f in ex["flows"])), file=err)
    print("counted:", dict(sorted(x.stats.items())), file=err)
    print(f"districts: {len(doc['designed']['districts']) - len(added)} kept, {len(added)} proposed", file=err)
    for item in summary.broken:
        print(f"broken: {item}", file=err)
    for item in summary.repaired:
        print(f"repaired: {item}", file=err)
    for e in report.errors[:20]:
        print(f"error: {e}", file=err)
    print(f"{out}: {'OK' if report.ok else 'INVALID'} ({len(report.errors)} errors, {len(report.warnings)} warnings)", file=err)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
