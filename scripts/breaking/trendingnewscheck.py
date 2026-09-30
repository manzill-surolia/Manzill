"""Is a story being actively reported right now — and is the running story trending?

Two questions, answered in two places:

* `trend(cluster)` is the measurement, for any candidate: how many reports and
  distinct outlets it has inside TREND_WINDOW_HOURS, whether its last three hours
  are busier or quieter than the six before, and whether both Hindi and English
  outlets carry it. It is deterministic arithmetic over `Cluster`, and it is
  what the orchestrator's `trend_check` tool returns.

* `decide(...)` is the verdict on the story the page is already running:
  trending = yes (keep following it and publishing its developments) or no
  (fresher accountability news should lead). The AI editor gives its own answer
  (`lead_trending`); this combines it with the code's trend and repetition
  checks. The AI is primary. Code informs it, stands in for it when it gives no
  answer, and overrides it in exactly one case: the AI says "still trending"
  about a story that has led for LEAD_HARD_HOURS with nothing new reported. That
  is how the constables story was re-published as a "continuation" at 48 hours
  old, and a 61-hour front page is what it cost.

There is deliberately no fixed age cap. A story that is genuinely developing —
an arrest, a suspension, a court order, a protest — keeps the page for as long
as it keeps developing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from . import config
from .cluster import Cluster
from .hindi import is_devanagari
from .util import now_utc

# The comparison window for momentum: the last three hours against the six
# before them, so a story's current pickup is measured against its own recent
# past rather than against a fixed bar.
_RECENT_HOURS = 3
_PRIOR_HOURS = 9


@dataclass
class Trend:
    reports_recent: int          # inside the last _RECENT_HOURS
    reports_window: int          # inside TREND_WINDOW_HOURS
    outlets_window: int          # distinct outlets inside TREND_WINDOW_HOURS
    momentum: str                # rising | steady | fading | quiet
    both_languages: bool
    hours_since_last: float | None
    trending: bool

    def as_dict(self) -> dict:
        return asdict(self)

    def label(self) -> str:
        """One compact line for the orchestrator's slate."""
        parts = [f"trending={'yes' if self.trending else 'no'}",
                 f"{self.reports_window} reports/{config.TREND_WINDOW_HOURS}h",
                 f"{self.outlets_window} outlets/{config.TREND_WINDOW_HOURS}h",
                 self.momentum]
        if self.both_languages:
            parts.append("hi+en")
        return " · ".join(parts)


def _age(item, ref, new_keys) -> float | None:
    """Hours since the item was published. An undated item first seen this run
    counts as brand new — the same rule Cluster.is_current applies, without which
    an undated Google News item would read as never reported at all."""
    if item.published is not None:
        return item.age_hours(ref)
    if new_keys and item.key in new_keys:
        return 0.0
    return None


def trend(cluster: Cluster, *, ref=None, new_keys=None) -> Trend:
    ref = ref or now_utc()
    window = config.TREND_WINDOW_HOURS
    recent = prior = in_window = 0
    outlets: set[str] = set()
    languages: set[str] = set()
    ages: list[float] = []
    for item in cluster.items:
        age = _age(item, ref, new_keys)
        if age is None:
            continue
        ages.append(age)
        if age <= _RECENT_HOURS:
            recent += 1
        elif age <= _PRIOR_HOURS:
            prior += 1
        if age <= window:
            in_window += 1
            if item.outlet.strip():
                outlets.add(item.outlet.strip())
            languages.add("hi" if is_devanagari(item.title) else "en")

    # Reports per three hours now, against the same rate over the six before.
    before = prior / ((_PRIOR_HOURS - _RECENT_HOURS) / _RECENT_HOURS)
    if not recent and not prior:
        momentum = "quiet"
    elif recent > before:
        momentum = "rising"
    elif recent < before:
        momentum = "fading"
    else:
        momentum = "steady"

    active = (len(outlets) >= config.TREND_MIN_OUTLETS
              or in_window >= config.TREND_MIN_REPORTS)
    return Trend(
        reports_recent=recent,
        reports_window=in_window,
        outlets_window=len(outlets),
        momentum=momentum,
        both_languages=languages == {"hi", "en"},
        hours_since_last=round(min(ages), 1) if ages else None,
        trending=active and momentum in ("rising", "steady"),
    )


def code_verdict(lead_trend: Trend | None, repetition) -> tuple[bool | None, str]:
    """The code's own answer to "is the running story still trending?".

    Developing beats busy: a new development reported by one outlet is the story
    moving, and ten outlets re-telling yesterday's facts is not. Activity only
    decides when the new reports cannot be read against the page — which is the
    case when every one of them is in English.
    """
    if repetition is None:
        return None, "no running story"
    if repetition.repeating is True:
        return False, repetition.reason
    if repetition.repeating is False:
        return True, repetition.reason
    if lead_trend is None:
        return False, "no current reporting on the running story"
    return lead_trend.trending, (f"only English reports to compare; activity says "
                                 f"{'trending' if lead_trend.trending else 'not trending'}")


def decide(lead_trend: Trend | None, repetition, ai: bool | None,
           hours_led: float | None) -> tuple[bool | None, str]:
    """Final trending = yes / no for the running story: AI judgement plus tools.

    Returns (verdict, reason). None only when there is no running story at all.
    """
    code, why = code_verdict(lead_trend, repetition)
    if code is None and ai is None:
        return None, "no running story and no AI verdict"
    if ai is None:
        return code, f"no AI verdict — code check: {why}"
    if code is None or ai == code:
        return ai, f"AI and code agree ({why})" if code is not None else "AI verdict"
    if ai and not code:
        if hours_led is not None and hours_led >= config.LEAD_HARD_HOURS:
            return False, (f"AI said trending, but nothing new after "
                           f"{hours_led:.0f}h on the page ({why}) — code veto")
        return True, f"AI said trending; code disagrees ({why}) but the story is young"
    return False, f"AI said not trending; code disagrees ({why}) — AI stands"
