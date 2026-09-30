"""The anti-fabrication guardrails.

These are the tests that matter most: they are what stands between "a model
wrote something plausible" and "a page asserts a thing about named public
officials that no source ever reported".
"""

from __future__ import annotations

import unittest

from breaking import config, hindi, validate

from . import support


class ValidationBaseTest(unittest.TestCase):
    def setUp(self):
        self.evidence, self.others = support.lead_evidence()


class GoodResponseTest(ValidationBaseTest):
    def test_a_well_sourced_response_survives_intact(self):
        story, report = validate.validate_story(
            support.groq_fixture("writer"), self.evidence, self.others)
        self.assertIsNotNone(story, report.fatal)
        self.assertEqual(report.dropped, 0, report.summary())
        self.assertGreaterEqual(len(story["key_facts"]), config.MIN_FACTS)
        self.assertGreaterEqual(len(story["developments"]), config.MIN_DEVELOPMENTS)
        self.assertTrue(all(q.endswith("?")
                            for q in story["accountability_questions"]))

    def test_every_surviving_claim_carries_a_citation(self):
        story, _ = validate.validate_story(
            support.groq_fixture("writer"), self.evidence, self.others)
        for item in story["key_facts"] + story["developments"]:
            self.assertTrue(item["evidence_ids"], item)
            for index in item["evidence_ids"]:
                self.assertLess(index, len(self.evidence))


class HallucinationTest(ValidationBaseTest):
    def test_invented_numbers_in_the_headline_reject_the_run(self):
        story, report = validate.validate_story(
            support.groq_fixture("writer_hallucinated"), self.evidence, self.others)
        self.assertIsNone(story)
        self.assertIn("uncited number", report.fatal)

    def test_invented_numbers_and_bad_citations_drop_individual_facts(self):
        story, report = validate.validate_story(
            support.groq_fixture("writer_bad_facts"), self.evidence, self.others)
        # Three of four facts are unsupported, so the yield floor rejects the
        # whole response rather than publishing the one that survived.
        self.assertIsNone(story)
        self.assertTrue(report.dropped >= 3, report.summary())
        joined = " ".join(report.reasons)
        self.assertIn("uncited number", joined)
        self.assertIn("no usable citation", joined)

    def test_a_fact_with_no_evidence_ids_is_dropped(self):
        report = validate.Report()
        kept = validate.clean_items(
            [{"text": "यह तथ्य किसी स्रोत से नहीं आया है", "evidence_ids": []}],
            self.evidence, report, kind="fact")
        self.assertEqual(kept, [])
        self.assertEqual(report.dropped, 1)

    def test_an_out_of_range_citation_is_dropped(self):
        report = validate.Report()
        kept = validate.clean_items(
            [{"text": "यह तथ्य मौजूद न होने वाले स्रोत का हवाला देता है",
              "evidence_ids": [99]}], self.evidence, report, kind="fact")
        self.assertEqual(kept, [])

    def test_a_supported_number_is_allowed_through(self):
        report = validate.Report()
        kept = validate.clean_items(
            [{"text": "शिकायतकर्ता से 50 हजार रुपये मांगे गए थे",
              "evidence_ids": [0]}], self.evidence, report, kind="fact")
        self.assertEqual(len(kept), 1, report.summary())

    def test_an_invented_rupee_amount_is_dropped(self):
        report = validate.Report()
        kept = validate.clean_items(
            [{"text": "मामले में 12 करोड़ रुपये की हेराफेरी सामने आई",
              "evidence_ids": [0]}], self.evidence, report, kind="fact")
        self.assertEqual(kept, [])


