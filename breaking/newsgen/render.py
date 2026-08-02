#!/usr/bin/env python3
"""Turn the chosen story into breaking/index.html, rss.xml and the news sitemap.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import re
import json
import shutil
import importlib.util
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path

from .config import IST

from .config import (
    BRAND_SUFFIX,
    MIN_TIMELINE_STEPS,
    NEWS_PUBLICATION_NAME,
    NEWS_SITE,
    NEWS_SITEMAP_PATH,
    OLD_DIR,
    OUT_HTML,
    PAGE_URL,
    RSS_PATH,
    TIMELINE_MAX,
)

from .util import (
    _iso_or,
    _xml_esc,
    esc,
    to_ist,
)

from .hindi import (
    _ai_str,
    _ai_str_list,
    _hindi_datetime,
    _hindi_point_label,
    _src_time,
    hindi_source,
    to_hindi,
)

from .clustering import (
    cluster_id,
    cluster_sources,
)

from .selection import (
    order_secondary,
)


def _lead_from_ai(ai: dict, clusters: list[dict],
                  source_objs: list[dict] | None = None) -> tuple[dict | None, list[dict]]:
    """Map the Groq Hindi JSON onto the render model. Returns (lead, other_stories). `source_objs`
    (the lead story's arc sources) render as the स्रोत cards when given, else the lead cluster's sources."""
    top = clusters[0]
    # to_hindi() strips English/acronyms/field-name tags from every VISIBLE field (not the
    # event_type enum, which is a non-visible tag) so the page stays Devanagari-only.
    headline = to_hindi((ai.get("lead_headline") or "").strip())
    if not headline:
        headline = to_hindi(top.get("headline", ""))   # de-Latinised cluster headline as fallback
    if not headline:
        return None, []
    event_type = (ai.get("event_type") or "other").strip().lower()
    analysis = to_hindi((ai.get("analysis") or "").strip())

    # key_facts / developments must be flat arrays of strings / {date_label,text} objects. The model
    # sometimes nests them (an array-in-an-array, or the whole developments list dropped into
    # key_facts); coerce defensively so a raw structure repr NEVER reaches the page.
    key_facts = _ai_str_list(ai.get("key_facts"), 8)
    accountability = _ai_str_list(ai.get("accountability_questions"), 5)
    what_next = to_hindi((ai.get("what_next") or "").strip())

    developments: list[dict] = []

    def add_dev(d) -> None:
        if len(developments) >= TIMELINE_MAX:
            return
        if isinstance(d, dict):
            text = _ai_str(d.get("text") or d.get("") or "")
            label = _ai_str(d.get("date_label") or d.get("label") or d.get("_") or "")
            if text:
                developments.append({"label": label, "text": text})
        elif isinstance(d, (list, tuple)):
            for i in d:            # recover a nested [{date_label,text}, …] the model wrapped in a list
                add_dev(i)
        elif isinstance(d, str):
            t = to_hindi(d.strip())
            if t:
                developments.append({"label": "", "text": t})
        # any other type: skip — never str() it onto the page

    for d in (ai.get("developments") or []):
        add_dev(d)

    src_objs = source_objs if source_objs is not None else cluster_sources(top, limit=6)
    sources_hi = ai.get("sources_hi") or []
    sources = []
    for i, s in enumerate(src_objs):
        # sources_hi is {title, summary} (so the स्रोत card can carry a description like the
        # यह भी ब्रेकिंग cards do), but a bare title string is still accepted: a model that answers in
        # the older shape then renders title-only cards instead of losing every source. Same
        # dict-or-str tolerance as add_dev above.
        raw = sources_hi[i] if i < len(sources_hi) else None
        if isinstance(raw, dict):
            hi = _ai_str(raw.get("title") or raw.get("headline") or "") or None
            summary_hi = _ai_str(raw.get("summary") or "")
        elif isinstance(raw, str):
            hi, summary_hi = _ai_str(raw), ""
        else:
            hi, summary_hi = None, ""
        # Drop a source only when the card would carry NOTHING that identifies it — no Hindi title,
        # no summary, and no resolvable outlet. Dropping on a missing title alone throws away good
        # content: when the model echoes the English titles it still writes the summaries in Hindi
        # (commit 9bff1fb — 4 junk titles, 4 perfect summaries), so a title-only test would have
        # emptied the whole स्रोत section on a run where every description was fine. With a title
        # missing, the render's fallback chain (title_hi or hindi_source or "ताज़ा रिपोर्ट") supplies
        # the heading and the card keeps its description, publisher and timestamp — the shape commit
        # 9207fe5 already shipped, where four cards were headed by their outlet name and read fine.
        if not hi and not summary_hi and not hindi_source(s["source"]):
            continue
        sources.append({"title_hi": hi or "", "summary_hi": summary_hi, "url": s["url"],
                        "source": s["source"], "published": s["published"]})

    # The source whose angle and tone the write-up adopted leads the स्रोत cards, so a reader can see
    # WHO reported the story that way. Reordering happens AFTER the positional sources_hi mapping
    # above — the Hindi title for card i belongs to src_objs[i], so moving anything before that pairs
    # each card with another outlet's headline. -1 (or a malformed index) means no source challenged
    # the government/system, and the cards keep their coverage order.
    lead_src = ai.get("lead_source_index")
    if isinstance(lead_src, str) and lead_src.strip().lstrip("-").isdigit():
        lead_src = int(lead_src.strip())
    if isinstance(lead_src, int) and 0 <= lead_src < len(src_objs):
        url = src_objs[lead_src].get("url")
        pick = next((i for i, s in enumerate(sources) if s["url"] == url), None)
        if pick:  # 0 is already first; None means the card was dropped as unidentifiable
            sources.insert(0, sources.pop(pick))
            print(f"  angle: leading with source #{lead_src} ({src_objs[lead_src].get('source') or '?'})")

    # Outlets the feed named but HINDI_SOURCE cannot render in Devanagari lose their byline on the
    # page. Nothing downstream can report which alias is missing — by design the English name never
    # reaches the HTML — so name them in the Actions log, where the next whitelist edit is a
    # copy-paste. Log-only: an unknown outlet is not an error.
    unmapped = sorted({s["source"] for s in src_objs if s.get("source") and not hindi_source(s["source"])})
    if unmapped:
        print(f"  note: no HINDI_SOURCE entry for {', '.join(unmapped)} — cards render without a byline")

    lead = {
        "id": cluster_id(top),
        "headline": headline,
        "event_type": event_type,
        "analysis": analysis,
        "key_facts": key_facts,
        "accountability_questions": accountability,
        "what_next": what_next,
        "developments": developments,
        "sources": sources,
    }

    others = order_secondary(clusters)  # other fresh political stories, most-covered first
    os_ai = ai.get("other_stories") or []
    other_stories = []
    for i, c in enumerate(others):
        if i >= len(os_ai) or not isinstance(os_ai[i], dict):
            continue
        hl = to_hindi((os_ai[i].get("headline") or "").strip())
        summary = to_hindi((os_ai[i].get("summary") or "").strip())
        src = cluster_sources(c, limit=1)
        src_hi = hindi_source(src[0]["source"]) if src else ""
        # Same degrade as the स्रोत cards above: an echoed English headline blanks, but the Hindi
        # summary usually survives, so keep the card whenever it still has a summary or a nameable
        # outlet and let the render fall back for the heading. Drop only the truly contentless ones.
        if not hl and not summary and not src_hi:
            continue
        other_stories.append({
            "headline": hl,
            "summary": summary,
            "url": src[0]["url"] if src else PAGE_URL,
            "source": src[0]["source"] if src else "",
        })
    return lead, other_stories
def _holding_lead() -> dict:
    """A fully-Hindi holding lead used only when Groq is unreachable (no English)."""
    return {
        "id": "holding",
        "headline": "जयपुर: ताज़ा खबरें अपडेट हो रही हैं",
        "event_type": "other",
        "analysis": "विस्तृत हिंदी कवरेज तैयार हो रहा है। कृपया कुछ ही देर में दोबारा देखें — "
                    "यह पेज दिनभर अपने-आप अपडेट होता रहता है।",
        "developments": [],
        "sources": [],
    }
def _source_card(s: dict) -> str:
    """One स्रोत card. The heading prefers the AI's Hindi title and falls back to the outlet name.

    When it DOES fall back, the outlet name is dropped from the byline below — otherwise the card
    prints the same words twice, which is what the 31 Jul page shipped: "एबीपी लाइव / एबीपी लाइव ·
    31 जुलाई, रात 12:47". The timestamp alone reads as a deliberate short card rather than a bug."""
    name_hi = hindi_source(s.get("source", ""))
    title = _ai_str(s.get("title_hi") or "")
    heading = title or name_hi or "ताज़ा रिपोर्ट"
    byline = "" if not title else name_hi     # heading already IS the outlet — don't repeat it
    return (
        f'<div class="card-text fade-in">'
        f'<a href="{esc(s["url"])}" rel="nofollow">'
        f'<h3>{esc(heading)}</h3>'
        + (f'<p class="desc">{esc(s["summary_hi"])}</p>' if s.get("summary_hi") else "")
        + f'<div class="info">{_src_meta(byline, _src_time(s))}</div>'
        f'</a></div>'
    )
def _src_meta(name_hi: str, time_hi: str) -> str:
    """Build the '.info' row from a Hindi source name + Hindi time, omitting blanks."""
    parts = []
    if name_hi:
        parts.append(f'<span class="src">{esc(name_hi)}</span>')
    if time_hi:
        parts.append(f'<span>{esc(time_hi)}</span>')
    return '<span class="dot"></span>'.join(parts)
def attach_dev_times(lead: dict, points: list[dict]) -> None:
    """Stamp each timeline development with a real archived timestamp + source outlet where the mapping
    is unambiguous — never fabricated.

    Two cases:
    - Counts match (devs == points): the AI narrated exactly one development per dated point in order,
      so align by index and use each point's exact IST date+time and reporting outlet.
    - Richer timeline (devs != points): the AI added process-milestone steps beyond the dated points
      (relative labels like 'शिकायत के बाद' for undated ones). We can't align by index, so we attach
      the outlet only to steps whose date_label exactly matches an archived point's Hindi label, and
      leave the relative-label steps as the AI wrote them (text still shows; no invented time)."""
    devs = lead.get("developments") or []
    if not devs or not points:
        return
    if len(devs) == len(points):
        for dev, point in zip(devs, points):
            label = _hindi_point_label(point)
            if label:
                dev["label"] = label
            src_hi = hindi_source(point.get("source", ""))
            if src_hi:
                dev["source_hi"] = src_hi
        return
    # Richer timeline: map each archived point's Hindi label -> its outlet, then stamp the outlet onto
    # any development the AI dated to that exact label.
    src_by_label: dict[str, str] = {}
    for point in points:
        label = _hindi_point_label(point)
        if label:
            src_by_label.setdefault(label, hindi_source(point.get("source", "")))
    for dev in devs:
        src_hi = src_by_label.get((dev.get("label") or "").strip())
        if src_hi:
            dev["source_hi"] = src_hi
def ensure_timeline_depth(lead: dict) -> None:
    """Guarantee the timeline is never a lone entry.

    A genuinely single-source breaking story has only one dated archive point, so the AI can hand
    back just one development even though the (now generalized) prompt asks for a multi-step arc.
    When there are fewer than MIN_TIMELINE_STEPS, expand into a narrative arc using ONLY content the
    AI already produced from sources — the lead's own key_facts and what_next — with RELATIVE Hindi
    labels and NO timestamps or outlet stamps. This invents no facts and no times; it re-narrates
    already-sourced content as ordered steps so 'घटनाक्रम' reads as शुरुआत → अब. The one real dated
    development keeps its real time/outlet at the top; the forward-looking 'आगे' step sits last as
    the live/developing point. The prompt is the primary path — this is a best-effort safety net."""
    devs = lead.get("developments") or []
    if len(devs) >= MIN_TIMELINE_STEPS:
        return
    seen = {(d.get("text") or "").strip() for d in devs if (d.get("text") or "").strip()}

    context_steps: list[dict] = []
    for fact in (lead.get("key_facts") or []):
        if not isinstance(fact, str):   # key_facts are already clean strings; skip any stray non-string
            continue
        text = fact.strip()
        if text and text not in seen:
            context_steps.append({"label": "मामले में", "text": text})
            seen.add(text)

    what_next = (lead.get("what_next") or "").strip()
    tail = [{"label": "आगे", "text": what_next}] if what_next and what_next not in seen else []

    need = MIN_TIMELINE_STEPS - len(devs)
    context_steps = context_steps[:max(need - len(tail), 0)]
    if context_steps or tail:
        lead["developments"] = devs + context_steps + tail
_CONTRACT = None
def _contract():
    """Load the sibling page_contract module by path, once.

    By path rather than `import page_contract` because this file is itself loaded by path — both
    check_page.py and the tests use spec_from_file_location from whatever cwd CI happens to run in,
    and then `breaking/` is not on sys.path. The dependency runs one way only (generator →
    page_contract), so there is no import cycle."""
    global _CONTRACT
    if _CONTRACT is None:
        spec = importlib.util.spec_from_file_location(
            "breaking_page_contract",
            Path(__file__).resolve().parent.parent / "page_contract.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CONTRACT = mod
    return _CONTRACT
def _assert_valid_body(analysis_html: str) -> None:
    """Post-output guard for the पूरी खबर body: exactly ONE non-empty <p>, and no stray backslash or
    leaked line-break token. Raise ValueError so render() aborts before a malformed page is written
    (hence before it is committed or snapshotted).

    The rules themselves now live in page_contract.assert_valid_body, alongside the rest of the page
    contract; this stays as the name check_page.py and render() already call. PageContractError
    subclasses ValueError, so every existing `except ValueError` keeps working."""
    _contract().assert_valid_body(analysis_html)
def render(state: dict, now: datetime) -> None:
    lead = state.get("lead") or {}
    other_stories = state.get("other_stories") or []
    # Two distinct stamps, so a quiet news hour can't be mistaken for a dead pipeline:
    #   अंतिम अपडेट = when the STORY last changed (state["last_updated"]);
    #   अंतिम जाँच  = when the bot last checked the feeds (state["last_checked"], every run).
    # Falls back to `now` for a first render / pre-heartbeat state file. The check stamp is hidden
    # when it isn't meaningfully newer than the update stamp — no point showing both on a run that
    # just rewrote the page.
    updated_ist = _hindi_datetime(_iso_or(state.get("last_updated"), now))
    checked_dt = _iso_or(state.get("last_checked"), now)
    checked_ist = _hindi_datetime(checked_dt)
    show_checked = checked_ist != updated_ist

    headline = lead.get("headline") or "जयपुर: ताज़ा खबरें अपडेट हो रही हैं"
    headline_html = esc(headline)
    title = (f"{headline} | {BRAND_SUFFIX}" if lead.get("headline")
             else f"{BRAND_SUFFIX} — लाइव अपडेट | जयपुर न्यूज़")

    # पूरी खबर is ONE flowing paragraph. Strip any legacy separator/backslash artifact and collapse
    # every break so the body renders as a single <p> (no scatter, and no separator token survives).
    body = (lead.get("analysis") or "").replace("\\n", " ").replace("\\", " ")
    body = re.sub(r"\s+", " ", body).strip()
    analysis_html = f"<p>{esc(body)}</p>" if body else "<p>खबर विकसित हो रही है।</p>"

    # मुख्य तथ्य (key facts)
    key_facts = lead.get("key_facts", [])
    if key_facts:
        kf = "\n          ".join(f"<li>{esc(f)}</li>" for f in key_facts)
        key_facts_html = (
            '<section class="feed">\n'
            '        <div class="section-head"><h2>मुख्य तथ्य</h2></div>\n'
            f'        <ul class="facts">\n          {kf}\n        </ul>\n'
            '      </section>'
        )
    else:
        key_facts_html = ""

    # जवाबदेही के सवाल (accountability questions) — the fourth-pillar critique: fact-grounded questions
    # the coverage isn't asking. Labelled as ANALYSIS (disclaimer note) so it's never read as straight
    # reporting; shown for every political lead (hidden only if the AI returned nothing).
    aq = lead.get("accountability_questions") or []
    if isinstance(aq, str):
        aq = [aq]
    aq = [q for q in aq if isinstance(q, str) and q.strip()]
    if aq:
        aq_items = "\n          ".join(f"<li>{esc(q)}</li>" for q in aq)
        police_html = (
            '<section class="accountability fade-in">\n'
            '        <h2>जवाबदेही के सवाल</h2>\n'
            '        <p style="opacity:.7;font-size:.85em;margin:.1em 0 .7em">'
            'उपलब्ध तथ्यों पर आधारित विश्लेषणात्मक सवाल।</p>\n'
            f'        <ul class="facts">\n          {aq_items}\n        </ul>\n'
            '      </section>'
        )
    else:
        police_html = ""

    # आगे क्या (what next)
    what_next = (lead.get("what_next") or "").strip()
    what_next_html = (
        '<section class="feed">\n'
        '        <div class="section-head"><h2>आगे क्या</h2></div>\n'
        f'        <p class="whatnext">{esc(what_next)}</p>\n'
        '      </section>'
    ) if what_next else ""

    # Sources — Hindi title, then what that report said, then "publisher · time". Same card shape as
    # the यह भी ब्रेकिंग grid below (.card-text .desc is already styled, 3-line clamp); the description
    # is omitted when the AI gave none, so a summary-less source never renders an empty <p>.
    # Links open in the SAME tab.
    sources = lead.get("sources", [])
    if sources:
        source_items = "\n".join(_source_card(s) for s in sources)
    else:
        source_items = '<div class="empty-note">स्रोत जुटाए जा रहे हैं।</div>'

    # Developments — a past→present chain (oldest at top, newest at bottom). Each entry carries a
    # real timestamp (<time>), a 2-3 sentence account (<p>), and, when known, the reporting outlet.
    developments = lead.get("developments", [])
    if developments:
        # Newest first (descending) — the live/developing dot pulses on the FIRST (top) item. --i gives
        # each item a tiny stagger for the scroll-triggered reveal (see the observer <script> + CSS).
        timeline_html = "\n".join(
            f'<li class="tl-item" style="--i:{i}">'
            + (f'<time>{esc(d.get("label"))}</time>' if d.get("label") else "")
            + f'<p>{esc(d.get("text"))}</p>'
            + (f'<span class="tl-src">{esc(d.get("source_hi"))}</span>' if d.get("source_hi") else "")
            + '</li>'
            for i, d in enumerate(reversed(developments))
        )
    else:
        timeline_html = '<li class="tl-item"><p>अपडेट हो रहा है।</p></li>'
    # The timeline is always the lead story's own chronology ("घटनाक्रम"). Heading/note come from
    # build() via state.
    tl_heading = (state.get("timeline_heading") or "घटनाक्रम").strip()
    tl_note = (state.get("timeline_note") or "नवीनतम अपडेट सबसे ऊपर।").strip()
    update_count = f"{len(developments)} घटनाक्रम" if developments else "अपडेट हो रहा है"

    # Secondary "अन्य ताज़ा खबरें" — Hindi, links in the same tab.
    if other_stories:
        cards = "\n".join(
            f'<div class="card-text fade-in">'
            f'<a href="{esc(o["url"])}" rel="nofollow">'
            f'<h3>{esc(o.get("headline") or hindi_source(o.get("source", "")) or "ताज़ा रिपोर्ट")}</h3>'
            + (f'<p class="desc">{esc(o["summary"])}</p>' if o.get("summary") else "")
            + f'<div class="info">{_src_meta(hindi_source(o.get("source", "")), "")}</div>'
            f'</a></div>'
            for o in other_stories
        )
        other_section = (
            '<section class="feed">\n'
            '        <div class="section-head"><h2>यह भी ब्रेकिंग</h2></div>\n'
            f'        <div class="grid-text">\n{cards}\n        </div>\n'
            '      </section>'
        )
    else:
        other_section = ""

    # JSON-LD: publisher (NewsMediaOrganization) + this live coverage (LiveBlogPosting), hi-IN.
    news_org = {
        "@type": "NewsMediaOrganization",
        "name": "जयपुर न्यूज़ | Jaipur News",
        "url": NEWS_SITE + "/",
        "inLanguage": "hi-IN",
        "logo": {"@type": "ImageObject", "url": NEWS_SITE + "/icon-512.png",
                 "width": 512, "height": 512},
        "image": NEWS_SITE + "/og-image.png",
        "description": "जयपुर, राजस्थान, भारत और दुनिया की ताज़ा खबरें हिंदी में | Jaipur News",
    }
    liveblog = {
        "@type": "LiveBlogPosting",
        "headline": headline,
        "url": PAGE_URL,
        "inLanguage": "hi-IN",
        "datePublished": now.isoformat(),
        "dateModified": now.isoformat(),
        "coverageStartTime": now.isoformat(),
        "about": {"@type": "Place", "name": "जयपुर, राजस्थान, भारत"},
        "publisher": {"@type": "NewsMediaOrganization",
                      "name": "जयपुर न्यूज़ | Jaipur News", "url": NEWS_SITE + "/"},
        "liveBlogUpdate": [
            {"@type": "BlogPosting", "headline": d.get("text", "")[:110],
             "datePublished": now.isoformat(), "articleBody": d.get("text", "")}
            for d in developments[:20]
        ],
    }
    ld = {"@context": "https://schema.org", "@graph": [news_org, liveblog]}
    ld_json = json.dumps(ld, ensure_ascii=False, indent=2)

    replacements = {
        "{{TITLE}}": esc(title),
        "{{HEADLINE}}": headline_html,
        "{{ANALYSIS}}": analysis_html,
        "{{KEY_FACTS}}": key_facts_html,
        "{{POLICE}}": police_html,
        "{{WHAT_NEXT}}": what_next_html,
        "{{SOURCES}}": source_items,
        "{{TIMELINE}}": timeline_html,
        "{{TIMELINE_HEADING}}": esc(tl_heading),
        "{{TIMELINE_NOTE}}": esc(tl_note),
        "{{OTHER_STORIES}}": other_section,
        "{{UPDATED_IST}}": esc(updated_ist),
        "{{CHECKED_IST}}": (f'<span class="checked">अंतिम जाँच {esc(checked_ist)}</span>'
                            if show_checked else ""),
        "{{UPDATE_COUNT}}": esc(update_count),
        "{{LDJSON}}": ld_json,
    }
    page = PAGE_TEMPLATE
    for token, value in replacements.items():
        page = page.replace(token, value)

    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    # Kept alongside the page-level contract below: this one sees the body fragment directly, while
    # the contract's BODY_SHAPE rule has to re-extract it from the assembled HTML. If the two ever
    # disagree, the extraction is what is broken.
    _assert_valid_body(analysis_html)
    # Pre-write gate: check the WHOLE assembled page, not just the body, and check it before anything
    # touches the disk — so a page that violates the contract is never written, and therefore never
    # committed by the workflow nor frozen into a dated snapshot. WARNs are printed for the Actions
    # log; a FAIL raises and the last good page stays live. check_page.py re-runs the identical rules
    # on the file afterwards, which is what catches a drift between this call site and CI.
    for finding in _contract().assert_page_contract(page):
        print(f"  ⚠ [{finding.rule}] {finding.message}")
    OUT_HTML.write_text(page)
    render_rss(state, now)
    render_news_sitemap(state, now)
def _rss_item(title: str, desc: str, guid: str, pub: datetime) -> str:
    return (
        "    <item>\n"
        f"      <title>{_xml_esc(title)}</title>\n"
        f"      <link>{PAGE_URL}</link>\n"
        f'      <guid isPermaLink="false">{_xml_esc(guid)}</guid>\n'
        f"      <pubDate>{format_datetime(pub)}</pubDate>\n"
        f"      <description>{_xml_esc(desc)}</description>\n"
        "    </item>"
    )
def render_rss(state: dict, now: datetime) -> None:
    """Emit breaking/rss.xml (Hindi): the lead plus one item per development."""
    lead = state.get("lead") or {}
    lead_id = lead.get("id", "bn")
    items = []
    if lead.get("headline"):
        analysis = re.sub(r"\s+", " ", (lead.get("analysis") or "").replace("\\", " ")).strip()
        items.append(_rss_item(lead["headline"], analysis or lead["headline"],
                               f"{lead_id}-lead", now))
        for i, d in enumerate(lead.get("developments", [])):
            text = d.get("text", "")
            if text:
                items.append(_rss_item(text, text, f"{lead_id}-dev-{i}", now))
    if not items:
        items.append(_rss_item(
            "जयपुर की ताज़ा खबरें अपडेट हो रही हैं",
            "विस्तृत हिंदी कवरेज तैयार हो रहा है। यह फ़ीड घटनाओं के विकसित होने पर अपडेट होता रहता है।",
            f"bn-idle-{to_ist(now).strftime('%Y%m%d')}", now))

    feed = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>जयपुर न्यूज़ &#8212; ब्रेकिंग</title>\n"
        f"    <link>{PAGE_URL}</link>\n"
        f'    <atom:link href="{PAGE_URL}/rss.xml" rel="self" type="application/rss+xml"/>\n'
        "    <description>जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें हिंदी में &#8212; दिन की "
        "प्रमुख खबर और लगातार अपडेट।</description>\n"
        "    <language>hi-IN</language>\n"
        f"    <lastBuildDate>{format_datetime(now)}</lastBuildDate>\n"
        "    <ttl>20</ttl>\n"
        + "\n".join(items) + "\n"
        "  </channel>\n"
        "</rss>\n"
    )
    RSS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RSS_PATH.write_text(feed)
def _url_block(loc: str, lastmod: str, changefreq: str, priority: str) -> str:
    return (
        "  <url>\n"
        f"    <loc>{loc}</loc>\n"
        f"    <lastmod>{lastmod}</lastmod>\n"
        f"    <changefreq>{changefreq}</changefreq>\n"
        f"    <priority>{priority}</priority>\n"
        "  </url>\n"
    )
def _news_block(loc: str, lastmod: str, changefreq: str, priority: str,
                title: str, published: str) -> str:
    """A <url> block carrying Google-News markup as well as the ordinary sitemap fields.

    Google News reads <news:news> only for URLs published in the last couple of days, so this is used
    for the live page alone — see render_news_sitemap() for why the dated archives stay plain."""
    return (
        "  <url>\n"
        f"    <loc>{loc}</loc>\n"
        f"    <lastmod>{lastmod}</lastmod>\n"
        f"    <changefreq>{changefreq}</changefreq>\n"
        f"    <priority>{priority}</priority>\n"
        "    <news:news>\n"
        "      <news:publication>\n"
        f"        <news:name>{_xml_esc(NEWS_PUBLICATION_NAME)}</news:name>\n"
        "        <news:language>hi</news:language>\n"
        "      </news:publication>\n"
        f"      <news:publication_date>{published}</news:publication_date>\n"
        f"      <news:title>{_xml_esc(title)}</news:title>\n"
        "    </news:news>\n"
        "  </url>\n"
    )
def render_news_sitemap(state: dict, now: datetime) -> None:
    """Emit breaking/sitemap.xml: the live page plus every dated archive snapshot.

    The live ``/breaking`` page leads with a fresh lastmod; each ``breaking/YYYY/MM/DD/index.html``
    archive is listed after it (newest first) as a static, self-canonical page so search engines can
    index each day on its own. The date glob never matches ``breaking/index.html`` or ``data/``.

    The live entry carries <news:news> (headline + publication date), which is what makes this a
    Google NEWS sitemap rather than a plain one — without it Google News has no title or publication
    date to read for a page whose whole purpose is breaking news.

    Only the live page gets news markup. The dated snapshots deliberately do not, for two reasons:
    snapshot.py copies breaking/index.html verbatim, so TODAY's snapshot is a byte-for-byte duplicate
    of /breaking and marking both would file two news entries for one story; and a snapshot's own
    headline is not stored anywhere, so its <news:title> could only be a generic "brand — dd/mm/yyyy",
    which is worse than no news entry. Archives are yearly/0.5 — indexable pages, not news."""
    lastmod = to_ist(now).strftime("%Y-%m-%dT%H:%M:%S+05:30")
    # Guarded exactly as render_rss does: an idle/holding page has no lead, and the brand line is a
    # truthful title for it. publication_date is when the STORY last changed, not when this ran.
    headline = ((state.get("lead") or {}).get("headline") or "").strip() or BRAND_SUFFIX
    published = _iso_or(state.get("last_updated"), now).astimezone(IST).strftime(
        "%Y-%m-%dT%H:%M:%S+05:30")
    blocks = [_news_block(PAGE_URL, lastmod, "hourly", "0.9", headline, published)]

    dated = NEWS_SITEMAP_PATH.parent.glob(
        "[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/index.html")
    for idx in sorted(dated, key=lambda p: p.parent.parts[-3:], reverse=True):
        yyyy, mm, dd = idx.parent.parts[-3:]
        blocks.append(_url_block(
            f"{PAGE_URL}/{yyyy}/{mm}/{dd}", f"{yyyy}-{mm}-{dd}T12:00:00+05:30", "yearly", "0.5"))

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"\n'
        '        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">\n'
        + "".join(blocks)
        + "</urlset>\n"
    )
    NEWS_SITEMAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    NEWS_SITEMAP_PATH.write_text(xml)
