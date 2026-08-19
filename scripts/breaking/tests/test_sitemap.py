"""Sitemap <lastmod> resolution.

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

_SCRIPT = Path(__file__).resolve().parents[2] / "build_sitemap.py"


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


class GitLastmodTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
