"""Page contract: the rules a rendered /breaking page must satisfy.

Run twice on purpose — once in-process before anything is written to disk, and
once from CI against the committed file. A bad page is therefore never written,
never committed, and never frozen into a dated snapshot. Drift between the two
runs is itself a signal worth investigating.

FAIL covers structure the renderer fully controls. WARN covers anything that
depends on how much the model actually returned, because an over-strict rule
that blocks publication is worse than the wart it was meant to catch.
`BREAKING_CONTRACT_MODE=warn` downgrades every FAIL for a one-off dispatch.
"""

from __future__ import annotations

import re

from . import config

# (class or fragment, human name) — the stylesheet was written against these, so
# losing one silently unstyles a whole section.
REQUIRED_STRUCTURE = [
    ('<header class="breaking-banner">', "breaking banner"),
    ('<span class="live-chip">', "LIVE chip"),
    ('<div class="livebar">', "live bar"),
    ('<span class="updated">', "अंतिम अपडेट stamp"),
    ("<!--CHECKED-->", "checked anchor"),
    ('<section class="hero">', "hero"),
    ("<h1>", "headline"),
    ('<div class="editorial-card fade-in">', "पूरी खबर card"),
    ('<ul class="timeline">', "घटनाक्रम timeline"),
    ('<li class="tl-item"', "at least one timeline step"),
    ('<ul class="facts">', "मुख्य तथ्य list"),
    ('<section class="accountability fade-in">', "जवाबदेही card"),
    ('<p class="whatnext">', "आगे क्या"),
    ('<div class="grid-text">', "card grid"),
    ("<footer>", "footer"),
    ("IntersectionObserver", "timeline reveal script"),
]

REQUIRED_HEADINGS = ["पूरी खबर", "घटनाक्रम", "मुख्य तथ्य", "जवाबदेही के सवाल",
                     "आगे क्या", "स्रोत", "यह भी ब्रेकिंग"]

# Indentation of the closing tags varies between the pages this generator writes
# and the ones published before it existed, so match either.
_STYLE_RE = re.compile(r"<style>\n(.*?)\n[ ]*</style>", re.S)
_LD_RE = re.compile(r'<script type="application/ld\+json">\n(.*?)\n[ ]*</script>', re.S)
_TOKEN_RE = re.compile(r"\{\{[A-Z_]+\}\}")
_TL_INDEX_RE = re.compile(r'<li class="tl-item" style="--i:(\d+)"')
_PLACEHOLDER_RE = re.compile(r"यहाँ .{0,40}आएगा|स्रोत का नाम|यहाँ पहला|यहाँ दूसरा")


# Pages published before this generator existed cannot satisfy today's contract,
# and rewriting them is forbidden — they are frozen history. Verified against all
# thirteen: none has a <!--CHECKED--> anchor, all carry the old live auto-refresh,
# all use LiveBlogPosting rather than NewsArticle, their stylesheets are earlier
# revisions, 07/21-07/28 have no जवाबदेही card and an empty timeline, and 07/29
# lost its last section to a truncated generation. So they are held to their
# skeleton instead: the structure that must not rot.
LEGACY_STRUCTURE = [
    ('<header class="breaking-banner">', "breaking banner"),
    ('<div class="livebar">', "live bar"),
    ('<section class="hero">', "hero"),
    ("<h1>", "headline"),
    ('<ul class="timeline">', "घटनाक्रम timeline"),
    ("<footer>", "footer"),
    ("IntersectionObserver", "timeline reveal script"),
    ("<style>", "stylesheet"),
]


def is_legacy(html: str) -> bool:
    """True for a page this generator did not write.

    The <!--CHECKED--> anchor is the marker: the renderer always emits it, and
    the keep-last-page path needs it, so its absence means the page predates
    this pipeline.
    """
    return "<!--CHECKED-->" not in html


class Finding:
    def __init__(self, level: str, message: str):
        self.level, self.message = level, message

    def __str__(self) -> str:
        return f"{self.level}: {self.message}"


def check_legacy(html: str) -> list[Finding]:
    """Reduced rule set for the frozen pre-existing snapshots."""
    findings = [Finding("FAIL", f"missing {label} ({fragment})")
                for fragment, label in LEGACY_STRUCTURE if fragment not in html]
    if _TOKEN_RE.search(html):
        findings.append(Finding("FAIL", "unfilled template slots"))
    return findings


