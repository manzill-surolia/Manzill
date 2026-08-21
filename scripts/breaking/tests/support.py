"""Shared fixture loading for the test suite."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from breaking import cluster, feeds, store
from breaking.util import iso, now_utc

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FEEDS = FIXTURES / "feeds"
GROQ = FIXTURES / "groq"


def groq_fixture(name: str) -> dict:
    return json.loads((GROQ / f"{name}.json").read_text(encoding="utf-8"))


def load_items(*names: str) -> list[feeds.Item]:
    """Parse the named feed fixtures (all of them when none are given)."""
    paths = ([FEEDS / f"{n}.xml" for n in names] if names
             else sorted(FEEDS.glob("*.xml")))
    items: list[feeds.Item] = []
    for path in paths:
        items.extend(feeds.parse_rss(path.read_bytes(), feed_id=path.stem))
    return feeds.dedupe(items)


def lead_evidence():
    """(evidence, others) exactly as the pipeline builds them for the fixtures."""
    from breaking import score
    items = load_items()
    ranked = cluster.rank(cluster.build(items), score.score_cluster)
    regrouped = cluster.apply_partition(ranked, groq_fixture("editor")["groups"])
    wanted = ranked[0].lead.key
    lead = next(c for c in regrouped if any(i.key == wanted for i in c.items))
    evidence = cluster.evidence_for(lead)
    others = [c.lead for c in regrouped if c is not lead][:6]
    return evidence, others


def sample_state(*, hours_ago: float = 0.5, checked_hours_ago: float = 0.0) -> dict:
    """A published-looking state, good enough to render and to roll over from."""
    now = now_utc()
    state = store.empty_state()
    state["generated_at"] = iso(now - timedelta(hours=hours_ago))
    state["checked_at"] = iso(now - timedelta(hours=checked_hours_ago))
    state["lead"] = {
        "id": "seedstory01",
        "beat": "corruption",
        "against_state": True,
        "severity": 7,
        "started_at": iso(now - timedelta(hours=hours_ago + 2)),
        "newest_evidence_at": iso(now - timedelta(hours=hours_ago)),
        "headline": "नगर निगम के ठेके में गड़बड़ी का आरोप, जांच के आदेश",
        "analysis": ("अधिकारियों के अनुसार नगर निगम के एक ठेके में अनियमितता की "
                     "शिकायत मिली थी, जिसके बाद जांच के आदेश दिए गए। रिपोर्ट के "
                     "मुताबिक ठेका बिना पूरी प्रक्रिया के दिया गया था।"),
        "key_facts": [{"text": "शिकायत के बाद जांच के आदेश दिए गए", "evidence_ids": [0]},
                      {"text": "ठेके की प्रक्रिया पर सवाल उठे", "evidence_ids": [0]},
                      {"text": "रिपोर्ट मांगी गई है", "evidence_ids": [0]}],
        "accountability_questions": ["ठेका किसकी मंजूरी से दिया गया?",
                                     "जांच रिपोर्ट कब सार्वजनिक होगी?"],
        "what_next": "जांच रिपोर्ट और आगे की कार्रवाई पर नजर रहेगी।",
        "developments": [
            {"key": "dev1", "date_label": "ताज़ा स्थिति",
             "text": "जांच के आदेश दिए गए।", "source_hi": "पत्रिका",
             "at": iso(now - timedelta(hours=hours_ago))},
            {"key": "dev2", "date_label": "पृष्ठभूमि",
             "text": "ठेके को लेकर शिकायत दर्ज कराई गई थी।", "source_hi": "",
             "at": iso(now - timedelta(hours=hours_ago + 6))},
        ],
        "sources": [{"url": "https://www.patrika.com/x", "title": "ठेके में गड़बड़ी",
                     "summary": "जांच के आदेश", "outlet": "पत्रिका", "when": "आज"}],
    }
    state["other_stories"] = [
        {"url": "https://example.com/other", "title": "जयपुर में जलभराव",
         "summary": "निचले इलाकों में पानी", "outlet": "पत्रिका", "when": ""}]
    return state
