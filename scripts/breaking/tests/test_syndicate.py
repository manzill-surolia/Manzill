"""RSS, the Google News sitemap, archive discovery, and Hindi formatting."""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

from breaking import config, hindi, syndicate
from breaking.util import now_utc, parse_iso

from . import support

NEWS_NS = "{http://www.google.com/schemas/sitemap-news/0.9}"
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class ArchiveScanTest(unittest.TestCase):
    def setUp(self):
        self.days = syndicate.scan_archive(config.BREAKING_DIR)

    def test_every_published_snapshot_is_found(self):
        self.assertGreaterEqual(len(self.days), 13)
        slugs = {d.slug for d in self.days}
        self.assertIn("2026/08/02", slugs)
        self.assertIn("2026/07/21", slugs)

    def test_headlines_are_read_off_the_pages(self):
        day = next(d for d in self.days if d.slug == "2026/08/02")
        self.assertIn("वन विभाग", day.headline)

    def test_days_are_newest_first(self):
        stamps = [d.date for d in self.days]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_snapshots_are_dated_at_noon_ist(self):
        for day in self.days:
            self.assertEqual(day.date.astimezone(config.IST).hour, 12)

    def test_a_page_with_a_stray_control_byte_does_not_break_the_scan(self):
        """One frozen page carries a control byte; a decode error there must not
        take down the archive index for every other day."""
        self.assertTrue(any(d.slug == "2026/07/21" for d in self.days))


class ArchiveTextIsDecodedOnceTest(unittest.TestCase):
    """A dated page's <h1> is HTML-escaped ("'" is &#x27;). scan_archive used to
    hand that on as it was, and every consumer escaped it again: the archive
    card read &#x27;सूर्या&#x27;, and so did the RSS and Google News titles."""

    H1 = "हाईकोर्ट ने फिल्म &#x27;सूर्या&#x27; पर रोक लगाई &amp; नोटिस भेजा"
    PLAIN = "हाईकोर्ट ने फिल्म 'सूर्या' पर रोक लगाई & नोटिस भेजा"

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        page = root / "2026" / "11" / "17" / "index.html"
        page.parent.mkdir(parents=True)
        page.write_text(
            f'<head><meta name="description" content="{self.H1}"></head>'
            f"<body><h1>{self.H1}</h1></body>", encoding="utf-8")
        self.days = syndicate.scan_archive(root)

    def test_the_scan_returns_plain_text(self):
        self.assertEqual(self.days[0].headline, self.PLAIN)
        self.assertEqual(self.days[0].description, self.PLAIN)

    def test_no_output_escapes_it_twice(self):
        from breaking import render
        state = support.sample_state()
        outputs = {
            "rss": syndicate.render_rss(state, self.days),
            "news sitemap": syndicate.render_news_sitemap(
                state, self.days, now=self.days[0].date),
            "archive index": render.render_archive_index(
                [d.as_dict() for d in self.days]),
        }
        for name, text in outputs.items():
            with self.subTest(output=name):
                self.assertNotIn("&amp;#x27;", text)
                self.assertNotIn("&amp;amp;", text)
                self.assertTrue("सूर्या" in text)


class RssTest(unittest.TestCase):
    def setUp(self):
        self.state = support.sample_state()
        self.days = syndicate.scan_archive(config.BREAKING_DIR)
        self.xml = syndicate.render_rss(self.state, self.days)
        self.root = ET.fromstring(self.xml)

    def test_the_feed_is_well_formed(self):
        self.assertEqual(self.root.tag, "rss")

    def test_it_declares_itself(self):
        link = self.root.find(".//{http://www.w3.org/2005/Atom}link")
        self.assertEqual(link.attrib["rel"], "self")
        self.assertTrue(link.attrib["href"].endswith("/breaking/rss.xml"))

    def test_every_item_links_to_its_own_page(self):
        """A feed whose items all point at /breaking collapses into one entry
        in most readers."""
        links = [i.findtext("link") for i in self.root.findall(".//item")]
        self.assertGreater(len(set(links)), 1)
        self.assertEqual(len(links), len(set(links)))

    def test_guids_are_unique(self):
        guids = [i.findtext("guid") for i in self.root.findall(".//item")]
        self.assertEqual(len(guids), len(set(guids)))

    def test_the_live_lead_is_the_first_item(self):
        first = self.root.find(".//item")
        self.assertEqual(first.findtext("title"), self.state["lead"]["headline"])

    def test_item_count_is_bounded(self):
        many = [syndicate.ArchiveDay(f"2026/01/{d:02d}", f"खबर {d}", "",
                                     datetime(2026, 1, d, 12, tzinfo=config.IST))
                for d in range(1, 29)] * 3
        root = ET.fromstring(syndicate.render_rss(self.state, many, limit=30))
        self.assertLessEqual(len(root.findall(".//item")), 31)

    def test_hostile_text_cannot_break_the_xml(self):
        state = support.sample_state()
        state["lead"]["headline"] = "जांच <script>alert(1)</script> & \"quotes\""
        ET.fromstring(syndicate.render_rss(state, self.days))


