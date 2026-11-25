"""Rendering, the stylesheet contract, escaping, and the keep-last-page path."""

from __future__ import annotations

import difflib
import json
import re
import unittest
from datetime import timedelta
from pathlib import Path

from breaking import config, contract, feeds, render
from breaking.util import esc, iso, now_utc, parse_iso

from . import support

STYLE_RE = re.compile(r"<style>\n(.*?)\n(?:    )?</style>", re.S)


class StyleContractTest(unittest.TestCase):
    """The stylesheet the section structure was written against must not drift."""

    def test_template_style_matches_the_frozen_archive_page(self):
        frozen = config.BREAKING_DIR / "2026" / "08" / "02" / "index.html"
        self.assertTrue(frozen.exists(), "the frozen reference page is missing")
        published = STYLE_RE.search(
            frozen.read_text(encoding="utf-8")).group(1)
        ours = (config.TEMPLATES / "style.css").read_text(
            encoding="utf-8").rstrip("\n")
        self.assertEqual(ours, published,
                         "templates/style.css no longer matches the published page")

    def test_rendered_page_carries_the_style_block_verbatim(self):
        html = render.render_page(support.sample_state(), mode="live")
        rendered = STYLE_RE.search(html).group(1)
        expected = (config.TEMPLATES / "style.css").read_text(
            encoding="utf-8").rstrip("\n")
        self.assertEqual(rendered, expected)


class PageScaleTest(unittest.TestCase):
    """Every page draws itself at window / 1600 on desktop, set in <head>."""

    HEAD_RE = re.compile(r"<head>(.*?)</head>", re.S)

    def assert_in_head_once(self, html: str) -> None:
        self.assertEqual(html.count("<!--PAGESCALE-->"), 1)
        self.assertIn(render.PAGE_SCALE_HTML, self.HEAD_RE.search(html).group(1))

    def test_live_and_archive_pages_carry_it(self):
        for mode, slug in (("live", ""), ("archive", "2026/10/08")):
            with self.subTest(mode=mode):
                self.assert_in_head_once(
                    render.render_page(support.sample_state(), mode=mode, slug=slug))

    def test_the_archive_index_carries_it(self):
        self.assert_in_head_once(render.render_archive_index([]))

    def test_the_script_scales_desktop_only_between_point_eight_and_one(self):
        js = render.PAGE_SCALE_HTML
        self.assertIn("(min-width: 1024px) and (hover: hover) and (pointer: fine)", js)
        self.assertIn("Math.min(1,Math.max(0.8,innerWidth/1600))", js)
        self.assertIn("addEventListener('resize',f)", js)

    def test_the_live_sitemap_refresh_adds_it_to_an_older_live_page(self):
        html = render.render_page(support.sample_state(), mode="live")
        older = html.replace(f"    {render.PAGE_SCALE_HTML}\n", "")
        self.assertNotIn("<!--PAGESCALE-->", older)
        refreshed = render.refresh_sitemap(older, [])
        self.assert_in_head_once(refreshed)


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.state = support.sample_state()

    def test_live_page_passes_the_contract(self):
        html = render.render_page(self.state, mode="live")
        fails = [str(f) for f in contract.check(html, mode="live")
                 if f.level == "FAIL"]
        self.assertEqual(fails, [])

    def test_archive_page_passes_the_contract(self):
        html = render.render_page(self.state, mode="archive", slug="2026/08/04")
        fails = [str(f) for f in contract.check(html, mode="archive")
                 if f.level == "FAIL"]
        self.assertEqual(fails, [])

    def test_no_template_slots_survive(self):
        for mode, slug in (("live", ""), ("archive", "2026/08/04")):
            with self.subTest(mode=mode):
                html = render.render_page(self.state, mode=mode, slug=slug)
                self.assertEqual(render.unfilled(html), [])

    def test_archive_page_is_self_referential_and_static(self):
        html = render.render_page(self.state, mode="archive", slug="2026/08/04")
        url = f"{config.SITE}/breaking/2026/08/04"
        self.assertIn(f'<link rel="canonical" href="{url}">', html)
        self.assertIn(f'content="{url}"', html)
        # A frozen page that reloads forever is churn for the reader and a bad
        # signal for crawlers.
        self.assertNotIn("http-equiv=\"refresh\"", html)
        self.assertIn("NewsArticle", html)
        self.assertNotIn("LiveBlogPosting", html)

    def test_live_page_is_a_live_blog_with_per_update_timestamps(self):
        html = render.render_page(self.state, mode="live")
        payload = json.loads(
            re.search(r'application/ld\+json">\n(.*?)\n    </script>', html, re.S)
            .group(1).replace("<\\/", "</"))
        live = next(n for n in payload["@graph"]
                    if n["@type"] == "LiveBlogPosting")
        stamps = {u["datePublished"] for u in live["liveBlogUpdate"]}
        self.assertGreater(len(stamps), 1,
                           "every update carries the render instant instead of its own time")
        self.assertLess(live["coverageStartTime"], live["coverageEndTime"])

    def test_timeline_indices_are_sequential(self):
        html = render.render_page(self.state, mode="live")
        found = [int(i) for i in re.findall(
            r'<li class="tl-item" style="--i:(\d+)"', html)]
        self.assertEqual(found, list(range(len(found))))
        self.assertEqual(len(found), len(self.state["lead"]["developments"]))


