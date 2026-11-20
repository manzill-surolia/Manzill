"""Timeline accumulation, dedup, downsampling and rollover."""

from __future__ import annotations

import unittest
from datetime import timedelta

from breaking import cluster, config, feeds, store
from breaking.util import iso, now_utc, parse_iso

from . import support


def dev(key: str, text: str, hours_ago: float, label: str = "जाँच के दौरान",
        source: str = "") -> dict:
    return {"key": key, "date_label": label, "text": text, "source_hi": source,
            "at": iso(now_utc() - timedelta(hours=hours_ago))}


class TimelineTest(unittest.TestCase):
    def test_developments_accumulate_across_runs(self):
        first = store.merge_developments([], [dev("a", "पहला अपडेट", 3)])
        second = store.merge_developments(first, [dev("b", "दूसरा अपडेट", 1)])
        self.assertEqual([d["key"] for d in second], ["b", "a"])

    def test_duplicates_do_not_stack(self):
        stored = store.merge_developments([], [dev("a", "पहला अपडेट", 3)])
        again = store.merge_developments(stored, [dev("a", "पहला अपडेट", 3)])
        self.assertEqual(len(again), 1)

    def test_a_settled_step_never_re_dates_itself(self):
        """Re-dating every hour would churn the page and lie about when
        something happened."""
        original = dev("a", "पहला अपडेट", 6, label="पृष्ठभूमि")
        stored = store.merge_developments([], [original])
        later = dict(original, at=iso(now_utc()), date_label="ताज़ा स्थिति")
        merged = store.merge_developments(stored, [later])
        self.assertEqual(merged[0]["at"], original["at"])
        self.assertEqual(merged[0]["date_label"], "पृष्ठभूमि")

    def test_a_missing_source_is_filled_in_later(self):
        stored = store.merge_developments([], [dev("a", "अपडेट", 3, source="")])
        merged = store.merge_developments(
            stored, [dev("a", "अपडेट", 3, source="पत्रिका")])
        self.assertEqual(merged[0]["source_hi"], "पत्रिका")

    def test_newest_first(self):
        points = store.merge_developments([], [dev("a", "पुराना", 10),
                                               dev("b", "नया", 1),
                                               dev("c", "बीच का", 5)])
        self.assertEqual([p["key"] for p in points], ["b", "c", "a"])

    def test_the_timeline_is_capped_but_keeps_its_origin(self):
        fresh = [dev(f"k{i}", f"अपडेट {i}", i) for i in range(40)]
        points = store.merge_developments([], fresh)
        self.assertLessEqual(len(points), config.TIMELINE_MAX)
        # Plain truncation would keep only the newest and throw away where the
        # story started, which is what a late arrival most needs.
        ages = [(now_utc() - parse_iso(p["at"])).total_seconds() / 3600
                for p in points]
        self.assertGreater(max(ages), config.TIMELINE_RECENT + 4)

    def test_points_far_older_than_the_story_are_dropped(self):
        points = store.merge_developments(
            [], [dev("new", "आज का अपडेट", 1),
                 dev("ancient", "बहुत पुरानी बात", 24 * (config.ARC_SPAN_DAYS + 5))])
        self.assertEqual([p["key"] for p in points], ["new"])

    def test_repeated_labels_never_cost_us_a_development(self):
        """Sourced content outranks label variety: five steps that all say
        'जाँच के दौरान' are five steps, not two."""
        fresh = [dev(f"k{i}", f"अपडेट {i}", i + 1, label="जाँच के दौरान")
                 for i in range(5)]
        points = store.merge_developments([], fresh)
        self.assertEqual(len(points), 5)

    def test_undated_points_sort_to_the_bottom(self):
        undated = {"key": "u", "date_label": "पृष्ठभूमि", "text": "पृष्ठभूमि",
                   "source_hi": "", "at": None}
        points = store.merge_developments([], [undated, dev("a", "नया", 1)])
        self.assertEqual(points[-1]["key"], "u")


