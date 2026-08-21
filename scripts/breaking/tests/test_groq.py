"""Key failover, model drift and response parsing — all without a network."""

from __future__ import annotations

import json
import unittest

from breaking import config, groqclient, prompts
from breaking.util import HttpError


class KeyRingTest(unittest.TestCase):
    def ring(self, **env) -> groqclient.KeyRing:
        return groqclient.KeyRing(environ=env)

    def test_the_third_key_is_held_in_reserve(self):
        ring = self.ring(GROQ_API_KEY="a", GROQ_API_KEY_2="b", GROQ_API_KEY_3="c")
        roles = [k.role for k in ring.keys]
        self.assertEqual(roles, ["working", "working", "reserve"])
        self.assertEqual(len(ring.candidates(allow_reserve=False)), 2)
        self.assertEqual(len(ring.candidates(allow_reserve=True)), 3)

    def test_a_lone_key_is_never_only_a_reserve(self):
        ring = self.ring(GROQ_API_KEY="a")
        self.assertEqual(ring.keys[0].role, "working")
        self.assertTrue(ring.candidates(allow_reserve=False))

    def test_missing_keys_are_skipped_not_fatal(self):
        ring = self.ring(GROQ_API_KEY="a", GROQ_API_KEY_3="c")
        self.assertEqual([k.env for k in ring.keys],
                         ["GROQ_API_KEY", "GROQ_API_KEY_3"])

    def test_no_keys_at_all_is_falsy(self):
        self.assertFalse(self.ring())

    def test_an_unauthorised_key_is_retired_for_the_run(self):
        ring = self.ring(GROQ_API_KEY="a", GROQ_API_KEY_2="b", GROQ_API_KEY_3="c")
        ring.burn(ring.keys[0], 401)
        self.assertTrue(ring.keys[0].dead)
        self.assertNotIn(ring.keys[0], ring.candidates(allow_reserve=True))

    def test_a_rate_limited_key_only_cools_down(self):
        ring = self.ring(GROQ_API_KEY="a", GROQ_API_KEY_2="b", GROQ_API_KEY_3="c")
        ring.burn(ring.keys[0], 429)
        self.assertFalse(ring.keys[0].dead)
        self.assertFalse(ring.keys[0].available)
        self.assertEqual(ring.candidates(allow_reserve=False)[0].env, "GROQ_API_KEY_2")


