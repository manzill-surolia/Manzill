"""HTML rendering.

Templates carry `{{SLOT}}` tokens and are filled with `str.replace`. That choice
is deliberate: the stylesheet the page structure was written against survives as
*literal text in a file* (`templates/style.css`) rather than as a Python string
that a reformat could perturb, and the templates stay openable in a browser.

Every value that came from a feed or from a model goes through `esc()`.
"""

from __future__ import annotations

import re
from datetime import datetime

from . import config, related, syndicate, topics
from .hindi import HINDI_MONTHS, hindi_date, hindi_datetime, hindi_day_label
from .util import (esc, iso, ld_json, now_utc, parse_iso, safe_url, to_ist,
                   truncate)

_TOKEN_RE = re.compile(r"\{\{[A-Z_]+\}\}")


def _template(name: str) -> str:
    return (config.TEMPLATES / name).read_text(encoding="utf-8")


def _style() -> str:
    # rstrip: the file keeps a trailing newline, the template supplies its own.
    return _template("style.css").rstrip("\n")


def fill(template: str, slots: dict) -> str:
    for key, value in slots.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def unfilled(html: str) -> list[str]:
    return sorted(set(_TOKEN_RE.findall(html)))


# --------------------------------------------------------------------------- #
# Page scale
# --------------------------------------------------------------------------- #
# On desktop (>= 1024px with a mouse) the page is drawn at the window's width /
# 1600, between .8 and 1, so it always lays out 1600px wide: a 1920px screen at
# 150% scaling looks the same at 100%, 90% and 80% browser zoom (1280, 1422 and
# 1600px wide: zoom .8, .89 and 1), the way the page looked at 80% before. From
# 1600px it is full size, as before; below 1280px the zoom stays at .8, so
# zooming in still enlarges the text; touch screens and no-JS visitors get no
# zoom. Set on <html> by script, before first paint and on every resize (a
# browser zoom change fires one), because style.css is frozen and CSS can't
# divide a width by a width in every browser. news.manzill.com carries the
# same script. This is the third anchored block a dated page carries.
PAGE_SCALE_WIDTH, PAGE_SCALE_MIN = 1600, .8
PAGE_SCALE_MQ = "(min-width: 1024px) and (hover: hover) and (pointer: fine)"
PAGE_SCALE_HTML = (
    "<!--PAGESCALE--><script>(function(){var r=document.documentElement,"
    f"q=matchMedia('{PAGE_SCALE_MQ}');function f(){{r.style.zoom=q.matches?"
    f"String(Math.min(1,Math.max({PAGE_SCALE_MIN},innerWidth/{PAGE_SCALE_WIDTH}))):''}}"
    "f();addEventListener('resize',f)})();</script><!--/PAGESCALE-->")
PAGE_SCALE_RE = re.compile(r"<!--PAGESCALE-->.*?<!--/PAGESCALE-->", re.S)


def ensure_page_scale(html: str) -> str:
    """Bring a published page's page-scale block up to date, adding it (on its
    own line, just before </head>) to a page from before it existed."""
    if PAGE_SCALE_RE.search(html):
        return PAGE_SCALE_RE.sub(lambda _m: PAGE_SCALE_HTML, html, count=1)
    if "</head>" not in html:
        return html
    return html.replace("</head>", f"    {PAGE_SCALE_HTML}\n</head>", 1)


# --------------------------------------------------------------------------- #
# Head
# --------------------------------------------------------------------------- #
def _meta(name: str, content: str, *, prop: bool = False) -> str:
    attr = "property" if prop else "name"
    return f'    <meta {attr}="{name}" content="{esc(content)}">'


