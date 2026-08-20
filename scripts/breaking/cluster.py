"""Group feed items into events.

Cheap, deterministic keyword clustering runs first so the editor pass sees ~40
candidate *events* rather than ~300 near-duplicate headlines. The editor may
then repartition them (it can match a Hindi headline to its English twin, which
token overlap cannot), and `apply_partition` folds that answer back in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config
from .feeds import Item
from .util import jaccard, now_utc, sha

# Two headlines about the same event share most of their distinctive words.
# Tuned deliberately low-ish: over-merging is visible and correctable by the
# editor pass, whereas under-merging silently splits a story's evidence in half.
MERGE_THRESHOLD = 0.34

# Jaccard alone under-merges when one item carries a summary and the other does
# not, because the longer vocabulary drags the union up: two reports of the same
# ACB trap scored 0.30 with *nine* distinctive words in common. Containment
# catches that case, and the absolute-overlap floor is what stops it from
# merging a short headline into everything it shares two stopwords with.
CONTAIN_THRESHOLD = 0.50
CONTAIN_MIN_WORDS = 4


def similarity(a: set[str], b: set[str]) -> float:
    """Blended similarity: Jaccard, or containment when the overlap is
    substantial in absolute terms. Returns a Jaccard-comparable number."""
    score = jaccard(a, b)
    overlap = len(a & b)
    if overlap >= CONTAIN_MIN_WORDS and min(len(a), len(b)):
        containment = overlap / min(len(a), len(b))
        if containment >= CONTAIN_THRESHOLD:
            return max(score, MERGE_THRESHOLD)
    return score


@dataclass
class Cluster:
    items: list[Item] = field(default_factory=list)

    @property
    def lead(self) -> Item:
        """The item that best represents the cluster: newest, then richest."""
        return sorted(
            self.items,
            key=lambda i: (i.published or now_utc().replace(year=1970),
                           bool(i.summary), len(i.title)),
            reverse=True,
        )[0]

    @property
    def id(self) -> str:
        """Stable across runs as long as the story's vocabulary is stable, so a
        continuing story keeps its identity between hourly runs."""
        return sha(" ".join(sorted(self.words)[:14]))

    @property
    def words(self) -> set[str]:
        out: set[str] = set()
        for item in self.items:
            out |= item.words
        return out

    @property
    def outlets(self) -> list[str]:
        seen: list[str] = []
        for item in self.items:
            name = item.outlet.strip()
            if name and name not in seen:
                seen.append(name)
        return seen

    @property
    def newest(self):
        stamps = [i.published for i in self.items if i.published]
        return max(stamps) if stamps else None

    @property
    def archival_only(self) -> bool:
        return all(i.archival for i in self.items)

    def fresh_count(self, hours: float, ref=None) -> int:
        ref = ref or now_utc()
        return sum(1 for i in self.items
                   if i.published and i.age_hours(ref) <= hours)

    def is_current(self, hours: float, new_keys=None, ref=None) -> bool:
        """True when the story is still being reported and may therefore LEAD.

        Either a dated item inside the freshness window, or an item first seen
        this run — the second clause is what keeps an undated Google News item
        (which `fresh_count` cannot date) from being wrongly treated as stale.
        """
        if self.fresh_count(hours, ref):
            return True
        keys = new_keys or ()
        return any(i.key in keys for i in self.items)


def build(items: list[Item]) -> list[Cluster]:
    """Single-pass agglomeration against each cluster's accumulated vocabulary."""
    clusters: list[Cluster] = []
    # Newest first, so a cluster's identity is anchored to its freshest item.
    ordered = sorted(items,
                     key=lambda i: (i.published is not None, i.published or now_utc()),
                     reverse=True)
    for item in ordered:
        target = None
        best = MERGE_THRESHOLD
        for cluster in clusters:
            score = similarity(item.words, cluster.words)
            if score >= best:
                best, target = score, cluster
        if target is None:
            clusters.append(Cluster(items=[item]))
        else:
            target.items.append(item)
    return clusters


def rank(clusters: list[Cluster], scorer) -> list[Cluster]:
    """Order clusters by accountability score, then corroboration, then recency.

    Used where the *score* is the point: the heuristic pick during a Groq
    outage, and ordering an already-qualified set. It is NOT how the editor's
    slate is built — see rank_for_slate.
    """
    def key(cluster: Cluster):
        return (scorer(cluster),
                len(cluster.outlets),
                cluster.newest or now_utc().replace(year=1970))
    return sorted(clusters, key=key, reverse=True)


