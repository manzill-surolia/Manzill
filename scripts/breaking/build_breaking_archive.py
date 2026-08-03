#!/usr/bin/env python3
"""Freeze the current /breaking page as a dated archive page, then rebuild the
archive index, the RSS feed and the Google News sitemap.

Runs at 12:00 IST from .github/workflows/breaking-archive.yml. The dated page is
rendered from the same state.json the live page was rendered from — not copied
byte-for-byte off the live page — so it can carry its own canonical URL,
NewsArticle markup and prev/next links, and can leave the live page's
auto-refresh behind.

    python scripts/breaking/build_breaking_archive.py                  # today (IST)
    python scripts/breaking/build_breaking_archive.py --date 2026/08/04
    python scripts/breaking/build_breaking_archive.py --index-only     # just rebuild /breaking/archive
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from breaking import pipeline  # noqa: E402

SLUG_RE = re.compile(r"^\d{4}/\d{2}/\d{2}$")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", default="",
                        help="slug to write, e.g. 2026/08/04 (default: today in IST)")
    parser.add_argument("--out", default="",
                        help="write into this directory instead of the repo root")
    parser.add_argument("--index-only", action="store_true",
                        help="rebuild the archive index and feeds, take no snapshot")
    args = parser.parse_args(argv[1:])

    slug = args.date.strip().strip("/")
    if slug and not SLUG_RE.match(slug):
        print(f"--date must look like 2026/08/04, got {slug!r}", file=sys.stderr)
        return 2

    runner = pipeline.Runner(out_root=args.out or None)

    if args.index_only:
        wrote = runner.build_archive_index()
        runner.emit_feeds(wrote)
        for relative in wrote:
            print(f"  wrote {relative}")
        return 0

    try:
        outcome = runner.run_snapshot(slug)
    except Exception as exc:                       # noqa: BLE001 - top level
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if not outcome.published:
        print(f"No snapshot: {outcome.reason}")
        return 0
    print(f"\n{outcome.reason}")
    for relative in outcome.wrote:
        print(f"  wrote {relative}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
