"""The harness: the orchestrator agent, its tool round, the trending verdict and
the attempt ladder that walks the editor's shortlist."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from breaking import (agents, cluster as clustering, config, pipeline, prompts,
                      store, tools, validate)
from breaking.util import iso, keywords, now_utc

from . import support
from .test_pipeline import fix, item, payload


class Stub:
    """Groq stub answering by pass name, each name a queue of answers.

    Applies the `valid=` predicate the real client applies, so a test cannot
    pass on an answer the live client would have thrown away."""

    def __init__(self, **answers):
        self.answers = {k: list(v) if isinstance(v, list) else [v]
                        for k, v in answers.items()}
        self.calls: list[dict] = []

    def install(self, runner):
        runner.groq.resolve_model = lambda *a, **k: "test-model"

        def chat(*, name, valid=None, **kwargs):
            self.calls.append({"name": name, **kwargs})
            queue = self.answers.get(name) or []
            answer = queue.pop(0) if queue else None
            if answer is not None and valid is not None and not valid(answer):
                return None
            return answer

        runner.groq.chat = chat
        return runner

    @property
    def names(self):
        return [c["name"] for c in self.calls]


def decide(**overrides):
    base = {"action": "decide", "index": 0, "shortlist": [0], "against_state": True,
            "beat": "corruption", "severity": 7, "why": "x", "groups": [],
            "continues_lead": False}
    base.update(overrides)
    return base


# ---------------------------------------------------------------- orchestrator
class OrchestratorTest(unittest.TestCase):
    def ctx(self):
        slate = [clustering.Cluster(items=[item("जेडीए अधिकारी रिश्वत लेते गिरफ्तार",
                                                "पत्रिका", 1, url="https://ex/o1")])]
        return tools.Context(slate=slate, state=support.sample_state(), clusters=slate)

    def orchestrator(self, stub, can_call=lambda: True):
        runner = stub.install(pipeline.Runner(log=lambda *_: None))
        return agents.Orchestrator(runner.groq, state=runner.state,
                                   log=lambda *_: None, can_call=can_call)

    def test_a_tool_round_then_a_decision(self):
        stub = Stub(editor={"action": "tools", "calls": [
            {"tool": "trend_check", "args": {"index": 0}}, {"tool": "lead_status"}]},
            **{"editor-decide": decide()})
        orch = self.orchestrator(stub)
        answer = orch.run(self.ctx(), [])
        self.assertEqual(stub.names, ["editor", "editor-decide"])
        self.assertEqual(answer["index"], 0)
        self.assertEqual(orch.steps, 2)
        follow_up = stub.calls[1]["user"]
        self.assertIn("TOOL RESULTS", follow_up)
        self.assertIn("reports_window", follow_up)

    def test_deciding_directly_is_one_call(self):
        stub = Stub(editor=decide())
        self.assertEqual(self.orchestrator(stub).run(self.ctx(), [])["index"], 0)
        self.assertEqual(stub.names, ["editor"])

    def test_a_second_tool_round_is_not_an_answer(self):
        tools_again = {"action": "tools", "calls": [{"tool": "lead_status"}]}
        stub = Stub(editor=tools_again, **{"editor-decide": tools_again})
        self.assertIsNone(self.orchestrator(stub).run(self.ctx(), []))

    def test_a_malformed_answer_is_unavailable(self):
        stub = Stub(editor={"why": "corruption"})
        self.assertIsNone(self.orchestrator(stub).run(self.ctx(), []))

    def test_no_time_for_the_decision_step(self):
        stub = Stub(editor={"action": "tools", "calls": [{"tool": "lead_status"}]},
                    **{"editor-decide": decide()})
        self.assertIsNone(self.orchestrator(stub, can_call=lambda: False)
                          .run(self.ctx(), []))
        self.assertEqual(stub.names, ["editor"])

    def test_the_prompt_carries_the_lead_status_and_tags(self):
        stub = Stub(editor=decide())
        ctx = self.ctx()
        ctx.state["lead"]["words"] = sorted(keywords("जेडीए अधिकारी रिश्वत लेते गिरफ्तार"))
        self.orchestrator(stub).run(ctx, [(c, {"outlets": 1, "reports": 1, "age_h": 1,
                                               "new_6h": 1, "score": 50, "local": True,
                                               "archival": False, "trending": False,
                                               "momentum": "rising"})
                                          for c in ctx.slate])
        user = stub.calls[0]["user"]
        self.assertIn("CURRENT LEAD", user)
        self.assertIn("led for", user)
        self.assertIn("← CURRENT LEAD", user)
        self.assertIn("lead_trending", user)
        self.assertIn("trend=no/rising", user)


class DecisionNormalizationTest(unittest.TestCase):
    def test_shortlist_and_index_reconcile(self):
        self.assertEqual(prompts.normalize_decision({"shortlist": [4, 2]})["index"], 4)
        self.assertEqual(prompts.normalize_decision(
            {"index": 2, "shortlist": [4, 2, 4, 7, 9]})["shortlist"], [2, 4, 7])
        self.assertEqual(prompts.normalize_decision({"index": -1, "shortlist": [3]})
                         ["shortlist"], [])
        self.assertIsNone(prompts.normalize_decision(
            {"index": 0, "lead_trending": "maybe"})["lead_trending"])
        self.assertFalse(prompts.normalize_decision(
            {"index": 0, "lead_trending": "no"})["lead_trending"])

    def test_the_old_editor_answer_still_validates(self):
        old = support.groq_fixture("editor")
        self.assertTrue(prompts.valid_orchestrator_answer(old))
        self.assertTrue(prompts.valid_decision(old))


# ------------------------------------------------------------ trending verdict
CONSTABLES = "जयपुर में दो पुलिस कांस्टेबलों पर महिला से छेड़छाड़ के आरोप थाने के लॉकअप में बंद"
MARCH = "स्कूलों में मीडिया बैन पर कांग्रेस का हल्लाबोल विधानसभा तक पैदल मार्च पुलिस ने रोका"


def running_state(hours_led: float, *, published_hours_ago: float = 2):
    state = support.sample_state()
    lead = state["lead"]
    lead.update(headline=CONSTABLES, analysis=CONSTABLES + "।",
                key_facts=[{"text": CONSTABLES, "evidence_ids": [0]}],
                developments=[{"key": "d1", "text": CONSTABLES,
                               "at": iso(now_utc() - timedelta(hours=hours_led))}],
                words=sorted(keywords(CONSTABLES)),
                started_at=iso(now_utc() - timedelta(hours=hours_led)),
                newest_evidence_at=iso(now_utc() - timedelta(hours=published_hours_ago)))
    return state


def corpus():
    return [item(CONSTABLES + " मामला", "जागरण", 5, url="https://ex/c1"),
            item(MARCH, "न्यूज़18 हिंदी", 1, url="https://ex/m1")]


class TrendingVerdictTest(unittest.TestCase):
    def runner(self, state, stub):
        r = pipeline.Runner(log=lambda *_: None)
        r.state = state
        return stub.install(r)

    def slate_index(self, runner, items, needle):
        slate = clustering.rank_for_slate(clustering.build(items), ref=runner.now)
        return next(i for i, c in enumerate(slate) if needle in c.lead.title)

    def test_a_stale_continuation_is_vetoed_and_the_shortlist_takes_over(self):
        """30 Sep: the editor called a 48-hour-old story with nothing new a
        continuation. The AI's yes is overruled after a day with nothing new,
        and the next story on its own shortlist leads instead."""
        items = corpus()
        stub = Stub()
        runner = self.runner(running_state(48), stub)
        lead_i = self.slate_index(runner, items, "कांस्टेबलों")
        march_i = self.slate_index(runner, items, "हल्लाबोल")
        stub.answers["editor"] = [decide(index=lead_i, shortlist=[lead_i, march_i],
                                         continues_lead=True, lead_trending=True)]
        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertFalse(runner.lead_trending)
        self.assertIsNotNone(chosen)
        self.assertIn("हल्लाबोल", chosen[0].lead.title)

    def test_a_young_story_keeps_the_ai_verdict(self):
        items = corpus()
        stub = Stub()
        runner = self.runner(running_state(10), stub)
        lead_i = self.slate_index(runner, items, "कांस्टेबलों")
        stub.answers["editor"] = [decide(index=lead_i, shortlist=[lead_i],
                                         continues_lead=True, lead_trending=True)]
        chosen = runner.choose(items, new_keys={i.key for i in items})
        self.assertTrue(runner.lead_trending)
        self.assertTrue(chosen[5])

    def test_not_trending_with_no_alternative_rechecks_without_the_lead(self):
        items = corpus()
        stub = Stub(recheck=decide(index=-1, shortlist=[], against_state=False))
        runner = self.runner(running_state(30), stub)
        lead_i = self.slate_index(runner, items, "कांस्टेबलों")
        stub.answers["editor"] = [decide(index=lead_i, shortlist=[lead_i],
                                         continues_lead=True, lead_trending=False)]
        self.assertIsNone(runner.choose(items, new_keys={i.key for i in items}))
        self.assertEqual(stub.names, ["editor", "recheck"])
        recheck_user = stub.calls[1]["user"]
        self.assertNotIn("कांस्टेबलों", recheck_user)
        self.assertIn("हल्लाबोल", recheck_user)


# --------------------------------------------------------------- attempt ladder
def ladder_runner(tmp, stub, state=None):
    """A runner over the offline feed fixtures, writing into `tmp`."""
    r = pipeline.Runner(out_root=Path(tmp), offline_dir=str(support.FEEDS),
                        log=lambda *_: None)
    r.state = state if state is not None else store.empty_state()
    return stub.install(r)


class AttemptLadderTest(unittest.TestCase):
    """The pick, then the rest of the shortlist, then hold."""

    def runner(self, tmp, stub, state=None):
        return ladder_runner(tmp, stub, state)

    def test_a_rejected_pick_falls_through_to_the_next_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = payload(lead_headline="जेडीए के 7 अधिकारी गिरफ्तार, 12 करोड़ की हेराफेरी")
            stub = Stub(editor=decide(index=0, shortlist=[0, 3]),
                        writer=[bad, payload()], fixer=[fix()])
            runner = self.runner(tmp, stub)
            outcome = runner.run_live()
            self.assertTrue(outcome.published, outcome.reason)
            self.assertEqual(stub.names, ["editor", "writer", "fixer", "writer"])
            self.assertEqual(len(runner.notes["tried"]), 2)
            self.assertTrue(runner.notes["rejections"])

    def test_every_candidate_failing_keeps_the_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = payload(lead_headline="जेडीए के 7 अधिकारी गिरफ्तार, 12 करोड़ की हेराफेरी")
            stub = Stub(editor=decide(index=0, shortlist=[0, 3]),
                        writer=[bad, bad], fixer=[fix(), fix()])
            runner = self.runner(tmp, stub, state=support.sample_state(hours_ago=30))
            before = runner.state["lead"]["headline"]
            outcome = runner.run_live()
            self.assertFalse(outcome.published)
            self.assertIn("uncited number", outcome.reason)
            self.assertEqual(runner.state["lead"]["headline"], before)
            self.assertEqual(runner.state["story_log"], [])

    def test_the_deadline_stops_the_ladder(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = payload(lead_headline="जेडीए के 7 अधिकारी गिरफ्तार, 12 करोड़ की हेराफेरी")
            stub = Stub(editor=decide(index=0, shortlist=[0, 3]),
                        writer=[bad, payload()], fixer=[fix()])
            runner = self.runner(tmp, stub)
            runner._t0 -= config.RUN_DEADLINE_SECONDS
            outcome = runner.run_live()
            self.assertFalse(outcome.published)
            self.assertEqual(stub.names, ["editor", "writer"])

    def test_a_held_candidate_does_not_overwrite_the_running_story(self):
        """"Current lead held" used to write the other story up under the running
        story's identity and timeline. Held means the page stays put."""
        with tempfile.TemporaryDirectory() as tmp:
            stub = Stub(editor=decide(index=3, shortlist=[3], severity=5,
                                      lead_trending=True))
            state = support.sample_state(hours_ago=0.5)     # a young lead
            state["lead"]["severity"] = 7
            runner = self.runner(tmp, stub, state=state)
            before = dict(runner.state["lead"])
            outcome = runner.run_live()
            self.assertFalse(outcome.published)
            self.assertNotIn("writer", stub.names)
            self.assertEqual(runner.state["lead"]["headline"], before["headline"])

    def test_a_held_pick_then_the_deadline_is_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Stub(editor=decide(index=3, shortlist=[3, 4], severity=5,
                                      lead_trending=True))
            state = support.sample_state(hours_ago=0.5)
            state["lead"]["severity"] = 7
            runner = self.runner(tmp, stub, state=state)
            runner.can_call = lambda: False
            outcome = runner.run_live()
            self.assertFalse(outcome.published)

    def test_not_trending_and_nothing_else_holds_without_developing(self):
        with tempfile.TemporaryDirectory() as tmp:
            decline = decide(index=-1, shortlist=[], against_state=False,
                             lead_trending=False)
            stub = Stub(editor=decline, recheck=decline)
            runner = self.runner(tmp, stub, state=support.sample_state(hours_ago=30))
            outcome = runner.run_live()
            self.assertFalse(outcome.published)
            self.assertIn("no longer trending", outcome.reason)
            self.assertNotIn("writer", stub.names)