class RolloverTest(unittest.TestCase):
    def setUp(self):
        self.now = now_utc()

    def lead(self, *, age: float, quiet: float, severity: int = 6) -> dict:
        return {"id": "current01", "severity": severity,
                "started_at": iso(self.now - timedelta(hours=age)),
                "newest_evidence_at": iso(self.now - timedelta(hours=quiet))}

    def test_no_lead_always_rolls(self):
        rolled, _ = store.should_rollover(None, "new", 5, now=self.now)
        self.assertTrue(rolled)

    def test_the_same_story_never_rolls(self):
        rolled, why = store.should_rollover(
            self.lead(age=10, quiet=9), "current01", 9, now=self.now)
        self.assertFalse(rolled)
        self.assertEqual(why, "same story")

    def test_a_fresh_story_holds_the_page(self):
        """The failure this exists to prevent: a model re-picking the same
        story hour after hour with no new reporting behind it."""
        rolled, why = store.should_rollover(
            self.lead(age=2, quiet=1), "other01", 6, now=self.now)
        self.assertFalse(rolled, why)

    def test_a_materially_worse_story_takes_over_immediately(self):
        rolled, why = store.should_rollover(
            self.lead(age=1, quiet=0.5, severity=5), "other01", 9, now=self.now)
        self.assertTrue(rolled)
        self.assertIn("severity", why)

    def test_a_story_that_stopped_developing_is_replaced(self):
        rolled, why = store.should_rollover(
            self.lead(age=5, quiet=config.LEAD_STALE_HOURS + 1), "other01", 5,
            now=self.now)
        self.assertTrue(rolled)
        self.assertIn("no new reporting", why)

    def test_nothing_leads_past_the_hard_ceiling(self):
        rolled, why = store.should_rollover(
            self.lead(age=config.LEAD_HARD_HOURS + 1, quiet=0.2, severity=10),
            "other01", 4, now=self.now)
        self.assertTrue(rolled)

    def test_a_long_running_lead_yields_after_the_soft_limit(self):
        rolled, _ = store.should_rollover(
            self.lead(age=config.LEAD_MAX_HOURS + 0.5, quiet=0.5), "other01", 6,
            now=self.now)
        self.assertTrue(rolled)

    def test_retiring_a_lead_records_it_in_the_story_log(self):
        state = support.sample_state()
        store.retire_lead(state, self.now)
        self.assertEqual(len(state["story_log"]), 1)
        self.assertEqual(state["story_log"][0]["id"], "seedstory01")
        self.assertTrue(state["story_log"][0]["led_to"])


class ContinuationTest(unittest.TestCase):
    """The same news the next day keeps leading and keeps its timeline."""

    def setUp(self):
        self.now = now_utc()
        self.vocab = {"acb", "jda", "rishwat", "naksha", "adhikari", "giraftaar"}

    def lead(self, *, age: float, quiet: float, words=None) -> dict:
        return {"id": "current01", "severity": 6,
                "started_at": iso(self.now - timedelta(hours=age)),
                "newest_evidence_at": iso(self.now - timedelta(hours=quiet)),
                "words": sorted(words if words is not None else self.vocab)}

    def test_a_high_word_overlap_is_a_continuation(self):
        self.assertTrue(store.is_continuation(
            self.lead(age=30, quiet=2), self.vocab - {"giraftaar"}))

    def test_an_unrelated_vocabulary_is_not_a_continuation(self):
        self.assertFalse(store.is_continuation(
            self.lead(age=1, quiet=1), {"jalbharav", "nala", "sadak"}))

    def test_containment_catches_a_much_wordier_day(self):
        # Low Jaccard (the new set is far larger) but the whole lead vocabulary
        # recurs — still the same story.
        big = self.vocab | {f"extra{i}" for i in range(40)}
        self.assertLess(len(self.vocab & big) / len(self.vocab | big),
                        config.CONTINUATION_SIM)
        self.assertTrue(store.is_continuation(self.lead(age=1, quiet=1), big))

    def test_a_continuing_story_holds_the_page_past_the_age_ceiling(self):
        """The failure the owner reported: the same story the next day resetting
        to a fresh one-day timeline instead of continuing to develop."""
        rolled, why = store.should_rollover(
            self.lead(age=config.LEAD_HARD_HOURS + 6, quiet=2),
            "a_drifted_hash", 6, now=self.now, new_words=self.vocab)
        self.assertFalse(rolled, why)
        self.assertIn("continuation", why)

    def test_a_genuinely_different_story_still_rolls_by_age(self):
        rolled, _ = store.should_rollover(
            self.lead(age=config.LEAD_HARD_HOURS + 1, quiet=0.2),
            "other01", 5, now=self.now, new_words={"zoo", "tiger", "forest"})
        self.assertTrue(rolled)

    def test_a_much_worse_different_story_still_takes_over(self):
        rolled, why = store.should_rollover(
            self.lead(age=1, quiet=0.5), "other01", 9, now=self.now,
            new_words={"zoo", "tiger", "forest"})
        self.assertTrue(rolled)
        self.assertIn("severity", why)

    def test_the_existing_signature_without_words_is_unchanged(self):
        # No vocabulary supplied -> never a continuation, old behaviour holds.
        rolled, _ = store.should_rollover(
            self.lead(age=config.LEAD_HARD_HOURS + 1, quiet=0.2), "other01", 4,
            now=self.now)
        self.assertTrue(rolled)


