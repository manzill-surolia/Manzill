#!/usr/bin/env python3
"""Structural contract for the rendered `/breaking` page — every section, not just the body.

`_assert_valid_body` (which now lives here, see below) guarded exactly one thing: that the पूरी खबर
block is a single clean paragraph. Everything else on the page was unchecked, which is how commits
9bff1fb and 13776d9 published स्रोत cards headed by a bare ``:``, ``: #`` and ``2`` — the residue left
when `to_hindi()` stripped a title the model had answered in English — and how the daily snapshot
then froze one of them at a permanent dated URL.

This module states what a *renderable* page looks like and is enforced in two places, from one
implementation, so the two can never drift:

  * **pre-write** — `render()` calls `assert_page_contract(page)` immediately before
    `OUT_HTML.write_text(page)`, so a broken page is never written, committed, or snapshotted;
  * **post-build** — `check_page.py` re-checks the file on disk in CI (`breaking-news.yml` before the
    commit step, `breaking-archive.yml` before archiving).

Two severities, and the split is the whole design:

  FAIL  Structure the RENDERER controls, plus signatures of confirmed past incidents. Aborts the run,
        leaving the last good page live. Every FAIL rule below was replayed against 42 committed
        renders of `index.html` plus the 10 dated snapshots and fires on **none** of them.
  WARN  Anything that depends on how much the MODEL returned, or on feed quality. Printed and
        counted, never fatal.

That line matters more than any individual rule. A FAIL that fires on a legitimate page is worse than
the bug it guards: the workflow simply skips its commit step, so `/breaking` silently keeps serving
yesterday's story behind a red X nobody is watching. So volume-dependent rules are WARN on purpose —
`SOURCE_COUNT` would have frozen the page on commits 3bf6c4a (1 source card) and 74f6363 (3), both
perfectly good pages, and `TIMELINE_DEPTH` would make the Groq-unreachable holding page — which
renders a single "अपडेट हो रहा है।" placeholder — permanently unpublishable.

Escape hatch: `BREAKING_CONTRACT_MODE=warn` downgrades every FAIL to a WARN for one run, so an
over-strict rule can be unblocked from the Actions "Run workflow" dialog without a code push. It
defaults to `strict`; do not flip the default, or the gate is decorative.

    python breaking/page_contract.py [path …]     # check pages by hand (default: breaking/index.html)

Exit codes: 0 = pass (WARNs allowed), 1 = at least one FAIL, 2 = usage error.
"""
from __future__ import annotations

import argparse
import html as _html
import os
import re
import sys
from collections import namedtuple
from pathlib import Path

Finding = namedtuple("Finding", "severity rule message")

FAIL = "FAIL"
WARN = "WARN"


class PageContractError(ValueError):
    """Raised by assert_page_contract on any FAIL. Subclasses ValueError so render() and
    check_page.py keep catching it with the `except ValueError` they already had."""


# A card title below this many Devanagari characters is not a title. Calibrated, not guessed: across
# 42 committed renders the 194 card headings split cleanly — the shortest legitimate one is 7 chars
# ("द प्रिंट", from the hindi_source fallback path) and the junk ones have exactly 0. 4 sits in the gap.
MIN_H3_DEVANAGARI = 4
# WARN thresholds. MIN_TIMELINE_STEPS mirrors the generator's own constant; it is duplicated rather
# than imported to keep this module dependency-free (see the note on import direction below).
WARN_TIMELINE_STEPS = 4
WARN_SOURCE_RANGE = (3, 8)
WARN_PUBLISHER_COVERAGE = 0.5
WARN_MIN_BODY_CHARS = 200

