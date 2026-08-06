"""Run state: the memory that turns hourly snapshots into a developing story.

`data/state.json` is committed on every run. Without it each hour would rewrite
the page from scratch and the घटनाक्रम timeline — the thing that makes the page
read as live coverage rather than as a feed — would reset every hour.

Two rules carry most of the weight:

* A settled timeline step never re-dates itself. Its `at` and `date_label` are
  written once. Otherwise every hour would rewrite every row, the page diff
  would be pure noise, and a two-day-old development would keep claiming to have
  happened this morning.
* The model states a preference for what should lead; `should_rollover` decides.
  A model asked "what is the biggest story" will happily answer with the same
  story for the fifth hour running even when nothing new has been reported.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta

from . import config
from .hindi import fold_words, is_devanagari
from .util import iso, jaccard, keywords, normalize, now_utc, parse_iso, sha

SCHEMA = 1


def empty_state() -> dict:
    return {
        "schema": SCHEMA,
        "render_version": config.RENDER_VERSION,
        "generated_at": None,
        "checked_at": None,
        "feed_hash": "",
        "models": {"ids": [], "fetched_at": None},
        "lead": None,
        "other_stories": [],
        "seen": {},
        "story_log": [],
        "feed_health": {},
        "last_snapshot_date": None,
    }


def load(path=None) -> dict:
    path = path or config.STATE_PATH
    if not path.exists():
        return empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return empty_state()
    if not isinstance(state, dict) or state.get("schema") != SCHEMA:
        return empty_state()
    base = empty_state()
    base.update(state)
    return base


def save(state: dict, path=None) -> None:
    path = path or config.STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")


# --------------------------------------------------------------------------- #
# Timeline
# --------------------------------------------------------------------------- #
def development_key(text: str) -> str:
    return sha(normalize(text)[:64])


def merge_developments(stored: list[dict], fresh: list[dict], *,
                       cap: int = config.TIMELINE_MAX) -> list[dict]:
    """Fold this run's developments into the accumulated timeline."""
    by_key = {d["key"]: dict(d) for d in stored if d.get("key")}

    for entry in fresh:
        key = entry.get("key") or development_key(entry.get("text", ""))
        existing = by_key.get(key)
        if existing:
            # Refresh the wording and pick up a source we did not have, but
            # leave `at` and `date_label` alone — this step already happened.
            existing["text"] = entry.get("text") or existing["text"]
            existing["source_hi"] = existing.get("source_hi") or entry.get("source_hi", "")
        else:
            entry = dict(entry)
            entry["key"] = key
            by_key[key] = entry

    points = list(by_key.values())
    points.sort(key=lambda d: parse_iso(d.get("at")) or datetime.min.replace(
        tzinfo=now_utc().tzinfo), reverse=True)

    points = _drop_outliers(points)
    points = _collapse_restatements(points)
    return _downsample(points, cap)