def cleanup_old_dir() -> None:
    """Delete the retired /breaking-news folder. Idempotent — the workflow stages the
    removal with `git add -A`, so the first post-merge run drops it from the repo."""
    if OLD_DIR.exists():
        shutil.rmtree(OLD_DIR, ignore_errors=True)
PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="hi">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="robots" content="index, follow">
    <meta name="theme-color" content="#b71c1c">
    <!-- Page is regenerated on the server every ~20 min; refresh to pull the latest. -->
    <meta http-equiv="refresh" content="180">

    <title>{{TITLE}}</title>
    <meta name="description" content="जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें हिंदी में। दिन की प्रमुख खबर और लगातार लाइव अपडेट।">
    <meta name="keywords" content="जयपुर न्यूज़, ब्रेकिंग न्यूज़, जयपुर ब्रेकिंग न्यूज़, राजस्थान न्यूज़, जयपुर आज, हिंदी न्यूज़">
    <meta name="news_keywords" content="जयपुर, जयपुर न्यूज़, राजस्थान, ब्रेकिंग न्यूज़, जयपुर ब्रेकिंग न्यूज़, हिंदी न्यूज़">
    <meta name="author" content="जयपुर न्यूज़">

    <link rel="canonical" href="https://www.manzill.com/breaking">
    <link rel="icon" href="/breaking/favicon.svg" type="image/svg+xml">
    <link rel="apple-touch-icon" href="/breaking/favicon.svg">
    <link rel="alternate" type="application/rss+xml" title="जयपुर न्यूज़ — ब्रेकिंग" href="/breaking/rss.xml">

    <meta property="og:type" content="website">
    <meta property="og:site_name" content="जयपुर न्यूज़">
    <meta property="og:locale" content="hi_IN">
    <meta property="og:title" content="{{TITLE}}">
    <meta property="og:description" content="जयपुर की ताज़ा ब्रेकिंग खबरें हिंदी में — दिन की प्रमुख खबर और लाइव अपडेट।">
    <meta property="og:url" content="https://www.manzill.com/breaking">
    <meta property="og:image" content="https://news.manzill.com/og-image.png">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{{TITLE}}">
    <meta name="twitter:description" content="जयपुर की ताज़ा ब्रेकिंग खबरें हिंदी में — लाइव अपडेट।">
    <meta name="twitter:image" content="https://news.manzill.com/og-image.png">

    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+Devanagari:wght@400;600;700;800;900&display=swap">

    <style>
