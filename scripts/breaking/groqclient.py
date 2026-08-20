"""Groq chat client: three-key failover, model discovery, JSON-mode negotiation.

Design notes worth keeping in mind when editing:

* **Failover, not round-robin.** If the three keys belong to one Groq org they
  share a rate limit, so spreading load across them buys nothing and makes
  failures non-deterministic. Trying them in order does buy something: the third
  key is held in reserve so a rate-limited hour can still publish.
* **Pace reactively.** Sleeping between passes on principle would triple the
  wall-clock cost of every run for the benefit of the rare busy one. We only
  wait after an actual 429/413, and never more than once per run.
* **A 400 is two different failures.** Groq returns 400 both for a parameter it
  refuses (the model never ran, the tokens are unspent, retry immediately
  without that parameter) and for a generation that failed validation (the model
  did run, the window is spent, retrying immediately just earns a 429). So the
  retry decision reads the error body, not the status code.
* **Dropping to json_object drops the contract too.** When Groq refuses
  `json_schema` for a model, the retry has nothing enforcing the answer's shape,
  and small models return something JSON-shaped but wrong — an editor pass once
  answered with the bare word "corruption" in the field meant for a sentence.
  Callers therefore pass `valid=`, a predicate for "this answer is usable at
  all". A response that fails it comes back as None, exactly like no response,
  because the alternative is a caller reading garbage as a considered answer.
  `/breaking` spent 21 consecutive runs leading with a press release that way.
"""

from __future__ import annotations

import json
import os
import re
import time

from . import config
from .util import HttpError, estimate_tokens, http_get, now_utc, post_json


# Substrings that mean "this request cannot succeed in json_schema mode".
# "json_schema"/"response_format" are the parameter refusals; the rest are Groq's
# wording for a generation that missed the schema (note "jsonschema", no
# underscore — matching only the underscored spelling is what let a schema the
# model could not satisfy silently disable a whole pass).
_SCHEMA_TROUBLE = (
    "json_schema", "response_format", "jsonschema",
    "does not match the expected schema", "failed_generation",
)


def _schema_reason(body: str) -> str:
    """Which of the two 400s this was, for the log line."""
    return ("parameter refused" if "json_schema" in body or "response_format" in body
            else "generation failed validation")


class GroqUnavailable(RuntimeError):
    """Every key and model was exhausted for this request."""


class _Key:
    __slots__ = ("env", "value", "role", "dead", "cooldown_until")

    def __init__(self, env: str, value: str, role: str):
        self.env, self.value, self.role = env, value, role
        self.dead = False
        self.cooldown_until = 0.0

    @property
    def available(self) -> bool:
        return not self.dead and time.monotonic() >= self.cooldown_until


class KeyRing:
    """Ordered keys. The last one is a reserve, released only as a last resort."""

    def __init__(self, env_names=config.GROQ_KEY_ENV, environ=None):
        environ = environ if environ is not None else os.environ
        self.keys: list[_Key] = []
        for index, env in enumerate(env_names):
            value = (environ.get(env) or "").strip()
            if not value:
                continue
            role = "reserve" if index == len(env_names) - 1 else "working"
            self.keys.append(_Key(env, value, role))
        # With only one key configured it must not also be the reserve, or
        # nothing would ever be usable.
        if len(self.keys) == 1:
            self.keys[0].role = "working"

    def __bool__(self) -> bool:
        return bool(self.keys)

    def candidates(self, *, allow_reserve: bool) -> list[_Key]:
        return [k for k in self.keys if k.available
                and (allow_reserve or k.role != "reserve")]

    def burn(self, key: _Key, status: int) -> None:
        if status in (401, 403):
            key.dead = True                      # bad key; nothing will fix it
        elif status in (429, 413):
            key.cooldown_until = time.monotonic() + 61
        else:
            key.cooldown_until = time.monotonic() + 5


