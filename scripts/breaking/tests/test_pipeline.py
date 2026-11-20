"""build_lead: timeline timestamps, the Hindi card drop-gate, Latin-outlet
omission, and the publish-time Hindi guard."""

from __future__ import annotations

import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from breaking import (cluster as clustering, config, feeds, pipeline,
                      prompts, score, store)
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
    """Only *current* stories may lead, and only stories against the state.

    A concluded story yields to fresh news; a run with nothing adversarial in it
    puts nothing on the page. The editor is unavailable here (no keys), so
    choose falls to its heuristic path."""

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
        lead, _others, _beat, _sev, _why, _continues = chosen
        self.assertTrue(any(w in lead.lead.title
                            for w in ("भ्रष्टाचार", "रिश्वत", "घोटाला")),
                        lead.lead.title)
        self.assertNotIn("लाठीचार्ज", lead.lead.title)   # not the concluded rally

    def test_nothing_current_returns_none(self):
        r = self.runner()
        # All 20h old and none new this run -> nothing is being reported.
        self.assertIsNone(r.choose(self._stale_rally(), new_keys=set()))

    def test_nothing_against_the_state_puts_nothing_on_the_page(self):
        """The page used to fill this hour with the most-syndicated story going.

        Weather and cricket are not this page's beat, and leading with them
        because they are what is current is how a government press release
        reached the front page — press releases are the best-syndicated copy on
        any wire. choose returns None and run_live keeps developing whatever the
        page is already running.
        """
        r = self.runner()
        soft = [
            item("जयपुर में आज हल्की बारिश, मौसम सुहावना बना", "पत्रिका", 1,
                 url="https://ex/w1"),
            item("राजस्थान क्रिकेट टीम ने रोमांचक मुकाबला जीता", "भास्कर", 1,
                 url="https://ex/w2"),
        ]
        self.assertIsNone(r.choose(soft, new_keys={i.key for i in soft}))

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
        answer = {"index": 0, "against_state": True, "beat": "state_excess", "severity": 8,
                  "why": "police water cannon killed a protester",
                  "groups": [[0]], "continues_lead": True}
        runner, sent = self._answering(answer, headline="करणी सेना प्रदर्शन में मौत")
        items = [item("Karni Sena bandh threatens strike after protester death",
                      "इंडियन एक्सप्रेस", 1, url="https://ex/e1")]

        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertIsNotNone(chosen)
        self.assertTrue(chosen[5])
        self.assertIn("करणी सेना प्रदर्शन में मौत", sent["user"])

    def test_a_free_text_beat_no_longer_blocks_a_pick(self):
        """The gate was membership of a six-name enum, and the editor prompt had
        to define all six for the model to answer in them. It no longer does, so
        the beat is whatever the editor calls it — "spa raid", "school roof" —
        and only against_state decides."""
        answer = {"index": 0, "against_state": True, "beat": "school roof",
                  "severity": 6, "why": "government school roof collapsed",
                  "groups": [[0]], "continues_lead": False}
        runner, _ = self._answering(answer, headline="")
        items = [item("सरकारी स्कूल की छत गिरी, विभाग की लापरवाही का आरोप",
                      "पत्रिका", 1, url="https://ex/e3")]

        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen[2], "school roof")

    def test_a_declined_verdict_stops_a_pick_however_good_it_looks(self):
        """The other direction: a plausible beat and a high severity are not a
        verdict. A police raid that detains eleven people used to clear the gate
        by matching the shape of "state_excess"; now the editor has to say so."""
        answer = {"index": 0, "against_state": False, "beat": "state_excess",
                  "severity": 8, "why": "police raided two private spas",
                  "groups": [[0]], "continues_lead": False}
        runner, _ = self._answering(answer, headline="")
        items = [item("जयपुर के 2 स्पा सेंटर पर पुलिस की कार्रवाई, 11 हिरासत में",
                      "पत्रिका", 1, url="https://ex/e4")]

        self.assertIsNone(runner.choose(items, new_keys={i.key for i in items}))

    def test_a_continuation_sharing_no_word_with_the_lead_is_not_believed(self):
        """16 Nov: the editor called an unrelated story a continuation of the
        running one, and it went up under the running story's timeline."""
        answer = {"index": 0, "against_state": True, "beat": "civic", "severity": 7,
                  "why": "JDA demolished shops", "groups": [[0]],
                  "continues_lead": True}
        runner, _ = self._answering(answer, headline="करणी सेना प्रदर्शन में मौत")
        items = [item("जेडीए ने बिना नोटिस 60 दुकानें तोड़ीं, व्यापारियों का आरोप",
                      "पत्रिका", 1, url="https://ex/e5")]

        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertIsNotNone(chosen)
        self.assertFalse(chosen[5])

    def test_the_flag_is_ignored_when_there_was_no_lead_to_continue(self):
        answer = {"index": 0, "against_state": True, "beat": "state_excess", "severity": 8,
                  "why": "police water cannon killed a protester",
                  "groups": [[0]], "continues_lead": True}
        runner, _ = self._answering(answer, headline="")
        items = [item("पुलिस की जलधारा से प्रदर्शनकारी की मौत, जांच की मांग",
                      "पत्रिका", 1, url="https://ex/e2")]

        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertIsNone(chosen[5])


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
        lead, _others, beat, severity, _why, _cont = chosen
        return lead, beat, severity

    def test_a_corruption_story_is_not_labelled_negligence(self):
        items = [
            item("नगर निगम के ठेके में भ्रष्टाचार, रिश्वत मांगने का आरोप उजागर",
                 "पत्रिका", 1, url="https://ex/b1"),
            item("नगर निगम ठेका घोटाला: रिश्वत के आरोप, अनियमितता की जांच शुरू",
                 "भास्कर", 1, url="https://ex/b2"),
        ]
        _lead, beat, _sev = self.choose(items)
        self.assertEqual(beat, "corruption")

    def test_a_state_harm_story_leads_on_state_excess(self):
        items = [
            item("पुलिस जीप ने स्कूटी सवार दो युवतियों को मारी टक्कर, जयपुर रेफर",
                 "भास्कर", 1, url="https://ex/h1"),
        ]
        _lead, beat, _sev = self.choose(items)
        self.assertEqual(beat, "state_excess")

    def test_the_fallback_beat_is_always_one_the_writer_can_use(self):
        items = [
            item("जयपुर में जलभराव और सीवर जाम, नगर निगम की अनदेखी से लोग परेशान",
                 "पत्रिका", 1, url="https://ex/s1"),
        ]
        _lead, beat, _sev = self.choose(items)
        self.assertIn(beat, score._BY_BEAT)

    def test_accountability_words_with_no_public_body_do_not_lead(self):
        """A private dispute is not this page's beat, and there is no softer
        slot to put it in — the run simply chooses nothing."""
        items = [
            item("दुकानदार पर धोखाधड़ी का आरोप, ग्राहक ने की शिकायत",
                 "भास्कर", 1, url="https://ex/p1"),
        ]
        r = self.runner()
        self.assertIsNone(r.choose(items, new_keys={i.key for i in items}))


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