:root {
  --brand: #b71c1c;
  --brand-dark: #7f0000;
  /* Lighter tint of --brand, for the SETTLED timeline steps. The newest step keeps the full --brand
     plus its glow, so the chain now reads as one red family fading back in time instead of a red
     head on an amber tail. Only .tl-item::before uses this; --accent stays amber everywhere else. */
  --brand-soft: #e57373;
  --accent: #f5b400;
  --bg: #fafafa;
  --surface: #ffffff;
  --text: #1a1a1a;
  --muted: #6b6b6b;
  --border: #e5e5e5;
  --shadow: 0 1px 3px rgba(0,0,0,.06), 0 4px 12px rgba(0,0,0,.04);
  --radius: 12px;
  --maxw: 1100px;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f0f10;
    --surface: #18181b;
    --text: #f1f1f1;
    --muted: #a1a1aa;
    --border: #2a2a2e;
    --shadow: 0 1px 3px rgba(0,0,0,.4), 0 4px 12px rgba(0,0,0,.3);
  }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  font-family: 'Noto Sans Devanagari', system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
a { color: inherit; text-decoration: none; }
img { display: block; max-width: 100%; height: auto; }

header.site {
  background: var(--brand);
  color: #fff;
  border-bottom: 3px solid var(--accent);
  box-shadow: var(--shadow);
}
.bar {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: 12px 16px;
  display: flex;
  align-items: center;
  gap: 12px;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 800;
  font-size: 1.4rem;
}
.brand .logo {
  width: 34px; height: 34px;
  background: #fff;
  color: var(--brand);
  border-radius: 8px;
  display: grid;
  place-items: center;
  font-weight: 900;
  font-size: 1.15rem;
}
.date-strip {
  margin-left: auto;
  font-size: .82rem;
  opacity: .92;
  display: flex;
  gap: 10px;
  align-items: center;
}
.date-strip .archive-link {
  background: rgba(255,255,255,.15);
  border: 1px solid rgba(255,255,255,.28);
  color: #fff;
  padding: 6px 12px;
  border-radius: 999px;
}
.date-strip .archive-link:hover { background: rgba(255,255,255,.25); }
.refresh-btn {
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--brand);
  padding: 3px 10px;
  border-radius: 999px;
  font-size: .76rem;
  cursor: pointer;
  font-family: inherit;
}
.refresh-btn:hover { background: rgba(183,28,28,.08); border-color: var(--brand); }
.refresh-btn[aria-busy="true"] { opacity: .6; pointer-events: none; }
#status { align-items: center; }