_DEVANAGARI_RE = re.compile(r"[ऀ-ॿ]")
_LATIN_RUN_RE = re.compile(r"[A-Za-z]{2,}")
_BODY_TAG_RE = re.compile(r"<body[^>]*>(.*)</body>", re.S | re.I)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
# The body sits between the "पूरी खबर" heading and the byline. Terminates at the byline div, or at the
# card's closing </div> for any older snapshot that predates the byline.
_BODY_BLOCK_RE = re.compile(r"<h2>\s*पूरी खबर\s*</h2>(.*?)(?:<div class=\"byline\"|</div>)", re.S)
# Tolerant on purpose: the real markup is `<li class="tl-item sev-high" style="--i:0">`, so an exact
# class match reports zero timeline items on pages that have eight. Same reasoning for the card and
# timeline containers below — match the class token inside the attribute, never the whole attribute.
_TL_ITEM_RE = re.compile(r'<li[^>]*class="[^"]*\btl-item\b', re.I)
_CARD_RE = re.compile(r'<div[^>]*class="[^"]*\bcard-text\b[^"]*"[^>]*>(.*?)</div>\s*(?=<div[^>]*class="[^"]*\bcard-text\b|\s*</div>)', re.S | re.I)
_H3_RE = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S | re.I)
_HREF_RE = re.compile(r'<a\s[^>]*href="([^"]*)"', re.I)
_H2_RE = re.compile(r"<h2[^>]*>(.*?)</h2>", re.S | re.I)

# Canonical section order. Only those actually present are checked, because the renderer omits
# मुख्य तथ्य / जवाबदेही के सवाल / आगे क्या / यह भी ब्रेकिंग whenever the model returned nothing for them
# (यह भी ब्रेकिंग is absent in 14 of 42 historical renders — normal, not a defect).
CANONICAL_SECTIONS = ["पूरी खबर", "मुख्य तथ्य", "जवाबदेही के सवाल", "आगे क्या", "स्रोत", "यह भी ब्रेकिंग"]
OPTIONAL_SECTIONS = ["मुख्य तथ्य", "जवाबदेही के सवाल", "आगे क्या", "यह भी ब्रेकिंग"]


def _strip_tags(fragment: str) -> str:
    return _html.unescape(_TAG_RE.sub(" ", fragment)).strip()


def visible_body(html_text: str) -> str:
    """The <body> with <script> and <style> removed — the only region the text rules may look at.

    Two traps this exists to avoid. `<head>` legitimately carries Latin in <title>, og: tags, the
    canonical URL and the JSON-LD block, so a page-wide Latin scan would fire on every page ever
    rendered. And `'empty-note' in html` is *always* true, because that string is a CSS selector in
    the inline <style> — a rule written against the raw document silently tests nothing."""
    m = _BODY_TAG_RE.search(html_text)
    body = m.group(1) if m else html_text
    return _SCRIPT_STYLE_RE.sub(" ", body)


def assert_valid_body(analysis_html: str) -> None:
    """The पूरी खबर body must be exactly ONE non-empty <p>, with no stray backslash or leaked break.

    Moved here from build_breaking_news so the dependency runs one way only — the generator imports
    this module, never the reverse. `build_breaking_news._assert_valid_body` still exists and
    delegates here, keeping check_page.py's existing import working."""
    if "\\" in analysis_html:
        raise PageContractError("पूरी खबर body has a stray backslash (paragraph-separator artifact)")
    if "<br" in analysis_html.lower():
        raise PageContractError("पूरी खबर body has a leaked <br> break")
    paras = [p for p in re.findall(r"<p>(.*?)</p>", analysis_html, re.S) if p.strip()]
    if len(paras) != 1:
        raise PageContractError(f"पूरी खबर body must be exactly one paragraph, found {len(paras)}")


def _cards(body: str) -> list[str]:
    """Each `.card-text` block — the स्रोत and यह भी ब्रेकिंग grids share this shape."""
    return re.findall(r'<div class="card-text[^"]*">(.*?)</a></div>', body, re.S)


