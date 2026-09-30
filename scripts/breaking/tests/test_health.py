"""The run ledger and the stuck-story check."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from breaking import config, health, store
from breaking.util import iso, now_utc

from . import support
from .test_agents import Stub, decide, ladder_runner
from .test_pipeline import fix, payload


def run(outcome, hours_ago, *, rejections=(), final=None, tried=()):
    return {"at": iso(now_utc() - timedelta(hours=hours_ago)), "outcome": outcome,
            "reason": "r", "rejections": [{"stage": "writer", "reason": r}
                                          for r in rejections],
            "tried": list(tried), "trend": {"final": final}, "calls": 2}


class HealthTest(unittest.TestCase):
    def state(self, hours_led):
        state = support.sample_state(hours_ago=hours_led - 2)
        return state

    def test_a_long_lead_that_keeps_failing_to_move_is_stuck(self):
        state = self.state(30)
        state["run_log"] = [run("kept", 1, rejections=["uncited number (000)"],
                                tried=["x"]),
                            run("kept", 7, rejections=["uncited number (000)"],
                                tried=["y"])]
        report = health.check(state)
        self.assertTrue(report.stuck)
        self.assertIn("2× uncited number (000)", "\n".join(report.lines))

    def test_a_long_lead_the_editor_keeps_confirming_is_not_stuck(self):
        """Following a developing story for days is the page doing its job."""
        state = self.state(40)
        state["run_log"] = [run("continued", 1, final=True),
                            run("published", 8, final=True)]
        self.assertFalse(health.check(state).stuck)

    def test_a_young_lead_is_never_stuck(self):
        state = self.state(config.STALE_ALERT_HOURS - 4)
        state["run_log"] = [run("kept", 1, rejections=["x"], tried=["y"])]
        self.assertFalse(health.check(state).stuck)

    def test_legacy_state_counts_the_phantom_retirements(self):
        """state.json from before the ledger: each failed rollover logged the
        live story as retired while it stayed the page."""
        state = self.state(61)
        started = state["lead"]["started_at"]
        state["story_log"] = [{"id": "x", "led_from": started,
                               "led_to": iso(now_utc() - timedelta(hours=h))}
                              for h in (2, 8, 15)]
        report = health.check(state)
        self.assertTrue(report.stuck)
        self.assertIn("3 rollover attempt(s) failed", "\n".join(report.lines))

    def test_no_lead(self):
        self.assertFalse(health.check(store.empty_state()).stuck)


class LedgerTest(unittest.TestCase):
    def test_every_run_is_recorded_and_capped(self):
        state = store.empty_state()
        for n in range(config.RUN_LOG_MAX + 5):
            store.record_run(state, {"at": str(n)})
        self.assertEqual(len(state["run_log"]), config.RUN_LOG_MAX)
        self.assertEqual(state["run_log"][0]["at"], str(config.RUN_LOG_MAX + 4))

    def test_a_failed_ladder_is_recorded_with_its_rejections(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = payload(lead_headline="जेडीए के 7 अधिकारी गिरफ्तार, 12 करोड़ की हेराफेरी")
            stub = Stub(editor=decide(index=0, shortlist=[0, 3]),
                        writer=[bad, bad], fixer=[fix(), fix()])
            runner = ladder_runner(tmp, stub, state=support.sample_state(hours_ago=30))
            runner.run_live()
            entry = runner.state["run_log"][0]
            self.assertEqual(entry["outcome"], "kept")
            self.assertEqual(len(entry["tried"]), 2)
            self.assertTrue(any("uncited number" in r["reason"]
                                for r in entry["rejections"]))
            self.assertIsNotNone(entry["trend"])

    def test_a_published_run_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Stub(editor=decide(index=0, shortlist=[0]), writer=[payload()])
            runner = ladder_runner(tmp, stub)
            self.assertTrue(runner.run_live().published)
            self.assertEqual(runner.state["run_log"][0]["outcome"], "published")
            saved = Path(tmp) / "state.json"
            self.assertTrue(saved.exists())


class HealthCliTest(unittest.TestCase):
    def test_the_cli_exits_1_when_stuck(self):
        import json
        import subprocess
        import sys
        state = support.sample_state(hours_ago=40)
        state["run_log"] = [run("kept", 1, rejections=["x"], tried=["y"])]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            script = Path(__file__).resolve().parents[2] / "check_breaking_health.py"
            done = subprocess.run([sys.executable, str(script), "--state", str(path)],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
            self.assertIn("STUCK", done.stdout)


if __name__ == "__main__":
    unittest.main()
