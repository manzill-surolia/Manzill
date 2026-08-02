#!/usr/bin/env python3
"""Google News RSS: fetch the Jaipur queries and turn them into deduped feed items.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import re
import html
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

from .config import (
    ARCHIVAL_QUERIES,
    FEED_QUERIES,
    GNEWS,
    GNEWS_HI,
    HINDI_ARCHIVAL_QUERIES,
    HINDI_QUERIES,
    ROUNDUP_MARKERS,
    _ROUNDUP_LEADIN,
)

from .util import (
    http_get,
    normalize,
    now_utc,
)


def is_roundup(item: dict) -> bool:
    """True if a feed item is a digest/roundup ("<City> News Today, <date>: A, B and C") that bundles
    several unrelated stories. Such items are dropped before clustering so the page stays single-story.

    Two detectors: (1) any ROUNDUP_MARKERS phrase in the normalized title; (2) a structural check on
    the RAW title — a digest lead-in word (news/today/khabar/…) before a colon whose tail is a
    comma-list of topics. The structural check catches new digest phrasings (e.g. the LatestLY
    "Jaipur News Today, July 18, 2026: wall collapse, murder case and hospital") that (1) would miss,
    while a plain single story ("ACB traps patwari: Rs 50,000 bribe recovered") has no lead-in word
    before its colon and is not flagged."""
    raw = item.get("title", "") or ""
    if any(m in normalize(raw) for m in ROUNDUP_MARKERS):
        return True
    head, sep, tail = raw.lower().partition(":")
    if sep and "," in tail and any(w in head for w in _ROUNDUP_LEADIN):
        return True
    return False
def parse_pubdate(raw: str | None) -> datetime:
    if raw:
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            pass
    return now_utc()
def clean_summary(raw: str | None) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:400]
def fetch_feed(query: str, archival: bool = False, hindi: bool = False) -> list[dict]:
    url = (GNEWS_HI if hindi else GNEWS).format(q=urllib.request.quote(query))
    try:
        raw = http_get(url)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        print(f"  ! feed failed ({query}): {exc}", file=sys.stderr)
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        print(f"  ! feed parse error ({query}): {exc}", file=sys.stderr)
        return []

    items = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if not title or not link:
            continue
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None else ""
        # Google News titles look like "Headline - Source"; drop the suffix.
        if source and title.endswith(" - " + source):
            title = title[: -(len(source) + 3)].strip()
        elif " - " in title:
            head, _, tail = title.rpartition(" - ")
            if head and len(tail) < 40:
                title, source = head.strip(), source or tail.strip()
        items.append(
            {
                "title": title,
                "link": link,
                "source": source,
                "published": parse_pubdate(item.findtext("pubDate")),
                "summary": clean_summary(item.findtext("description")),
                # archival=True items come from the wider-window backfill queries: they seed the
                # timeline/archive but are too old to lead or show as a "breaking" card.
                "archival": archival,
                # hindi=True items come from the Hindi edition. Unlike archival ones these ARE fresh,
                # so age alone would let them lead — `hindi_only` is what holds them out of that race.
                "hindi": hindi,
            }
        )
    return items
def gather_items() -> list[dict]:
    seen: dict[str, dict] = {}

    def consider(it: dict) -> None:
        if is_roundup(it):
            return  # drop digest/roundup items — they merge unrelated stories into one headline
        key = normalize(it["title"])[:80]
        if not key:
            return
        prev = seen.get(key)
        # Prefer a fresh (non-archival) sighting over a backfill duplicate; otherwise the newest.
        # A tuple compare: (is_fresh, published) — True sorts above False, then newer wins.
        if prev is None or (not it.get("archival", False), it["published"]) > (
            not prev.get("archival", False), prev["published"]
        ):
            seen[key] = it

    # Log what each query CONTRIBUTED that no earlier query had, not how many items it returned.
    # Five of these queries are topic-shaped (crime / politics / assembly / civic / protest), left
    # over from the deleted politics beat; with no topic gate they may be earning their keep on
    # recall or may be pure duplication of the two broad queries. A week of these lines answers that
    # with data instead of an argument.
    for query in FEED_QUERIES:          # fresh sightings first (when:1d/2d)
        before = len(seen)
        for it in fetch_feed(query, archival=False):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · {query[:64]}")
    for query in ARCHIVAL_QUERIES:      # then wider-window backfill (when:14d/30d)
        before = len(seen)
        for it in fetch_feed(query, archival=True):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · [backfill] {query[:52]}")
    for query in HINDI_QUERIES:         # the local Hindi press (fresh; can now lead via grouping)
        before = len(seen)
        for it in fetch_feed(query, hindi=True):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · [hindi] {query[:52]}")
    for query in HINDI_ARCHIVAL_QUERIES:  # local-press backfill — seeds the Hindi timeline history
        before = len(seen)
        for it in fetch_feed(query, archival=True, hindi=True):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · [hindi backfill] {query[:44]}")
    items = list(seen.values())
    items.sort(key=lambda x: x["published"], reverse=True)
    return items
