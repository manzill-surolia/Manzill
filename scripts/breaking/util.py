"""Small shared helpers: HTTP, escaping, text normalisation, time.

Kept dependency-free and side-effect-free so the rest of the package can be
unit-tested without a network.
"""

from __future__ import annotations

import hashlib
import html as _html
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime

from . import config


# --------------------------------------------------------------------------- #
# Time
# --------------------------------------------------------------------------- #
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(config.IST)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def parse_feed_date(value: str | None) -> datetime | None:
    """RSS <pubDate> (RFC 822) with an ISO-8601 fallback for Atom-ish feeds."""
    if not value:
        return None
    value = value.strip()
    try:
        dt = parsedate_to_datetime(value)
        if dt is not None:
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass
    return parse_iso(value.replace("Z", "+00:00"))


def rfc822(dt: datetime) -> str:
    return format_datetime(dt.astimezone(timezone.utc))


def hours_since(dt: datetime | str | None, ref: datetime | None = None) -> float:
    """Hours elapsed since `dt`. Missing/unparseable timestamps read as ancient,
    so every staleness check fails safe towards 'roll this story over'."""
    if isinstance(dt, str):
        dt = parse_iso(dt)
    if dt is None:
        return float("inf")
    ref = ref or now_utc()
    return (ref - dt).total_seconds() / 3600.0


# --------------------------------------------------------------------------- #
# Escaping
# --------------------------------------------------------------------------- #
def esc(value) -> str:
    """HTML-escape for text nodes and attribute values.

    Only touches & < > " ' — Devanagari passes through untouched.
    """
    return _html.escape("" if value is None else str(value), quote=True)


def xml_esc(value) -> str:
    return _html.escape("" if value is None else str(value), quote=False)


_SAFE_SCHEME = re.compile(r"^https?://", re.I)


def safe_url(value: str | None) -> str:
    """Attribute-safe URL, or '' for anything that is not plain http(s).

    Feed titles and links are third-party input; this is what stops a
    `javascript:` link from reaching an href.
    """
    value = (value or "").strip()
    return esc(value) if _SAFE_SCHEME.match(value) else ""


def ld_json(payload) -> str:
    """Serialise JSON-LD for embedding in <script type="application/ld+json">.

    `</` is escaped to `<\\/` — a valid JSON escape that is inert in HTML — so a
    feed title containing `</script>` cannot break out of the script element.
    """
    return json.dumps(payload, ensure_ascii=False, indent=2).replace("</", "<\\/")


# --------------------------------------------------------------------------- #
# Text
# --------------------------------------------------------------------------- #
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
# The Devanagari block includes its own punctuation — danda (।), double danda (॥)
# and the abbreviation sign — which \w-style matching would happily keep, leaving
# "है।" and "है" as two different words. Strip them explicitly.
_PUNCT_RE = re.compile(r"[^\wऀ-ॿ]+|[।॥॰]+", re.UNICODE)

# Devanagari digits -> ASCII, so the number guard sees one alphabet.
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "has", "have", "was",
    "were", "are", "will", "after", "over", "into", "amid", "says", "said",
    "news", "latest", "update", "updates", "video", "photos",
    "में", "के", "की", "का", "को", "से", "पर", "है", "हैं", "और", "यह", "वह",
    "एक", "लिए", "कि", "ने", "भी", "तक", "हो", "गया", "गयी", "गई", "रहा",
    "रही", "रहे", "कर", "करने", "किया", "बाद", "साथ", "नहीं", "खबर", "समाचार",
    "कहा", "बताया", "अनुसार", "मुताबिक", "दिया", "दी", "लिया", "हुई", "हुए", "हुआ",
    # Every story on this page is about Jaipur/Rajasthan, so these carry no
    # discriminative signal for clustering and only create false merges.
    "जयपुर", "राजस्थान", "jaipur", "rajasthan",
}


def strip_tags(text: str) -> str:
    return _WS_RE.sub(" ", _TAG_RE.sub(" ", text or "")).strip()


def normalize(text: str) -> str:
    """Lowercased, punctuation-free form used for hashing and overlap tests."""
    text = strip_tags(text).translate(_DEV_DIGITS).lower()
    return _WS_RE.sub(" ", _PUNCT_RE.sub(" ", text)).strip()


def fold_digits(text: str) -> str:
    """`text` with Devanagari numerals folded to ASCII."""
    return (text or "").translate(_DEV_DIGITS)


def digits(text: str) -> list[str]:
    """Every digit run in `text`, with Devanagari numerals folded to ASCII."""
    return re.findall(r"\d+", fold_digits(text))


def keywords(text: str, limit: int = 24) -> set[str]:
    out: list[str] = []
    for word in normalize(text).split():
        if len(word) < 3 or word in _STOPWORDS or word.isdigit():
            continue
        if word not in out:
            out.append(word)
        if len(out) >= limit:
            break
    return set(out)


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def sha(*parts: str, length: int = 12) -> str:
    digest = hashlib.sha1("\x1f".join(p or "" for p in parts).encode("utf-8"))
    return digest.hexdigest()[:length]


def estimate_tokens(text: str) -> int:
    """Deliberately pessimistic token count.

    Devanagari tokenises far worse than ASCII (roughly 1 token per 2 characters
    against 1 per 3.5), so counting them separately keeps the "does this fit in
    the TPM budget" check honest instead of optimistic.
    """
    text = text or ""
    dev = sum(1 for ch in text if "ऀ" <= ch <= "ॿ")
    return int(dev / 2 + (len(text) - dev) / 3.5) + 8


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return (cut or text[:limit]).rstrip(" ,;।-") + "…"


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
class HttpError(Exception):
    def __init__(self, status: int, body: str = ""):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.body = body


def http_get(url: str, *, timeout: int = config.FEED_TIMEOUT,
             ua: str = config.FEED_UA, retries: int = config.FEED_RETRIES,
             headers: dict | None = None) -> bytes:
    """GET with bounded retries and a hard cap on the body size.

    The cap matters because the bytes go straight into xml.etree, which is
    documented as vulnerable to entity-expansion blowups on hostile input.
    """
    request_headers = {"User-Agent": ua, "Accept": "*/*",
                       "Accept-Language": "hi-IN,hi;q=0.9,en;q=0.8"}
    request_headers.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=request_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(config.MAX_RESPONSE_BYTES)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read(8192).decode("utf-8", "replace")
            except Exception:
                pass
            last = HttpError(exc.code, body)
            if exc.code in (400, 401, 403, 404, 410):
                break          # not worth retrying a definitive rejection
        except Exception as exc:
            last = exc
        if attempt < retries - 1:
            time.sleep(2 ** attempt)
    raise last if last else HttpError(0, "unknown error")


def post_json(url: str, payload: dict, *, api_key: str,
              timeout: int = config.GROQ_TIMEOUT) -> dict:
    """Single POST of a JSON body. Retries are the caller's business — for the
    Groq client the right retry depends on which key and which model failed."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": config.GROQ_UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(16384).decode("utf-8", "replace")
        except Exception:
            pass
        raise HttpError(exc.code, body) from exc
