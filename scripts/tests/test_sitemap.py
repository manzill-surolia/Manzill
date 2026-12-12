"""Sitemap <lastmod> resolution, and the HTML sitemap page (/sitemap).

The sitemap is generated in the same workflow step sequence that commits the
pages it describes, so "when was this page last changed" has two answers: what
git records, and what is about to be committed. Getting that wrong is silent —
the file still renders, it just claims a date one snapshot behind the page — and
it surfaces later as a determinism failure on an unrelated pull request.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "build_sitemap.py"


def load_module(root: Path):
    """Import build_sitemap with its ROOT pointed at a throwaway repo."""
    spec = importlib.util.spec_from_file_location(f"_sitemap_{root.name}", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = root
    module.SITEMAP_PATH = root / "sitemap.xml"
    return module


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True,
                   capture_output=True, text=True)


class RepoTestCase(unittest.TestCase):
    """A throwaway git repo with build_sitemap pointed at it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="sitemap-test-")
        self.root = Path(self._tmp.name)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "Test")
        self.module = load_module(self.root)
        self.today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def tearDown(self):
        self._tmp.cleanup()

    def page(self, slug: str, body: str = "<html></html>") -> Path:
        path = self.root / slug / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def commit(self, when: str) -> None:
        git(self.root, "add", "-A")
        env = f"{when}T12:00:00+00:00"
        subprocess.run(
            ["git", "commit", "-q", "-m", "page", "--date", env],
            cwd=self.root, check=True, capture_output=True, text=True,
            env={**dict(__import__("os").environ), "GIT_COMMITTER_DATE": env},
        )


class GitLastmodTest(RepoTestCase):

    def test_a_committed_page_keeps_its_commit_date(self):
        path = self.page("alpha")
        self.commit("2026-08-14")
        self.assertEqual(self.module.git_lastmod(path, self.today), "2026-08-14")

    def test_a_page_with_pending_edits_is_dated_today(self):
        """The daily-snapshot case: the page is written, the sitemap is built,
        and both are committed together. Dating it by its previous commit is
        what left the sitemap a day behind the page."""
        path = self.page("alpha")
        self.commit("2026-08-14")
        path.write_text("<html>updated</html>", encoding="utf-8")
        self.assertEqual(self.module.git_lastmod(path, self.today), self.today)

    def test_a_staged_page_is_also_dated_today(self):
        path = self.page("alpha")
        self.commit("2026-08-14")
        path.write_text("<html>updated</html>", encoding="utf-8")
        git(self.root, "add", "-A")
        self.assertEqual(self.module.git_lastmod(path, self.today), self.today)

    def test_an_untracked_page_is_dated_today(self):
        path = self.page("alpha")
        self.commit("2026-08-14")
        fresh = self.page("beta")
        self.assertEqual(self.module.git_lastmod(fresh, self.today), self.today)
        # The committed one is unaffected by its neighbour being dirty.
        self.assertEqual(self.module.git_lastmod(path, self.today), "2026-08-14")

    def test_a_clean_tree_never_consults_the_fallback(self):
        """Every CI run and every clean checkout takes the git path, so the
        determinism check behaves exactly as it did before."""
        first = self.page("alpha")
        self.commit("2026-08-14")
        second = self.page("beta")
        self.commit("2026-08-15")
        self.assertEqual(self.module.git_lastmod(first, self.today), "2026-08-14")
        self.assertEqual(self.module.git_lastmod(second, self.today), "2026-08-15")


class HtmlSitemapTest(RepoTestCase):
    """/sitemap (sitemap/index.html): what it lists, and that it is stable."""

    def setUp(self):
        super().setUp()
        self.page("", "<title>Home</title>")
        self.page("grc-decoded", "<title>GRC</title>")
        self.page("jaipur-news",
                  '<title>Jaipur News &mdash; Updates | Manzill</title>'
                  '<meta name="description" content="Local news.">')
        self.page("landing",
                  '<title>Landing &mdash; Page | Manzill</title>'
                  '<meta name="description" content="A landing page.">')
        self.page("cybersecurity-certifications", "<title>Redirect stub</title>")
        self.page("hidden", '<meta name="robots" content="noindex, follow">')
        self.page("sitemap", "<title>old copy</title>")
        self.commit("2026-08-14")
        self.now = datetime(2026, 8, 20, tzinfo=timezone.utc)
        self.page_html = self.module.render_sitemap_html(self.root, self.now)
        self.grid = self.page_html[self.page_html.index('<div class="sm-grid">'):]

    def test_every_live_page_is_listed_once_with_its_title_linked(self):
        for href in ('href="/"', 'href="/grc-decoded"', 'href="/landing"'):
            self.assertEqual(self.grid.count(href), 1, href)
        self.assertIn('<a href="/grc-decoded">GRC, Decoded</a>', self.grid)
        self.assertIn('<time datetime="2026-08-14">Updated 14 Aug 2026</time>', self.grid)

    def test_pages_are_grouped_like_the_navigation(self):
        group = self.grid.index(">Frameworks &amp; GRC</h2>")
        self.assertLess(group, self.grid.index('href="/grc-decoded"'))
        self.assertNotIn(">Regulations</h2>", self.grid)  # no page of it exists here

    def test_a_page_outside_the_navigation_goes_under_more_pages(self):
        more = self.grid.index(">More pages</h2>")
        entry = self.grid.index('<a href="/landing">Landing &mdash; Page</a>')
        self.assertLess(more, entry)
        self.assertIn('<span class="sm-desc">A landing page.</span>', self.grid)

    def test_a_landing_page_links_to_its_live_site_without_a_date(self):
        more = self.grid.index(">More pages</h2>")
        entry = ('<li><a href="https://news.manzill.com/">Jaipur News &mdash; Updates</a>'
                 '<span class="sm-desc">Local news.</span></li>')
        self.assertLess(more, self.grid.index(entry))
        self.assertEqual(self.grid.count('href="https://news.manzill.com/"'), 1)
        self.assertNotIn('href="/jaipur-news"', self.grid)

    def test_stubs_noindex_pages_and_the_sitemap_itself_are_left_out(self):
        for href in ('href="/cybersecurity-certifications"', 'href="/hidden"', 'href="/sitemap"'):
            self.assertNotIn(href, self.page_html)

    def test_the_ai_sites_are_listed(self):
        ai = self.grid[self.grid.index(">AI sites</h2>"):]
        for url in ("https://ai.manzill.com/", "https://advocate.manzill.com/"):
            self.assertEqual(ai.count(f'href="{url}"'), 1, url)
        self.assertNotIn("news.manzill.com", ai)  # already linked from Jaipur News

    def test_it_has_no_top_bar(self):
        # The owner had the header row taken off this page: it is itself the list of pages.
        for part in ('class="topbar"', "linkedin.com", "github.com", "Cyber security analysis</a>"):
            self.assertNotIn(part, self.page_html)

    def test_it_is_deterministic(self):
        self.assertEqual(self.page_html, self.module.render_sitemap_html(self.root, self.now))

    def test_main_writes_the_page_and_lists_it_in_the_xml(self):
        self.module.main()
        written = (self.root / "sitemap" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<link rel="canonical" href="https://www.manzill.com/sitemap">', written)
        xml = (self.root / "sitemap.xml").read_text(encoding="utf-8")
        self.assertIn("<loc>https://www.manzill.com/sitemap</loc>", xml)


if __name__ == "__main__":
    unittest.main()