def check(html: str, *, mode: str = "live") -> list[Finding]:
    findings: list[Finding] = []

    def fail(message: str) -> None:
        findings.append(Finding("FAIL", message))

    def warn(message: str) -> None:
        findings.append(Finding("WARN", message))

    # --- structure ---------------------------------------------------------
    for fragment, label in REQUIRED_STRUCTURE:
        if fragment not in html:
            fail(f"missing {label} ({fragment})")
    for heading in REQUIRED_HEADINGS:
        if f">{heading}<" not in html:
            fail(f"missing section heading “{heading}”")

    # --- template hygiene --------------------------------------------------
    leftover = sorted(set(_TOKEN_RE.findall(html)))
    if leftover:
        fail(f"unfilled template slots: {', '.join(leftover)}")
    if _PLACEHOLDER_RE.search(html):
        fail("skeleton placeholder text is still on the page")

    # --- the stylesheet contract -------------------------------------------
    match = _STYLE_RE.search(html)
    if not match:
        fail("no <style> block")
    else:
        expected = (config.TEMPLATES / "style.css").read_text(
            encoding="utf-8").rstrip("\n")
        if match.group(1) != expected:
            fail("the <style> block no longer matches templates/style.css")

    # --- head --------------------------------------------------------------
    if 'name="robots"' not in html:
        fail("no robots meta")
    elif "noindex" in html:
        fail("page is still marked noindex")
    if 'rel="canonical"' not in html:
        fail("no canonical link")
    if 'property="og:image"' not in html:
        warn("no og:image")
    if mode == "archive" and "http-equiv=\"refresh\"" in html:
        fail("an archive snapshot must not auto-refresh")

    # --- JSON-LD -----------------------------------------------------------
    ld = _LD_RE.search(html)
    if not ld:
        fail("no JSON-LD block")
    else:
        body = ld.group(1)
        if "</script" in body:
            fail("JSON-LD contains an unescaped </script>")
        import json
        try:
            payload = json.loads(body.replace("<\\/", "</"))
        except json.JSONDecodeError as exc:
            fail(f"JSON-LD does not parse: {exc}")
        else:
            types = {node.get("@type") for node in payload.get("@graph", [])}
            wanted = "NewsArticle" if mode == "archive" else "LiveBlogPosting"
            if wanted not in types:
                fail(f"JSON-LD is missing {wanted} (found {sorted(types)})")

    # --- timeline ----------------------------------------------------------
    indices = [int(i) for i in _TL_INDEX_RE.findall(html)]
    if indices and indices != list(range(len(indices))):
        warn(f"timeline --i indices are not sequential: {indices}")

    # --- content depth (model-dependent, so WARN) --------------------------
    if html.count('<li class="tl-item"') < config.MIN_DEVELOPMENTS:
        warn("fewer timeline steps than the minimum")
    questions = html.count("</li>")
    if questions < 4:
        warn("very few list items on the page overall")

    # --- language ----------------------------------------------------------
    body_start = html.find("<body>")
    body = html[body_start:] if body_start > 0 else html
    body = re.sub(r"<script.*?</script>", " ", body, flags=re.S)
    body = re.sub(r"<[^>]+>", " ", body)
    latin = re.findall(r"[A-Za-z]{4,}", body)
    # Outlet names are legitimately Latin (.info .src is exempt by design), so
    # this only fires when Latin prose has taken over the page.
    if len(latin) > 25:
        warn(f"{len(latin)} Latin words in the body — expected Devanagari")

    return findings


def report(findings: list[Finding], *, log=print) -> bool:
    """Print findings. Returns True when the page may be published."""
    fails = [f for f in findings if f.level == "FAIL"]
    warns = [f for f in findings if f.level == "WARN"]
    for finding in fails + warns:
        log(f"  {finding}")
    if not findings:
        log("  contract: clean")
    if fails and config.CONTRACT_MODE == "warn":
        log(f"  contract: {len(fails)} FAIL downgraded "
            "(BREAKING_CONTRACT_MODE=warn)")
        return True
    return not fails