def head_meta(*, title: str, description: str, canonical: str, og_image: str,
              mode: str, published: datetime | None = None,
              modified: datetime | None = None,
              prev_url: str = "", next_url: str = "") -> str:
    lines = [
        '    <meta name="robots" content="index, follow, max-image-preview:large, '
        'max-snippet:-1">',
        '    <meta name="theme-color" content="#b71c1c">',
    ]
    if mode == "live":
        # Only the live page auto-refreshes. A frozen archive page reloading
        # forever is pointless churn for the reader and a bad signal for
        # crawlers.
        lines.append('    <meta http-equiv="refresh" '
                     f'content="{config.LIVE_REFRESH_SECONDS}">')
    lines += [
        "",
        f"    <title>{esc(title)}</title>",
        _meta("description", description),
        _meta("keywords", "जयपुर न्यूज़, ब्रेकिंग न्यूज़, जयपुर ब्रेकिंग न्यूज़, "
                          "राजस्थान न्यूज़, जयपुर आज, हिंदी न्यूज़, जयपुर जवाबदेही"),
        _meta("news_keywords", "जयपुर, जयपुर न्यूज़, राजस्थान, ब्रेकिंग न्यूज़, "
                               "प्रशासन, जवाबदेही, हिंदी न्यूज़"),
        _meta("author", "जयपुर न्यूज़"),
        "",
        f'    <link rel="canonical" href="{esc(canonical)}">',
        '    <link rel="icon" href="/breaking/favicon.svg" type="image/svg+xml">',
        '    <link rel="apple-touch-icon" href="/breaking/icon-512.png">',
        '    <link rel="alternate" type="application/rss+xml" '
        'title="जयपुर न्यूज़ — ब्रेकिंग" href="/breaking/rss.xml">',
    ]
    if prev_url:
        lines.append(f'    <link rel="prev" href="{esc(prev_url)}">')
    if next_url:
        lines.append(f'    <link rel="next" href="{esc(next_url)}">')

    lines += [
        "",
        _meta("og:type", "article" if mode == "archive" else "website", prop=True),
        _meta("og:site_name", "जयपुर न्यूज़", prop=True),
        _meta("og:locale", "hi_IN", prop=True),
        _meta("og:title", title, prop=True),
        _meta("og:description", description, prop=True),
        _meta("og:url", canonical, prop=True),
        _meta("og:image", og_image, prop=True),
        _meta("og:image:width", "1200", prop=True),
        _meta("og:image:height", "630", prop=True),
        _meta("og:image:alt", title, prop=True),
    ]
    if published:
        lines.append(_meta("article:published_time", iso(published), prop=True))
    if modified:
        lines.append(_meta("article:modified_time", iso(modified), prop=True))
    lines += [
        _meta("twitter:card", "summary_large_image"),
        _meta("twitter:title", title),
        _meta("twitter:description", description),
        _meta("twitter:image", og_image),
    ]
    return "\n".join(lines)


def _organisation() -> dict:
    return {
        "@type": "NewsMediaOrganization",
        "name": config.PUBLICATION_NAME,
        "url": config.BREAKING_URL,
        "inLanguage": "hi-IN",
        "logo": {"@type": "ImageObject",
                 "url": f"{config.SITE}/breaking/icon-512.png",
                 "width": 512, "height": 512},
        "image": f"{config.SITE}/breaking/og.png",
        "description": "जयपुर और राजस्थान की जवाबदेही से जुड़ी ताज़ा खबरें हिंदी में।",
    }


def _breadcrumbs(extra: tuple[str, str] | None = None) -> dict:
    items = [
        {"@type": "ListItem", "position": 1, "name": "ब्रेकिंग जयपुर न्यूज़",
         "item": config.BREAKING_URL},
        {"@type": "ListItem", "position": 2, "name": "पुरालेख",
         "item": config.ARCHIVE_URL},
    ]
    if extra:
        items.append({"@type": "ListItem", "position": 3,
                      "name": extra[0], "item": extra[1]})
    return {"@type": "BreadcrumbList", "itemListElement": items}


