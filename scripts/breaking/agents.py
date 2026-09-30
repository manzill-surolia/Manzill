"""The harness's AI agents: the orchestrator and the fixer.

The pipeline (pipeline.Runner) is the harness: it fetches, clusters, runs the
tools, enforces the gates and the deadline, and publishes. The agents are the
judgement inside it, and each one is a Groq call through groqclient — same
pacing, key failover, schema fallback and `valid=` rejection as every other
pass.

* **Orchestrator** — the editor pass, extended. It reads the slate (each line
  already carrying the pre-run trend signals and CURRENT LEAD / ALREADY LED
  tags) and the running story's status, may spend ONE round calling the local
  tools in tools.py, then decides: a shortlist of up to three stories, and
  whether the running story is still trending. At most two model calls.

* **Writer** — unchanged, in pipeline.compose.

* **Fixer** — when validation rejects a writer draft, the fixer is shown only
  what failed (validate.diagnose) and returns patches for exactly that. The
  patched draft goes back through validate_story in full; the fixer is never
  trusted, only given the chance to repair.

* **Recheck** — the existing second-opinion pass (pipeline._recheck), unchanged.

Budget: every call on the free tier waits MIN_CALL_GAP_SECONDS for its own
minute, so each optional call asks `can_call()` first (see
pipeline.Runner.can_call) and the run degrades to fewer calls, never to a
timeout.
"""

from __future__ import annotations

from . import config, prompts, tools, validate


class Orchestrator:
    """Pick the lead (and a shortlist), and judge the running story."""

    def __init__(self, groq, *, state: dict, log=print, can_call=lambda: True):
        self.groq = groq
        self.state = state
        self.log = log
        self.can_call = can_call
        self.steps = 0
        self.tool_results: list[dict] = []

    def run(self, ctx: tools.Context, pairs) -> dict | None:
        """The normalized decision, or None when no usable answer came back.

        None means "unavailable" — an outage or a malformed answer — which the
        pipeline routes to the heuristic pick, never reads as "nothing
        qualifies". A decline is an answer, and comes back as one.
        """
        lead = ctx.lead
        headline = (lead or {}).get("headline") or ""
        block = prompts.lead_block(tools.lead_status(ctx)) if lead else ""
        user = prompts.editor_user(pairs, headline, tags=tools.slate_tags(ctx),
                                   lead_block=block)
        model = self.groq.resolve_model(config.EDITOR_MODELS,
                                        cached=self.state.get("models"))
        answer = self._chat("editor", model, user, prompts.valid_orchestrator_answer)
        self.steps = 1
        if answer is None:
            return None

        if prompts.is_tool_request(answer):
            self.tool_results = tools.run_calls(ctx, answer.get("calls"))
            called = ", ".join(f"{r.get('tool')}({(r.get('args') or {}).get('index', '')})"
                               for r in self.tool_results) or "none"
            self.log(f"  editor: tool round — {called}")
            if not self.can_call():
                self.log("  editor: no time left for the decision step")
                return None
            answer = self._chat("editor-decide", model,
                                prompts.editor_followup_user(user, self.tool_results),
                                prompts.valid_decision)
            self.steps = 2
            if answer is None:
                return None
        return prompts.normalize_decision(answer)

    def _chat(self, name: str, model: str, user: str, valid):
        return self.groq.chat(
            name=name, model=model, system=prompts.EDITOR_SYSTEM, user=user,
            schema=prompts.EDITOR_SCHEMA, max_tokens=config.EDITOR_MAX_TOKENS,
            temperature=config.EDITOR_TEMPERATURE, valid=valid)


class Fixer:
    """Repair only what failed in a writer draft."""

    def __init__(self, groq, *, log=print):
        self.groq = groq
        self.log = log

    def repair(self, payload, evidence, others, *, model: str, history=None):
        """(story, report, diagnosis). story is None when it could not be
        repaired; report is None when the fixer was not called or did not answer."""
        diag = validate.diagnose(payload, evidence, others, history=history)
        if not diag.fixable:
            return None, None, diag
        self.log(f"  fixer: repairing — {diag.summary()}")
        headline = str((payload or {}).get("lead_headline") or "")
        fix = self.groq.chat(
            name="fixer", model=model, system=prompts.FIXER_SYSTEM,
            user=prompts.fixer_user(diag, evidence, headline),
            schema=prompts.FIXER_SCHEMA, max_tokens=prompts.FIXER_MAX_TOKENS,
            temperature=config.WRITER_TEMPERATURE)
        if fix is None:
            return None, None, diag
        patched = validate.apply_fix(payload, fix, diag)
        story, report = validate.validate_story(patched, evidence, others,
                                                history=history)
        return story, report, diag