class CardHindiTest(unittest.TestCase):
    """A card is Hindi-only, and its link is kept whenever any Hindi text exists.

    Uses an English-titled source so the fallback chain must go past the source's
    own headline (which, for the Hindi fixtures, would otherwise win first)."""

    def english_source(self):
        from breaking import feeds
        from breaking.util import now_utc
        return [feeds.Item(title="Police lathi-charge protesters in Jaipur",
                           url="https://example.com/a", summary="",
                           outlet="randomblog.xyz", published=now_utc(), key="e0")]

    def test_a_latin_title_never_survives(self):
        cards = validate.clean_cards(
            [{"id": 0, "title": "Police lathi-charge in Jaipur", "summary": ""}],
            self.english_source(), validate.Report())
        self.assertTrue(all(validate.is_hindi_only(c["title"]) for c in cards),
                        [c["title"] for c in cards])

    def test_a_latin_title_falls_back_to_the_hindi_summary(self):
        # The card (and its link) is kept: the Hindi summary becomes the title
        # rather than dropping the source.
        cards = validate.clean_cards(
            [{"id": 0, "title": "Some English Headline",
              "summary": "पुलिस ने प्रदर्शनकारियों पर लाठीचार्ज किया"}],
            self.english_source(), validate.Report())
        self.assertEqual(len(cards), 1)
        self.assertTrue(validate.is_hindi_only(cards[0]["title"]))
        self.assertIn("लाठीचार्ज", cards[0]["title"])

    def test_a_domain_inside_a_summary_is_converted(self):
        cards = validate.clean_cards(
            [{"id": 0, "title": "English only headline",
              "summary": "firstindia.co.in ने बताया कि कार्रवाई हुई"}],
            self.english_source(), validate.Report())
        self.assertEqual(len(cards), 1)
        self.assertIn("फ़र्स्ट इंडिया", cards[0]["title"])
        self.assertTrue(validate.is_hindi_only(cards[0]["title"]))

    def test_the_source_own_hindi_headline_is_preferred_over_the_summary(self):
        from breaking import feeds
        from breaking.util import now_utc
        hindi_src = [feeds.Item(title="जेडीए अधिकारी रिश्वत लेते गिरफ्तार",
                                url="https://example.com/b", summary="",
                                outlet="पत्रिका", published=now_utc(), key="e1")]
        cards = validate.clean_cards(
            [{"id": 0, "title": "English rewrite failed",
              "summary": "एक अलग हिंदी सारांश"}], hindi_src, validate.Report())
        self.assertIn("रिश्वत", cards[0]["title"])   # the headline, not the summary


class AttributionTest(ValidationBaseTest):
    def test_an_unattributed_allegation_rejects_the_whole_response(self):
        story, report = validate.validate_story(
            support.groq_fixture("writer_unattributed"), self.evidence, self.others)
        self.assertIsNone(story)
        self.assertIn("unattributed allegation", report.fatal)

    def test_an_attributed_allegation_is_fine(self):
        self.assertIsNone(validate.check_attribution(
            "एसीबी के अनुसार अधिकारियों ने रिश्वत ली।"))

    def test_a_bare_allegation_is_caught(self):
        self.assertIsNotNone(validate.check_attribution(
            "अधिकारियों ने रिश्वत ली और पूरा विभाग भ्रष्टाचार में डूबा है।"))

    def test_prose_without_allegations_needs_no_attribution(self):
        self.assertIsNone(validate.check_attribution(
            "सड़क पर जलभराव के कारण यातायात प्रभावित रहा।"))
    def test_the_full_sentence_is_kept_for_the_retry_pass(self):
        # `fatal` is clipped to 120 chars for the log line, and the clip lands
        # squarely on the verb that decides _attributed_by_subject — so the
        # untruncated sentence has to survive somewhere or neither the retry
        # prompt nor a human reading the run log can see what actually failed.
        long_sentence = ("जयपुर विकास प्राधिकरण के अनुभाग में तैनात बाबू और उनके सहयोगी "
                         "कर्मचारियों को लेकर शिकायत सामने आई है जिसमें बताया गया कि "
                         "पट्टा जारी करने के बदले भ्रष्टाचार किया गया।")
        self.assertGreater(len(long_sentence), 120)
        story, report = validate.validate_story(
            {**support.groq_fixture("writer"), "analysis": long_sentence},
            self.evidence, self.others)

        self.assertIsNone(story)
        self.assertEqual(report.unattributed, long_sentence)
        self.assertLess(len(report.fatal), len(long_sentence))

    def test_check_attribution_does_not_truncate(self):
        sentence = ("नगर निगम के ठेके में अनियमितता हुई और भुगतान रोक दिया गया, "
                    "जिसकी जानकारी अब तक किसी को औपचारिक रूप से नहीं दी गई है यह "
                    "बात अपने आप में गंभीर मानी जा रही है।")
        self.assertGreater(len(sentence), 120)
        self.assertEqual(validate.check_attribution(sentence), sentence)

    def test_unattributed_is_empty_when_the_rejection_is_something_else(self):
        story, report = validate.validate_story(
            {**support.groq_fixture("writer"), "lead_headline": "छोटा"},
            self.evidence, self.others)
        self.assertIsNone(story)
        self.assertEqual(report.unattributed, "")