.hero { margin: 8px 0 4px; }
.hero h1 { font-size: 1.5rem; margin: 0; font-weight: 800; }

main {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: 20px 16px 60px;
}

section.feed { margin-bottom: 36px; }
.section-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin: 8px 0 14px;
}
.section-head h2 {
  font-size: 1.25rem;
  margin: 0;
  padding-left: 12px;
  border-left: 4px solid var(--brand);
  font-weight: 800;
}
.section-head .count {
  color: var(--muted);
  font-size: .82rem;
}

.tabs {
  display: flex;
  gap: 6px;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: thin;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 6px;
  margin: 4px 0 22px;
  position: sticky;
  top: 8px;
  z-index: 10;
  box-shadow: var(--shadow);
}
.tabs::-webkit-scrollbar { height: 4px; }
.tab {
  flex: 0 0 auto;
  background: transparent;
  border: 0;
  color: var(--text);
  text-decoration: none;
  padding: 8px 14px;
  border-radius: 999px;
  font-family: inherit;
  font-size: .92rem;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background .15s ease, color .15s ease;
}
.tab:hover { background: rgba(183,28,28,.08); }
.tab[aria-selected="true"] {
  background: var(--brand);
  color: #fff;
}
.tab .badge {
  background: rgba(0,0,0,.08);
  font-size: .72rem;
  padding: 1px 7px;
  border-radius: 999px;
  font-weight: 700;
}
.tab[aria-selected="true"] .badge { background: rgba(255,255,255,.22); }
.tab--cta { color: var(--brand); font-weight: 700; }
.tab--cta:hover { background: rgba(183,28,28,.12); }
.tab-ext { font-size: .78em; opacity: .85; }
@media (prefers-color-scheme: dark) {
  .tab:hover { background: rgba(255,255,255,.06); }
  .tab .badge { background: rgba(255,255,255,.10); }
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 18px;
}
.grid-text {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 12px;
}
.card-text {
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 4px solid var(--brand);
  border-radius: 10px;
  padding: 14px 16px;
  box-shadow: var(--shadow);
  transition: transform .15s ease, box-shadow .15s ease;
}
.card-text:hover { transform: translateY(-1px); box-shadow: 0 6px 18px rgba(0,0,0,.10); }
.card-text a { display: block; }
.card-text h3 {
  font-size: 1rem;
  margin: 0 0 6px;
  line-height: 1.45;
  font-weight: 700;
}
.card-text .desc {
  font-size: .88rem;
  color: var(--muted);
  margin: 0 0 8px;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.card-text .info {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: .76rem;
  color: var(--muted);
  flex-wrap: wrap;
}
.card-text .info .src { font-weight: 700; color: var(--brand); }
.card-text .info .dot { width: 3px; height: 3px; background: currentColor; border-radius: 50%; opacity: .5; }

.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  transition: transform .15s ease, box-shadow .15s ease;
}
.card:hover { transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0,0,0,.10); }
.card .thumb {
  aspect-ratio: 16/9;
  background: linear-gradient(135deg, #2a2a2a, #555);
  overflow: hidden;
}
.card .thumb img {
  width: 100%; height: 100%;
  object-fit: cover;
}
.card .body {
  padding: 14px 16px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex: 1;
}
.card h3 {
  font-size: 1.04rem;
  margin: 0;
  line-height: 1.4;
  font-weight: 700;
}
.card .desc {
  font-size: .9rem;
  color: var(--muted);
  margin: 0;
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.card .info {
  margin-top: auto;
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: .78rem;
  color: var(--muted);
  flex-wrap: wrap;
}
.card .info .src { font-weight: 700; color: var(--brand); }
.card .info .dot { width: 3px; height: 3px; background: currentColor; border-radius: 50%; opacity: .5; }

.skeleton .card {
  background: var(--surface);
  pointer-events: none;
}
.skeleton .thumb {
  background: linear-gradient(90deg, var(--border) 25%, rgba(0,0,0,.04) 50%, var(--border) 75%);
  background-size: 200% 100%;
  animation: shimmer 1.2s infinite;
}
.skeleton .body > * {
  background: var(--border);
  border-radius: 4px;
  height: 12px;
  animation: shimmer 1.2s infinite;
  background-size: 200% 100%;
}
.skeleton .body h3 { height: 18px; width: 90%; }
.skeleton .body .desc { height: 12px; width: 75%; }
@keyframes shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

.empty-note {
  padding: 16px;
  background: var(--surface);
  border: 1px dashed var(--border);
  border-radius: var(--radius);
  color: var(--muted);
  font-size: .9rem;
  grid-column: 1/-1;
}

.editorial-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 4px solid var(--accent);
  border-radius: var(--radius);
  padding: 18px 20px;
  margin-bottom: 18px;
  box-shadow: var(--shadow);
}
.editorial-card h2 {
  margin: 0 0 10px;
  font-size: 1.1rem;
  font-weight: 800;
  color: var(--brand);
}
.editorial-card p {
  margin: 0 0 12px;
  font-size: .95rem;
  line-height: 1.7;
}
.editorial-card .byline {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  font-size: .85rem;
  color: var(--muted);
}
.editorial-card .byline strong { color: var(--text); }

.error-box {
  padding: 24px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  text-align: center;
  color: var(--muted);
}
.error-box button {
  margin-top: 12px;
  background: var(--brand);
  color: #fff;
  border: 0;
  padding: 8px 18px;
  border-radius: 999px;
  cursor: pointer;
  font-family: inherit;
}

.fade-in { animation: fade .35s ease-out both; }
@keyframes fade {
  from { opacity: 0; transform: translateY(6px); }
  to   { opacity: 1; transform: translateY(0); }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation: none !important; transition: none !important; }
  /* animations are off here, so make sure the reveal-animated timeline stays visible */
  .tl-item { opacity: 1 !important; transform: none !important; }
}