class NewsSitemapTest(unittest.TestCase):
    def setUp(self):
        self.state = support.sample_state()
        self.now = now_utc()

    def sitemap(self, days):
        xml = syndicate.render_news_sitemap(self.state, days, now=self.now)
        return xml, ET.fromstring(xml)

    def test_it_is_well_formed_and_namespaced(self):
        _, root = self.sitemap(syndicate.scan_archive(config.BREAKING_DIR))
        self.assertEqual(root.tag, f"{SITEMAP_NS}urlset")
        self.assertTrue(root.findall(f".//{NEWS_NS}news"))

    def test_only_the_last_48_hours_are_listed(self):
        """Google ignores a news sitemap that carries older articles."""
        days = [
            syndicate.ArchiveDay("2026/08/03", "आज", "",
                                 self.now.astimezone(config.IST)),
            syndicate.ArchiveDay("2026/07/01", "बहुत पुराना", "",
                                 (self.now - timedelta(days=33)).astimezone(config.IST)),
        ]
        xml, root = self.sitemap(days)
        self.assertIn("2026/08/03", xml)
        self.assertNotIn("2026/07/01", xml)
        self.assertLessEqual(len(root.findall(f".//{SITEMAP_NS}url")), 3)

    def test_every_url_carries_a_publication_block(self):
        _, root = self.sitemap(syndicate.scan_archive(config.BREAKING_DIR))
        for url in root.findall(f"{SITEMAP_NS}url"):
            news = url.find(f"{NEWS_NS}news")
            self.assertIsNotNone(news)
            self.assertTrue(news.findtext(f"{NEWS_NS}publication/{NEWS_NS}name"))
            self.assertEqual(
                news.findtext(f"{NEWS_NS}publication/{NEWS_NS}language"), "hi")
            self.assertTrue(news.findtext(f"{NEWS_NS}title"))

    def test_the_live_page_is_always_included(self):
        xml, _ = self.sitemap([])
        self.assertIn(config.BREAKING_URL, xml)


class HindiTest(unittest.TestCase):
    def at(self, hour, minute=0):
        return datetime(2026, 8, 2, hour, minute, tzinfo=config.IST)

    def test_dayparts_match_the_published_style(self):
        cases = {
            (10, 25): "सुबह 10:25 बजे",
            (12, 8): "दोपहर 12:08 बजे",
            (13, 32): "दोपहर 1:32 बजे",
            (17, 58): "शाम 5:58 बजे",
            (23, 12): "रात 11:12 बजे",
            (2, 15): "रात 2:15 बजे",
        }
        for (hour, minute), expected in cases.items():
            with self.subTest(time=f"{hour}:{minute}"):
                self.assertEqual(hindi.hindi_clock(self.at(hour, minute)), expected)

    def test_the_full_stamp_matches_the_archive_format(self):
        self.assertEqual(hindi.hindi_datetime(self.at(12, 12)),
                         "2 अगस्त 2026, दोपहर 12:12 बजे")

    def test_the_year_is_dropped_within_the_same_year(self):
        label = hindi.timeline_label(self.at(23, 12), reference=self.at(12, 0))
        self.assertEqual(label, "2 अगस्त, रात 11:12 बजे")

    def test_every_rendered_stamp_is_an_allowed_label(self):
        for hour in range(24):
            self.assertTrue(hindi.is_allowed_label(
                hindi.hindi_datetime(self.at(hour, 5))))

    def test_the_closed_label_set_is_allowed(self):
        for label in config.DATE_LABELS:
            self.assertTrue(hindi.is_allowed_label(label))

    def test_an_invented_label_is_rejected(self):
        for label in ("कल सुबह", "पिछले हफ़्ते", "17:45 बजे", "सुबह-सुबह"):
            with self.subTest(label=label):
                self.assertFalse(hindi.is_allowed_label(label))

    def test_known_outlets_are_transliterated(self):
        self.assertEqual(hindi.hindi_source("ANI"), "एएनआई")
        self.assertEqual(hindi.hindi_source("Dainik Bhaskar"), "दैनिक भास्कर")

    def test_an_unknown_outlet_keeps_its_name(self):
        """A recognisable Latin name beats a garbled transliteration."""
        self.assertEqual(hindi.hindi_source("Some Local Portal"),
                         "Some Local Portal")

    def test_weekday_labels(self):
        self.assertTrue(hindi.hindi_day_label(self.at(12)).endswith("2 अगस्त 2026"))


if __name__ == "__main__":
    unittest.main()
