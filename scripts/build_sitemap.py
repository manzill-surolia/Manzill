#!/usr/bin/env python3
"""Generate www.manzill.com/sitemap.xml and the HTML sitemap page /sitemap.

A route on this static GitHub Pages site is any folder containing an
`index.html` (the repo-root `index.html` is the homepage `/`). This script walks
the repo, discovers those routes, and rewrites the root `sitemap.xml` so a newly
added page is picked up automatically — no more hand-editing the XML.

Per-route <changefreq>/<priority> come from META (below) with a sensible default
for new pages; <lastmod> is the page's last git commit date. The output is
deterministic, so re-running with no page changes leaves sitemap.xml untouched.

The same run writes sitemap/index.html, the sitemap for readers (and a crawl path for
search engines): every discovered page's title, linked, with its one-line description
and the date it was last updated, grouped like the "All pages" navigation (NAV_GROUPS in
build_article_links.py); pages outside PAGES under "More pages"; then the owner's AI
sites (AI_SITES). It is written first, so its own <lastmod> is today when it changed.

Runs from GitHub Actions (.github/workflows/sitemap.yml) on any push that adds or
changes a page; also runnable locally:

    python scripts/build_sitemap.py
"""

from __future__ import annotations

import html
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_article_links as bal  # noqa: E402

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # pragma: no cover - fallback if tzdata unavailable
    from datetime import timedelta
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")

# --------------------------------------------------------------------------- #
# Paths / config
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).resolve().parent.parent
SITEMAP_PATH = ROOT / "sitemap.xml"
# The HTML sitemap: slug "sitemap", i.e. sitemap/index.html, served at /sitemap.
HTML_SLUG = bal.SITEMAP_SLUG

SITE = "https://www.manzill.com"

# Top-level folders that are not published pages. Any directory whose path
# contains one of these segments (or a dotfolder like .git/.github) is skipped
# during discovery.
EXCLUDE_DIRS = {".github", "scripts", "docs", "node_modules"}

# Retired slugs that now hold a redirect stub (moved to a new URL). Their
# index.html only meta-refreshes to the new canonical path, so they must stay
# out of the sitemap. Add the OLD slug here whenever a page is renamed.
REDIRECT_SLUGS = {"cybersecurity-certifications", "security-tooling-landscape", "iso-27001-2022-controls"}

# Live pages deliberately left out of the sitemap. Matching is on the EXACT slug,
# not the path segment. Normally empty — a page that should not be indexed is
# better off saying so itself (see NOINDEX_RE below), which keeps the page and
# the sitemap from ever disagreeing.
UNLISTED_SLUGS: set[str] = set()

# On /sitemap (the HTML page only, not sitemap.xml), these landing pages are listed under
# their own title and description but link to the live site they introduce, with no date.
EXTERNAL_HREFS = {"jaipur-news": "https://news.manzill.com/",
                  "jaipur-properties": "https://property.manzill.com/"}

# A page that declares `robots: noindex` is skipped automatically. Advertising a
# noindex page in the sitemap tells crawlers two contradictory things, and
# maintaining a hand-written exclusion list alongside the pages themselves is how
# they drift apart. It also keeps out breaking/: /breaking moved to
# news.manzill.com/breaking (News repo) in Dec 2026, and every old URL here is a
# noindex redirect stub.
NOINDEX_RE = re.compile(
    r'<meta\s+name=["\']robots["\']\s+content=["\'][^"\']*\bnoindex\b',
    re.IGNORECASE)

# Per-route <changefreq>/<priority>. Keyed by slug ("" is the homepage). Any
# route not listed here — e.g. a page added in the future — uses DEFAULT_META,
# so a new page needs zero config to land in the sitemap. Tune a specific page
# by adding an entry here.
DEFAULT_META = {"changefreq": "weekly", "priority": "0.8"}
META = {
    "": {"changefreq": "monthly", "priority": "1.0"},
    "manzill-surolia": {"changefreq": "monthly", "priority": "0.9"},
    "jaipur-news": {"changefreq": "daily", "priority": "0.8"},
    "jaipur-properties": {"changefreq": "weekly", "priority": "0.8"},
    HTML_SLUG: {"changefreq": "daily", "priority": "0.5"},
}

# Prefix rules (compiled regex, meta), consulted before DEFAULT_META — for a
# family of pages that share one cadence. Empty since the dated /breaking
# snapshots moved to news.manzill.com.
META_PREFIX: list[tuple[re.Pattern, dict]] = []