def fix(**overrides) -> dict:
    """A fixer response: patches only, the shape agents.Fixer applies."""
    base = {"headline": "", "analysis": "", "sentences": [],
            "add_key_facts": [], "add_developments": []}
    base.update(overrides)
    return base


class FixerTest(unittest.TestCase):
    """One failed guard used to cost the whole run: validate_story rejects the
    draft, compose gives up, and run_live keeps the previous page. The retry
    that replaced that asked for the whole page again and lost other content on
    the way. The fixer is shown only what failed and patches only that; the
    patched draft goes back through every guard, unchanged in strictness."""

    def _runner(self, answers: list):
        """A runner whose Groq calls return `answers` in order, and the calls."""
        calls: list[dict] = []
        runner = pipeline.Runner(offline_dir=str(support.FEEDS), log=lambda *_: None)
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

    SOURCED = "शिकायतकर्ताओं के अनुसार जेडीए में भ्रष्टाचार हुआ है।"

    def test_an_unattributed_sentence_is_repaired_by_the_fixer(self):
        runner, calls = self._runner([
            payload(analysis=UNATTRIBUTED),
            fix(sentences=[{"id": "S1", "replacement": self.SOURCED}])])
        story, failure, _, _ = self._compose(runner)

        self.assertIsNotNone(story, f"the fixer should have recovered: {failure}")
        self.assertEqual([c["name"] for c in calls], ["writer", "fixer"])
        self.assertIn("शिकायतकर्ताओं के अनुसार", story["analysis"])
        self.assertIn("शहर के लोग परेशान हैं", story["analysis"],
                      "the sentences that passed are kept as written")

    def test_the_fixer_is_shown_the_offending_sentence_and_the_evidence(self):
        runner, calls = self._runner([payload(analysis=UNATTRIBUTED), fix()])
        self._compose(runner)

        self.assertIn("जेडीए में भ्रष्टाचार हुआ है", calls[1]["user"])
        # The evidence has to still be in front of the model, or the repair is
        # unsourced by construction.
        self.assertIn("EVIDENCE", calls[1]["user"])
        self.assertNotIn("शहर के लोग परेशान हैं", calls[1]["user"],
                         "only what failed is sent, not the whole draft")

    def test_a_clean_response_is_never_sent_to_the_fixer(self):
        runner, calls = self._runner([payload()])
        story, _, _, _ = self._compose(runner)

        self.assertIsNotNone(story)
        self.assertEqual([c["name"] for c in calls], ["writer"])

    def test_the_fixer_runs_only_once(self):
        runner, calls = self._runner([
            payload(analysis=UNATTRIBUTED),
            fix(sentences=[{"id": "S1",
                            "replacement": "जेडीए में भ्रष्टाचार हुआ है और काम अटका है।"}])])
        story, failure, _, _ = self._compose(runner)

        self.assertIsNone(story)
        self.assertIn("unattributed allegation", failure)
        self.assertEqual(len(calls), 2)

    def test_a_flag_the_fixer_ignores_is_not_published(self):
        """Silence is not a repair: the sentence stays and fails again."""
        runner, calls = self._runner([payload(analysis=UNATTRIBUTED), fix()])
        story, failure, _, _ = self._compose(runner)
        self.assertIsNone(story)
        self.assertIn("unattributed allegation", failure)

    def test_an_explicit_withdrawal_drops_the_sentence(self):
        runner, _ = self._runner([payload(analysis=UNATTRIBUTED),
                                  fix(sentences=[{"id": "S1", "replacement": ""}])])
        story, failure, _, _ = self._compose(runner)
        self.assertIsNotNone(story, failure)
        self.assertNotIn("भ्रष्टाचार", story["analysis"])

    def test_a_shortfall_is_topped_up_without_touching_what_passed(self):
        """29 Sep 15:45: only two sourced facts survived, and nothing retried."""
        two = payload()
        two["key_facts"] = two["key_facts"][:2]
        runner, calls = self._runner([
            two, fix(add_key_facts=[{"text": "एसीबी ने शिकायत की जाँच शुरू की",
                                     "evidence_ids": [0]}])])
        story, failure, _, _ = self._compose(runner)

        self.assertIsNotNone(story, failure)
        texts = [f["text"] for f in story["key_facts"]]
        self.assertEqual(len(texts), 3)
        self.assertIn("जाँच के आदेश दिए गए हैं", texts)
        self.assertIn("एसीबी ने शिकायत की जाँच शुरू की", texts)

    def test_a_malformed_response_is_not_sent_to_the_fixer(self):
        # A non-object is not a draft; there is nothing to repair.
        runner, calls = self._runner([["not", "a", "draft"]])
        story, failure, _, _ = self._compose(runner)

        self.assertIsNone(story)
        self.assertIn("not a JSON object", failure)
        self.assertEqual(len(calls), 1)

    def test_no_time_left_means_no_fixer_call(self):
        runner, calls = self._runner([payload(analysis=UNATTRIBUTED), fix()])
        runner._t0 -= config.RUN_DEADLINE_SECONDS
        story, _, _, _ = self._compose(runner)
        self.assertIsNone(story)
        self.assertEqual([c["name"] for c in calls], ["writer"])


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


