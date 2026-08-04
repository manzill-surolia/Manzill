"""build_lead: timeline timestamps, the Hindi card drop-gate, Latin-outlet
omission, and the publish-time Hindi guard."""

from __future__ import annotations

import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from breaking import feeds, pipeline, store
from breaking.util import keywords, now_utc

from . import support


def item(title: str, outlet: str, hours_ago: float | None,
         url: str = "https://example.com/a", key: str | None = None) -> feeds.Item:
    published = None if hours_ago is None else now_utc() - timedelta(hours=hours_ago)
    return feeds.Item(title=title, url=url, summary="", outlet=outlet,
                      published=published, feed_id="t", key=key or url,
                      words=keywords(title))


def story(**overrides) -> dict:
    base = {
        "headline": "जेडीए के दो अधिकारियों पर रिश्वत का आरोप",
        "analysis": "अधिकारियों के अनुसार जाँच के आदेश दिए गए हैं। " * 4,
        "key_facts": [{"text": "जाँच के आदेश दिए गए", "evidence_ids": [0]}],
        "accountability_questions": ["जाँच रिपोर्ट कब आएगी?"],
        "what_next": "आगे की कार्रवाई पर नजर रहेगी।",
        "developments": [],
        "sources": [],
        "other_stories": [],
    }
    base.update(overrides)
    return base


class BuildLeadTest(unittest.TestCase):
    def setUp(self):
        self.runner = pipeline.Runner(offline_dir=str(support.FEEDS))
        self.runner.state = store.empty_state()
        self.evidence = [
            item("हिंदी शीर्षक एक", "राजस्थान पत्रिका", 2),   # known outlet
            item("English headline two", "randomblog.xyz", 3),  # unknown outlet
        ]

    def build(self, **story_kw):
        return self.runner.build_lead(
            story(**story_kw), self.evidence, [], cluster_id="c1",
            beat="corruption", severity=6, rolled=True,
            words={"acb", "jda", "rishwat"})

    def test_timeline_step_is_dated_with_a_clock_time(self):
        lead = self.build(developments=[
            {"text": "एसीबी ने दोनों को हिरासत में लिया", "evidence_ids": [0]}])
        label = lead["developments"][0]["date_label"]
        self.assertRegex(label, r"\d{1,2}:\d{2} बजे")   # a real timestamp
        self.assertNotIn(label, ("जाँच के दौरान", "पृष्ठभूमि"))

    def test_a_step_without_a_timestamp_falls_back_to_an_ordinal(self):
        dated = item("बिना समय", "राजस्थान पत्रिका", 0)
        dated.published = None
        self.runner_evidence = [dated]
        lead = self.runner.build_lead(
            story(developments=[{"text": "पृष्ठभूमि की जानकारी दर्ज हुई",
                                 "evidence_ids": [0], "date_label": "पृष्ठभूमि"}]),
            [dated], [], cluster_id="c1", beat="corruption", severity=6,
            rolled=True)
        self.assertEqual(lead["developments"][0]["date_label"], "पृष्ठभूमि")

    def test_an_english_source_card_is_dropped(self):
        lead = self.build(sources=[
            {"index": 0, "title": "हिंदी शीर्षक एक", "summary": ""},
            {"index": 1, "title": "English Title Here", "summary": ""},
            {"index": 0, "title": "", "summary": ""}])
        titles = [c["title"] for c in lead["sources"]]
        self.assertEqual(titles, ["हिंदी शीर्षक एक"])

    def test_a_latin_outlet_is_omitted_but_the_card_survives(self):
        lead = self.build(sources=[
            {"index": 1, "title": "हिंदी शीर्षक, लैटिन आउटलेट", "summary": ""}])
        self.assertEqual(len(lead["sources"]), 1)
        self.assertEqual(lead["sources"][0]["outlet"], "")  # randomblog.xyz hidden

    def test_english_other_stories_are_dropped(self):
        self.build(other_stories=[
            {"index": 0, "title": "अन्य हिंदी खबर", "summary": ""},
            {"index": 1, "title": "Another English item", "summary": ""}])
        titles = [c["title"] for c in self.runner.state["other_stories"]]
        self.assertEqual(titles, ["अन्य हिंदी खबर"])

    def test_the_cluster_vocabulary_is_stored_for_continuation(self):
        lead = self.build()
        self.assertEqual(lead["words"], ["acb", "jda", "rishwat"])