def build_jsonld(lead: dict, *, mode: str, canonical: str, og_image: str,
                 timeline: list[dict], generated: datetime,
                 day_label: str = "") -> str:
    started = parse_iso(lead.get("started_at")) or generated
    headline = lead.get("headline") or "ब्रेकिंग जयपुर न्यूज़"
    description = truncate(lead.get("analysis") or "", 280)

    common = {
        "headline": headline,
        "description": description,
        "url": canonical,
        "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
        "inLanguage": "hi-IN",
        "image": [og_image],
        "isAccessibleForFree": True,
        "about": {"@type": "Place", "name": "जयपुर, राजस्थान, भारत"},
        "publisher": {"@type": "NewsMediaOrganization",
                      "name": config.PUBLICATION_NAME,
                      "url": config.BREAKING_URL},
        "author": {"@type": "Organization", "name": config.PUBLICATION_NAME,
                   "url": config.BREAKING_URL},
    }

    if mode == "archive":
        # A frozen page is an article, not a live blog. Dating it as one stops
        # it competing with the live page for the same coverage window.
        article = dict(common, **{
            "@type": "NewsArticle",
            "datePublished": iso(generated),
            "dateModified": iso(generated),
            "articleSection": "जयपुर",
        })
        graph = [_organisation(), article,
                 _breadcrumbs((day_label or "पुरालेख", canonical))]
    else:
        updates = []
        for point in timeline[:12]:
            at = parse_iso(point.get("at")) or generated
            updates.append({
                "@type": "BlogPosting",
                "headline": truncate(point.get("text", ""), 110),
                "articleBody": point.get("text", ""),
                # Each update carries its own timestamp. Stamping them all with
                # the render instant would claim a multi-day arc happened in one
                # microsecond.
                "datePublished": iso(at),
            })
        live = dict(common, **{
            "@type": "LiveBlogPosting",
            "datePublished": iso(started),
            "dateModified": iso(generated),
            "coverageStartTime": iso(started),
            "coverageEndTime": iso(generated),
            "liveBlogUpdate": updates,
        })
        graph = [_organisation(), live, _breadcrumbs()]

    return ld_json({"@context": "https://schema.org", "@graph": graph})


# --------------------------------------------------------------------------- #
# Body fragments
# --------------------------------------------------------------------------- #
def timeline_html(points: list[dict]) -> str:
    if not points:
        return '          <li class="tl-item" style="--i:0"><time>—</time>' \
               '<p>अभी इस खबर का कोई सत्यापित घटनाक्रम उपलब्ध नहीं है।</p></li>'
    rows = []
    for index, point in enumerate(points):
        label = esc(point.get("date_label") or "—")
        text = esc(point.get("text", ""))
        source = point.get("source_hi") or ""
        src_html = f'<span class="tl-src">{esc(source)}</span>' if source else ""
        rows.append(f'          <li class="tl-item" style="--i:{index}">'
                    f"<time>{label}</time><p>{text}</p>{src_html}</li>")
    return "\n".join(rows)


def facts_html(facts: list[dict] | list[str]) -> str:
    rows = []
    for fact in facts:
        text = fact["text"] if isinstance(fact, dict) else fact
        rows.append(f"          <li>{esc(text)}</li>")
    return "\n".join(rows) or "          <li>अभी सत्यापित तथ्य उपलब्ध नहीं हैं।</li>"


def questions_html(questions: list[str]) -> str:
    rows = [f"          <li>{esc(q)}</li>" for q in questions]
    return "\n".join(rows) or (
        "          <li>इस खबर पर संबंधित विभाग की आधिकारिक प्रतिक्रिया अब तक "
        "उपलब्ध क्यों नहीं है?</li>")


def _card(url: str, title: str, summary: str, outlet: str, when: str,
          *, rel: str = "nofollow noopener") -> str:
    href = safe_url(url)
    info = []
    if outlet:
        info.append(f'<span class="src">{esc(outlet)}</span>')
    if when:
        if info:
            info.append('<span class="dot"></span>')
        info.append(f"<span>{esc(when)}</span>")
    desc = f'<p class="desc">{esc(summary)}</p>' if summary else ""
    inner = (f"<h3>{esc(title)}</h3>{desc}"
             f'<div class="info">{"".join(info)}</div>')
    if not href:
        # A link we cannot vouch for renders as plain text rather than as a
        # dead or unsafe anchor.
        return f'          <div class="card-text fade-in">{inner}</div>'
    rel_attr = f' rel="{esc(rel)}"' if rel else ""
    return (f'          <div class="card-text fade-in">'
            f'<a href="{href}"{rel_attr}>{inner}</a></div>')


def cards_html(cards: list[dict], *, empty: str) -> str:
    rows = [_card(c.get("url", ""), c.get("title", ""), c.get("summary", ""),
                  c.get("outlet", ""), c.get("when", "")) for c in cards]
    if not rows:
        return f'          <p class="empty-note">{esc(empty)}</p>'
    return "\n".join(rows)