class _StubEditor:
    """A Groq stub that answers each pass by name, in call order.

    Real GroqClient.chat applies the `valid=` predicate before returning, so the
    stub applies it too — otherwise a test could "pass" on an answer the live
    client would have thrown away.
    """

    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[tuple[str, str]] = []

    def install(self, runner):
        runner.groq.resolve_model = lambda *a, **k: "test-model"

        def chat(*, name, user, valid=None, **kwargs):
            self.calls.append((name, user))
            answer = self.answers.get(name)
            if answer is not None and valid is not None and not valid(answer):
                return None
            return answer

        runner.groq.chat = chat
        return runner


def _runner(state=None):
    r = pipeline.Runner()
    r.state = state if state is not None else store.empty_state()
    return r


class PromotionalLeadBarTest(unittest.TestCase):
    """The exact failure this whole change exists for.

    On 20 Aug 2026 /breaking led with "2nd BRICS 2026 Tourism Working Group
    Meeting Held in Jaipur" — a press release carried by three aggregators —
    while a single-outlet report of a Congress march on the Vidhan Sabha sat in
    "यह भी ब्रेकिंग". Syndication count was the tiebreak, and government events
    are the best-syndicated copy on any wire.
    """

    def corpus(self):
        return [
            # The press release: three outlets.
            item("जयपुर में द्वितीय ब्रिक्स 2026 पर्यटन कार्यसमूह की बैठक आयोजित",
                 "जीके टुडे", 1, url="https://ex/brics1"),
            item("ब्रिक्स 2026 पर्यटन कार्यसमूह की बैठक जयपुर में आयोजित हुई",
                 "सीएसआर जर्नल", 1, url="https://ex/brics2"),
            item("जयपुर में ब्रिक्स पर्यटन कार्यसमूह की बैठक, प्रतिनिधि पहुंचे",
                 "न्यूज़ मिल", 1, url="https://ex/brics3"),
            # The story: one outlet.
            item("स्कूलों में मीडिया बैन पर कांग्रेस का हल्लाबोल, पोद्दार स्कूल से "
                 "विधानसभा तक निकला पैदल मार्च", "न्यूज़18 हिंदी", 1,
                 url="https://ex/march"),
        ]

    def test_the_march_leads_over_the_better_syndicated_press_release(self):
        items = self.corpus()
        chosen = _runner().choose(items, new_keys={i.key for i in items})
        self.assertIsNotNone(chosen)
        lead = chosen[0]
        self.assertIn("मार्च", lead.lead.title)
        self.assertNotIn("ब्रिक्स", lead.lead.title)

    def test_a_press_release_is_rejected_even_when_the_editor_picks_it(self):
        """The model is asked to find the story against the state; it is not
        trusted about what counts as one."""
        items = self.corpus()
        runner = _runner()
        # Index 0 of the slate is whatever rank_for_slate put first; point the
        # editor at the BRICS cluster explicitly by matching on the headline.
        slate = clustering.rank_for_slate(
            clustering.build(items), ref=runner.now)[:config.MAX_CANDIDATES]
        brics = next(n for n, c in enumerate(slate) if "ब्रिक्स" in c.lead.title)
        stub = _StubEditor({
            "editor": {"index": brics, "against_state": True, "beat": "oversight", "severity": 7,
                       "why": "international delegation", "continues_lead": False},
            "recheck": None,
        })
        stub.install(runner)

        chosen = runner.choose(items, new_keys={i.key for i in items})
        # Rejected as PR -> treated as a decline -> the recheck pass runs.
        self.assertIn("recheck", [name for name, _ in stub.calls])
        if chosen is not None:
            self.assertNotIn("ब्रिक्स", chosen[0].lead.title)