class QuestionTest(ValidationBaseTest):
    def test_declarative_demands_are_dropped_from_the_questions(self):
        story, report = validate.validate_story(
            support.groq_fixture("writer_declarative_questions"),
            self.evidence, self.others)
        self.assertIsNotNone(story, report.fatal)
        kept = story["accountability_questions"]
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0].endswith("?"))
        # The page's edge is allowed to be sharp, but only as interrogation.
        self.assertNotIn("भंग कर देना चाहिए", " ".join(kept))

    def test_questions_must_be_interrogative(self):
        report = validate.Report()
        kept = validate.clean_questions(
            ["यह पूरी तरह गलत है।", "जांच रिपोर्ट कब आएगी?"], report)
        self.assertEqual(kept, ["जांच रिपोर्ट कब आएगी?"])


class TailTest(ValidationBaseTest):
    def test_a_truncated_response_is_detected_and_repaired(self):
        story, report = validate.validate_story(
            support.groq_fixture("writer_truncated"), self.evidence, self.others)
        self.assertIsNotNone(story, report.fatal)
        self.assertTrue(validate.needs_tail(story))

        repaired = validate.merge_tail(
            story, support.groq_fixture("tail"), report)
        self.assertFalse(validate.needs_tail(repaired))
        self.assertGreaterEqual(len(repaired["accountability_questions"]),
                                config.MIN_QUESTIONS)
        self.assertTrue(repaired["what_next"])


class GeneralModeTest(ValidationBaseTest):
    def test_general_mode_allows_a_single_development(self):
        payload = dict(support.groq_fixture("writer"))
        payload["developments"] = payload["developments"][:1]
        strict, _ = validate.validate_story(payload, self.evidence, self.others)
        self.assertIsNone(strict)   # below MIN_DEVELOPMENTS
        general, report = validate.validate_story(
            payload, self.evidence, self.others, general=True)
        self.assertIsNotNone(general, report.fatal)
        # Anti-fabrication guards still run even in filler mode.
        self.assertGreaterEqual(len(general["key_facts"]), config.MIN_FACTS)


class MalformedTest(ValidationBaseTest):
    def test_a_non_object_response_is_rejected(self):
        story, report = validate.validate_story(["nope"], self.evidence, self.others)
        self.assertIsNone(story)
        self.assertIn("not a JSON object", report.fatal)

    def test_an_empty_response_is_rejected(self):
        story, report = validate.validate_story({}, self.evidence, self.others)
        self.assertIsNone(story)
        self.assertIn("headline", report.fatal)

    def test_a_stub_write_up_is_rejected(self):
        payload = dict(support.groq_fixture("writer"), analysis="बहुत छोटा।")
        story, report = validate.validate_story(payload, self.evidence, self.others)
        self.assertIsNone(story)
        self.assertIn("too short", report.fatal)