def check_contract(html_text: str) -> list[Finding]:
    """Every contract violation in a rendered page, most severe first. Never raises."""
    out: list[Finding] = []
    body = visible_body(html_text)
    text = _strip_tags(body)

    # ---- FAIL: structure the renderer itself controls -------------------------------------- #
    if "{{" in body or "}}" in body:
        leaked = re.findall(r"\{\{[A-Z_]+\}\}", body)
        out.append(Finding(FAIL, "TEMPLATE_TOKEN",
                           f"unreplaced template slot(s) in the page: {', '.join(leaked) or '{{…}}'}"))

    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S | re.I)
    if not h1 or len(_DEVANAGARI_RE.findall(_strip_tags(h1.group(1)))) < MIN_H3_DEVANAGARI:
        out.append(Finding(FAIL, "HEADLINE", "page has no usable <h1> headline"))

    headings = [_strip_tags(h) for h in _H2_RE.findall(body)]
    for required in ("पूरी खबर", "स्रोत"):
        if required not in headings:
            out.append(Finding(FAIL, "SECTIONS_PRESENT", f"required section '{required}' is missing"))
    if not re.search(r'<ul[^>]*class="[^"]*\btimeline\b', body):
        out.append(Finding(FAIL, "SECTIONS_PRESENT", "the घटनाक्रम timeline container is missing"))

    present = [h for h in headings if h in CANONICAL_SECTIONS]
    expected = [s for s in CANONICAL_SECTIONS if s in present]
    if present != expected:
        out.append(Finding(FAIL, "SECTION_ORDER",
                           f"sections out of order: {' → '.join(present)} (expected {' → '.join(expected)})"))

    block = _BODY_BLOCK_RE.search(html_text)
    if not block:
        out.append(Finding(FAIL, "BODY_SHAPE", "could not locate the 'पूरी खबर' body block"))
    else:
        try:
            assert_valid_body(block.group(1).strip())
        except PageContractError as exc:
            out.append(Finding(FAIL, "BODY_SHAPE", str(exc)))

    if "\\" in text:
        out.append(Finding(FAIL, "NO_BACKSLASH", "a literal backslash reached the visible page text"))

    # The page's core promise is Devanagari-only, enforced in code by to_hindi rather than prompted.
    # Clean on all 52 historical pages, so a hit is a real leak. Runs of 2+ letters only: a lone
    # letter can appear inside an entity or a numeric unit without being English prose.
    latin = _LATIN_RUN_RE.findall(text)
    if latin:
        out.append(Finding(FAIL, "NO_LATIN",
                           f"English text on a Devanagari-only page: {', '.join(sorted(set(latin))[:6])}"))

    # ---- FAIL: the regression that prompted this module ------------------------------------ #
    for card in _cards(body):
        for h3 in _H3_RE.findall(card):
            title = _strip_tags(h3)
            if len(_DEVANAGARI_RE.findall(title)) < MIN_H3_DEVANAGARI:
                out.append(Finding(FAIL, "H3_DEVANAGARI",
                                   f"card heading is not a title: {title!r}"))
        for href in _HREF_RE.findall(card):
            if not href.startswith("http"):
                out.append(Finding(FAIL, "CARD_HREF", f"card link is not a URL: {href!r}"))
        if not _HREF_RE.search(card):
            out.append(Finding(FAIL, "CARD_HREF", "a card has no link at all"))

    # The renderer omits each of these whenever its value is empty (see the conditional f-strings in
    # render()), so an empty one on the page means the omission logic broke — never a thin model
    # response. Zero occurrences in 52 historical pages.
    for tag, label in (("p", "desc"), ("span", "src")):
        if re.search(rf'<{tag} class="{label}">\s*</{tag}>', body):
            out.append(Finding(FAIL, "NO_EMPTY_ELEMENTS", f"an empty <{tag} class=\"{label}\"> was rendered"))
    for empty in ("<h3></h3>", "<time></time>", "<li></li>"):
        if empty in body:
            out.append(Finding(FAIL, "NO_EMPTY_ELEMENTS", f"an empty {empty} was rendered"))

    tl_items = _TL_ITEM_RE.findall(body)
    if not tl_items:
        out.append(Finding(FAIL, "TIMELINE_NONEMPTY", "the घटनाक्रम timeline has no entries"))

    # ---- WARN: depends on how much the model returned, or on feed quality ------------------- #
    lo, hi = WARN_SOURCE_RANGE
    sources_grid = re.search(r"<h2>\s*स्रोत\s*</h2>(.*?)</section>", body, re.S)
    n_sources = len(_cards(sources_grid.group(1))) if sources_grid else 0
    if sources_grid and "empty-note" in sources_grid.group(1):
        out.append(Finding(WARN, "SOURCE_COUNT", "the स्रोत section fell back to its empty-state note"))
    elif not lo <= n_sources <= hi:
        out.append(Finding(WARN, "SOURCE_COUNT", f"{n_sources} source cards (expected {lo}–{hi})"))

    if 0 < len(tl_items) < WARN_TIMELINE_STEPS:
        out.append(Finding(WARN, "TIMELINE_DEPTH",
                           f"timeline has {len(tl_items)} entries (target {WARN_TIMELINE_STEPS})"))

    all_cards = _cards(body)
    if all_cards:
        with_src = sum(1 for c in all_cards if 'class="src"' in c)
        if with_src / len(all_cards) < WARN_PUBLISHER_COVERAGE:
            out.append(Finding(WARN, "PUBLISHER_COVERAGE",
                               f"only {with_src}/{len(all_cards)} cards name their outlet — "
                               "add the missing aliases to HINDI_SOURCE"))
        titles = [_strip_tags(h) for c in all_cards for h in _H3_RE.findall(c)]
        dupes = {t for t in titles if titles.count(t) > 1}
        if dupes:
            out.append(Finding(WARN, "DUPLICATE_H3", f"repeated card headings: {', '.join(sorted(dupes))}"))

    for section in OPTIONAL_SECTIONS:
        if section not in headings:
            out.append(Finding(WARN, "OPTIONAL_SECTION_MISSING", f"section '{section}' was not rendered"))

    if block:
        body_text = _strip_tags(block.group(1))
        if len(body_text) < WARN_MIN_BODY_CHARS:
            out.append(Finding(WARN, "SHORT_BODY", f"पूरी खबर body is only {len(body_text)} characters"))

    out.sort(key=lambda f: 0 if f.severity == FAIL else 1)
    return out