def meta_for(slug: str) -> dict:
    if slug in META:
        return META[slug]
    for pattern, meta in META_PREFIX:
        if pattern.match(slug):
            return meta
    return DEFAULT_META


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #
def discover_slugs(root: Path) -> list[str]:
    """Return route slugs for every folder containing an index.html.

    The repo-root index.html maps to the homepage slug "" (URL "/"); a page at
    `<slug>/index.html` maps to slug "<slug>" (URL "/<slug>"). Excluded and
    hidden directories are skipped at any depth.
    """
    slugs: list[str] = []
    for path in root.rglob("index.html"):
        rel = path.parent.relative_to(root)
        parts = rel.parts  # () for the repo root
        if any(p in EXCLUDE_DIRS or p.startswith(".") for p in parts):
            continue
        slug = "/".join(parts)
        if slug in REDIRECT_SLUGS or slug in UNLISTED_SLUGS:
            continue
        if NOINDEX_RE.search(path.read_text(encoding="utf-8", errors="replace")):
            continue
        slugs.append(slug)
    return slugs


def url_for(slug: str) -> str:
    """Map a slug to its canonical URL (homepage keeps its trailing slash)."""
    return SITE + "/" if slug == "" else f"{SITE}/{slug}"


def _is_uncommitted(index_path: Path) -> bool:
    """True when the path has staged or unstaged changes, or is untracked."""
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain", "--", str(index_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return bool(out)
    except Exception:
        return False