class CrossScriptContinuationTest(unittest.TestCase):
    """The failure this page actually shipped on 5 अगस्त 2026.

    A story led all day off Hindi outlets; then an English report on the SAME
    incident won the cluster. The two vocabularies shared not one token, the
    rollover check called it a different story, and thirteen accumulated
    घटनाक्रम were thrown away. Both vocabularies below are the real ones, taken
    from state.json before and after that run.
    """

    HINDI = ["करणी", "सेना", "पुलिस", "जलधारा", "लाठीचार्ज", "देवराज",
             "प्रदर्शनकारियों", "यूजीसी", "कैनन", "वॉटर", "मौत", "आयुक्तालय"]
    ENGLISH = ["bandh", "cannon", "claims", "death", "karni", "led", "police",
               "protester", "sena", "strike", "threatens", "water"]

    def setUp(self):
        self.now = now_utc()

    def lead(self, words, *, age: float = 1, quiet: float = 1) -> dict:
        return {"id": "current01", "severity": 6,
                "started_at": iso(self.now - timedelta(hours=age)),
                "newest_evidence_at": iso(self.now - timedelta(hours=quiet)),
                "words": sorted(words)}

    def test_the_same_story_in_the_other_script_is_a_continuation(self):
        self.assertFalse(set(self.HINDI) & set(self.ENGLISH),
                         "the two vocabularies must share no raw word")
        self.assertTrue(store.is_continuation(self.lead(self.HINDI), self.ENGLISH))
        # ...and symmetrically, an English-led story continuing into Hindi.
        self.assertTrue(store.is_continuation(self.lead(self.ENGLISH), self.HINDI))

    def test_the_timeline_survives_the_language_switch(self):
        rolled, why = store.should_rollover(
            self.lead(self.HINDI, age=config.LEAD_HARD_HOURS + 2), "drifted_id", 6,
            now=self.now, new_words=self.ENGLISH)
        self.assertFalse(rolled, why)
        self.assertIn("continuation", why)

    def test_an_unrelated_english_story_still_rolls(self):
        rolled, _ = store.should_rollover(
            self.lead(self.HINDI, age=config.LEAD_HARD_HOURS + 2), "other01", 6,
            now=self.now,
            new_words=["cricket", "trophy", "stadium", "innings", "bowler"])
        self.assertTrue(rolled)

    def test_an_unrelated_hindi_story_still_rolls(self):
        rolled, _ = store.should_rollover(
            self.lead(self.ENGLISH, age=config.LEAD_HARD_HOURS + 2), "other01", 6,
            now=self.now,
            new_words=["जलभराव", "नाला", "सड़क", "बारिश", "निगम"])
        self.assertTrue(rolled)

    def test_two_same_script_vocabularies_are_judged_as_before(self):
        # The cross-script channel must never soften a same-script comparison:
        # these two share three folded skeletons but are different stories.
        lead = self.lead(["patwari", "rishwat", "tehsil", "girdawari", "acb"])
        self.assertFalse(store.is_continuation(
            lead, ["patwaari", "rishvat", "tehseel", "kisan", "muavza"]))