class HindiOnlyItemTest(ValidationBaseTest):
    """An outlet the Hindi harness cannot convert must cost one item, never the
    whole run — the defect behind issue #99, where such a step reached the
    timeline and the publish-time guard raised."""

    # Deliberately absent from HINDI_SOURCE: the point is an outlet the harness
    # cannot convert. Asserted below, so adding it to the map cannot quietly
    # turn these tests into no-ops.
    OUTLET = "Kotputli Herald"
    LATIN = f"{OUTLET} ने बताया कि स्थानांतरण आदेश जारी हुए"

    def test_the_fixture_outlet_really_is_unknown(self):
        self.assertNotIn(self.OUTLET.lower(), hindi.HINDI_SOURCE)
        self.assertFalse(hindi.is_hindi_only(hindi.enforce_hindi(self.LATIN)))

    def test_a_development_quoting_an_unknown_latin_outlet_is_dropped(self):
        report = validate.Report()
        kept = validate.clean_items([{"text": self.LATIN, "evidence_ids": [0]}],
                                    self.evidence, report, kind="development")
        self.assertEqual(kept, [])
        self.assertTrue(any("Latin" in r for r in report.reasons), report.reasons)

    def test_a_key_fact_in_latin_is_dropped_too(self):
        report = validate.Report()
        kept = validate.clean_items([{"text": self.LATIN, "evidence_ids": [0]}],
                                    self.evidence, report, kind="fact")
        self.assertEqual(kept, [])

    def test_a_clean_hindi_development_still_survives(self):
        report = validate.Report()
        kept = validate.clean_items(
            [{"text": "एसीबी ने दोनों को हिरासत में लिया", "evidence_ids": [0]}],
            self.evidence, report, kind="development")
        self.assertEqual(len(kept), 1)

    def test_an_all_latin_response_is_rejected_rather_than_raising(self):
        # The run keeps the last page and exits 0; it does not fail the workflow.
        payload = dict(support.groq_fixture("writer"),
                       developments=[{"text": self.LATIN, "evidence_ids": [0]}])
        story, report = validate.validate_story(payload, self.evidence, self.others)
        self.assertIsNone(story)
        self.assertTrue(report.fatal)


if __name__ == "__main__":
    unittest.main()


class AttributionBySubjectTest(unittest.TestCase):
    """A named public body performing an official act IS the attribution.

    The guard exists to stop the page asserting wrongdoing on its own authority.
    It was reading "एसीबी ने … गिरफ्तार किया" as exactly that, because the
    sentence carries an offence word and no relay phrase — so the stories the
    page exists to publish were the ones it threw away.
    """

    ATTRIBUTED = [
        "राजस्थान एंटी-करप्शन ब्यूरो ने चार पुलिसकर्मियों को रिश्वत लेते गिरफ्तार किया।",
        "एसीबी ने ट्रैप कार्रवाई कर आरोपी को रिश्वत लेते पकड़ा।",
        "श्रम विभाग ने लापरवाही की जांच के आदेश दिए।",
        "नगर निगम ने ठेकेदार के खिलाफ अनियमितता पर मामला दर्ज कराया।",
        "कलेक्टर ने लापरवाही पर दो अधिकारियों को निलंबित किया।",
        "पुलिस ने भ्रष्टाचार के आरोप में एफआईआर दर्ज की।",
    ]

    UNATTRIBUTED = [
        # No actor and no source: the newsroom asserting wrongdoing itself.
        "ठेकेदार ने रिश्वत ली।",
        "अधिकारियों की मिलीभगत से घोटाला हुआ।",
        # A private party, using the same offence vocabulary.
        "दुकानदार ने ग्राहक से धोखाधड़ी की।",
    ]

    def test_an_agency_acting_counts_as_attributed(self):
        for sentence in self.ATTRIBUTED:
            with self.subTest(sentence=sentence[:48]):
                self.assertIsNone(validate.check_attribution(sentence))

    def test_an_actorless_allegation_is_still_rejected(self):
        for sentence in self.UNATTRIBUTED:
            with self.subTest(sentence=sentence[:48]):
                self.assertIsNotNone(validate.check_attribution(sentence))

    def test_relayed_attribution_still_works(self):
        self.assertIsNone(validate.check_attribution(
            "एसीबी के अनुसार, आरोपी को रिश्वत लेते पकड़ा गया।"))

    def test_an_institution_without_an_official_act_is_not_attribution(self):
        """Naming a department is not sourcing. The act is what makes it a
        report rather than a claim."""
        self.assertIsNotNone(validate.check_attribution(
            "नगर निगम में बड़े पैमाने पर भ्रष्टाचार फैला हुआ है।"))

