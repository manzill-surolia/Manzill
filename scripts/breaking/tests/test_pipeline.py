"""build_lead: timeline timestamps, the Hindi card drop-gate, Latin-outlet
omission, and the publish-time Hindi guard."""

from __future__ import annotations

import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from breaking import (cluster as clustering, config, feeds, pipeline,
                      prompts, store)
from breaking.util import iso, keywords, now_utc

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

    def test_a_development_quoting_a_latin_outlet_is_left_out_of_the_timeline(self):
        # Validation drops these first; this is the second gate, for a step
        # recovered from an arc retired before that gate existed (issue #99).
        latin = "Kotputli Herald ने बताया कि स्थानांतरण आदेश जारी हुए"
        lead = self.build(developments=[
            {"text": latin, "evidence_ids": [0]},
            {"text": "एसीबी ने दोनों को हिरासत में लिया", "evidence_ids": [0]}])
        texts = [d["text"] for d in lead["developments"]]
        self.assertNotIn(latin, texts)
        self.assertIn("एसीबी ने दोनों को हिरासत में लिया", texts)

    def test_english_other_stories_are_dropped(self):
        self.build(other_stories=[
            {"index": 0, "title": "अन्य हिंदी खबर", "summary": ""},
            {"index": 1, "title": "Another English item", "summary": ""}])
        titles = [c["title"] for c in self.runner.state["other_stories"]]
        self.assertEqual(titles, ["अन्य हिंदी खबर"])

    def test_the_cluster_vocabulary_is_stored_for_continuation(self):
        lead = self.build()
        self.assertEqual(lead["words"], ["acb", "jda", "rishwat"])

    def test_a_rollover_back_onto_a_retired_story_restores_its_timeline(self):
        """The घटनाक्रम is the page. Losing it to a rollover that turns out to
        have been wrong is the failure this recovers from."""
        self.runner.state["lead"] = {
            "id": "c1", "words": ["acb", "jda", "rishwat"],
            "started_at": iso(now_utc() - timedelta(hours=8)),
            "developments": [
                {"key": f"old{i}", "date_label": "जाँच के दौरान",
                 "text": f"पहले का अपडेट {i}", "source_hi": "पत्रिका",
                 "at": iso(now_utc() - timedelta(hours=i + 2))}
                for i in range(9)],
        }
        store.retire_lead(self.runner.state, now_utc())

        lead = self.build(developments=[
            {"text": "एसीबी ने दोनों को हिरासत में लिया", "evidence_ids": [0]}])
        keys = [d["key"] for d in lead["developments"]]
        self.assertEqual(len(keys), 10)                    # 9 recovered + 1 new
        self.assertTrue([k for k in keys if k.startswith("old")])

    def test_a_rollover_onto_a_different_story_starts_a_fresh_timeline(self):
        self.runner.state["lead"] = {
            "id": "unrelated", "words": ["cricket", "trophy", "stadium"],
            "started_at": iso(now_utc() - timedelta(hours=8)),
            "developments": [
                {"key": "old0", "date_label": "जाँच के दौरान", "text": "मैच",
                 "source_hi": "", "at": iso(now_utc() - timedelta(hours=3))}],
        }
        store.retire_lead(self.runner.state, now_utc())

        lead = self.build(developments=[
            {"text": "एसीबी ने दोनों को हिरासत में लिया", "evidence_ids": [0]}])
        self.assertEqual(len(lead["developments"]), 1)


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
        lead, _others, _beat, _sev, _why, general, _continues = chosen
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
        lead, _others, beat, _sev, _why, general, _continues = chosen
        self.assertTrue(general)
        self.assertEqual(beat, "breaking")

    def test_undated_but_new_items_are_current(self):
        r = self.runner()
        corr = [item("नगर निगम ठेके में भ्रष्टाचार के आरोप, जांच की मांग उठी",
                     "पत्रिका", None, url="https://ex/u1")]   # undated
        chosen = r.choose(corr, new_keys={i.key for i in corr})
        self.assertIsNotNone(chosen)          # undated-but-new counts as current


