"""Fetch and parse the news feeds listed in data/feeds.json.

Everything here degrades: a feed that 404s, times out or returns junk costs one
log line and is skipped. A run is only abandoned when *every* Google News query
failed, because at that point there is no corpus to reason about.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta

from . import config
from .hindi import clean_title, hindi_source
from .util import (HttpError, http_get, keywords, normalize, now_utc,
                   parse_feed_date, sha, strip_tags, truncate)

# Google News wraps titles as "Headline - Outlet"; the <source> element carries
# the outlet separately, which is what we actually render.
_NS = {"dc": "http://purl.org/dc/elements/1.1/",
       "media": "http://search.yahoo.com/mrss/",
       "atom": "http://www.w3.org/2005/Atom"}

# Digest/roundup items bundle unrelated stories under one headline. They wreck
# clustering (everything looks related to everything) and they can never be a
# lead, so they are dropped at parse time.
_ROUNDUP_MARKERS = (
    "news today", "top news", "news headlines", "morning news", "evening news",
    "news bulletin", "roundup", "round-up", "live updates", "highlights",
    "की बड़ी खबरें", "बड़ी खबरें", "मुख्य समाचार", "आज की खबरें", "समाचार बुलेटिन",
    "टॉप न्यूज", "टॉप न्यूज़", "सुर्खियां", "सुर्खियाँ", "एक नजर", "एक नज़र",
)


@dataclass
class Item:
    """One normalised feed entry."""
    title: str
    url: str
    summary: str = ""
    outlet: str = ""
    published: datetime | None = None
    feed_id: str = ""
    lang: str = "hi"
    archival: bool = False
    key: str = ""                       # dedup key
    words: set[str] = field(default_factory=set, repr=False)

    def to_json(self) -> dict:
        out = asdict(self)
        out.pop("words", None)
        out["published"] = self.published.isoformat() if self.published else None
        return out

    @property
    def outlet_hi(self) -> str:
        return hindi_source(self.outlet)

    def age_hours(self, ref: datetime | None = None) -> float:
        if self.published is None:
            return 999.0
        return ((ref or now_utc()) - self.published).total_seconds() / 3600.0


def is_roundup(title: str) -> bool:
    """True for digest items that bundle several unrelated stories.

    Two signals: a marker phrase, or the structural 'Head: a, b, c and d' shape
    that a bulletin headline has and a single-event headline does not.
    """
    low = (title or "").lower()
    if any(marker in low for marker in _ROUNDUP_MARKERS):
        return True
    head, sep, tail = title.partition(":")
    if sep and len(head) < 45 and tail.count(",") >= 2:
        return True
    return False


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #
def _text(node, *paths: str) -> str:
    for path in paths:
        found = node.find(path, _NS) if ":" in path else node.find(path)
        if found is not None and (found.text or "").strip():
            return found.text.strip()
    return ""


def parse_rss(blob: bytes, *, feed_id: str, lang: str = "hi",
              outlet: str = "", archival: bool = False) -> list[Item]:
    """Parse RSS 2.0 (and Atom, loosely) into Items. Never raises on bad input."""
    try:
        root = ET.fromstring(blob)
    except ET.ParseError:
        return []

    nodes = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    items: list[Item] = []
    for node in nodes:
        title = strip_tags(_text(node, "title", "{http://www.w3.org/2005/Atom}title"))
        if not title:
            continue

        link = _text(node, "link", "guid")
        if not link:
            anchor = node.find("{http://www.w3.org/2005/Atom}link")
            if anchor is not None:
                link = anchor.attrib.get("href", "")
        link = link.strip()
        if not link.startswith("http"):
            continue

        # Google News puts the real outlet in <source>; direct feeds do not have
        # one, so the registry's name stands in.
        node_outlet = _text(node, "source", "dc:creator") or outlet
        title = clean_title(title, node_outlet)
        if not title or is_roundup(title):
            continue

        summary = truncate(strip_tags(_text(
            node, "description", "summary",
            "{http://www.w3.org/2005/Atom}summary")), 400)
        # Google News descriptions are a block of <a> links to the same story;
        # once tags are stripped they are just the headline again.
        if normalize(summary).startswith(normalize(title)[:40]):
            summary = ""

        published = parse_feed_date(
            _text(node, "pubDate", "dc:date", "published",
                  "{http://www.w3.org/2005/Atom}updated"))

        items.append(Item(
            title=title, url=link, summary=summary, outlet=node_outlet.strip(),
            published=published, feed_id=feed_id, lang=lang, archival=archival,
            key=dedup_key(link, title), words=keywords(f"{title} {summary}"),
        ))
    return items


def dedup_key(url: str, title: str) -> str:
    """Stable identity for an article across feeds.

    Keyed on the **title**, not the URL, because the same story reaches us
    through several routes: an opaque `news.google.com/rss/articles/CBMi…`
    token, a second such token from a different query, and — when a direct
    outlet feed is live — the publisher's own URL. Only the title is common to
    all three, so URL-based keying would let one story appear three times.

    Titles are normalised (tags, case, punctuation and Devanagari digits folded)
    and the outlet suffix Google News appends is stripped before this is called.
    Getting the key wrong costs dedup accuracy, never a broken link: the href we
    render is always the URL exactly as received.
    """
    return sha(normalize(title)[:90])


def url_key(url: str) -> str:
    """Publisher-URL identity, used as a second dedup pass.

    Catches the case the title key misses: one outlet republishing a story under
    a lightly reworded headline at the same URL.
    """
    parsed = urllib.parse.urlsplit(url or "")
    if not parsed.netloc or "news.google.com" in parsed.netloc:
        return ""
    return sha(parsed.netloc.lower().removeprefix("www."), parsed.path.rstrip("/"))


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
@dataclass
class FeedSpec:
    id: str
    url: str
    lang: str = "hi"
    outlet: str = ""
    tier: str = "core"
    archival: bool = False


def load_registry(path=None) -> tuple[list[FeedSpec], dict]:
    raw = json.loads((path or config.FEEDS_PATH).read_text(encoding="utf-8"))
    gnews = raw["gnews"]
    specs: list[FeedSpec] = []

    for key, template in (("queries_hi", gnews["search_hi"]),
                          ("queries_en", gnews["search_en"])):
        for entry in raw.get(key, []):
            specs.append(FeedSpec(
                id=entry["id"],
                url=template.format(q=urllib.parse.quote(entry["q"], safe="")),
                lang="hi" if key == "queries_hi" else "en",
                tier="core", archival=bool(entry.get("archival")),
            ))

    specs.append(FeedSpec(id="gnews-geo", url=gnews["geo"], lang="hi", tier="core"))

    for entry in raw.get("outlets", []):
        specs.append(FeedSpec(
            id=entry["id"], url=entry["url"], lang=entry.get("lang", "hi"),
            outlet=entry.get("outlet", ""), tier=entry.get("tier", "probe"),
            archival=bool(entry.get("archival")),
        ))
    return specs, raw


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #
def _parked(health: dict, feed_id: str, now: datetime) -> bool:
    entry = health.get(feed_id) or {}
    until = entry.get("disabled_until")
    if not until:
        return False
    try:
        return datetime.fromisoformat(until) > now
    except ValueError:
        return False


def _record(health: dict, feed_id: str, ok: bool, now: datetime, note: str = "") -> None:
    entry = health.setdefault(feed_id, {"ok": 0, "fail": 0, "streak": 0,
                                        "last_ok": None, "disabled_until": None,
                                        "note": ""})
    if ok:
        entry["ok"] = entry.get("ok", 0) + 1
        entry["streak"] = 0
        entry["last_ok"] = now.isoformat()
        entry["disabled_until"] = None
        entry["note"] = ""
    else:
        entry["fail"] = entry.get("fail", 0) + 1
        entry["streak"] = entry.get("streak", 0) + 1
        entry["note"] = note[:120]
        # Five consecutive failures is a dead URL, not a blip. Park it for a day
        # so it stops costing 12s of every run.
        if entry["streak"] >= 5:
            entry["disabled_until"] = (now + timedelta(hours=24)).isoformat()


def fetch_all(specs: list[FeedSpec], *, health: dict | None = None,
              log=print) -> tuple[list[Item], dict]:
    """Fetch every live feed. Returns (items, summary).

    `summary["core_ok"]` is what the caller checks: zero means we have no
    corpus and the run should take the keep-last-page path.
    """
    health = health if health is not None else {}
    now = now_utc()
    deadline = time.monotonic() + config.FEED_PHASE_BUDGET
    items: list[Item] = []
    summary = {"core_ok": 0, "core_fail": 0, "outlet_ok": 0, "outlet_fail": 0,
               "skipped": 0, "rows": []}

    for spec in specs:
        if _parked(health, spec.id, now):
            summary["skipped"] += 1
            continue
        if time.monotonic() > deadline:
            log(f"  feed budget spent — skipping {spec.id} and the rest")
            summary["skipped"] += 1
            continue

        try:
            blob = http_get(spec.url)
            parsed = parse_rss(blob, feed_id=spec.id, lang=spec.lang,
                               outlet=spec.outlet, archival=spec.archival)
        except HttpError as exc:
            _record(health, spec.id, False, now, f"HTTP {exc.status}")
            summary["rows"].append((spec.id, spec.tier, f"HTTP {exc.status}", 0))
            summary["core_fail" if spec.tier == "core" else "outlet_fail"] += 1
            continue
        except Exception as exc:                       # network/DNS/parse
            _record(health, spec.id, False, now, type(exc).__name__)
            summary["rows"].append((spec.id, spec.tier, type(exc).__name__, 0))
            summary["core_fail" if spec.tier == "core" else "outlet_fail"] += 1
            continue

        _record(health, spec.id, True, now)
        summary["rows"].append((spec.id, spec.tier, "ok", len(parsed)))
        summary["core_ok" if spec.tier == "core" else "outlet_ok"] += 1
        items.extend(parsed)

    return items, summary


def dedupe(items: list[Item]) -> list[Item]:
    """Collapse duplicates, preferring the copy with the most usable metadata.

    Two passes, because the two key kinds catch different duplicates: the title
    key collapses one story arriving through several feeds, and the URL key
    collapses one URL arriving under several headlines.

    A direct-outlet URL beats a Google News redirector for the same story: it is
    a real link for the reader and a real domain for E-E-A-T.
    """
    def collapse(pool: list[Item], key_of) -> list[Item]:
        best: dict[str, Item] = {}
        passthrough: list[Item] = []
        for item in pool:
            key = key_of(item)
            if not key:
                passthrough.append(item)
                continue
            current = best.get(key)
            if current is None:
                best[key] = item
                continue
            if _rank(item) > _rank(current):
                # Keep the better copy, but never lose metadata we already had.
                if item.published is None:
                    item.published = current.published
                if not item.summary:
                    item.summary = current.summary
                if not item.outlet:
                    item.outlet = current.outlet
                best[key] = item
            elif current.published is None and item.published is not None:
                current.published = item.published
        return list(best.values()) + passthrough

    return collapse(collapse(items, lambda i: i.key), url_key_of)


def url_key_of(item: Item) -> str:
    return url_key(item.url)


def _rank(item: Item) -> tuple:
    direct = "news.google.com" not in (item.url or "")
    return (direct, bool(item.summary), bool(item.published), bool(item.outlet))


def recent(items: list[Item], *, max_age_hours: float, ref=None) -> list[Item]:
    """Items inside the age window. Undated items are kept — Google News omits
    pubDate often enough that dropping them would thin the corpus badly."""
    ref = ref or now_utc()
    return [i for i in items
            if i.published is None or i.age_hours(ref) <= max_age_hours]
