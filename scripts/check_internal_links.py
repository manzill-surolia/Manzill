#!/usr/bin/env python3
"""Check the links between the cyber-security articles, and find the ones still missing.

The rule (see AGENTS.md, "Links between articles"): when an article's text mentions a
topic that has its own article on this site, the first mention links to it, at the
section that covers it when one does (``/vulnerability-scoring#epss``). Every article
links out to at least ``MIN_OUT`` other articles from its text and is linked from at
least ``MIN_IN`` other articles' text.

    python scripts/check_internal_links.py            # every internal link resolves
    python scripts/check_internal_links.py --report   # + per-page counts and unlinked mentions
    python scripts/check_internal_links.py --strict   # + fail when a page is under a floor

A link resolves when its page exists, is not a redirect stub (``REDIRECT_SLUGS`` in
build_sitemap.py) and, for ``/slug#id`` or ``#id``, has an element with that ``id``.
Section ids are therefore link targets: rename one and this check names every link
that broke.

``--report`` lists, per article, the first mention of each ``TOPICS`` term whose
article it does not link to yet. Those are suggestions, never failures: some need a
person ("SOC 2" is an audit report, not a security operations centre). Running text
(paragraphs, lists, callouts) is preferred; a table cell or the sources note is offered
only when the topic appears nowhere else.

Every HTML file on the site is also checked for **outbound links** (AGENTS.md: "No
outbound links"): an ``<a href="http…">`` may only point at ``manzill.com`` or one of its
subdomains, at the owner's own profiles (``OWN_PROFILES``), or at Microsoft Learn
(``ALLOWED_SOURCES``, the owner's one exception). Other outside sources are cited by title as
plain text, so no ranking value leaves the site.

Stdlib only; run by hand and in CI (.github/workflows/links.yml).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_article_links import PAGES  # noqa: E402
from build_sitemap import REDIRECT_SLUGS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://www.manzill.com"
MIN_OUT, MIN_IN = 3, 2
# Not articles: the profile page is linked from every page's top bar ("About Manzill Surolia") instead.
FLOOR_EXEMPT = {"manzill-surolia"}

# Topic → where it is covered. In a pattern a space matches any run of spaces or
# &nbsp;, so write "ISO 27001", not "ISO\s27001". The first match in a page, across
# all of a target page's patterns, is the one suggested.
TOPICS: list[tuple[str, str]] = [
    # Frameworks & GRC
    (r"\bSOC 2\b|\bPCI DSS\b|\bHIPAA\b|\bHITRUST\b|\bNIST CSF\b", "choosing-a-security-framework#compared"),
    (r"\bGRC\b(?! platform| tool)|governance, risk (?:and|&amp;) compliance", "grc-decoded"),
    (r"\bGRC (?:platforms?|tools?)\b", "grc-platforms#families"),
    (r"\bCISOs?\b", "ciso-cybersecurity-strategy"),
    (r"\bKRIs?\b|(?i:key risk indicators?)", "cybersecurity-kris"),
    (r"\bKPIs?\b(?![&\u2013-]+KRI)|\bMTTD\b|\bMTTR\b", "cybersecurity-kpis"),
    (r"\bISMS\b|Statement of Applicability", "isms-document-set"),
    # Regulations
    (r"\bISO(?:/IEC)? 27001\b(?!:2013)", "iso-27001-2022"),
    (r"\bISO(?:/IEC)? 27001:2013\b", "iso-27001-2022#from-2013"),
    (r"\bISO(?:/IEC)? 27701\b|\bDPDP\b|\bGDPR\b", "dpdp-gdpr-iso-27701"),
    (r"\bNCA(?:&rsquo;|\u2019|')?s? ECC\b", "saudi-nca-controls#ecc"),
    (r"\bNCA\b", "saudi-nca-controls"),
    # Risk assessment
    (r"(?i:\b(?:inherent|residual) risk\b|\bcontrol effectiveness\b)", "inherent-vs-residual-risk"),
    (r"(?i:\bqualitative risk\b)|\bNIST SP 800-30\b|\bSP 800-30\b", "qualitative-risk-matrix"),
    (r"(?i:\bsemi-quantitative\b)|\b5 ?(?:&times;|\u00d7) ?5\b", "semi-quantitative-risk-scoring#five-by-five"),
    (r"\bOWASP Risk Rating\b", "owasp-risk-rating"),
    (r"\bFMEA\b|\bRPN\b|(?i:risk priority number)", "fmea-risk-priority-number"),
    (r"\bCVSS\b", "vulnerability-scoring#cvss"),
    (r"\bEPSS\b", "vulnerability-scoring#epss"),
    (r"\bKEV\b", "vulnerability-scoring#kev"),
    (r"\bSSVC\b", "vulnerability-scoring#ssvc"),
    # Security operations
    (r"\bSIEM\b|\bSOAR\b|\bSOC\b(?! [12]\b)|(?i:security operations cent(?:er|re))", "soc-siem-soar"),
    (r"\bXDR\b", "soc-siem-soar#convergence"),
    (r"(?i:tooling landscape)|\bCNAPP\b|\bCSPM\b", "cybersecurity-tooling-landscape"),
    (r"(?i:defen[cs]e[- ]in[- ]depth)", "12-pillars-of-cyber-defense"),
    (r"(?i:\bzero[- ]trust\b)|(?i:post-quantum)", "evolution-of-cybersecurity"),
    (r"\bWazuh\b|\bSuricata\b|\bZeek\b|\bSemgrep\b|\bTrivy\b|\bOWASP ZAP\b", "open-source-security-stack"),
    (r"\bOSINT\b|\bShodan\b|\bCensys\b|(?i:attack[- ]surface (?:search|management))", "osint-search-engines"),
    # Networks & identity
    (r"\bOSI\b", "osi-model-attacks"),
    (r"\bVPNs?\b", "osi-model-attacks#vpn"),
    (r"(?i:\bdata cent(?:er|re)s?\b)|\bDMZ\b", "data-center-traffic-flow"),
    # Cloud
    (r"\bLRS\b|\bZRS\b|\bGZRS\b|\bRA-GZRS\b|\bRA-GRS\b|(?i:\bstorage redundancy\b)|\bAzure Storage\b",
     "azure-storage-redundancy"),
    (r"\bMicrosoft Azure\b|\bAzure\b(?! Storage)", "azure"),
    (r"\bAWS\b|Amazon Web Services", "aws"),
    (r"\bGoogle Cloud\b|\bGCP\b", "gcp"),
    (r"\bSAML\b|\bOAuth\b|\bOIDC\b|OpenID Connect|\bSSO\b|(?i:single sign-on)", "saml-oauth-ssh"),
    # AI
    (r"(?i:\bshadow AI\b)", "shadow-ai#places"),
    (r"(?i:\bprompt injection\b)|\bOWASP (?:Top 10 for LLM|LLM Top 10)", "ai-security#surface"),
    (r"\bISO(?:/IEC)? 42001\b|\bEU AI Act\b|\bNIST AI RMF\b|\bAI RMF\b", "ai-security#governance"),
    (r"\bLLMs?\b|(?i:\blarge language models?\b)|(?i:\btransformers?\b)", "how-llms-work"),
    (r"(?i:\bbackpropagation\b|\bgradient descent\b|\bsoftmax\b)|\bRLHF\b", "how-llms-work-continued"),
    (r"(?i:\bhallucinat\w*)", "ai-glossary#risks"),
    (r"\bRAG\b|(?i:retrieval-augmented)|(?i:\bAI agents?\b|\bagentic\b)", "ai-glossary#agents"),
    (r"(?i:\bprompt (?:frameworks?|engineering)\b)|\bCO-STAR\b|\bRISEN\b|\bCRISPE\b", "prompt-frameworks"),
    (r"\bCopilot\b|\bNotebookLM\b|\bGemini\b|(?i:\bAI tools\b)", "ai-tools-landscape#map"),
    (r"(?i:\balgo(?:rithmic)? trading\b|\btrading (?:agents?|bots?)\b)", "llm-trading-agents"),
    # Law & India
    (r"\bIT Act\b|\bSection 66[A-F]?\b", "cyber-crime-and-law-in-india#offences"),
    (r"\bCERT-In\b", "cyber-crime-and-law-in-india#changing"),
    (r"\bFlipper Zero\b|\bRubber Ducky\b|\bHackRF\b|\bWi-?Fi Pineapple\b", "hacking-gadgets-india"),
    # Careers & skills
    (r"\bCISSP\b|\bCISM\b|\bOSCP\b|\bCEH\b|\bCompTIA\b", "cybersecurity-certification-map"),
    (r"(?<!Atomic\s)(?i:\b(?:red|blue|purple)[- ]team)|(?i:\bpenetration test)|(?i:\bpentest)", "red-blue-purple-teams"),
    (r"\bDevSecOps\b|\bDevOps\b|\bCI/CD\b|(?i:\bshift[- ]left\b)", "devops-devsecops-skills"),
    (r"\bRACI\b|(?i:\brisk register\b|\bproject charter\b)", "project-management-templates"),
]
SP = r"(?:\s|&nbsp;|&#160;)+"
TOPIC_RES = [(re.compile(pat.replace(" ", SP)), target) for pat, target in TOPICS]

HREF_RE = re.compile(r'\bhref="([^"]*)"')
ID_RE = re.compile(r'\bid="([^"]+)"')
BODY_START_RE = re.compile(r'<article class="content">')
BODY_END_RE = re.compile(r"<!--RELATED-->|</article>")
# The page's text, minus what may never carry a link.
NEVER_RE = re.compile(
    r"<(h[1-6]|a|th|nav|summary|button|svg|script|style|code|pre|figcaption)\b.*?</\1>"
    r'|<div class="stat">.*?</div>|<!--.*?-->|<[^>]*>', re.DOTALL)
# Offered only when the topic is nowhere in the running text.
SECOND_RE = re.compile(r'<table\b.*?</table>|<p class="method">.*?</p>', re.DOTALL)
BODY_LINK_RE = re.compile(r'<a\b[^>]*\bhref="(?:' + re.escape(SITE) + r')?/([a-z0-9-]*)/?(?:#[^"]*)?"')


def page_path(slug: str) -> Path:
    return ROOT / slug / "index.html" if slug else ROOT / "index.html"


def body(html: str) -> str:
    """The article itself: from <article class="content"> to the Related pages block."""
    start = BODY_START_RE.search(html)
    if not start:
        return ""
    end = BODY_END_RE.search(html, start.end())
    return html[start.end():end.start() if end else len(html)]


def ids(slug: str, cache: dict[str, set[str]]) -> set[str] | None:
    if slug not in cache:
        path = page_path(slug)
        cache[slug] = set(ID_RE.findall(path.read_text(encoding="utf-8"))) if path.exists() else None
    return cache[slug]


def broken_links(slug: str, html: str, cache: dict) -> list[str]:
    problems = []
    for url in HREF_RE.findall(html):
        if url.startswith(SITE):
            url = url[len(SITE):] or "/"
        if url.startswith("#"):
            path, frag = "/" + slug, url[1:]
        elif url.startswith("/") and not url.startswith("//"):
            path, _, frag = url.partition("#")
        else:
            continue
        path = path.split("?")[0]
        target = path.strip("/")
        if "." in target.rsplit("/", 1)[-1]:  # an asset: /favicon.svg, /icon.png
            if not (ROOT / target).exists():
                problems.append(f"{url}: no such file")
            continue
        if target in REDIRECT_SLUGS:
            problems.append(f"{url}: a redirect stub; link the page it redirects to")
            continue
        found = ids(target, cache)
        if found is None:
            problems.append(f"{url}: no such page")
        elif frag and frag not in found:
            problems.append(f"{url}: no id=\"{frag}\" on /{target}")
    return problems


# The only links allowed to leave *.manzill.com: the owner's own profiles and own GitHub
# Pages sites, e.g. the Matching Controls link in the top bar (owner's choice, Dec 2026).
# Matched as URL prefixes.
OWN_PROFILES = ("https://in.linkedin.com/in/manzill", "https://www.linkedin.com/in/manzill",
                "https://github.com/manzill-surolia", "https://manzill-surolia.github.io/")
# The one outside site the owner allows links to (Dec 2026): Microsoft Learn, for the reference
# architectures the cloud pages are checked against.
ALLOWED_SOURCES = ("https://learn.microsoft.com/",)
EXTERNAL_RE = re.compile(r'<a\b[^>]*\bhref="((?:https?:)?//([^/"?#]+)[^"]*)"', re.IGNORECASE)


def external_links(html: str) -> list[str]:
    """Outbound links: neither *.manzill.com nor one of OWN_PROFILES."""
    bad = []
    for url, host in EXTERNAL_RE.findall(html):
        host = host.lower().split(":")[0]
        if host == "manzill.com" or host.endswith(".manzill.com"):
            continue
        if url.startswith(OWN_PROFILES):
            continue
        if url.startswith(ALLOWED_SOURCES):
            continue
        bad.append(url)
    return bad


def site_html_files() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.html")
                  if not any(part.startswith(".") or part == "node_modules"
                             for part in p.relative_to(ROOT).parts))


def links_out(text: str) -> set[str]:
    return set(BODY_LINK_RE.findall(text))


def suggestions(slug: str, text: str, linked: set[str]) -> list[tuple[str, str, int]]:
    """(matched words, target, offset in text) for each topic page not yet linked."""
    # 0 = running text, 1 = table cell or sources note, 2 = never.
    mask = bytearray(len(text))
    for m in SECOND_RE.finditer(text):
        mask[m.start():m.end()] = b"\x01" * (m.end() - m.start())
    for m in NEVER_RE.finditer(text):
        mask[m.start():m.end()] = b"\x02" * (m.end() - m.start())

    best: dict[str, tuple[int, int, str, str]] = {}
    for rx, target in TOPIC_RES:
        page = target.split("#")[0]
        if page == slug or page in linked:
            continue
        for m in rx.finditer(text):
            tier = max(mask[m.start():m.end()])
            if tier == 2:
                continue
            key = (tier, m.start())
            if page not in best or key < best[page][:2]:
                best[page] = (tier, m.start(), m.group(0), target)
            if tier == 0:
                break
    return sorted(((w, t, a) for _, a, w, t in best.values()), key=lambda s: s[2])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--report", action="store_true", help="per-page counts and unlinked first mentions")
    ap.add_argument("--strict", action="store_true", help=f"fail when a page has < {MIN_OUT} links out or < {MIN_IN} in")
    ap.add_argument("slugs", nargs="*", help="limit the report to these pages")
    args = ap.parse_args()
    only = {s.strip("/") for s in args.slugs}

    cache: dict = {}
    slugs = [s for s, *_ in PAGES]
    texts, first_line, outs, errors = {}, {}, {}, 0
    for slug in slugs:
        html = page_path(slug).read_text(encoding="utf-8")
        for problem in broken_links(slug, html, cache):
            print(f"BROKEN /{slug}: {problem}")
            errors += 1
        texts[slug] = body(html)
        start = BODY_START_RE.search(html)
        first_line[slug] = html.count("\n", 0, start.end()) + 1 if start else 1
        outs[slug] = {t for t in links_out(texts[slug]) if t != slug and t in slugs} - FLOOR_EXEMPT
    ins = {s: sorted(src for src in slugs if s in outs[src]) for s in slugs}
    for path in site_html_files():
        for url in external_links(path.read_text(encoding="utf-8", errors="replace")):
            print(f"OUTBOUND {path.relative_to(ROOT)}: {url} (cite it by title, unlinked)")
            errors += 1

    under = []
    for slug in slugs:
        if slug in FLOOR_EXEMPT:
            continue
        n_out, n_in = len(outs[slug]), len(ins[slug])
        if (slug and n_out < MIN_OUT) or n_in < MIN_IN:
            under.append(f"/{slug}: {n_out} out (min {MIN_OUT}), {n_in} in (min {MIN_IN})")
        if args.report and (not only or slug in only):
            print(f"/{slug}: {n_out} out, {n_in} in")
            text = texts[slug]
            for words, target, at in suggestions(slug, text, outs[slug] | {slug}):
                line = first_line[slug] + text.count("\n", 0, at)
                ctx = re.sub(r"<[^>]*>|^[^<]*>|<[^>]*$", "", text[max(0, at - 70):at + len(words) + 30])
                ctx = re.sub(r"\s+", " ", ctx).strip()
                print(f"    + line {line}: \"{words}\" -> /{target}   …{ctx}…")
    if under:
        print(("FAIL" if args.strict else "note") + f": {len(under)} page(s) under a floor")
        for u in under:
            print("  " + u)
    print(f"{errors} broken or outbound link(s) across {len(slugs)} pages")
    return 1 if errors or (args.strict and under) else 0


if __name__ == "__main__":
    sys.exit(main())