class EditorPromptTest(unittest.TestCase):
    """The editor is the only reader of the candidate list that can recognise a
    story across a language switch, so it is the one asked whether the page is
    still on the same story."""

    def pairs(self):
        from breaking import cluster, score
        clusters = cluster.build([
            item("करणी सेना प्रदर्शन पर पुलिस की जलधारा, एक की मौत", "पत्रिका", 1)])
        return [(c, score.signals(c)) for c in clusters]

    def test_the_current_lead_is_shown_and_asked_about(self):
        text = prompts.editor_user(self.pairs(), "करणी सेना प्रदर्शन में मौत")
        self.assertIn("CURRENT LEAD", text)
        self.assertIn("करणी सेना प्रदर्शन में मौत", text)
        self.assertIn("continues_lead", text)

    def test_no_current_lead_means_no_continuation_question(self):
        text = prompts.editor_user(self.pairs())
        self.assertNotIn("CURRENT LEAD", text)
        self.assertNotIn("continues_lead", text)

    def test_the_schema_requires_an_answer(self):
        self.assertIn("continues_lead", prompts.EDITOR_SCHEMA["required"])
        self.assertEqual(
            prompts.EDITOR_SCHEMA["properties"]["continues_lead"]["type"], "boolean")

    def _answering(self, answer: dict, *, headline: str):
        """A runner whose editor returns `answer`, and the prompt it was sent."""
        sent = {}
        runner = pipeline.Runner()
        runner.state = store.empty_state()
        if headline:
            runner.state["lead"] = {"id": "old01", "headline": headline,
                                    "words": ["करणी", "सेना", "पुलिस"]}
        runner.groq.resolve_model = lambda *a, **k: "test-model"

        def chat(**kwargs):
            sent.update(kwargs)
            return answer

        runner.groq.chat = chat
        return runner, sent

    def test_the_editors_answer_reaches_the_rollover_decision(self):
        answer = {"index": 0, "beat": "state_excess", "severity": 8,
                  "why": "police water cannon killed a protester",
                  "groups": [[0]], "continues_lead": True}
        runner, sent = self._answering(answer, headline="करणी सेना प्रदर्शन में मौत")
        items = [item("Karni Sena bandh threatens strike after protester death",
                      "इंडियन एक्सप्रेस", 1, url="https://ex/e1")]

        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertIsNotNone(chosen)
        self.assertTrue(chosen[6])
        self.assertIn("करणी सेना प्रदर्शन में मौत", sent["user"])

    def test_the_flag_is_ignored_when_there_was_no_lead_to_continue(self):
        answer = {"index": 0, "beat": "state_excess", "severity": 8,
                  "why": "police water cannon killed a protester",
                  "groups": [[0]], "continues_lead": True}
        runner, _ = self._answering(answer, headline="")
        items = [item("पुलिस की जलधारा से प्रदर्शनकारी की मौत, जांच की मांग",
                      "पत्रिका", 1, url="https://ex/e2")]

        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertIsNone(chosen[6])


class OfflineFixtureAgeTest(unittest.TestCase):
    """The fixtures carry fixed pubDates but every currency window is relative
    to now. Without the shift in _offline they age out, and the offline
    end-to-end build silently stops exercising the publish path."""

    def test_offline_items_are_current_whenever_the_suite_runs(self):
        runner = pipeline.Runner(offline_dir=str(support.FEEDS))
        items, _ = runner.gather()
        dated = [i.published for i in items if i.published]
        self.assertTrue(dated)
        age = (runner.now - max(dated)).total_seconds() / 3600
        self.assertLess(age, config.MAX_STALE_HOURS,
                        "offline fixtures have aged out of the currency window")

    def test_the_spacing_between_fixture_items_is_preserved(self):
        runner = pipeline.Runner(offline_dir=str(support.FEEDS))
        items, _ = runner.gather()
        dated = sorted(i.published for i in items if i.published)
        self.assertGreater((dated[-1] - dated[0]).total_seconds(), 3600)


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

    def test_publish_writes_a_clean_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = pipeline.Runner(out_root=tmp)
            runner.state = support.sample_state()
            runner.publish(regenerate_og=False)
            self.assertTrue((Path(tmp) / "breaking" / "index.html").exists())


if __name__ == "__main__":
    unittest.main()


