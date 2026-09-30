#!/usr/bin/env python3
"""Report whether /breaking is stuck on one story, and why.

Reads scripts/breaking/data/state.json: how long the current story has led,
the last runs from the run ledger (what each tried, the trending verdict, what
the validator rejected), and the rejection reasons that keep recurring. Used by
the hourly workflow to open an issue when the page is stuck, and runnable
locally to answer "why is the same news showing again?" in one command.

    python scripts/check_breaking_health.py
    python scripts/check_breaking_health.py --runs 24
    python scripts/check_breaking_health.py --state /tmp/preview/state.json

Exits 1 when the page is stuck (see breaking/health.py), 0 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from breaking import config, health  # noqa: E402


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", default=str(config.STATE_PATH),
                        help="state.json to read (default: the repo's)")
    parser.add_argument("--runs", type=int, default=12,
                        help="how many ledger entries to list")
    args = parser.parse_args(argv[1:])

    path = Path(args.state)
    if not path.exists():
        print(f"{path}: missing")
        return 0
    state = json.loads(path.read_text(encoding="utf-8"))
    report = health.check(state, runs=args.runs)
    print("\n".join(report.lines))
    return 1 if report.stuck else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