def git_lastmod(index_path: Path, fallback: str) -> str:
    """Last git commit date (YYYY-MM-DD) of a page's index.html.

    Requires full git history (checkout with fetch-depth: 0 in CI). Falls back to
    `fallback` for untracked pages or when git is unavailable.

    A page with uncommitted changes is dated `fallback` (today) rather than by its
    previous commit, because today is the date it is about to be committed. (The
    old /breaking daily snapshot job wrote a page, ran this and committed both in
    one go; consulting git there reported the *previous* snapshot's date and left
    sitemap.xml permanently one day behind, failing the determinism check.) A clean
    tree — every CI run, and any working copy with nothing pending — never takes
    this branch and resolves dates from git exactly as before.
    """
    if _is_uncommitted(index_path):
        return fallback
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "--", str(index_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if out:
            return out
    except Exception:
        pass
    return fallback


# --------------------------------------------------------------------------- #
# Render
# --------------------------------------------------------------------------- #
def render_sitemap(root: Path, now: datetime) -> str:
    today = now.astimezone(IST).strftime("%Y-%m-%d")
    # Homepage ("") first, then routes alphabetically — a stable order keeps the
    # output deterministic so unchanged runs produce no diff.
    slugs = sorted(set(discover_slugs(root)), key=lambda s: (s != "", s))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for slug in slugs:
        meta = meta_for(slug)
        index_path = root / slug / "index.html" if slug else root / "index.html"
        lastmod = git_lastmod(index_path, today)
        lines += [
            "  <url>",
            f"    <loc>{html.escape(url_for(slug), quote=False)}</loc>",
            f"    <lastmod>{lastmod}</lastmod>",
            f"    <changefreq>{meta['changefreq']}</changefreq>",
            f"    <priority>{meta['priority']}</priority>",
            "  </url>",
        ]
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# The HTML sitemap (/sitemap)
# --------------------------------------------------------------------------- #
TITLE_RE = re.compile(r"<title>\s*(.*?)\s*</title>", re.IGNORECASE | re.DOTALL)
# "Jaipur News — Latest … | Manzill" -> "Jaipur News — Latest …"
TITLE_SUFFIX_RE = re.compile(r"\s*\|\s*Manzill[^|]*$")


DESC_RE = re.compile(r'<meta\s+name="description"\s+content="([^"]*)"', re.IGNORECASE)


def page_title_desc(root: Path, slug: str) -> tuple[str, str]:
    """A page outside PAGES is listed under its <title> (minus the site-name suffix)
    and its meta description."""
    text = (root / slug / "index.html").read_text(encoding="utf-8", errors="replace")
    m, d = TITLE_RE.search(text), DESC_RE.search(text)
    title = re.sub(r"\s+", " ", TITLE_SUFFIX_RE.sub("", m.group(1)) if m else "").strip()
    return title or "/" + slug, d.group(1).strip() if d else ""


def nice_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def _entry(href: str, title: str, desc: str, iso: str | None = None) -> str:
    when = f' <time datetime="{iso}">Updated {nice_date(iso)}</time>' if iso else ""
    desc = f'<span class="sm-desc">{desc}</span>' if desc else ""
    return f'          <li><a href="{href}">{title}</a>{when}{desc}</li>'


def _group(gid: str, name: str, entries: list[str]) -> str:
    return (f'      <section class="sm-group" aria-labelledby="{gid}">\n'
            f'        <h2 id="{gid}">{name}</h2>\n'
            "        <ul>\n" + "\n".join(entries) + "\n        </ul>\n"
            "      </section>")


def render_sitemap_html(root: Path, now: datetime) -> str:
    """sitemap/index.html: every discovered page (but itself) and the AI sites."""
    today = now.astimezone(IST).strftime("%Y-%m-%d")
    found = set(discover_slugs(root)) - {HTML_SLUG}

    def lastmod(slug: str) -> str:
        return git_lastmod(root / slug / "index.html" if slug else root / "index.html", today)

    groups, listed = [], set()
    for name, slugs in bal.NAV_GROUPS:
        entries = []
        for slug in slugs:
            if slug in found:
                title, desc = bal.BY_SLUG[slug]
                entries.append(_entry(bal.href(slug), title, desc, lastmod(slug)))
                listed.add(slug)
        if entries:
            gid = "g-" + re.sub(r"[^a-z0-9]+", "-", html.unescape(name).lower()).strip("-")
            groups.append(_group(gid, name, entries))
    more = sorted(found - listed)
    if more:
        groups.append(_group("g-more", "More pages", [
            _entry(EXTERNAL_HREFS[slug], *page_title_desc(root, slug)) if slug in EXTERNAL_HREFS
            else _entry(bal.href(slug), *page_title_desc(root, slug), lastmod(slug)) for slug in more]))
    groups.append(_group("g-ai-sites", "AI sites", [
        _entry(url, f"{name} &mdash; {domain}", desc) for url, name, domain, desc in bal.AI_SITES]))

    count = len(found)
    desc = (f"Every page on www.manzill.com ({count}), grouped by topic with the date each was "
            "last updated: cyber security, GRC and AI analyses by Manzill Surolia, plus the AI "
            "sites for cyber security and advocates.")
    url = url_for(HTML_SLUG)
    return SITEMAP_HTML.format(
        desc=desc, url=url, site=SITE, count=count, page_scale=bal.PAGE_SCALE, css=bal.CSS,
        groups="\n".join(groups),
    )


SITEMAP_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
    <!-- Generated by scripts/build_sitemap.py (CI: .github/workflows/sitemap.yml). Do not edit. -->
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="robots" content="index, follow">
    <meta name="theme-color" content="#0e3a5f">

    <title>Sitemap: Every Page | Manzill Surolia</title>
    <meta name="description" content="{desc}">
    <meta name="author" content="Manzill Surolia">

    <link rel="canonical" href="{url}">
    <link rel="icon" href="/favicon.svg" type="image/svg+xml">
    <link rel="icon" type="image/png" sizes="512x512" href="/icon.png">
    <link rel="apple-touch-icon" href="/icon.png">
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;800;900&display=swap">

    <meta property="og:type" content="website">
    <meta property="og:site_name" content="Manzill Surolia">
    <meta property="og:locale" content="en_US">
    <meta property="og:title" content="Sitemap: Every Page">
    <meta property="og:description" content="{desc}">
    <meta property="og:url" content="{url}">
    <meta property="og:image" content="{site}/manzill-og.png">
    <meta property="og:image:alt" content="Manzill Surolia">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="Sitemap: Every Page">
    <meta name="twitter:description" content="{desc}">
    <meta name="twitter:image" content="{site}/manzill-og.png">
    <meta name="twitter:image:alt" content="Manzill Surolia">

    <script type="application/ld+json">
    {{
      "@context": "https://schema.org",
      "@graph": [
        {{
          "@type": "CollectionPage",
          "@id": "{url}#webpage",
          "url": "{url}",
          "name": "Sitemap: Every Page",
          "description": "{desc}",
          "isPartOf": {{ "@id": "{site}/#website" }},
          "author": {{ "@id": "{site}/#person" }},
          "breadcrumb": {{ "@id": "{url}#breadcrumb" }}
        }},
        {{
          "@type": "BreadcrumbList",
          "@id": "{url}#breadcrumb",
          "itemListElement": [
            {{ "@type": "ListItem", "position": 1, "name": "Cyber security analysis", "item": "{site}/" }},
            {{ "@type": "ListItem", "position": 2, "name": "Sitemap", "item": "{url}" }}
          ]
        }}
      ]
    }}
    </script>

    {page_scale}

    <style>
:root {{
  --brand: #0e3a5f; --brand-dark: #082438; --link: #0d5d92; --accent: #12a5b8;
  --bg: #f6f8fa; --surface: #ffffff; --text: #0f1a24; --muted: #55636e; --border: #dde4ea;
  --shadow: 0 1px 3px rgba(0,0,0,.06), 0 4px 12px rgba(0,0,0,.04); --radius: 12px;
}}
@media (prefers-color-scheme: dark) {{
  :root {{ --link: #5cb3e0; --bg: #0d1117; --surface: #161b22; --text: #e6edf3; --muted: #8b98a5; --border: #26303b;
          --shadow: 0 1px 3px rgba(0,0,0,.4), 0 4px 12px rgba(0,0,0,.3); }}
}}
* {{ box-sizing: border-box; }}
html {{ -webkit-text-size-adjust: 100%; }}
body {{ margin: 0; font-family: 'Inter', system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; background: var(--bg); color: var(--text); line-height: 1.55; -webkit-font-smoothing: antialiased; }}
a {{ color: inherit; text-decoration: none; }}
main {{ max-width: 1100px; margin: 0 auto; padding: 20px 16px 60px; }}
.hero {{ margin: 26px 0 18px; }}
.hero h1 {{ font-size: clamp(1.5rem, 3.2vw, 2.05rem); line-height: 1.12; letter-spacing: -.015em; margin: 0; font-weight: 800; }}
.hero .sub {{ margin: .5rem 0 0; color: var(--muted); font-size: clamp(1rem, 2.2vw, 1.18rem); }}
.hero .sub a {{ color: var(--link); font-weight: 700; }}
.sm-grid {{ columns: 3 300px; column-gap: 22px; }}
.sm-group {{ break-inside: avoid; margin: 0 0 22px; padding: 14px 16px 6px; background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--accent); border-radius: var(--radius); box-shadow: var(--shadow); }}
.sm-group h2 {{ margin: 0 0 6px; font-size: .78rem; font-weight: 800; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }}
.sm-group ul {{ list-style: none; margin: 0; padding: 0; }}
.sm-group li {{ padding: 8px 0; border-top: 1px solid var(--border); line-height: 1.35; }}
.sm-group li:first-child {{ border-top: 0; }}
.sm-group li > a {{ color: var(--link); font-weight: 700; }}
.sm-group li > a:hover {{ text-decoration: underline; }}
.sm-group time {{ margin-left: 6px; font-size: .74rem; color: var(--muted); white-space: nowrap; }}
.sm-desc {{ display: block; margin-top: 2px; font-size: .82rem; color: var(--muted); }}
.sm-foot {{ margin: 8px 0 0; font-size: .86rem; color: var(--muted); }}
.sm-foot a {{ color: var(--link); font-weight: 700; }}
{css}
    </style>