def _contained(a: set[str], b: set[str]) -> float:
    """Overlap as a fraction of the smaller vocabulary, or 0 when too thin to say.

    Containment over a handful of words is not evidence of anything: a two-word
    step is fully "contained" in every longer step that happens to use both, so
    without the floor the shortest row on the page folds into a neighbour.
    """
    if min(len(a), len(b)) < config.DEVELOPMENT_MIN_TERMS:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _collapse_restatements(points: list[dict]) -> list[dict]:
    """Fold re-worded tellings of one development into a single step.

    `development_key` only catches an exact restatement, so the same fact
    reported again in fresh words accumulated as a separate row — four versions
    of one police statement in a fourteen-row timeline.

    Matching is transitive on purpose. A terse first report and a much fuller
    later one often do not resemble each other directly, but both resemble the
    middle telling, so a chain links them where a single comparison would not.

    The **earliest** dated telling wins the row. Its timestamp is the honest
    answer to "when was this first reported", and it is the one the rest of the
    page has already settled around; a later row only donates a source line the
    winner was missing.
    """
    if len(points) < 2:
        return points

    vocab = [keywords(p.get("text", "")) for p in points]
    parent = list(range(len(points)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            if _contained(vocab[i], vocab[j]) >= config.DEVELOPMENT_SIM:
                parent[find(i)] = find(j)

    groups: dict[int, list[int]] = {}
    for index in range(len(points)):
        groups.setdefault(find(index), []).append(index)

    keep: list[int] = []
    for members in groups.values():
        # `points` is newest-first, so the last member is the earliest telling —
        # but an undated point sorts to the bottom without being old, so prefer a
        # real timestamp over position.
        dated = [i for i in members if parse_iso(points[i].get("at"))]
        winner = (min(dated, key=lambda i: parse_iso(points[i]["at"]))
                  if dated else members[-1])
        for index in members:
            if not points[winner].get("source_hi") and points[index].get("source_hi"):
                points[winner]["source_hi"] = points[index]["source_hi"]
        keep.append(winner)
    return [points[index] for index in sorted(keep)]


def _drop_outliers(points: list[dict]) -> list[dict]:
    """A point far older than the newest is background from another story."""
    stamps = [parse_iso(p.get("at")) for p in points]
    stamps = [s for s in stamps if s]
    if not stamps:
        return points
    cutoff = max(stamps) - timedelta(days=config.ARC_SPAN_DAYS)
    out = []
    for point in points:
        at = parse_iso(point.get("at"))
        if at is None or at >= cutoff:
            out.append(point)
    return out


# A run of identical ordinal labels ("जाँच के दौरान" three times over) reads a
# little like padding, and an earlier version of this file capped them. That was
# the wrong trade: the cap dropped whole sourced developments to fix a purely
# cosmetic repetition. Losing reported content is strictly worse than a
# repetitive <time> label, so every point that earns its place now keeps it.


def _downsample(points: list[dict], cap: int) -> list[dict]:
    """Keep the newest points in full, then thin older ones evenly.

    Plain truncation would turn a week-long arc into "the last 14 hours" and
    throw away the origin of the story, which is the part readers arriving late
    actually need.
    """
    if len(points) <= cap:
        return points
    head = points[:config.TIMELINE_RECENT]
    tail = points[config.TIMELINE_RECENT:]
    slots = cap - len(head)
    if slots <= 0:
        return head[:cap]
    step = len(tail) / slots
    thinned = [tail[min(len(tail) - 1, int(i * step))] for i in range(slots)]
    seen, unique = set(), []
    for point in thinned:
        if point["key"] not in seen:
            seen.add(point["key"])
            unique.append(point)
    return head + unique


# --------------------------------------------------------------------------- #
# Rollover
# --------------------------------------------------------------------------- #
def _mostly_devanagari(words: set[str]) -> bool:
    return sum(1 for w in words if is_devanagari(w)) * 2 > len(words)


def is_continuation(lead: dict | None, new_words) -> bool:
    """True when `new_words` is the same running story as `lead`, by content.

    Cross-day identity cannot rely on the cluster id (its 14-word hash drifts as
    the vocabulary shifts) so it is decided by distinctive-word overlap: a
    Jaccard at/above the threshold, or a large absolute overlap for the case
    where one day's report is much wordier than the other.

    Raw overlap is blind across scripts, and this page reads both: the hour an
    English outlet's report wins the cluster, a story that has been led in Hindi
    all day shares literally no word with its own stored vocabulary. That is not
    a new story, but it used to read as one — and taking it as one threw away the
    accumulated timeline. So when (and only when) the two vocabularies are in
    different scripts and share no raw word, they are compared again as phonetic
    skeletons. A same-script comparison never reaches that branch.
    """
    stored = set(lead.get("words") or []) if lead else set()
    fresh = set(new_words or [])
    if not stored or not fresh:
        return False
    if jaccard(stored, fresh) >= config.CONTINUATION_SIM:
        return True
    if len(stored & fresh) >= config.CONTINUATION_OVERLAP:
        return True
    if stored & fresh or _mostly_devanagari(stored) == _mostly_devanagari(fresh):
        return False
    return (len(fold_words(stored) & fold_words(fresh))
            >= config.CONTINUATION_CROSS_OVERLAP)


def should_rollover(lead: dict | None, new_id: str, new_severity: int, *,
                    now: datetime | None = None,
                    new_words=None, new_general: bool = False,
                    declared_continuation: bool | None = None) -> tuple[bool, str]:
    """Decide whether `new_id` takes over the front page.

    `new_words` is the candidate cluster's distinctive vocabulary; when it names
    the same running story as the current lead the page holds (and keeps its
    accumulated timeline) no matter how old the lead is — an ongoing story does
    not "age out" while it is still being reported. Continuation is only reached
    for a candidate the caller has already confirmed is *current* (see
    pipeline.choose's freshness filter), so a genuinely dead story cannot ride
    the continuation path.

    `declared_continuation` is the editor pass's own answer to "is this the story
    the page is already on?". It is the more reliable signal of the two — the
    editor reads the headlines, so it recognises a story across a language switch
    that no amount of token comparison can — but it is only advisory here: it can
    hold a lead that is continuing, never make a filler lead sticky.
    """
    if not lead:
        return True, "no current lead"

    # A filler (general) lead is a placeholder between accountability events and
    # is never sticky: it yields to any accountability story the run selected, and
    # to a different filler, but the same filler may keep building its timeline.
    if lead.get("general"):
        if new_general and (lead.get("id") == new_id
                            or is_continuation(lead, new_words)):
            return False, "filler continues"
        return True, ("filler yields to an accountability story"
                      if not new_general else "filler yields to fresher news")

    if lead.get("id") == new_id:
        return False, "same story"
    if declared_continuation:
        return False, "continuation of the same story — the editor said so"
    if is_continuation(lead, new_words):
        return False, "continuation of the same story"

    now = now or now_utc()
    started = parse_iso(lead.get("started_at"))
    newest = parse_iso(lead.get("newest_evidence_at")) or started
    age = (now - started).total_seconds() / 3600 if started else 1e9
    quiet = (now - newest).total_seconds() / 3600 if newest else 1e9
    severity = int(lead.get("severity") or 0)

    if new_severity >= severity + config.SEVERITY_JUMP:
        return True, f"severity {new_severity} beats {severity}"
    if age >= config.LEAD_HARD_HOURS:
        return True, f"current lead is {age:.0f}h old"
    if quiet >= config.LEAD_STALE_HOURS:
        return True, f"no new reporting for {quiet:.0f}h"
    if age >= config.LEAD_MAX_HOURS:
        return True, f"current lead led for {age:.0f}h"
    return False, (f"current lead held: {age:.1f}h old, last report "
                   f"{quiet:.1f}h ago, severity {severity} vs {new_severity}")


def retire_lead(state: dict, now: datetime | None = None) -> None:
    lead = state.get("lead")
    if not lead:
        return
    now = now or now_utc()
    state.setdefault("story_log", []).insert(0, {
        "id": lead.get("id"),
        "headline": lead.get("headline"),
        "beat": lead.get("beat"),
        "severity": lead.get("severity"),
        "led_from": lead.get("started_at"),
        "led_to": iso(now),
        # Kept so a rollover is recoverable. Deciding that a story has ended is a
        # judgement made on one hour's feeds, and it is sometimes wrong; when the
        # same story comes back an hour later, `recover_developments` hands its
        # timeline back rather than restarting the arc from this morning.
        "developments": copy.deepcopy(lead.get("developments") or []),
        "words": list(lead.get("words") or []),
    })
    prune_story_log(state, now)


def recover_developments(state: dict, *, new_id: str, new_words=None,
                         now: datetime | None = None) -> list[dict]:
    """The retired timeline of `new_id`'s story, when it is one we just retired.

    Returns [] for a genuinely new story, which is the old behaviour. Nothing
    downstream needs to trust this: `merge_developments` dedups by key,
    `_drop_outliers` discards anything that is not part of this arc, and the cap
    still applies — so a wrong guess costs a stale row, not a wrong page.
    """
    now = now or now_utc()
    cutoff = now - timedelta(days=config.ARC_SPAN_DAYS)
    for entry in state.get("story_log") or []:
        points = entry.get("developments")
        if not points:
            continue
        led_to = parse_iso(entry.get("led_to"))
        if led_to and led_to < cutoff:
            continue
        if entry.get("id") == new_id or is_continuation(entry, new_words):
            return copy.deepcopy(points)
    return []


# --------------------------------------------------------------------------- #
# Pruning
# --------------------------------------------------------------------------- #
def prune_seen(state: dict, now: datetime | None = None) -> None:
    now = now or now_utc()
    cutoff = now - timedelta(days=config.SEEN_RETENTION_DAYS)
    state["seen"] = {
        key: stamp for key, stamp in (state.get("seen") or {}).items()
        if (parse_iso(stamp) or now) >= cutoff
    }


def prune_story_log(state: dict, now: datetime | None = None) -> None:
    """Age out the log, and strip the recovery payload off all but the newest few.

    `state.json` is committed on every hourly run, so the log has to stay cheap:
    a 30-day headline history is nearly free, fourteen timeline steps per entry
    is not. Only stories that could still plausibly come back — inside the arc
    window, and recent enough to be near the top of the log — keep theirs.
    """
    now = now or now_utc()
    cutoff = now - timedelta(days=config.STORY_LOG_DAYS)
    recoverable = now - timedelta(days=config.ARC_SPAN_DAYS)
    log = [entry for entry in (state.get("story_log") or [])
           if (parse_iso(entry.get("led_to")) or now) >= cutoff][:120]
    for position, entry in enumerate(log):
        led_to = parse_iso(entry.get("led_to"))
        if position < config.RECOVERABLE_ARCS and (led_to is None
                                                   or led_to >= recoverable):
            continue
        entry.pop("developments", None)
        entry.pop("words", None)
    state["story_log"] = log


def mark_seen(state: dict, items, now: datetime | None = None) -> int:
    """Record item keys, returning how many were new this run."""
    now = now or now_utc()
    seen = state.setdefault("seen", {})
    fresh = 0
    for item in items:
        if item.key not in seen:
            seen[item.key] = iso(now)
            fresh += 1
    return fresh


def feed_hash(items) -> str:
    return sha(*sorted(item.key for item in items), length=16)


def is_quiet(state: dict, items, *, now: datetime | None = None) -> tuple[bool, str]:
    """True when nothing has changed and the current lead is still fresh.

    This is the cost control that makes an hourly cadence affordable: on a quiet
    hour the run costs one feed sweep and zero Groq calls.
    """
    lead = state.get("lead")
    if not lead:
        return False, "no lead yet"
    if lead.get("general"):
        # The page is on filler between accountability events. Re-evaluate every
        # run — never bank a quiet hour — so a real story reclaims the lead the
        # moment it surfaces, even if the feed hash looks unchanged.
        return False, "on filler — actively checking for an accountability story"
    if state.get("render_version") != config.RENDER_VERSION:
        return False, "render version changed"
    if state.get("feed_hash") != feed_hash(items):
        return False, "feeds changed"
    generated = parse_iso(state.get("generated_at"))
    if generated is None:
        return False, "never generated"
    age = ((now or now_utc()) - generated).total_seconds() / 3600
    if age >= config.MAX_STALE_HOURS:
        return False, f"page is {age:.1f}h old"
    return True, f"no feed change and the page is {age:.1f}h old"


def snapshot_lead(state: dict) -> dict:
    return copy.deepcopy(state.get("lead") or {})
