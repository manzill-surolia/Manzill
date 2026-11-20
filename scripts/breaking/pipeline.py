"""The run itself: feeds → editor → writer → validation → state → pages.

Every exit path either publishes a page that passed the contract check, or
leaves the previous page exactly as it was with a refreshed "अंतिम जाँच" stamp.
There is no third outcome — the page never goes blank, never goes half-written,
and never regresses.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import (agents, cluster as clustering, config, contract, feeds,
               groqclient, newsrepetitioncheck, ogcard, prompts, related, render,
               score, store, syndicate, tools, trendingnewscheck, validate)
from .hindi import is_hindi_only, timeline_label
from .util import iso, now_utc, parse_iso, truncate


@dataclass
class Outcome:
    published: bool
    reason: str
    wrote: list[str]


@dataclass
class Verdict:
    """What one editorial pass concluded.

    `outcome` is "picked", "declined" (a working model looked and said nothing
    here is against the state) or "unavailable" (no usable answer came back).
    `pick` is set only for "picked".
    """
    outcome: str
    pick: tuple | None = None
    alternates: list = field(default_factory=list)   # the rest of the shortlist
    answer: dict | None = None


class Runner:
    def __init__(self, *, out_root: Path | None = None, offline_dir: str | None = None,
                 groq_fixtures: str | None = None, log=print):
        self.out = Path(out_root) if out_root else config.ROOT
        self.offline_dir = offline_dir
        self.log = log
        # A run redirected with --out must not write state back into the repo,
        # or a dry run would silently move the real story forward. It still
        # *reads* the repo's state, so a preview shows the true next step.
        self.state_path = (config.STATE_PATH if self.out == config.ROOT
                           else self.out / "state.json")
        self.state = store.load()
        self.groq = groqclient.GroqClient(log=log, fixtures=groq_fixtures)
        self.now = now_utc()
        self._t0 = time.monotonic()
        # The agents share the runner's Groq client, so stubbing
        # runner.groq.chat reaches them too; choose() re-points the
        # orchestrator at runner.state in case it was replaced.
        self.orchestrator = agents.Orchestrator(self.groq, state=self.state,
                                                log=log, can_call=self.can_call)
        self.fixer = agents.Fixer(self.groq, log=log)
        self.new_keys = None
        self.alternates: list = []
        self.lead_trending: bool | None = None
        # What this run tried and why it did or did not publish — the run
        # ledger (state["run_log"]) is written from this.
        self.notes: dict = {"rejections": [], "tried": [], "trend": None}

    # ------------------------------------------------------------------ paths
    def path(self, *parts: str) -> Path:
        return self.out.joinpath(*parts)

    def write(self, relative: str, text: str, wrote: list[str]) -> None:
        target = self.path(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        wrote.append(relative)

    def archive_days(self) -> list:
        """The published dated pages, for संबंधित खबरें and the footer sitemap.

        A run redirected with --out (a dry run, the offline preview) starts from
        a tree with no snapshots in it; it reads the repo's archive instead, the
        same way it reads the repo's state, so the preview shows what the real
        page would link to.
        """
        days = syndicate.scan_archive(self.path("breaking"))
        if not days and self.out != config.ROOT:
            days = syndicate.scan_archive(config.BREAKING_DIR)
        return days

    def refresh_live_sitemap(self, wrote: list[str]) -> None:
        """Bring the live page's footer sitemap up to date without re-rendering.

        A story can keep the page for days, and the daily snapshot adds a dated
        page under it each noon; this keeps the sitemap listing every one.
        """
        path = self.path("breaking", "index.html")
        if not path.exists():
            return
        html = path.read_text(encoding="utf-8")
        updated = render.refresh_sitemap(html, self.archive_days())
        if updated is None:
            self.log("  no <!--SITEMAP--> anchor in the live page — sitemap "
                     "left as it is")
        elif updated != html:
            path.write_text(updated, encoding="utf-8")
            if "breaking/index.html" not in wrote:
                wrote.append("breaking/index.html")

    def refresh_dated_pages(self, wrote: list[str]) -> None:
        """Bring every dated page's संबंधित खबरें and sitemap up to date.

        A dated page links to related days on both sides of it, so a follow-up
        published today belongs on the page of the case it follows; and its
        sitemap lists its own month, which fills in day by day. Only those two
        anchored blocks are rewritten (render.refresh_page_blocks), and only
        pages whose blocks actually changed are written, so a quiet day touches
        nothing. Each page is read as its own lead: its headline and its meta
        description, the same text the live page compares with.
        """
        days = syndicate.scan_archive(self.path("breaking"))
        for day in days:
            path = self.path("breaking", *day.slug.split("/"), "index.html")
            html = path.read_text(encoding="utf-8", errors="replace")
            topic, cards = related.pick({"headline": day.headline,
                                         "analysis": day.description},
                                        days, page_slug=day.slug)
            updated = render.refresh_page_blocks(html, related_cards=cards,
                                                 related_topic=topic,
                                                 days=days, month_of=day.slug)
            if updated is None:
                self.log(f"  breaking/{day.slug}: no </main> or <footer> — left as it is")
            elif updated != html:
                path.write_text(updated, encoding="utf-8")
                wrote.append(f"breaking/{day.slug}/index.html")

    # ------------------------------------------------------------------ feeds
    def gather(self) -> tuple[list[feeds.Item], dict]:
        specs, _ = feeds.load_registry()
        if self.offline_dir:
            return self._offline(specs)
        health = self.state.setdefault("feed_health", {})
        items, summary = feeds.fetch_all(specs, health=health, log=self.log)
        for feed_id, tier, status, count in summary["rows"]:
            if status != "ok" or count == 0:
                self.log(f"    {feed_id:<18} {tier:<7} {status} ({count})")
        self.log(f"  feeds: core {summary['core_ok']} ok / "
                 f"{summary['core_fail']} failed, outlets "
                 f"{summary['outlet_ok']} ok / {summary['outlet_fail']} failed, "
                 f"{summary['skipped']} parked")
        return items, summary

    def _offline(self, specs) -> tuple[list[feeds.Item], dict]:
        directory = Path(self.offline_dir)
        items: list[feeds.Item] = []
        rows = []
        for path in sorted(directory.glob("*.xml")):
            parsed = feeds.parse_rss(path.read_bytes(), feed_id=path.stem,
                                     lang="hi", outlet="")
            items.extend(parsed)
            rows.append((path.stem, "core", "ok", len(parsed)))
        # Fixture pubDates are fixed points in time, but every currency window
        # is relative to now, so left alone the whole set ages out and the
        # offline build quietly stops exercising the publish path — it takes the
        # keep-last-page branch and writes nothing. Slide the set forward,
        # keeping the spacing between items.
        newest = max((i.published for i in items if i.published), default=None)
        if newest:
            shift = self.now - timedelta(minutes=30) - newest
            for entry in items:
                if entry.published:
                    entry.published += shift
        self.log(f"  feeds: offline — {len(rows)} fixture file(s), {len(items)} items")
        return items, {"core_ok": len(rows), "core_fail": 0, "outlet_ok": 0,
                       "outlet_fail": 0, "skipped": 0, "rows": rows}

    def probe(self) -> int:
        """Report every registered feed's reachability. Writes nothing."""
        specs, _ = feeds.load_registry()
        self.log(f"Probing {len(specs)} feed(s)\n")
        dead = 0
        for spec in specs:
            try:
                blob = feeds.http_get(spec.url)
                parsed = feeds.parse_rss(blob, feed_id=spec.id, lang=spec.lang,
                                         outlet=spec.outlet)
                first = truncate(parsed[0].title, 70) if parsed else "—"
                status = "ok " if parsed else "EMPTY"
                if not parsed:
                    dead += 1
                self.log(f"  {status} {spec.id:<20} {spec.tier:<7} "
                         f"{len(parsed):>3} items  {first}")
            except Exception as exc:
                dead += 1
                detail = getattr(exc, "status", type(exc).__name__)
                self.log(f"  FAIL {spec.id:<20} {spec.tier:<7} {detail}  {spec.url}")
        self.log(f"\n{dead} of {len(specs)} feed(s) returned nothing usable.")
        return 0

    # ----------------------------------------------------------------- budget
    def time_left(self) -> float:
        return config.RUN_DEADLINE_SECONDS - (time.monotonic() - self._t0)

    def can_call(self) -> bool:
        """Room for one more optional AI call: its rate-limit gap plus the call.

        The first editor and writer calls never ask — they are the run. Every
        call the harness adds on top (the tool round's decision step, the fixer,
        a second shortlist candidate, the tail pass) asks first, so a slow run
        spends fewer calls instead of hitting the workflow's timeout.
        """
        need = config.MIN_CALL_GAP_SECONDS + config.CALL_SECONDS_ESTIMATE
        left = self.time_left()
        if left >= need:
            return True
        self.log(f"  deadline: {max(0.0, left):.0f}s left of "
                 f"{config.RUN_DEADLINE_SECONDS}s — no further AI calls this run")
        return False

    def _reject(self, stage: str, reason: str, sentence: str = "") -> None:
        self.notes["rejections"].append({"stage": stage, "reason": truncate(reason, 160),
                                         "sentence": truncate(sentence or "", 200)})

    def _ledger(self, outcome: str, reason: str) -> None:
        """Record this run in state["run_log"] — written on every exit path."""
        lead = self.state.get("lead") or {}
        store.record_run(self.state, {
            "at": iso(self.now),
            "outcome": outcome,
            "reason": truncate(reason, 200),
            "lead_id": lead.get("id"),
            "lead": truncate(lead.get("headline") or "", 90),
            "trend": self.notes.get("trend"),
            "tried": self.notes["tried"][:4],
            "rejections": self.notes["rejections"][:4],
            "calls": getattr(self.groq, "calls", 0),
            "seconds": round(time.monotonic() - self._t0),
        })

    # ----------------------------------------------------------------- select
    def _pairs(self, slate):
        return [(c, score.signals(c, ref=self.now, new_keys=self.new_keys))
                for c in slate]

    def _ask(self, *, name: str, system: str, user: str):
        model = self.groq.resolve_model(config.EDITOR_MODELS,
                                        cached=self.state.get("models"))
        return self.groq.chat(
            name=name, model=model, system=system, user=user,
            schema=prompts.EDITOR_SCHEMA, max_tokens=config.EDITOR_MAX_TOKENS,
            temperature=config.EDITOR_TEMPERATURE,
            valid=prompts.valid_orchestrator_answer)

    def _decide(self, *, name: str, system: str, user: str, slate,
                current_headline: str = "") -> Verdict:
        """Run one single-step editorial pass over `slate` and read its answer."""
        return self._verdict(self._ask(name=name, system=system, user=user),
                             name=name, slate=slate,
                             current_headline=current_headline)

    def _verdict(self, answer, *, name: str, slate,
                 current_headline: str = "") -> Verdict:
        """Read an editorial answer into a Verdict.

        Three outcomes, and keeping them apart is the whole point of this
        method. "unavailable" means Groq gave us nothing usable — an outage, a
        rate limit, or an answer malformed enough that the `valid=` predicate
        rejected it. "declined" means a model that was working looked at these
        stories and said none of them is against the state. They used to be the
        same code path, so a 400 on the response_format parameter read as an
        editorial verdict and the page led with a press release for 21 runs.
        """
        if answer is None or prompts.is_tool_request(answer):
            return Verdict("unavailable")
        answer = prompts.normalize_decision(answer)

        # valid_editor_answer has already guaranteed these coerce.
        index = int(str(answer.get("index")).strip())
        beat = str(answer.get("beat") or "").strip() or "—"
        severity = int(float(str(answer.get("severity") or 0).strip() or 0))
        why = truncate(str(answer.get("why") or ""), 160)

        # The gate is the editor's own answer, not a label lookup. `beat` is
        # free text now and decides nothing; a model that picks a story and
        # calls the beat "spa raid" is still answering the question.
        if not answer.get("against_state") or index == -1 \
                or severity < config.MIN_SEVERITY:
            self.log(f"  {name}: nothing here is against the government "
                     f"and / or system [{beat}/{severity}] {why}")
            return Verdict("declined", answer=answer)

        regrouped = clustering.apply_partition(slate, answer.get("groups") or [])

        def locate(i):
            # The partition may have merged the chosen cluster into another, so
            # find whichever group now contains that headline.
            wanted = slate[i].lead.key
            return next((c for c in regrouped
                         if any(it.key == wanted for it in c.items)), None)

        if not 0 <= index < len(slate):
            self.log(f"  {name}: index {index} is out of range — taking the "
                     "top-ranked story instead")
            lead = regrouped[0]
        else:
            lead = locate(index) or regrouped[0]

        # The hard bars (score.barred). A government meeting, summit or MoU is
        # the state advertising itself; a court stay on a film is entertainment
        # news; a Gurugram civic order is another state's news. None of them
        # leads this page whatever the model decided — the model is being asked
        # to find the story against the state, not to be trusted about what
        # counts as one. Treated as a decline so the run goes on to look again
        # rather than giving up.
        bar = score.barred(lead)
        if bar:
            self.log(f"  {name}: picked {bar} — rejecting "
                     f"“{truncate(lead.lead.title, 70)}”")
            return Verdict("declined", answer=answer)

        continues = (bool(answer.get("continues_lead"))
                     if current_headline else None)
        # "Continues the current lead" is believed only when the content does
        # not rule it out. It decides more than the rollover: the trend check
        # reads the picked cluster as the running story's latest reporting, so
        # on 16 Nov a film stay's "कोर्ट, नोटिस" read as new developments of
        # the Dholpur shooting it shared no word with, and the film went up
        # under the shooting's timeline.
        running = self.state.get("lead")
        if continues and not store.continuation_plausible(running, lead.words):
            self.log(f"  {name}: said the pick continues the current lead, but "
                     "they share no words — treating it as a different story")
            continues = False
        self.log(f"  {name}: #{index} [{beat}/{severity}] {why}"
                 f"{' — continues the current lead' if continues else ''}")

        # The rest of the shortlist: the stories the attempt ladder falls back
        # to when the pick's write-up cannot be validated. Each passes the same
        # PR bar; none is ever the pick again under another index.
        alternates = []
        for i in answer.get("shortlist", [])[1:]:
            if not 0 <= i < len(slate):
                continue
            alt = locate(i)
            if alt is None or alt is lead or any(alt is a[0] for a in alternates) \
                    or score.barred(alt):
                continue
            alternates.append((alt, [c for c in regrouped if c is not alt],
                               score.cluster_beat(alt) or beat, severity,
                               f"shortlist: {truncate(alt.lead.title, 70)}", False))
        if alternates:
            self.log(f"  {name}: shortlist fallbacks — "
                     + "; ".join(truncate(a[0].lead.title, 50) for a in alternates))
        others = [c for c in regrouped if c is not lead]
        return Verdict("picked", (lead, others, beat, severity, why, continues),
                       alternates=alternates, answer=answer)

    def _recheck(self, current: list, seen: list, *, exclude=None):
        """The double-check. Run only when a working editor said "nothing here".

        A full day of news in a state capital with nothing against the
        government in it is a strong claim, so it is tested once before the page
        acts on it — and tested against the stories the first pass was NOT
        shown, because re-reading the same slate is a re-roll, not a check.
        `exclude` drops the running story when it has been judged not trending:
        the recheck is then looking for what should replace it.
        """
        seen_ids = {id(c) for c in seen}
        ranked = [c for c in clustering.rank_for_slate(current, ref=self.now)
                  if not (exclude and exclude(c))]
        unseen = [c for c in ranked if id(c) not in seen_ids]
        # Unseen stories first, because new material is what makes this a check
        # rather than a re-roll. But the pass runs either way: on a normal day
        # the whole current set fits in one slate, and "the editor already read
        # these" is not a reason to accept "there is nothing against the
        # government in Jaipur today" without asking twice. The second ask is
        # not the same ask — RECHECK_SYSTEM lowers the bar to the quiet forms a
        # pass holding out for a scandal scrolls past.
        slate = (unseen + [c for c in ranked if id(c) in seen_ids]
                 )[:config.RECHECK_CANDIDATES]
        if not slate:
            return None
        self.log(f"  recheck: looking again at {len(slate)} storie(s) "
                 f"({len(unseen[:config.RECHECK_CANDIDATES])} the editor pass "
                 "never saw)")
        verdict = self._decide(name="recheck", system=prompts.RECHECK_SYSTEM,
                               user=prompts.recheck_user(self._pairs(slate)),
                               slate=slate)
        self.alternates = verdict.alternates
        return verdict.pick

    def _heuristic(self, current: list):
        """The editorial line during a Groq outage, expressed as arithmetic.

        This is the only thing holding the line when no model answers, so it
        enforces the gate in code: the story has to score, it has to be on a
        beat, it has to name a public body — accountability vocabulary with
        nobody to hold to account is a private dispute — and it must not be a
        press release. Failing any of those, the page keeps its current story
        rather than reaching for a softer one.
        """
        ranked = clustering.rank(current, score.score_cluster)
        lead = ranked[0]
        heuristic = score.score_cluster(lead)
        beat = score.cluster_beat(lead)
        if heuristic < config.HEURISTIC_FLOOR or beat is None:
            self.log(f"  no editor answer and the best heuristic score is "
                     f"{heuristic} — keeping the current story")
            return None
        if not score.has_institution(lead):
            self.log("  no editor answer and the best candidate names no public "
                     "body — keeping the current story")
            return None
        bar = score.barred(lead)
        if bar:
            self.log(f"  no editor answer and the best candidate is {bar} — "
                     "keeping the current story")
            return None
        severity = max(config.MIN_SEVERITY, min(10, heuristic // 10))
        self.log(f"  no editor answer — falling back to the heuristic pick "
                 f"[{beat}/{severity}] (score {heuristic})")
        return lead, ranked[1:], beat, severity, "heuristic selection", None

    def _judge_trend(self, ctx: tools.Context, verdict: Verdict, answer) -> None:
        """Trending = yes / no for the running story: the AI's verdict plus tools.

        The editor re-picking the running story as a continuation is its vote
        that the story is still trending, when it gave no explicit lead_trending
        — the same reading the pipeline always gave that answer. When it did
        re-pick it, its cluster is the one the repetition check reads, because
        word overlap misses the same story respelled.
        """
        self.lead_trending = None
        lead = ctx.lead
        if not lead:
            return
        decided = prompts.normalize_decision(answer) if isinstance(answer, dict) else {}
        ai = decided.get("lead_trending") if isinstance(decided, dict) else None
        running = None
        if verdict.outcome == "picked" and verdict.pick[5]:
            running = verdict.pick[0]
            if ai is None:
                ai = True
        if running is None:
            running = ctx.running()
        activity = (trendingnewscheck.trend(running, ref=self.now,
                                            new_keys=self.new_keys)
                    if running is not None else None)
        repetition = newsrepetitioncheck.for_lead(lead, ctx.clusters, now=self.now,
                                                  running=running)
        code, _ = trendingnewscheck.code_verdict(activity, repetition)
        final, why = trendingnewscheck.decide(activity, repetition, ai,
                                              ctx.hours_led())
        self.lead_trending = final
        self.notes["trend"] = {"ai": ai, "code": code, "final": final,
                               "why": truncate(why, 200),
                               "hours_led": ctx.hours_led()}
        label = {True: "yes", False: "no", None: "—"}
        self.log(f"  trend: {label[final]} — ai={label[ai]} code={label[code]} — {why}")

    def choose(self, items: list[feeds.Item], *, new_keys=None):
        """Returns (lead, others, beat, severity, why, continues) or None.

        `continues` is the editor's own answer to "is this the story the page is
        already on?", or None when no editor answer was available. The rest of
        the editor's shortlist is left on `self.alternates` for the attempt
        ladder, and the trending verdict on the running story on
        `self.lead_trending`.

        Only *current* clusters — ones still being reported (a fresh item, or one
        first seen this run) — can lead, so a concluded story drops out on its
        own. What the model is shown is that set ordered by locality and by how
        actively each story is being reported (clustering.rank_for_slate), NOT
        by accountability score: ranking the slate by score meant the keyword
        table decided what the model was allowed to consider, and a protest
        march it had no words for scored 0 and was never on the ballot.

        Returning None means nothing new goes on the page this run. It never
        means "lead with something softer" — there is no such path any more.
        """
        self.new_keys = new_keys
        self.alternates = []
        self.lead_trending = None
        self.orchestrator.state = self.state
        clusters = clustering.build(items)
        current = [c for c in clusters
                   if c.is_current(config.LEAD_FRESH_HOURS, new_keys, self.now)]
        if not current:
            self.log("  select: nothing is currently being reported")
            return None

        slate = clustering.rank_for_slate(
            current, ref=self.now)[:config.MAX_CANDIDATES]
        ctx = tools.Context(slate=slate, state=self.state, clusters=current,
                            now=self.now, new_keys=new_keys)
        lead = ctx.lead
        current_headline = (lead or {}).get("headline") or ""

        answer = self.orchestrator.run(ctx, self._pairs(slate))
        verdict = self._verdict(answer, name="editor", slate=slate,
                                current_headline=current_headline)
        self._judge_trend(ctx, verdict, answer)

        def is_lead(cluster) -> bool:
            return bool(lead) and store.is_same_story(lead, cluster.id, cluster.words)

        not_trending = self.lead_trending is False
        if verdict.outcome == "picked":
            picked, continues = verdict.pick[0], verdict.pick[5]
            if not_trending and (continues or is_lead(picked)):
                # The editor picked the running story, but the verdict is that it
                # is only being re-told. Look past it: the rest of the shortlist
                # first, then a recheck with the running story taken out.
                self.log("  select: the running story is not trending — "
                         "looking past it")
                fallbacks = [a for a in verdict.alternates if not is_lead(a[0])]
                if fallbacks:
                    self.alternates = fallbacks[1:]
                    return fallbacks[0]
                if not self.can_call():
                    return None
                return self._recheck(current, slate, exclude=is_lead)
            self.alternates = [a for a in verdict.alternates
                               if not (not_trending and is_lead(a[0]))]
            return verdict.pick
        if verdict.outcome == "declined":
            second = self._recheck(current, slate,
                                   exclude=is_lead if not_trending else None)
            if second is not None:
                return second
            self.log("  select: nothing against the state in either pass — the "
                     "page stays on the story it is running")
            return None
        return self._heuristic(current)

    # ------------------------------------------------------------------ write
    def compose(self, lead_cluster, other_clusters, beat: str, why: str, *,
                history=None):
        """Write and validate the page for `lead_cluster`.

        `history` is the published timeline of THIS story, passed only when the
        page is staying on it. On a rollover it must be None: the old story's
        timeline is not the new story's background, and since validation counts
        history as support, passing it would let the old story's figures vouch
        for the new one's.
        """
        evidence = clustering.evidence_for(lead_cluster)
        others: list[feeds.Item] = []
        for other in other_clusters:
            if len(others) >= config.MAX_OTHER_STORIES:
                break
            candidate = other.lead
            if candidate.archival:
                continue
            others.append(candidate)

        current = list(history or [])
        model = self.groq.resolve_model(config.WRITER_MODELS,
                                        cached=self.state.get("models"))
        user = prompts.writer_user(evidence, others, history=current,
                                   beat=beat, why=why)
        answer = self.groq.chat(
            name="writer", model=model, system=prompts.WRITER_SYSTEM, user=user,
            schema=prompts.WRITER_SCHEMA, max_tokens=config.WRITER_MAX_TOKENS,
            temperature=config.WRITER_TEMPERATURE)
        if answer is None:
            self._reject("writer", "no response from the writer pass")
            return None, "no response from the writer pass", evidence, others

        story, report = validate.validate_story(answer, evidence, others,
                                                history=current)
        self.log(f"  validation: {report.summary()}")

        # The number guard names the figure but not where it came from, and
        # "uncited number (3)" is not enough to tell a fabricated amount from a
        # real one the matcher missed. Log the sentence so the next rejection is
        # diagnosable from the run alone. The unattributed sentence is logged in
        # full because `fatal` clips it at 120 chars, short of the deciding verb.
        if story is None and report.uncited:
            self.log(f"  writer: uncited number in — “{report.uncited}”")
        if story is None and report.unattributed:
            self.log(f"  writer: unattributed — “{report.unattributed}”")

        # One failed guard used to reject the whole draft and keep the previous
        # page — the constables story stayed up 61 hours that way. The fixer is
        # shown only what failed and patches exactly that; the patched draft
        # goes back through every guard, which stay exactly as strict.
        if story is None:
            self._reject("writer", report.fatal,
                         report.unattributed or report.uncited)
            if self.can_call():
                fixed, fixed_report, diag = self.fixer.repair(
                    answer, evidence, others, model=model, history=current)
                if not diag.fixable:
                    self.log("  fixer: nothing it can repair in this draft")
                elif fixed_report is not None:
                    self.log(f"  validation (fixer): {fixed_report.summary()}")
                    story, report = fixed, fixed_report
                    if story is None:
                        self._reject("fixer", report.fatal,
                                     report.unattributed or report.uncited)

        if story is None:
            return None, report.fatal, evidence, others

        # A truncated generation loses its tail. One small extra call restores
        # the two sections that carry the page's editorial point.
        if validate.needs_tail(story) and self.can_call():
            self.log("  writer: response was short — running the tail pass")
            tail = self.groq.chat(
                name="tail", model=model, system=prompts.WRITER_SYSTEM,
                user=prompts.tail_user(story["analysis"],
                                       [f["text"] for f in story["key_facts"]],
                                       evidence),
                schema=prompts.TAIL_SCHEMA, max_tokens=config.TAIL_MAX_TOKENS,
                temperature=config.WRITER_TEMPERATURE)
            story = validate.merge_tail(story, tail, report)

        return story, "", evidence, others

    def build_lead(self, story: dict, evidence, others, *, cluster_id: str,
                   beat: str, severity: int, rolled: bool, words=None) -> dict:
        previous = self.state.get("lead") or {}
        if rolled:
            # A rollover is not the same thing as a story ending. When the page
            # comes back to a story it retired — which is what happens whenever a
            # continuation is missed — its timeline comes back with it instead of
            # the arc restarting at this hour's three developments.
            stored = store.recover_developments(
                self.state, new_id=cluster_id, new_words=words, now=self.now)
            if stored:
                self.log(f"  timeline: recovered {len(stored)} step(s) from the "
                         "retired arc for this story")
        else:
            stored = previous.get("developments") or []

        fresh = []
        for entry in story["developments"]:
            # Validation already drops these; belt and braces for a step that
            # arrives from a retired arc written before that gate existed.
            if not is_hindi_only(entry["text"]):
                continue
            cited = [evidence[i] for i in entry["evidence_ids"]
                     if 0 <= i < len(evidence)]
            stamps = [i.published for i in cited if i.published]
            at = max(stamps) if stamps else None
            # A real evidence timestamp wins over whatever the model offered:
            # the step is dated with the day and clock time it was reported
            # ("3 अगस्त, दोपहर 2:55 बजे"), matching the source cards. The
            # closed-set ordinal is only a fallback for a step we cannot date.
            if at:
                label = timeline_label(at, reference=self.now)
            else:
                label = entry.get("date_label") or "जाँच के दौरान"
            src = next((i.outlet_hi for i in cited if i.outlet), "")
            fresh.append({
                "key": store.development_key(entry["text"]),
                "date_label": label,
                "text": entry["text"],
                "source_hi": src if is_hindi_only(src) else "",
                "at": iso(at) if at else None,
            })

        developments = store.merge_developments(stored, fresh)

        # A card with a title that is empty or still carries Latin is dropped
        # rather than published: the page is Hindi-only, and validation has
        # already tried the source's own headline through the Hindi harness. A
        # Latin outlet name is only omitted — it never costs the whole card.
        sources = []
        for card in story["sources"][:config.MAX_SOURCE_CARDS]:
            title = card["title"]
            if not title or not is_hindi_only(title):
                continue
            item = evidence[card["index"]]
            outlet = item.outlet_hi
            sources.append({
                "url": item.url, "title": title,
                "summary": card["summary"],
                "outlet": outlet if is_hindi_only(outlet) else "",
                "when": timeline_label(item.published, reference=self.now),
            })

        corpus = list(evidence) + list(others)
        other_cards = []
        for card in story["other_stories"][:config.MAX_OTHER_STORIES]:
            title = card["title"]
            if not title or not is_hindi_only(title):
                continue
            item = corpus[card["index"]]
            outlet = item.outlet_hi
            other_cards.append({
                "url": item.url, "title": title,
                "summary": card["summary"],
                "outlet": outlet if is_hindi_only(outlet) else "",
                "when": "",
            })
        self.state["other_stories"] = other_cards

        newest = max([i.published for i in evidence if i.published] or [self.now])
        started = previous.get("started_at") if not rolled else None
        return {
            "id": cluster_id,
            "beat": beat,
            # Anything reaching build_lead has already passed the gate — the
            # editor said so, or the heuristic did. Stored so `continue_lead`
            # can tell a real lead from filler written before that path existed.
            "against_state": True,
            "severity": severity,
            "started_at": started or iso(self.now),
            "newest_evidence_at": iso(newest),
            "headline": story["headline"],
            "analysis": story["analysis"],
            "key_facts": story["key_facts"],
            "accountability_questions": story["accountability_questions"],
            "what_next": story["what_next"],
            "developments": developments,
            "sources": sources,
            # The cluster vocabulary, so the next run can recognise this story
            # continuing even after its cluster id drifts (see should_rollover).
            "words": sorted(words or []),
            # Vestigial: no lead is filler any more. Written as False so that
            # stored state from before the filler path was removed still loads,
            # and so store.should_rollover keeps recognising an old filler lead
            # as something any real story displaces.
            "general": False,
        }

    # ------------------------------------------------------------------- emit
    def publish(self, *, regenerate_og: bool) -> list[str]:
        wrote: list[str] = []
        html = render.render_page(self.state, mode="live",
                                  days=self.archive_days())
        findings = contract.check(html, mode="live")
        if not contract.report(findings, log=self.log):
            raise RuntimeError("the rendered page failed its contract check")

        # Hard Hindi guarantee: the card drop-gate in build_lead should make this
        # impossible, so any Latin that reaches a visible slot is a real defect —
        # refuse to write the page rather than ship English. The previous page
        # stays untouched (nothing has been written yet).
        leaks = contract.latin_leaks(html)
        if leaks:
            raise RuntimeError(
                "Latin leaked into a Hindi-only slot: "
                + "; ".join(leak[:60] for leak in leaks[:3]))

        self.write("breaking/index.html", html, wrote)
        self.emit_feeds(wrote)

        lead = self.state.get("lead") or {}
        if regenerate_og and lead.get("headline"):
            target = self.path("breaking", "og.png")
            if ogcard.render_card(lead["headline"],
                                  parse_iso(self.state.get("generated_at")) or self.now,
                                  target, log=self.log):
                wrote.append("breaking/og.png")
        return wrote

    def emit_feeds(self, wrote: list[str]) -> None:
        days = syndicate.scan_archive(self.path("breaking"))
        self.write("breaking/rss.xml",
                   syndicate.render_rss(self.state, days), wrote)
        self.write("breaking/news-sitemap.xml",
                   syndicate.render_news_sitemap(self.state, days, now=self.now),
                   wrote)

    def continue_lead(self, items: list[feeds.Item]) -> Outcome:
        """Nothing new is against the state — so develop the story already running.

        This is what replaced the filler lead. The page used to fill a quiet
        hour by leading with "the most prominent CURRENT breaking story", ranked
        by how many outlets carried it, which is a press-release detector:
        government events are the most syndicated copy on the wire, and that is
        how a BRICS tourism working-group meeting reached the front page.

        The honest answer to "nothing new indicts anyone this hour" is not a
        softer story. It is the story this page is already on, moved forward:
        if any of this run's reporting belongs to the running story, its
        घटनाक्रम timeline gets the new steps and the page republishes. Only when
        there is nothing new to say about it either does the page hold still.
        """
        lead = self.state.get("lead") or {}
        if not lead.get("headline"):
            return self.keep_last_page(
                "nothing against the state, and no story to continue")
        if lead.get("general") or not lead.get(
                "against_state", lead.get("beat") not in ("", "general", None)):
            # A filler lead stored before this path existed. It is not this
            # page's beat, so it is held rather than developed further; the next
            # real story displaces it (store.should_rollover treats filler as
            # never sticky).
            return self.keep_last_page(
                "nothing against the state — holding the page")

        running = self.running_cluster(items, lead)
        if running is None:
            return self.keep_last_page(
                "nothing against the state, and no new reporting on the "
                "current story")

        self.log(f"  continuing: {len(running.items)} report(s) on the running "
                 f"story — extending its timeline")
        others = [c for c in clustering.rank_for_slate(
            clustering.build(items), ref=self.now) if c is not running]
        beat = lead["beat"]
        severity = int(lead.get("severity") or config.MIN_SEVERITY)
        story, failure, evidence, other_items = self.compose(
            running, others, beat, "जारी खबर — नया घटनाक्रम",
            history=lead.get("developments") or [])
        if story is None:
            return self.keep_last_page(
                failure or "the writer pass produced nothing")

        previous_headline = lead.get("headline")
        # rolled=False on purpose: this IS the same story, so build_lead keeps
        # started_at and merges the new steps into the existing timeline instead
        # of starting a fresh arc.
        self.state["lead"] = self.build_lead(
            story, evidence, other_items, cluster_id=running.id, beat=beat,
            severity=severity, rolled=False, words=running.words)
        self.state["generated_at"] = iso(self.now)
        self.state["checked_at"] = iso(self.now)
        self.state["render_version"] = config.RENDER_VERSION
        store.prune_seen(self.state, self.now)
        wrote = self.publish(
            regenerate_og=self.state["lead"]["headline"] != previous_headline
            or not self.path("breaking", "og.png").exists())
        self._ledger("continued", "continued the running story")
        store.save(self.state, self.state_path)
        self.log(f"  continued: {self.state['lead']['headline']}")
        return Outcome(True, "continued the running story", wrote)

    def running_cluster(self, items: list[feeds.Item], lead: dict):
        """This run's new reporting on the stored lead, if any — see
        newsrepetitioncheck.running_cluster, which owns the rule."""
        return newsrepetitioncheck.running_cluster(items, lead)

    def keep_last_page(self, reason: str) -> Outcome:
        """Refresh only the checked stamp on the page that is already live.

        The one exception is a template change (RENDER_VERSION bumped): the
        kept story is re-rendered from state, so new page structure reaches
        the live page on the next run instead of waiting for the story to move.
        """
        self.log(f"  keeping the published page — {reason}")
        self.state["checked_at"] = iso(self.now)

        path = self.path("breaking", "index.html")
        wrote: list[str] = []
        if (self.state.get("render_version") != config.RENDER_VERSION
                and (self.state.get("lead") or {}).get("headline")):
            try:
                wrote = self.publish(regenerate_og=False)
                self.state["render_version"] = config.RENDER_VERSION
                self.log("  re-rendered the kept story with the current template")
            except RuntimeError as exc:
                # The same guards as any publish refused it, and nothing was
                # written; fall through to the stamp-only refresh.
                self.log(f"  re-render refused ({exc}) — refreshing the stamp only")
                wrote = []
        if not wrote and path.exists():
            generated = parse_iso(self.state.get("generated_at"))
            updated = render.refresh_checked(
                path.read_text(encoding="utf-8"), self.now,
                generated or self.now)
            if updated is None:
                self.log("  no <!--CHECKED--> anchor in the live page — leaving "
                         "it untouched")
            else:
                path.write_text(updated, encoding="utf-8")
                wrote.append("breaking/index.html")
            self.refresh_live_sitemap(wrote)
        self._ledger("kept", reason)
        store.save(self.state, self.state_path)
        return Outcome(False, reason, wrote)

    # -------------------------------------------------------------------- run
    def run_live(self) -> Outcome:
        self.log(f"Groq keys: {groqclient.summarise_keys(self.groq.keys)}")
        items, summary = self.gather()

        if summary["core_ok"] == 0:
            return self.keep_last_page("every core feed failed")

        items = feeds.dedupe(items)
        items = feeds.recent(items, max_age_hours=config.ENRICH_MAX_AGE_DAYS * 24,
                             ref=self.now)
        if not items:
            return self.keep_last_page("no usable items in any feed")

        # Which items are new *this* run — computed before mark_seen records them,
        # so an undated Google News item still counts as current for lead-eligibility.
        seen_before = set(self.state.get("seen") or {})
        new_keys = {i.key for i in items if i.key not in seen_before}
        new_count = store.mark_seen(self.state, items, self.now)
        self.log(f"  corpus: {len(items)} items ({new_count} new since last run)")

        quiet, why = store.is_quiet(self.state, items, now=self.now)
        if quiet:
            return self.keep_last_page(why)

        chosen = self.choose(items, new_keys=new_keys)
        if chosen is None:
            self.state["feed_hash"] = store.feed_hash(items)
            if self.lead_trending is False:
                # The verdict is that the running story is only being re-told,
                # so it is not developed further — and nothing else qualified.
                # The page holds; there is still no softer story to reach for.
                return self.keep_last_page(
                    "the running story is no longer trending, and nothing else "
                    "against the state qualified")
            return self.continue_lead(items)

        # The attempt ladder. The editor's pick first, then the rest of its
        # shortlist: one write-up the validator cannot pass no longer freezes the
        # page for a whole run (six in a row did, 28-30 Sep).
        candidates = [chosen] + list(self.alternates)
        failures: list[str] = []
        held = 0
        story = None
        for position, candidate in enumerate(candidates):
            if position and not self.can_call():
                break
            lead_cluster, other_clusters, beat, severity, why, continues = candidate
            lead_now = self.state.get("lead")
            rolled, decision = store.should_rollover(
                lead_now, lead_cluster.id, severity, now=self.now,
                new_words=lead_cluster.words, declared_continuation=continues,
                lead_trending=self.lead_trending)
            label = f" #{position + 1}/{len(candidates)}" if len(candidates) > 1 else ""
            self.log(f"  rollover{label}: {'yes' if rolled else 'no'} — {decision}")
            self.notes["tried"].append(truncate(lead_cluster.lead.title, 90))

            # "Held" is a different story that may not take the page yet. It used
            # to be written up anyway under the running story's identity and
            # timeline. Held means the page stays on the story it is running.
            if not rolled and not store.is_same_story(
                    lead_now, lead_cluster.id, lead_cluster.words,
                    declared_continuation=continues):
                held += 1
                continue

            current = (lead_now or {}).get("developments") or []
            story, failure, evidence, others = self.compose(
                lead_cluster, other_clusters, beat, why,
                history=None if rolled else current)
            if story is None:
                failures.append(failure or "the writer pass produced nothing")
                continue
            break

        if story is None:
            self.state["feed_hash"] = store.feed_hash(items)
            if held and not failures:
                return self.continue_lead(items)
            return self.keep_last_page(
                "; ".join(failures) or "no candidate could take the page")

        # Retired only once its replacement has actually been written. Retiring
        # first logged the outgoing story as ended on every failed rollover —
        # the constables story sat in story_log five times over while it was
        # still the live page — and a later recover_developments could hand
        # that phantom arc back.
        if rolled:
            store.retire_lead(self.state, self.now)

        previous_headline = (self.state.get("lead") or {}).get("headline")
        self.state["lead"] = self.build_lead(
            story, evidence, others, cluster_id=lead_cluster.id, beat=beat,
            severity=severity, rolled=rolled, words=lead_cluster.words)
        self.state["generated_at"] = iso(self.now)
        self.state["checked_at"] = iso(self.now)
        self.state["feed_hash"] = store.feed_hash(items)
        self.state["render_version"] = config.RENDER_VERSION
        self.state["models"] = {"ids": self.groq.available_models(
            self.state.get("models")), "fetched_at": iso(self.now)}
        store.prune_seen(self.state, self.now)

        # The card only changes when the headline does, which is the difference
        # between a handful of PNGs a day and one every hour.
        wrote = self.publish(
            regenerate_og=self.state["lead"]["headline"] != previous_headline
            or not self.path("breaking", "og.png").exists())
        self._ledger("published", "rolled over" if rolled else "updated the running story")
        store.save(self.state, self.state_path)
        self.log(f"  published: {self.state['lead']['headline']}")
        return Outcome(True, "published", wrote)

    # ---------------------------------------------------------------- archive
    def run_snapshot(self, slug: str = "") -> Outcome:
        lead = self.state.get("lead") or {}
        if not lead.get("headline"):
            return Outcome(False, "no story in state to snapshot", [])

        ist_today = self.now.astimezone(config.IST)
        slug = slug or ist_today.strftime("%Y/%m/%d")
        target = self.path("breaking", *slug.split("/"), "index.html")

        days = syndicate.scan_archive(self.path("breaking"))
        slugs = [d.slug for d in days]
        position = slugs.index(slug) if slug in slugs else None
        # scan_archive is newest-first, so the *next* entry is the older day.
        prev_slug = slugs[position + 1] if position is not None and position + 1 < len(slugs) else (slugs[0] if slug not in slugs and slugs else "")
        next_slug = slugs[position - 1] if position not in (None, 0) else ""

        wrote: list[str] = []
        html = render.render_page(self.state, mode="archive", slug=slug,
                                  prev_slug=prev_slug, next_slug=next_slug,
                                  days=self.archive_days())
        if not contract.report(contract.check(html, mode="archive"), log=self.log):
            raise RuntimeError("the snapshot failed its contract check")

        relative = f"breaking/{slug}/index.html"
        existed = target.exists()
        self.write(relative, html, wrote)
        self.log(f"  {'replaced' if existed else 'published'} {relative}")

        card = self.path("breaking", *slug.split("/"), "og.png")
        live_card = self.path("breaking", "og.png")
        if live_card.exists():
            card.parent.mkdir(parents=True, exist_ok=True)
            card.write_bytes(live_card.read_bytes())
            wrote.append(f"breaking/{slug}/og.png")

        self.state["last_snapshot_date"] = ist_today.strftime("%Y-%m-%d")
        self.emit_feeds(wrote)
        wrote.extend(self.build_archive_index())
        # Today's page now exists: link it from the other dated pages it is
        # related to, from its month's sitemaps, and from the live page.
        self.refresh_dated_pages(wrote)
        self.refresh_live_sitemap(wrote)
        store.save(self.state, self.state_path)
        return Outcome(True, f"snapshot {slug}", wrote)

    def build_archive_index(self) -> list[str]:
        days = syndicate.scan_archive(self.path("breaking"))
        wrote: list[str] = []
        self.write("breaking/archive/index.html",
                   render.render_archive_index([d.as_dict() for d in days]), wrote)
        self.log(f"  archive index: {len(days)} day(s)")
        return wrote


def load_fixture_state(path: str | Path) -> dict:
    base = store.empty_state()
    base.update(json.loads(Path(path).read_text(encoding="utf-8")))
    return base