RELATED_RE = re.compile(r"<!--RELATED-->.*?<!--/RELATED-->", re.S)


def related_html(cards: list[dict], topic: str | None = None) -> str:
    """The संबंधित खबरें section, between <!--RELATED--> anchors.

    With a `topic` (topics.TOPICS key) the cards are pages on that subject, and
    its label sits beside the heading so the reader sees why they are related.
    Without one they are only the latest days (related.pick found nothing on
    the same subject), so the heading says "और खबरें" instead. The cards are
    dated pages of this site, so the links are followed. The anchors let the
    daily job rewrite just this section on every dated page.
    """
    rows = [_card(c.get("url", ""), c.get("title", ""), "", "", c.get("when", ""),
                  rel="") for c in cards]
    if topic and rows:
        head = ('<h2>संबंधित खबरें</h2>'
                f'<span class="count">{esc(topics.TOPICS.get(topic, ""))}</span>')
    elif rows:
        head = "<h2>और खबरें</h2>"
    else:
        head = "<h2>संबंधित खबरें</h2>"
        rows = ['          <p class="empty-note">इस खबर से जुड़े दूसरे पन्ने अभी नहीं '
                'मिले। सभी दिनों की खबरें <a href="/breaking/archive">पुरालेख</a> '
                'में देखें।</p>']
    return ('<!--RELATED--><section class="feed">\n'
            f'        <div class="section-head">{head}</div>\n'
            '        <div class="grid-text">\n'
            + "\n".join(rows) + "\n"
            "        </div>\n"
            "      </section><!--/RELATED-->")


# --------------------------------------------------------------------------- #
# Sitemap: every /breaking page, in the footer
# --------------------------------------------------------------------------- #
SITEMAP_RE = re.compile(r"<!--SITEMAP-->.*?<!--/SITEMAP-->", re.S)


def sitemap_html(days, *, current: dict | None = None, month_of: str = "",
                 year: int | str | None = None) -> str:
    """The whole page footer: the live page, the archive, the feed, the
    disclaimer, the © line and one month's days.

    Only one month is listed, and only its newest `config.SITEMAP_DAYS` (7)
    days, one link each; every other day is one click away through the archive
    link, so the footer stays short instead of a wall of dates.

    On the live page that month is the month of the newest dated page, so on
    the 1st, before noon's snapshot, it still shows the month just ended rather
    than an empty line. On a dated page, `month_of` is its own slug and the
    month is its own. `current` ({slug, headline, date}) is a snapshot being
    written right now, so a dated page lists itself even though it is not on
    disk yet. `year` is the © year (default: the month's, or the current IST
    year).

    Looks the same as the news.manzill.com footer: a faint rule above the
    heading, then EVERYTHING in ONE paragraph that wraps across the full width,
    groups split by a thin "│" and nothing stacked under it. The fixed groups
    come first (pages · feed · disclaimer · ©) and the month's days, which grow
    every day, last. Each " · " / "│" is glued to the item before it with
    &nbsp; (a label to its first link), and multi-word links and the month
    label are nowrap, so a wrapped line never starts with a separator, strands
    a label or splits a link. The © line is plain text, free to wrap, so it
    fills the end of a line instead of jumping whole to the next one.

    Lives inside <footer>, where `footer a` already styles links. style.css is a
    byte-for-byte contract with every published page, so no new rules: the
    layout rides in inline styles on this block, which the daily job rewrites
    on every dated page.
    """
    entries: dict[str, tuple] = {}
    for day in list(days or []) + ([current] if current else []):
        slug = related.day_field(day, "slug") or ""
        date = related.day_field(day, "date")
        if not slug or date is None or slug in entries:
            continue
        entries[slug] = (date, related.day_field(day, "headline") or "")

    month_label = ""
    links: list[str] = []
    for slug, (date, headline) in sorted(entries.items(),
                                         key=lambda kv: kv[0], reverse=True):
        # Slugs are YYYY/MM/DD, so the first seven characters are the month.
        if month_of and slug[:7] != month_of[:7]:
            continue
        ist = to_ist(date)
        label = f"{HINDI_MONTHS[ist.month - 1]} {ist.year}"
        if month_label and label != month_label:
            break
        month_label = label
        name = hindi_date(date)
        tip = f"{name} — {headline}" if headline else name
        links.append(f'<a href="/breaking/{esc(slug)}" aria-label="{esc(name)}" '
                     f'title="{esc(tip)}">{ist.day}</a>')
        if len(links) >= config.SITEMAP_DAYS:
            break

    if year is None:
        year = month_of[:4] if month_of else to_ist(now_utc()).year
    groups = [
        f'<a href="/breaking" style="{_SM_NOWRAP}">लाइव ब्रेकिंग न्यूज़</a>{_SM_DOT}'
        f'<a href="/breaking/archive" style="{_SM_NOWRAP}">पुरालेख — सभी दिन</a>{_SM_DOT}'
        f'<a href="https://news.manzill.com/" style="{_SM_NOWRAP}">जयपुर न्यूज़ हिंदी में</a>',
        f'<strong>फ़ीड:</strong>&nbsp;'
        f'<a href="/breaking/rss.xml" style="{_SM_NOWRAP}">आरएसएस फ़ीड</a>',
        _DISCLAIMER,
        f'&copy; {esc(str(year))} जयपुर न्यूज़{_SM_DOT}'
        'सुधार/आपत्ति: <a href="https://x.com/manzill">X.com/Manzill</a>',
    ]
    if links:
        # The month's days grow every day, so they close the block.
        groups.append(f'<strong style="{_SM_NOWRAP}">{esc(month_label)}</strong>'
                      f"&nbsp;&mdash;&nbsp;" + _SM_DOT.join(links))
    return "\n".join([
        f'<!--SITEMAP--><nav class="sitemap" aria-label="साइट मैप" style="{_SM_NAV}">',
        '        <div class="section-head"><h2>साइट मैप</h2></div>',
        f'        <p style="{_SM_FLOW}">',
        "          " + _SM_SEP.join(groups),
        "        </p>",
        "      </nav><!--/SITEMAP-->",
    ])


