#!/usr/bin/env python3
"""Time, text and HTTP primitives shared by every other module.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import re
import html
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .config import IST

from .config import (
    STOPWORDS,
    USER_AGENT,
)


# --------------------------------------------------------------------------- #
# Small utilities
# --------------------------------------------------------------------------- #
def now_utc() -> datetime:
    return datetime.now(timezone.utc)
def to_ist(dt: datetime) -> datetime:
    return dt.astimezone(IST)
def normalize(text: str) -> str:
    """Lowercase and strip to letters/digits/spaces — Latin AND Devanagari.

    Devanagari has to survive: a Hindi-edition headline used to normalize to the EMPTY string, so
    gather_items() dropped every one of them on its `if not key` guard and keywords() returned an
    empty set — the Hindi feed looked wired up and delivered nothing. Latin-only text is unaffected,
    since it contains no Devanagari to keep."""
    return re.sub(r"[^a-z0-9ऀ-ॿ ]+", " ", text.lower()).strip()
def keywords(text: str) -> set[str]:
    toks = normalize(text).split()
    return {t for t in toks if len(t) > 2 and t not in STOPWORDS}
def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)
# --------------------------------------------------------------------------- #
# Feed fetching
# --------------------------------------------------------------------------- #
def http_get(url: str, timeout: int = 20, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()
def estimate_tokens(text: str) -> int:
    """Conservative (over-)estimate of tokens for the o200k-family tokenizer gpt-oss uses. ASCII ≈ 1
    token / 3.5 chars; non-ASCII (Devanagari codepoints + combining marks) ≈ 1 token / 2 chars.
    Over-counting is deliberate — if this says a request FITS, the real call fits. For the exact count
    use `breaking/check_tpm.py --api` (Groq's usage.prompt_tokens). See the Groq TPM budget constants."""
    if not text:
        return 0
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return int(ascii_n / 3.5 + (len(text) - ascii_n) / 2.0)
def _messages_tokens(messages: list[dict]) -> int:
    """Estimated prompt tokens for a chat `messages` list (content + a small per-message overhead)."""
    return sum(estimate_tokens(m.get("content", "")) + 6 for m in messages) + 8
def _days_ago(iso: str, now: datetime) -> float:
    try:
        dt = datetime.fromisoformat(iso)
    except Exception:
        return 1e9
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - dt).total_seconds() / 86400.0
def _hours_since(iso: str | None, now: datetime) -> float:
    """Hours between an ISO timestamp and now. A missing or unparseable value reads as very stale
    (large number) so the staleness guard proceeds rather than staying frozen. See build()."""
    if not iso:
        return 1e9
    return _days_ago(iso, now) * 24.0
def _iso_or(iso: str | None, fallback: datetime) -> datetime:
    """Parse a stored ISO timestamp, falling back to `fallback` when it is missing or malformed —
    e.g. a state file written before `last_checked` existed. Used for the page's two time stamps
    (see render), where a bad value must degrade to "now" rather than crash the render."""
    if not iso:
        return fallback
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return fallback
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def esc(text: str) -> str:
    return html.escape(text or "", quote=True)
def _xml_esc(text: str) -> str:
    return html.escape(text or "", quote=True)