class EscapingTest(unittest.TestCase):
    def setUp(self):
        blob = (support.FIXTURES / "hostile.xml").read_bytes()
        self.items = feeds.parse_rss(blob, feed_id="hostile")
        self.state = support.sample_state()
        self.state["other_stories"] = [
            {"url": i.url, "title": i.title, "summary": i.summary,
             "outlet": i.outlet, "when": ""} for i in self.items]

    def test_hostile_feed_titles_are_escaped(self):
        html = render.render_page(self.state, mode="live")
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("onerror=alert", html)
        # Exactly one real script element pair plus the JSON-LD block and the
        # page-scale script; a title that closes <script> would add more.
        self.assertEqual(html.count("</script>"), 3)

    def test_javascript_urls_never_reach_an_href(self):
        html = render.render_page(self.state, mode="live")
        self.assertNotIn("javascript:", html)
        self.assertNotIn('href="javascript', html)

    def test_jsonld_cannot_break_out_of_its_script_element(self):
        self.state["lead"]["headline"] = "</script><script>alert(1)</script> जांच"
        html = render.render_page(self.state, mode="live")
        block = re.search(r'application/ld\+json">\n(.*?)\n    </script>',
                          html, re.S).group(1)
        self.assertNotIn("</script", block)
        json.loads(block.replace("<\\/", "</"))     # still valid JSON

    def test_contract_rejects_an_unescaped_script_in_jsonld(self):
        html = render.render_page(support.sample_state(), mode="live")
        broken = html.replace('"@context": "https://schema.org"',
                              '"@context": "</script>"', 1)
        messages = [f.message for f in contract.check(broken, mode="live")]
        self.assertTrue(any("</script>" in m for m in messages), messages)


class FallbackTest(unittest.TestCase):
    """Keep-the-last-page must touch exactly one line."""

    def test_refresh_checked_changes_only_the_checked_stamp(self):
        state = support.sample_state(hours_ago=3)
        html = render.render_page(state, mode="live")
        generated = parse_iso(state["generated_at"])
        updated = render.refresh_checked(html, now_utc() + timedelta(hours=2),
                                         generated)
        changed = [line for line in difflib.unified_diff(
            html.splitlines(), updated.splitlines(), lineterm="", n=0)
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))]
        self.assertEqual(len(changed), 2, f"expected one changed line, got {changed}")
        self.assertTrue(all("CHECKED" in line for line in changed))

    def test_refreshed_page_still_passes_the_contract(self):
        state = support.sample_state(hours_ago=3)
        html = render.render_page(state, mode="live")
        updated = render.refresh_checked(
            html, now_utc() + timedelta(hours=2), parse_iso(state["generated_at"]))
        fails = [str(f) for f in contract.check(updated, mode="live")
                 if f.level == "FAIL"]
        self.assertEqual(fails, [])

    def test_a_page_without_the_anchor_is_left_alone(self):
        self.assertIsNone(render.refresh_checked(
            "<html><body>hand-edited</body></html>", now_utc(), now_utc()))

    def test_checked_element_is_absent_when_there_is_nothing_to_say(self):
        # An empty span would render a stray middot from .checked::before.
        state = support.sample_state(hours_ago=0.5, checked_hours_ago=0.5)
        html = render.render_page(state, mode="live")
        self.assertIn("<!--CHECKED--><!--/CHECKED-->", html)
        self.assertNotIn('class="checked"', html)


