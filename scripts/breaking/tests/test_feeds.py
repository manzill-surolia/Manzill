"""Feed parsing, filtering, dedup, clustering and accountability scoring."""

from __future__ import annotations

import unittest
from datetime import timedelta

from breaking import cluster, feeds, score
from breaking.util import digits, normalize, now_utc, safe_url

from . import support


class ParseTest(unittest.TestCase):
    def test_fixtures_parse_into_items(self):
        items = support.load_items("gnews_hi_lead")
        self.assertGreaterEqual(len(items), 4)
        for item in items:
            self.assertTrue(item.title)
            self.assertTrue(item.url.startswith("http"))
            self.assertTrue(item.key)

    def test_the_outlet_comes_from_the_source_element(self):
        items = support.load_items("gnews_hi_lead")
        outlets = {i.outlet for i in items}
        self.assertIn("Rajasthan Patrika", outlets)
        self.assertIn("The Times of India", outlets)

    def test_outlet_names_are_rendered_in_devanagari(self):
        item = next(i for i in support.load_items("gnews_hi_lead")
                    if i.outlet == "The Times of India")
        self.assertEqual(item.outlet_hi, "टाइम्स ऑफ़ इंडिया")

    def test_a_trailing_outlet_suffix_is_stripped_from_titles(self):
        from breaking.hindi import clean_title
        self.assertEqual(clean_title("जयपुर में हंगामा - Dainik Bhaskar"),
                         "जयपुर में हंगामा")
        self.assertEqual(clean_title("खबर | The Times of India"), "खबर")

    def test_malformed_xml_yields_nothing_instead_of_raising(self):
        self.assertEqual(feeds.parse_rss(b"<rss><broken", feed_id="x"), [])
        self.assertEqual(feeds.parse_rss(b"", feed_id="x"), [])

    def test_items_without_a_usable_link_are_skipped(self):
        blob = (b'<?xml version="1.0"?><rss version="2.0"><channel>'
                b"<item><title>No link here</title></item></channel></rss>")
        self.assertEqual(feeds.parse_rss(blob, feed_id="x"), [])


class RoundupTest(unittest.TestCase):
    def test_digest_headlines_are_recognised(self):
        for title in ("Jaipur News Today, August 3: collapse, bribery and more",
                      "जयपुर की बड़ी खबरें: आज की टॉप न्यूज़",
                      "Rajasthan news highlights",
                      "सुर्खियां: एक नजर"):
            with self.subTest(title=title):
                self.assertTrue(feeds.is_roundup(title))

    def test_a_single_event_headline_is_not_a_digest(self):
        for title in ("जयपुर में छत गिरने से 11 घायल",
                      "जेडीए के दो अधिकारी रिश्वत लेते गिरफ्तार",
                      "ACB traps two JDA officials in Jaipur bribery case"):
            with self.subTest(title=title):
                self.assertFalse(feeds.is_roundup(title))

    def test_digests_never_reach_the_corpus(self):
        titles = [i.title for i in support.load_items()]
        self.assertFalse(any(feeds.is_roundup(t) for t in titles), titles)


class DedupTest(unittest.TestCase):
    def test_a_publisher_url_keys_on_its_domain_and_path(self):
        a = feeds.url_key("https://www.patrika.com/x/1")
        b = feeds.url_key("https://patrika.com/x/1/")
        self.assertEqual(a, b, "www. and a trailing slash must not split a story")

    def test_google_news_urls_have_no_publisher_key(self):
        self.assertEqual(feeds.url_key("https://news.google.com/rss/articles/CBMiX"), "")

    def test_google_news_tokens_key_on_the_title(self):
        a = feeds.dedup_key("https://news.google.com/rss/articles/CBMiAAA", "वही खबर")
        b = feeds.dedup_key("https://news.google.com/rss/articles/CBMiBBB", "वही खबर")
        self.assertEqual(a, b, "one story behind two opaque tokens must collapse")

    def test_a_direct_outlet_link_beats_a_redirector(self):
        items = feeds.parse_rss(
            b'<?xml version="1.0"?><rss version="2.0"><channel>'
            b"<item><title>\xe0\xa4\x8f\xe0\xa4\x95 \xe0\xa4\x96\xe0\xa4\xac\xe0\xa4\xb0</title>"
            b"<link>https://news.google.com/rss/articles/CBMiZZZ</link></item>"
            b"<item><title>\xe0\xa4\x8f\xe0\xa4\x95 \xe0\xa4\x96\xe0\xa4\xac\xe0\xa4\xb0</title>"
            b"<link>https://www.patrika.com/real/1</link></item>"
            b"</channel></rss>", feed_id="x")
        merged = feeds.dedupe(items)
        self.assertEqual(len(merged), 1)
        self.assertIn("patrika.com", merged[0].url)


