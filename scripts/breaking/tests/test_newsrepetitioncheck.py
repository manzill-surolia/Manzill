"""newsrepetitioncheck: does new reporting add anything the page has not published?"""

from __future__ import annotations

import unittest
from datetime import timedelta

from breaking import cluster as clustering, feeds, newsrepetitioncheck as nrc, score, store
from breaking.util import iso, keywords, now_utc

from . import support


def item(title, outlet, hours_ago, summary=""):
    return feeds.Item(title=title, url=f"https://ex/{title[:10]}", outlet=outlet,
                      summary=summary,
                      published=now_utc() - timedelta(hours=hours_ago),
                      key=title, words=keywords(f"{title} {summary}"))


# The running story, as the page published it on 29 Sep.
CONSTABLES = "जयपुर में दो पुलिस कांस्टेबलों पर महिला से छेड़छाड़ के आरोप थाने के लॉकअप में बंद"


def lead_on(headline: str, *, published_hours_ago: float, developments=()):
    state = support.sample_state()
    lead = state["lead"]
    lead["headline"] = headline
    lead["analysis"] = headline + " पुलिस ने दोनों को लॉकअप में बंद किया।"
    lead["key_facts"] = [{"text": headline, "evidence_ids": [0]}]
    lead["developments"] = [{"text": t, "at": iso(now_utc())} for t in developments]
    lead["words"] = sorted(keywords(headline))
    lead["newest_evidence_at"] = iso(now_utc() - timedelta(hours=published_hours_ago))
    return lead


class ForLeadTest(unittest.TestCase):
    def test_no_new_reports_is_repetition(self):
        lead = lead_on(CONSTABLES, published_hours_ago=1)
        old = clustering.Cluster(items=[item(CONSTABLES, "पत्रिका", 3)])
        rep = nrc.for_lead(lead, [old])
        self.assertTrue(rep.repeating)
        self.assertEqual(rep.new_reports, 0)

    def test_a_suspension_is_a_development(self):
        """The 30 Sep 06:39 report the page lost: the constables suspended."""
        lead = lead_on(CONSTABLES, published_hours_ago=8)
        new = clustering.Cluster(items=[item(
            "जयपुर में महिला से छेड़छाड़ करने वाले दोनों पुलिस कांस्टेबल सस्पेंड, "
            "थाने के लॉकअप में बंद", "भास्कर", 1)])
        rep = nrc.for_lead(lead, [new])
        self.assertFalse(rep.repeating, rep.reason)
        self.assertIn("सस्पेंड", rep.new_facts)

    def test_another_outlet_retelling_the_same_facts_is_repetition(self):
        lead = lead_on(CONSTABLES, published_hours_ago=8)
        retold = clustering.Cluster(items=[item(
            "जयपुर: दो पुलिस कांस्टेबलों पर महिला से छेड़छाड़ का आरोप, लॉकअप में बंद",
            "जागरण", 1)])
        rep = nrc.for_lead(lead, [retold])
        self.assertTrue(rep.repeating, rep.reason)
        self.assertEqual(rep.new_facts, [])

    def test_english_only_new_reports_cannot_be_compared(self):
        lead = lead_on(CONSTABLES, published_hours_ago=8)
        lead["words"] = sorted(set(lead["words"]) | {"constables", "jaipur", "woman",
                                                     "harassment", "lockup"})
        english = clustering.Cluster(items=[item(
            "Jaipur constables harassment woman lockup case", "Times of India", 1)])
        english.items[0].words = {"constables", "jaipur", "woman", "harassment",
                                  "lockup"}
        rep = nrc.for_lead(lead, [english])
        self.assertIsNone(rep.repeating)

    def test_the_orchestrators_identification_is_used_when_words_miss(self):
        """The suspension report shares two words with the lead as the page
        wrote it, so word overlap cannot tell it is the same story — but the
        orchestrator can, and its identification must be what is checked."""
        lead = lead_on(CONSTABLES, published_hours_ago=8)
        report = clustering.Cluster(items=[item(
            "सचिवालय कर्मचारी से अभद्रता, महिला से छेड़छाड़ करने वाले दोनों "
            "कॉन्स्टेबल सस्पेंड", "भास्कर", 1)])
        self.assertTrue(nrc.for_lead(lead, [report]).repeating)   # words miss it
        rep = nrc.for_lead(lead, [report], running=report)
        self.assertFalse(rep.repeating)
        self.assertIn("सस्पेंड", rep.new_facts)

    def test_no_lead_means_no_check(self):
        self.assertIsNone(nrc.for_lead(None, []))


