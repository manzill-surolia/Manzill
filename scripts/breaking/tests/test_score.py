"""The accountability heuristic — what the page can and cannot see.

The scorer is the only stage that runs on every candidate on every run, and the
only one that still works when Groq is unreachable. Two properties matter most:
it must recognise the state harming a citizen as the beat, and it must not
mistake an ordinary crime report for one just because a policeman is quoted in
it. Those are the same sentence minus the actor, so they are tested together.
"""

from __future__ import annotations

import unittest

from breaking import config, score


class StateHarmTest(unittest.TestCase):
    """Harm caused by a state instrument is the beat; harm alone is not."""

    JEEP = "पुलिस जीप ने स्कूटी सवार दो युवतियों को मारी टक्कर, जयपुर रेफर"

    def test_a_state_vehicle_injuring_citizens_clears_the_lead_bar(self):
        self.assertGreaterEqual(score.score_text(self.JEEP), 30)

    def test_it_outranks_a_routine_civic_notice(self):
        notice = ("अकलेरा में ओबीसी महिला की होगी पालिकाध्यक्ष: मनोहरथाना सीट "
                  "अनारक्षित रखी गई, जयपुर में निकली लॉटरी")
        self.assertGreater(score.score_text(self.JEEP), score.score_text(notice))

    def test_the_same_harm_without_a_state_actor_scores_nothing(self):
        private = "जयपुर में स्कूटी सवार दो युवतियों को टक्कर, दोनों घायल"
        self.assertEqual(score.score_text(private), 0)

    def test_a_policeman_merely_registering_a_case_is_not_state_harm(self):
        """The commonest sentence on the wire. If naming any institution were
        enough, every road death in Rajasthan would read as accountability."""
        routine = "जयपुर में सड़क हादसे में एक की मौत, पुलिस ने मामला दर्ज किया"
        self.assertLess(score.score_text(routine), 30)

    def test_custodial_harm_still_scores_far_above_the_bar(self):
        custodial = "जयपुर में पुलिस हिरासत में युवक की मौत, परिजनों का प्रदर्शन"
        self.assertGreaterEqual(score.score_text(custodial), 50)


class BeatDerivationTest(unittest.TestCase):
    """The fallback path needs the real beat, not a hardcoded one."""

    def test_each_beat_is_derivable_from_its_own_vocabulary(self):
        cases = {
            "corruption": "नगर निगम के ठेके में भ्रष्टाचार, रिश्वत मांगने का आरोप",
            "state_excess": "जयपुर में प्रदर्शनकारियों पर पुलिस का लाठीचार्ज",
            "negligence": "जेडीए की लापरवाही से निर्माण में हादसा, जांच के आदेश",
            "citizen_demand": "जयपुर में किसानों का धरना और चक्काजाम, सरकार से मांग",
            "service_failure": "जयपुर में जलभराव और सीवर जाम से लोग परेशान, निगम मौन",
            "oversight": "हाईकोर्ट की फटकार, नगर निगम को अवमानना नोटिस",
        }
        for expected, headline in cases.items():
            with self.subTest(beat=expected):
                self.assertEqual(score.beat_for(headline), expected)

    def test_every_derived_beat_is_one_the_gate_accepts(self):
        for headline in ("नगर निगम में रिश्वत का आरोप",
                         "पुलिस जीप ने राहगीर को मारी टक्कर",
                         "बिजली कटौती और पेयजल संकट से जनता परेशान"):
            with self.subTest(headline=headline):
                self.assertIn(score.beat_for(headline), config.BEATS)

    def test_a_story_with_no_accountability_vocabulary_has_no_beat(self):
        self.assertIsNone(score.beat_for("जयपुर में आज हल्की बारिश, मौसम सुहावना"))


class RegressionTest(unittest.TestCase):
    """Restructuring the dictionary must not move any existing score."""

    # Captured from the scorer before _ACCOUNTABILITY was split by beat.
    KNOWN = {
        "राज्य ने टाइल कार्यकर्ता की सुरक्षा में लापरवाही, ठेकेदार पर हत्या का मामला": 18,
        "ट्रैप कार्रवाई फेल, अब एसीबी में केस दर्ज: एडीएम के रीडर व वरिष्ठ सहायक ने "
        "फैसला पक्ष में सुनाने के नाम पर रिश्वत": 22,
        "बिजली कटौती से परेशान सांसद से की शिकायत": 10,
        "अकलेरा में ओबीसी महिला की होगी पालिकाध्यक्ष: मनोहरथाना सीट अनारक्षित रखी "
        "गई, जयपुर में निकली लॉटरी": 8,
    }

    def test_existing_headlines_score_exactly_as_before(self):
        for headline, expected in self.KNOWN.items():
            with self.subTest(headline=headline[:40]):
                self.assertEqual(score.score_text(headline), expected)

    def test_promotional_copy_is_still_filtered(self):
        self.assertEqual(score.score_text("मंत्री ने किया नए पुल का उद्घाटन"), 0)


if __name__ == "__main__":
    unittest.main()