class RolloverTrendingTest(unittest.TestCase):
    def lead(self, hours_old: float):
        now = now_utc()
        return {"id": "lead1", "severity": 7, "words": ["क", "ख"],
                "started_at": iso(now - timedelta(hours=hours_old)),
                "newest_evidence_at": iso(now - timedelta(hours=0.5))}

    def test_not_trending_lets_a_new_story_in_before_six_hours(self):
        rolled, why = store.should_rollover(self.lead(2), "new", 7, lead_trending=False)
        self.assertTrue(rolled)
        self.assertIn("no longer trending", why)

    def test_otherwise_the_old_rules_hold(self):
        for trending in (True, None):
            with self.subTest(trending=trending):
                rolled, _ = store.should_rollover(self.lead(2), "new", 7,
                                                  lead_trending=trending)
                self.assertFalse(rolled)

    def test_not_trending_never_retires_the_story_in_favour_of_itself(self):
        rolled, _ = store.should_rollover(self.lead(30), "lead1", 7,
                                          lead_trending=False)
        self.assertFalse(rolled)

    def test_is_same_story(self):
        lead = self.lead(2)
        self.assertTrue(store.is_same_story(lead, "lead1"))
        self.assertTrue(store.is_same_story(lead, "x", declared_continuation=True))
        self.assertFalse(store.is_same_story(lead, "x", {"ग"}))
        self.assertFalse(store.is_same_story(None, "x"))