class UncitedNumberIsDiagnosableTest(unittest.TestCase):
    """Two runs died on "uncited number" in one morning and neither could be
    diagnosed, because the log named the figure and not the sentence. Without
    the sentence there is no telling a fabricated amount from a real one the
    matcher could not find."""

    def test_the_offending_sentence_is_captured(self):
        report = validate.Report()
        analysis = ("नगर निगम ने सफाई का काम शुरू किया। "
                    "रिपोर्ट के अनुसार ठेके में 25 लाख रुपये की अनियमितता मिली। "
                    "जांच के आदेश दिए गए।")
        bad = validate.unsupported_claim(analysis, "नगर निगम सफाई ठेका जांच")
        self.assertIsNotNone(bad, "25 is not in the source")
        report.uncited = validate._sentence_with(analysis, bad) or analysis
        self.assertIn("25 लाख", report.uncited)
        self.assertNotIn("सफाई का काम शुरू", report.uncited,
                         "only the offending sentence, not the whole write-up")

    def test_a_sentence_split_on_the_danda(self):
        """The writer ends sentences with ।, not a full stop."""
        self.assertEqual(
            validate._sentence_with("पहला वाक्य। दूसरे में 25 है।", "25"),
            "दूसरे में 25 है।")

    def test_no_match_falls_back_rather_than_losing_the_evidence(self):
        self.assertEqual(validate._sentence_with("कोई अंक नहीं।", "25"), "")



class RealRejectionCorpusTest(unittest.TestCase):
    """The sentences that froze /breaking on the constables story for 61 hours.

    Six rollovers and two continuations were rejected between 28 and 30 Sep;
    most were the guard misreading a sourced sentence. Each is replayed here with
    what validation must now do — and the controls beside them are the cases the
    fixes must NOT let through, so a loosening shows up as a failure here.
    """

    @classmethod
    def setUpClass(cls):
        import json
        path = support.FIXTURES / "rejections" / "real_2026_09.json"
        cls.corpus = json.loads(path.read_text(encoding="utf-8"))

    def test_attribution(self):
        for case in self.corpus["attribution"]:
            with self.subTest(run=case["run"], text=case["text"][:48]):
                flagged = validate.check_attribution(validate._clean(case["text"]))
                if case["expect"] == "pass":
                    self.assertIsNone(flagged, case.get("why"))
                else:
                    self.assertIsNotNone(flagged, case.get("why"))

    def test_numbers(self):
        for case in self.corpus["numbers"]:
            with self.subTest(run=case["run"], text=case["text"][:48]):
                bad = validate.unsupported_claim(validate._clean(case["text"]),
                                                 case["source"])
                if case["expect"] == "pass":
                    self.assertIsNone(bad, case.get("why"))
                else:
                    self.assertIsNotNone(bad, case.get("why"))

    def test_history(self):
        for case in self.corpus["history"]:
            with self.subTest(run=case["run"]):
                support_text = validate._history_text(case["history"])
                self.assertIsNotNone(validate.unsupported_claim(case["text"], ""),
                                     "without history the date is unsupported")
                self.assertIsNone(validate.unsupported_claim(case["text"],
                                                             support_text))


