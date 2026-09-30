"""trendingnewscheck: is a story being reported right now, and the trending verdict."""

from __future__ import annotations

import unittest
from datetime import timedelta

from breaking import cluster as clustering, config, feeds, trendingnewscheck as tnc
from breaking.newsrepetitioncheck import Repetition
from breaking.util import keywords, now_utc


def item(title, outlet, hours_ago, key=None):
    published = None if hours_ago is None else now_utc() - timedelta(hours=hours_ago)
    return feeds.Item(title=title, url=f"https://ex/{key or title[:8]}", outlet=outlet,
                      published=published, key=key or title, words=keywords(title))


def cluster(*items):
    return clustering.Cluster(items=list(items))


class TrendTest(unittest.TestCase):
    def test_several_outlets_picking_it_up_now_is_trending(self):
        c = cluster(item("जेडीए रिश्वत मामला एक", "पत्रिका", 0.5),
                    item("जेडीए रिश्वत मामला दो", "भास्कर", 1),
                    item("जेडीए रिश्वत मामला तीन", "अमर उजाला", 2))
        t = tnc.trend(c)
        self.assertTrue(t.trending)
        self.assertEqual(t.outlets_window, 3)
        self.assertEqual(t.momentum, "rising")

    def test_one_old_report_is_not_trending(self):
        t = tnc.trend(cluster(item("पुराना मामला", "पत्रिका", 20)))
        self.assertFalse(t.trending)
        self.assertEqual(t.momentum, "quiet")
        self.assertEqual(t.reports_window, 0)

    def test_a_story_reported_hard_earlier_and_quiet_now_is_fading(self):
        c = cluster(item("मामला एक", "पत्रिका", 4), item("मामला दो", "भास्कर", 5),
                    item("मामला तीन", "जागरण", 5.5))
        t = tnc.trend(c)
        self.assertEqual(t.momentum, "fading")
        self.assertFalse(t.trending, "busy six hours ago, silent for the last three")

    def test_an_undated_item_first_seen_this_run_counts_as_new(self):
        c = cluster(item("अनडेटेड खबर", "पत्रिका", None, key="u1"),
                    item("अनडेटेड खबर दो", "भास्कर", None, key="u2"))
        self.assertEqual(tnc.trend(c).reports_window, 0)
        self.assertTrue(tnc.trend(c, new_keys={"u1", "u2"}).trending)

    def test_both_languages_is_reported(self):
        c = cluster(item("जेडीए रिश्वत", "पत्रिका", 1),
                    item("JDA bribery case", "Times of India", 1))
        self.assertTrue(tnc.trend(c).both_languages)

    def test_label_is_compact(self):
        label = tnc.trend(cluster(item("मामला", "पत्रिका", 1))).label()
        self.assertIn("trending=", label)
        self.assertIn(f"/{config.TREND_WINDOW_HOURS}h", label)


def repetition(repeating, reason="r", facts=()):
    return Repetition(new_reports=1, new_facts=list(facts), repeating=repeating,
                      reason=reason)


class DecideTest(unittest.TestCase):
    """The trending verdict on the running story: AI judgement plus tools."""

    trending = tnc.Trend(3, 4, 3, "rising", False, 0.5, True)
    quiet = tnc.Trend(0, 0, 0, "quiet", False, 30.0, False)

    def test_no_ai_answer_falls_back_to_the_code_check(self):
        verdict, why = tnc.decide(self.quiet, repetition(True), None, 10)
        self.assertFalse(verdict)
        self.assertIn("code check", why)

    def test_agreement_is_the_answer(self):
        self.assertTrue(tnc.decide(self.trending, repetition(False), True, 10)[0])
        self.assertFalse(tnc.decide(self.quiet, repetition(True), False, 10)[0])

    def test_a_stale_continuation_is_vetoed_after_a_day(self):
        """The 30 Sep 00:23 case: 'continues the current lead' at 48 hours, with
        nothing new reported. That is what kept one story up for 61 hours."""
        verdict, why = tnc.decide(self.quiet, repetition(True), True, 48)
        self.assertFalse(verdict)
        self.assertIn("veto", why)

    def test_a_young_story_keeps_the_ai_verdict(self):
        verdict, _ = tnc.decide(self.quiet, repetition(True), True, 10)
        self.assertTrue(verdict)

    def test_ai_no_stands_even_when_code_sees_activity(self):
        verdict, why = tnc.decide(self.trending, repetition(False), False, 5)
        self.assertFalse(verdict)
        self.assertIn("AI stands", why)

    def test_a_new_development_is_trending_whatever_the_outlet_count(self):
        verdict, _ = tnc.decide(self.quiet, repetition(False, facts=["सस्पेंड"]),
                                None, 40)
        self.assertTrue(verdict)

    def test_english_only_new_reports_fall_back_to_activity(self):
        self.assertTrue(tnc.decide(self.trending, repetition(None), None, 5)[0])
        self.assertFalse(tnc.decide(self.quiet, repetition(None), None, 5)[0])

    def test_no_running_story(self):
        self.assertIsNone(tnc.decide(None, None, None, None)[0])
        self.assertTrue(tnc.decide(None, None, True, None)[0])


if __name__ == "__main__":
    unittest.main()