# The footer sitemap's look, inline (see sitemap_html): the same rules as
# news.manzill.com's /site-links.css, coloured by each page's own tokens.
_SM_NAV = "border-top:1px solid var(--border);padding-top:24px"
_SM_FLOW = "line-height:2;margin:0 0 12px"
_SM_NOWRAP = "white-space:nowrap"
_SM_DOT = "&nbsp;&middot; "
_SM_SEP = ('&nbsp;<span aria-hidden="true" style="color:var(--muted);opacity:.45;'
           'margin:0 .55em;font-weight:400">│</span>\n          ')
_DISCLAIMER = ("जयपुर की ब्रेकिंग खबरें सार्वजनिक न्यूज़ फ़ीड से संकलित। रिपोर्टें प्रारंभिक "
               "हो सकती हैं &mdash; महत्वपूर्ण जानकारी की पुष्टि आधिकारिक स्रोतों से करें।")

# The three footer lines every page carried below the sitemap block before the
# block took over the whole footer: the disclaimer, a link line, and the © line,
# in the two exact forms published (generator pages; the 13 pre-generator
# pages). Matched exactly and only directly between <!--/SITEMAP--> and
# </footer>, so nothing else on a frozen page can be touched.
_OLD_FOOTER_TAIL_RE = re.compile(
    r"(<!--/SITEMAP-->)\s*"
    r"<p>जयपुर की ब्रेकिंग खबरें सार्वजनिक न्यूज़ फ़ीड से संकलित। रिपोर्टें प्रारंभिक हो सकती हैं "
    r"&mdash; महत्वपूर्ण जानकारी की पुष्टि आधिकारिक स्रोतों से करें।</p>\s*"
    r'<p><a href="/breaking/(?:archive">पुरालेख|rss\.xml">आरएसएस फ़ीड)</a> &middot; '
    r'<a href="https://news\.manzill\.com/?">जयपुर न्यूज़ हिंदी में</a></p>\s*'
    r"<p>&copy; \d{4} जयपुर न्यूज़(?: &middot; सुधार/आपत्ति: "
    r'<a href="https://x\.com/manzill">X\.com/Manzill</a>)?</p>\s*'
    r"(</footer>)")