/* --- breaking page additions: live badge, editorial byline, timeline, footer --- */
@keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .3; } }
.date-strip .live-pill {
  display: inline-flex; align-items: center; gap: 6px;
  background: rgba(255,255,255,.16); border: 1px solid rgba(255,255,255,.30);
  padding: 5px 11px; border-radius: 999px; font-weight: 800;
  letter-spacing: .05em; font-size: .72rem;
}
.date-strip .live-pill .dot {
  width: 7px; height: 7px; border-radius: 50%; background: var(--accent);
  animation: pulse 1.4s infinite;
}
/* Meta strip under the red header: अंतिम अपडेट · रिफ्रेश · brand link, above the headline. */
.livebar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 6px 0 8px; }
.livebar .brand-link { margin-left: auto; color: var(--brand); font-weight: 800; font-size: .9rem; }
.updated { font-size: .82rem; color: var(--muted); }
/* "अंतिम जाँच" — shown only when the bot checked more recently than the story last changed, so a
   quiet news hour reads as "checked, nothing new" instead of a frozen page. Secondary to अंतिम अपडेट. */
.checked { font-size: .74rem; color: var(--muted); opacity: .75; }
.checked::before { content: "·"; margin-right: 6px; opacity: .6; }
.editorial-card.fade-in { margin-bottom: 26px; }
ul.timeline { list-style: none; margin: 0; padding: 0; max-width: 760px; }
.tl-item {
  position: relative; padding: 0 0 18px 22px; border-left: 2px solid var(--border);
  /* scroll-triggered reveal: hidden until the item enters the viewport, then a fade-in-up (the
     observer <script> adds .in). --i gives a tiny per-item stagger. */
  opacity: 0; transform: translateY(10px);
  transition: opacity .5s ease, transform .5s ease; transition-delay: calc(var(--i, 0) * 0.05s);
}
.tl-item.in { opacity: 1; transform: none; }
.tl-item:last-child { padding-bottom: 0; }
.tl-item::before {
  content: ""; position: absolute; left: -7px; top: 3px;
  width: 12px; height: 12px; border-radius: 50%;
  background: var(--brand-soft); border: 2px solid var(--surface);
}
/* newest development (TOP of the chain, since the list is newest-first) = the "live/developing"
   step — glowing pulse */
