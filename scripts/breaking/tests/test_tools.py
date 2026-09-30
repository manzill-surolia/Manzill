"""tools: the orchestrator's local, deterministic tool calls."""

from __future__ import annotations

import unittest
from datetime import timedelta

from breaking import cluster as clustering, feeds, tools
from breaking.util import iso, keywords, now_utc

from . import support


def item(title, outlet, hours_ago):
    return feeds.Item(title=title, url=f"https://ex/{title[:10]}", outlet=outlet,
                      published=now_utc() - timedelta(hours=hours_ago),
                      key=title, words=keywords(title))


LEAD = "नगर निगम ठेके में गड़बड़ी का आरोप जांच के आदेश अधिकारी निलंबित"


def context():
    state = support.sample_state(hours_ago=4)
    state["lead"]["words"] = sorted(keywords(LEAD))
    slate = [
        clustering.Cluster(items=[item(LEAD + " मामला", "पत्रिका", 1)]),
        clustering.Cluster(items=[item("जेडीए अधिकारी रिश्वत लेते गिरफ्तार", "भास्कर", 1),
                                  item("जेडीए रिश्वत: एसीबी की कार्रवाई", "पत्रिका", 2)]),
    ]
    return tools.Context(slate=slate, state=state, clusters=slate)


class ToolShapeTest(unittest.TestCase):
    def test_every_tool_answers_with_a_dict(self):
        ctx = context()
        for name, tool in tools.TOOLS.items():
            with self.subTest(tool=name):
                args = {"index": 1} if tool.args else {}
                result = tools.run(ctx, name, args)
                self.assertIsInstance(result, dict)
                self.assertNotIn("error", result, result)

    def test_trend_check(self):
        result = tools.run(context(), "trend_check", {"index": 1})
        self.assertEqual(result["reports_window"], 2)
        self.assertIn("trending", result)

    def test_lead_status_reports_the_running_story(self):
        result = tools.run(context(), "lead_status")
        self.assertAlmostEqual(result["hours_led"], 6.0, delta=0.2)
        self.assertEqual(result["repetition"]["new_reports"], 1)

    def test_repetition_check_knows_the_current_lead(self):
        self.assertTrue(tools.run(context(), "repetition_check",
                                  {"index": 0})["is_current_lead"])
        self.assertFalse(tools.run(context(), "repetition_check",
                                   {"index": 1})["is_current_lead"])

    def test_read_headlines_is_capped_and_newest_first(self):
        ctx = context()
        ctx.slate[1].items.extend(item(f"जेडीए खबर {n}", "पत्रिका", 3 + n)
                                  for n in range(12))
        result = tools.run(ctx, "read_headlines", {"index": 1})
        self.assertEqual(len(result["headlines"]), 8)
        self.assertEqual(result["total"], 14)
        ages = [h["hours_ago"] for h in result["headlines"]]
        self.assertEqual(ages, sorted(ages))


class BadInputTest(unittest.TestCase):
    """The model's input is data. Nothing it sends may raise."""

    def test_unknown_tool(self):
        self.assertIn("error", tools.run(context(), "delete_everything", {}))

    def test_bad_indices(self):
        ctx = context()
        for bad in ({"index": 99}, {"index": -1}, {"index": "x"}, {"index": True}, {}):
            with self.subTest(args=bad):
                self.assertIn("error", tools.run(ctx, "trend_check", bad))

    def test_run_calls_caps_and_tolerates_junk(self):
        calls = [{"tool": "trend_check", "args": {"index": 1}}] * 6 + ["junk"]
        results = tools.run_calls(context(), calls)
        self.assertEqual(len(results), tools.MAX_CALLS_PER_STEP)
        self.assertEqual(tools.run_calls(context(), "not a list"), [])
        self.assertIn("error", tools.run_calls(context(), ["junk"])[0]["result"])


class SlateTagsTest(unittest.TestCase):
    def test_current_lead_and_already_led_tags(self):
        ctx = context()
        ctx.state["story_log"] = [{
            "id": "old1", "headline": "जेडीए रिश्वत",
            "led_to": iso(now_utc() - timedelta(days=1)),
            "words": sorted(keywords("जेडीए अधिकारी रिश्वत लेते गिरफ्तार एसीबी कार्रवाई")),
        }]
        tags = tools.slate_tags(ctx)
        self.assertEqual(tags.get(0), "← CURRENT LEAD")
        self.assertTrue(tags.get(1, "").startswith("ALREADY LED"), tags)

    def test_describe_lists_every_tool(self):
        text = tools.describe()
        for name in tools.TOOLS:
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