class DeclaredContinuationTest(unittest.TestCase):
    """The editor's own answer to 'is this the story we are already on?'."""

    def setUp(self):
        self.now = now_utc()

    def lead(self, **overrides) -> dict:
        base = {"id": "current01", "severity": 6,
                "started_at": iso(self.now - timedelta(hours=config.LEAD_HARD_HOURS + 3)),
                "newest_evidence_at": iso(self.now - timedelta(hours=1)),
                "words": ["acb", "jda", "rishwat"]}
        base.update(overrides)
        return base

    def test_a_declared_continuation_holds_the_page(self):
        # The case the editor's answer exists for: the story crossed into Hindi
        # reporting, and one shared skeleton (rishwat / रिश्वत) is below what
        # is_continuation needs to see it on its own.
        new_words = ["रिश्वत", "तहसीलदार", "किसान"]
        self.assertFalse(store.is_continuation(self.lead(), new_words))
        rolled, why = store.should_rollover(
            self.lead(), "drifted_id", 6, now=self.now,
            new_words=new_words, declared_continuation=True)
        self.assertFalse(rolled, why)
        self.assertIn("editor", why)

    def test_a_declared_continuation_with_one_shared_word_holds(self):
        rolled, why = store.should_rollover(
            self.lead(), "drifted_id", 6, now=self.now,
            new_words=["jda", "bulldozer", "shops"], declared_continuation=True)
        self.assertFalse(rolled, why)

    # The real 16 Nov case: the editor called a Rajasthan High Court stay on a
    # Sunny Deol film a continuation of the Dholpur panchayat-violence story,
    # and the film was published under the shooting's timeline.
    DHOLPUR = ["अधिक", "आधा", "आरोपी", "खूनी", "गांव", "गिरफ्तार", "गोलीबारी",
               "घटना", "घायल", "चुनाव", "तनाव", "दर्जन", "दौरान", "धौलपुर",
               "पंचायत", "पक्षों", "पहले", "पुलिस", "प्रचार", "प्रत्याशियों",
               "फायरिंग", "मध्य", "मौत", "युवक", "संघर्ष", "समर्थकों", "सरपंच",
               "हिरासत"]
    FILM = ["आदेश", "जारी", "दिनों", "देओल", "निर्माता", "नोटिस", "प्रदर्शन",
            "फिल्म", "मांगा", "रोक", "लगाई", "लेकर", "सनी", "सूर्या", "हाईकोर्ट"]

    def test_a_declared_continuation_sharing_no_word_is_not_believed(self):
        lead = self.lead(words=self.DHOLPUR)
        self.assertFalse(store.continuation_plausible(lead, self.FILM))
        self.assertFalse(store.is_same_story(lead, "film01", self.FILM,
                                             declared_continuation=True))
        rolled, why = store.should_rollover(
            lead, "film01", 6, now=self.now, new_words=self.FILM,
            declared_continuation=True)
        self.assertNotIn("editor", why)
        self.assertTrue(rolled, why)        # the lead is past LEAD_HARD_HOURS

    def test_a_disbelieved_continuation_still_faces_the_normal_rules(self):
        # Not believing the editor does not hand the page over: a young lead
        # holds against a different story of the same severity.
        lead = self.lead(words=self.DHOLPUR,
                         started_at=iso(self.now - timedelta(hours=2)))
        rolled, why = store.should_rollover(
            lead, "film01", 6, now=self.now, new_words=self.FILM,
            declared_continuation=True)
        self.assertFalse(rolled, why)
        self.assertIn("held", why)

    def test_with_no_vocabulary_to_compare_the_editor_stands(self):
        self.assertTrue(store.continuation_plausible(self.lead(words=[]),
                                                     self.FILM))
        self.assertTrue(store.continuation_plausible(self.lead(), []))

    def test_a_declared_continuation_does_not_make_filler_sticky(self):
        # Filler yields to an accountability story no matter what the editor said
        # about continuity — that ordering is the whole point of the filler rule.
        rolled, why = store.should_rollover(
            self.lead(general=True), "other01", 7, now=self.now,
            new_general=False, declared_continuation=True)
        self.assertTrue(rolled, why)

    def test_declining_to_declare_leaves_the_old_behaviour(self):
        for declared in (None, False):
            with self.subTest(declared=declared):
                rolled, _ = store.should_rollover(
                    self.lead(), "other01", 6, now=self.now,
                    new_words=["something", "else"],
                    declared_continuation=declared)
                self.assertTrue(rolled)