class SelectionTest(unittest.TestCase):
    """Only *current* stories may lead; a concluded one yields to fresh news,
    and filler covers the gap when nothing is accountability-worthy. The editor
    is unavailable here (no keys), so choose uses its heuristic path."""

    def runner(self):
        r = pipeline.Runner()
        r.state = store.empty_state()
        return r

    def _stale_rally(self):
        return [
            item("जयपुर में करणी सेना रैली पर पुलिस का लाठीचार्ज और जलधारा",
                 "पत्रिका", 20, url="https://ex/r1"),
            item("करणी सेना प्रदर्शन में पुलिस का लाठीचार्ज, बैरिकेड तोड़े गए",
                 "भास्कर", 20, url="https://ex/r2"),
        ]

    def _fresh_corruption(self):
        return [
            item("नगर निगम के ठेके में भ्रष्टाचार, रिश्वत के आरोप, जांच की मांग",
                 "पत्रिका", 1, url="https://ex/c1"),
            item("नगर निगम ठेका भ्रष्टाचार: रिश्वत मांगने का आरोप, अनियमितता उजागर",
                 "भास्कर", 1, url="https://ex/c2"),
        ]

    def test_a_stale_story_yields_to_a_fresh_accountability_story(self):
        r = self.runner()
        rally, corr = self._stale_rally(), self._fresh_corruption()
        chosen = r.choose(rally + corr, new_keys={i.key for i in corr})
        self.assertIsNotNone(chosen)
        lead, _others, _beat, _sev, _why, general = chosen
        self.assertFalse(general, "a fresh accountability story should lead")
        self.assertTrue(any(w in lead.lead.title
                            for w in ("भ्रष्टाचार", "रिश्वत", "घोटाला")),
                        lead.lead.title)
        self.assertNotIn("लाठीचार्ज", lead.lead.title)   # not the concluded rally

    def test_nothing_current_returns_none(self):
        r = self.runner()
        # All 20h old and none new this run -> nothing is being reported.
        self.assertIsNone(r.choose(self._stale_rally(), new_keys=set()))

    def test_filler_leads_when_no_accountability_story_is_current(self):
        r = self.runner()
        filler = [
            item("जयपुर में आज हल्की बारिश, मौसम सुहावना बना", "पत्रिका", 1,
                 url="https://ex/w1"),
            item("राजस्थान क्रिकेट टीम ने रोमांचक मुकाबला जीता", "भास्कर", 1,
                 url="https://ex/w2"),
        ]
        chosen = r.choose(filler, new_keys={i.key for i in filler})
        self.assertIsNotNone(chosen)
        lead, _others, beat, _sev, _why, general = chosen
        self.assertTrue(general)
        self.assertEqual(beat, "breaking")

    def test_undated_but_new_items_are_current(self):
        r = self.runner()
        corr = [item("नगर निगम ठेके में भ्रष्टाचार के आरोप, जांच की मांग उठी",
                     "पत्रिका", None, url="https://ex/u1")]   # undated
        chosen = r.choose(corr, new_keys={i.key for i in corr})
        self.assertIsNotNone(chosen)          # undated-but-new counts as current


class PublishGuardTest(unittest.TestCase):
    def test_publish_refuses_a_page_with_latin_in_a_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = pipeline.Runner(out_root=tmp)
            runner.state = support.sample_state()
            runner.state["other_stories"][0]["title"] = "English Title Here"
            with self.assertRaises(RuntimeError):
                runner.publish(regenerate_og=False)
            # Nothing was written — the previous page is never replaced by one
            # that leaks English.
            self.assertFalse((Path(tmp) / "breaking" / "index.html").exists())


if __name__ == "__main__":
    unittest.main()