class FakeTransport:
    """Scripted responses for post_json, so failover is observable."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, url, payload, *, api_key, timeout=None):
        self.calls.append((api_key, payload.get("model"),
                           payload.get("response_format", {}).get("type"),
                           "reasoning_effort" in payload))
        outcome = self.script.pop(0) if self.script else {"ok": {"x": 1}}
        if "raise" in outcome:
            raise outcome["raise"]
        return {"choices": [{"message": {"content": json.dumps(outcome["ok"])}}]}


class ChatTest(unittest.TestCase):
    def client(self, script, **env):
        env.setdefault("GROQ_API_KEY", "key-a")
        env.setdefault("GROQ_API_KEY_2", "key-b")
        env.setdefault("GROQ_API_KEY_3", "key-c")
        client = groqclient.GroqClient(
            keyring=groqclient.KeyRing(environ=env), log=lambda *a: None)
        client._models = list(config.WRITER_MODELS)
        transport = FakeTransport(script)
        groqclient.post_json = transport            # patched below in setUp/tearDown
        return client, transport

    def setUp(self):
        self._real_post = groqclient.post_json

    def tearDown(self):
        groqclient.post_json = self._real_post

    def call(self, client, **kw):
        params = dict(name="writer", model="openai/gpt-oss-120b",
                      system="s", user="u", max_tokens=100)
        params.update(kw)
        return client.chat(**params)

    def test_a_clean_response_is_parsed(self):
        client, transport = self.client([{"ok": {"headline": "ठीक"}}])
        self.assertEqual(self.call(client), {"headline": "ठीक"})
        self.assertEqual(len(transport.calls), 1)

    def test_a_rate_limited_key_fails_over_to_the_next(self):
        client, transport = self.client([
            {"raise": HttpError(429, "rate limit")},
            {"ok": {"headline": "दूसरी कुंजी से"}},
        ])
        self.assertEqual(self.call(client), {"headline": "दूसरी कुंजी से"})
        self.assertEqual([c[0] for c in transport.calls], ["key-a", "key-b"])

    def test_the_reserve_key_is_used_only_after_both_working_keys_fail(self):
        client, transport = self.client([
            {"raise": HttpError(429, "rate limit")},
            {"raise": HttpError(429, "rate limit")},
            {"ok": {"headline": "रिज़र्व कुंजी से"}},
        ])
        self.assertEqual(self.call(client), {"headline": "रिज़र्व कुंजी से"})
        self.assertEqual([c[0] for c in transport.calls],
                         ["key-a", "key-b", "key-c"])

    def test_every_key_failing_returns_none_rather_than_raising(self):
        client, _ = self.client([{"raise": HttpError(500, "boom")}] * 6)
        self.assertIsNone(self.call(client))

    def test_a_decommissioned_model_advances_the_chain(self):
        client, transport = self.client([
            {"raise": HttpError(400, '{"error":{"code":"model_decommissioned"}}')},
            {"ok": {"headline": "नए मॉडल से"}},
        ])
        self.assertEqual(self.call(client), {"headline": "नए मॉडल से"})
        models = [c[1] for c in transport.calls]
        self.assertEqual(models[0], "openai/gpt-oss-120b")
        self.assertEqual(models[1], "openai/gpt-oss-20b")

    def test_a_model_that_rejects_json_schema_falls_back_to_json_object(self):
        client, transport = self.client([
            {"raise": HttpError(400, "response_format json_schema not supported")},
            {"ok": {"headline": "ठीक"}},
        ])
        self.assertEqual(self.call(client, schema={"type": "object"}),
                         {"headline": "ठीक"})
        self.assertEqual([c[2] for c in transport.calls],
                         ["json_schema", "json_object"])

    def test_a_model_that_rejects_reasoning_effort_retries_without_it(self):
        client, transport = self.client([
            {"raise": HttpError(400, "reasoning_effort is not supported with this model")},
            {"ok": {"headline": "ठीक"}},
        ])
        self.assertEqual(self.call(client), {"headline": "ठीक"})
        self.assertEqual([c[3] for c in transport.calls], [True, False])

    def test_reasoning_effort_is_only_sent_to_reasoning_models(self):
        client, transport = self.client([{"ok": {"a": 1}}])
        self.call(client, model="llama-3.3-70b-versatile")
        self.assertFalse(transport.calls[0][3])

    def test_a_schema_validation_failure_falls_back_to_json_object(self):
        """Groq's own wording for a generation that missed the schema. It says
        "jsonschema", not "json_schema", so a substring test for the latter
        never fires — which silently disabled the editor pass entirely."""
        body = ('{"error":{"message":"Generated JSON does not match the expected '
                'schema. Please adjust your prompt. See \'failed_generation\' for '
                'more details. Error: jsonschema: \'/groups/0/0\' does not '
                'validate with /properties/groups/items/items/type",'
                '"code":"json_validate_failed"}}')
        client, transport = self.client([
            {"raise": HttpError(400, body)},
            {"ok": {"headline": "ठीक"}},
        ])
        self.assertEqual(self.call(client, schema={"type": "object"}),
                         {"headline": "ठीक"})
        self.assertEqual([c[2] for c in transport.calls],
                         ["json_schema", "json_object"])

    def test_a_failed_generation_does_not_burn_another_key_immediately(self):
        """400 json_validate_failed means the model ran and the window is
        spent; retrying at once just earns a 429."""
        client, transport = self.client([
            {"raise": HttpError(400, '{"error":{"code":"json_validate_failed"}}')},
        ])
        self.assertIsNone(self.call(client))
        self.assertEqual(len(transport.calls), 1)


class ParseTest(unittest.TestCase):
    def parse(self, content):
        return groqclient.GroqClient._parse(
            "x", {"choices": [{"message": {"content": content}}]})

    def test_plain_json(self):
        self.assertEqual(self.parse('{"a": 1}'), {"a": 1})

    def test_a_fenced_object_is_recovered(self):
        self.assertEqual(self.parse('```json\n{"a": 1}\n```'), {"a": 1})

    def test_empty_content_is_none(self):
        self.assertIsNone(self.parse(""))
        self.assertIsNone(self.parse("   "))

    def test_unparseable_content_is_none(self):
        self.assertIsNone(self.parse("I'm afraid I can't do that"))

    def test_a_malformed_envelope_is_none(self):
        self.assertIsNone(groqclient.GroqClient._parse("x", {}))
        self.assertIsNone(groqclient.GroqClient._parse("x", {"choices": []}))


class ModelResolutionTest(unittest.TestCase):
    def client(self, models):
        client = groqclient.GroqClient(
            keyring=groqclient.KeyRing(environ={"GROQ_API_KEY": "a"}),
            log=lambda *a: None)
        client._models = models
        return client

    def test_the_first_live_preference_wins(self):
        client = self.client(["openai/gpt-oss-20b", "llama-3.3-70b-versatile"])
        self.assertEqual(client.resolve_model(config.WRITER_MODELS),
                         "openai/gpt-oss-20b")

    def test_an_unknown_account_falls_back_to_a_usable_chat_model(self):
        client = self.client(["some-new-chat-model", "whisper-large-v3"])
        self.assertEqual(client.resolve_model(config.WRITER_MODELS),
                         "some-new-chat-model")

    def test_non_chat_models_are_never_chosen(self):
        client = self.client(["whisper-large-v3", "text-embedding-3"])
        with self.assertRaises(groqclient.GroqUnavailable):
            client.resolve_model(config.WRITER_MODELS)

    def test_an_empty_model_list_keeps_the_first_preference(self):
        self.assertEqual(self.client([]).resolve_model(config.WRITER_MODELS),
                         config.WRITER_MODELS[0])

    def test_cached_ids_are_used_when_models_is_unreachable(self):
        client = groqclient.GroqClient(
            keyring=groqclient.KeyRing(environ={}), log=lambda *a: None)
        cached = {"ids": ["openai/gpt-oss-20b"], "fetched_at": "2026-08-01T00:00:00Z"}
        self.assertEqual(client.available_models(cached), ["openai/gpt-oss-20b"])


class CallGapPacingTest(unittest.TestCase):
    """The editor and the writer cannot share a Groq minute.

    Before this, the run discovered that by 429ing the writer on all three keys
    and then finding the single reactive wait already spent by the editor's own
    retries. /breaking published nothing for ten consecutive runs that way, every
    one of them reporting success.
    """

    def setUp(self):
        self.slept = []
        real = groqclient.time.sleep
        groqclient.time.sleep = self.slept.append
        self.addCleanup(setattr, groqclient.time, "sleep", real)
        self.client = groqclient.GroqClient(log=lambda *a: None)

    def test_the_first_call_of_a_run_never_waits(self):
        self.client._wait_for_gap("editor")
        self.assertEqual(self.slept, [])

    def test_a_second_spending_call_waits_out_the_gap(self):
        self.client._mark_spent()
        self.client._wait_for_gap("writer")
        self.assertEqual(len(self.slept), 1, "the writer must wait, not 429")
        self.assertGreater(self.slept[0], config.MIN_CALL_GAP_SECONDS - 1)
        self.assertLessEqual(self.slept[0], config.MIN_CALL_GAP_SECONDS)

    def test_no_wait_once_the_gap_has_already_elapsed(self):
        self.client._mark_spent()
        self.client._last_spend -= config.MIN_CALL_GAP_SECONDS + 1
        self.client._wait_for_gap("writer")
        self.assertEqual(self.slept, [], "the window has already passed")

    def test_a_parameter_refusal_does_not_start_the_clock(self):
        """A 400 the model never ran for spends nothing. Waiting after it would
        burn the job's twelve-minute cap for no reason — and the schema refusal
        that fires on gpt-oss-120b happens on EVERY run."""
        client = groqclient.GroqClient(log=lambda *a: None)
        payload = {"response_format": {"type": "json_schema"}, "model": "m"}
        key = groqclient._Key("GROQ_API_KEY", "k", "working")
        exc = HttpError(400, "response_format json_schema not supported")
        self.assertEqual(client._triage("editor", exc, payload, key), "retry")
        self.assertIsNone(client._last_spend, "no tokens were spent")
        client._wait_for_gap("editor")
        self.assertEqual(self.slept, [])

    def test_a_rate_limit_does_not_start_the_clock(self):
        client = groqclient.GroqClient(log=lambda *a: None)
        key = groqclient._Key("GROQ_API_KEY", "k", "working")
        exc = HttpError(429, "rate limit reached")
        self.assertEqual(client._triage("writer", exc, {}, key), "retry")
        self.assertIsNone(client._last_spend, "a 429 consumes nothing")

    def test_a_failed_generation_does_start_the_clock(self):
        """400 for a generation the model DID run: the tokens are gone even
        though the call returned nothing usable, so the next pass owes the gap."""
        client = groqclient.GroqClient(log=lambda *a: None)
        key = groqclient._Key("GROQ_API_KEY", "k", "working")
        exc = HttpError(400, "something else entirely went wrong")
        self.assertEqual(client._triage("editor", exc, {}, key), "give-up")
        self.assertIsNotNone(client._last_spend)

    def test_fixture_mode_never_paces(self):
        """The offline build must stay fast — fixtures short-circuit first."""
        from . import support
        client = groqclient.GroqClient(fixtures=str(support.GROQ),
                                       log=lambda *a: None)
        for _ in range(3):
            client.chat(name="editor", model="x", system="s" * 20000,
                        user="u" * 20000, max_tokens=4500)
        self.assertEqual(self.slept, [])


class FixtureModeTest(unittest.TestCase):
    def test_fixtures_bypass_the_network_entirely(self):
        from . import support
        client = groqclient.GroqClient(fixtures=str(support.GROQ),
                                       log=lambda *a: None)
        answer = client.chat(name="editor", model="x", system="s", user="u")
        self.assertEqual(answer["beat"], "corruption")

    def test_a_missing_fixture_is_none_not_an_error(self):
        from . import support
        client = groqclient.GroqClient(fixtures=str(support.GROQ),
                                       log=lambda *a: None)
        self.assertIsNone(client.chat(name="nope", model="x", system="s", user="u"))


if __name__ == "__main__":
    unittest.main()


class UnusableAnswerTest(ChatTest):
    """A JSON-shaped answer that is wrong is not an answer.

    Groq refuses `response_format: json_schema` for some models — a 400 saying
    "parameter refused" — and the client retries in plain json_object mode where
    nothing constrains the shape. Small models then return something that parses
    and means nothing: an editor pass once answered `{"why": "corruption"}` with
    no index and no beat. The caller read it as a considered "no story
    qualifies" and /breaking led with a press release for 21 consecutive runs.

    So `valid=` is applied before the answer is handed back, and anything it
    rejects comes back as None — the same as an outage, which is what it is.
    """

    def test_an_answer_the_predicate_rejects_comes_back_as_none(self):
        client, transport = self.client([{"ok": {"why": "corruption"}}])
        self.assertIsNone(self.call(client, valid=prompts.valid_editor_answer))
        self.assertEqual(len(transport.calls), 1, "and it is not retried")

    def test_a_well_formed_decline_survives_the_predicate(self):
        """-1 is a real editorial answer and must reach the caller intact."""
        answer = {"index": -1, "against_state": False, "beat": "none",
                  "severity": 0, "why": "nothing against the state today",
                  "continues_lead": False}
        client, _ = self.client([{"ok": answer}])
        self.assertEqual(self.call(client, valid=prompts.valid_editor_answer),
                         answer)

    def test_an_off_beat_pick_is_an_answer_the_gate_can_reject(self):
        """`beat` is free text and gates nothing, so an odd one is the model
        answering, not a broken response. It survives to the gate, which reads
        against_state and rejects it as a decline — and a decline earns a second
        look from the recheck pass. Only a shape that answers nothing at all is
        unusable here."""
        answer = {"index": 0, "against_state": False, "beat": "breaking",
                  "severity": 5, "why": "x"}
        client, _ = self.client([{"ok": answer}])
        self.assertEqual(self.call(client, valid=prompts.valid_editor_answer),
                         answer)

    def test_an_answer_with_no_index_at_all_is_unusable(self):
        client, _ = self.client([{"ok": {"against_state": True,
                                         "beat": "corruption", "severity": 6}}])
        self.assertIsNone(self.call(client, valid=prompts.valid_editor_answer))

    def test_an_answer_that_never_states_the_verdict_is_unusable(self):
        """A missing against_state is a response that did not answer the
        question. Read as `false` it would be a fabricated decline, which is how
        /breaking once spent 21 runs leading with a press release."""
        client, _ = self.client([{"ok": {"index": 0, "beat": "corruption",
                                         "severity": 6, "why": "x"}}])
        self.assertIsNone(self.call(client, valid=prompts.valid_editor_answer))

    def test_a_numeric_string_index_is_still_usable(self):
        """json_object mode makes models quote their numbers; that is sloppy,
        not meaningless, and rejecting it would throw away a good pick."""
        answer = {"index": "3", "against_state": True, "beat": "corruption",
                  "severity": "7", "why": "ACB trap on a JDA official"}
        client, _ = self.client([{"ok": answer}])
        self.assertEqual(self.call(client, valid=prompts.valid_editor_answer),
                         answer)

    def test_no_predicate_means_whatever_parses_is_accepted(self):
        """The writer pass has its own validator downstream."""
        client, _ = self.client([{"ok": {"why": "corruption"}}])
        self.assertEqual(self.call(client), {"why": "corruption"})
