"""संबंधित खबरें: other /breaking pages on the same subject as this page's lead.

Related means **the same topic** (topics.py): a fixed list of subjects such as
भ्रष्टाचार, स्वास्थ्य or चुनाव, one per day. Matching on vocabulary plus the
editorial beat used to do this, and it only worked for corruption, where the
beat and the subject happen to coincide. Under the "negligence" beat a hospital
death, a school canteen death and an overcrowded hostel all came out related.

Within a topic, the days are ordered by how much they share with the page — the
vocabulary overlap of headline + description (`cluster.similarity` over
`util.keywords`), the measure the clusterer merges stories with — then by
recency. Each side is read in the same shape: a dated page contributes its <h1>
and its meta description, the lead its headline and the first 200 characters
of its analysis, which is exactly what its own meta description holds.

When no other day shares the page's topic, the section becomes "और खबरें" and
shows the latest days instead, under that heading so nobody takes them for
related stories.

The section is Hindi-only like the rest of the page, and its titles render in
the <h3> slot that the publish-time Latin guard scans. So a past headline that
still carries Latin (one from before the Hindi harness) is skipped rather than
allowed to block the whole page from publishing.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from html import unescape

from . import config, topics
from .cluster import MERGE_THRESHOLD, similarity
from .hindi import has_latin, hindi_day_label
from .util import keywords, normalize, truncate

_KEYWORDS = 40


def day_field(day, name: str):
    """Read an archive day given as a syndicate.ArchiveDay or as its as_dict()."""
    return day.get(name) if isinstance(day, dict) else getattr(day, name, None)


def pick(lead: dict | None, days, *, page_slug: str = "",
         limit: int = config.RELATED_LIMIT) -> tuple[str | None, list[dict]]:
    """(topic, cards): up to `limit` other pages on the lead's topic.

    `page_slug` ("YYYY/MM/DD") is the dated page being rendered, which is never
    its own related page, and whose hand label (topics.json) decides its topic;
    empty for the live page, whose topic is classified from the lead. A dated
    page links both ways: to earlier days, and to later ones such as a
    follow-up on the same case, which the daily job adds as they are published.

    When no other day shares the topic, returns (None, the latest
    RELATED_FALLBACK days) for the "और खबरें" section. Returns (None, []) only
    when there is no other page at all.
    """
    lead = lead or {}
    headline = (lead.get("headline") or "").strip()
    if not headline or not days:
        return None, []
    # A description that several pages share word for word is template text,
    # not a summary: the pages published before this generator all carry the
    # same "जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें…" line.
    seen = Counter(normalize(unescape(day_field(day, "description") or ""))
                   for day in days)
    boilerplate = {text for text, n in seen.items() if text and n > 1}

    def summary(text: str) -> str:
        return "" if normalize(text) in boilerplate else text

    lead_summary = summary(truncate(lead.get("analysis") or "", 200))
    topic = (topics.topic_for(page_slug, headline, lead_summary) if page_slug
             else topics.classify(headline, lead_summary))
    words = keywords(f"{headline} {lead_summary}", _KEYWORDS)
    own = normalize(headline)

    same_topic: list[tuple[float, float, dict, set[str]]] = []
    others: list[tuple[float, float, dict, set[str]]] = []
    for day in days:
        slug = day_field(day, "slug") or ""
        # Read off a published page, so HTML entities are still escaped.
        title = unescape(day_field(day, "headline") or "").strip()
        date = day_field(day, "date")
        url = day_field(day, "url") or f"{config.SITE}/breaking/{slug}"
        if not title or slug == page_slug:
            continue
        # The same story frozen on another day under the same headline is the
        # page itself, not a related one.
        if normalize(title) == own or has_latin(title):
            continue
        description = summary(unescape(day_field(day, "description") or ""))
        when = date.timestamp() if date else 0.0
        card = {"url": url, "title": title,
                "when": hindi_day_label(date) if date else ""}
        if topic and topics.topic_for(slug, title, description) == topic:
            overlap = similarity(words, keywords(f"{title} {description}", _KEYWORDS))
            same_topic.append((overlap, when, card, keywords(title)))
        else:
            others.append((0.0, when, card, keywords(title)))

    if same_topic:
        # Closest first; between equals, the more recent day.
        same_topic.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return topic, _distinct(same_topic, limit)
    # Nothing shares the topic: the latest days, for "और खबरें".
    others.sort(key=lambda row: row[1], reverse=True)
    return None, _distinct(others, config.RELATED_FALLBACK)


def _distinct(rows, limit: int) -> list[dict]:
    """The first `limit` cards, one page per story.

    A story that led several days in a row left a snapshot on each and would
    otherwise fill the section with copies of itself. "The same story" is the
    clusterer's merge threshold on the headlines, within
    RELATED_SAME_STORY_DAYS of each other: overlap alone cannot tell two ACB
    arrests apart, since their headlines share a formula.
    """
    window = timedelta(days=config.RELATED_SAME_STORY_DAYS).total_seconds()
    picked: list[dict] = []
    seen: list[tuple[float, set[str]]] = []
    for _score, when, card, title_words in rows:
        if any(abs(when - seen_when) <= window
               and similarity(title_words, seen_words) >= MERGE_THRESHOLD
               for seen_when, seen_words in seen):
            continue
        picked.append(card)
        seen.append((when, title_words))
        if len(picked) >= limit:
            break
    return picked
