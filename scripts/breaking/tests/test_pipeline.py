"""build_lead: timeline timestamps, the Hindi card drop-gate, Latin-outlet
omission, and the publish-time Hindi guard."""

from __future__ import annotations

import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from breaking import feeds, pipeline, store
from breaking.util import now_utc

from . import support


def item(title: str, outlet: str, hours_ago: float,
         url: str = "https://example.com/a") -> feeds.Item:
    return feeds.Item(title=title, url=url, summary="सारांश", outlet=outlet,
                      published=now_utc() - timedelta(hours=hours_ago),
                      feed_id="t", key=title)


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