class ContractTest(unittest.TestCase):
    def test_missing_section_is_a_failure(self):
        html = render.render_page(support.sample_state(), mode="live")
        broken = html.replace('<section class="accountability fade-in">',
                              '<section class="gone">', 1)
        fails = [f.message for f in contract.check(broken, mode="live")
                 if f.level == "FAIL"]
        self.assertTrue(any("जवाबदेही" in m for m in fails), fails)

    def test_leftover_template_slot_is_a_failure(self):
        html = render.render_page(support.sample_state(), mode="live")
        broken = html.replace("<h1>", "<h1>{{HEADLINE}}", 1)
        fails = [f.message for f in contract.check(broken, mode="live")
                 if f.level == "FAIL"]
        self.assertTrue(any("unfilled" in m for m in fails), fails)

    def test_skeleton_placeholder_text_is_a_failure(self):
        html = render.render_page(support.sample_state(), mode="live")
        broken = html.replace("</h1>", " यहाँ दिन की प्रमुख खबर आएगा</h1>", 1)
        fails = [f.message for f in contract.check(broken, mode="live")
                 if f.level == "FAIL"]
        self.assertTrue(any("placeholder" in m for m in fails), fails)

    def test_a_clean_page_has_no_latin_leaks(self):
        html = render.render_page(support.sample_state(), mode="live")
        self.assertEqual(contract.latin_leaks(html), [])

    def test_latin_in_a_card_title_is_detected_and_warned(self):
        html = render.render_page(support.sample_state(), mode="live")
        broken = html.replace("<h3>", "<h3>Breaking ", 1)
        self.assertTrue(contract.latin_leaks(broken))
        # A WARN (not a FAIL) in the shared checker, so a page published before
        # the harness landed does not hard-fail CI; generation enforces the
        # hard stop.
        warns = [f.message for f in contract.check(broken, mode="live")
                 if f.level == "WARN"]
        self.assertTrue(any("Latin" in m for m in warns), warns)

    def test_the_footer_and_links_are_not_treated_as_leaks(self):
        # X.com/Manzill and news.manzill.com are Latin by design and live in the
        # footer, not in a Hindi-only slot.
        html = render.render_page(support.sample_state(), mode="live")
        self.assertIn("X.com/Manzill", html)
        self.assertEqual(contract.latin_leaks(html), [])

    def test_an_escaped_ampersand_is_not_a_leak(self):
        # esc() renders & " ' as &amp; &quot; &#x27;. Those entity names are
        # Latin letters no reader ever sees, and counting them as English froze
        # the hourly run (issue #99).
        card = "<h3>" + esc("जयपुर में बारिश & जलभराव से मुश्किलें") + "</h3>"
        self.assertEqual(contract.latin_leaks(card), [])

    def test_an_escaped_quote_is_not_a_leak(self):
        quoted = esc("अधिकारी ने कहा " + chr(34) + "जाँच जारी है" + chr(34))
        self.assertEqual(contract.latin_leaks("<h3>" + quoted + "</h3>"), [])

    def test_an_escaped_apostrophe_is_not_a_leak(self):
        card = '<p class="desc">' + esc("जयपुर'स सड़कें") + "</p>"
        self.assertEqual(contract.latin_leaks(card), [])

    def test_real_latin_beside_an_entity_is_still_caught(self):
        card = "<h3>" + esc("Jaipur roads & drains") + "</h3>"
        self.assertTrue(contract.latin_leaks(card))

    # The frozen pages predate this generator and do not satisfy today's full
    # contract — verified by inspecting all thirteen:
    #   * none has a <!--CHECKED--> anchor, all carry the old live auto-refresh,
    #     and all use LiveBlogPosting rather than NewsArticle;
    #   * their stylesheets are earlier revisions (13,559 and 13,786 chars
    #     against today's 14,116) — only 08/01 and 08/02 match, which is exactly
    #     what the placeholder preserved;
    #   * 07/21-07/28 have no जवाबदेही card and an empty <ul class="timeline">:
    #     both the accountability section and populated timeline steps were
    #     introduced on 07/29;
    #   * 07/29 is missing यह भी ब्रेकिंग — a generation that ran out of room and
    #     dropped its last field, which is the failure the writer schema's field
    #     ordering and the tail pass now exist to prevent.
    # So what we assert about them is that their skeleton is still intact.
    LEGACY_SKELETON = [
        '<header class="breaking-banner">', '<div class="livebar">',
        '<section class="hero">', "<h1>", '<ul class="timeline">',
        "<footer>", "IntersectionObserver", "<style>", "application/ld+json",
    ]

    def test_frozen_snapshots_are_structurally_intact(self):
        """The 13 published snapshots are load-bearing history; keep them valid."""
        pages = sorted(config.BREAKING_DIR.glob("*/*/*/index.html"))
        self.assertGreaterEqual(len(pages), 13)
        for page in pages:
            with self.subTest(page=str(page)):
                html = page.read_text(encoding="utf-8", errors="replace")
                missing = [f for f in self.LEGACY_SKELETON if f not in html]
                self.assertEqual(missing, [], f"{page.name}: {missing}")

    def test_the_two_newest_frozen_pages_match_the_preserved_stylesheet(self):
        """style.css is the stylesheet as last emitted, so these must match."""
        for slug in ("2026/08/01", "2026/08/02"):
            with self.subTest(slug=slug):
                page = config.BREAKING_DIR / slug / "index.html"
                published = STYLE_RE.search(
                    page.read_text(encoding="utf-8", errors="replace")).group(1)
                expected = (config.TEMPLATES / "style.css").read_text(
                    encoding="utf-8").rstrip("\n")
                self.assertEqual(published, expected)


class ArchiveIndexTest(unittest.TestCase):
    def test_index_lists_every_snapshot_on_disk(self):
        from breaking import syndicate
        days = syndicate.scan_archive(config.BREAKING_DIR)
        html = render.render_archive_index([d.as_dict() for d in days])
        self.assertEqual(render.unfilled(html), [])
        for day in days:
            self.assertIn(day.url, html, f"{day.slug} missing from the index")

    def test_index_survives_an_empty_archive(self):
        html = render.render_archive_index([])
        self.assertEqual(render.unfilled(html), [])
        self.assertIn("empty-note", html)


if __name__ == "__main__":
    unittest.main()