class ScoreTest(unittest.TestCase):
    def test_corruption_naming_a_public_body_scores_high(self):
        self.assertGreaterEqual(score.score_text(
            "जयपुर नगर निगम के अधिकारी रिश्वत लेते एसीबी ट्रैप में गिरफ्तार"), 70)

    def test_a_ribbon_cutting_scores_zero(self):
        self.assertEqual(score.score_text(
            "जयपुर में मुख्यमंत्री ने किया नए पुल का उद्घाटन, दी सौगात"), 0)

    def test_a_protest_against_the_state_scores(self):
        self.assertGreater(score.score_text(
            "जयपुर में सरकार के खिलाफ छात्रों का धरना और आक्रोश"), 25)

    def test_accountability_words_without_a_public_body_score_lower(self):
        with_state = score.score_text("जयपुर पुलिस पर लापरवाही का आरोप")
        without = score.score_text("दो पड़ोसियों के बीच लापरवाही का आरोप जयपुर में")
        self.assertGreater(with_state, without)

    def test_the_promotional_penalty_survives_accountability_vocabulary(self):
        plain = score.score_text("जयपुर नगर निगम पर लापरवाही का आरोप")
        promo = score.score_text(
            "जयपुर नगर निगम पर लापरवाही का आरोप, मंत्री ने किया उद्घाटन और लोकार्पण")
        self.assertLess(promo, plain)


class ClusterTest(unittest.TestCase):
    def test_two_reports_of_one_event_merge(self):
        items = support.load_items()
        clusters = cluster.build(items)
        sizes = sorted((len(c.items) for c in clusters), reverse=True)
        self.assertGreaterEqual(sizes[0], 2,
                                "the two Hindi ACB reports should have merged")

    def test_unrelated_stories_do_not_merge(self):
        """A ribbon-cutting and a teachers' protest share only stopwords."""
        items = support.load_items()
        clusters = cluster.build(items)
        for group in clusters:
            titles = " ".join(i.title for i in group.items)
            self.assertFalse("उद्घाटन" in titles and "धरना" in titles, titles)

    def test_the_editor_partition_merges_across_scripts(self):
        """Keyword overlap cannot match a Hindi headline to its English twin;
        this is the whole reason the editor returns a partition."""
        items = support.load_items()
        ranked = cluster.rank(cluster.build(items), score.score_cluster)
        groups = support.groq_fixture("editor")["groups"]
        merged = cluster.apply_partition(ranked, groups)
        lead = merged[0]
        self.assertGreaterEqual(len(lead.items), 3)
        self.assertTrue(any("ACB traps" in i.title for i in lead.items))
        self.assertTrue(any("रिश्वत" in i.title for i in lead.items))

    def test_a_malformed_partition_is_ignored_not_fatal(self):
        items = support.load_items()
        ranked = cluster.rank(cluster.build(items), score.score_cluster)
        for bad in ([], [[999]], [["x"]], [[0, 0, 0]]):
            with self.subTest(groups=bad):
                merged = cluster.apply_partition(ranked, bad)
                self.assertEqual(sum(len(c.items) for c in merged), len(items))

    def test_evidence_is_newest_first_and_bounded(self):
        evidence, _ = support.lead_evidence()
        stamps = [e.published for e in evidence if e.published]
        self.assertEqual(stamps, sorted(stamps, reverse=True))
        self.assertLessEqual(len(evidence), 12)

    def test_a_stale_article_is_excluded_when_fresher_evidence_exists(self):
        """An old report must not be welded into a live story and put a stale
        date on a page headed 'लाइव'."""
        items = support.load_items()
        ranked = cluster.rank(cluster.build(items), score.score_cluster)
        merged = cluster.apply_partition(
            ranked, support.groq_fixture("editor")["groups"] + [[0, 1, 2, 3, 4, 5, 6]])
        big = max(merged, key=lambda c: len(c.items))
        # The fixtures carry absolute pubDates, so "fresher evidence exists"
        # stops being true a day after they are written — and then this test
        # fails on the calendar rather than on the behaviour it is checking.
        # Build the premise here instead of inheriting it.
        big.items.append(feeds.Item(
            title=big.items[0].title, url="https://example.com/fresh",
            published=now_utc() - timedelta(hours=1), feed_id="fresh",
            key="fresh"))
        evidence = cluster.evidence_for(big, max_age_days=1)
        self.assertTrue(evidence)
        for item in evidence:
            if item.published:
                self.assertLess(item.age_hours(), 25)

    def test_a_cluster_with_only_old_items_still_yields_evidence(self):
        """Better a dated source than an empty स्रोत section — the age bound
        filters, it does not starve the page."""
        items = [i for i in support.load_items() if i.age_hours() > 24]
        self.assertTrue(items, "fixture should contain one older article")
        group = cluster.Cluster(items=items[:1])
        self.assertEqual(len(cluster.evidence_for(group, max_age_days=1)), 1)


class UtilTest(unittest.TestCase):
    def test_devanagari_digits_fold_to_ascii(self):
        self.assertEqual(digits("११ घायल और 300 आरोपी"), ["11", "300"])

    def test_the_danda_is_stripped_as_punctuation(self):
        # Without this, "है।" and "है" are two different words and clustering
        # silently degrades.
        self.assertEqual(normalize("यह सही है।"), normalize("यह सही है"))

    def test_only_http_urls_survive(self):
        self.assertEqual(safe_url("javascript:alert(1)"), "")
        self.assertEqual(safe_url("data:text/html,<script>"), "")
        self.assertEqual(safe_url(""), "")
        self.assertTrue(safe_url("https://example.com/a?b=1&c=2"))

    def test_ampersands_in_urls_are_escaped(self):
        self.assertIn("&amp;", safe_url("https://example.com/a?b=1&c=2"))


if __name__ == "__main__":
    unittest.main()