class EntertainmentAndOutOfStateBarTest(unittest.TestCase):
    """The editor picked a film stay (17 Nov) and other states' news (Gurugram,
    Karnal, Himachal). Like government PR, they are rejected whatever it says,
    and the run looks again."""

    def pick(self, title_fragment, corpus):
        runner = _runner()
        slate = clustering.rank_for_slate(
            clustering.build(corpus), ref=runner.now)[:config.MAX_CANDIDATES]
        index = next(n for n, c in enumerate(slate)
                     if title_fragment in c.lead.title)
        stub = _StubEditor({
            "editor": {"index": index, "against_state": True, "beat": "court",
                       "severity": 7, "why": "high court order",
                       "continues_lead": False},
            "recheck": None,
        })
        stub.install(runner)
        chosen = runner.choose(corpus, new_keys={i.key for i in corpus})
        return stub, chosen

    def test_a_film_stay_is_rejected_even_when_the_editor_picks_it(self):
        corpus = [
            item("राजस्थान हाईकोर्ट ने सनी देओल की सूर्या को लेकर जारी किया नोटिस, "
                 "3 दिनों में मांगा", "एबीपी न्यूज़", 1, url="https://ex/film1"),
            item("हाईकोर्ट का आदेश: सनी देओल की फिल्म 'सूर्या' के प्रदर्शन पर लगाई "
                 "रोक, निर्माता को जारी किया नोटिस", "ईटीवी भारत", 1,
                 url="https://ex/film2"),
        ]
        stub, chosen = self.pick("सूर्या", corpus)
        self.assertIn("recheck", [name for name, _ in stub.calls])
        self.assertIsNone(chosen)

    def test_another_states_story_is_rejected_even_when_the_editor_picks_it(self):
        corpus = [item("हिमाचल में पेंशनरों का सुक्खू सरकार के खिलाफ मोर्चा, डीसी "
                       "ऑफिस के बाहर प्रदर्शन", "पत्रिका", 1, url="https://ex/hp")]
        stub, chosen = self.pick("हिमाचल", corpus)
        self.assertIn("recheck", [name for name, _ in stub.calls])
        self.assertIsNone(chosen)


