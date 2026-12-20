"""CLI: python -m adapters.groveengine PROJECT_ROOT [--grove-map PATH] [--modules A,B] -o MODEL.json

WHAT : extracts a GroveEngine project (grove-map + source scan of the same commit) into a VALID archifactory
       document. When MODEL.json exists, its designed layer and chains are kept (re-extraction: anchors
       re-checked, districts kept); blocks no district holds get a proposed district. With an edit journal next
       to the model (archifactory/journal.py), « kept » means its replay, and the proposals are journal lines.
WHY  : one entry point a script or an agent runs without Python glue; re-running it is always safe.
HOW  : thin argparse wrapper over project.py; prints what it counted and what broke on stderr; exits 1
       when the document does not validate (it is still written, so the errors can be read in place).
"""
import argparse
import collections
import sys
import time
from pathlib import Path

from adapters.common.document import write_extraction

from .project import extract_project


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m adapters.groveengine")
    ap.add_argument("root", help="project checkout (a git tree holding the grove-map's commit is best)")
    ap.add_argument("--grove-map", help="grove-map.json produced by GroveEngine's grove_map (default: ROOT/grove-map.json)")
    ap.add_argument("--modules", help="comma-separated module ids: extract a slice (default: every module)")
    ap.add_argument("--repository", help="repository name stored in source (default: basename of repo.root)")
    ap.add_argument("--jobs", type=int, help="parser processes (default: CPU count)")
    ap.add_argument("-o", "--out", required=True, help="model file; kept designed/chains if it exists")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    mods = [m for m in args.modules.split(",") if m] if args.modules else None
    x = extract_project(args.root, args.grove_map, mods, args.repository, args.jobs)
    out = Path(args.out)
    # The previous designed/chains are the edit journal's replay when one sits next to the model (phase 3).
    doc, summary, added, report = write_extraction(out, x.layer)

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