# The © year a page already shows — in the block (&nbsp;) or an old tail (space).
_COPY_YEAR_RE = re.compile(r"&copy;(?:&nbsp;| )(\d{4})(?:&nbsp;| )जयपुर")


def _page_year(html: str, month_of: str = "") -> str | None:
    """Keep a refreshed page's © year: the one it shows, else its slug's year."""
    footer = html.rsplit("<footer>", 1)[-1]
    found = _COPY_YEAR_RE.search(footer)
    if found:
        return found.group(1)
    return month_of[:4] or None


def _drop_old_footer_tail(html: str) -> str:
    return _OLD_FOOTER_TAIL_RE.sub(lambda m: f"{m.group(1)}\n    {m.group(2)}", html, count=1)


def refresh_sitemap(html: str, days, *, month_of: str = "") -> str | None:
    """Rewrite only the sitemap block (the whole footer) and the page-scale
    block of a published page.

    The keep-last-page path and the daily snapshot use this so a new dated page
    is linked from the live page without re-rendering the story. The old
    footer lines below the block, if still there, are dropped (the block now
    carries them). Returns None when the anchor is missing (a page from before
    the block existed).
    """
    if not SITEMAP_RE.search(html):
        return None
    block = sitemap_html(days, month_of=month_of, year=_page_year(html, month_of))
    return ensure_page_scale(
        _drop_old_footer_tail(SITEMAP_RE.sub(lambda _m: block, html, count=1)))


# The footer link line every generated page carried before the sitemap block
# took over the RSS link; dropped when the block is first added, so a page never
# shows two RSS links.
_OLD_FOOTER_RSS = ' &middot; <a href="/breaking/rss.xml">आरएसएस फ़ीड</a>'


def refresh_page_blocks(html: str, *, related_cards: list[dict], days,
                        month_of: str, related_topic: str | None = None) -> str | None:
    """Bring a published dated page's संबंधित खबरें and sitemap up to date.

    These two anchored blocks, and the page-scale block in <head>
    (ensure_page_scale), are the only part of a dated page that is ever
    rewritten after it is frozen (the sitemap block is the whole footer; the
    old footer lines below it are dropped once); everything else stays
    byte-for-byte as it was published. A page from before the blocks existed has them added: the
    section just before </main>, the sitemap at the top of <footer>, the page
    scale just before </head>. Returns
    None when a page has neither the anchors nor those insertion points.
    """
    section = related_html(related_cards, related_topic)
    sitemap = sitemap_html(days, month_of=month_of, year=_page_year(html, month_of))

    if RELATED_RE.search(html):
        html = RELATED_RE.sub(lambda _m: section, html, count=1)
    elif "</main>" in html:
        head, tail = html.rsplit("</main>", 1)
        html = f"{head.rstrip()}\n\n      {section}\n    </main>{tail}"
    else:
        return None

    if SITEMAP_RE.search(html):
        html = SITEMAP_RE.sub(lambda _m: sitemap, html, count=1)
    elif "<footer>" in html:
        head, tail = html.split("<footer>", 1)
        tail = tail.replace(_OLD_FOOTER_RSS, "", 1)
        html = f"{head}<footer>\n      {sitemap}{tail}"
    else:
        return None
    return ensure_page_scale(_drop_old_footer_tail(html))


def date_strip(*, mode: str, generated: datetime, archive_href: str = "/breaking/archive",
               archive_label: str = "पुरालेख") -> str:
    return (f"\n          <span>{esc(hindi_date(generated))}</span>"
            f'\n          <a class="archive-link" href="{esc(archive_href)}">'
            f"{esc(archive_label)}</a>\n        ")


