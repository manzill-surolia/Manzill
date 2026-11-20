"""RSS feed, Google News sitemap, and discovery of the published archive days.

`scan_archive` reads the dated pages off disk rather than from state, so the
archive index and the feeds cover every snapshot that exists — including the
thirteen that were published before this generator was written and that state
knows nothing about.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from html import unescape

from . import config
from .util import iso, now_utc, parse_iso, rfc822, strip_tags, truncate, xml_esc

_H1_RE = re.compile(r"<h1>(.*?)</h1>", re.S)
_DESC_RE = re.compile(r'<meta name="description" content="(.*?)"')
_SLUG_RE = re.compile(r"^\d{4}/\d{2}/\d{2}$")

# Snapshots are taken at 12:00 IST, so that is the honest publication time for a
# dated page when we have nothing more precise.
SNAPSHOT_HOUR = time(12, 0)


@dataclass
class ArchiveDay:
    slug: str                      # "2026/08/02"
    headline: str
    description: str
    date: datetime                 # 12:00 IST of that day, tz-aware

    @property
    def url(self) -> str:
        return f"{config.SITE}/breaking/{self.slug}"

    def as_dict(self) -> dict:
        return {"slug": self.slug, "headline": self.headline,
                "description": self.description, "date": self.date,
                "url": self.url}


def snapshot_date(slug: str) -> datetime | None:
    """12:00 IST on the day a "YYYY/MM/DD" slug names, or None if it names none."""
    if not _SLUG_RE.match(slug or ""):
        return None
    try:
        year, month, day = (int(p) for p in slug.split("/"))
        return datetime.combine(datetime(year, month, day), SNAPSHOT_HOUR,
                                tzinfo=config.IST)
    except ValueError:
        return None


def scan_archive(root=None) -> list[ArchiveDay]:
    """Every breaking/YYYY/MM/DD/index.html on disk, newest first."""
    root = root or config.BREAKING_DIR
    days: list[ArchiveDay] = []
    if not root.exists():
        return days

    for path in sorted(root.glob("*/*/*/index.html")):
        slug = "/".join(path.parent.relative_to(root).parts)
        stamp = snapshot_date(slug)
        if stamp is None:
            continue

        # errors="replace": one of the pre-existing frozen pages contains a
        # stray control byte, and a decode error there must not take down the
        # archive index for every other day.
        # The <h1> and the meta description are HTML-escaped on the page
        # ("'" is &#x27;). They are decoded here, once, so an ArchiveDay holds
        # plain text like every other headline: each consumer escapes for its
        # own output, and reading the escaped form escaped it twice — the
        # archive card showed &#x27;सूर्या&#x27;.
        html = path.read_text(encoding="utf-8", errors="replace")
        match = _H1_RE.search(html)
        headline = (unescape(strip_tags(match.group(1))) if match
                    else f"{slug} की ब्रेकिंग खबर")
        desc = _DESC_RE.search(html)
        days.append(ArchiveDay(slug=slug, headline=headline.strip(),
                               description=unescape(strip_tags(desc.group(1)))
                               if desc else "",
                               date=stamp))

    days.sort(key=lambda d: d.date, reverse=True)
    return days


# --------------------------------------------------------------------------- #
# RSS
# --------------------------------------------------------------------------- #
def render_rss(state: dict, days: list[ArchiveDay], *, limit: int = 30) -> str:
    """RSS 2.0. One item for the live lead, then one per archived day.

    Every item gets its own link and a stable guid — a feed whose items all
    point at the same URL collapses into a single entry in most readers.
    """
    lead = state.get("lead") or {}
    generated = parse_iso(state.get("generated_at")) or now_utc()
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        "    <title>जयपुर न्यूज़ — ब्रेकिंग</title>",
        f"    <link>{config.BREAKING_URL}</link>",
        f'    <atom:link href="{config.SITE}/breaking/rss.xml" rel="self" '
        'type="application/rss+xml"/>',
        "    <description>जयपुर और राजस्थान की जवाबदेही से जुड़ी ताज़ा ब्रेकिंग "
        "खबरें हिंदी में।</description>",
        "    <language>hi-IN</language>",
        "    <ttl>60</ttl>",
        f"    <lastBuildDate>{rfc822(generated)}</lastBuildDate>",
    ]

    if lead.get("headline"):
        started = parse_iso(lead.get("started_at")) or generated
        lines += [
            "    <item>",
            f"      <title>{xml_esc(lead['headline'])}</title>",
            f"      <link>{config.BREAKING_URL}</link>",
            f'      <guid isPermaLink="false">breaking-{xml_esc(lead.get("id", "live"))}</guid>',
            f"      <pubDate>{rfc822(started)}</pubDate>",
            f"      <description>{xml_esc(truncate(lead.get('analysis', ''), 400))}"
            "</description>",
            "    </item>",
        ]

    for day in days[:limit]:
        lines += [
            "    <item>",
            f"      <title>{xml_esc(day.headline)}</title>",
            f"      <link>{day.url}</link>",
            f'      <guid isPermaLink="true">{day.url}</guid>',
            f"      <pubDate>{rfc822(day.date)}</pubDate>",
            f"      <description>{xml_esc(day.description or day.headline)}"
            "</description>",
            "    </item>",
        ]

    lines += ["  </channel>", "</rss>", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Google News sitemap
# --------------------------------------------------------------------------- #
def render_news_sitemap(state: dict, days: list[ArchiveDay], *,
                        now: datetime | None = None) -> str:
    """A Google News sitemap covers only the last two days.

    Everything older is already discoverable through the root sitemap.xml, and
    including it here is what gets a news sitemap ignored.
    """
    now = now or now_utc()
    cutoff = now - timedelta(hours=48)
    lead = state.get("lead") or {}
    generated = parse_iso(state.get("generated_at")) or now

    def entry(loc: str, published: datetime, title: str) -> list[str]:
        return [
            "  <url>",
            f"    <loc>{xml_esc(loc)}</loc>",
            f"    <lastmod>{published.astimezone(config.IST).isoformat()}</lastmod>",
            "    <news:news>",
            "      <news:publication>",
            f"        <news:name>{xml_esc(config.PUBLICATION_SHORT)}</news:name>",
            f"        <news:language>{config.PUBLICATION_LANG}</news:language>",
            "      </news:publication>",
            f"      <news:publication_date>{iso(published)}</news:publication_date>",
            f"      <news:title>{xml_esc(title)}</news:title>",
            "    </news:news>",
            "  </url>",
        ]

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"',
        '        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">',
    ]
    if lead.get("headline"):
        lines += entry(config.BREAKING_URL, generated, lead["headline"])
    for day in days:
        if day.date >= cutoff:
            lines += entry(day.url, day.date, day.headline)
    lines += ["</urlset>", ""]
    return "\n".join(lines)
