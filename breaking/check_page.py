#!/usr/bin/env python3
"""Validate the rendered /breaking page body — the "पूरी खबर" block must be exactly ONE clean paragraph.

Post-output gate for ``build_breaking_news.py``. It re-checks the **final HTML** (not just the model's
in-process output), so a malformed body — a stray ``\\`` paragraph-separator artifact, a leaked
``<br>``, or a body that split into several scattered paragraphs — can never be committed or archived.

Wired into ``.github/workflows/breaking-news.yml`` between the "Generate" and "Commit" steps; the exit
code is non-zero on FAIL so CI gates on it. The actual rules live in ``build_breaking_news._assert_valid_body``
(the same guard ``render()`` runs before writing the page), imported here so the CI check and the
in-process check can never drift apart.

    python breaking/check_page.py                      # checks breaking/index.html (default)
    python breaking/check_page.py path/to/index.html   # checks a specific file (e.g. a dated snapshot)

Exit codes: 0 = PASS, 1 = FAIL (malformed body), 2 = usage error (file missing / body block absent).
"""
from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_DEFAULT = _HERE / "index.html"

# The body sits between the "पूरी खबर" heading and the byline (see PAGE_TEMPLATE in
# build_breaking_news.py: <div class="editorial-card …"><h2>पूरी खबर</h2>{{ANALYSIS}}<div class="byline">).
# Terminate at the byline div, or the card's closing </div> for any older snapshot without a byline.
_BODY_RE = re.compile(r"<h2>\s*पूरी खबर\s*</h2>(.*?)(?:<div class=\"byline\"|</div>)", re.S)


def _load_generator():
    """Import the generator by path (no side effects — its logic is under a __main__ guard)."""
    spec = importlib.util.spec_from_file_location("build_breaking_news", _HERE / "build_breaking_news.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(path: Path) -> int:
    if not path.exists():
        print(f"  check_page: file not found: {path}", file=sys.stderr)
        return 2
    html_text = path.read_text(encoding="utf-8")
    m = _BODY_RE.search(html_text)
    if not m:
        print(f"  check_page: could not locate the 'पूरी खबर' body block in {path}", file=sys.stderr)
        return 2
    body_html = m.group(1).strip()
    try:
        _load_generator()._assert_valid_body(body_html)
    except ValueError as exc:
        print(f"  check_page: FAIL ✗  {exc}\n    in {path}", file=sys.stderr)
        return 1
    print(f"  check_page: PASS ✓  one clean paragraph, no stray markers ({path})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate the rendered /breaking page body (single clean paragraph).")
    ap.add_argument("path", nargs="?", default=str(_DEFAULT),
                    help="Path to the rendered index.html (default: breaking/index.html)")
    args = ap.parse_args()
    return check(Path(args.path))


if __name__ == "__main__":
    raise SystemExit(main())