class HeuristicFallbackBeatTest(unittest.TestCase):
    """When Groq is down the fallback is the only thing applying the rule.

    It used to label every story it picked "negligence" regardless of what the
    story was, and that label is passed straight into the writer prompt — so a
    corruption story got written up as a negligence story. The beat has to come
    from the vocabulary that actually matched.
    """

    def runner(self):
        r = pipeline.Runner()          # no keys in the environment -> no editor
        r.state = store.empty_state()
        return r

    def choose(self, items):
        chosen = self.runner().choose(items, new_keys={i.key for i in items})
        self.assertIsNotNone(chosen)
        lead, _others, beat, severity, _why, general, _cont = chosen
        return lead, beat, severity, general

    def test_a_corruption_story_is_not_labelled_negligence(self):
        items = [
            item("नगर निगम के ठेके में भ्रष्टाचार, रिश्वत मांगने का आरोप उजागर",
                 "पत्रिका", 1, url="https://ex/b1"),
            item("नगर निगम ठेका घोटाला: रिश्वत के आरोप, अनियमितता की जांच शुरू",
                 "भास्कर", 1, url="https://ex/b2"),
        ]
        _lead, beat, _sev, general = self.choose(items)
        self.assertFalse(general)
        self.assertEqual(beat, "corruption")

    def test_a_state_harm_story_leads_on_state_excess(self):
        items = [
            item("पुलिस जीप ने स्कूटी सवार दो युवतियों को मारी टक्कर, जयपुर रेफर",
                 "भास्कर", 1, url="https://ex/h1"),
        ]
        _lead, beat, _sev, general = self.choose(items)
        self.assertFalse(general, "state-inflicted harm should not be filler")
        self.assertEqual(beat, "state_excess")

    def test_the_fallback_beat_is_always_one_the_gate_accepts(self):
        items = [
            item("जयपुर में जलभराव और सीवर जाम, नगर निगम की अनदेखी से लोग परेशान",
                 "पत्रिका", 1, url="https://ex/s1"),
        ]
        _lead, beat, _sev, general = self.choose(items)
        self.assertFalse(general)
        self.assertIn(beat, config.BEATS)

    def test_accountability_words_with_no_public_body_do_not_lead(self):
        """Filler, not a false accountability lead — and never a dead page."""
        items = [
            item("दुकानदार पर धोखाधड़ी का आरोप, ग्राहक ने की शिकायत",
                 "भास्कर", 1, url="https://ex/p1"),
        ]
        _lead, beat, _sev, general = self.choose(items)
        self.assertTrue(general, "a private dispute must not lead as accountability")
        self.assertEqual(beat, config.FALLBACK_BEAT)


def payload(**overrides) -> dict:
    """A raw writer response — the shape validate_story consumes.

    Deliberately digit-free: the number guard is not what these tests are about,
    and a stray figure would reject the response for the wrong reason.
    """
    base = {
        "lead_headline": "जेडीए के दो अधिकारियों पर रिश्वत का आरोप",
        "analysis": "अधिकारियों के अनुसार जाँच के आदेश दिए गए हैं। " * 4,
        "key_facts": [
            {"text": "जाँच के आदेश दिए गए हैं", "evidence_ids": [0]},
            {"text": "फ़ाइल अब आयुक्त के पास भेजी गई", "evidence_ids": [0]},
            {"text": "शिकायत दर्ज कराई गई थी", "evidence_ids": [0]},
        ],
        "developments": [
            {"date_label": "अब तक", "text": "मामले की फ़ाइल आगे बढ़ी",
             "evidence_ids": [0]},
            {"date_label": "पृष्ठभूमि", "text": "शिकायत मिलने पर जाँच बैठी",
             "evidence_ids": [0]},
        ],
        "accountability_questions": ["जाँच रिपोर्ट कब आएगी?",
                                     "अब तक किसे निलंबित किया गया?"],
        "what_next": "आगे की कार्रवाई पर नज़र रहेगी।",
        "sources_hi": [{"id": 0, "title": "हिंदी शीर्षक एक", "summary": "सार"}],
        "other_stories": [],
    }
    base.update(overrides)
    return base


# An allegation with no relay phrase and no public body acting: "जेडीए" is named
# but nothing follows it as "ने … <action>", which is exactly the shape
# _attributed_by_subject is not allowed to bless.
UNATTRIBUTED = ("शहर के लोग परेशान हैं और सड़कें टूटी पड़ी हैं। "
                "जेडीए में भ्रष्टाचार हुआ है और काम अटका पड़ा है। "
                "लोग अब इसका जवाब चाहते हैं और फ़ाइल कहीं दबी पड़ी है।")


