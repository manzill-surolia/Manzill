#!/usr/bin/env python3
"""Which story leads right now: the candidate gates, the beat ordering, and lead rotation.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .config import (
    GROUP_INPUT_MAX,
    LEAD_COOLDOWN_HOURS,
    LEAD_DOMINANT_COOLDOWN_HOURS,
    LEAD_DOMINANT_RATIO,
    LEAD_MAX_HOURS,
    WATCHDOG_AI_OVERRIDE_OUTLETS,
    WATCHDOG_OVERRIDE_RATIO,
)

from .util import (
    _hours_since,
)

from .clustering import (
    same_event,
)

from .archive import (
    matching_stories,
)


def order_secondary(clusters: list[dict]) -> list[dict]:
    """The 'यह भी ब्रेकिंग' pool (max 5), excluding the lead — the day's other fresh, non-ceremonial
    Jaipur stories, in score order (a festival never fills the breaking slot). `clusters` is already
    score-sorted.

    Same-event repeats of the lead are dropped: merge_events() already folds the fragments it can see,
    but the lead cluster grows again in enrich_lead() (web-enrichment runs after the merge), so a
    secondary cluster can turn out to be the lead's own story only once the lead is final.

    Hindi-edition clusters ARE allowed here. This is where भास्कर/पत्रिका get a byline when they are not
    the lead, and their headlines arrive in Devanagari already.

    Two drops for the lead's own story: token `same_event` (English↔English), AND — because
    `same_event`/`_headlines_link` FAIL cross-script — the editor's `event_group` label, so when the
    lead is a Hindi story its English twin (grouped with it by pass 1) cannot re-appear here as a
    secondary card. Without the group drop, lifting the hindi_only lead-bar would double-run the story."""
    lead = clusters[0] if clusters else None
    lead_group = lead.get("event_group") if lead is not None else None
    return [c for c in clusters[1:]
            if c.get("fresh", True) and not c.get("ceremonial") and not c.get("press_release")
            and not (lead is not None and same_event(lead, c))
            and not (lead_group is not None and c.get("event_group") == lead_group)][:5]
def lead_candidates(clusters: list[dict]) -> list[dict]:
    """The clusters eligible to lead, in rank order: fresh and non-ceremonial, falling back to any
    fresh cluster when every fresh one is ceremonial (a slow day still gets a page). Used by both
    apply_lead and rotate_lead, so rotation can never promote a cluster apply_lead would have
    refused — promoting a stale one made build() abort the whole run, publishing nothing at all and
    not even refreshing the अंतिम जाँच heartbeat.

    One gate beyond ceremonial/PR: `hindi_only` is admitted ONLY when the editor SAW it
    (`editor_saw`): pass 1 checked it for a cross-script twin and either folded it or found none, so
    letting it lead cannot double-run a story. On the no-AI / no-key / failed-call path `editor_saw`
    is never set, so the bar holds exactly as before (token merge cannot match a Hindi headline to its
    English twin).

    Freshness is the single `fresh` flag — see _finalize_cluster for why there is no longer a second,
    lead-only one."""
    def _hi_ok(c: dict) -> bool:
        return (not c.get("hindi_only")) or bool(c.get("editor_saw"))

    fresh = [c for c in clusters
             if c.get("fresh", True) and not c.get("ceremonial")
             and not c.get("press_release") and _hi_ok(c)]
    return fresh or [c for c in clusters if c.get("fresh", True) and _hi_ok(c)]
def group_input(clusters: list[dict]) -> list[dict]:
    """The candidates SHOWN to pass 1 for grouping + the lead pick — a superset of lead_candidates that
    ALSO includes the local Hindi press (`hindi_only`), so the editor can match a Hindi headline to its
    English twin cross-script (it never sees them via lead_candidates, which bars them pre-editor).

    Score-sorted, capped at GROUP_INPUT_MAX. On a normal Jaipur day the union is well under the cap, so
    every Hindi cluster is shown; when it truncates, the lowest-scored fall off (coverage order)."""
    seen = {id(c) for c in clusters}
    base = lead_candidates(clusters)
    in_base = {id(c) for c in base}
    hindi = [c for c in clusters
             if id(c) in seen and id(c) not in in_base and c.get("hindi_only")
             and c.get("fresh", True) and not c.get("ceremonial") and not c.get("press_release")]
    merged = base + hindi
    merged.sort(key=lambda c: c.get("score", 0.0), reverse=True)
    return merged[:GROUP_INPUT_MAX]
def prefer_watchdog(candidates: list[dict]) -> list[dict]:
    """Sort an already coverage-sorted candidate list so WATCHDOG stories come first.

    Coverage breadth answers "what is being talked about most", which is not the same question as
    "what matters most": on 30 Jul a ₹1 lakh ACB bribery trap on an ADM's PA carried two outlets
    against a domestic murder's three and never left the secondary pool. So accountability news
    leads, and coverage orders the stories within each group.

    ALL of them move up, not just the best one, so a capped watchdog lead is replaced by the next
    watchdog story instead of handing the page to crime for the length of its cooldown.

    The exception is DOMINANCE. "Watchdog always wins" would let a minor bribery item outrank the
    story the whole city is actually living through, so a non-watchdog story out-covering the best
    watchdog one by WATCHDOG_OVERRIDE_RATIO keeps the lead. Returns `candidates` untouched when there
    is no watchdog story, or when one is out-covered that far."""
    # The AI's pick leads the watchdog group: it read the headline, the keyword list only matched
    # vocabulary, so where they disagree the reader wins by trusting the one that can see a power cut
    # stopping surgeries for what it is.
    watch = ([c for c in candidates if c.get("watchdog_ai")]
             + [c for c in candidates if c.get("watchdog") and not c.get("watchdog_ai")])
    if not watch:
        return candidates
    rival = max((c.get("sources", 0) for c in candidates if not c.get("watchdog")), default=0)
    ceiling = (WATCHDOG_AI_OVERRIDE_OUTLETS if watch[0].get("watchdog_ai")
               else WATCHDOG_OVERRIDE_RATIO * max(watch[0].get("sources", 0), 1))
    if rival >= ceiling:
        print(f"  watchdog: '{watch[0]['headline'][:56]}' held back — a {rival}-outlet story dominates")
        return candidates
    if candidates[0] is not watch[0]:
        print(f"  watchdog: leading with '{watch[0]['headline'][:56]}' "
              f"({watch[0].get('sources', 0)} outlet(s))")
    return watch + [c for c in candidates if not c.get("watchdog")]
def apply_lead(clusters: list[dict]) -> list[dict]:
    """Choose the lead (clusters[0]): the first fresh, non-ceremonial cluster in the ranked race,
    watchdog news first.

    There is no topic gate — the locality gate has already run in build() and `clusters` is
    coverage-sorted, so any Jaipur event can lead. Two editorial rules order the candidates:
    accountability news outranks better-covered ordinary news unless the latter dominates
    (prefer_watchdog), and feel-good or PR items never lead at all. Which SOURCE's angle and tone the
    write-up adopts is still the AI's call inside the chosen story (see the Groq prompt), as is the
    "जवाबदेही के सवाल" critique.

    - Only a FRESH cluster can lead — archive-only backfill items seed the timeline but never lead.
    - Ceremonial/feel-good and corporate-PR items are demoted so a photo-op never leads.
    - With nothing fresh at all the list comes back empty and build() keeps the last good page.

    Returns the clusters reordered with the chosen lead first, or [] when nothing fresh qualifies."""
    if not clusters:
        return []
    fresh = prefer_watchdog(lead_candidates(clusters))
    if not fresh:
        return []  # nothing fresh at all — build() keeps the last good page
    lead = fresh[0]
    return [lead] + [c for c in clusters if c is not lead]
def lead_signals(cluster: dict, archive: dict, now: datetime) -> dict:
    """What one candidate looks like right now, for the AI editor to weigh (see groq_editor).

    This is what turns a one-shot "which story holds power to account?" classifier into an editor
    that can also answer "…and should it lead RIGHT NOW?". Every value is derived, not guessed:

    - `age_h`        — hours since the newest article. Freshness.
    - `outlets`      — distinct outlets covering it. Breadth.
    - `new_6h`       — archived points filed in the last six hours. This is the "is it still moving?"
                       signal, and the agreed stand-in for "most searched": there is no search-volume
                       feed anywhere in this pipeline, and coverage ACCELERATION is the observable
                       that actually tracks a story blowing up.
    LEAD HISTORY IS DELIBERATELY ABSENT. This used to also carry `led_h_ago`, `held_h` and
    `new_since_led`, so the model could make the rotation call itself — which put TWO owners on one
    decision, and the model was not one of them: four consecutive llama runs answered `#0` with the
    stamps in front of them, and on 2 Aug gpt-oss re-picked a story that had led 3.4h earlier with
    zero new reports. Rotation is now enforced in code (event_block_reason, reached through
    rotate_lead), so restating it here would only give a second, weaker owner. What is left is the
    question code does NOT answer — which of the stories that already passed the beat gate is most
    alive right now.

    Hours are rounded to keep the prompt cheap."""
    stories = matching_stories(archive, cluster)
    newest = max((i["published"] for i in cluster["items"]), default=now)
    points = [p for s in stories for p in s.get("points", [])]

    six_h_ago = (now - timedelta(hours=6)).isoformat()
    return {
        "age_h": round(max((now - newest).total_seconds() / 3600, 0.0), 1),
        "outlets": cluster.get("sources", 0),
        "new_6h": sum(1 for p in points if (p.get("iso") or "") > six_h_ago),
        "watchdog_kw": bool(cluster.get("watchdog")),
    }
def lead_block_reason(story: dict | None, now: datetime,
                      cooldown: float = LEAD_COOLDOWN_HOURS) -> str:
    """Why this story may not lead right now — "" when it may.

    A story carries two lead stamps (set by mark_lead): `led_since`, the start of its CURRENT
    unbroken run at the top, present only while it is the lead; and `last_led`, the last time it led
    at all. So a story is blocked either because it has held the slot too long, or because it was
    demoted too recently. `cooldown` is the rest period to apply — callers pass the shorter
    LEAD_DOMINANT_COOLDOWN_HOURS for a story out-covering its rivals (see rotate_lead). The tenure
    cap is deliberately NOT relaxed for those: see the LEAD_DOMINANT_RATIO note."""
    if not story:
        return ""  # brand-new story — never blocked
    led_since = story.get("led_since")
    if led_since:
        held = _hours_since(led_since, now)
        if held >= LEAD_MAX_HOURS:
            return f"has led for {held:.1f}h (cap {LEAD_MAX_HOURS:.0f}h)"
        return ""
    last_led = story.get("last_led")
    if last_led:
        rest = _hours_since(last_led, now)
        if rest < cooldown:
            return f"led {rest:.1f}h ago (cooldown {cooldown:.0f}h)"
    return ""
def event_block_reason(stories: list[dict], now: datetime,
                       cooldown: float = LEAD_COOLDOWN_HOURS) -> str:
    """The strictest lead_block_reason across every archived row of ONE event — "" only when all of
    them may lead.

    The archive holds a story per cluster, and one event can occupy several rows (see merge_events):
    on 30 Jul the NSUI protest held five, of which only the one carrying `led_since` was blocked when
    its 6h tenure expired. The other four had never led, so they answered "brand-new story — never
    blocked" and the same news retook the front page with a fresh clock — the tenure cap did nothing
    for nine hours. Judging the EVENT, not the row, is what closes that."""
    for story in stories:
        reason = lead_block_reason(story, now, cooldown)
        if reason:
            return reason
    return ""
def lead_dominates(clusters: list[dict], i: int) -> bool:
    """True when clusters[i] out-covers every OTHER cluster by LEAD_DOMINANT_RATIO distinct outlets.

    Used ONLY to shorten a story's cooldown, never to extend its tenure. The distinction matters:
    measured against the real archive this test is not a reliable "is it genuinely big?" signal — the
    Metro story scored 12 outlets to the next-best 5 and would pass, despite all 12 covering a single
    ceremony. Coverage breadth tracks how re-reportable an event is, not how much is still happening.
    So it is only trusted with the bounded decision (how fast may this return?), where a wrong answer
    costs a few hours of front-page share rather than days of a frozen page."""
    rival = max((c.get("sources", 0) for j, c in enumerate(clusters) if j != i), default=0)
    return clusters[i].get("sources", 0) >= LEAD_DOMINANT_RATIO * max(rival, 1)
def rotate_lead(clusters: list[dict], archive: dict, now: datetime) -> list[dict]:
    """Move the highest-ranked cluster that is not serving out a tenure cap or cooldown to the front.

    `clusters` arrives already ranked and lead-gated by apply_lead(); this only enforces rotation, so
    the promoted cluster is still the most-covered fresh non-ceremonial story among those eligible —
    and only clusters that could lead are considered (lead_candidates), because promoting a stale one
    makes build() abort without publishing anything. A story that DOMINATES its rivals serves a
    shorter cooldown (see LEAD_DOMINANT_RATIO), so a genuine multi-day event reclaims the top slot
    quickly instead of alternating evenly with a minor one — while still yielding often enough that
    the page visibly changes. Tenure and cooldown are judged per EVENT (event_block_reason), so a
    capped story cannot come straight back as one of its own fragments. If EVERY candidate is blocked
    the order is left untouched — a repeated headline beats an empty front page, and the caller still
    refreshes the "अंतिम जाँच" stamp."""
    if len(clusters) < 2:
        return clusters
    # Same ordering apply_lead used, so a demoted watchdog lead is replaced by the next watchdog
    # story rather than by crime for the length of its cooldown.
    eligible = prefer_watchdog(lead_candidates(clusters))
    for i, cl in enumerate(eligible):
        rest = LEAD_DOMINANT_COOLDOWN_HOURS if lead_dominates(eligible, i) else LEAD_COOLDOWN_HOURS
        reason = event_block_reason(matching_stories(archive, cl), now, rest)
        if not reason:
            if i:
                print(f"  lead rotation: promoting rank #{i} to lead")
            return [cl] + [c for c in clusters if c is not cl]
        if i == 0:
            print(f"  lead rotation: top story {reason} — looking for another")
    print("  lead rotation: every candidate is capped or cooling down — keeping the current lead")
    return clusters
def mark_lead(archive: dict, stories: list[dict], now: datetime) -> None:
    """Record that this EVENT is leading this run: start the tenure clock on every archived row of it
    that isn't already running, and end it everywhere else. Called once the lead is final (after
    enrichment), so the stamps track what was actually published. Stamping the whole event — not just
    the row ingest matched — is what makes the tenure cap survive an event that occupies several rows;
    they then cool down together instead of relaying the same story back to the front page."""
    leading = {id(s) for s in stories}
    for s in archive.get("stories", []):
        if id(s) in leading:
            continue
        if s.pop("led_since", None):
            # This story is being DEMOTED right now. Its rest has to start here, not at `last_led`:
            # that stamp is the last run in which it was re-published, and the runs are hours apart,
            # so a story that was live on the page until this very moment would already read as
            # rested. Observed: demoted at 16:40 having last led at 13:28, the 2h dominant cooldown
            # was "already served" and it retook the front page on the next run.
            s["last_led"] = now.isoformat()
    for s in stories:
        s.setdefault("led_since", now.isoformat())
        s["last_led"] = now.isoformat()
