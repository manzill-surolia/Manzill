"""The tools the orchestrator agent can call.

Each tool is local, deterministic Python over this run's clusters and state —
no network, no model — so a call costs nothing but the tokens its result adds to
the next orchestrator step. That is the budget that matters: every AI call on the
free tier waits MIN_CALL_GAP_SECONDS for its own minute, so results are kept
compact and a step may ask for several tools at once.

The protocol (see agents.Orchestrator): the model answers
    {"action": "tools", "calls": [{"tool": "trend_check", "args": {"index": 3}}, ...]}
and receives, in its next step, one result per call. Nothing here raises on bad
input from the model: an unknown tool, a missing argument or an out-of-range
index comes back as {"error": ...}, which the model can read and route around.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from . import newsrepetitioncheck, trendingnewscheck
from .util import now_utc, parse_iso, truncate

MAX_CALLS_PER_STEP = 4
_MAX_HEADLINES = 8


@dataclass
class Context:
    """What the tools can see: this run's slate, the running story, the state."""
    slate: list
    state: dict
    clusters: list = field(default_factory=list)
    now: datetime = field(default_factory=now_utc)
    new_keys: set | None = None

    @property
    def lead(self) -> dict | None:
        lead = self.state.get("lead") or None
        return lead if lead and lead.get("headline") else None

    def hours_led(self) -> float | None:
        lead = self.lead
        started = parse_iso((lead or {}).get("started_at"))
        if not started:
            return None
        return round((self.now - started).total_seconds() / 3600, 1)

    def running(self):
        return newsrepetitioncheck.find_running(self.clusters or self.slate,
                                                self.lead)


def _cluster(ctx: Context, args: dict):
    raw = args.get("index")
    if isinstance(raw, bool):
        return None, {"error": "index must be an integer"}
    try:
        index = int(str(raw).strip())
    except (TypeError, ValueError):
        return None, {"error": "index must be an integer"}
    if not 0 <= index < len(ctx.slate):
        return None, {"error": f"index {index} is not on the slate "
                               f"(0-{len(ctx.slate) - 1})"}
    return ctx.slate[index], None


def trend_check(ctx: Context, **args) -> dict:
    cluster, error = _cluster(ctx, args)
    if error:
        return error
    return trendingnewscheck.trend(cluster, ref=ctx.now,
                                   new_keys=ctx.new_keys).as_dict()


def repetition_check(ctx: Context, **args) -> dict:
    """For the running story: what new reports add. For any other candidate:
    whether the page already led it recently."""
    cluster, error = _cluster(ctx, args)
    if error:
        return error
    lead = ctx.lead
    if lead and newsrepetitioncheck.find_running([cluster], lead) is not None:
        rep = newsrepetitioncheck.for_lead(lead, [cluster], now=ctx.now)
        return {"is_current_lead": True, **(rep.as_dict() if rep else {})}
    seen = newsrepetitioncheck.recently_led(cluster, ctx.state, lead=lead,
                                            now=ctx.now)
    return {"is_current_lead": False, "already_led": seen}


def recently_led(ctx: Context, **args) -> dict:
    cluster, error = _cluster(ctx, args)
    if error:
        return error
    return {"already_led": newsrepetitioncheck.recently_led(
        cluster, ctx.state, lead=ctx.lead, now=ctx.now)}


def read_headlines(ctx: Context, **args) -> dict:
    """Every headline in the candidate, newest first — the slate shows one."""
    cluster, error = _cluster(ctx, args)
    if error:
        return error
    items = sorted(cluster.items, key=lambda i: i.age_hours(ctx.now))
    return {"headlines": [
        {"title": truncate(i.title, 110),
         "outlet": i.outlet_hi or i.outlet,
         "hours_ago": None if i.published is None else round(i.age_hours(ctx.now), 1)}
        for i in items[:_MAX_HEADLINES]],
        "total": len(cluster.items)}


def lead_status(ctx: Context, **_args) -> dict:
    """The running story: how long it has led, how active it is, what is new."""
    lead = ctx.lead
    if not lead:
        return {"current_lead": None}
    running = ctx.running()
    trend = (trendingnewscheck.trend(running, ref=ctx.now, new_keys=ctx.new_keys)
             if running is not None else None)
    rep = newsrepetitioncheck.for_lead(lead, ctx.clusters or ctx.slate, now=ctx.now)
    return {
        "headline": truncate(lead.get("headline") or "", 140),
        "hours_led": ctx.hours_led(),
        "trend": trend.as_dict() if trend else None,
        "repetition": rep.as_dict() if rep else None,
    }


@dataclass(frozen=True)
class Tool:
    description: str
    args: tuple[str, ...]
    fn: object


TOOLS: dict[str, Tool] = {
    "trend_check": Tool(
        "reports and outlets in the last 6h, momentum (rising/steady/fading), "
        "trending yes/no", ("index",), trend_check),
    "repetition_check": Tool(
        "for the current lead: what new reports add that the page has not "
        "published; for any other story: whether the page already led it",
        ("index",), repetition_check),
    "recently_led": Tool(
        "whether the page led and retired this story in the last 3 days",
        ("index",), recently_led),
    "read_headlines": Tool(
        "every headline in the story, newest first, with outlet and age",
        ("index",), read_headlines),
    "lead_status": Tool(
        "the current lead: hours led, trend, new reports and new facts since "
        "the page last published", (), lead_status),
}


def describe() -> str:
    """The tool list as the orchestrator prompt shows it."""
    lines = []
    for name, tool in TOOLS.items():
        signature = ", ".join(tool.args)
        lines.append(f"  {name}({signature}) — {tool.description}")
    return "\n".join(lines)


def run(ctx: Context, name, args=None) -> dict:
    tool = TOOLS.get(str(name or ""))
    if tool is None:
        return {"error": f"unknown tool {name!r}; available: {', '.join(TOOLS)}"}
    if not isinstance(args, dict):
        args = {}
    try:
        return tool.fn(ctx, **{k: v for k, v in args.items() if k in tool.args})
    except Exception as exc:                        # noqa: BLE001 - model input
        return {"error": f"{type(exc).__name__}: {truncate(str(exc), 80)}"}


def run_calls(ctx: Context, calls) -> list[dict]:
    """Run up to MAX_CALLS_PER_STEP calls from one orchestrator step."""
    out = []
    for call in (calls if isinstance(calls, list) else [])[:MAX_CALLS_PER_STEP]:
        if not isinstance(call, dict):
            out.append({"call": call, "result": {"error": "call must be an object"}})
            continue
        name = call.get("tool") or call.get("name")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        out.append({"tool": name, "args": args, "result": run(ctx, name, args)})
    return out


def slate_tags(ctx: Context) -> dict[int, str]:
    """Per-candidate tags pre-run for the first step: CURRENT LEAD / ALREADY LED."""
    tags: dict[int, str] = {}
    lead = ctx.lead
    for index, cluster in enumerate(ctx.slate):
        if lead and newsrepetitioncheck.find_running([cluster], lead) is not None:
            tags[index] = "← CURRENT LEAD"
            continue
        seen = newsrepetitioncheck.recently_led(cluster, ctx.state, lead=lead,
                                                now=ctx.now)
        if seen:
            tags[index] = f"ALREADY LED {seen['date']}"
    return tags