class NumberNotationTest(unittest.TestCase):
    """The same amount in another notation is the same amount; nothing else is."""

    def supported(self, text, source):
        return validate.unsupported_claim(text, source) is None

    def test_grouping_and_scale_words_are_one_value(self):
        self.assertTrue(self.supported("5,000 रुपये", "5 हजार की रिश्वत"))
        self.assertTrue(self.supported("5,000 रुपये", "5 हज़ार की रिश्वत"))
        self.assertTrue(self.supported("5,000 रुपये", "Rs 5000 bribe"))
        self.assertTrue(self.supported("5 हजार रुपये", "Rs 5,000 bribe"))
        self.assertTrue(self.supported("2,00,000 रुपये", "2 लाख रुपये"))
        self.assertTrue(self.supported("1.5 करोड़ रुपये", "Rs 1.5 crore"))
        self.assertTrue(self.supported("१५ लाख रुपये", "15 lakh"))

    def test_a_different_amount_still_fails(self):
        self.assertFalse(self.supported("50,000 रुपये", "5 हजार की रिश्वत"))
        self.assertFalse(self.supported("20,000 रुपये", "2 हजार की रिश्वत"))
        self.assertFalse(self.supported("25 लाख रुपये", "नगर निगम ठेका"))

    def test_it_is_never_stricter_than_the_old_digit_rule(self):
        # Anything the original rule accepted is still accepted.
        self.assertTrue(self.supported("रात 10:20 बजे", "10:20 बजे"))
        self.assertTrue(self.supported("2.5 घंटे", "कुछ घंटे"))   # trivial runs
        self.assertTrue(self.supported("दो-तीन दिन में 3 बार", ""))

    def test_the_offending_number_is_reported_as_written(self):
        self.assertEqual(validate.unsupported_claim("50,000 रुपये", "5 हजार"),
                         "50,000")
        self.assertEqual(validate._sentence_with(
            "पहला वाक्य। इसमें ५०,००० रुपये हैं।", "50,000"), "इसमें ५०,००० रुपये हैं।")

    def test_a_list_is_not_read_as_one_grouped_number(self):
        # "31,45" ends in a two-digit group, so it is two numbers, not 3145.
        self.assertEqual(validate.unsupported_claim("वार्ड 31,45 में", "कुल 3145"),
                         "31")


class CitationStripTest(unittest.TestCase):
    def test_leaked_evidence_ids_are_removed(self):
        self.assertEqual(
            validate.strip_citations("भास्कर के दो लेखों (स्रोत 0, 1) के अनुसार, दो सस्पेंड।"),
            "भास्कर के दो लेखों के अनुसार, दो सस्पेंड।")
        self.assertEqual(validate.strip_citations("पुलिस ने बताया [0]।"),
                         "पुलिस ने बताया।")
        self.assertEqual(validate.strip_citations("दो लेख (स्रोत [2] और [3]) में"),
                         "दो लेख में")

    def test_ordinary_parentheses_are_left_alone(self):
        for text in ("युवक (25) घायल हुआ।", "आईपीसी (धारा 420) में मामला।"):
            with self.subTest(text=text):
                self.assertEqual(validate.strip_citations(text), text)

    def test_a_published_story_never_carries_them(self):
        evidence, others = support.lead_evidence()
        payload = dict(support.groq_fixture("writer"))
        payload["analysis"] = payload["analysis"] + " यह जानकारी (स्रोत 0) से मिली।"
        story, report = validate.validate_story(payload, evidence, others)
        self.assertIsNotNone(story, report.fatal)
        self.assertNotIn("स्रोत 0", story["analysis"])


class HistorySupportTest(ValidationBaseTest):
    def test_a_date_from_the_published_timeline_supports_the_write_up(self):
        payload = dict(support.groq_fixture("writer"))
        payload["analysis"] = (payload["analysis"]
                               + " 17 सितंबर को पहली शिकायत दर्ज हुई थी।")
        rejected, report = validate.validate_story(payload, self.evidence, self.others)
        self.assertIsNone(rejected)
        self.assertIn("uncited number (17)", report.fatal)
        history = [{"text": "17 सितंबर को पहली शिकायत दर्ज हुई।",
                    "at": "2026-09-17T06:00:00+00:00"}]
        story, report = validate.validate_story(payload, self.evidence, self.others,
                                                history=history)
        self.assertIsNotNone(story, report.fatal)


class EvidenceSizedFloorTest(ValidationBaseTest):
    def test_a_single_report_needs_only_one_development(self):
        payload = dict(support.groq_fixture("writer"))
        payload["developments"] = [
            dict(payload["developments"][0], evidence_ids=[0])]
        for fact in payload["key_facts"]:
            fact["evidence_ids"] = [0]
        many, _ = validate.validate_story(payload, self.evidence, self.others)
        self.assertIsNone(many, "several reports still need MIN_DEVELOPMENTS")
        one, report = validate.validate_story(payload, self.evidence[:1], self.others)
        self.assertIsNotNone(one, report.fatal)
