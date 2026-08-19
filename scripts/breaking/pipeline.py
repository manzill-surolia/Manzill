"""The run itself: feeds → editor → writer → validation → state → pages.

Every exit path either publishes a page that passed the contract check, or
leaves the previous page exactly as it was with a refreshed "अंतिम जाँच" stamp.
There is no third outcome — the page never goes blank, never goes half-written,
and never regresses.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import (cluster as clustering, config, contract, feeds, groqclient,
               ogcard, prompts, render, score, store, syndicate, validate)
from .hindi import is_hindi_only, timeline_label
from .util import iso, now_utc, parse_iso, truncate


@dataclass
class Outcome:
    published: bool
    reason: str
    wrote: list[str]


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

    # ------------------------------------------------------------------ paths
    def path(self, *parts: str) -> Path:
        return self.out.joinpath(*parts)

    def write(self, relative: str, text: str, wrote: list[str]) -> None:
        target = self.path(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        wrote.append(relative)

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

    # ----------------------------------------------------------------- select
    def _filler_pick(self, current: list, why: str):
        """Last resort: the most prominent CURRENT breaking story, gate relaxed.

        Only reached when nothing clears the accountability bar. Filler keeps the
        page current between real events; it is never sticky (store.should_rollover
        and store.is_quiet make any accountability story reclaim the lead).
        """
        pool = [c for c in current if not score.is_promotional(c)] or current
        old = now_utc().replace(year=1970)
        lead = max(pool, key=lambda c: (len(c.outlets), c.newest or old))
        others = [c for c in current if c is not lead]
        severity = max(1, min(10, score.score_cluster(lead) // 10))
        self.log(f"  filler: no accountability story is current — leading with "
                 f"“{lead.lead.title[:70]}”")
        return lead, others, config.FALLBACK_BEAT, severity, why, True, None

    def choose(self, items: list[feeds.Item], *, new_keys=None):
        """Returns (lead, others, beat, severity, why, general, continues) or None.

        `continues` is the editor's own answer to "is this the story the page is
        already on?", or None when no editor answer was available.

        Only *current* clusters — ones still being reported (a fresh item, or one
        first seen this run) — are eligible to lead, so a concluded story drops
        out on its own. The editor picks the accountability story among them; if
        none qualifies, `_filler_pick` keeps the page current.
        """
        clusters = clustering.build(items)
        current = [c for c in clusters
                   if c.is_current(config.LEAD_FRESH_HOURS, new_keys, self.now)]
        if not current:
            self.log("  select: nothing is currently being reported")
            return None
        ranked = clustering.rank(current, score.score_cluster)[:config.MAX_CANDIDATES]
        pairs = [(c, score.signals(c)) for c in ranked]

        model = self.groq.resolve_model(config.EDITOR_MODELS,
                                        cached=self.state.get("models"))
        current_headline = (self.state.get("lead") or {}).get("headline") or ""
        answer = self.groq.chat(
            name="editor", model=model,
            system=prompts.EDITOR_SYSTEM,
            user=prompts.editor_user(pairs, current_headline),
            schema=prompts.EDITOR_SCHEMA, max_tokens=config.EDITOR_MAX_TOKENS,
            temperature=config.EDITOR_TEMPERATURE)

        if isinstance(answer, dict):
            regrouped = clustering.apply_partition(
                ranked, answer.get("groups") or [])
            index = answer.get("index")
            beat = str(answer.get("beat") or "none")
            severity = int(answer.get("severity") or 0)
            why = truncate(str(answer.get("why") or ""), 160)

            # No story clears the accountability bar → filler keeps the page
            # current rather than leaving it on a dead story. (Gate failures all
            # route here: "none", an out-of-set beat, or sub-threshold severity.)
            if (beat == "none" or index == -1 or beat not in config.BEATS
                    or severity < config.MIN_SEVERITY):
                self.log("  editor: no story clears the accountability bar "
                         f"({why or beat})")
                return self._filler_pick(current, why or "कोई जवाबदेही खबर नहीं")
            if not isinstance(index, int) or not 0 <= index < len(ranked):
                self.log(f"  editor: index {index!r} out of range — using the "
                         "heuristic pick")
                lead = regrouped[0]
            else:
                # The partition may have merged the chosen cluster into another,
                # so find whichever group now contains that headline.
                wanted = ranked[index].lead.key
                lead = next((c for c in regrouped
                             if any(i.key == wanted for i in c.items)), regrouped[0])
            # Only meaningful when the editor was actually shown a current lead;
            # without one the field is a guess about nothing.
            continues = (bool(answer.get("continues_lead"))
                         if current_headline else None)
            self.log(f"  editor: #{index} [{beat}/{severity}] {why}"
                     f"{' — continues the current lead' if continues else ''}")
            others = [c for c in regrouped if c is not lead]
            return lead, others, beat, severity, why, False, continues

        # No editor answer: the heuristic score is a usable stand-in. A strong
        # accountability score leads on the beat; anything weaker becomes filler
        # so the page still reflects what is current.
        #
        # This is the only thing applying the editorial rule during a Groq
        # outage, so it enforces the two halves of the gate in code: the story
        # has to score, and it has to name a public body. Accountability
        # vocabulary with nobody to hold to account is a private dispute.
        lead = ranked[0]
        heuristic = score.score_cluster(lead)
        beat = score.cluster_beat(lead)
        if heuristic < 30 or beat not in config.BEATS:
            self.log(f"  editor unavailable and the best heuristic score is "
                     f"{heuristic} — leading with current filler")
            return self._filler_pick(current, "संपादक अनुपलब्ध")
        if not score.has_institution(lead):
            self.log("  editor unavailable and the best candidate names no public "
                     "body — leading with current filler")
            return self._filler_pick(current, "संपादक अनुपलब्ध")
        severity = max(config.MIN_SEVERITY, min(10, heuristic // 10))
        self.log(f"  editor unavailable — falling back to the heuristic pick "
                 f"[{beat}/{severity}] (score {heuristic})")
        return (lead, ranked[1:], beat, severity, "heuristic selection",
                False, None)

    # ------------------------------------------------------------------ write
    def compose(self, lead_cluster, other_clusters, beat: str, why: str,
                *, general: bool = False):
        evidence = clustering.evidence_for(lead_cluster)
        others: list[feeds.Item] = []
        for other in other_clusters:
            if len(others) >= config.MAX_OTHER_STORIES:
                break
            candidate = other.lead
            if candidate.archival:
                continue
            others.append(candidate)

        current = (self.state.get("lead") or {}).get("developments") or []
        model = self.groq.resolve_model(config.WRITER_MODELS,
                                        cached=self.state.get("models"))
        if general:
            # Filler is a plain factual breaking-news write-up, not an
            # accountability piece: neutral summary, no forced जवाबदेही section.
            user = prompts.general_user(evidence, others)
            system = prompts.GENERAL_SYSTEM
        else:
            user = prompts.writer_user(evidence, others, history=current,
                                       beat=beat, why=why)
            system = prompts.WRITER_SYSTEM
        answer = self.groq.chat(
            name="writer", model=model, system=system, user=user,
            schema=prompts.WRITER_SCHEMA, max_tokens=config.WRITER_MAX_TOKENS,
            temperature=config.WRITER_TEMPERATURE)
        if answer is None:
            return None, "no response from the writer pass", evidence, others

        story, report = validate.validate_story(answer, evidence, others,
                                                general=general)
        self.log(f"  validation: {report.summary()}")

        # One unattributed allegation rejects the WHOLE response, and the page
        # then sits on the previous story for another hour — an ACB arrest froze
        # /breaking for about 36 of them. That is worth exactly one more call:
        # the defamation guard keeps its full strictness, the model is simply
        # shown the sentence it got wrong and asked to attribute or drop it.
        # The sentence is logged in full because `fatal` clips it at 120 chars,
        # which is short of the verb that decides the guard.
        if story is None and report.unattributed:
            self.log(f"  writer: unattributed — “{report.unattributed}”")
            self.log("  writer: retrying once with that sentence quoted back")
            retry = self.groq.chat(
                name="writer-retry", model=model, system=system,
                user=prompts.attribution_retry_user(user, report.unattributed),
                schema=prompts.WRITER_SCHEMA,
                max_tokens=config.WRITER_MAX_TOKENS,
                temperature=config.WRITER_TEMPERATURE)
            if retry is not None:
                story, report = validate.validate_story(retry, evidence, others,
                                                        general=general)
                self.log(f"  validation (retry): {report.summary()}")

        if story is None:
            return None, report.fatal, evidence, others

        # A truncated generation loses its tail. One small extra call restores
        # the two sections that carry the page's editorial point. Filler has no
        # accountability tail to restore, so it skips this.
        if not general and validate.needs_tail(story):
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
                   beat: str, severity: int, rolled: bool, words=None,
                   general: bool = False) -> dict:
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
            # Filler flag: read by store.is_quiet (re-check every run) and
            # store.should_rollover (never sticky) so an accountability story
            # reclaims the lead the moment it surfaces.
            "general": general,
        }

    # ------------------------------------------------------------------- emit
    def publish(self, *, regenerate_og: bool) -> list[str]:
        wrote: list[str] = []
        html = render.render_page(self.state, mode="live")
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

    def keep_last_page(self, reason: str) -> Outcome:
        """Refresh only the checked stamp on the page that is already live."""
        self.log(f"  keeping the published page — {reason}")
        self.state["checked_at"] = iso(self.now)

        path = self.path("breaking", "index.html")
        wrote: list[str] = []
        if path.exists():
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
            return self.keep_last_page("nothing is currently being reported")

        lead_cluster, other_clusters, beat, severity, why, general, continues = chosen
        rolled, decision = store.should_rollover(
            self.state.get("lead"), lead_cluster.id, severity, now=self.now,
            new_words=lead_cluster.words, new_general=general,
            declared_continuation=continues)
        self.log(f"  rollover: {'yes' if rolled else 'no'} — {decision}")
        if rolled:
            store.retire_lead(self.state, self.now)

        story, failure, evidence, others = self.compose(
            lead_cluster, other_clusters, beat, why, general=general)
        if story is None:
            self.state["feed_hash"] = store.feed_hash(items)
            return self.keep_last_page(failure or "the writer pass produced nothing")

        previous_headline = (self.state.get("lead") or {}).get("headline")
        self.state["lead"] = self.build_lead(
            story, evidence, others, cluster_id=lead_cluster.id, beat=beat,
            severity=severity, rolled=rolled, words=lead_cluster.words,
            general=general)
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
                                  prev_slug=prev_slug, next_slug=next_slug)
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
