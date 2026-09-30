"""Does new reporting add anything the page has not already published?

The repetition half of the trending decision (see trendingnewscheck.decide), and
the orchestrator's `repetition_check` and `recently_led` tools.

* `for_lead(lead, clusters)` takes the story the page is running and asks what
  this hour's reporting on it adds. New reports that carry a development word
  the page has not used yet (a suspension, an FIR, a court order, a protest) are
  the story developing. New reports that only re-tell the published facts — a
  second outlet running the same incident a day later — are repetition, and a
  front page built on repetition is how /breaking showed the same constables
  story for three days.

* `recently_led(cluster, state)` asks whether a candidate is a story the page
  already led and retired in the last RECENTLY_LED_DAYS, so the orchestrator
  sees "ALREADY LED 26 सितंबर" beside it and does not re-lead yesterday's story
  unless it has something new.

* `running_cluster(items, lead)` is the pipeline's "is there new reporting on
  the running story?" test, moved here from pipeline.py so that one module owns
  the question of what counts as the same story being reported again.

Text comparisons run only over Devanagari reports. The page is Hindi, so an
English report shares no words with it whatever it says; when every new report
is English, `repeating` is None and the decision falls back to activity.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import timedelta

from . import cluster as clustering, config, store
from .hindi import hindi_date, is_devanagari
from .score import matched_terms
from .util import keywords, now_utc, parse_iso, truncate


@dataclass
class Repetition:
    new_reports: int
    new_outlets: list[str] = field(default_factory=list)
    new_headlines: list[str] = field(default_factory=list)
    new_facts: list[str] = field(default_factory=list)
    novelty: float | None = None
    last_published: list[str] = field(default_factory=list)
    repeating: bool | None = None
    reason: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def development_terms(text: str) -> set[str]:
    """Development vocabulary in `text`: the scorer's tables plus the action
    and development markers. One definition, shared with score.py."""
    found = matched_terms(text)
    found.update(m for m in config.ACTION_MARKERS if m in (text or ""))
    found.update(m for m in config.DEVELOPMENT_MARKERS if m in (text or ""))
    return found


def published_text(lead: dict) -> str:
    """Everything the page has already said about the running story."""
    parts = [lead.get("headline") or "", lead.get("analysis") or "",
             lead.get("what_next") or ""]
    for point in lead.get("developments") or []:
        parts.append(str((point or {}).get("text") or ""))
    for fact in lead.get("key_facts") or []:
        parts.append(str(fact.get("text") if isinstance(fact, dict) else fact))
    return " ".join(parts)


def find_running(clusters, lead: dict | None):
    """This run's cluster for the running story, whether or not it is new."""
    if not lead:
        return None
    matches = [c for c in clusters if store.is_continuation(lead, c.words)]
    if not matches:
        return None
    return max(matches, key=lambda c: (len(c.items), c.newest or now_utc()))


def running_cluster(items, lead: dict):
    """The cluster that is this run's NEW reporting on the stored lead, if any.

    Identity comes from store.is_continuation — the same distinctive-word
    overlap (and cross-script fold) that decides rollover — so "the same story"
    means one thing across the whole package. A match whose newest report the
    page has already seen is not new reporting, and returns None: rewriting the
    page with the evidence it already published would churn the timeline for
    nothing.
    """
    running = find_running(clustering.build(items), lead)
    if running is None:
        return None
    newest = running.newest
    known = parse_iso(lead.get("newest_evidence_at"))
    if newest is None or (known is not None and newest <= known):
        return None
    return running


def for_lead(lead: dict | None, clusters, *, now=None,
             running=None) -> Repetition | None:
    """What this hour's reporting on the running story adds. None with no lead.

    `running` is the cluster the orchestrator itself identified as the current
    lead, when it did. Pass it: word overlap misses the same story told with
    different spellings and vocabulary ("कॉन्स्टेबल सस्पेंड" against a lead that
    wrote "कांस्टेबलों … लॉकअप"), and a miss here reads as "nothing new" — which
    after a day on the page is a veto of the AI's correct call.
    """
    if not lead or not lead.get("headline"):
        return None
    now = now or now_utc()
    last = [truncate(str((p or {}).get("text") or ""), 140)
            for p in (lead.get("developments") or [])[:3]]
    running = running if running is not None else find_running(clusters, lead)
    known = parse_iso(lead.get("newest_evidence_at"))
    fresh = [] if running is None else [
        i for i in running.items
        if i.published is not None and (known is None or i.published > known)]
    fresh.sort(key=lambda i: i.published, reverse=True)

    outlets: list[str] = []
    for item in fresh:
        name = item.outlet_hi or item.outlet.strip()
        if name and name not in outlets:
            outlets.append(name)
    rep = Repetition(new_reports=len(fresh), new_outlets=outlets,
                     new_headlines=[truncate(i.title, 110) for i in fresh[:5]],
                     last_published=last)
    if not fresh:
        rep.repeating = True
        rep.reason = "no new reports since the page last published"
        return rep

    said = published_text(lead)
    hindi = [i for i in fresh if is_devanagari(i.title)]
    if not hindi:
        rep.reason = f"{len(fresh)} new report(s), all in English"
        return rep                                  # repeating stays None

    new_text = " ".join(f"{i.title} {i.summary}" for i in hindi)
    rep.new_facts = sorted(development_terms(new_text) - development_terms(said))
    fresh_words = keywords(new_text, limit=60)
    if fresh_words:
        unseen = fresh_words - keywords(said, limit=400)
        rep.novelty = round(len(unseen) / len(fresh_words), 2)

    if rep.new_facts:
        rep.repeating = False
        rep.reason = f"new development: {', '.join(rep.new_facts[:4])}"
    elif rep.novelty is not None and rep.novelty >= config.REPEAT_NOVELTY:
        rep.repeating = False
        rep.reason = f"new reporting adds new detail (novelty {rep.novelty})"
    else:
        rep.repeating = True
        rep.reason = (f"{len(fresh)} new report(s) re-tell what is already "
                      f"published (novelty {rep.novelty})")
    return rep


def recently_led(cluster, state: dict, *, lead: dict | None = None,
                 now=None) -> dict | None:
    """The retired story `cluster` repeats, if the page led it recently.

    Returns {"date": "26 सितंबर", "headline": ...} or None. The running story
    itself is never "recently led" — it is the current lead.
    """
    now = now or now_utc()
    if lead and (store.is_continuation(lead, cluster.words)
                 or lead.get("id") == cluster.id):
        return None
    since = now - timedelta(days=config.RECENTLY_LED_DAYS)
    entry = store.find_logged(state, new_id=cluster.id, new_words=cluster.words,
                              since=since)
    if entry is None:
        return None
    if lead and entry.get("id") == lead.get("id"):
        return None
    led_to = parse_iso(entry.get("led_to"))
    return {"date": hindi_date(led_to, year=False) if led_to else "",
            "headline": truncate(entry.get("headline") or "", 110)}
