#!/usr/bin/env python3
"""Mirror new www.manzill.com/breaking stories to x.com/manzill.

Runs from GitHub Actions right after ``build_breaking_news.py`` regenerates the feed
(see ../.github/workflows/breaking-news.yml). It reads the freshly-written
``breaking/data/state.json`` and posts to X only when the feed carries GENUINELY NEW
content — never on a bare timestamp re-stamp (the generator rewrites ``pubDate`` every
run, and X rejects duplicate posts). Concretely:

    * a new lead story (``state["lead"]["id"]`` changed)  -> a top-level tweet
    * new developments added to the current lead          -> threaded replies

A small marker file, ``breaking/data/x_state.json``, records what has already been
posted so the next cron cycle dedups against it. The GitHub Actions step that commits
``breaking/`` picks this marker up automatically, so it persists across runs.

Auth is X API v2 create-tweet over OAuth 1.0a user context (four credentials for the
@manzill account), read from environment variables only — no secrets in the repo:

    X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET

Fail-safe by design: if the credentials are absent, or the X API errors, the script
logs and exits 0 without touching the marker, so it retries next cycle and NEVER breaks
the news build.

Usage:
    python breaking/post_to_x.py             # post any new content (needs the 4 X_* vars)
    python breaking/post_to_x.py --dry-run   # print what would be posted; no API, no creds
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "breaking" / "data" / "state.json"
MARKER_PATH = ROOT / "breaking" / "data" / "x_state.json"

PAGE_URL = "https://www.manzill.com/breaking"

# X counts a t.co-wrapped link as 23 weighted units regardless of its real length.
TCO_LEN = 23
TWEET_LIMIT = 280
LEAD_PREFIX = "🔴 ब्रेकिंग: "
DEV_PREFIX = "🔴 अपडेट: "

# When True, a brand-new lead also threads the backstory developments it arrives with.
# Default False: post the headline now, and thread only developments added *after* this
# run, so a new story is one tweet rather than a sudden burst.
THREAD_BACKLOG = False

CRED_VARS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")


def _log(msg: str) -> None:
    print(f"[post_to_x] {msg}", file=sys.stderr)


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _weighted_len(text: str) -> int:
    """Approximate X's weighted character count.

    Devanagari (U+0900–097F) and Latin count as 1 per X's rules; emoji and other
    astral-plane characters count as 2. Good enough for a Hindi headline plus one emoji.
    """
    total = 0
    for ch in text:
        total += 2 if ord(ch) > 0x1100 and not (0x0900 <= ord(ch) <= 0x097F) else 1
    return total


def _compose(prefix: str, body: str, with_link: bool) -> str:
    """Build a tweet ``prefix + body`` (+ link), truncating body to fit TWEET_LIMIT.

    X wraps every URL to a ``TCO_LEN``-weight t.co link, so the link is budgeted at
    ``TCO_LEN`` regardless of its real length.
    """
    tail = f"\n\n{PAGE_URL}" if with_link else ""
    budget = TWEET_LIMIT - _weighted_len(prefix) - (TCO_LEN + 2 if with_link else 0)
    body = body.strip()
    if _weighted_len(body) > budget:
        # Trim character-by-character (weighted), leaving room for the ellipsis.
        ellipsis = "…"
        limit = budget - _weighted_len(ellipsis)
        out, used = [], 0
        for ch in body:
            w = _weighted_len(ch)
            if used + w > limit:
                break
            out.append(ch)
            used += w
        body = "".join(out).rstrip() + ellipsis
    return f"{prefix}{body}{tail}"


def _dev_body(dev: dict) -> str:
    label = (dev.get("label") or "").strip()
    text = (dev.get("text") or "").strip()
    return f"{label} — {text}" if label else text


def _make_client():
    """Return a tweepy Client, or None if credentials are missing."""
    missing = [v for v in CRED_VARS if not os.environ.get(v)]
    if missing:
        _log(f"X credentials not set ({', '.join(missing)}); skipping.")
        return None
    try:
        import tweepy
    except ImportError:
        _log("tweepy not installed; skipping. (add tweepy to scripts/requirements.txt)")
        return None
    return tweepy.Client(
        consumer_key=os.environ["X_API_KEY"],
        consumer_secret=os.environ["X_API_SECRET"],
        access_token=os.environ["X_ACCESS_TOKEN"],
        access_token_secret=os.environ["X_ACCESS_TOKEN_SECRET"],
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Post new /breaking stories to x.com/manzill.")
    ap.add_argument("--dry-run", action="store_true",
                    help="Print what would be posted without calling the X API.")
    args = ap.parse_args()

    state = _load_json(STATE_PATH)
    lead = state.get("lead") or {}
    lead_id = lead.get("id")
    headline = (lead.get("headline") or "").strip()
    developments = [d for d in lead.get("developments", []) if (d.get("text") or "").strip()]

    if not lead_id or not headline:
        _log("No lead headline in state.json; nothing to post.")
        return 0

    marker = _load_json(MARKER_PATH)
    new_lead = marker.get("lead_id") != lead_id

    # Decide the queue of (text, is_reply) tweets to send this run.
    queue: list[tuple[str, bool]] = []
    root_tweet_id = marker.get("root_tweet_id")
    posted_dev_count = 0 if new_lead else int(marker.get("posted_dev_count", 0))

    if new_lead:
        queue.append((_compose(LEAD_PREFIX, headline, with_link=True), False))
        # Baseline the development counter unless we want to thread the backstory too.
        posted_dev_count = 0 if THREAD_BACKLOG else len(developments)

    for dev in developments[posted_dev_count:]:
        queue.append((_compose(DEV_PREFIX, _dev_body(dev), with_link=True), True))

    if not queue:
        _log(f"No new content for lead {lead_id}; nothing to post.")
        return 0

    if args.dry_run:
        _log(f"DRY RUN — would post {len(queue)} tweet(s) for lead {lead_id}:")
        for i, (text, is_reply) in enumerate(queue, 1):
            kind = "reply" if is_reply else "tweet"
            print(f"\n--- {kind} {i} ({_weighted_len(text)} wt) ---\n{text}")
        return 0

    client = _make_client()
    if client is None:
        return 0  # not configured — safe no-op, marker untouched so it retries later

    # Guard against ever re-sending identical text (belt-and-suspenders vs. error 187).
    last_hash = marker.get("last_text_hash")
    try:
        for text, is_reply in queue:
            text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if text_hash == last_hash:
                continue
            reply_to = root_tweet_id if is_reply else None
            resp = client.create_tweet(text=text, in_reply_to_tweet_id=reply_to)
            tweet_id = str(resp.data["id"])
            _log(f"posted {'reply' if is_reply else 'tweet'} {tweet_id}")
            if not is_reply:
                root_tweet_id = tweet_id  # a new lead becomes the thread root
            last_hash = text_hash
            posted_dev_count += 1 if is_reply else 0
    except Exception as exc:  # noqa: BLE001 — never fail the news build on an X error
        _log(f"X API error: {exc!r}; leaving marker so it retries next cycle.")
        return 0

    marker = {
        "lead_id": lead_id,
        "root_tweet_id": root_tweet_id,
        "posted_dev_count": len(developments),
        "last_text_hash": last_hash,
    }
    MARKER_PATH.write_text(json.dumps(marker, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    _log(f"updated marker for lead {lead_id} (posted_dev_count={len(developments)}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
