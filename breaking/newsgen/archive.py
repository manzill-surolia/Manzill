#!/usr/bin/env python3
"""The rolling ~30-day memory of how each story developed, plus state.json load/save.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime

from .config import (
    ARCHIVE_DAYS,
    ARCHIVE_KW_CAP,
    ARCHIVE_LINK_POINTS,
    ARCHIVE_MATCH_MIN,
    ARCHIVE_MAX_POINTS,
    ARCHIVE_MAX_STORIES,
    ARCHIVE_ONEOFF_DAYS,
    ARCHIVE_PATH,
    EVENT_MIN_SHARED,
    PAGE_URL,
    STATE_PATH,
)

from .util import (
    _days_ago,
    jaccard,
    keywords,
    normalize,
    to_ist,
)

from .clustering import (
    _headline_sets,
    _headlines_link,
    _is_local_hindi,
    cluster_id,
)


# --------------------------------------------------------------------------- #
# State + update decision
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text())
        except Exception:
            pass
    return {}
def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
# --------------------------------------------------------------------------- #
# Story archive — a rolling ~30-day memory of how each story developed
# --------------------------------------------------------------------------- #
def load_archive() -> dict:
    if ARCHIVE_PATH.exists():
        try:
            data = json.loads(ARCHIVE_PATH.read_text())
            if isinstance(data, dict) and "stories" in data:
                return data
        except Exception:
            pass
    return {"stories": []}
def save_archive(archive: dict) -> None:
    ARCHIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
    ARCHIVE_PATH.write_text(json.dumps(archive, indent=2, ensure_ascii=False) + "\n")
def _item_to_point(it: dict) -> dict:
    """One dated timeline point from a feed item (IST date/time, ISO, English title, outlet, url)."""
    return {
        "date": to_ist(it["published"]).strftime("%Y-%m-%d"),
        "time_ist": to_ist(it["published"]).strftime("%H:%M"),
        "iso": it["published"].isoformat(),
        "text_en": it["title"],
        "source": it["source"],
        "url": it["link"],
    }
def _cluster_points(cluster: dict) -> list[dict]:
    """Dated timeline points from a cluster's OWN items (deduped by url/title, oldest→newest). The
    narrated arc is built from this so the timeline and the AI headline come from the same coverage."""
    pts: list[dict] = []
    seen_urls: set[str] = set()
    seen_txt: set[str] = set()
    for it in cluster.get("items", []):
        url = it.get("link") or ""
        key = normalize(it.get("title", ""))[:80]
        if (url and url in seen_urls) or (key and key in seen_txt):
            continue
        seen_urls.add(url)
        seen_txt.add(key)
        pts.append(_item_to_point(it))
    pts.sort(key=lambda p: p.get("iso", ""))
    return pts
def match_story(archive: dict, cluster: dict) -> dict | None:
    """The archived story this cluster belongs to, or None if it is new. READ-ONLY — safe to call
    before the lead is chosen (see rotate_lead), unlike ingest_cluster which mutates the archive.

    This is the project's cross-run notion of "the same story": keyword Jaccard against the archive's
    accumulated keyword memory, which tolerates the day-to-day drift in a story's wording. cluster_id()
    is NOT a substitute for it — that is a hash, so it changes the moment the keyword set does, and the
    same story yields a different id run to run."""
    kw = set(cluster["keywords"])
    best, best_sim = None, 0.0
    for story in archive.get("stories", []):
        sim = jaccard(kw, set(story.get("keywords", [])))
        if sim > best_sim:
            best, best_sim = story, sim
    return best if best_sim >= ARCHIVE_MATCH_MIN else None
def matching_stories(archive: dict, cluster: dict) -> list[dict]:
    """EVERY archived story that is the same event as this cluster — match_story's set-valued sibling.

    match_story answers "which one row is this?", which is what ingest and headline stability need.
    Lead rotation needs the other question, "has this EVENT been on the front page?", and those differ:
    an event drifts into several rows as its wording moves (the 30 Jul protest held five), and a row
    with no lead stamps is indistinguishable from a story that has never led. So a row matches on the
    archive jaccard OR on headline linkage against the headlines it has archived."""
    kw = set(cluster["keywords"])
    heads = _headline_sets(i["title"] for i in cluster["items"])
    out = []
    for story in archive.get("stories", []):
        if jaccard(kw, set(story.get("keywords", []))) >= ARCHIVE_MATCH_MIN:
            out.append(story)
            continue
        if _headlines_link(heads, _recent_headline_sets(story), EVENT_MIN_SHARED):
            out.append(story)
    return out
def _recent_headline_sets(story: dict) -> list[set[str]]:
    """Headline token-sets for a story's newest ARCHIVE_LINK_POINTS points (points are oldest->newest)."""
    return _headline_sets(p.get("text_en", "") for p in story.get("points", [])[-ARCHIVE_LINK_POINTS:])