class RecoveryTest(unittest.TestCase):
    """A rollover is a judgement made on one hour's feeds, and it is sometimes
    wrong. When the page comes back to a story it retired, the arc comes back."""

    def setUp(self):
        self.now = now_utc()
        self.state = support.sample_state()
        self.state["lead"]["id"] = "story01"
        self.state["lead"]["words"] = ["करणी", "सेना", "पुलिस", "जलधारा", "देवराज"]
        self.state["lead"]["developments"] = [
            dev(f"k{i}", f"अपडेट {i}", i + 1) for i in range(9)]

    def retire(self):
        store.retire_lead(self.state, self.now)

    def test_a_retired_arc_is_kept_on_the_story_log(self):
        self.retire()
        self.assertEqual(len(self.state["story_log"][0]["developments"]), 9)

    def test_the_same_story_coming_back_gets_its_timeline_back(self):
        self.retire()
        recovered = store.recover_developments(
            self.state, new_id="story01", new_words=["unrelated"], now=self.now)
        self.assertEqual(len(recovered), 9)

    def test_the_english_twin_gets_the_timeline_back_too(self):
        self.retire()
        recovered = store.recover_developments(
            self.state, new_id="a_drifted_hash",
            new_words=["karni", "sena", "police", "jaldhara", "devraj"],
            now=self.now)
        self.assertEqual(len(recovered), 9)

    def test_a_genuinely_new_story_recovers_nothing(self):
        self.retire()
        self.assertEqual(store.recover_developments(
            self.state, new_id="brand_new",
            new_words=["cricket", "trophy", "stadium"], now=self.now), [])

    def test_a_recovered_arc_is_a_copy(self):
        self.retire()
        recovered = store.recover_developments(
            self.state, new_id="story01", now=self.now)
        recovered[0]["text"] = "छेड़छाड़"
        self.assertNotEqual(self.state["story_log"][0]["developments"][0]["text"],
                            "छेड़छाड़")

    def test_an_arc_older_than_the_story_window_is_not_recovered(self):
        self.retire()
        self.state["story_log"][0]["led_to"] = iso(
            self.now - timedelta(days=config.ARC_SPAN_DAYS + 1))
        self.assertEqual(store.recover_developments(
            self.state, new_id="story01", now=self.now), [])

    def test_the_log_only_carries_the_newest_few_arcs(self):
        """state.json is committed every hour — a 30-day headline log is nearly
        free, fourteen timeline steps per entry is not."""
        for index in range(config.RECOVERABLE_ARCS + 3):
            self.state["lead"]["id"] = f"story{index}"
            self.retire()
        carrying = [e for e in self.state["story_log"] if e.get("developments")]
        self.assertLessEqual(len(carrying), config.RECOVERABLE_ARCS)
        # The headlines themselves are all still there.
        self.assertEqual(len(self.state["story_log"]), config.RECOVERABLE_ARCS + 3)


class IsCurrentTest(unittest.TestCase):
    """A story may lead only while it is still being reported."""

    def one(self, hours, key):
        published = None if hours is None else now_utc() - timedelta(hours=hours)
        return cluster.Cluster(items=[feeds.Item(
            title="t", url=key, published=published, key=key)])

    def test_a_fresh_dated_story_is_current(self):
        self.assertTrue(self.one(2, "a").is_current(config.LEAD_FRESH_HOURS, set()))

    def test_a_stale_story_not_seen_this_run_is_not_current(self):
        self.assertFalse(self.one(30, "a").is_current(config.LEAD_FRESH_HOURS, set()))

    def test_an_undated_item_seen_this_run_is_current(self):
        self.assertTrue(self.one(None, "a").is_current(config.LEAD_FRESH_HOURS, {"a"}))

    def test_a_stale_item_reported_again_this_run_is_current(self):
        self.assertTrue(self.one(30, "a").is_current(config.LEAD_FRESH_HOURS, {"a"}))


