"""संबंधित खबरें: other /breaking pages on the same subject as this page's lead.

A corruption lead should point at the earlier corruption days, a custodial death
at the earlier custodial deaths. "Same subject" is measured the way the rest of
the harness already compares stories, so there is one notion of similarity, not
two that drift apart:

* the vocabulary overlap of headline + description (`cluster.similarity` over
  `util.keywords`), the measure the clusterer merges stories with;
* plus a bonus when `score.beat_for` puts both on the same beat, so two bribery
  arrests with different names and places still find each other.

Each side is read in the same shape: a dated page contributes its <h1> and its
meta description, and the lead contributes its headline and the first 200
characters of its analysis, which is exactly what its own meta description
holds. Comparing like with like keeps the scores honest.

The section is Hindi-only like the rest of the page, and its titles render in
the <h3> slot that the publish-time Latin guard scans. So a past headline that
still carries Latin (one from before the Hindi harness) is skipped rather than
allowed to block the whole page from publishing.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from html import unescape

from . import config
from .cluster import MERGE_THRESHOLD, similarity
from .hindi import has_latin, hindi_day_label
from .score import beat_for
from .util import keywords, normalize, truncate

_KEYWORDS = 40


def day_field(day, name: str):
    """Read an archive day given as a syndicate.ArchiveDay or as its as_dict()."""
    return day.get(name) if isinstance(day, dict) else getattr(day, name, None)


def _profile(headline: str, description: str) -> tuple[set[str], str | None]:
    text = f"{headline} {description}"
    return keywords(text, _KEYWORDS), beat_for(headline, description)


def pick(lead: dict | None, days, *, page_slug: str = "",
         limit: int = config.RELATED_LIMIT) -> list[dict]:
    """Up to `limit` past pages related to `lead`, most related first.

    `page_slug` ("YYYY/MM/DD") is the dated page being rendered, which is never
    its own related page; empty for the live page. A dated page links both
    ways: to earlier days, and to later ones such as a follow-up on the same
    case, which the daily job adds as they are published. Returns card dicts for
    render.related_html.
    """
    lead = lead or {}
    headline = (lead.get("headline") or "").strip()
    if not headline or not days:
        return []
    # A description that several pages share word for word is template text,
    # not a summary: the pages published before this generator all carry the
    # same "जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें…" line, and counting it as
    # vocabulary made every one of them "related" to every other.
    seen = Counter(normalize(unescape(day_field(day, "description") or ""))
                   for day in days)
    boilerplate = {text for text, n in seen.items() if text and n > 1}

    def summary(text: str) -> str:
        return "" if normalize(text) in boilerplate else text

    words, beat = _profile(headline,
                           summary(truncate(lead.get("analysis") or "", 200)))
    if not words:
        return []
    own = normalize(headline)

    scored: list[tuple[float, float, dict, set[str]]] = []
    for day in days:
        slug = day_field(day, "slug") or ""
        # Read off a published page, so HTML entities are still escaped.
        title = unescape(day_field(day, "headline") or "").strip()
        date = day_field(day, "date")
        url = day_field(day, "url") or f"{config.SITE}/breaking/{slug}"
        if not title or slug == page_slug:
            continue
        # The same story frozen on an earlier day under the same headline is the
        # page itself, not a related one.
        if normalize(title) == own:
            continue
        if has_latin(title):
            continue
        their_words, their_beat = _profile(
            title, summary(unescape(day_field(day, "description") or "")))
        score = similarity(words, their_words)
        if beat and beat == their_beat:
            score += config.RELATED_BEAT_BONUS
        if score < config.RELATED_MIN_SCORE:
            continue
        card = {"url": url, "title": title,
                "when": hindi_day_label(date) if date else ""}
        scored.append((score, date.timestamp() if date else 0.0, card,
                       keywords(title)))

    # Most related first; between equals, the more recent day.
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)

    window = timedelta(days=config.RELATED_SAME_STORY_DAYS).total_seconds()
    picked: list[dict] = []
    seen: list[tuple[float, set[str]]] = []
    for _score, when, card, title_words in scored:
        # One page per story: a story that led several days in a row would
        # otherwise fill the section with copies of itself.
        if any(abs(when - seen_when) <= window
               and similarity(title_words, seen_words) >= MERGE_THRESHOLD
               for seen_when, seen_words in seen):
            continue
        picked.append(card)
        seen.append((when, title_words))
        if len(picked) >= limit:
            break
    return picked