def _points_keywords(points: list[dict]) -> set[str]:
    out: set[str] = set()
    for p in points:
        out |= keywords(p.get("text_en", ""))
    return out
def _link_groups(points: list[dict]) -> list[list[dict]]:
    """Partition points into same-event groups by headline-linkage union-find (the token-overlap
    rule). The FALLBACK path for points with no persisted `event` tag — see _event_groups."""
    sets = [_headline_sets([p.get("text_en", "")]) for p in points]
    parent = list(range(len(points)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            if _headlines_link(sets[i], sets[j], EVENT_MIN_SHARED):
                parent[find(i)] = find(j)
    groups: dict[int, list[dict]] = {}
    for i, p in enumerate(points):
        groups.setdefault(find(i), []).append(p)
    return list(groups.values())
def _event_groups(points: list[dict]) -> list[list[dict]]:
    """Partition a row's points into same-event groups.

    PRIMARY: the persisted per-point `event` tag (set at ingest and by --heal-archive) — deterministic,
    and the only thing that can separate two Devanagari events a shared generic word would weld.
    FALLBACK: points with no tag are grouped by _link_groups (token overlap), so an archive written
    before tagging still heals. Reading order within a group is preserved."""
    tagged: dict[str, list[dict]] = {}
    untagged: list[dict] = []
    for p in points:
        ev = p.get("event")
        if ev:
            tagged.setdefault(ev, []).append(p)
        else:
            untagged.append(p)
    groups: list[list[dict]] = list(tagged.values())
    if untagged:
        groups.extend(_link_groups(untagged))
    return groups
def split_drifted_stories(archive: dict) -> int:
    """Split any archived row that has come to hold more than one event. Returns the number split.

    Self-healing for rows welded by earlier, looser rules — the alternative was hand-editing
    data/archive.json, which fixes today and not tomorrow. Runs once per build next to
    dedupe_stories(), BEFORE ingest, so a contaminated row cannot seed another run's timeline.

    The largest event keeps the original row (its id, first_seen and lead stamps, so rotation history
    survives); the rest become new rows with no stamps, which is the truthful record — they have never
    led under their own identity."""
    fresh: list[dict] = []
    split = 0
    for story in archive.get("stories", []):
        pts = story.get("points", [])
        if len(pts) < 2:
            continue
        groups = _event_groups(pts)
        if len(groups) < 2:
            continue
        groups.sort(key=len, reverse=True)
        story["points"] = groups[0]
        for p in groups[0]:                          # keep the tag = row-id invariant after a split
            p["event"] = story.get("id", "")
        story["keywords"] = sorted(_points_keywords(groups[0]))
        for extra in groups[1:]:
            seed = extra[0].get("url") or extra[0].get("text_en", "")
            new_id = hashlib.sha1((story.get("id", "") + seed).encode()).hexdigest()[:12]
            for p in extra:
                p["event"] = new_id
            fresh.append({
                "id": new_id,
                "first_seen": extra[0].get("iso") or story.get("first_seen", ""),
                "last_seen": extra[-1].get("iso") or story.get("last_seen", ""),
                "keywords": sorted(_points_keywords(extra)),
                "points": extra,
            })
        split += 1
    if fresh:
        archive.setdefault("stories", []).extend(fresh)
        print(f"  archive: split {split} drifted row(s) into {split + len(fresh)} — "
              f"they held more than one event")
    return split
def _rank_keywords(terms: set[str], points: list[dict] = (), boost: set[str] = ()) -> list[str]:
    """Cap a story's keyword memory at ARCHIVE_KW_CAP, keeping the terms that actually identify it.

    This used to be `sorted(terms)[:ARCHIVE_KW_CAP]` — an ALPHABETICAL cut. As a story accumulated
    coverage its memory drifted toward its a-to-c vocabulary and its real subject fell off the end,
    so match_story stopped recognising the story's own newest sighting (measured on the committed
    archive: the lead's keywords against its newest point scored 0.20, well under the 0.40 floor) and
    the story forked into a fresh archive row. Rank by how often a term recurs across the story's own
    points instead — the words that keep coming back ARE the story — with a credit for the terms this
    run just contributed so a new development's vocabulary isn't crowded out by the oldest one's. The
    kept set is stored alphabetically: archive.json is committed on every run, so a stable order keeps
    the diffs (and the git history) small."""
    counts = Counter()
    for p in points:
        counts.update(t for t in keywords(p.get("text_en", "")) if t in terms)
    boosted = set(boost)
    ranked = sorted(terms, key=lambda t: (-(counts[t] + (1 if t in boosted else 0)), t))
    return sorted(ranked[:ARCHIVE_KW_CAP])
def ingest_cluster(archive: dict, cluster: dict, now: datetime) -> dict:
    """Match one cluster to an existing archived story (or start a new one) and append its items as
    new dated development points. Called for EVERY Jaipur-local cluster each run — not just the lead
    — so an ongoing story keeps gaining timeline points even on days it is not the headline, and the
    wider-window backfill items seed the weeks that preceded it. Returns the matched story. Does not
    prune — call prune_archive() once after all clusters are ingested."""
    kw = set(cluster["keywords"])
    best = match_story(archive, cluster)
    if best is None:
        best = {
            "id": cluster_id(cluster),
            "first_seen": now.isoformat(),
            "keywords": _rank_keywords(kw),
            "points": [],
        }
        archive["stories"].append(best)
    else:
        # keep the keyword set fresh as the story evolves
        best["keywords"] = _rank_keywords(set(best.get("keywords", [])) | kw, best["points"], kw)

    best["last_seen"] = now.isoformat()
    event_id = best.get("id", "")
    seen_urls = {p.get("url") for p in best["points"]}
    seen_titles = {normalize(p.get("text_en", ""))[:80] for p in best["points"]}
    for it in cluster["items"]:
        key = normalize(it["title"])[:80]
        if it["link"] in seen_urls or key in seen_titles:
            continue
        # Tag each point with the row (event) it belongs to. The arc filter in build() and
        # split_drifted_stories() key on this, so a point is placed by which story it IS rather than
        # re-guessed from headline-token overlap — the guess that welded four events into one row.
        best["points"].append({**_item_to_point(it), "event": event_id})
        seen_urls.add(it["link"])
        seen_titles.add(key)
    # Chronological history, oldest first.
    best["points"].sort(key=lambda p: p.get("iso", ""))
    return best
def dedupe_stories(archive: dict) -> None:
    """Merge archived stories that share an id, keeping the union of their points and keywords.

    The old cluster_id() hashed only the top-12 sorted keywords, so unrelated stories could collide
    and sit in the archive as two entries under one id (which then double-counted in the story cap).
    cluster_id() now hashes the full keyword set, but existing archives still carry the collisions.

    Call this ONCE, before ingest — merging drops the losing dict, so calling it after the lead has
    been stamped could discard the record holding that story's tenure stamps."""
    merged: dict[str, dict] = {}
    for s in archive.get("stories", []):
        first = merged.get(s.get("id", ""))
        if first is None:
            merged[s.get("id", "")] = s
            continue
        seen = {p.get("url") for p in first["points"]}
        first["points"].extend(p for p in s.get("points", []) if p.get("url") not in seen)
        first["points"].sort(key=lambda p: p.get("iso", ""))
        first["keywords"] = sorted(
            set(first.get("keywords", [])) | set(s.get("keywords", []))
        )[:ARCHIVE_KW_CAP]
        first["first_seen"] = min(first.get("first_seen", ""), s.get("first_seen", "")) or ""
        first["last_seen"] = max(first.get("last_seen", ""), s.get("last_seen", "")) or ""
    archive["stories"] = list(merged.values())
def prune_archive(archive: dict, now: datetime) -> None:
    """Trim the archive to a small, bounded size (run ONCE, after every cluster has been ingested).
    Per story: keep only points within ARCHIVE_DAYS, then the most-recent ARCHIVE_MAX_POINTS. Drop a
    story that has no points, is older than ARCHIVE_DAYS, or is a stale one-off (a single point older
    than ARCHIVE_ONEOFF_DAYS — it never developed and isn't leading). Finally hard-cap the total to
    the most-recently-active ARCHIVE_MAX_STORIES. The lead's own coverage is re-fetched by enrich_lead
    each run, so this aggressive pruning does not shorten the lead timeline."""
    kept = []
    for s in archive.get("stories", []):
        pts = [p for p in s.get("points", []) if _days_ago(p.get("iso", ""), now) <= ARCHIVE_DAYS]
        pts.sort(key=lambda p: p.get("iso", ""))
        s["points"] = pts[-ARCHIVE_MAX_POINTS:]
        if not s["points"]:
            continue
        age = _days_ago(s.get("last_seen", ""), now)
        if age > ARCHIVE_DAYS:
            continue
        if len(s["points"]) < 2 and age > ARCHIVE_ONEOFF_DAYS:
            continue
        kept.append(s)
    kept.sort(key=lambda s: s.get("last_seen", ""), reverse=True)
    archive["stories"] = kept[:ARCHIVE_MAX_STORIES]
def is_same_event_point(point: dict, lead_heads: list[set[str]], lead_event: str) -> bool:
    """True when an archived point belongs to the lead story — used to fold older archive points into
    the lead's arc (see build()).

    The `event` tag is the primary signal, but it is NOT trusted blindly: a legacy "attractor" row can
    hold several unrelated events under ONE id (welded by the old token-overlap rule and beyond the
    reach of split_drifted_stories, which sees one tag -> one group -> no split). Trusting the tag alone
    put a swimming meet, a parking notice and a BJP civic-poll meeting onto the स्रोत cards of a student
    protest, because all of them carried the protest row's id.

    So a point is the lead's only when it BOTH is not tagged to a different event AND still links to the
    lead's own coverage by distinctive headline overlap (the same EVENT_MIN_SHARED test the rest of the
    pipeline uses). A genuine same-event point — including a cross-script one, which shares the subject
    or a Latin acronym with the enriched English coverage in `lead_heads` — clears the bar; a welded
    outlier shares only generic/boilerplate words and is dropped. Untagged legacy points fall through to
    the same linkage test, exactly as before. `--heal-archive` remains the way to also separate two
    genuinely-adjacent events a shared distinctive word cannot (e.g. a nurses' vs a students' hunger
    strike); this guard is what keeps a contaminated row from reaching the page in the meantime."""
    ev = point.get("event")
    if ev and ev != lead_event:
        return False
    return _headlines_link(lead_heads, _headline_sets([point.get("text_en", "")]), EVENT_MIN_SHARED)
def arc_sources(points: list[dict], limit: int = 6) -> list[dict]:
    """Distinct sources behind the lead story's arc — deduped by url — so the स्रोत cards show the
    varied outlets that reported the story instead of one repeated placeholder. Shape matches
    cluster_sources (title=English text_en for AI Hindi-titling, url, source outlet, published) so
    _groq_messages / _lead_from_ai consume it unchanged.

    LOCAL HINDI PRESS FIRST (this is a local page), then English wire outlets, each newest-first — and
    the ordering is applied BEFORE the dedup/cap so the local cards survive the 6-card limit.
    _lead_from_ai's lead_source_index (the accountability-angle source) still reorders last, on top of
    this base order."""
    out: list[dict] = []
    seen_url: set[str] = set()
    seen_title: set[str] = set()
    ordered = sorted(points, key=lambda p: p.get("iso", ""), reverse=True)   # newest first...
    ordered.sort(key=lambda p: not _is_local_hindi(p.get("text_en", ""), p.get("source", "")))  # ...local first (stable)
    for p in ordered:
        url = p.get("url") or ""
        # Dedupe by url AND by normalized title — two feed URLs for the same article can differ only
        # by a tracking suffix (e.g. ET Realty), so url-only dedupe left a duplicate source card.
        title_key = normalize(p.get("text_en", ""))[:60]
        if (url and url in seen_url) or (title_key and title_key in seen_title):
            continue
        seen_url.add(url)
        if title_key:
            seen_title.add(title_key)
        out.append({"title": p.get("text_en", ""), "url": url or PAGE_URL,
                    "source": p.get("source", "") or "Google News", "published": p.get("iso", "")})
        if len(out) >= limit:
            break
    return out
def _arc_sample(points: list[dict], n: int) -> list[dict]:
    """Down-sample a long point list to <=n items while keeping chronological order and always the
    first and last points, so a weeks-long arc narrated to the AI still spans शुरुआत → अब."""
    if len(points) <= n or n <= 0:
        return points
    step = (len(points) - 1) / (n - 1)
    idxs = sorted({round(i * step) for i in range(n)})  # includes 0 and len-1 (first & last)
    return [points[i] for i in idxs]
