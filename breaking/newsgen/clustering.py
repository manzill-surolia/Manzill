#!/usr/bin/env python3
"""Group feed items into stories, score them, and decide when two clusters are one event.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import hashlib

from .config import (
    CEREMONIAL_KEYWORDS,
    EVENT_MIN_SHARED,
    FRESH_LEAD_HOURS,
    GENERIC_TERMS,
    JAIPUR_TERMS,
    LOCAL_HINDI_BONUS,
    LOCAL_HINDI_OUTLETS,
    PR_KEYWORDS,
    SERIOUS_WORDS,
    SOURCE_WEIGHT,
    WATCHDOG_KEYWORDS,
)

from .util import (
    jaccard,
    keywords,
    normalize,
    now_utc,
)


def _cluster_text(cluster: dict) -> str:
    return " ".join(
        normalize(i["title"] + " " + i.get("summary", "")) for i in cluster["items"]
    )
def is_ceremonial(cluster: dict) -> bool:
    """True for feel-good / ceremonial news (yatra, festival, inauguration, felicitation…) that must
    not lead the breaking slot — but NOT when the story carries a serious incident (SERIOUS_WORDS),
    so a stampede or clash *at* a procession/rally is never demoted as feel-good."""
    text = " " + _cluster_text(cluster) + " "
    if not any(c in text for c in CEREMONIAL_KEYWORDS):
        return False
    return not any(w in text for w in SERIOUS_WORDS)
# Built once from WATCHDOG_KEYWORDS: single words are matched as exact tokens, phrases as substrings
# (the same split is_political used, for the same reason — "trap" must not fire on "entrapment").
_WATCHDOG_TOKENS = {kw for kw in WATCHDOG_KEYWORDS if " " not in kw}
_WATCHDOG_PHRASES = [kw for kw in WATCHDOG_KEYWORDS if " " in kw]
def is_watchdog(cluster: dict) -> bool:
    """True when the story holds power to account — corruption, state excess, official failure, or
    oversight acting on the state. These lead over better-covered ordinary news (see apply_lead)."""
    text = " " + _cluster_text(cluster) + " "
    if any(ph in text for ph in _WATCHDOG_PHRASES):
        return True
    return bool(set(text.split()) & _WATCHDOG_TOKENS)
def is_press_release(cluster: dict) -> bool:
    """True for corporate PR — appointments, launches, awards, tie-ups — which is not breaking news
    and must neither lead nor fill a secondary card. A press release reporting a real incident
    (SERIOUS_WORDS) is kept, on the same reasoning that spares a stampede at a festival."""
    text = " " + _cluster_text(cluster) + " "
    if not any(p in text for p in PR_KEYWORDS):
        return False
    return not any(w in text for w in SERIOUS_WORDS)
# --------------------------------------------------------------------------- #
# Clustering / ranking
# --------------------------------------------------------------------------- #
def cluster_items(items: list[dict], threshold: float = 0.28) -> list[dict]:
    clusters: list[dict] = []
    for it in items:  # newest-first order preserves recency inside clusters
        kw = keywords(it["title"] + " " + it["summary"])
        best, best_sim = None, 0.0
        for cl in clusters:
            sim = jaccard(kw, cl["keywords"])
            if sim > best_sim:
                best, best_sim = cl, sim
        if best is not None and best_sim >= threshold:
            best["items"].append(it)
            best["keywords"] |= kw
        else:
            clusters.append({"items": [it], "keywords": set(kw)})

    for cl in clusters:
        _finalize_cluster(cl)
    clusters.sort(key=lambda c: c["score"], reverse=True)
    return clusters
def _is_devanagari_title(text: str) -> bool:
    """True when a headline is written in Devanagari — judged by SCRIPT, not by which feed fetched it.

    hindi_only used to trust a per-item `hindi` fetch-provenance flag, but the English edition
    (ceid=IN:en) returns genuinely-Hindi items for Jaipur queries and enrich_lead fetches with
    hindi=False, so a single Devanagari item tagged hindi=False flipped a wholly-Hindi cluster to
    "mixed" and let it evade the hindi_only lead-ban. The script is the fact that actually matters: a
    Devanagari headline shares almost no tokens with its English twin, which is the real reason it must
    not lead (merge_events cannot dedupe the two, so letting one lead double-runs the story). A stray
    Latin acronym (NSUI, BJP) inside a Hindi headline keeps it Devanagari — the test is a majority, not
    "any Latin at all"."""
    deva = sum(1 for ch in text if "ऀ" <= ch <= "ॿ")
    latin = sum(1 for ch in text if "a" <= ch.lower() <= "z")
    return deva > 0 and deva >= latin
def _is_local_hindi(title: str, source: str) -> bool:
    """A Jaipur LOCAL-PRESS signal: a Devanagari (Hindi-edition) headline, or one of the named local
    outlets (LOCAL_HINDI_OUTLETS). Used to put these outlets' source cards first and to break exact
    coverage ties toward locally-covered events — an outlet check, never a topic keyword list."""
    if _is_devanagari_title(title or ""):
        return True
    s = (source or "").strip().lower()
    return any(o in s for o in LOCAL_HINDI_OUTLETS)
def _finalize_cluster(cluster: dict) -> dict:
    """(Re)compute a cluster's derived fields — headline, coverage breadth, freshness, ceremonial flag
    and score. Called for every cluster cluster_items() builds AND for every cluster merge_events()
    folds together, so a merged event is ranked by exactly the same rules as a native cluster."""
    cluster["headline"] = cluster["items"][0]["title"]
    # How many distinct media outlets are covering this story ("mode"/breadth of coverage).
    # Dedupe by outlet name; an item with no named source falls back to its own link so genuine
    # multi-outlet coverage is never undercounted.
    cluster["sources"] = len({
        ((i.get("source") or "").strip().lower() or i.get("link", ""))
        for i in cluster["items"]
    })
    newest = max(i["published"] for i in cluster["items"])
    age_h = max((now_utc() - newest).total_seconds() / 3600, 0.0)
    recency = max(0.0, 24.0 - age_h) / 24.0    # 1.0 = brand new, 0 = ~24h old
    cluster["ceremonial"] = is_ceremonial(cluster)      # feel-good item that must not lead
    cluster["press_release"] = is_press_release(cluster)  # corporate PR, not breaking news
    cluster["watchdog"] = is_watchdog(cluster)           # holds power to account — leads (see apply_lead)
    # ONE freshness flag, judged on NON-ARCHIVAL items only — which is what the `archival` flag has
    # always promised (see fetch_feed: "too old to lead or show as a breaking card") and what nothing
    # actually enforced. `fresh` used to read the newest item of ANY kind, so a backfill article
    # pulled by a when:14d query kept a dead cluster eligible.
    #
    # There were briefly TWO flags here: `lead_fresh` was added alongside this one to catch a stale
    # event resurfaced by a fresh re-report, but it required an `archival` companion item to fire, and
    # the same change narrowed the backfill windows that produced those companions — so it never fired
    # on the case it was written for, while `lead_candidates` fell back to `fresh` anyway. Two flags,
    # neither enforcing anything. A repeat lead is now refused by rotate_lead, which is where the
    # question belongs; freshness only has to mean freshness.
    non_arch = [i for i in cluster["items"] if not i.get("archival")]
    newest_fresh = max((i["published"] for i in non_arch), default=None)
    cluster["fresh"] = (newest_fresh is not None
                        and (now_utc() - newest_fresh).total_seconds() / 3600 <= FRESH_LEAD_HOURS)
    # The local Hindi press may now LEAD, not just fill secondary cards: pass 1 groups a Hindi headline
    # with its English twin cross-script, so a Hindi cluster that merges with an English one is no longer
    # hindi_only, and a PURE-Hindi cluster the editor SAW (editor_saw) is admitted by lead_candidates —
    # a local-only story can lead without double-running. On the no-AI path the bar still holds. Judged
    # by SCRIPT (see _is_devanagari_title), not the per-item `hindi` fetch flag.
    cluster["hindi_only"] = all(_is_devanagari_title(i.get("title", "")) for i in cluster["items"])
    # The lead is the Jaipur story the MOST outlets are covering — no topic gate. Coverage GOVERNS;
    # recency (0..1) breaks ties. A small LOCAL_HINDI_BONUS (<= SOURCE_WEIGHT, capped at 3 outlets)
    # breaks EXACT coverage ties toward the event the LOCAL PRESS covers — it can never overturn a
    # coverage difference or the accountability gate.
    n_local_hi = sum(1 for i in cluster["items"]
                     if _is_local_hindi(i.get("title", ""), i.get("source", "")))
    cluster["score"] = (cluster["sources"] * SOURCE_WEIGHT + recency
                        + LOCAL_HINDI_BONUS * min(n_local_hi, 3))
    return cluster
_TITLE_KW: dict[str, set[str]] = {}
def distinctive(terms: set[str]) -> set[str]:
    """The terms in `terms` that actually identify a story — the generic newsroom vocabulary removed.
    Every "is this the same story?" test reads this, so they cannot disagree about what counts as
    evidence. See GENERIC_TERMS.

    Bare numbers go too: "Rs 300 crore, 4,000 homes: Jaipur's housing project for poor turns into
    crime hub" and "Manglam Group launches ₹1,000 crore project, clocks ₹300 crore in sales" share
    {300, 000} and nothing else. A figure is a detail of a story, never its identity."""
    return {t for t in terms - GENERIC_TERMS if not t.isdigit()}
def title_keywords(text: str) -> set[str]:
    """keywords() memoised on the headline string. Same-event testing compares every headline against
    every other, so the same few hundred titles are tokenised over and over. Keyed by the text itself,
    never cached onto the item/point dicts — archive points are serialised to archive.json, and a
    cache key stashed on one would be committed with it."""
    kw = _TITLE_KW.get(text)
    if kw is None:
        kw = _TITLE_KW[text] = keywords(text)
    return kw
def _headline_sets(texts) -> list[set[str]]:
    return [kw for kw in (title_keywords(t) for t in texts if t) if kw]
def _headlines_link(a: list[set[str]], b: list[set[str]], min_shared: int) -> bool:
    """True when SOME headline on each side shares min_shared DISTINCTIVE keywords with one on the
    other. Generic words are struck out first: two Jaipur crime headlines will always share
    "police"/"arrested", and counting those is what welded a hospital infanticide to a hotel killing
    on the 30 Jul page."""
    return any(len(distinctive(x & y)) >= min_shared for x in a for y in b)
def same_event(a: dict, b: dict, min_shared: int = EVENT_MIN_SHARED) -> bool:
    """True when two clusters describe the SAME real-world event — see EVENT_MIN_SHARED for why the
    test is headline linkage and why the threshold differs by caller."""
    return _headlines_link(
        _headline_sets(i["title"] for i in a["items"]),
        _headline_sets(i["title"] for i in b["items"]),
        min_shared,
    )
def _fold_clusters(clusters: list[dict], link) -> list[dict]:
    """Union-find fold shared by merge_events and merge_by_groups. `link(i, j) -> bool` decides whether
    clusters i and j are the same event; everything else — single-linkage grouping, the component's
    highest-ranked cluster hosting it, the de-duped item merge and re-finalise, score order in/out — is
    identical for both callers, so they cannot disagree about anything except what "same event" means."""
    n = len(clusters)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            if find(i) != find(j) and link(i, j):
                parent[find(j)] = find(i)

    merged: list[dict] = []
    hosts: dict[int, dict] = {}
    folded = 0
    for i, cl in enumerate(clusters):
        host = hosts.get(find(i))
        if host is None:
            hosts[find(i)] = cl        # the component's highest-ranked cluster hosts it
            merged.append(cl)
            continue
        seen = {it.get("link") for it in host["items"]}
        host["items"].extend(it for it in cl["items"] if it.get("link") not in seen)
        host["items"].sort(key=lambda it: it["published"], reverse=True)  # newest first, as clustered
        host["keywords"] |= cl["keywords"]
        _finalize_cluster(host)
        folded += 1
    if folded:
        print(f"  events: merged {folded} fragment(s) into {len(merged)} event(s)")
    merged.sort(key=lambda c: c["score"], reverse=True)
    return merged
def merge_events(clusters: list[dict]) -> list[dict]:
    """Fold clusters that describe the same event into one, highest-ranked first (score order in,
    score order out).

    Same-run clustering keys on whole-title keyword overlap, so one event fragments as outlets word it
    differently — five clusters for one protest, each carrying two or three outlets. Everything
    downstream then reads those fragments as different stories: coverage breadth is split (so the
    most-covered story loses the lead race it should win), the secondary pool re-lists the lead's own
    story, and lead rotation's tenure cap leaks because a demoted story's fragment carries no lead
    stamps. Merging here fixes all three from one place.

    Grouping is single-linkage over ALL pairs (union-find), not "fold each cluster into the first host
    that matches". Two wordings of one event often link only through a third — of the five NSUI
    clusters, three linked to the fifth and to no other — so a one-pass greedy fold leaves an event
    split by nothing but the order it happened to see them in."""
    heads = [_headline_sets(i["title"] for i in cl["items"]) for cl in clusters]
    return _fold_clusters(
        clusters,
        lambda i, j: _headlines_link(heads[i], heads[j], EVENT_MIN_SHARED),
    )
def merge_by_groups(clusters: list[dict], group_of: dict[int, int]) -> list[dict]:
    """Fold clusters into events using pass 1's LLM partition as the PRIMARY signal, with headline
    linkage only as the fallback for clusters the model never saw.

    `group_of` maps a cluster's index in `clusters` to its LLM group label; a cluster the model was not
    shown — not a lead candidate (ceremonial, press-release, hindi-only) or beyond GROUP_INPUT_MAX — is
    absent. For two clusters the model DID see, its verdict decides BOTH ways: the same label merges,
    different labels never merge, even when they share tokens like {मांग, छात्राओं} (the exact overlap
    that welded a Kangana-Ranaut-FIR demand to a students'-union-election protest). For any pair
    involving an unseen cluster, fall back to _headlines_link, so a ceremonial fragment still folds into
    its event and a run with no grouping behaves exactly as merge_events did."""
    heads = [_headline_sets(i["title"] for i in cl["items"]) for cl in clusters]

    def link(i: int, j: int) -> bool:
        gi, gj = group_of.get(i), group_of.get(j)
        if gi is not None and gj is not None:
            return gi == gj
        return _headlines_link(heads[i], heads[j], EVENT_MIN_SHARED)

    return _fold_clusters(clusters, link)
def is_jaipur(cluster: dict) -> bool:
    """True if the cluster names Jaipur — the Jaipur-only locality gate. Reads the raw item text
    ("jaipur" survives normalize(); it is only a clustering stopword). Feeds are Jaipur-anchored, so
    this covers the whole city without an enumerated place list."""
    text = " ".join(
        normalize(i["title"] + " " + i.get("summary", "")) for i in cluster["items"]
    )
    return bool(set(text.split()) & JAIPUR_TERMS)
def filter_local(clusters: list[dict]) -> list[dict]:
    """Drop every cluster that is not a Jaipur story (keeps order)."""
    return [c for c in clusters if is_jaipur(c)]
def cluster_id(cluster: dict) -> str:
    # Hash the FULL keyword set (was the top 12 sorted, then the top ARCHIVE_KW_CAP), which collided:
    # two unrelated stories sharing their first N alphabetical keywords produced one id and were
    # double-counted in the archive. Now genuinely the whole set, as this comment always claimed.
    sig = " ".join(sorted(cluster["keywords"]))
    return hashlib.sha1(sig.encode()).hexdigest()[:12]
def cluster_sources(cluster: dict, limit: int = 8) -> list[dict]:
    out, seen = [], set()
    for it in cluster["items"]:
        key = normalize(it["title"])[:60]
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "title": it["title"],
                "url": it["link"],
                "source": it["source"] or "Google News",
                "published": it["published"].isoformat(),
            }
        )
        if len(out) >= limit:
            break
    return out
