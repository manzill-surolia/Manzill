#!/usr/bin/env python3
"""Validate a rendered /breaking page against the full page contract.

Post-output gate for ``build_breaking_news.py``. It re-checks the **final HTML** (not just the model's
in-process output), so a structurally broken page can never be committed or archived: a malformed
पूरी खबर body, a स्रोत card headed by punctuation instead of a title (the ``:`` / ``: #`` / ``2``
residue shipped by commits 9bff1fb and 13776d9), English text on a Devanagari-only page, a missing
section, an unreplaced ``{{SLOT}}``, or an empty timeline.

The rules live in ``page_contract.py`` — the same module ``render()`` runs before writing the page —
imported here by path so the CI check and the in-process check can never drift apart.

Wired into ``.github/workflows/breaking-news.yml`` between the "Generate" and "Commit" steps, and into
``breaking-archive.yml`` before (and after) the daily snapshot. The exit code is non-zero on FAIL so
CI gates on it.

    python breaking/check_page.py                       # checks breaking/index.html (default)
    python breaking/check_page.py path/to/index.html …   # checks specific files (e.g. dated snapshots)
    python breaking/check_page.py --warn-only            # report, never fail (diagnosis only)

Exit codes: 0 = PASS (WARNs are allowed), 1 = FAIL, 2 = usage error (file missing).
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_DEFAULT = _HERE / "index.html"


def _load_contract():
    """Import the contract module by path (stdlib only, no side effects)."""
    spec = importlib.util.spec_from_file_location("page_contract", _HERE / "page_contract.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(path: Path, warn_only: bool = False) -> int:
    if not path.exists():
        print(f"  check_page: file not found: {path}", file=sys.stderr)
        return 2
    contract = _load_contract()
    findings = contract.check_contract(path.read_text(encoding="utf-8"))
    fails = [f for f in findings if f.severity == contract.FAIL]
    warns = [f for f in findings if f.severity == contract.WARN]

    for f in fails:
        print(f"  check_page: FAIL ✗  [{f.rule}] {f.message}", file=sys.stderr)
    for f in warns:
        print(f"  check_page: warn ⚠  [{f.rule}] {f.message}")

    if fails and not warn_only:
        print(f"    in {path}", file=sys.stderr)
        return 1
    if fails:
        print(f"  check_page: {len(fails)} failure(s) downgraded by --warn-only ({path})")
        return 0
    print(f"  check_page: PASS ✓  page contract satisfied, {len(warns)} warning(s) ({path})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate a rendered /breaking page against the page contract.")
    ap.add_argument("paths", nargs="*", default=[str(_DEFAULT)],
                    help="Rendered index.html file(s) to check (default: breaking/index.html)")
    ap.add_argument("--warn-only", action="store_true",
                    help="Report violations without failing — for diagnosing a page, not for CI.")
    args = ap.parse_args()
    return max(check(Path(p), args.warn_only) for p in args.paths)


if __name__ == "__main__":
    raise SystemExit(main())