class RecheckPassTest(unittest.TestCase):
    """"There is nothing against the government in Jaipur today" is a strong
    claim for a state capital, so it is checked once — against the stories the
    first slate did not include, because re-reading the same list is a re-roll,
    not a check."""

    # Clustering merges on shared vocabulary, so a corpus of plausible Jaipur
    # headlines collapses into a handful of clusters however many items it has —
    # they all share "जयपुर", "में" and a subject word. To get a slate that
    # actually overflows MAX_CANDIDATES, each story here is built from words no
    # other story uses.
    _SYL = "कखगघचछजझटठडढतथदधनपफबभमयरलवशषसह"

    @classmethod
    def _word(cls, n: int) -> str:
        return cls._SYL[n % 28] + cls._SYL[(n // 28) % 28] + "ार"

    def corpus(self, n_soft: int):
        items = []
        for i in range(n_soft):
            title = " ".join(self._word(i * 6 + k) for k in range(5))
            items.append(item(title, f"आउटलेट{i}", 1, url=f"https://ex/soft{i}"))
        items.append(item("जेडीए के ठेके में रिश्वत का आरोप, एसीबी ने जांच शुरू की",
                          "पत्रिका", 1, url="https://ex/acb"))
        return items

    def test_a_decline_triggers_a_second_pass_over_unseen_stories(self):
        items = self.corpus(config.MAX_CANDIDATES + 5)
        runner = _runner()
        stub = _StubEditor({
            "editor": {"index": -1, "against_state": False, "beat": "none", "severity": 0,
                       "why": "nothing qualifies", "continues_lead": False},
            "recheck": {"index": 0, "against_state": True, "beat": "corruption", "severity": 6,
                        "why": "ACB opened an inquiry into a JDA contract"},
        })
        stub.install(runner)

        chosen = runner.choose(items, new_keys={i.key for i in items})
        names = [name for name, _ in stub.calls]
        self.assertEqual(names, ["editor", "recheck"])
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen[2], "corruption")

    def test_the_recheck_starts_with_stories_the_editor_was_not_shown(self):
        """New material is what makes it a check rather than a re-roll, so the
        overflow the first slate could not fit is what it leads with."""
        items = self.corpus(config.MAX_CANDIDATES + 12)
        runner = _runner()
        stub = _StubEditor({
            "editor": {"index": -1, "against_state": False, "beat": "none", "severity": 0, "why": "x",
                       "continues_lead": False},
            "recheck": {"index": 0, "against_state": True, "beat": "corruption", "severity": 6, "why": "y"},
        })
        stub.install(runner)
        runner.choose(items, new_keys={i.key for i in items})
        sent = dict(stub.calls)

        def titles(text):
            return [ln.split(" ", 1)[1] for ln in text.splitlines()
                    if ln.startswith("[")]

        seen = set(titles(sent["editor"]))
        first = titles(sent["recheck"])[:5]
        self.assertTrue(first)
        self.assertFalse([t for t in first if t in seen],
                         "the recheck should lead with what the editor never saw")

    def test_the_recheck_runs_even_when_the_editor_saw_everything(self):
        """The common case: the whole day fits in one slate. "There is nothing
        against the government in Jaipur today" still gets asked twice, and the
        second ask is a different one — a lower bar, not the same prompt."""
        items = self.corpus(3)
        runner = _runner()
        stub = _StubEditor({
            "editor": {"index": -1, "against_state": False, "beat": "none", "severity": 0, "why": "x",
                       "continues_lead": False},
            "recheck": {"index": 0, "against_state": True, "beat": "corruption", "severity": 4, "why": "y"},
        })
        stub.install(runner)
        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertEqual([name for name, _ in stub.calls], ["editor", "recheck"])
        self.assertIsNotNone(chosen)

    def test_both_passes_declining_puts_nothing_on_the_page(self):
        items = self.corpus(config.MAX_CANDIDATES + 5)
        runner = _runner()
        decline = {"index": -1, "against_state": False, "beat": "none", "severity": 0, "why": "x",
                   "continues_lead": False}
        stub = _StubEditor({"editor": decline, "recheck": decline})
        stub.install(runner)
        self.assertIsNone(runner.choose(items, new_keys={i.key for i in items}))

    def test_a_malformed_answer_is_not_a_decline(self):
        """Groq refuses json_schema for some models and the client retries
        unconstrained; what comes back is JSON and wrong. Read as a verdict, one
        400 on a parameter becomes "no story qualifies" — which is how the page
        spent 21 runs on a press release. It must route to the heuristic pick
        instead, and must not spend a recheck call.
        """
        items = self.corpus(2)
        runner = _runner()
        stub = _StubEditor({"editor": {"why": "corruption"}, "recheck": None})
        stub.install(runner)

        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertEqual([name for name, _ in stub.calls], ["editor"])
        self.assertIsNotNone(chosen, "the heuristic pick should have caught this")
        self.assertEqual(chosen[2], "corruption")
        self.assertEqual(chosen[4], "heuristic selection")


class ContinueLeadTest(unittest.TestCase):
    """When nothing new is against the state, the honest answer is not a softer
    story — it is the story the page is already running, moved forward."""

    def state_on(self, headline: str, words: list[str], *, hours_ago: float):
        state = support.sample_state()
        state["lead"]["headline"] = headline
        state["lead"]["words"] = sorted(words)
        state["lead"]["newest_evidence_at"] = iso(now_utc() - timedelta(hours=hours_ago))
        return state

    def test_new_reporting_on_the_running_story_is_found(self):
        words = list(keywords("जेडीए ठेके में रिश्वत एसीबी जांच अधिकारी निलंबित"))
        runner = _runner(self.state_on("जेडीए ठेके में रिश्वत", words, hours_ago=6))
        fresh = [item("जेडीए ठेके में रिश्वत मामले में एसीबी जांच, अधिकारी निलंबित",
                      "पत्रिका", 1, url="https://ex/n1")]
        self.assertIsNotNone(runner.running_cluster(fresh, runner.state["lead"]))

    def test_evidence_the_page_already_published_is_not_new_reporting(self):
        """Rewriting the page with what it already printed churns the timeline
        for nothing."""
        words = list(keywords("जेडीए ठेके में रिश्वत एसीबी जांच अधिकारी निलंबित"))
        runner = _runner(self.state_on("जेडीए ठेके में रिश्वत", words, hours_ago=0.5))
        old = [item("जेडीए ठेके में रिश्वत मामले में एसीबी जांच, अधिकारी निलंबित",
                    "पत्रिका", 2, url="https://ex/n2")]
        self.assertIsNone(runner.running_cluster(old, runner.state["lead"]))

    def test_an_unrelated_story_is_not_the_running_one(self):
        words = list(keywords("जेडीए ठेके में रिश्वत एसीबी जांच"))
        runner = _runner(self.state_on("जेडीए ठेके में रिश्वत", words, hours_ago=6))
        other = [item("जयपुर में क्रिकेट टूर्नामेंट का फाइनल मुकाबला खेला गया",
                      "भास्कर", 1, url="https://ex/n3")]
        self.assertIsNone(runner.running_cluster(other, runner.state["lead"]))

    def test_a_legacy_filler_lead_is_held_not_developed(self):
        """State written before the filler path was removed. Filler is not this
        page's beat, so it is held until a real story displaces it."""
        with tempfile.TemporaryDirectory() as tmp:
            runner = pipeline.Runner(out_root=tmp)
            runner.state = support.sample_state()
            runner.state["lead"]["general"] = True
            runner.state["lead"]["beat"] = "breaking"
            outcome = runner.continue_lead([])
            self.assertFalse(outcome.published)
            self.assertIn("holding the page", outcome.reason)

    def test_no_new_reporting_keeps_the_last_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = pipeline.Runner(out_root=tmp)
            runner.state = support.sample_state()
            outcome = runner.continue_lead([
                item("जयपुर में क्रिकेट का फाइनल", "भास्कर", 1, url="https://ex/n4")])
            self.assertFalse(outcome.published)
            self.assertIn("no new reporting", outcome.reason)


class NoFillerPathTest(unittest.TestCase):
    """The filler lead and its neutral write-up mode are gone, not disabled."""

    def test_the_filler_picker_is_gone(self):
        self.assertFalse(hasattr(pipeline.Runner, "_filler_pick"))

    def test_there_is_no_fallback_beat_to_publish_under(self):
        self.assertFalse(hasattr(config, "FALLBACK_BEAT"))

    def test_there_is_no_neutral_write_up_prompt(self):
        self.assertFalse(hasattr(prompts, "GENERAL_SYSTEM"))
        self.assertFalse(hasattr(prompts, "general_user"))

    def test_there_is_no_beat_enum_to_smuggle_a_soft_story_through(self):
        """The gate is the editor's own verdict now, not membership of a tuple.
        A beat is free text and decides nothing, so there is no list to add
        "breaking" to."""
        self.assertFalse(hasattr(config, "BEATS"))
        self.assertIn("against_state", prompts.EDITOR_SCHEMA["required"])
        self.assertNotIn("enum", prompts.EDITOR_SCHEMA["properties"]["beat"])


class RolloverBookkeepingTest(unittest.TestCase):
    """A rollover whose replacement fails to write must leave no trace.

    retire_lead used to run before the writer, so every failed rollover logged
    the live story as ended — the constables story sat in story_log five times
    while it was still the page."""

    def test_a_failed_rollover_does_not_retire_the_live_story(self):
        import json
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            groq = Path(tmp) / "groq"
            groq.mkdir()
            shutil.copy(support.GROQ / "editor.json", groq / "editor.json")
            shutil.copy(support.GROQ / "writer_hallucinated.json",
                        groq / "writer.json")
            runner = pipeline.Runner(out_root=Path(tmp) / "out",
                                     offline_dir=str(support.FEEDS),
                                     groq_fixtures=str(groq), log=lambda *_: None)
            runner.state = support.sample_state(hours_ago=30)
            before = json.dumps(runner.state["lead"], sort_keys=True)

            outcome = runner.run_live()

            self.assertFalse(outcome.published)
            self.assertEqual(runner.state["story_log"], [])
            self.assertEqual(json.dumps(runner.state["lead"], sort_keys=True), before)


class ComposeHistoryTest(unittest.TestCase):
    """History is the SAME story's published timeline, or nothing."""

    def _runner(self):
        calls: list[dict] = []
        runner = pipeline.Runner(offline_dir=str(support.FEEDS), log=lambda *_: None)
        runner.state = support.sample_state()
        runner.groq.resolve_model = lambda *a, **k: "test-model"

        def chat(**kwargs):
            calls.append(kwargs)
            return payload()

        runner.groq.chat = chat
        return runner, calls

    def _cluster(self):
        return clustering.Cluster(items=[
            item("जेडीए अधिकारियों पर रिश्वत का आरोप, जाँच शुरू",
                 "राजस्थान पत्रिका", 2, url="https://ex/h1")])

    def test_a_rollover_is_written_without_the_old_story_timeline(self):
        runner, calls = self._runner()
        runner.compose(self._cluster(), [], "corruption", "why")
        self.assertNotIn("पहले से प्रकाशित घटनाक्रम", calls[0]["user"])

    def test_a_continuation_is_written_with_its_own_timeline(self):
        runner, calls = self._runner()
        runner.compose(self._cluster(), [], "corruption", "why",
                       history=runner.state["lead"]["developments"])
        self.assertIn("पहले से प्रकाशित घटनाक्रम", calls[0]["user"])
