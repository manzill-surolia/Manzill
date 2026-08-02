#!/usr/bin/env python3
"""Generate www.manzill.com/breaking — a live, AI-authored, single-story breaking-news page
for JAIPUR: the city's top story right now, one at a time. NO topic gate — crime, civic, courts,
administration and politics all compete on the same three tests: local, happening now, most covered.
Among those, WATCHDOG news leads (corruption, state excess, official failure, oversight acting on the
state), because coverage breadth answers "what is talked about most", not "what matters most".

Pipeline: fetch Google News RSS (Jaipur queries) -> drop digest/roundup items -> cluster, merge the
clusters that describe the SAME event (merge_events), keep Jaipur stories -> pick a single fresh
lead = the story the MOST media outlets are covering (source count governs) -> search the web for
RELATED coverage of that one story and fold it in (enrich_lead) -> archive every story's multi-day
arc (rolling 30 days) -> ask Groq (OpenAI-compatible) for a Hindi write-up with a rich, timestamped,
sourced timeline, led by whichever source challenges the government/system if one does -> render
breaking/index.html (+ RSS + news sitemap) and persist
breaking/data/{state,archive}.json. On a day with no fresh story the last page is kept.

Runs from GitHub Actions on a ~20 min cron. No server, no secrets in the page:
the Groq key is read from the GROQ_API_KEY environment variable only.

Usage:
    python breaking/build_breaking_news.py            # full run (needs GROQ_API_KEY)
    python breaking/build_breaking_news.py --no-ai    # render from feeds only

Layout: this file is the ENTRY POINT and the pipeline itself — build(), the manual pin, web
enrichment and the one-off archive heal. Everything it calls lives in `newsgen/`, in one-way layers:

    config -> util -> hindi -> feeds -> clustering -> archive -> selection -> groq -> render

and is re-exported below, so callers (the workflows, check_page.py, check_tpm.py, snapshot.py and
both test modules) still only need to know about this file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time              # noqa: F401  (tests patch time.sleep/monotonic through this module)
import urllib.error      # noqa: F401  (tests patch urllib.request.urlopen through this module)
import urllib.request    # noqa: F401
from datetime import datetime, timedelta, timezone   # noqa: F401
from pathlib import Path

# `breaking/` is deliberately never on sys.path: this file, page_contract.py, check_page.py and both
# test modules are all loaded with spec_from_file_location from whatever cwd CI happens to run in, so
# a plain `import newsgen` would fail depending on where python was invoked. Deriving the directory
# from __file__ — never from cwd — makes the package importable from all of them. Same reasoning
# render._contract() already uses to reach page_contract.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# The layers, lowest first. Note what re-export does and does NOT do: `from newsgen.x import y` binds
# y in THIS module only, so rebinding build_breaking_news.OUT_HTML would not be seen by render(),
# which reads its own module global. Reading through these names is fine; a test that PATCHES one must
# target the module that owns it (newsgen.render.OUT_HTML, newsgen.groq.classify_model).
from newsgen.config import (  # noqa: F401
    ARCHIVAL_QUERIES,
    ARCHIVE_DAYS,
    ARCHIVE_KW_CAP,
    ARCHIVE_LINK_POINTS,
    ARCHIVE_MATCH_MIN,
    ARCHIVE_MAX_POINTS,
    ARCHIVE_MAX_STORIES,
    ARCHIVE_ONEOFF_DAYS,
    ARCHIVE_PATH,
    ARC_SPAN_DAYS,
    BEAT_CATEGORIES,
    BRAND_SUFFIX,
    CEREMONIAL_KEYWORDS,
    CLASSIFY_KEY_ENVS,
    CLASSIFY_MAX_TOKENS,
    CLASSIFY_MODEL_PREFERENCE,
    CLASSIFY_SAMPLE_HEADLINE,
    CLASSIFY_SAMPLE_HEADLINE_HI,
    ENRICH_MAX,
    ENRICH_MAX_AGE_DAYS,
    EVENT_MIN_SHARED,
    FEED_QUERIES,
    FRESH_LEAD_HOURS,
    GENERIC_TERMS,
    GNEWS,
    GNEWS_HI,
    GROQ_BASE,
    GROQ_DETAIL_MAX_TOKENS,
    GROQ_MAX_TOKENS,
    GROQ_PASS_GAP_SECONDS,
    GROQ_TPM_LIMIT,
    GROQ_UA,
    GROUP_INPUT_MAX,
    HINDI_ARCHIVAL_QUERIES,
    HINDI_QUERIES,
    JAIPUR_TERMS,
    LEAD_COOLDOWN_HOURS,
    LEAD_DOMINANT_COOLDOWN_HOURS,
    LEAD_DOMINANT_RATIO,
    LEAD_MAX_HOURS,
    LOCAL_HINDI_BONUS,
    LOCAL_HINDI_OUTLETS,
    MAX_STALE_HOURS,
    MIN_TIMELINE_STEPS,
    MODEL_PREFERENCE,
    NEWS_PUBLICATION_NAME,
    NEWS_SITE,
    NEWS_SITEMAP_PATH,
    OLD_DIR,
    OUT_HTML,
    OVERRIDE_PATH,
    PAGE_URL,
    PR_KEYWORDS,
    RENDER_VERSION,
    ROOT,
    ROUNDUP_MARKERS,
    RSS_PATH,
    SERIOUS_WORDS,
    SITE,
    SOURCE_WEIGHT,
    STATE_PATH,
    STOPWORDS,
    TIMELINE_MAX,
    TPM_BUDGET,
    USER_AGENT,
    WATCHDOG_AI_OVERRIDE_OUTLETS,
    WATCHDOG_KEYWORDS,
    WATCHDOG_OVERRIDE_RATIO,
    _ROUNDUP_LEADIN,
)
from newsgen.util import (  # noqa: F401
    _days_ago,
    _hours_since,
    _iso_or,
    _messages_tokens,
    _xml_esc,
    esc,
    estimate_tokens,
    http_get,
    jaccard,
    keywords,
    normalize,
    now_utc,
    to_ist,
)
from newsgen.hindi import (  # noqa: F401
    HINDI_MONTHS,
    HINDI_SOURCE,
    ORG_HI,
    TERM_HI,
    _DEVANAGARI_RE,
    _EDGE_JUNK_LEAD,
    _EDGE_JUNK_TAIL,
    _HINDI_SOURCE_SQUASHED,
    _LATIN_RE,
    _ORG_RE,
    _OUTLET_TLD_RE,
    _PARA_LABEL_RE,
    _PAREN_RE,
    _PROVENANCE_TAGS,
    _TERM_RE,
    _ai_str,
    _ai_str_list,
    _hindi_clock,
    _hindi_datetime,
    _hindi_point_label,
    _squash_outlet,
    _src_time,
    hindi_source,
    to_hindi,
)
from newsgen.feeds import (  # noqa: F401
    clean_summary,
    fetch_feed,
    gather_items,
    is_roundup,
    parse_pubdate,
)
from newsgen.clustering import (  # noqa: F401
    _WATCHDOG_PHRASES,
    _WATCHDOG_TOKENS,
    _cluster_text,
    _finalize_cluster,
    _fold_clusters,
    _headline_sets,
    _headlines_link,
    _is_devanagari_title,
    _is_local_hindi,
    cluster_id,
    cluster_items,
    cluster_sources,
    distinctive,
    filter_local,
    is_ceremonial,
    is_jaipur,
    is_press_release,
    is_watchdog,
    merge_by_groups,
    merge_events,
    same_event,
    title_keywords,
)
from newsgen.archive import (  # noqa: F401
    _arc_sample,
    _cluster_points,
    _event_groups,
    _item_to_point,
    _link_groups,
    _points_keywords,
    _rank_keywords,
    _recent_headline_sets,
    arc_sources,
    dedupe_stories,
    ingest_cluster,
    is_same_event_point,
    load_archive,
    load_state,
    match_story,
    matching_stories,
    prune_archive,
    save_archive,
    save_state,
    split_drifted_stories,
)
from newsgen.selection import (  # noqa: F401
    apply_lead,
    event_block_reason,
    group_input,
    lead_block_reason,
    lead_candidates,
    lead_dominates,
    lead_signals,
    mark_lead,
    order_secondary,
    prefer_watchdog,
    rotate_lead,
)
from newsgen.groq import (  # noqa: F401
    _classify_messages,
    _groq_call,
    _groq_detail_messages,
    _groq_messages,
    _parse_groups,
    _wait_for_fresh_window,
    classify_key,
    classify_model,
    groq_analyze,
    groq_detail,
    groq_editor,
    groq_pick_model,
    is_reasoning_model,
)
from newsgen.render import (  # noqa: F401
    PAGE_TEMPLATE,
    _CONTRACT,
    _assert_valid_body,
    _contract,
    _holding_lead,
    _lead_from_ai,
    _news_block,
    _rss_item,
    _source_card,
    _src_meta,
    _url_block,
    attach_dev_times,
    cleanup_old_dir,
    ensure_timeline_depth,
    render,
    render_news_sitemap,
    render_rss,
)


# --------------------------------------------------------------------------- #
# Manual override — force a chosen story to lead
# --------------------------------------------------------------------------- #
def load_override() -> dict:
    """A manual pin that forces a chosen story to lead — by keywords (`query`) or an explicit
    `url`+`headline`. Read from breaking/data/override.json, with the FORCE_QUERY/FORCE_URL/
    FORCE_HEADLINE env vars (workflow inputs) taking precedence. Returns {} when absent,
    empty, past its optional `expires`, or not actionable."""
    ov: dict = {}
    if OVERRIDE_PATH.exists():
        try:
            ov = json.loads(OVERRIDE_PATH.read_text() or "{}") or {}
        except Exception as exc:
            print(f"  ! override.json unreadable, ignoring: {exc}", file=sys.stderr)
            ov = {}

    env_query = os.environ.get("FORCE_QUERY", "").strip()
    env_url = os.environ.get("FORCE_URL", "").strip()
    env_headline = os.environ.get("FORCE_HEADLINE", "").strip()
    if env_query:
        ov = {**ov, "query": env_query}
    if env_url:
        ov = {**ov, "url": env_url}
    if env_headline:
        ov = {**ov, "headline": env_headline}
    if not ov:
        return {}

    expires = ov.get("expires")
    if expires:
        try:
            if now_utc() >= datetime.fromisoformat(str(expires).replace("Z", "+00:00")):
                print("  override present but expired; ignoring.")
                return {}
        except Exception:
            pass  # unparseable expiry -> treat the pin as still active

    if ov.get("query") or (ov.get("url") and ov.get("headline")):
        return ov
    print("  override present but not actionable (needs `query` or `url`+`headline`); ignoring.",
          file=sys.stderr)
    return {}
def _merge_items(items: list[dict], extra: list[dict]) -> list[dict]:
    """Fold an extra targeted feed into the main item list, deduping by title (newest wins)."""
    seen = {normalize(i["title"])[:80]: i for i in items if normalize(i["title"])[:80]}
    for it in extra:
        key = normalize(it["title"])[:80]
        if not key:
            continue
        prev = seen.get(key)
        if prev is None or it["published"] > prev["published"]:
            seen[key] = it
    merged = list(seen.values())
    merged.sort(key=lambda x: x["published"], reverse=True)
    return merged
def _build_cluster(items: list[dict]) -> dict:
    """Assemble a cluster dict (same shape cluster_items produces) from a list of items."""
    kw: set[str] = set()
    for it in items:
        kw |= keywords(it["title"] + " " + it.get("summary", ""))
    cl = {"items": items, "keywords": kw, "headline": items[0]["title"]}
    cl["sources"] = len({
        ((i.get("source") or "").strip().lower() or i.get("link", ""))
        for i in items
    })
    cl["ceremonial"] = is_ceremonial(cl)
    cl["fresh"] = True  # a manual pin is always eligible to lead
    cl["score"] = 1e6  # pinned to the front regardless of the usual newsworthiness score
    return cl
def _lead_query_terms(cluster: dict, max_terms: int = 5) -> list[str]:
    """The most distinctive keywords for a related-coverage web search. Uses the first non-digest
    article title in the cluster (falling back to the headline) so the search terms describe ONE
    story, not a muddled digest's many topics.

    DISTINCTIVE terms come first — a search for the lead's rarest words ("nicu newborn") returns that
    story's coverage, while its commonest ones ("strangled arrested") return every similar crime in
    the city. Length breaks ties among equally distinctive tokens, which is the whole of what this
    used to sort on. Generic terms are kept as a tail rather than dropped, so a story whose every word
    is common still yields a query."""
    rep = next((it["title"] for it in cluster.get("items", []) if not is_roundup(it)),
               cluster.get("headline", ""))
    toks = sorted(keywords(rep),
                  key=lambda t: (t not in GENERIC_TERMS, len(t), t), reverse=True)
    return toks[:max_terms]
def enrich_lead(cluster: dict, items: list[dict]) -> dict:
    """Search Google News for related coverage of the CHOSEN lead story and fold matching items into
    the cluster, so the timeline gains more granular, timestamped points from many outlets. This is
    the 'go search the same news on the web and find related feeds' step. Only items that (a) are
    Jaipur-local, (b) are not digests, and (c) are the SAME EVENT as the lead by the same test
    merge_events uses are kept — so the page stays a single story. Returns the (possibly) enriched
    cluster; on a feed error or no matches, returns it unchanged with its headline/flags intact."""
    terms = _lead_query_terms(cluster)
    if len(terms) < 2:
        return cluster
    core = " ".join(terms)
    lead_heads = _headline_sets(i["title"] for i in cluster["items"])
    subject = terms[0]  # the single most distinctive token (a name / place / topic)
    # A Jaipur anchor keeps the related search local; the windows widen the arc from a fresh sighting
    # to the weeks of prior coverage, so the timeline gains earlier, sourced points on the same story.
    queries = [
        f"Jaipur {core} when:2d",   # today's developments so the timeline advances
        f"Jaipur {core} when:7d",
        f"{core} when:14d",
        f"Jaipur {subject} when:14d",
    ]

    seen = {normalize(i["title"])[:80] for i in cluster["items"]}
    extra: list[dict] = []
    for q in queries:
        for it in fetch_feed(q):
            if len(extra) >= ENRICH_MAX:
                break
            key = normalize(it["title"])[:80]
            if not key or key in seen or is_roundup(it):
                continue
            if not is_jaipur({"items": [it]}):
                continue
            # Same story by the publishing threshold — the identical bar merge_events applies, so a
            # fetched article can never enter the lead on evidence too thin to have merged it.
            if not _headlines_link(lead_heads, _headline_sets([it["title"]]), EVENT_MIN_SHARED):
                continue
            # Age bound: never fold a stale namesake into a "breaking" lead. The roof-collapse bug
            # folded a month-old ANI piece via a when:30d window; a same-event article weeks old is
            # history, not a fresh development. (No age check existed here before.)
            if (now_utc() - it["published"]) > timedelta(days=ENRICH_MAX_AGE_DAYS):
                continue
            extra.append(it)
            seen.add(key)

    if not extra:
        return cluster
    enriched = dict(cluster)
    enriched["items"] = _merge_items(cluster["items"], extra)
    enriched["keywords"] = set(cluster["keywords"])
    for it in extra:
        enriched["keywords"] |= keywords(it["title"] + " " + it.get("summary", ""))
    print(f"  enrich: folded +{len(extra)} related item(s) into the lead "
          f"(search terms: {core!r})")
    return enriched
def _force_lead(clusters: list[dict], items: list[dict], ov: dict) -> list[dict]:
    """Return clusters reordered so the pinned story leads. `query` promotes the best-matching
    cluster (pulling an extra targeted feed so it still gets real multi-source coverage);
    `url`+`headline` injects a synthetic one-item cluster."""

    query = (ov.get("query") or "").strip()
    if query:
        # Pull FRESH targeted coverage of the pinned subject. Was windowless, which surfaced old
        # canonical articles for the phrase and froze/regressed the pin; when:2d matches the
        # FEED_QUERIES cadence so the pin's cluster pool is today's coverage.
        merged = _merge_items(items, fetch_feed(f"{query} when:2d"))
        clusters = cluster_items(merged)
        qkw = keywords(query)
        qnorm = normalize(query)

        def _match(cl: dict) -> float:
            sim = jaccard(qkw, cl["keywords"])
            if qnorm and qnorm in normalize(cl["headline"]):
                sim += 0.5  # nudge an exact phrase match ahead of a loose keyword overlap
            return sim

        # Lead with the strongest SUBSTANTIAL cluster about the subject. Rank on-subject clusters by
        # the coverage score (how many outlets cover it, recency breaking ties), NOT raw keyword
        # overlap — jaccard favours thin single-article clusters that Groq can't write up (empty
        # page). A manual pin bypasses the political gate (operator escape hatch). Prefer fresh;
        # fall back to the best on-subject cluster overall if none are fresh (hard pin still shows it).
        on_subject = [cl for cl in clusters if _match(cl) > 0]
        pool = [cl for cl in on_subject if cl.get("fresh", True)] or on_subject
        if pool:
            top = max(pool, key=lambda cl: cl["score"])
            clusters = [top] + [cl for cl in clusters if cl is not top]
            print(f"  override: pinned lead by query {query!r} "
                  f"(match={_match(top):.2f}, score={top['score']:.1f}, sources={len(top['items'])})")
        else:
            print(f"  override: no cluster matched query {query!r}; using auto rank")
        return clusters

    url = (ov.get("url") or "").strip()
    headline = (ov.get("headline") or "").strip()
    if url and headline:
        item = {
            "title": headline,
            "link": url,
            "source": (ov.get("source") or "").strip(),
            "published": now_utc(),
            "summary": (ov.get("summary") or "").strip(),
        }
        forced = _build_cluster([item])
        # Drop any existing cluster that is really the same story, then lead with the pin.
        clusters = [c for c in clusters if jaccard(forced["keywords"], c["keywords"]) < 0.6]
        clusters.insert(0, forced)
        print(f"  override: pinned manual lead {headline!r}")
        return clusters

    return clusters
def _group_of(clusters: list[dict], cands: list[dict],
              groups_idx: list[list[int]]) -> dict[int, int]:
    """Map each cluster's index in `clusters` to its LLM event-group label, for the candidates the
    editor grouped. Returns {} when there is no grouping (the no-AI path), so build() falls back to
    merge_events. `groups_idx` partitions positions in `cands`; translate those to positions in the
    full `clusters` list by object identity (cands are drawn from clusters)."""
    if not groups_idx:
        return {}
    pos = {id(c): i for i, c in enumerate(clusters)}
    out: dict[int, int] = {}
    for label, group in enumerate(groups_idx):
        for ci in group:
            if 0 <= ci < len(cands):
                i = pos.get(id(cands[ci]))
                if i is not None:
                    out[i] = label
    return out
def _find_merged(clusters: list[dict], picked: dict) -> dict | None:
    """The merged cluster that carries `picked` after the fold — `picked` itself if it hosted its
    event, else the host that absorbed its items (matched by a shared item link)."""
    for c in clusters:
        if c is picked:
            return c
    links = {it.get("link") for it in picked.get("items", [])}
    for c in clusters:
        if links & {it.get("link") for it in c.get("items", [])}:
            return c
    return None
def heal_archive(archive: dict, api_key: str) -> int:
    """One-off: re-derive per-event tags for every archived point with the pass-1 grouping model, then
    split the rows that turn out to hold more than one event. This is what dismantles rows welded by
    the old token-overlap rule — e.g. the 20-point attractor ddcee664da29, four unrelated events under
    one id — which predate per-point tagging and cannot be split by the (same) broken token test.

    Each row's point headlines are grouped; every point gets a transient `{row_id}:{group}` tag, and
    split_drifted_stories() then partitions the row by those tags. Afterwards every point is normalised
    to its (possibly new) row id, restoring the tag = row-id invariant that ingest maintains from then
    on. A row the model can't group (call failed) is left for split's headline-linkage fallback.
    Returns the number of rows split."""
    for story in archive.get("stories", []):
        pts = story.get("points", [])
        if len(pts) < 2:
            continue
        cands = [{"headline": p.get("text_en", "")} for p in pts]
        _idx, groups_idx, _beat = groq_editor(api_key, cands)
        if not groups_idx:
            print(f"  heal: row {story.get('id', '')[:12]} — no grouping, left to the fallback split")
            continue
        for label, group in enumerate(groups_idx):
            tag = f"{story.get('id', '')}:{label}"
            for i in group:
                if 0 <= i < len(pts):
                    pts[i]["event"] = tag
        if len(groups_idx) > 1:
            print(f"  heal: row {story.get('id', '')[:12]} — {len(pts)} points in "
                  f"{len(groups_idx)} events")
    healed = split_drifted_stories(archive)
    # Post-split every row is a single event; normalise every point's tag to its row id so future
    # ingest stays consistent (the `{row_id}:{group}` tags were only a scaffold for the split).
    for story in archive.get("stories", []):
        rid = story.get("id", "")
        for p in story.get("points", []):
            p["event"] = rid
    return healed
def build() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-ai", action="store_true", help="skip Groq, render from feeds only")
    parser.add_argument("--heal-archive", action="store_true",
                        help="one-off: LLM-group each archive row's points, tag them, split drifted "
                             "rows, and rewrite data/archive.json (needs a classifier key). Then exit.")
    args = parser.parse_args()

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    use_ai = bool(api_key) and not args.no_ai
    ai_watchdog_key = classify_key() if use_ai else ""
    if args.no_ai:
        print("Running in --no-ai mode (feeds only).")
    elif not api_key:
        print("GROQ_API_KEY not set — running in feeds-only fallback mode.")
    elif not ai_watchdog_key:
        print(f"No classifier key ({'/'.join(CLASSIFY_KEY_ENVS)}) — the watchdog beat falls back to "
              "WATCHDOG_KEYWORDS, which misses accountability phrased as consequence.")

    # ONE-OFF MAINTENANCE: re-tag and split archive rows welded by the old token-overlap rule, then
    # exit. Fetches no feeds and writes no page — it only rewrites data/archive.json. Needs a
    # classifier key (the grouping model). Run once after this change ships; ingest keeps rows coherent
    # thereafter, so it never runs on the cron.
    if args.heal_archive:
        heal_key = classify_key()
        if not heal_key:
            print(f"--heal-archive needs a classifier key ({'/'.join(CLASSIFY_KEY_ENVS)} or "
                  "GROQ_API_KEY); nothing changed.")
            return
        archive = load_archive()
        dedupe_stories(archive)
        n = heal_archive(archive, heal_key)
        prune_archive(archive, now_utc())
        save_archive(archive)
        print(f"Healed archive: split {n} drifted row(s); rewrote {ARCHIVE_PATH}.")
        return

    # The page moved to /breaking; delete the retired /breaking-news folder.
    cleanup_old_dir()

    print("Fetching feeds...")
    items = gather_items()
    print(f"  {len(items)} unique items")
    now = now_utc()
    ist_day = to_ist(now).strftime("%Y-%m-%d")

    state = load_state()
    if state.get("ist_day") != ist_day:
        state = {"ist_day": ist_day, "lead": None, "other_stories": [], "last_feed_hash": None}

    if not items:
        # ZERO items is the FEED BEING DOWN, not a quiet news day. Every healthy run pulls hundreds
        # across the 17 queries (418 on 2 Aug 10:05); a Jaipur day with literally nothing has never
        # happened. On 2 Aug 10:42 Google News answered 503 to all 17 and this branch printed
        # "keeping existing page (no commit)" and returned ZERO — so the job went green, the
        # `Report a frozen page` step (which is gated on failure()) never ran, and /breaking served a
        # 6-July story behind a passing tick for hours.
        #
        # So fail the run instead. Nothing new is needed to raise the alarm: breaking-news.yml already
        # opens/comments a GitHub issue on failure, and the page itself is untouched either way —
        # gating BEFORE the commit step is what keeps the last good page live.
        if not OUT_HTML.exists():
            render(state, now)
            save_state({**state, "last_updated": now.isoformat(),
                        "render_version": RENDER_VERSION})
            print("No feed items; wrote initial placeholder.")
            return
        print("No feed items at all — the feeds are unreachable, not quiet. "
              "Keeping the last good page and FAILING the run so the freeze is visible.",
              file=sys.stderr)
        sys.exit(1)

    # Loaded before ANY same-story test runs: the archive both remembers which story has been leading
    # and for how long (state is wiped at IST midnight, so tenure can't live there) and supplies the
    # background word frequencies that tell a story's own vocabulary from the city's common one.
    archive = load_archive()
    # Merge any id-collided entries ONCE, up front. This must happen before ingest_cluster/mark_lead
    # run: merging discards the losing story dict, so doing it later could throw away the very record
    # the lead's tenure stamps and headline were just written to.
    dedupe_stories(archive)
    # ...then split any row that has drifted into holding several events. Order matters: dedupe MERGES
    # id-collided rows and this SPLITS incoherent ones, so splitting second means a row merged a moment
    # ago is also checked for coherence.
    split_drifted_stories(archive)

    clusters = cluster_items(items)
    clusters = filter_local(clusters)  # Jaipur only — drop out-of-area stories
    print(f"  {len(clusters)} Jaipur cluster(s) after locality gate")

    # A manual pin (override.json / FORCE_* inputs) can force a chosen story to lead.
    override = load_override()

    # PASS 1 — THE EDITOR, now BEFORE the merge. It sees the RAW candidate clusters (merging first
    # collapses each event's fragments into one representative headline, so the model could no longer
    # separate the pieces) and returns TWO things in one call: an event PARTITION of the candidates —
    # the primary same-event signal, replacing headline-token overlap, which welded four unrelated
    # "demand"/"student" stories into one row — and the lead pick with its accountability beat. Skipped
    # for a manual pin and on the no-AI paths, which fall back to merge_events + rotate_lead as before.
    pick_idx, groups_idx, group_cands = -1, [], []
    if not override and use_ai and ai_watchdog_key:
        # group_input, NOT lead_candidates: it ALSO shows the editor the local Hindi press, so pass 1
        # can match a Hindi headline to its English twin cross-script (lead_candidates bars hindi_only
        # pre-editor). The grouping folds the twins into one event carrying both scripts' sources.
        group_cands = group_input(clusters)
        pick_idx, groups_idx, _beat = groq_editor(ai_watchdog_key, group_cands, archive, now)

    # Fold the clusters that are really ONE event, so coverage breadth is counted per event (the lead
    # race's whole basis). The LLM partition decides it when we have one; headline linkage (merge_events)
    # is the fallback for a no-AI run or a failed call — so "the call failing is safe" still holds.
    group_of = _group_of(clusters, group_cands, groups_idx)
    if group_of:
        # The editor SAW these clusters (checked each for a cross-script twin), so lead_candidates may
        # now admit a hindi_only one. And stamp each cluster's event-group label — BEFORE the merge, so
        # a merged host inherits it — so order_secondary can drop a Hindi lead's English twin (token
        # same_event can't match across scripts).
        for c in group_cands:
            c["editor_saw"] = True
        for i, c in enumerate(clusters):
            if i in group_of:
                c["event_group"] = group_of[i]
    clusters = merge_by_groups(clusters, group_of) if group_of else merge_events(clusters)

    if override:
        clusters = _force_lead(clusters, items, override)
        # Honour the explicit pin as the lead, but keep the secondary pool Jaipur-local.
        if clusters:
            clusters = [clusters[0]] + filter_local(clusters[1:])
    else:
        # The beat is JAIPUR, no topic gate: rank the fresh, non-ceremonial events — a protest, a
        # crime, a court order or a civic failure are all eligible. With nothing fresh at all this
        # comes back empty and we keep the last good page.
        ranked = apply_lead(clusters)
        # ONE promotion path, whether or not the editor spoke. The editor's pick used to be promoted
        # here directly and was documented as "final — no tenure cap, cooldown or outlet ceiling
        # overrides it", which is precisely what froze the page: on 2 Aug it re-picked a story that
        # had led 3.4h earlier with ZERO new reports, carrying ONE outlet against 145 candidates, and
        # nothing could refuse it. That exemption also switched off the rotation built by PRs #62/#63
        # and the coverage ceiling in prefer_watchdog, since both are reached only through
        # rotate_lead().
        #
        # So the pick is now a PREFERENCE, not a bypass: flagging it `watchdog_ai` puts it at the head
        # of prefer_watchdog's ordering (where WATCHDOG_AI_OVERRIDE_OUTLETS still yields to a genuinely
        # citywide story), and rotate_lead promotes the highest-ranked candidate that is not serving a
        # tenure cap or cooldown. A blocked pick hands the slot to the next story that passed the beat
        # gate rather than to nothing. The picked RAW cluster may have been folded into a merged event,
        # so locate the merged cluster carrying its items; `ranked or clusters` guards an
        # all-local-Hindi day, where the editor has already vetted what apply_lead ranked thin.
        pool = ranked or clusters
        if 0 <= pick_idx < len(group_cands):
            chosen = _find_merged(pool, group_cands[pick_idx])
            if chosen is not None:
                chosen["watchdog"] = chosen["watchdog_ai"] = True
        clusters = rotate_lead(pool, archive, now)
    if not clusters:
        print("No fresh Jaipur lead; keeping last page (no commit).")
        return

    top = clusters[0]
    # Never headline a stale item as "breaking now": if the auto-picked lead isn't fresh, keep the last
    # good page. `fresh` is judged on non-archival items only (see _finalize_cluster), so a cluster
    # held up by backfill articles alone cannot pass here. Manual pins are exempt.
    if not override and not top.get("fresh", True):
        print("No fresh Jaipur lead; keeping existing page (no commit).")
        return

    # Web enrichment: search for related coverage of the CHOSEN story across many outlets and fold it
    # into the lead cluster, so the timeline gains more granular, timestamped points from multiple
    # sources (and the AI has richer, well-attributed material). Run it for the auto-picked lead AND
    # for a query pin, so a pinned story keeps gathering fresh dated developments each run and its
    # title — which foregrounds the newest development — evolves day to day instead of freezing (a
    # 3-day pin would otherwise show one unchanging headline). A url+headline pin is a synthetic
    # one-item cluster with no real coverage to deepen, so it stays skipped.
    if not override or override.get("query"):
        top = enrich_lead(top, items)
        clusters[0] = top

    # Order-independent hash of the lead's (base + enriched) headline set: it changes when genuinely
    # new coverage appears — base feed or related-coverage enrichment — so the timeline grows, but not
    # on mere RSS reordering. A RENDER_VERSION bump still forces a one-time re-render.
    feed_hash = hashlib.sha1(
        "|".join(sorted({normalize(i["title"]) for i in top["items"] if i["title"]})).encode()
    ).hexdigest()[:16]

    # Skip the REWRITE when the top-story feed is unchanged AND already rendered by this output
    # version (no Groq call). A RENDER_VERSION bump forces a one-time re-render.
    # An active override always re-renders so the pinned story takes effect immediately.
    # Exception: never sit frozen past MAX_STALE_HOURS — a single-source lead's title set never
    # changes, so without this the page would stall on a stale lead for the whole
    # FRESH_LEAD_HOURS window. Once stale we proceed anyway to re-rank, re-enrich and re-write.
    feed_changed = feed_hash != state.get("last_feed_hash")
    up_to_date = state.get("render_version") == RENDER_VERSION
    stale_h = _hours_since(state.get("last_updated"), now)
    too_stale = stale_h >= MAX_STALE_HOURS
    if (OUT_HTML.exists() and state.get("lead") and not feed_changed
            and up_to_date and not override and not too_stale):
        # Nothing new to SAY, but the run did happen — record it as a heartbeat and re-render so
        # the page can show "अंतिम जाँच" (last checked) next to "अंतिम अपडेट" (last content change).
        # Without this the page looks dead to a reader whenever coverage is quiet: runs land hours
        # apart (GitHub throttles the cron heavily), so a skipped run left the stamp frozen for
        # 4h+ with everything green. Cheap — render() is local; no Groq call, no invented content.
        print(f"No change in top-story feed and page is fresh ({stale_h:.1f}h old); "
              "keeping the story, refreshing the अंतिम जाँच stamp only.")
        state["last_checked"] = now.isoformat()
        render(state, now)
        save_state(state)
        return

    # Accumulate EVERY local story's multi-day history — not just the lead — so ongoing stories keep
    # building their arc even on days they aren't the headline, and the wider-window backfill seeds
    # the weeks that preceded today. Then narrate the lead's full arc.
    story = ingest_cluster(archive, top, now)   # the lead — capture its arc for the AI
    for cl in clusters[1:]:
        ingest_cluster(archive, cl, now)
    # The lead is final now (post-enrichment), so start/extend the tenure clock on every archived row
    # of this EVENT and stop every other story's. rotate_lead() reads these stamps on the next run.
    # Ingest runs first, so a row created for the lead this run is already in the matched set.
    lead_rows = matching_stories(archive, top)
    if not any(s is story for s in lead_rows):   # identity, not ==: these are big dicts
        lead_rows.append(story)
    mark_lead(archive, lead_rows, now)
    prune_archive(archive, now)
    # The timeline ("घटनाक्रम") is ALWAYS the ONE lead story's own chronology, built from the ENRICHED
    # LEAD CLUSTER's own articles (top["items"]) — the exact coverage the AI titles from — so the
    # headline and the timeline can never describe different stories. Older points from the 30-day
    # archive are folded in only when they are the SAME EVENT: a point that carries an `event` tag must
    # match the lead row's, so a DIFFERENT event sitting in the same row (the four-events-one-row bug)
    # is excluded even when it shares a generic word like मांग/छात्राओं with the lead. Untagged legacy
    # points fall back to headline linkage until --heal-archive tags them.
    cluster_pts = _cluster_points(top)
    cluster_urls = {p.get("url") for p in cluster_pts}
    lead_heads = _headline_sets(i["title"] for i in top["items"])
    lead_event = story.get("id", "")

    # A tagged point is folded in only when it ALSO links to the lead's coverage by distinctive headline
    # overlap — see is_same_event_point. Trusting the `event` tag alone let a legacy attractor row (many
    # events welded under one id) put swimming/parking/civic-poll bulletins onto the स्रोत cards of a
    # student protest, because they all carried the protest row's tag.
    extra_pts = [p for p in story.get("points", [])
                 if p.get("url") not in cluster_urls
                 and is_same_event_point(p, lead_heads, lead_event)]
    all_pts = sorted(cluster_pts + extra_pts, key=lambda p: p.get("iso", ""))
    # Anchor the arc on the fresh burst: drop points older than the newest by more than ARC_SPAN_DAYS,
    # so a stale namesake point can't stretch a "breaking" timeline across weeks or mis-date the update
    # stamp (the roof-collapse arc spanned 6 Jul -> 1 Aug). A genuine multi-week arc is kept; outliers go.
    if all_pts:
        newest_dt = _iso_or(all_pts[-1].get("iso", ""), now)
        all_pts = [p for p in all_pts if _days_ago(p.get("iso", ""), newest_dt) <= ARC_SPAN_DAYS]
    arc = _arc_sample(all_pts, TIMELINE_MAX)
    tl_heading, tl_note = "घटनाक्रम", "इसी खबर का सिलसिला — नवीनतम अपडेट सबसे ऊपर।"
    print(f"  archive: {len(archive['stories'])} story(ies); lead cluster {len(cluster_pts)} own "
          f"point(s) + {len(extra_pts)} archived; narrating {len(arc)}")

    # The स्रोत (Source) cards come from the timeline arc's own events — the outlets behind the
    # घटनाक्रम points — so the bottom links always match the timeline shown. Falls back to the lead
    # cluster's own sources only if the arc somehow yields none (see _lead_from_ai).
    src_objs = arc_sources(arc) or None

    lead = None
    other_stories: list[dict] = []
    if use_ai:
        print("Asking Groq for analysis...")
        # The classifier's tokens are reserved out of this budget, so the two requests fit the cap
        # together even when both keys draw on one Groq org.
        core = groq_analyze(api_key, clusters, arc, source_objs=src_objs)
        if core:
            # PASS 3, a fresh token window later: the critique, what-next, Hindi source titles and
            # secondary cards. Merging the two responses means _lead_from_ai reads exactly the shape
            # it always has — it cannot tell the story arrived in two pieces.
            ai = {**core, **groq_detail(api_key, top, core, clusters, source_objs=src_objs)}
            lead, other_stories = _lead_from_ai(ai, clusters, source_objs=src_objs)

    ai_headline = lead is not None   # a holding-page headline must never be remembered as the story's
    if lead is None:
        # No AI / Groq failed: a clean Hindi holding page — never English feed text.
        print("Groq unavailable — rendering Hindi holding page.")
        lead, other_stories = _holding_lead(), []

    # Stamp the timeline with real archived date+time where the mapping is unambiguous.
    attach_dev_times(lead, arc)
    # Safety net: a single-source story can still come back with one development — expand it into a
    # relative-labelled arc from the already-sourced key_facts/what_next so the timeline is never a
    # lone entry (no fabricated times or facts).
    
    ensure_timeline_depth(lead)

    # Never overwrite a good page with a blank one: if the AI came back with no body and no timeline
    # (e.g. a thin cluster it couldn't write up), keep the last rendered page instead of publishing
    # an empty "developing" shell. A brand-new day (no prior lead) still falls through to render.
    if (not (lead.get("analysis") or "").strip() and not lead.get("developments")
            and OUT_HTML.exists() and state.get("lead")):
        print("AI lead came back empty; keeping last good page (no commit).")
        return

    # Hold the headline steady while the FACTS are unchanged (see the HEADLINE_KEEP note above). The
    # test is factual, not textual: same archived story, and no development newer than the one that
    # produced the current headline. A real new development lifts newest_iso and the AI's fresh
    # headline is adopted. Both stamps live on the ARCHIVE story, so they survive the IST-midnight
    # state reset — `story` is the archive record rotate_lead/mark_lead track.
    # A holding page is skipped entirely: its generic wording is not this story's headline.
    newest_iso = story["points"][-1].get("iso", "") if story.get("points") else ""
    prev_headline = (story.get("headline") or "").strip()
    if ai_headline:
        if prev_headline and newest_iso and newest_iso <= (story.get("headline_iso") or ""):
            if (lead.get("headline") or "").strip() != prev_headline:
                print("  no development newer than the current headline — keeping the published wording")
            lead["headline"] = prev_headline
        else:
            story["headline_iso"] = newest_iso
        story["headline"] = (lead.get("headline") or "").strip() or prev_headline

    state.update(
        {
            "ist_day": ist_day,
            "last_updated": now.isoformat(),
            "last_checked": now.isoformat(),
            "last_feed_hash": feed_hash,
            "render_version": RENDER_VERSION,
            "lead": lead,
            "other_stories": other_stories,
            "timeline_heading": tl_heading,
            "timeline_note": tl_note,
        }
    )
    render(state, now)
    save_state(state)
    save_archive(archive)
    print(f"Done. Lead: {lead.get('headline','')!r} "
          f"({top.get('sources', 0)} outlet(s)) "
          f"— {len(lead.get('developments', []))} development(s), "
          f"{len(other_stories)} other stor(y/ies).")


if __name__ == "__main__":
    build()
