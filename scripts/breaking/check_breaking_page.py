#!/usr/bin/env python3
"""Check a rendered /breaking page against the page contract.

The same rules the generator applies in-process before writing anything, run
again here against a file on disk. Used in CI so a hand-edit or a bad merge
cannot quietly ship a page with an unstyled section or a leftover template slot.

    python scripts/breaking/check_breaking_page.py breaking/index.html
    python scripts/breaking/check_breaking_page.py breaking/2026/08/04/index.html
    python scripts/breaking/check_breaking_page.py --all

Exits 1 when a page has FAIL-level findings, unless BREAKING_CONTRACT_MODE=warn.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from breaking import config, contract  # noqa: E402


def mode_for(path: Path) -> str:
    """A page under breaking/YYYY/MM/DD is a frozen snapshot; anything else is live."""
    parts = path.parent.parts
    return "archive" if len(parts) >= 3 and parts[-3].isdigit() else "live"


def check_one(path: Path) -> bool:
    if not path.exists():
        print(f"{path}: missing")
        return False
    html = path.read_text(encoding="utf-8", errors="replace")
    if contract.is_legacy(html):
        # Frozen history: held to its skeleton, not to today's contract.
        print(f"{path} [legacy]")
        return contract.report(contract.check_legacy(html))
    mode = mode_for(path)
    print(f"{path} [{mode}]")
    return contract.report(contract.check(html, mode=mode))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pages", nargs="*", help="page paths to check")
    parser.add_argument("--all", action="store_true",
                        help="check the live page and every dated snapshot")
    args = parser.parse_args(argv[1:])

    targets = [Path(p) for p in args.pages]
    if args.all or not targets:
        live = config.BREAKING_DIR / "index.html"
        targets = ([live] if live.exists() else []) + \
                  sorted(config.BREAKING_DIR.glob("*/*/*/index.html"))
    if not targets:
        print("nothing to check")
        return 0

    failed = [str(p) for p in targets if not check_one(p)]
    print()
    if failed:
        print(f"{len(failed)} of {len(targets)} page(s) failed:")
        for name in failed:
            print(f"  {name}")
        return 1
    print(f"{len(targets)} page(s) passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
