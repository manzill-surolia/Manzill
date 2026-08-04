"""The run itself: feeds → editor → writer → validation → state → pages.

Every exit path either publishes a page that passed the contract check, or
leaves the previous page exactly as it was with a refreshed "अंतिम जाँच" stamp.
There is no third outcome — the page never goes blank, never goes half-written,
and never regresses.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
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
    def choose(self, items: list[feeds.Item]):
        """Returns (lead_cluster, others, beat, severity, why) or None."""
        clusters = clustering.build(items)
        ranked = clustering.rank(clusters, score.score_cluster)[:config.MAX_CANDIDATES]
        if not ranked:
            return None
        pairs = [(c, score.signals(c)) for c in ranked]

        model = self.groq.resolve_model(config.EDITOR_MODELS,
                                        cached=self.state.get("models"))
        answer = self.groq.chat(
            name="editor", model=model,
            system=prompts.EDITOR_SYSTEM, user=prompts.editor_user(pairs),
            schema=prompts.EDITOR_SCHEMA, max_tokens=config.EDITOR_MAX_TOKENS,
            temperature=config.EDITOR_TEMPERATURE)

        if isinstance(answer, dict):
            regrouped = clustering.apply_partition(
                ranked, answer.get("groups") or [])
            index = answer.get("index")
            beat = str(answer.get("beat") or "none")
            severity = int(answer.get("severity") or 0)
            why = truncate(str(answer.get("why") or ""), 160)

            if beat == "none" or index == -1:
                self.log(f"  editor: no story clears the accountability bar "
                         f"({why or 'no reason given'})")
                return None
            # The gate is enforced here, not in the prompt. Prose is not a
            # contract; this is.
            if beat not in config.BEATS:
                self.log(f"  editor: rejected — “{beat}” is not one of the beats")
                return None
            if severity < config.MIN_SEVERITY:
                self.log(f"  editor: severity {severity} is below the bar "
                         f"({config.MIN_SEVERITY})")
                return None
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
            self.log(f"  editor: #{index} [{beat}/{severity}] {why}")
            others = [c for c in regrouped if c is not lead]
            return lead, others, beat, severity, why

        # No editor answer: the heuristic score is a usable stand-in, and
        # publishing a well-sourced page beats publishing nothing.
        lead = ranked[0]
        heuristic = score.score_cluster(lead)
        if heuristic < 30:
            self.log(f"  editor unavailable and the best heuristic score is "
                     f"{heuristic} — not publishing on that")
            return None
        severity = max(config.MIN_SEVERITY, min(10, heuristic // 10))
        self.log(f"  editor unavailable — falling back to the heuristic pick "
                 f"(score {heuristic})")
        return lead, ranked[1:], "negligence", severity, "heuristic selection"

    # ------------------------------------------------------------------ write
    def compose(self, lead_cluster, other_clusters, beat: str, why: str):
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
        answer = self.groq.chat(
            name="writer", model=model,
            system=prompts.WRITER_SYSTEM,
            user=prompts.writer_user(evidence, others, history=current,
                                     beat=beat, why=why),
            schema=prompts.WRITER_SCHEMA, max_tokens=config.WRITER_MAX_TOKENS,
            temperature=config.WRITER_TEMPERATURE)
        if answer is None:
            return None, "no response from the writer pass", evidence, others

        story, report = validate.validate_story(answer, evidence, others)
        self.log(f"  validation: {report.summary()}")
        if story is None:
            return None, report.fatal, evidence, others

        # A truncated generation loses its tail. One small extra call restores
        # the two sections that carry the page's editorial point.
        if validate.needs_tail(story):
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
        stored = [] if rolled else (previous.get("developments") or [])

        fresh = []
        for entry in story["developments"]:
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

        new_count = store.mark_seen(self.state, items, self.now)
        self.log(f"  corpus: {len(items)} items ({new_count} new since last run)")

        quiet, why = store.is_quiet(self.state, items, now=self.now)
        if quiet:
            return self.keep_last_page(why)

        chosen = self.choose(items)
        if chosen is None:
            self.state["feed_hash"] = store.feed_hash(items)
            return self.keep_last_page("no story cleared the accountability bar")

        lead_cluster, other_clusters, beat, severity, why = chosen
        rolled, decision = store.should_rollover(
            self.state.get("lead"), lead_cluster.id, severity, now=self.now,
            new_words=lead_cluster.words)
        self.log(f"  rollover: {'yes' if rolled else 'no'} — {decision}")
        if rolled:
            store.retire_lead(self.state, self.now)

        story, failure, evidence, others = self.compose(
            lead_cluster, other_clusters, beat, why)
        if story is None:
            self.state["feed_hash"] = store.feed_hash(items)
            return self.keep_last_page(failure or "the writer pass produced nothing")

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