def livebar_actions(mode: str) -> str:
    if mode == "archive":
        return ('<a class="refresh-btn" href="/breaking">&#8635; ताज़ा ख़बर</a>')
    return ('<button class="refresh-btn" type="button" onclick="location.reload()" '
            'aria-label="रिफ्रेश">&#8635; रिफ्रेश</button>')


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
def render_page(state: dict, *, mode: str = "live", slug: str = "",
                prev_slug: str = "", next_slug: str = "", days=None) -> str:
    """Render the live page or one dated snapshot from `state`.

    `days` is the published archive (syndicate.scan_archive), which feeds the
    संबंधित खबरें section and the footer sitemap. Without it both still render,
    the first as an empty note and the second with just the live page and the
    archive.
    """
    lead = state.get("lead") or {}
    generated = parse_iso(state.get("generated_at")) or now_utc()
    checked = parse_iso(state.get("checked_at"))
    timeline = lead.get("developments") or []

    if mode == "archive":
        canonical = f"{config.SITE}/breaking/{slug}"
        og_image = f"{config.SITE}/breaking/{slug}/og.png"
        banner = "जयपुर ब्रेकिंग — सहेजा हुआ पन्ना"
        day_label = hindi_day_label(generated)
        strip = date_strip(mode=mode, generated=generated,
                           archive_href="/breaking/archive", archive_label="पुरालेख")
        note = ("यह पन्ना " + hindi_datetime(generated) +
                " की स्थिति है — बाद के अपडेट इसमें शामिल नहीं हैं।")
    else:
        canonical = config.BREAKING_URL
        og_image = f"{config.SITE}/breaking/og.png"
        banner = "लाइव ब्रेकिंग न्यूज़"
        day_label = ""
        strip = date_strip(mode=mode, generated=generated)
        note = "इसी खबर का सिलसिला — नवीनतम अपडेट सबसे ऊपर।"

    headline = lead.get("headline") or "ब्रेकिंग जयपुर न्यूज़"
    title = f"{headline} | ब्रेकिंग जयपुर न्यूज़"
    description = truncate(lead.get("analysis") or
                           "जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें हिंदी में।", 200)

    # "अंतिम जाँच" appears only when the bot checked more recently than the story
    # changed, so a quiet hour reads as "checked, nothing new" instead of a
    # frozen page. The element is absent otherwise — an empty span would render
    # a stray middot from the .checked::before rule.
    checked_html = ""
    if mode == "live" and checked and (checked - generated).total_seconds() > 60:
        checked_html = (f'<span class="checked">अंतिम जाँच '
                        f"{esc(hindi_datetime(checked))}</span>")

    sources = [dict(c, when=c.get("when", "")) for c in lead.get("sources", [])]

    days = list(days or [])
    current = None
    if mode == "archive" and slug:
        # A snapshot lists itself in its own sitemap even before it exists on
        # disk. Its date is the slug's, not generated_at: a story that has led
        # for three days was generated three days before today's snapshot.
        current = {"slug": slug, "headline": headline,
                   "date": syndicate.snapshot_date(slug) or generated}
    related_topic, related_cards = related.pick(
        lead, days, page_slug=slug if mode == "archive" else "")
    sitemap_month = slug if mode == "archive" else ""

    slots = {
        "STYLE": _style(),
        "PAGE_SCALE": PAGE_SCALE_HTML,
        "HEAD_META": head_meta(
            title=title, description=description, canonical=canonical,
            og_image=og_image, mode=mode,
            published=parse_iso(lead.get("started_at")) or generated,
            modified=generated,
            prev_url=f"{config.SITE}/breaking/{prev_slug}" if prev_slug else "",
            next_url=f"{config.SITE}/breaking/{next_slug}" if next_slug else ""),
        "LDJSON": build_jsonld(lead, mode=mode, canonical=canonical,
                               og_image=og_image, timeline=timeline,
                               generated=generated, day_label=day_label),
        "BANNER_LABEL": esc(banner),
        "DATE_STRIP": strip,
        "UPDATED": esc(f"अंतिम अपडेट {hindi_datetime(generated)}"),
        "CHECKED": checked_html,
        "LIVEBAR_ACTIONS": livebar_actions(mode),
        "HEADLINE": esc(headline),
        "ANALYSIS": esc(lead.get("analysis", "")),
        "UPDATE_COUNT": esc(f"{len(timeline)} घटनाक्रम") if timeline else "",
        "TIMELINE": timeline_html(timeline),
        "TIMELINE_NOTE": esc(note),
        "KEY_FACTS": facts_html(lead.get("key_facts", [])),
        "ACCOUNTABILITY": questions_html(lead.get("accountability_questions", [])),
        "WHAT_NEXT": esc(lead.get("what_next") or
                         "इस खबर पर आधिकारिक प्रतिक्रिया और आगे की कार्रवाई का "
                         "इंतज़ार है।"),
        "SOURCES": cards_html(sources, empty="स्रोत लेख अभी उपलब्ध नहीं हैं।"),
        "OTHER_STORIES": cards_html(state.get("other_stories", []),
                                    empty="इस समय जयपुर से कोई अन्य ब्रेकिंग खबर नहीं।"),
        "RELATED": related_html(related_cards, related_topic),
        "SITEMAP": sitemap_html(days, current=current, month_of=sitemap_month,
                                year=to_ist(generated).year),
    }
    return fill(_template("page.html"), slots)