def rank_for_slate(clusters: list[Cluster], *, ref=None) -> list[Cluster]:
    """Order clusters as "today's local news", for the editor pass to read.

    Ranking the slate by accountability score — which is what building it with
    `rank` did — meant the keyword table decided what the model was allowed to
    consider. A protest march whose headline used "हल्लाबोल" and "पैदल मार्च",
    neither of which the table knew, scored 0 out of ~575 items and never
    appeared in the top 40. The editorial judgement was the scorer's, not the
    editor's, and nothing in the log said so.

    So the slate is built for COVERAGE instead: local first, then whatever is
    most actively being reported right now. The accountability score still
    travels alongside each candidate as a signal (score.signals), and the model
    is free to weigh it — but it no longer decides who is on the ballot.
    """
    from .score import is_local              # local: score imports this module
    ref = ref or now_utc()
    floor = ref.replace(year=1970)

    def key(cluster: Cluster):
        local = any(is_local(f"{i.title} {i.summary}") for i in cluster.items)
        return (local,
                not cluster.archival_only,   # background never outranks live news
                cluster.fresh_count(6, ref),
                len(cluster.outlets),
                cluster.newest or floor)
    return sorted(clusters, key=key, reverse=True)


def _as_index(value) -> int | None:
    """A candidate index, or None. Accepts the numeric strings a loosely typed
    schema lets through ("3"), rejects bools (which are ints in Python) and
    anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _group_members(group) -> list:
    """The raw members of one editor group: a nested array, or a string of them.

    The schema asks for a nested array and `_as_index` already coerces the
    numeric strings a loose schema lets through. What it could not read was a
    whole group arriving as ONE string — `"0,3"` instead of `[0, 3]` — which is
    a shape models reach for once the editor pass has fallen back to plain
    json_object mode and no schema is constraining the answer at all. Silently
    dropping the group cost the regrouping for that run.

    Digit runs are extracted rather than split on a separator, so `"[0, 3]"` and
    `"0 and 3"` read the same as `"0,3"`. Candidate indices are never negative,
    so nothing is lost by ignoring everything that is not a digit.
    """
    if isinstance(group, str):
        return re.findall(r"\d+", group)
    if isinstance(group, list):
        return group
    return []


def apply_partition(clusters: list[Cluster], groups: list) -> list[Cluster]:
    """Re-partition `clusters` per the editor's `groups`, e.g. ["0,3", "1", "2,9"].

    Malformed input is ignored rather than fatal — an editor that returns
    nonsense should cost us the regrouping, not the run. Any index the editor
    forgot keeps its original cluster.
    """
    if not groups:
        return clusters
    merged: list[Cluster] = []
    claimed: set[int] = set()
    for group in groups:
        # Dedupe *within* the group as well as across groups: a model that
        # answers [[0,0,0]] must not clone cluster 0 three times into the same
        # event, which would triple its evidence and its apparent corroboration.
        wanted: list[int] = []
        for raw in _group_members(group):
            i = _as_index(raw)
            if i is None:
                continue
            if 0 <= i < len(clusters) and i not in claimed and i not in wanted:
                wanted.append(i)
        picked = [clusters[i] for i in wanted]
        if not picked:
            continue
        claimed.update(wanted)
        combined = Cluster(items=[])
        for cluster in picked:
            combined.items.extend(cluster.items)
        merged.append(combined)
    for index, cluster in enumerate(clusters):
        if index not in claimed:
            merged.append(cluster)
    return merged


def evidence_for(cluster: Cluster, *, limit: int = config.MAX_EVIDENCE,
                 max_age_days: int = config.ENRICH_MAX_AGE_DAYS) -> list[Item]:
    """The items handed to the writer pass, newest first.

    The age bound is what stops a month-old article being welded into a live
    story and putting a stale date on a page headed "लाइव".
    """
    ref = now_utc()
    cutoff = max_age_days * 24
    usable = [i for i in cluster.items
              if i.published is None or i.age_hours(ref) <= cutoff]
    usable = usable or list(cluster.items)
    usable.sort(key=lambda i: (i.published is not None, i.published or ref),
                reverse=True)
    return usable[:limit]
