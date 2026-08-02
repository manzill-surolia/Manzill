#!/usr/bin/env python3
"""Regression tests for the /breaking page contract and the Hindi sanitiser it backstops.

    python -m unittest discover -s breaking -p 'test_*.py' -v

No third-party runner and no packaging: the modules under test are loaded by path with the same
`importlib.util.spec_from_file_location` dance `check_page.py` uses, so these run from any cwd.

The cases marked "9bff1fb" are the real published payload from that commit, inlined verbatim. Two
tests are load-bearing beyond their own assertions:

  * `TestToHindi.test_mapped_acronyms_survive` — the annihilation guard's blast radius. If the guard
    ever starts blanking a Latin-only-but-mappable field, the ENTIRE page empties and the generator
    silently degrades to the holding page. This is the test that catches that.
  * `TestAntiFreeze` — a FAIL rule that fires on a legitimate page is worse than the bug it guards,
    because the workflow just skips its commit step and /breaking quietly serves a stale story. These
    tests replay every page the repo has ever committed plus the Groq-down holding page, and are what
    keep a future contract rule honest.
"""
from __future__ import annotations

import glob
import importlib.util
import re
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load(name: str, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, _HERE / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bn = _load("build_breaking_news.py", "bn_under_test")

# Patch the module that OWNS a name, not the re-export. `build_breaking_news` does
# `from newsgen.groq import classify_model`, which binds the name in that module only — rebinding it
# there is invisible to groq_editor(), which resolves classify_model in its own globals. Reads work
# through either name; writes have to go to the owner.
from newsgen import groq as bn_groq, render as bn_render  # noqa: E402
pc = _load("page_contract.py", "pc_under_test")

# The pre-existing single-paragraph rule, which predates the dated snapshots from 21-28 July: those
# pages were rendered when a multi-paragraph body was still legal, and the CURRENT check_page.py
# already rejects them. Excluded from the historical sweep so it measures only the NEW rules.
PREEXISTING_RULES = {"BODY_SHAPE"}


def fails(html_text: str, exclude: set[str] = frozenset()) -> list:
    return [f for f in pc.check_contract(html_text)
            if f.severity == pc.FAIL and f.rule not in exclude]


class TestToHindi(unittest.TestCase):
    """The annihilation guard: an English answer must report as empty, never as its punctuation."""

    # Verbatim from commit 9bff1fb's lead_sources_en — the titles the model echoed instead of
    # translating, and the residue each one left on the live page.
    ECHOED_ENGLISH = [
        ("NSUI student leaders protest in Jaipur for restoration of student union polls", ": #"),
        ("Social News XYZ: Jaipur protest", ":"),
        ("Jaipur Metro Phase 2 construction begins in Rajasthan", "2"),
        ("Chief Justice Ranka backs Jaipur student leader's fast", "'"),
        ("NSUI activists climb water tank demanding student union elections", ""),
        ("Asianet Newsable", ""),
    ]

    def test_english_titles_blank_out(self):
        for english, _residue in self.ECHOED_ENGLISH:
            with self.subTest(english=english):
                self.assertEqual(bn.to_hindi(english), "",
                                 "an English field must report empty so the caller can drop or fall back")

    def test_no_punctuation_residue_ever_returned(self):
        """The specific shape of the bug: a non-empty result carrying no Devanagari at all."""
        for english, _ in self.ECHOED_ENGLISH:
            out = bn.to_hindi(english)
            if out:
                self.assertRegex(out, r"[ऀ-ॿ]", f"{out!r} is punctuation/digit residue, not Hindi")

    def test_mapped_acronyms_survive(self):
        """Latin-only input that ORG_HI can translate must NOT be blanked — see module docstring."""
        self.assertEqual(bn.to_hindi("BJP"), "भाजपा")
        self.assertEqual(bn.to_hindi("NSUI"), "एनएसयूआई")
        self.assertIn("जयपुर विकास प्राधिकरण", bn.to_hindi("JDA ने कहा"))
        self.assertIn("एनएसयूआई", bn.to_hindi("NSUI कार्यकर्ताओं ने जल टैंक पर चढ़ाई की।"))

    def test_fields_without_latin_are_untouched(self):
        for value in ("2026-07-13", "10-12", "13,370", "9:32"):
            with self.subTest(value=value):
                self.assertEqual(bn.to_hindi(value), value)

    def test_hindi_with_numerals_survives(self):
        for value in ("13,370 करोड़ रुपये की लागत", "फेज‑2 का निर्माण शुरू", "41 किमी कॉरिडोर",
                      'पुलिस ने कहा, "जांच जारी है।"'):
            with self.subTest(value=value):
                self.assertEqual(bn.to_hindi(value), value)

    def test_long_hindi_keeps_stray_english_words_from_blanking_it(self):
        """A paragraph that loses a few English words must keep the paragraph."""
        out = bn.to_hindi("जयपुर में protest और rally हुई, प्रशासन ने कहा कि स्थिति नियंत्रण में है।")
        self.assertIn("प्रशासन ने कहा", out)
        self.assertNotRegex(out, r"[A-Za-z]")

    def test_existing_sanitisers_still_apply(self):
        self.assertNotIn("analysis", bn.to_hindi("जयपुर मेट्रो (analysis) शुरू"))
        self.assertEqual(bn.to_hindi("पहला पैराग्राफ — राज्य सरकार पर दबाव"), "राज्य सरकार पर दबाव")
        self.assertIn("शिलान्यास समारोह", bn.to_hindi("मुख्यमंत्री ने भूस्खलन समारोह किया"))
        self.assertIn("\n", bn.to_hindi("पहली पंक्ति\\nदूसरी पंक्ति"))

    def test_orphaned_latin_punctuation_is_trimmed(self):
        """The leading '..' visible on the live page, left behind by a stripped outlet name."""
        self.assertEqual(bn.to_hindi(".. ने रिपोर्ट किया कि हड़ताल जारी है।"),
                         "ने रिपोर्ट किया कि हड़ताल जारी है।")

    def test_sentence_ending_punctuation_is_kept(self):
        """Only the LEADING set includes '.' and ',' — a field may legitimately end with a full stop."""
        self.assertEqual(bn.to_hindi("जांच जारी है."), "जांच जारी है.")
        self.assertEqual(bn.to_hindi("प्रदर्शन हुआ।"), "प्रदर्शन हुआ।")

    def test_empty_input_passthrough(self):
        self.assertEqual(bn.to_hindi(""), "")
        self.assertEqual(bn.to_hindi(None), None)


class TestHindiSource(unittest.TestCase):
    """One outlet, three spellings from the feed — all must reach the same Devanagari name."""

    def test_domain_and_brand_forms_converge(self):
        for raw, expected in [
            ("The News Mill", "द न्यूज़ मिल"),
            ("thenewsmill.com", "द न्यूज़ मिल"),
            ("lokmattimes.com", "लोकमत"),
            ("zoomnews.in", "ज़ूम न्यूज़"),
            ("www.udaipurtimes.com", "उदयपुर टाइम्स"),
            ("India's News.Net", "इंडियाज़ न्यूज़"),
            ("Times of India", "टाइम्स ऑफ इंडिया"),
            ("timesofindia.indiatimes.com", "टाइम्स ऑफ इंडिया"),
            ("realty.economictimes.indiatimes.com", "इकोनॉमिक टाइम्स"),
            ("ABP Live English", "एबीपी लाइव"),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(bn.hindi_source(raw), expected)

    def test_unknown_outlets_stay_empty(self):
        """An unrecognised brand must never leak onto the page as Latin text."""
        for raw in ("streamlinefeed.co.ke", "Social News XYZ", "Magzter", "", None):
            with self.subTest(raw=raw):
                self.assertEqual(bn.hindi_source(raw), "")

    def test_squashed_index_has_no_conflicting_collisions(self):
        """Two brands must not squash to one key with different Devanagari names."""
        collisions = {}
        for key, value in bn.HINDI_SOURCE.items():
            collisions.setdefault(bn._squash_outlet(key), set()).add(value)
        self.assertEqual({k: v for k, v in collisions.items() if len(v) > 1}, {})


class TestSourceCardDegrade(unittest.TestCase):
    """When the title is unusable but the description is good, the card must survive."""

    def _render_state(self, tmp: Path, lead: dict, other=()):
        """Render a state into a temp dir and return the HTML."""
        bn_render.OUT_HTML = tmp / "index.html"
        bn_render.RSS_PATH = tmp / "rss.xml"
        bn_render.NEWS_SITEMAP_PATH = tmp / "sitemap.xml"
        state = {"lead": lead, "other_stories": list(other),
                 "last_updated": "2026-07-30T12:00:00+00:00",
                 "last_checked": "2026-07-30T12:00:00+00:00"}
        bn.render(state, bn.datetime(2026, 7, 30, 12, 0, tzinfo=bn.timezone.utc))
        return bn_render.OUT_HTML.read_text(encoding="utf-8")

    def setUp(self):
        self._saved = (bn_render.OUT_HTML, bn_render.RSS_PATH, bn_render.NEWS_SITEMAP_PATH)
        # A minimal but contract-valid lead; individual tests vary only the sources.
        self.lead = {
            "id": "t", "headline": "एनएसयूआई ने छात्र संघ चुनावों की मांग पर प्रदर्शन किया",
            "event_type": "protest",
            "analysis": "एनएसयूआई कार्यकर्ताओं ने छात्र संघ चुनावों की बहाली की मांग को लेकर जयपुर में "
                        "जल टैंक पर चढ़कर प्रदर्शन किया, और प्रशासन से चुनाव की तिथि घोषित करने की मांग की।",
            "key_facts": ["प्रदर्शन जयपुर में हुआ।"],
            "accountability_questions": ["चुनाव में देरी क्यों हुई?"],
            "what_next": "प्रशासन की प्रतिक्रिया अपेक्षित है।",
            "developments": [{"label": "30 जुलाई", "text": "कार्यकर्ता जल टैंक पर चढ़े और मांग दोहराई।"}],
            "sources": [],
        }

    def tearDown(self):
        bn_render.OUT_HTML, bn_render.RSS_PATH, bn_render.NEWS_SITEMAP_PATH = self._saved

    def test_blank_title_falls_back_and_keeps_the_description(self):
        import tempfile
        self.lead["sources"] = [
            {"title_hi": "", "summary_hi": "एनएसयूआई कार्यकर्ताओं ने जल टैंक पर चढ़ाई की।",
             "url": "https://news.google.com/x", "source": "The New Indian Express",
             "published": "2026-07-30T09:32:42+00:00"},
            {"title_hi": "", "summary_hi": "राजस्थान में एनएसयूआई ने चुनावों की मांग की।",
             "url": "https://news.google.com/y", "source": "Social News XYZ",
             "published": "2026-07-30T05:30:00+00:00"},
        ]
        with tempfile.TemporaryDirectory() as td:
            html_text = self._render_state(Path(td), self.lead)

        # Known outlet supplies the heading; unknown one gets the neutral fallback.
        self.assertIn("<h3>द न्यू इंडियन एक्सप्रेस</h3>", html_text)
        self.assertIn("<h3>ताज़ा रिपोर्ट</h3>", html_text)
        # Both descriptions kept — this is the content the old drop rule threw away.
        self.assertIn("जल टैंक पर चढ़ाई की।", html_text)
        self.assertIn("राजस्थान में एनएसयूआई", html_text)
        self.assertNotIn("स्रोत जुटाए जा रहे हैं", html_text)
        self.assertEqual(fails(html_text), [])

    def test_rendered_page_never_shows_a_punctuation_heading(self):
        import tempfile
        self.lead["sources"] = [
            {"title_hi": "एनएसयूआई कार्यकर्ता जल टैंक पर चढ़े", "summary_hi": "रिपोर्ट में यही बताया गया।",
             "url": "https://news.google.com/z", "source": "The News Mill",
             "published": "2026-07-30T05:30:00+00:00"},
        ]
        with tempfile.TemporaryDirectory() as td:
            html_text = self._render_state(Path(td), self.lead)
        for junk in ("<h3>:</h3>", "<h3>: #</h3>", "<h3>2</h3>", "<h3>'</h3>", "<h3></h3>"):
            self.assertNotIn(junk, html_text)

    def test_other_stories_headline_falls_back(self):
        import tempfile
        others = [{"headline": "", "summary": "जयपुर मेट्रो फेज‑2 का कार्य शुरू हुआ।",
                   "url": "https://news.google.com/m", "source": "The News Mill"}]
        with tempfile.TemporaryDirectory() as td:
            html_text = self._render_state(Path(td), self.lead, others)
        self.assertIn("यह भी ब्रेकिंग", html_text)
        self.assertIn("<h3>द न्यूज़ मिल</h3>", html_text)
        self.assertEqual(fails(html_text), [])


class TestContractRules(unittest.TestCase):
    """Each FAIL rule must actually fire on the defect it names."""

    @classmethod
    def setUpClass(cls):
        cls.good = (_HERE / "index.html").read_text(encoding="utf-8")

    def _rules(self, html_text):
        return {f.rule for f in pc.check_contract(html_text) if f.severity == pc.FAIL}

    def test_the_live_page_passes(self):
        self.assertEqual(fails(self.good), [])

    def test_junk_card_heading_is_caught(self):
        """The reported incident, reproduced: this is what commit 9bff1fb published."""
        for junk in (":", ": #", "2", "'"):
            with self.subTest(junk=junk):
                mutated = re.sub(r"<h3>[^<]+</h3>", f"<h3>{junk}</h3>", self.good, count=1)
                self.assertIn("H3_DEVANAGARI", self._rules(mutated))

    def test_english_text_is_caught(self):
        # Anchored on the timeline, which every publishable page has (TIMELINE_NONEMPTY is a FAIL
        # rule). It used to inject into <p class="desc">, which only exists when the model returned
        # source summaries — so a legitimately sparse page failed these tests rather than the rule
        # they guard. Exactly the trap AGENTS.md warns about with contract rules.
        mutated = self.good.replace('<li class="tl-item', 'Reuters reported that <li class="tl-item', 1)
        self.assertIn("NO_LATIN", self._rules(mutated))

    def test_unreplaced_template_slot_is_caught(self):
        mutated = self.good.replace("<h2>स्रोत</h2>", "<h2>स्रोत</h2>{{SOURCES}}", 1)
        self.assertIn("TEMPLATE_TOKEN", self._rules(mutated))

    def test_missing_section_is_caught(self):
        self.assertIn("SECTIONS_PRESENT", self._rules(self.good.replace("<h2>स्रोत</h2>", "<h2>x</h2>")))

    def test_section_order_is_caught(self):
        # Swap the two REQUIRED sections; the optional ones are absent whenever the model returned
        # nothing for them, which made this test depend on how rich the last render happened to be.
        mutated = self.good.replace("<h2>पूरी खबर</h2>", "<h2>ZZ</h2>", 1)
        mutated = mutated.replace("<h2>स्रोत</h2>", "<h2>स्रोत</h2><h2>पूरी खबर</h2>", 1)
        self.assertIn("SECTION_ORDER", self._rules(mutated))

    def test_backslash_in_visible_text_is_caught(self):
        mutated = self.good.replace('<li class="tl-item', '\\ <li class="tl-item', 1)
        self.assertIn("NO_BACKSLASH", self._rules(mutated))

    def test_blank_card_href_is_caught(self):
        mutated = re.sub(r'<a href="https://news\.google\.com[^"]*"', '<a href=""', self.good, count=1)
        self.assertIn("CARD_HREF", self._rules(mutated))

    def test_empty_elements_are_caught(self):
        mutated = self.good.replace('<li class="tl-item', '<h3></h3><li class="tl-item', 1)
        self.assertIn("NO_EMPTY_ELEMENTS", self._rules(mutated))

    def test_empty_timeline_is_caught(self):
        mutated = re.sub(r'<li class="tl-item[^>]*>', "<li>", self.good)
        self.assertIn("TIMELINE_NONEMPTY", self._rules(mutated))

    def test_head_and_style_are_not_scanned_for_latin(self):
        """Two traps: <head> is full of legitimate Latin, and 'empty-note' is a CSS selector."""
        body = pc.visible_body(self.good)
        self.assertNotIn("og:title", body)
        self.assertNotIn("<style", body)
        self.assertNotIn("IntersectionObserver", body)

    def test_tl_item_matching_tolerates_extra_classes(self):
        """`<li class="tl-item sev-high" …>` must still count as a timeline entry."""
        mutated = self.good.replace('class="tl-item"', 'class="tl-item sev-high"')
        self.assertNotIn("TIMELINE_NONEMPTY", self._rules(mutated))

    def test_warn_only_findings_are_never_fatal(self):
        warns = {f.rule for f in pc.check_contract(self.good) if f.severity == pc.WARN}
        self.assertEqual(warns & {f.rule for f in fails(self.good)}, set())

    def test_contract_mode_warn_downgrades_failures(self):
        import os
        mutated = re.sub(r"<h3>[^<]+</h3>", "<h3>:</h3>", self.good, count=1)
        with self.assertRaises(pc.PageContractError):
            pc.assert_page_contract(mutated)
        os.environ["BREAKING_CONTRACT_MODE"] = "warn"
        try:
            self.assertTrue(pc.assert_page_contract(mutated))  # returns findings instead of raising
        finally:
            del os.environ["BREAKING_CONTRACT_MODE"]

    def test_page_contract_error_is_a_value_error(self):
        """render() and check_page.py catch ValueError; the contract must keep fitting that."""
        self.assertTrue(issubclass(pc.PageContractError, ValueError))


class TestAntiFreeze(unittest.TestCase):
    """A FAIL that fires on a real page freezes /breaking silently. These are the guards on that."""

    def test_every_committed_snapshot_passes_the_new_rules(self):
        pages = sorted(glob.glob(str(_HERE / "2026" / "*" / "*" / "index.html")))
        if not pages:
            self.skipTest("no dated snapshots in this checkout")
        for page in pages:
            with self.subTest(page=Path(page).relative_to(_HERE).as_posix()):
                found = fails(Path(page).read_text(encoding="utf-8"), exclude=PREEXISTING_RULES)
                self.assertEqual(found, [], f"a new contract rule rejects an already-published page: {found}")

    def test_holding_page_passes(self):
        """Groq unreachable renders a deliberately sparse page — it must stay publishable, or a
        Groq outage plus a strict contract equals a permanently frozen front page."""
        import tempfile
        saved = (bn_render.OUT_HTML, bn_render.RSS_PATH, bn_render.NEWS_SITEMAP_PATH)
        try:
            with tempfile.TemporaryDirectory() as td:
                bn_render.OUT_HTML = Path(td) / "index.html"
                bn_render.RSS_PATH = Path(td) / "rss.xml"
                bn_render.NEWS_SITEMAP_PATH = Path(td) / "sitemap.xml"
                state = {"lead": bn._holding_lead(), "other_stories": [],
                         "last_updated": "2026-07-30T12:00:00+00:00",
                         "last_checked": "2026-07-30T12:00:00+00:00"}
                bn.render(state, bn.datetime(2026, 7, 30, 12, 0, tzinfo=bn.timezone.utc))
                html_text = bn_render.OUT_HTML.read_text(encoding="utf-8")
        finally:
            bn_render.OUT_HTML, bn_render.RSS_PATH, bn_render.NEWS_SITEMAP_PATH = saved
        found = fails(html_text)
        self.assertEqual(found, [], f"the holding page must remain publishable: {found}")
        # It should still be loud in the log about being thin.
        self.assertTrue([f for f in pc.check_contract(html_text) if f.severity == pc.WARN])


if __name__ == "__main__":
    unittest.main(verbosity=2)
