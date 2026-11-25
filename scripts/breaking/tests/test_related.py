"""संबंधित खबरें and the footer sitemap.

The related section is the page pointing its reader at earlier days of the same
kind of story: a bribery arrest at the earlier bribery arrests, never at a
waterlogging story because both happened in Jaipur. The sitemap is every
/breaking page, kept current on the live page even on hours that re-render
nothing.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from unittest import mock

from breaking import config, contract, pipeline, related, render, syndicate, topics
from breaking.syndicate import ArchiveDay

from . import support

# The fixtures below reuse real dates (2026/10/01, …), and the real hand labels
# in data/topics.json would decide their topics. These tests are about the
# picking rules, so every fixture is classified from its own text instead; the
# hand labels have their own tests in test_topics.py.
_NO_LABELS = mock.patch.object(topics, "labels", lambda: {})


def setUpModule():
    _NO_LABELS.start()


def tearDownModule():
    _NO_LABELS.stop()

LEAD = {
    "headline": "एसीबी ने नगर निगम के अधिकारी को रिश्वत लेते रंगे हाथ गिरफ्तार किया",
    "analysis": ("भ्रष्टाचार निरोधक ब्यूरो के अनुसार अधिकारी ने ठेके के बिल पास करने "
                 "के बदले रिश्वत मांगी थी। एसीबी ने ट्रैप कार्रवाई कर उसे पकड़ा।"),
}


def day(slug: str, headline: str, description: str = "") -> ArchiveDay:
    return ArchiveDay(slug=slug, headline=headline, description=description,
                      date=syndicate.snapshot_date(slug))


BRIBERY = day("2026/10/01",
              "एसीबी ने पटवारी को 20 हजार रुपये की रिश्वत लेते रंगे हाथ गिरफ्तार किया",
              "भ्रष्टाचार निरोधक ब्यूरो ने ट्रैप कार्रवाई में पटवारी को पकड़ा।")
BRIBERY_NEXT_DAY = day("2026/10/02",
                       "एसीबी ने पटवारी को 20 हजार रुपये की रिश्वत लेते रंगे हाथ "
                       "गिरफ्तार किया, जांच जारी",
                       "भ्रष्टाचार निरोधक ब्यूरो ने ट्रैप कार्रवाई में पटवारी को पकड़ा।")
SCAM = day("2026/09/20", "जल जीवन मिशन घोटाले में पूर्व मंत्री पर भ्रष्टाचार का मुकदमा",
           "भ्रष्टाचार के आरोप में अभियोजन की मंजूरी दी गई।")
WATERLOGGING = day("2026/09/15", "बारिश के बाद शहर में जलभराव, यातायात घंटों ठप",
                   "निचले इलाकों में पानी भर गया।")
ASSEMBLY = day("2026/09/10", "विधानसभा में बजट पर बहस, विपक्ष का बहिर्गमन",
               "सदन में शिक्षा बजट पर चर्चा हुई।")
LATIN = day("2026/09/30", "ACB ने तहसीलदार को रिश्वत लेते रंगे हाथ गिरफ्तार किया",
            "भ्रष्टाचार निरोधक ब्यूरो ने ट्रैप कार्रवाई की।")
SAME_STORY = day("2026/10/05", LEAD["headline"], LEAD["analysis"][:200])
LATER = day("2026/11/01", "एसीबी ने सहायक अभियंता को रिश्वत लेते रंगे हाथ गिरफ्तार किया",
            "भ्रष्टाचार निरोधक ब्यूरो ने ट्रैप कार्रवाई की।")

ALL = [LATER, SAME_STORY, BRIBERY_NEXT_DAY, BRIBERY, LATIN, SCAM, WATERLOGGING,
       ASSEMBLY]


def urls(cards: list[dict]) -> list[str]:
    return [c["url"] for c in cards]


def picked(*args, **kwargs) -> list[str]:
    return urls(related.pick(*args, **kwargs)[1])


class PickTest(unittest.TestCase):
    def test_a_bribery_lead_finds_the_other_corruption_days(self):
        topic, cards = related.pick(LEAD, ALL)
        self.assertEqual(topic, "corruption")
        found = urls(cards)
        self.assertTrue({BRIBERY.url, BRIBERY_NEXT_DAY.url} & set(found))
        self.assertIn(SCAM.url, found)
        self.assertNotIn(WATERLOGGING.url, found)
        self.assertNotIn(ASSEMBLY.url, found)

    def test_only_the_same_topic_counts_however_many_words_are_shared(self):
        # A hospital death and a school canteen death share "मौत" and
        # "लापरवाही"; under the old beat rule both were "negligence".
        hospital = {"headline": "सरकारी अस्पताल में प्रसूता की मौत, लापरवाही का आरोप",
                    "analysis": ""}
        canteen = day("2026/08/14", "स्कूल के कैंटीन में छात्र की मौत, लापरवाही का आरोप")
        maternal = day("2026/08/10", "अस्पताल में प्रसूति के बाद माँ की मृत्यु")
        topic, cards = related.pick(hospital, [canteen, maternal])
        self.assertEqual(topic, "health")
        self.assertEqual(urls(cards), [maternal.url])

    def test_the_closest_story_comes_first(self):
        self.assertEqual(picked(LEAD, [SCAM, BRIBERY]), [BRIBERY.url, SCAM.url])

    def test_a_story_that_led_two_days_is_linked_once(self):
        self.assertEqual(len({BRIBERY.url, BRIBERY_NEXT_DAY.url}
                             & set(picked(LEAD, ALL))), 1)

    def test_two_different_arrests_with_the_same_formula_are_both_linked(self):
        # ACB headlines share "रिश्वत लेते रंगे हाथ गिरफ्तार"; a month apart,
        # they are two cases, not one story told twice.
        self.assertEqual(sorted(picked(LEAD, [BRIBERY, LATER])),
                         sorted([BRIBERY.url, LATER.url]))

    def test_the_page_never_links_its_own_story_under_the_same_headline(self):
        self.assertNotIn(SAME_STORY.url, picked(LEAD, ALL))

    def test_a_latin_headline_is_skipped(self):
        # Its title would render in an <h3>, and Latin there blocks publishing.
        self.assertNotIn(LATIN.url, picked(LEAD, ALL))

    def test_a_dated_page_links_both_ways_but_never_itself(self):
        found = picked(LEAD, ALL, page_slug="2026/10/02")
        self.assertNotIn(BRIBERY_NEXT_DAY.url, found)   # itself
        self.assertIn(LATER.url, found)                 # a later case
        self.assertIn(BRIBERY.url, found)               # an earlier one

    def test_a_description_shared_by_several_pages_is_ignored(self):
        # The pre-generator pages all carry one template description; it must
        # not decide a topic or make unrelated stories look alike.
        template = "जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें हिंदी में। दिन की प्रमुख खबर।"
        roof = day("2026/07/25", "वन विभाग की इमारत की छत गिरने से 11 घायल", template)
        metro = day("2026/07/26", "मेट्रो फेज-2 का निर्माण शुरू, लागत बढ़ी", template)
        lead = {"headline": "राजसमंद में डॉक्टर पर रिश्वत का मामला, एसीबी ने पकड़ा",
                "analysis": template}
        self.assertEqual(picked(lead, [roof, metro, BRIBERY]), [BRIBERY.url])

    def test_entities_from_a_published_page_are_read_as_text(self):
        quoted = day("2026/10/03", "एसीबी का &quot;ट्रैप&quot;: पटवारी रिश्वत लेते "
                                   "रंगे हाथ गिरफ्तार", BRIBERY.description)
        topic, cards = related.pick(LEAD, [quoted])
        self.assertIn('"ट्रैप"', cards[0]["title"])
        html = render.related_html(cards, topic)
        self.assertIn("&quot;ट्रैप&quot;", html)
        self.assertNotIn("&amp;quot;", html)

    def test_the_live_page_may_link_any_day(self):
        self.assertIn(LATER.url, picked(LEAD, ALL))

    def test_the_limit_is_respected(self):
        self.assertLessEqual(len(picked(LEAD, ALL, limit=1)), 1)

    def test_no_day_on_the_topic_falls_back_to_the_latest_days(self):
        topic, cards = related.pick(LEAD, [ASSEMBLY, WATERLOGGING])
        self.assertIsNone(topic)
        self.assertEqual(urls(cards), [WATERLOGGING.url, ASSEMBLY.url])  # newest first

    def test_the_fallback_is_capped(self):
        stories = ["मेट्रो फेज-2 का काम शुरू", "बिजली कटौती से गांव परेशान",
                   "फ्लाइट छह घंटे लेट", "जेडीए ने अतिक्रमण हटाया",
                   "पानी की पाइपलाइन फटी", "रोडवेज बस स्टॉप बंद", "सड़क धंसी"]
        unrelated = [day(f"2026/08/{n:02d}", story)
                     for n, story in enumerate(stories, start=1)]
        topic, cards = related.pick(LEAD, unrelated)
        self.assertIsNone(topic)
        self.assertEqual(len(cards), config.RELATED_FALLBACK)

    def test_no_lead_or_no_archive_picks_nothing(self):
        self.assertEqual(related.pick({}, ALL), (None, []))
        self.assertEqual(related.pick(LEAD, []), (None, []))

    def test_days_given_as_dicts_work_too(self):
        self.assertEqual(related.pick(LEAD, [d.as_dict() for d in ALL]),
                         related.pick(LEAD, ALL))

    def test_cards_carry_a_hindi_date(self):
        card = related.pick(LEAD, [BRIBERY])[1][0]
        self.assertEqual(card["title"], BRIBERY.headline)
        self.assertIn("अक्टूबर", card["when"])

    def test_a_hand_label_overrides_the_classifier(self):
        with mock.patch.object(topics, "labels",
                               lambda: {WATERLOGGING.slug: "corruption"}):
            self.assertIn(WATERLOGGING.url, picked(LEAD, ALL))

    def test_a_dated_page_takes_its_own_hand_label(self):
        # Labelled civic, the bribery page's related days are the civic ones.
        with mock.patch.object(topics, "labels", lambda: {
                BRIBERY.slug: "civic", WATERLOGGING.slug: "civic"}):
            topic, cards = related.pick(
                {"headline": BRIBERY.headline, "analysis": BRIBERY.description},
                ALL, page_slug=BRIBERY.slug)
        self.assertEqual(topic, "civic")
        self.assertEqual(urls(cards), [WATERLOGGING.url])


class RenderRelatedTest(unittest.TestCase):
    def setUp(self):
        self.state = support.sample_state()
        self.state["lead"].update(LEAD)

    def section(self, html: str) -> str:
        return re.search(r"<!--RELATED-->(.*?)<!--/RELATED-->", html, re.S).group(1)

    def test_the_section_is_on_both_pages_with_its_topic(self):
        for mode, slug in (("live", ""), ("archive", "2026/10/20")):
            with self.subTest(mode=mode):
                html = render.render_page(self.state, mode=mode, slug=slug, days=ALL)
                section = self.section(html)
                self.assertIn("<h2>संबंधित खबरें</h2>", section)
                self.assertIn('<span class="count">भ्रष्टाचार</span>', section)
                # One of the two days of the same bribery case, whichever ranks.
                self.assertTrue(BRIBERY.url in section or BRIBERY_NEXT_DAY.url in section)

    def test_related_links_are_followed(self):
        html = render.render_page(self.state, mode="live", days=ALL)
        anchor = re.search(r'<a href="%s"([^>]*)>' % re.escape(SCAM.url), html)
        self.assertIsNotNone(anchor)
        self.assertNotIn("nofollow", anchor.group(1))

    def test_outside_cards_stay_nofollow(self):
        html = render.render_page(self.state, mode="live", days=ALL)
        self.assertIn('rel="nofollow noopener"', html)

    def test_no_day_on_the_topic_shows_more_news_not_related_news(self):
        html = render.render_page(self.state, mode="live",
                                  days=[WATERLOGGING, ASSEMBLY])
        section = self.section(html)
        self.assertIn("<h2>और खबरें</h2>", section)
        self.assertNotIn("संबंधित खबरें", section)
        self.assertNotIn("empty-note", section)
        self.assertIn(WATERLOGGING.url, section)

    def test_the_empty_note_is_left_for_an_archive_with_no_other_page(self):
        html = render.render_page(self.state, mode="live", days=[SAME_STORY])
        section = self.section(html)
        self.assertIn("empty-note", section)
        self.assertIn('href="/breaking/archive"', section)

    def test_the_page_stays_clean_with_a_latin_headline_in_the_archive(self):
        html = render.render_page(self.state, mode="live", days=ALL)
        self.assertEqual(contract.latin_leaks(html), [])
        fails = [str(f) for f in contract.check(html, mode="live")
                 if f.level == "FAIL"]
        self.assertEqual(fails, [])

    def test_the_real_archive_renders_a_clean_page(self):
        days = syndicate.scan_archive(config.BREAKING_DIR)
        for mode, slug in (("live", ""), ("archive", days[0].slug)):
            with self.subTest(mode=mode):
                html = render.render_page(self.state, mode=mode, slug=slug, days=days)
                self.assertEqual(render.unfilled(html), [])
                self.assertEqual(contract.latin_leaks(html), [])
                self.assertEqual([str(f) for f in contract.check(html, mode=mode)
                                  if f.level == "FAIL"], [])


# The month label in the footer sitemap: "<strong …>नवंबर 2026</strong>&nbsp;&mdash; …".
MONTH_LABEL_RE = re.compile(r"<strong[^>]*>([^<]*)</strong>&nbsp;&mdash;")


class SitemapTest(unittest.TestCase):
    def setUp(self):
        self.state = support.sample_state()

    def footer(self, html: str) -> str:
        return html.split("<footer>", 1)[1]

    def test_this_months_days_are_linked(self):
        footer = self.footer(render.render_page(self.state, mode="live", days=ALL))
        self.assertIn(">साइट मैप<", footer)
        self.assertIn('href="/breaking"', footer)
        self.assertIn('href="/breaking/archive"', footer)
        # LATER (1 Nov) is the newest page, so November is "this month".
        self.assertIn(f'href="/breaking/{LATER.slug}"', footer)

    def test_only_the_newest_month_is_listed(self):
        # Every earlier day is reached through the archive link instead, so
        # the footer stays one short line however long the archive grows.
        footer = self.footer(render.render_page(self.state, mode="live", days=ALL))
        self.assertEqual(MONTH_LABEL_RE.findall(footer),
                         ["नवंबर 2026"])
        for entry in ALL:
            if entry is not LATER:
                self.assertNotIn(f'href="/breaking/{entry.slug}"', footer)

    def test_a_month_lists_its_days_newest_first(self):
        october = [d for d in ALL if d.slug.startswith("2026/10/")]
        footer = self.footer(render.render_page(self.state, mode="live",
                                                days=ALL[1:]))
        self.assertEqual(MONTH_LABEL_RE.findall(footer),
                         ["अक्टूबर 2026"])
        self.assertEqual(re.findall(r'href="/breaking/2026/10/(\d\d)"', footer),
                         sorted((d.slug[-2:] for d in october), reverse=True))

    def test_only_the_newest_seven_days_are_linked(self):
        # "सितंबर 2026 — 30 · 29 · 28 · 27 · 26 · 25 · 24": a full month shows
        # its newest SITEMAP_DAYS days, newest first; the rest are a click away
        # through the archive link.
        september = [day(f"2026/09/{d:02d}", f"खबर {d}") for d in range(1, 31)]
        for slug in ("", "2026/09/25", "2026/09/03"):
            with self.subTest(month_of=slug or "live"):
                block = render.sitemap_html(september, month_of=slug, year=2026)
                self.assertEqual(MONTH_LABEL_RE.findall(block), ["सितंबर 2026"])
                self.assertEqual(re.findall(r'href="/breaking/2026/09/(\d\d)"', block),
                                 ["30", "29", "28", "27", "26", "25", "24"])
        self.assertEqual(config.SITEMAP_DAYS, 7)

    def test_a_short_month_lists_all_its_days(self):
        november = [day(f"2026/11/{d:02d}", f"खबर {d}") for d in range(1, 4)]
        block = render.sitemap_html(november, year=2026)
        self.assertEqual(re.findall(r'href="/breaking/2026/11/(\d\d)"', block),
                         ["03", "02", "01"])

    def test_the_copyright_line_is_free_to_wrap(self):
        # Kept whole (nowrap) it jumped to the next line and left a gap; as
        # plain text it fills the end of a line like the rest of the paragraph.
        block = render.sitemap_html(ALL, year=2026)
        start = block.index("&copy;")
        self.assertNotIn("nowrap", block[block.rfind("<", 0, start):start])
        self.assertIn("&copy; 2026 जयपुर न्यूज़", block)

    def test_a_dated_page_lists_its_own_month(self):
        html = render.render_page(self.state, mode="archive", slug="2026/10/02",
                                  days=ALL)
        footer = self.footer(html)
        self.assertEqual(MONTH_LABEL_RE.findall(footer),
                         ["अक्टूबर 2026"])
        self.assertNotIn(f'href="/breaking/{LATER.slug}"', footer)

    def test_the_count_of_all_pages_is_gone(self):
        footer = self.footer(render.render_page(self.state, mode="live", days=ALL))
        block = re.search(r"<!--SITEMAP-->(.*?)<!--/SITEMAP-->", footer, re.S).group(1)
        self.assertNotIn("पन्ने", block)

    def test_the_days_close_the_footer(self):
        # The month's days grow every day, so they come last: the fixed groups
        # (pages, feed, disclaimer, ©) never move as the month fills in.
        footer = self.footer(render.render_page(self.state, mode="live", days=ALL))
        block = re.search(r"<!--SITEMAP-->(.*?)<!--/SITEMAP-->", footer, re.S).group(1)
        first_day = block.index('href="/breaking/2026/')
        for fixed in ('href="/breaking/rss.xml"', "संकलित", "&copy;", "X.com/Manzill"):
            self.assertLess(block.index(fixed), first_day, fixed)
        # One RSS link in the footer, not two.
        self.assertEqual(footer.count('href="/breaking/rss.xml"'), 1)

    def test_a_snapshot_lists_itself_before_it_is_on_disk(self):
        html = render.render_page(self.state, mode="archive", slug="2026/11/02",
                                  days=ALL)
        self.assertIn('href="/breaking/2026/11/02"', self.footer(html))

    def test_a_long_running_story_is_filed_under_the_snapshot_day(self):
        # generated_at is weeks earlier than the snapshot, as when one story
        # has held the page; the snapshot still belongs to its own month.
        self.state["generated_at"] = "2026-09-01T06:00:00+00:00"
        html = render.render_page(self.state, mode="archive", slug="2026/11/02",
                                  days=[])
        november = re.search(r"<strong[^>]*>नवंबर 2026</strong>(.*?)</p>",
                             self.footer(html), re.S).group(1)
        self.assertIn('href="/breaking/2026/11/02"', november)

    def test_the_groups_flow_in_one_paragraph_under_a_faint_rule(self):
        # Same look as the news.manzill.com footer: a rule above the heading,
        # then one paragraph that wraps across the width, groups split by "│".
        footer = self.footer(render.render_page(self.state, mode="live", days=ALL))
        block = re.search(r"<!--SITEMAP-->(.*?)<!--/SITEMAP-->", footer, re.S).group(1)
        self.assertIn("border-top:1px solid var(--border)", block)
        self.assertEqual(block.count("<p"), 1)
        # pages │ feed │ disclaimer │ © │ days
        self.assertEqual(block.count("│"), 4)
        # Everything is inline: nothing is stacked under the block.
        self.assertRegex(footer, r"(?s)^\s*<!--SITEMAP-->.*<!--/SITEMAP-->\s*</footer>")
        # Every separator is glued to the item before it, so no wrapped line
        # starts with one.
        self.assertEqual(block.count("&middot;"), block.count("&nbsp;&middot;"))
        self.assertEqual(block.count('<span aria-hidden="true"'),
                         block.count('&nbsp;<span aria-hidden="true"'))

    def test_no_archive_still_links_the_live_page_and_the_archive(self):
        footer = self.footer(render.render_page(self.state, mode="live"))
        self.assertIn('href="/breaking/archive"', footer)
        self.assertIn('href="/breaking/rss.xml"', footer)


class RefreshSitemapTest(unittest.TestCase):
    def setUp(self):
        self.html = render.render_page(support.sample_state(), mode="live",
                                       days=[BRIBERY])

    def test_only_the_sitemap_block_changes(self):
        updated = render.refresh_sitemap(self.html, [BRIBERY, LATER])
        self.assertIn('href="/breaking/2026/11/01"', updated)
        strip = lambda h: re.sub(r"<!--SITEMAP-->.*?<!--/SITEMAP-->", "", h,
                                 flags=re.S)
        self.assertEqual(strip(updated), strip(self.html))

    def test_the_refreshed_page_still_passes_the_contract(self):
        updated = render.refresh_sitemap(self.html, ALL)
        self.assertEqual([str(f) for f in contract.check(updated, mode="live")
                          if f.level == "FAIL"], [])

    def test_a_page_without_the_anchor_is_left_alone(self):
        self.assertIsNone(render.refresh_sitemap("<html><footer></footer></html>",
                                                 ALL))


class OldFooterLinesTest(unittest.TestCase):
    """The three footer lines once stacked under the block fold into it."""

    TAILS = {
        "generator": ('      <p><a href="/breaking/archive">पुरालेख</a> &middot; '
                      '<a href="https://news.manzill.com/">जयपुर न्यूज़ हिंदी में</a></p>\n'
                      '      <p>&copy; 2025 जयपुर न्यूज़ &middot; सुधार/आपत्ति: '
                      '<a href="https://x.com/manzill">X.com/Manzill</a></p>\n'),
        "pre-generator": ('      <p><a href="/breaking/rss.xml">आरएसएस फ़ीड</a> &middot; '
                          '<a href="https://news.manzill.com">जयपुर न्यूज़ हिंदी में</a></p>\n'
                          '      <p>&copy; 2025 जयपुर न्यूज़</p>\n'),
    }

    def old_page(self, tail: str) -> str:
        html = render.render_page(support.sample_state(), mode="live", days=[BRIBERY])
        # A published page's block from before it carried the © line.
        html = render.SITEMAP_RE.sub(
            '<!--SITEMAP--><nav class="sitemap" aria-label="साइट मैप"></nav><!--/SITEMAP-->',
            html, count=1)
        disclaimer = f"      <p>{render._DISCLAIMER}</p>\n"
        return html.replace("<!--/SITEMAP-->\n    </footer>",
                            f"<!--/SITEMAP-->\n{disclaimer}{tail}    </footer>", 1)

    def test_both_published_forms_fold_into_the_block(self):
        for name, tail in self.TAILS.items():
            with self.subTest(name):
                old = self.old_page(tail)
                self.assertIn("संकलित", old.split("<!--/SITEMAP-->", 1)[1])
                new = render.refresh_sitemap(old, ALL)
                self.assertRegex(new.split("<footer>", 1)[1],
                                 r"(?s)^\s*<!--SITEMAP-->.*<!--/SITEMAP-->\s*</footer>")
                # The page keeps the © year it showed.
                self.assertIn("&copy; 2025 जयपुर", new)
                # The disclaimer is in the footer once (the byline up top has
                # its own "संकलित").
                self.assertEqual(new.split("<footer>", 1)[1].count("संकलित"), 1)
                self.assertEqual(render.refresh_sitemap(new, ALL), new)

    def test_an_unknown_footer_line_is_left_alone(self):
        old = self.old_page('      <p>कुछ और</p>\n')
        new = render.refresh_sitemap(old, ALL)
        self.assertIn("<p>कुछ और</p>", new)


class DatedPageBlocksTest(unittest.TestCase):
    """Old dated pages gain the two blocks; nothing else on them moves."""

    BLOCKS = re.compile(r"\n*\s*<!--(RELATED|SITEMAP|PAGESCALE)-->.*?<!--/\1-->", re.S)

    def page(self, slug: str) -> str:
        return (config.BREAKING_DIR / slug / "index.html").read_text(
            encoding="utf-8", errors="replace")

    def refresh(self, html: str, slug: str, days=ALL) -> str:
        topic, cards = related.pick(LEAD, days, page_slug=slug)
        return render.refresh_page_blocks(html, related_cards=cards,
                                          related_topic=topic, days=days,
                                          month_of=slug)

    def test_a_published_page_gains_both_blocks_and_keeps_the_rest(self):
        before = self.page("2026/10/08")
        after = self.refresh(before, "2026/10/08")
        self.assertIn(">संबंधित खबरें<", after)
        self.assertIn(">साइट मैप<", after)
        self.assertLess(after.index("<!--RELATED-->"), after.index("</main>"))
        self.assertLess(after.index("<footer>"), after.index("<!--SITEMAP-->"))
        # The sitemap block is the whole footer now: nothing stacked under it.
        self.assertRegex(after.split("<footer>", 1)[1],
                         r"(?s)^\s*<!--SITEMAP-->.*<!--/SITEMAP-->\s*</footer>")
        # Outside the two blocks and the footer, nothing moved.
        no_footer = lambda h: re.sub(r"<footer>.*?</footer>", "<footer></footer>",
                                     h, count=1, flags=re.S)
        stripped = no_footer(self.BLOCKS.sub("", after))
        self.assertEqual(stripped, no_footer(self.BLOCKS.sub("", before)).replace(
            "\n\n    </main>", "\n    </main>"))
        self.assertEqual(len(re.findall(r'<a href="/breaking/rss\.xml"[\s>]', after)), 1)
        fails = [str(f) for f in contract.check(after, mode="archive")
                 if f.level == "FAIL"]
        self.assertEqual(fails, [])
        self.assertEqual(contract.latin_leaks(after), contract.latin_leaks(before))

    def test_refreshing_twice_changes_nothing(self):
        once = self.refresh(self.page("2026/10/08"), "2026/10/08")
        self.assertEqual(self.refresh(once, "2026/10/08"), once)

    def test_a_later_day_reaches_an_earlier_page(self):
        once = self.refresh(self.page("2026/10/08"), "2026/10/08", days=ALL[1:])
        self.assertNotIn(LATER.url, once)
        again = self.refresh(once, "2026/10/08", days=ALL)
        self.assertIn(LATER.url, again)

    def test_a_pre_generator_page_still_passes_its_skeleton_check(self):
        after = self.refresh(self.page("2026/07/21"), "2026/07/21")
        self.assertIn(">संबंधित खबरें<", after)
        self.assertEqual([str(f) for f in contract.check_legacy(after)], [])

    def test_a_page_with_nowhere_to_put_them_is_left_alone(self):
        self.assertIsNone(self.refresh("<html><body></body></html>", "2026/10/08"))

    def test_every_published_page_gains_the_page_scale_once_in_its_head(self):
        # A generator page and a pre-generator one, as published before the
        # block existed: it lands on its own line just before </head>, once,
        # and a second refresh keeps it once.
        for slug in ("2026/10/08", "2026/07/21"):
            with self.subTest(slug=slug):
                before = re.sub(r"\n[ ]*<!--PAGESCALE-->.*?<!--/PAGESCALE-->", "",
                                self.page(slug), flags=re.S)
                self.assertNotIn("<!--PAGESCALE-->", before)
                once = self.refresh(before, slug)
                self.assertEqual(once.count("<!--PAGESCALE-->"), 1)
                self.assertIn(f"    {render.PAGE_SCALE_HTML}\n</head>", once)
                self.assertEqual(self.refresh(once, slug).count("<!--PAGESCALE-->"), 1)

    def test_a_stale_page_scale_block_is_replaced(self):
        once = self.refresh(self.page("2026/10/08"), "2026/10/08")
        stale = once.replace(render.PAGE_SCALE_HTML,
                             "<!--PAGESCALE--><script>old()</script><!--/PAGESCALE-->")
        again = self.refresh(stale, "2026/10/08")
        self.assertNotIn("old()", again)
        self.assertEqual(again, once)


class PipelineSitemapTest(unittest.TestCase):
    """The live page's sitemap keeps up with the archive between re-renders."""

    def runner(self, tmp: str) -> pipeline.Runner:
        runner = pipeline.Runner(out_root=tmp, log=lambda *_: None)
        runner.state = support.sample_state()
        runner.state_path = Path(tmp) / "state.json"
        return runner

    def snapshot(self, root: Path, entry: ArchiveDay) -> None:
        path = root / "breaking" / entry.slug / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"<h1>{entry.headline}</h1>", encoding="utf-8")

    def test_keeping_the_page_adds_a_new_day_to_its_sitemap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.snapshot(root, BRIBERY)
            runner = self.runner(tmp)
            runner.publish(regenerate_og=False)
            live = root / "breaking" / "index.html"
            self.assertNotIn("/breaking/2026/11/01", live.read_text(encoding="utf-8"))

            self.snapshot(root, LATER)
            runner.keep_last_page("test")
            self.assertIn('href="/breaking/2026/11/01"',
                          live.read_text(encoding="utf-8"))

    def test_a_template_change_reaches_a_kept_page(self):
        # A page published before the related section existed, and a run that
        # finds nothing new: the bumped RENDER_VERSION re-renders it anyway.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.snapshot(root, BRIBERY)
            live = root / "breaking" / "index.html"
            live.parent.mkdir(parents=True, exist_ok=True)
            old = render.render_page(support.sample_state(), mode="live")
            old = re.sub(r"<!--SITEMAP-->.*?<!--/SITEMAP-->", "", old, flags=re.S)
            live.write_text(old.replace(">संबंधित खबरें<", ">x<"), encoding="utf-8")

            runner = self.runner(tmp)
            runner.state["render_version"] = "an older template"
            runner.keep_last_page("test")
            html = live.read_text(encoding="utf-8")
            self.assertIn("<!--RELATED-->", html)
            self.assertIn('href="/breaking/2026/10/01"', html)
            self.assertEqual(runner.state["render_version"], config.RENDER_VERSION)

    def test_a_kept_page_on_the_current_template_is_only_stamped(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = self.runner(tmp)
            runner.publish(regenerate_og=False)
            live = Path(tmp) / "breaking" / "index.html"
            before = live.read_text(encoding="utf-8")
            runner.keep_last_page("test")
            strip = lambda h: re.sub(r"<!--(CHECKED|SITEMAP)-->.*?<!--/\1-->", "", h,
                                     flags=re.S)
            self.assertEqual(strip(live.read_text(encoding="utf-8")), strip(before))

    def test_the_daily_pass_updates_every_dated_page_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for entry in (BRIBERY, SCAM):
                path = root / "breaking" / entry.slug / "index.html"
                path.parent.mkdir(parents=True, exist_ok=True)
                html = render.render_page(support.sample_state(), mode="archive",
                                          slug=entry.slug)
                html = re.sub(r"<h1>.*?</h1>", f"<h1>{entry.headline}</h1>", html)
                html = re.sub(r'<meta name="description" content="[^"]*"',
                              f'<meta name="description" content="{entry.description}"',
                              html)
                path.write_text(html, encoding="utf-8")
            runner = self.runner(tmp)
            wrote: list[str] = []
            runner.refresh_dated_pages(wrote)
            self.assertEqual(sorted(wrote), sorted(
                f"breaking/{e.slug}/index.html" for e in (BRIBERY, SCAM)))
            scam_page = (root / "breaking" / SCAM.slug / "index.html").read_text(
                encoding="utf-8")
            self.assertIn(BRIBERY.url, scam_page)       # a later related day

            again: list[str] = []
            runner.refresh_dated_pages(again)
            self.assertEqual(again, [])                 # a quiet day writes nothing

    def test_a_preview_tree_reads_the_repo_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            days = self.runner(tmp).archive_days()
            self.assertEqual([d.slug for d in days],
                             [d.slug for d in syndicate.scan_archive(config.BREAKING_DIR)])


if __name__ == "__main__":
    unittest.main()
