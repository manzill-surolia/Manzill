"""Is /breaking stuck on one story? The answer check_breaking_health.py prints.

"Stuck" is not "old". A story the editor keeps confirming as trending, and
keeps developing, may lead for days; that is the page following a developing
story, which is its job. Stuck is the page leading the same story for
STALE_ALERT_HOURS while the runs in that time kept trying to replace it — a
rollover the validator would not let through, a not-trending verdict with
nothing to put in its place. That is what happened to the constables story
between 28 and 30 Sep, and it was invisible because every run exited 0.

The evidence comes from the run ledger (state["run_log"]). State written before
the ledger existed has none, so the phantom story_log entries that failed
rollovers used to leave behind — the running story logged as retired while it
was still the page — are counted as the same evidence.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from . import config
from .hindi import hindi_datetime
from .util import now_utc, parse_iso, truncate


@dataclass
class Health:
    stuck: bool
    hours_led: float | None
    lines: list[str] = field(default_factory=list)


def _attempts(run: dict) -> bool:
    """Did this run try to move the page and fail?"""
    trend = run.get("trend") or {}
    if run.get("outcome") == "kept" and (run.get("rejections") or run.get("tried")):
        return True
    return run.get("outcome") == "kept" and trend.get("final") is False


def check(state: dict, *, now=None, runs: int = 12) -> Health:
    now = now or now_utc()
    lead = state.get("lead") or {}
    if not lead.get("headline"):
        return Health(False, None, ["no story on the page yet"])

    started = parse_iso(lead.get("started_at"))
    hours_led = (now - started).total_seconds() / 3600 if started else None
    generated = parse_iso(state.get("generated_at"))
    lines = [f"lead: {truncate(lead['headline'], 110)}"]
    if started:
        lines.append(f"  on the page since {hindi_datetime(started)} "
                     f"— {hours_led:.0f}h")
    if generated:
        lines.append(f"  last written {hindi_datetime(generated)} "
                     f"— {(now - generated).total_seconds() / 3600:.0f}h ago")

    ledger = [r for r in (state.get("run_log") or []) if isinstance(r, dict)]
    since = [r for r in ledger
             if started is None or (parse_iso(r.get("at")) or now) >= started]
    failed = [r for r in since if _attempts(r)]

    # Before the ledger: every failed rollover logged the live story as retired.
    phantoms = [e for e in (state.get("story_log") or [])
                if lead.get("started_at") and e.get("led_from") == lead.get("started_at")]

    if ledger:
        lines.append(f"\nlast {min(runs, len(ledger))} run(s), newest first:")
        for run in ledger[:runs]:
            trend = run.get("trend") or {}
            verdict = {True: "yes", False: "no"}.get(trend.get("final"), "—")
            lines.append(f"  {run.get('at', '?')[:16]}  {run.get('outcome', '?'):<9} "
                         f"trend={verdict:<3} calls={run.get('calls', 0)} "
                         f"{truncate(run.get('reason') or '', 90)}")
    if phantoms:
        lines.append(f"\n{len(phantoms)} rollover attempt(s) failed on this story "
                     "before the run ledger existed (story_log):")
        for entry in phantoms[:8]:
            lines.append(f"  gave way at {entry.get('led_to', '?')[:16]} — "
                         "and stayed on the page")

    reasons = Counter()
    for run in since:
        for rejection in run.get("rejections") or []:
            reasons[truncate(rejection.get("reason") or "?", 70)] += 1
    if reasons:
        lines.append("\nrejections since this story took the page:")
        lines += [f"  {count}× {reason}" for reason, count in reasons.most_common(6)]

    attempts = len(failed) + len(phantoms)
    stuck = (hours_led is not None and hours_led >= config.STALE_ALERT_HOURS
             and attempts > 0)
    verdict = ("STUCK" if stuck else "ok")
    lines.append(f"\n{verdict}: {hours_led or 0:.0f}h on the page, {attempts} failed "
                 f"attempt(s) to move on (alert at {config.STALE_ALERT_HOURS}h "
                 "with at least one)")
    return Health(stuck, hours_led, lines)