class GroqClient:
    def __init__(self, *, keyring: KeyRing | None = None, log=print,
                 fixtures: str | None = None):
        self.keys = keyring if keyring is not None else KeyRing()
        self.log = log
        # Offline development: canned responses keyed by pass name, so the whole
        # pipeline is exercisable without a network or a key.
        self.fixtures = fixtures or os.environ.get("GROQ_FIXTURES") or None
        self._models: list[str] | None = None
        self._paced = False
        self.calls = 0

    # ---------------------------------------------------------------- models
    def available_models(self, cached: dict | None = None) -> list[str]:
        """Live model IDs, with a cached fallback.

        Falling back to the cache on a transient /models outage matters: without
        it a blip would silently demote the writer to the last-resort model.
        """
        if self._models is not None:
            return self._models
        if self.fixtures:
            self._models = list(config.WRITER_MODELS)
            return self._models

        for key in self.keys.candidates(allow_reserve=True):
            try:
                blob = http_get(f"{config.GROQ_BASE}/models", ua=config.GROQ_UA,
                                retries=2, timeout=20,
                                headers={"Authorization": f"Bearer {key.value}"})
                ids = [m["id"] for m in json.loads(blob).get("data", [])
                       if isinstance(m, dict) and m.get("id")]
                if ids:
                    self._models = sorted(ids)
                    return self._models
            except HttpError as exc:
                self.keys.burn(key, exc.status)
            except Exception:
                pass

        cached_ids = (cached or {}).get("ids") or []
        if cached_ids:
            self.log("  models: /models unreachable — using cached list")
        self._models = list(cached_ids)
        return self._models

    def resolve_model(self, preference: list[str], *,
                      cached: dict | None = None) -> str:
        override = (os.environ.get("GROQ_MODEL") or "").strip()
        live = self.available_models(cached)
        if override and (not live or override in live):
            return override
        if not live:
            return preference[0]
        for candidate in preference:
            if candidate in live:
                return candidate
        usable = [m for m in live
                  if not any(bad in m.lower() for bad in config.MODEL_EXCLUDE)]
        if not usable:
            raise GroqUnavailable("no usable chat model in the account's model list")
        self.log(f"  models: none of the preferred IDs are live — falling back to {usable[0]}")
        return usable[0]

    # ------------------------------------------------------------------ chat
    def chat(self, *, name: str, model: str, system: str, user: str,
             schema: dict | None = None, max_tokens: int = 2048,
             temperature: float = 0.3, valid=None) -> dict | None:
        """One JSON-returning completion. Returns None when it cannot be had.

        `valid` is an optional predicate applied to the parsed answer. An answer
        it rejects is treated as no answer — see the module docstring. A caller
        that omits it accepts whatever parses, which is right for passes whose
        own validator runs downstream (the writer's does).
        """
        if self.fixtures:
            return self._fixture(name)
        if not self.keys:
            self.log(f"  {name}: no Groq API key in the environment")
            return None

        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": ({"type": "json_schema",
                                 "json_schema": {"name": name, "strict": True,
                                                 "schema": schema}}
                                if schema else {"type": "json_object"}),
        }
        # Reasoning models spend max_tokens on thinking unless told to keep it
        # short, and then return an empty completion that fails JSON validation.
        # Instruct-only models reject the parameter outright. So: only for
        # models that advertise themselves as reasoners.
        if "gpt-oss" in model:
            payload["reasoning_effort"] = "low"

        estimate = estimate_tokens(system) + estimate_tokens(user) + max_tokens
        self.log(f"  {name}: model={model} est_tokens≈{estimate} "
                 f"(budget {config.TPM_BUDGET})")

        for attempt in range(4):
            key = self._acquire(last_resort=attempt >= 2)
            if key is None:
                self.log(f"  {name}: all keys exhausted")
                return None
            try:
                self.calls += 1
                response = post_json(f"{config.GROQ_BASE}/chat/completions",
                                     payload, api_key=key.value)
                answer = self._parse(name, response)
                if answer is not None and valid is not None and not valid(answer):
                    # Logged in full: the whole point is that this used to be
                    # indistinguishable from a considered editorial answer.
                    self.log(f"  {name}: unusable answer — {json.dumps(answer, ensure_ascii=False)[:220]}")
                    return None
                return answer
            except HttpError as exc:
                action = self._triage(name, exc, payload, key)
                if action == "give-up":
                    return None
            except Exception as exc:
                self.log(f"  {name}: {type(exc).__name__} — retrying on the next key")
                self.keys.burn(key, 0)
        self.log(f"  {name}: retries exhausted")
        return None

    # ------------------------------------------------------------- internals
    def _acquire(self, *, last_resort: bool):
        candidates = self.keys.candidates(allow_reserve=last_resort)
        if candidates:
            return candidates[0]
        # Every working key is cooling down. One wait per run is worth it — it
        # is the difference between publishing this hour and not.
        if not self._paced:
            waits = [k.cooldown_until - time.monotonic() for k in self.keys.keys
                     if not k.dead]
            delay = min([w for w in waits if w > 0] or [0])
            if 0 < delay <= 70:
                self._paced = True
                self.log(f"  rate limited — waiting {delay:.0f}s for the window to reset")
                time.sleep(delay)
                candidates = self.keys.candidates(allow_reserve=True)
                if candidates:
                    return candidates[0]
        candidates = self.keys.candidates(allow_reserve=True)
        return candidates[0] if candidates else None

    def _triage(self, name: str, exc: HttpError, payload: dict, key) -> str:
        body = (exc.body or "")[:600]
        self.keys.burn(key, exc.status)

        if exc.status == 400:
            low = body.lower()
            # A parameter we sent was rejected: drop it and retry, the tokens
            # were never spent.
            if "reasoning_effort" in low and "reasoning_effort" in payload:
                payload.pop("reasoning_effort")
                self.log(f"  {name}: model rejects reasoning_effort — retrying without it")
                key.cooldown_until = 0
                return "retry"
            # Two different 400s land here: the model refusing json_schema as a
            # parameter, and the model accepting it but generating something the
            # schema rejects. Both are answered the same way — drop to
            # json_object and let the parser cope — because a strict schema the
            # model cannot satisfy disables the pass permanently otherwise.
            # Groq words the second one "jsonschema:" with no underscore, which
            # is why matching only "json_schema" left the editor pass dead for
            # 30 hours while every run reported success.
            if any(mark in low for mark in _SCHEMA_TROUBLE) and \
                    payload.get("response_format", {}).get("type") == "json_schema":
                payload["response_format"] = {"type": "json_object"}
                self.log(f"  {name}: schema rejected ({_schema_reason(low)}) — "
                         "retrying in json_object mode")
                key.cooldown_until = 0
                return "retry"
            if "model_decommissioned" in low or "model_not_found" in low or \
                    "does not exist" in low:
                nxt = self._next_model(payload["model"])
                if nxt:
                    self.log(f"  {name}: {payload['model']} is gone — switching to {nxt}")
                    payload["model"] = nxt
                    if "gpt-oss" not in nxt:
                        payload.pop("reasoning_effort", None)
                    key.cooldown_until = 0
                    return "retry"
            # Anything else 400 means the model ran and produced junk. Retrying
            # right now buys a 429, so stop.
            self.log(f"  {name}: 400 from Groq — {body[:200]}")
            return "give-up"

        if exc.status in (429, 413):
            self.log(f"  {name}: {exc.status} on {key.env} — failing over")
            return "retry"

        self.log(f"  {name}: HTTP {exc.status} on {key.env} — failing over")
        return "retry"

    def _next_model(self, current: str) -> str | None:
        live = set(self._models or [])
        for chain in (config.WRITER_MODELS, config.EDITOR_MODELS):
            if current in chain:
                for candidate in chain[chain.index(current) + 1:]:
                    if not live or candidate in live:
                        return candidate
        return None

    @staticmethod
    def _parse(name: str, response: dict) -> dict | None:
        try:
            content = response["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            return None
        if not (content or "").strip():
            return None
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # Some models fence the object even in JSON mode.
            match = re.search(r"\{.*\}", content, re.S)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    pass
            return None

    def _fixture(self, name: str) -> dict | None:
        from pathlib import Path
        path = Path(self.fixtures) / f"{name}.json"
        if not path.exists():
            self.log(f"  {name}: no fixture at {path}")
            return None
        self.log(f"  {name}: using fixture {path.name}")
        return json.loads(path.read_text(encoding="utf-8"))


def summarise_keys(keyring: KeyRing) -> str:
    if not keyring:
        return "none configured"
    return ", ".join(f"{k.env}({k.role})" for k in keyring.keys)
