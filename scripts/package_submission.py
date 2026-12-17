#!/usr/bin/env python3
"""Build the homework submission archive aykhan_shirinzade_odev2.zip.

Contents (paths inside the archive):
  aykhan_shirinzade_odev2.pdf   final report (built by report/build_report.py)
  README.md                     project overview, build and run instructions
  requirements.txt              pinned Python packages for analysis/ and report/
  docs/environment.md           toolchain versions and reproducibility notes
  src/                          Contiki-NG firmware and Makefile (see src/README.md)
  controller/                   SDN controller (sdn_controller.js, README.md)
  scenarios/                    topology generator, all .csc files, runners
  analysis/                     analytical A1-A4 script and log parsers

Only files tracked by git are taken from the directories above, so build
products and local state never enter the archive. A second, explicit filter
rejects private or heavy paths (CLAUDE.md, .claude/, logs/, .venv/,
third_party/, .git/, __pycache__/, *.log, *.aux, *.toc), and the finished
archive is re-read and checked against the same rules.

Usage: ./.venv/bin/python scripts/package_submission.py
"""

from __future__ import annotations

import fnmatch
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "aykhan_shirinzade_odev2.zip"
REPORT_PDF = ROOT / "report" / "aykhan_shirinzade_odev2.pdf"

TRACKED_DIRS = ["src", "controller", "scenarios", "analysis"]
TRACKED_FILES = ["README.md", "requirements.txt", "docs/environment.md"]

FORBIDDEN_PARTS = {"CLAUDE.md", ".claude", "logs", ".venv", "third_party", ".git", "__pycache__"}
FORBIDDEN_GLOBS = ["*.log", "*.aux", "*.toc", "*.pyc", "*.zip"]


def forbidden(rel: str) -> bool:
    parts = Path(rel).parts
    return bool(FORBIDDEN_PARTS.intersection(parts)) or any(fnmatch.fnmatch(parts[-1], g)
                                                            for g in FORBIDDEN_GLOBS)


def tracked(paths: list[str]) -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", *paths], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout.split()
    return sorted(set(out))


def main() -> int:
    if not REPORT_PDF.exists():
        print(f"missing {REPORT_PDF.relative_to(ROOT)}: run report/build_report.py first", file=sys.stderr)
        return 1
    files = tracked(TRACKED_DIRS + TRACKED_FILES)
    missing = [f for f in TRACKED_FILES if f not in files]
    if missing:
        print(f"not tracked by git: {missing}", file=sys.stderr)
        return 1
    rejected = [f for f in files if forbidden(f)]
    files = [f for f in files if not forbidden(f)]

    if ARCHIVE.exists():
        ARCHIVE.unlink()
    with zipfile.ZipFile(ARCHIVE, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(REPORT_PDF, REPORT_PDF.name)
        for f in files:
            z.write(ROOT / f, f)

    # Verify the written archive independently of the selection above
    with zipfile.ZipFile(ARCHIVE) as z:
        names = z.namelist()
        bad = [n for n in names if forbidden(n)]
        if z.testzip() is not None or bad:
            print(f"archive check failed: {bad}", file=sys.stderr)
            return 2
    top = sorted({n.split("/")[0] for n in names})
    print(f"wrote {ARCHIVE.name}: {len(names)} files, {ARCHIVE.stat().st_size / 1024:.1f} KiB")
    print(f"top-level entries: {', '.join(top)}")
    if rejected:
        print(f"filtered out: {', '.join(rejected)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