.tl-item:first-child::before {
  background: var(--brand); animation: tl-glow 1.3s ease-in-out infinite;
}
@keyframes tl-glow {
  0%, 100% { box-shadow: 0 0 0 0 rgba(183,28,28,.55), 0 0 4px var(--brand); }
  50%      { box-shadow: 0 0 0 5px rgba(183,28,28,0), 0 0 16px var(--brand); }
}
.tl-item time { display: block; font-size: .74rem; font-weight: 800; color: var(--brand); letter-spacing: .03em; }
/* multi-sentence, sourced developments — give them room to read as short paragraphs */
.tl-item p { margin: 4px 0 0; line-height: 1.7; }
.tl-item .tl-src {
  display: inline-block; margin-top: 5px; font-size: .72rem; font-weight: 700;
  color: var(--muted); letter-spacing: .02em;
}
.tl-item .tl-src::before { content: "— "; opacity: .7; }
.note { font-size: .8rem; color: var(--muted); margin-top: 14px; }
footer { max-width: var(--maxw); margin: 0 auto; padding: 0 16px 48px; font-size: .82rem; color: var(--muted); }
footer a { color: var(--brand); font-weight: 600; }
@media (max-width: 560px) {
  .date-strip > span:not(.live-pill) { display: none; }
}

/* Red LIVE breaking banner — this is the page header (full-width, scrolls with the page) */
.breaking-banner {
  background: linear-gradient(90deg, #e0112b, #b71c1c);
  color: #fff; box-shadow: var(--shadow);
  border-bottom: 3px solid var(--accent);
}
.breaking-banner .bn-inner {
  max-width: var(--maxw); margin: 0 auto; padding: 12px 16px;
  display: flex; align-items: center; gap: 10px 12px; flex-wrap: wrap;
  font-weight: 800; letter-spacing: .03em;
}
.breaking-banner .live-chip {
  display: inline-flex; align-items: center; gap: 7px;
  background: #fff; color: #b71c1c; padding: 4px 10px; border-radius: 5px;
  font-size: .72rem; font-weight: 900; text-transform: uppercase;
  animation: blink 1s steps(1) infinite; flex: 0 0 auto;
}
.breaking-banner .live-chip .ping {
  width: 8px; height: 8px; border-radius: 50%; background: #b71c1c;
  animation: pulse 1.2s infinite;
}
.breaking-banner .bn-label {
  font-size: .98rem; text-transform: uppercase; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap;
}
@keyframes blink { 50% { opacity: .4; } }

/* Key facts list */
ul.facts { margin: 0; padding-left: 20px; max-width: 760px; }
ul.facts li { margin: 0 0 8px; line-height: 1.6; }

/* Police accountability — accent-bordered card, only shown when sourced */
.accountability {
  background: var(--surface); border: 1px solid var(--border);
  border-left: 5px solid var(--brand); border-radius: var(--radius);
  padding: 16px 20px; margin-bottom: 32px; box-shadow: var(--shadow);
}
.accountability h2 { margin: 0 0 8px; font-size: 1.1rem; font-weight: 800; color: var(--brand); }
.accountability p { margin: 0 0 10px; line-height: 1.7; }
.accountability p:last-child { margin-bottom: 0; }
.whatnext { max-width: 760px; line-height: 1.7; }
</style>

    <script type="application/ld+json">
{{LDJSON}}
    </script>
</head>
<body>
    <header class="breaking-banner">
      <div class="bn-inner">
        <span class="live-chip"><span class="ping"></span>लाइव</span>
        <span class="bn-label">लाइव ब्रेकिंग न्यूज़</span>
      </div>
    </header>

    <main>
      <div class="livebar">
        <span class="updated">अंतिम अपडेट {{UPDATED_IST}}</span>
        {{CHECKED_IST}}
        <button class="refresh-btn" type="button" onclick="location.reload()" aria-label="रिफ्रेश">&#8635; रिफ्रेश</button>
        <a class="brand-link" href="https://news.manzill.com">जयपुर न्यूज़</a>
      </div>

      <section class="hero">
        <h1>{{HEADLINE}}</h1>
      </section>

      <div class="editorial-card fade-in">
        <h2>पूरी खबर</h2>
        {{ANALYSIS}}
        <div class="byline">सार्वजनिक जयपुर न्यूज़ फ़ीड से संकलित &middot; समय भारतीय मानक समयानुसार।</div>
      </div>

      <section class="feed">
        <div class="section-head">
          <h2>{{TIMELINE_HEADING}}</h2>
          <span class="count">{{UPDATE_COUNT}}</span>
        </div>
        <ul class="timeline">
          {{TIMELINE}}
        </ul>
        <p class="note">{{TIMELINE_NOTE}} खबर के विकसित होते ही यह पेज अपने-आप रिफ्रेश होता रहता है।</p>
      </section>

      {{KEY_FACTS}}

      {{POLICE}}

      {{WHAT_NEXT}}

      <section class="feed">
        <div class="section-head">
          <h2>स्रोत</h2>
        </div>
        <div class="grid-text">
          {{SOURCES}}
        </div>
      </section>

      {{OTHER_STORIES}}
    </main>

    <footer>
      <p>जयपुर की ब्रेकिंग खबरें सार्वजनिक न्यूज़ फ़ीड से संकलित। रिपोर्टें प्रारंभिक हो सकती हैं &mdash; महत्वपूर्ण जानकारी की पुष्टि आधिकारिक स्रोतों से करें।</p>
      <p><a href="/breaking/rss.xml">आरएसएस फ़ीड</a> &middot; <a href="https://news.manzill.com">जयपुर न्यूज़ हिंदी में</a></p>
      <p>&copy; 2026 जयपुर न्यूज़</p>
    </footer>
    <script>
      // Scroll-triggered timeline reveal: each .tl-item animates in as it enters the viewport.
      // Graceful fallback (no IntersectionObserver, or reduced motion) → reveal everything at once.
      (function () {
        var items = document.querySelectorAll('.tl-item');
        var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!('IntersectionObserver' in window) || reduce) {
          for (var i = 0; i < items.length; i++) items[i].classList.add('in');
          return;
        }
        var io = new IntersectionObserver(function (entries) {
          entries.forEach(function (e) {
            if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); }
          });
        }, { threshold: 0.15, rootMargin: '0px 0px -8% 0px' });
        items.forEach(function (el) { io.observe(el); });
      })();
    </script>
</body>
</html>
"""
