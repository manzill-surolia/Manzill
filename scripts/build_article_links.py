#!/usr/bin/env python3
"""Keep the shared navigation blocks on the cyber-security pages in sync.

Each cyber-security page (the homepage plus every article folder) carries its CSS
inline, so the blocks every page shares would otherwise be hand-copied into each
file. This script owns four anchored blocks on every page in ``PAGES``:

* ``<!--TOPBAR-->``   LinkedIn and GitHub, and under them "Cyber security analysis"
                      (links to the homepage), above the ``<h1>``.
* ``<!--ALLPAGES-->`` the sidebar "All pages" card: every page in ``PAGES``, the
                      current one shown unlinked.
* ``<!--RELATED-->``  "Related pages" at the bottom of the article: three cards
                      (title + the page's meta description), picked by hand in ``PAGES``.
* ``/* ARTICLE-LINKS */`` the CSS for the three blocks, at the end of ``<style>``.

On a page that has no anchors yet, the first run puts them in place of the old
markup (the dated ``eyebrow`` line and the "More analysis" card). Later runs only
rewrite what sits between the anchors, so a second run changes nothing.

To add an article: add it to ``PAGES`` (slug, title, one-line description, three
related slugs), point a few existing pages' ``related`` at it if it fits, and run

    python scripts/build_article_links.py

Stdlib only; like ``build_og_images.py`` it is run by hand and its output committed.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://www.manzill.com/"

# (slug, title, description, related slugs). "" is the homepage.
PAGES: list[tuple[str, str, str, tuple[str, str, str]]] = [
    ("", "Regulatory Controls, Decoded",
     "58 security &amp; privacy frameworks, vectorised",
     ("choosing-a-security-framework", "iso-27001-2022", "cyber-crime-and-law-in-india")),
    ("iso-27001-2022", "ISO 27001:2013 &rarr; 2022, Quantified",
     "114 controls became 93 &mdash; what actually moved",
     ("", "choosing-a-security-framework", "cybersecurity-kpis")),
    ("cybersecurity-tooling-landscape", "Cybersecurity Tooling Landscape, Mapped",
     "~150 tools across 17 categories, mapped to 6 jobs",
     ("soc-siem-soar", "12-pillars-of-cyber-defense", "saml-oauth-ssh")),
    ("choosing-a-security-framework", "Choosing a Security Framework",
     "10 frameworks, one decision",
     ("grc-decoded", "iso-27001-2022", "cybersecurity-certification-map")),
    ("12-pillars-of-cyber-defense", "12 Pillars of Cyber Defense",
     "The defense-in-depth blueprint, mapped",
     ("cybersecurity-tooling-landscape", "soc-siem-soar", "evolution-of-cybersecurity")),
    ("soc-siem-soar", "SOC &middot; SIEM &middot; SOAR",
     "What each layer of the detection pipeline does",
     ("cybersecurity-tooling-landscape", "cybersecurity-kpis", "12-pillars-of-cyber-defense")),
    ("cybersecurity-kpis", "Cybersecurity KPIs",
     "24 metrics, 8 domains, the two clocks that matter",
     ("soc-siem-soar", "ciso-cybersecurity-strategy", "12-pillars-of-cyber-defense")),
    ("cybersecurity-certification-map", "Cybersecurity Certification Map",
     "40+ certs across 8 domains &mdash; pick a lane",
     ("choosing-a-security-framework", "12-pillars-of-cyber-defense", "evolution-of-cybersecurity")),
    ("cyber-crime-and-law-in-india", "Cyber Crime &amp; Law in India",
     "IT Act sections &amp; penalties, corrected",
     ("", "ai-security", "choosing-a-security-framework")),
    ("evolution-of-cybersecurity", "Evolution of Cybersecurity",
     "2000 &rarr; 2035: five eras, one moving perimeter",
     ("ai-security", "12-pillars-of-cyber-defense", "cybersecurity-tooling-landscape")),
    ("ai-security", "AI Security: New Attack Surface",
     "Prompt injection, OWASP LLM Top 10, AI governance",
     ("shadow-ai", "how-llms-work", "cyber-crime-and-law-in-india")),
    ("saml-oauth-ssh", "Authentication Protocols, Decoded",
     "SAML vs OAuth vs OIDC vs SSH",
     ("osi-model-attacks", "ai-security", "12-pillars-of-cyber-defense")),
    ("grc-decoded", "GRC, Decoded",
     "Governance, risk &amp; compliance as one system",
     ("choosing-a-security-framework", "iso-27001-2022", "ciso-cybersecurity-strategy")),
    ("shadow-ai", "Shadow AI: 8 Places It Hides",
     "Unapproved AI, found and governed",
     ("ai-security", "how-llms-work", "grc-decoded")),
    ("osi-model-attacks", "OSI Model, Attacked Layer by Layer",
     "7 layers, their attacks and their defences",
     ("12-pillars-of-cyber-defense", "saml-oauth-ssh", "cybersecurity-tooling-landscape")),
    ("ciso-cybersecurity-strategy", "CISO Playbook",
     "Building a cybersecurity strategy in 9 steps",
     ("grc-decoded", "cybersecurity-kpis", "12-pillars-of-cyber-defense")),
    ("how-llms-work", "How LLMs Work, Explained",
     "Tokens, attention, training &mdash; and where risk enters",
     ("ai-security", "shadow-ai", "evolution-of-cybersecurity")),
]

LINKEDIN_SVG = ('<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" focusable="false"><path d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433c-1.144 0-2.063-.926-2.063-2.065 0-1.138.92-2.063 2.063-2.063 1.14 0 2.064.925 2.064 2.063 0 1.139-.925 2.065-2.064 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z"/></svg>')
GITHUB_SVG = ('<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" focusable="false"><path d="M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.221-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.221 0 4.609-2.807 5.624-5.479 5.921.43.372.823 1.102.823 2.222 0 1.606-.014 2.898-.014 3.293 0 .319.216.694.825.576C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12"/></svg>')

CSS = """/* ARTICLE-LINKS: generated by scripts/build_article_links.py */
.topbar { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; margin: 0 0 8px; }
.topbar a { color: var(--link); }
.topbar a:hover { text-decoration: underline; }
.topbar .top-socials { display: inline-flex; align-items: center; gap: 12px; font-size: .86rem; font-weight: 700; }
.topbar .top-socials a { display: inline-flex; align-items: center; gap: 5px; }
.topbar .top-socials svg { width: 15px; height: 15px; flex: none; }
.topbar .top-home { font-size: .8rem; font-weight: 700; letter-spacing: .05em; text-transform: uppercase; }
ul.more-list li[aria-current] { font-weight: 700; color: var(--text); }
ul.more-list li[aria-current] .m-here { font-size: .72rem; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; margin-left: 6px; }
.related { margin: 36px 0 0; padding-top: 18px; border-top: 1px solid var(--border); }
.related h2 { margin: 0 0 10px; font-size: 1.05rem; font-weight: 800; color: var(--link); }
.related-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
a.related-card { display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-left: 3px solid var(--accent); border-radius: var(--radius); color: var(--text); text-decoration: none; }
a.related-card:hover { border-color: var(--accent); }
a.related-card:hover .rc-title { text-decoration: underline; }
.rc-title { font-size: .93rem; font-weight: 800; line-height: 1.25; color: var(--link); }
.rc-desc { font-size: .8rem; line-height: 1.45; color: var(--muted); display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3; overflow: hidden; }
@media (max-width: 600px) { .related-grid { grid-template-columns: minmax(0, 1fr); } }
/* /ARTICLE-LINKS */"""

BY_SLUG = {slug: (title, desc) for slug, title, desc, _ in PAGES}


def href(slug: str) -> str:
    return "/" + slug


def topbar() -> str:
    return (
        "<!--TOPBAR-->\n"
        '        <div class="topbar">\n'
        '          <span class="top-socials">\n'
        f'            <a href="https://in.linkedin.com/in/manzill" rel="me">{LINKEDIN_SVG}LinkedIn</a>\n'
        f'            <a href="https://github.com/manzill-surolia" rel="me">{GITHUB_SVG}GitHub</a>\n'
        "          </span>\n"
        f'          <a class="top-home" href="{SITE}">Cyber security analysis</a>\n'
        "        </div>\n"
        "        <!--/TOPBAR-->"
    )


def all_pages(current: str) -> str:
    items = []
    for slug, title, desc, _ in PAGES:
        if slug == current:
            items.append(f'              <li aria-current="page">{title}<span class="m-here">this page</span>'
                         f'<span class="m-desc">{desc}</span></li>')
        else:
            items.append(f'              <li><a href="{href(slug)}">{title}</a>'
                         f'<span class="m-desc">{desc}</span></li>')
    return (
        "<!--ALLPAGES-->\n"
        '          <div class="editorial-card more-card">\n'
        "            <h2>All pages</h2>\n"
        '            <ul class="more-list">\n'
        + "\n".join(items) + "\n"
        "            </ul>\n"
        "          </div>\n"
        "          <!--/ALLPAGES-->"
    )


META_RE = {
    name: re.compile(rf'<meta\s+(?:name|property)="{name}"\s+content="([^"]*)"', re.IGNORECASE)
    for name in ("description", "og:description")
}
# The trailing byline sentence ("By Manzill Surolia.", "A decision guide by Manzill Surolia.").
BYLINE_RE = re.compile(r"\s*(?:[A-Z][^.]*?\s)?[Bb]y Manzill Surolia\.\s*$")


def meta_description(slug: str) -> str:
    """The page's own meta description, minus its byline sentence. The homepage's
    meta description is the author bio, so it uses its og:description instead."""
    html = (ROOT / slug / "index.html").read_text(encoding="utf-8")
    m = META_RE["og:description" if slug == "" else "description"].search(html)
    if not m:
        sys.exit(f"{slug or '/'}: no meta description")
    return BYLINE_RE.sub("", m.group(1)).strip()


def related(current: str, picks: tuple[str, str, str]) -> str:
    cards = []
    for slug in picks:
        title, _ = BY_SLUG[slug]
        cards.append(
            f'              <a class="related-card" href="{href(slug)}">'
            f'<span class="rc-title">{title}</span>'
            f'<span class="rc-desc">{meta_description(slug)}</span></a>'
        )
    return (
        "<!--RELATED-->\n"
        '          <section class="related" aria-labelledby="related-heading">\n'
        '            <h2 id="related-heading">Related pages</h2>\n'
        '            <div class="related-grid">\n'
        + "\n".join(cards) + "\n"
        "            </div>\n"
        "          </section>\n"
        "          <!--/RELATED-->"
    )


def replace_block(html: str, name: str, block: str, first_run: re.Pattern, first_sub: str,
                  path: Path) -> str:
    anchored = re.compile(rf"<!--{name}-->.*?<!--/{name}-->", re.DOTALL)
    if anchored.search(html):
        return anchored.sub(lambda _: block, html, count=1)
    new, n = first_run.subn(lambda m: first_sub.format(block=block, **m.groupdict()), html, count=1)
    if n != 1:
        sys.exit(f"{path}: cannot place the {name} block (expected markup not found)")
    return new


EYEBROW_RE = re.compile(r'<p class="eyebrow">[^<]*</p>')
MORE_CARD_RE = re.compile(r'<div class="editorial-card more-card">.*?</ul>\s*</div>', re.DOTALL)
BACK_HOME_RE = re.compile(r'(?P<indent>[ \t]*)<p class="back-home">')
ARTICLE_END_RE = re.compile(r'(?P<indent>[ \t]*)</article>')
CSS_RE = re.compile(r"/\* ARTICLE-LINKS.*?/\* /ARTICLE-LINKS \*/", re.DOTALL)


def build(slug: str, picks: tuple[str, str, str]) -> bool:
    path = ROOT / slug / "index.html" if slug else ROOT / "index.html"
    html = old = path.read_text(encoding="utf-8")

    html = replace_block(html, "TOPBAR", topbar(), EYEBROW_RE, "{block}", path)
    html = replace_block(html, "ALLPAGES", all_pages(slug), MORE_CARD_RE, "{block}", path)
    target = BACK_HOME_RE if BACK_HOME_RE.search(html) else ARTICLE_END_RE
    tail = '<p class="back-home">' if target is BACK_HOME_RE else "</article>"
    html = replace_block(html, "RELATED", related(slug, picks), target,
                         "          {block}\n\n{indent}" + tail, path)

    if CSS_RE.search(html):
        html = CSS_RE.sub(lambda _: CSS, html, count=1)
    else:
        html = re.sub(r"\n([ \t]*)</style>", lambda m: "\n" + CSS + "\n" + m.group(1) + "</style>",
                      html, count=1)

    if html != old:
        path.write_text(html, encoding="utf-8")
        return True
    return False


def check() -> None:
    slugs = [s for s, *_ in PAGES]
    for slug, _, _, picks in PAGES:
        if len(set(picks)) != 3 or slug in picks or not set(picks) <= set(slugs):
            sys.exit(f"bad related picks for {slug or '/'}: {picks}")
        if not (ROOT / slug / "index.html").exists():
            sys.exit(f"missing page: {slug or '/'}")


def main() -> None:
    check()
    changed = [slug or "/" for slug, _, _, picks in PAGES if build(slug, picks)]
    print(f"updated {len(changed)} page(s): {', '.join(changed)}" if changed else "no changes")


if __name__ == "__main__":
    main()
