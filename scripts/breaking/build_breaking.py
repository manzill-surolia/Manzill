#!/usr/bin/env python3
"""Generate www.manzill.com/breaking — the live Jaipur accountability page.

Pulls Jaipur/Rajasthan news from the feeds in scripts/breaking/data/feeds.json,
uses Groq to pick the story that most badly indicts government, police or
administration and to write it up in Hindi, validates every generated claim
against the source articles, and rewrites breaking/index.html plus rss.xml and
news-sitemap.xml.

Runs hourly from .github/workflows/breaking.yml. Also runnable locally:

    python scripts/breaking/build_breaking.py                    # real run
    python scripts/breaking/build_breaking.py --probe-feeds      # check feed URLs, write nothing
    python scripts/breaking/build_breaking.py --offline --dry-run   # fixtures, write to /tmp

Environment:
    GROQ_API_KEY, GROQ_API_KEY_2   working keys, tried in order
    GROQ_API_KEY_3                 held in reserve for when both are rate limited
    GROQ_MODEL                     optional model override
    BREAKING_CONTRACT_MODE=warn    downgrade contract failures for one run
    BREAKING_DRY_RUN=true          same as --dry-run

Exit status is 0 whenever the site is left in a good state — including the
"nothing new, kept the last page" outcome, which is a normal quiet hour and not
a failure. A non-zero exit means the page may be stale and needs a human.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from breaking import config, pipeline  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "tests" / "fixtures"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true",
                        help="read feed fixtures instead of the network")
    parser.add_argument("--fixtures", default=str(FIXTURES),
                        help="fixture directory for --offline")
    parser.add_argument("--dry-run", action="store_true",
                        help="build into a temporary tree and write nothing to the repo")
    parser.add_argument("--out", default="",
                        help="write into this directory instead of the repo root")
    parser.add_argument("--probe-feeds", action="store_true",
                        help="report every feed's reachability, then exit")
    args = parser.parse_args(argv[1:])

    dry_run = args.dry_run or config.DRY_RUN
    out_root = args.out or None
    temp: tempfile.TemporaryDirectory | None = None
    if dry_run and not out_root:
        temp = tempfile.TemporaryDirectory(prefix="breaking-preview-")
        out_root = temp.name

    offline_dir = f"{args.fixtures}/feeds" if args.offline else None
    groq_fixtures = f"{args.fixtures}/groq" if args.offline else None

    runner = pipeline.Runner(out_root=out_root, offline_dir=offline_dir,
                             groq_fixtures=groq_fixtures)
    if args.probe_feeds:
        return runner.probe()

    if dry_run:
        # A dry run must start from the live page, or the keep-last-page path
        # has nothing to keep and the preview is misleading.
        source = config.BREAKING_DIR / "index.html"
        if source.exists():
            target = Path(out_root) / "breaking" / "index.html"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Dry run — building into {out_root}")

    try:
        outcome = runner.run_live()
    except Exception as exc:                       # noqa: BLE001 - top level
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"\n{'Published' if outcome.published else 'No change'}: {outcome.reason}")
    for relative in outcome.wrote:
        print(f"  wrote {relative}")
    if temp is not None:
        # Hand the path back before the directory is cleaned up, so CI can
        # upload it as an artifact.
        preview = Path("/tmp/breaking-preview")
        if preview.exists():
            import shutil
            shutil.rmtree(preview, ignore_errors=True)
        import shutil
        shutil.copytree(temp.name, preview)
        print(f"  preview at {preview}")
        temp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