def assert_page_contract(html_text: str) -> list[Finding]:
    """Raise PageContractError on any FAIL; return the WARN findings so the caller can log them.

    Honours BREAKING_CONTRACT_MODE=warn, which downgrades FAILs for one run."""
    findings = check_contract(html_text)
    fails = [f for f in findings if f.severity == FAIL]
    if fails and os.environ.get("BREAKING_CONTRACT_MODE", "strict").lower() != "warn":
        detail = "; ".join(f"[{f.rule}] {f.message}" for f in fails[:5])
        more = f" (+{len(fails) - 5} more)" if len(fails) > 5 else ""
        raise PageContractError(f"page contract failed: {detail}{more}")
    return [f for f in findings if f.severity == WARN] + fails


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate the structure of a rendered /breaking page.")
    ap.add_argument("paths", nargs="*", default=[str(Path(__file__).resolve().parent / "index.html")])
    args = ap.parse_args()
    worst = 0
    for raw in args.paths:
        path = Path(raw)
        if not path.exists():
            print(f"  page_contract: file not found: {path}", file=sys.stderr)
            worst = max(worst, 2)
            continue
        findings = check_contract(path.read_text(encoding="utf-8"))
        fails = [f for f in findings if f.severity == FAIL]
        for f in findings:
            stream = sys.stderr if f.severity == FAIL else sys.stdout
            print(f"  {'✗' if f.severity == FAIL else '⚠'} [{f.rule}] {f.message}", file=stream)
        print(f"  page_contract: {'FAIL' if fails else 'PASS'} "
              f"({len(fails)} fail, {len(findings) - len(fails)} warn) {path}")
        worst = max(worst, 1 if fails else 0)
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