class RecentlyLedTest(unittest.TestCase):
    SI = "नाहरगढ़ थाने के उप निरीक्षक को रिश्वत लेते एसीबी ने रंगे हाथ गिरफ्तार किया"

    def state_with_retired(self, days_ago: float):
        state = support.sample_state()
        state["story_log"] = [{
            "id": "retired01", "headline": self.SI,
            "led_from": iso(now_utc() - timedelta(days=days_ago + 1)),
            "led_to": iso(now_utc() - timedelta(days=days_ago)),
            "words": sorted(keywords(self.SI)),
        }]
        return state

    def candidate(self):
        return clustering.Cluster(items=[item(
            "एसीबी ने नाहरगढ़ थाने के उप निरीक्षक को रिश्वत लेते रंगे हाथ गिरफ्तार किया",
            "पत्रिका", 2)])

    def test_a_story_retired_yesterday_is_flagged(self):
        state = self.state_with_retired(1)
        seen = nrc.recently_led(self.candidate(), state, lead=state["lead"])
        self.assertIsNotNone(seen)
        self.assertRegex(seen["date"], r"^\d{1,2} \S+$")     # "29 सितंबर"
        self.assertIn("नाहरगढ़", seen["headline"])

    def test_a_story_retired_long_ago_is_not(self):
        state = self.state_with_retired(5)
        self.assertIsNone(nrc.recently_led(self.candidate(), state, lead=state["lead"]))

    def test_the_running_story_is_never_already_led(self):
        state = self.state_with_retired(1)
        state["lead"]["words"] = sorted(keywords(self.SI))
        self.assertIsNone(nrc.recently_led(self.candidate(), state, lead=state["lead"]))


class RunningClusterMovedTest(unittest.TestCase):
    def test_the_pipeline_uses_the_moved_rule(self):
        from breaking import pipeline
        self.assertTrue(hasattr(pipeline.Runner, "running_cluster"))
        lead = lead_on(CONSTABLES, published_hours_ago=8)
        fresh = [item(CONSTABLES, "भास्कर", 1)]
        self.assertIsNotNone(nrc.running_cluster(fresh, lead))
        lead["newest_evidence_at"] = iso(now_utc())
        self.assertIsNone(nrc.running_cluster(fresh, lead))


class SharedVocabularyTest(unittest.TestCase):
    def test_development_terms_reuse_the_scorer_and_action_markers(self):
        terms = nrc.development_terms("एसीबी ने अधिकारी को निलंबित किया, एफआईआर दर्ज")
        self.assertIn("निलंबित", terms)          # score._BY_BEAT
        self.assertIn("एफआईआर", terms)          # config.ACTION_MARKERS
        self.assertTrue(score.matched_terms("रिश्वत का मामला") >= {"रिश्वत"})


class FindLoggedTest(unittest.TestCase):
    def test_find_logged_matches_by_id_and_by_words(self):
        state = support.sample_state()
        words = sorted(keywords(RecentlyLedTest.SI))
        state["story_log"] = [{"id": "x1", "headline": "h", "words": words,
                               "led_to": iso(now_utc())}]
        self.assertIsNotNone(store.find_logged(state, new_id="x1"))
        self.assertIsNotNone(store.find_logged(state, new_words=set(words)))
        self.assertIsNone(store.find_logged(state, new_id="nope", new_words={"a"}))

    def test_recent_entries_keep_their_words_after_pruning(self):
        state = support.sample_state()
        state["story_log"] = [
            {"id": f"s{n}", "headline": "h", "words": ["क", "ख"],
             "developments": [{"key": "d"}],
             "led_to": iso(now_utc() - timedelta(hours=n))} for n in range(6)]
        state["story_log"].append({"id": "old", "headline": "h", "words": ["क"],
                                   "led_to": iso(now_utc() - timedelta(days=10))})
        store.prune_story_log(state)
        log = state["story_log"]
        self.assertTrue(all("words" in e for e in log[:6]))
        self.assertNotIn("developments", log[5])     # payload still pruned
        self.assertNotIn("words", log[6])            # outside the window


if __name__ == "__main__":
    unittest.main()