CHECKED_RE = re.compile(r"<!--CHECKED-->.*?<!--/CHECKED-->", re.S)


def refresh_checked(html: str, checked: datetime, generated: datetime) -> str | None:
    """Rewrite only the 'अंतिम जाँच' stamp on an already-published page.

    This is the keep-the-last-page path. Returns None when the anchor is missing
    (an externally-edited page), because blindly regexing someone else's HTML is
    how a good page becomes a broken one.
    """
    if not CHECKED_RE.search(html):
        return None
    inner = ""
    if (checked - generated).total_seconds() > 60:
        inner = (f'<span class="checked">अंतिम जाँच '
                 f"{esc(hindi_datetime(checked))}</span>")
    return CHECKED_RE.sub(f"<!--CHECKED-->{inner}<!--/CHECKED-->", html, count=1)


def render_archive_index(days: list[dict]) -> str:
    """`days` is [{slug, headline, date (datetime), url}], newest first."""
    months: list[str] = []
    current = None
    cards: list[str] = []

    def flush() -> None:
        if current and cards:
            months.append(
                '      <section class="feed">\n'
                f'        <div class="section-head"><h2>{esc(current)}</h2>'
                f'<span class="count">{len(cards)} दिन</span></div>\n'
                '        <div class="grid-text">\n' + "\n".join(cards) + "\n"
                "        </div>\n      </section>\n")

    for day in days:
        label = f"{hindi_date(day['date']).split(' ', 1)[1]}"
        if label != current:
            flush()
            current, cards = label, []
        cards.append(_card(day["url"], day["headline"], "",
                           "", hindi_day_label(day["date"])))
    flush()

    newest = days[0]["date"] if days else now_utc()
    slots = {
        "STYLE": _style(),
        "PAGE_SCALE": PAGE_SCALE_HTML,
        "HEAD_META": head_meta(
            title="ब्रेकिंग जयपुर न्यूज़ पुरालेख | रोज़ का रिकॉर्ड",
            description="जयपुर की ब्रेकिंग खबरों का दिन-वार पुरालेख — हर दिन दोपहर "
                        "12 बजे (IST) सहेजा गया पन्ना।",
            canonical=config.ARCHIVE_URL,
            og_image=f"{config.SITE}/breaking/og.png", mode="archive",
            published=days[-1]["date"] if days else newest, modified=newest),
        "LDJSON": ld_json({
            "@context": "https://schema.org",
            "@graph": [
                _organisation(),
                {"@type": "CollectionPage",
                 "name": "ब्रेकिंग जयपुर न्यूज़ पुरालेख",
                 "url": config.ARCHIVE_URL,
                 "inLanguage": "hi-IN",
                 "mainEntity": {
                     "@type": "ItemList",
                     "numberOfItems": len(days),
                     "itemListElement": [
                         {"@type": "ListItem", "position": i + 1,
                          "url": d["url"], "name": d["headline"]}
                         for i, d in enumerate(days)],
                 }},
                _breadcrumbs(),
            ]}),
        "TOTAL": str(len(days)),
        "MONTHS": "\n".join(months) or
                  '      <p class="empty-note">अभी कोई सहेजा हुआ पन्ना नहीं है।</p>',
        "SITEMAP": sitemap_html(days, year=to_ist(newest).year),
    }
    return fill(_template("archive_index.html"), slots)