class FillerRolloverTest(unittest.TestCase):
    """Filler is a placeholder between accountability events — never sticky."""

    def setUp(self):
        self.now = now_utc()

    def filler(self, words=("cricket", "match", "trophy")) -> dict:
        return {"id": "f1", "severity": 1, "general": True, "words": list(words),
                "started_at": iso(self.now - timedelta(hours=1)),
                "newest_evidence_at": iso(self.now - timedelta(hours=1))}

    def test_filler_yields_to_an_accountability_story(self):
        rolled, why = store.should_rollover(
            self.filler(), "acc1", 7, now=self.now,
            new_words={"भ्रष्टाचार", "रिश्वत", "जांच"}, new_general=False)
        self.assertTrue(rolled)
        self.assertIn("accountability", why)

    def test_the_same_filler_keeps_building(self):
        rolled, why = store.should_rollover(
            self.filler(), "f1", 1, now=self.now,
            new_words={"cricket", "match", "trophy"}, new_general=True)
        self.assertFalse(rolled)
        self.assertIn("continues", why)

    def test_a_different_filler_rolls(self):
        rolled, _ = store.should_rollover(
            self.filler(), "f2", 1, now=self.now,
            new_words={"weather", "rain", "monsoon"}, new_general=True)
        self.assertTrue(rolled)


class QuietHourTest(unittest.TestCase):
    def test_a_filler_lead_is_never_quiet(self):
        state = support.sample_state(hours_ago=0.5)
        state["lead"]["general"] = True
        items = support.load_items()
        state["feed_hash"] = store.feed_hash(items)
        state["render_version"] = config.RENDER_VERSION
        quiet, why = store.is_quiet(state, items)
        self.assertFalse(quiet)
        self.assertIn("filler", why)

    def test_an_unchanged_corpus_short_circuits_the_run(self):
        state = support.sample_state(hours_ago=0.5)
        items = support.load_items()
        state["feed_hash"] = store.feed_hash(items)
        quiet, why = store.is_quiet(state, items)
        self.assertTrue(quiet, why)

    def test_changed_feeds_wake_the_run_up(self):
        state = support.sample_state(hours_ago=0.5)
        state["feed_hash"] = "something-else"
        quiet, why = store.is_quiet(state, support.load_items())
        self.assertFalse(quiet)
        self.assertIn("feeds changed", why)

    def test_a_stale_page_is_regenerated_even_with_no_new_items(self):
        state = support.sample_state(hours_ago=config.MAX_STALE_HOURS + 1)
        items = support.load_items()
        state["feed_hash"] = store.feed_hash(items)
        quiet, why = store.is_quiet(state, items)
        self.assertFalse(quiet)
        self.assertIn("old", why)

    def test_a_template_change_forces_a_re_render(self):
        state = support.sample_state(hours_ago=0.5)
        items = support.load_items()
        state["feed_hash"] = store.feed_hash(items)
        state["render_version"] = "0"
        quiet, why = store.is_quiet(state, items)
        self.assertFalse(quiet)
        self.assertIn("render version", why)


class PruneTest(unittest.TestCase):
    def test_old_seen_urls_are_forgotten(self):
        now = now_utc()
        state = store.empty_state()
        state["seen"] = {
            "fresh": iso(now - timedelta(days=1)),
            "stale": iso(now - timedelta(days=config.SEEN_RETENTION_DAYS + 2)),
        }
        store.prune_seen(state, now)
        self.assertEqual(list(state["seen"]), ["fresh"])

    def test_mark_seen_counts_only_new_items(self):
        state = store.empty_state()
        items = support.load_items()
        self.assertEqual(store.mark_seen(state, items), len(items))
        self.assertEqual(store.mark_seen(state, items), 0)

    def test_state_round_trips_through_disk(self):
        import tempfile
        from pathlib import Path
        state = support.sample_state()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            store.save(state, path)
            self.assertEqual(store.load(path)["lead"]["id"], "seedstory01")

    def test_a_corrupt_state_file_falls_back_to_empty(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertIsNone(store.load(path)["lead"])


if __name__ == "__main__":
    unittest.main()
