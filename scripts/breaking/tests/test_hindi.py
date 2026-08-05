"""The deterministic Hindi harness: outlet/domain resolution, acronym folding,
and the Latin gate that decides whether a visible string may be shown."""

from __future__ import annotations

import unittest

from breaking import hindi


class OutletTest(unittest.TestCase):
    def test_a_known_display_name_maps_to_devanagari(self):
        self.assertEqual(hindi.hindi_source("The Times of India"),
                         "टाइम्स ऑफ़ इंडिया")

    def test_a_bare_domain_maps_too(self):
        # Google News reports some outlets as a hostname; those must not surface
        # as Latin either.
        for domain, expected in (("firstindia.co.in", "फ़र्स्ट इंडिया"),
                                 ("zoomnews.in", "ज़ूम न्यूज़"),
                                 ("zeenews.india.com", "ज़ी न्यूज़"),
                                 ("Patrika News", "पत्रिका")):
            with self.subTest(domain=domain):
                self.assertEqual(hindi.hindi_source(domain), expected)

    def test_a_hostname_matches_a_display_name_by_compact_key(self):
        # "abplive.com" -> "abplive" -> the "abp live" entry.
        self.assertEqual(hindi.hindi_source("abplive.com"), "एबीपी लाइव")

    def test_an_unknown_outlet_is_returned_unchanged(self):
        self.assertEqual(hindi.hindi_source("randomblog.xyz"), "randomblog.xyz")

    def test_empty_is_empty(self):
        self.assertEqual(hindi.hindi_source(""), "")
        self.assertEqual(hindi.hindi_source(None), "")


class EnforceHindiTest(unittest.TestCase):
    def test_acronyms_are_folded_to_devanagari(self):
        self.assertEqual(hindi.enforce_hindi("ACB ने JDA अधिकारी को पकड़ा"),
                         "एसीबी ने जेडीए अधिकारी को पकड़ा")

    def test_a_devanagari_string_is_unchanged(self):
        text = "नगर निगम के ठेके में गड़बड़ी का आरोप"
        self.assertEqual(hindi.enforce_hindi(text), text)

    def test_an_outlet_run_inside_prose_is_converted(self):
        self.assertIn("टाइम्स ऑफ़ इंडिया",
                      hindi.enforce_hindi("The Times of India ने बताया"))

    def test_unmapped_latin_is_left_for_the_gate_to_catch(self):
        out = hindi.enforce_hindi("FCRA Bill and parliamentary protests")
        self.assertIn("एफसीआरए", out)          # the acronym is folded
        self.assertFalse(hindi.is_hindi_only(out))  # the English words remain


class FoldTest(unittest.TestCase):
    """Cross-script folding — how the page recognises a story it has been
    covering in Hindi when an English outlet's report wins the next cluster."""

    def test_a_hindi_token_folds_like_its_english_twin(self):
        for hindi_word, latin in (("करणी", "Karni"), ("सेना", "Sena"),
                                  ("पुलिस", "police"), ("देवराज", "Devraj"),
                                  ("कैनन", "cannon"), ("वॉटर", "water"),
                                  ("जलधारा", "jaldhara")):
            with self.subTest(word=hindi_word):
                folded = hindi.fold_token(hindi_word)
                self.assertTrue(folded)
                self.assertEqual(folded, hindi.fold_token(latin))

    def test_an_acronym_folds_across_the_script_line(self):
        # "यूजीसी" transliterates to "yujisi", which no phonetic rule brings back
        # to "ugc" — the acronym map is the only thing that can.
        self.assertEqual(hindi.fold_token("यूजीसी"), hindi.fold_token("UGC"))
        self.assertTrue(hindi.fold_token("यूजीसी"))

    def test_unrelated_words_do_not_fold_together(self):
        self.assertNotEqual(hindi.fold_token("भ्रष्टाचार"), hindi.fold_token("water"))
        self.assertNotEqual(hindi.fold_token("जलभराव"), hindi.fold_token("karni"))

    def test_a_token_too_short_to_have_a_frame_folds_to_nothing(self):
        # A one- or two-letter skeleton matches far too much to be evidence.
        for word in ("मौत", "led", "अब"):
            with self.subTest(word=word):
                self.assertEqual(hindi.fold_token(word), "")

    def test_fold_words_drops_the_empties(self):
        folded = hindi.fold_words(["करणी", "led", "", "सेना"])
        self.assertEqual(folded, {hindi.fold_token("karni"), hindi.fold_token("sena")})

    def test_is_devanagari(self):
        self.assertTrue(hindi.is_devanagari("करणी"))
        self.assertFalse(hindi.is_devanagari("karni"))
        self.assertFalse(hindi.is_devanagari(""))


class GateTest(unittest.TestCase):
    def test_pure_devanagari_passes(self):
        self.assertTrue(hindi.is_hindi_only("शिक्षकों का धरना, 3 अगस्त"))

    def test_any_latin_letter_fails(self):
        self.assertFalse(hindi.is_hindi_only("पुलिस Police कार्रवाई"))

    def test_digits_and_punctuation_are_not_latin(self):
        self.assertTrue(hindi.is_hindi_only("2.63 लाख रुपये — 51 अस्पताल"))


if __name__ == "__main__":
    unittest.main()