if __name__ == "__main__":
    unittest.main()


class OfflineToolRoundTest(unittest.TestCase):
    """The whole harness through the real GroqClient in fixture mode: a tool
    round, a decision with a shortlist and a trending verdict, the writer, the
    validator, the contract check and the publish."""

    def test_a_tool_round_reaches_the_published_page(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            groq = Path(tmp) / "groq"
            groq.mkdir()
            shutil.copy(support.GROQ / "orchestrator_tools.json", groq / "editor.json")
            shutil.copy(support.GROQ / "orchestrator_decide.json",
                        groq / "editor-decide.json")
            shutil.copy(support.GROQ / "writer.json", groq / "writer.json")
            lines: list[str] = []
            runner = pipeline.Runner(out_root=Path(tmp) / "out",
                                     offline_dir=str(support.FEEDS),
                                     groq_fixtures=str(groq), log=lines.append)
            runner.state = support.sample_state(hours_ago=30)

            outcome = runner.run_live()

            log = "\n".join(lines)
            self.assertTrue(outcome.published, log)
            self.assertIn("editor: tool round — lead_status(), trend_check(0), "
                          "read_headlines(0)", log)
            self.assertIn("trend: no", log)
            self.assertEqual(runner.state["story_log"][0]["id"], "seedstory01")


class FixerFixtureTest(unittest.TestCase):
    def test_the_fixture_repairs_the_unattributed_draft(self):
        evidence, others = support.lead_evidence()
        draft = support.groq_fixture("writer_unattributed")
        diag = validate.diagnose(draft, evidence, others)
        self.assertTrue(diag.fixable, diag.summary())
        story, report = validate.validate_story(
            validate.apply_fix(draft, support.groq_fixture("fixer"), diag),
            evidence, others)
        self.assertIsNotNone(story, report.fatal)