class AttributionRetryTest(unittest.TestCase):
    """One unattributed sentence used to cost the whole hour: validate_story
    rejects the response, compose gives up, and run_live keeps the previous page.
    A single retry that quotes the sentence back recovers the run instead."""

    def _runner(self, answers: list):
        """A runner whose writer returns `answers` in order, and the calls made."""
        calls: list[dict] = []
        runner = pipeline.Runner(offline_dir=str(support.FEEDS))
        runner.state = store.empty_state()
        runner.groq.resolve_model = lambda *a, **k: "test-model"

        def chat(**kwargs):
            calls.append(kwargs)
            return answers[len(calls) - 1] if len(calls) <= len(answers) else None

        runner.groq.chat = chat
        return runner, calls

    def _cluster(self):
        return clustering.Cluster(items=[
            item("जेडीए अधिकारियों पर रिश्वत का आरोप, जाँच शुरू",
                 "राजस्थान पत्रिका", 2, url="https://ex/r1")])

    def _compose(self, runner):
        return runner.compose(self._cluster(), [], "corruption", "jda bribery")

    def test_an_unattributed_analysis_is_retried_once_and_can_succeed(self):
        runner, calls = self._runner([payload(analysis=UNATTRIBUTED), payload()])
        story, failure, _, _ = self._compose(runner)

        self.assertIsNotNone(story, f"retry should have recovered: {failure}")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["name"], "writer-retry")

    def test_the_retry_prompt_quotes_the_offending_sentence(self):
        runner, calls = self._runner([payload(analysis=UNATTRIBUTED), payload()])
        self._compose(runner)

        self.assertIn("जेडीए में भ्रष्टाचार हुआ है", calls[1]["user"])
        # The original evidence has to still be in front of the model, or the
        # rewrite is unsourced by construction.
        self.assertIn("EVIDENCE", calls[1]["user"])

    def test_a_clean_response_is_never_retried(self):
        runner, calls = self._runner([payload()])
        story, _, _, _ = self._compose(runner)

        self.assertIsNotNone(story)
        self.assertEqual([c["name"] for c in calls], ["writer"])

    def test_the_retry_is_attempted_only_once(self):
        runner, calls = self._runner([payload(analysis=UNATTRIBUTED),
                                      payload(analysis=UNATTRIBUTED)])
        story, failure, _, _ = self._compose(runner)

        self.assertIsNone(story)
        self.assertIn("unattributed allegation", failure)
        self.assertEqual(len(calls), 2)

    def test_a_rejection_that_is_not_about_attribution_is_not_retried(self):
        # No usable headline is a different fatal, and re-asking will not fix it.
        runner, calls = self._runner([payload(lead_headline="छोटा")])
        story, failure, _, _ = self._compose(runner)

        self.assertIsNone(story)
        self.assertIn("headline", failure)
        self.assertEqual(len(calls), 1)


class EditorGroupsShapeTest(unittest.TestCase):
    """Once the editor pass drops to json_object mode nothing constrains the
    answer, and a whole group can arrive as one string instead of an array."""

    def test_a_comma_separated_group_merges_the_same_clusters_as_a_list(self):
        clusters = [clustering.Cluster(items=[item(f"शीर्षक {n}", "पत्रिका", 1,
                                                  url=f"https://ex/g{n}")])
                    for n in range(4)]
        as_strings = clustering.apply_partition(clusters, ["0,2", "1", "3"])
        as_lists = clustering.apply_partition(clusters, [[0, 2], [1], [3]])

        self.assertEqual(len(as_strings), 3)
        self.assertEqual([len(c.items) for c in as_strings],
                         [len(c.items) for c in as_lists])

    def test_stray_punctuation_and_junk_in_a_group_string_are_ignored(self):
        clusters = [clustering.Cluster(items=[item(f"शीर्षक {n}", "पत्रिका", 1,
                                                  url=f"https://ex/j{n}")])
                    for n in range(3)]
        # A model that answers with brackets, prose or an out-of-range index
        # should cost the regrouping at most, never the run.
        merged = clustering.apply_partition(clusters, ["[0, 1]", "two", "99"])
        self.assertEqual(len(merged), 2)      # {0,1} merged, 2 kept as its own
        self.assertEqual(sorted(len(c.items) for c in merged), [1, 2])