</head>
<body>
    <main>
      <section class="hero">
        <h1>Sitemap</h1>
        <p class="sub">All {count} pages on this site, grouped by topic, with the date each was last updated. By <a href="/manzill-surolia" rel="author">Manzill Surolia</a>.</p>
      </section>

      <div class="sm-grid">
{groups}
      </div>

      <p class="sm-foot">For search engines: <a href="/sitemap.xml">sitemap.xml</a>. This page is rebuilt automatically whenever a page changes. &copy; 2026 Manzill Surolia.</p>
    </main>
</body>
</html>
"""


def write_if_changed(path: Path, text: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def main() -> None:
    now = datetime.now(timezone.utc)
    # The HTML first: sitemap.xml then dates /sitemap today if it just changed.
    page = render_sitemap_html(ROOT, now)
    html_path = ROOT / HTML_SLUG / "index.html"
    changed = write_if_changed(html_path, page)
    print(f"{'Wrote' if changed else 'Unchanged:'} {html_path.relative_to(ROOT)}.")
    xml = render_sitemap(ROOT, now)
    SITEMAP_PATH.write_text(xml)
    count = xml.count("<url>")
    print(f"Wrote {SITEMAP_PATH.relative_to(ROOT)} with {count} URL(s).")


if __name__ == "__main__":
    main()
