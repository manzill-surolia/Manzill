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
from html import unescape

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

# The visible, generator-controlled slots that must be Devanagari-only: card
# titles/summaries/outlets and every timeline step. hrefs, the footer
# (X.com/Manzill, news.manzill.com), the <style> block and the JSON-LD are not
# scanned — they carry Latin by design.
_HINDI_SLOT_RES = (
    re.compile(r"<h3>(.*?)</h3>", re.S),
    re.compile(r'<p class="desc">(.*?)</p>', re.S),
    re.compile(r'<span class="(?:tl-)?src">(.*?)</span>', re.S),
    re.compile(r'<li class="tl-item"[^>]*>(.*?)</li>', re.S),
)
_LATIN_RE = re.compile(r"[A-Za-z]")


def latin_leaks(html: str) -> list[str]:
    """Hindi-only slots that still contain Latin letters, stripped to text.

    Empty when the page is clean. Used both as a WARN here and as the hard
    publish-time guard in the pipeline, so a page with English in a card or a
    timeline step is never written.
    """
    leaks: list[str] = []
    for pattern in _HINDI_SLOT_RES:
        for fragment in pattern.findall(html):
            # Unescape first: esc() renders " ' & as &quot; &#x27; &amp;, and
            # those entity names are Latin letters no reader ever sees.
            text = unescape(re.sub(r"<[^>]+>", " ", fragment))
            text = re.sub(r"\s+", " ", text).strip()
            if _LATIN_RE.search(text):
                leaks.append(text)
    return leaks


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
    # The page is Hindi-only. This is a WARN, not a FAIL, so the file checker
    # does not hard-fail a page published before the Hindi harness landed; the
    # hard guarantee is enforced at generation time (pipeline.publish rejects a
    # render whose latin_leaks is non-empty).
    leaks = latin_leaks(html)
    if leaks:
        warn("Latin in a Hindi-only slot: "
             + "; ".join(leak[:50] for leak in leaks[:3]))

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
