"""Constants and tunables for the /breaking generator.

Everything that a human might want to change without reading code lives here or
in `data/feeds.json`. No behaviour, no imports from the rest of the package.
"""

from __future__ import annotations

import os
from datetime import timezone, timedelta
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # pragma: no cover - tzdata missing on a minimal runner
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
PKG = Path(__file__).resolve().parent
ROOT = PKG.parent.parent                       # repo root
BREAKING_DIR = ROOT / "breaking"
TEMPLATES = PKG / "templates"
DATA = PKG / "data"
STATE_PATH = DATA / "state.json"
FEEDS_PATH = DATA / "feeds.json"

SITE = "https://www.manzill.com"
BREAKING_URL = f"{SITE}/breaking"
ARCHIVE_URL = f"{SITE}/breaking/archive"

# The publisher identity used in JSON-LD and in the Google News sitemap. The
# news:publication name MUST match the publication registered in Google
# Publisher Center or the news sitemap is ignored outright.
PUBLICATION_NAME = "जयपुर न्यूज़ | Jaipur News"
PUBLICATION_SHORT = "Jaipur News"
PUBLICATION_LANG = "hi"

# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
# Google News serves a fuller feed to a browser-shaped UA. Groq must NOT get
# this one — it sits behind a WAF that rejects spoofed browser signatures — so
# the API client uses GROQ_UA instead.
FEED_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/125.0.0.0 Safari/537.36")
GROQ_UA = "Manzill-BreakingNews/1.0 (+https://www.manzill.com/breaking)"

FEED_TIMEOUT = 12          # seconds per feed
FEED_RETRIES = 3
FEED_PHASE_BUDGET = 120    # seconds for the whole fetch phase
MAX_RESPONSE_BYTES = 4 * 1024 * 1024   # cap before handing bytes to the XML parser

# --------------------------------------------------------------------------- #
# Groq
# --------------------------------------------------------------------------- #
GROQ_BASE = "https://api.groq.com/openai/v1"
GROQ_TIMEOUT = 90

# Ordered: primary is tried first, reserve is held back until the other two have
# both failed on the same request. This is the user's "give one for fallback".
GROQ_KEY_ENV = ("GROQ_API_KEY", "GROQ_API_KEY_2", "GROQ_API_KEY_3")

# Groq retires model IDs with little notice, so treat these as preferences, not
# guarantees: the client intersects them with a live GET /models before use.
WRITER_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b",
                 "llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
EDITOR_MODELS = ["openai/gpt-oss-20b", "openai/gpt-oss-120b",
                 "llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
MODEL_EXCLUDE = ("whisper", "embed", "tts", "guard", "vision", "distil")

EDITOR_MAX_TOKENS = 2500
WRITER_MAX_TOKENS = 4500
TAIL_MAX_TOKENS = 2000
EDITOR_TEMPERATURE = 0.2
WRITER_TEMPERATURE = 0.35

# Free-tier tokens-per-minute headroom. The editor and writer passes each fit
# under this on their own but not back to back, so the client paces reactively:
# it only waits after an actual 429/413, never speculatively.
TPM_BUDGET = 7000

# --------------------------------------------------------------------------- #
# Editorial policy
# --------------------------------------------------------------------------- #
# The beat is a GATE, not a tiebreak. A pick whose beat is outside this set is
# rejected in code regardless of how convincing the model's prose was.
BEATS = ("corruption", "negligence", "state_excess",
         "service_failure", "citizen_demand", "oversight")

# Below this the story does not indict anyone badly enough to lead an
# accountability page, and the run takes the keep-last-page path.
MIN_SEVERITY = 4

MAX_CANDIDATES = 40        # cluster headlines shown to the editor pass
MAX_EVIDENCE = 12          # source items handed to the writer pass
TIMELINE_MAX = 14
TIMELINE_RECENT = 8        # newest N kept in full before older ones are thinned
MAX_SOURCE_CARDS = 6
MAX_OTHER_STORIES = 6
MIN_FACTS = 3
MIN_DEVELOPMENTS = 2
MIN_QUESTIONS = 2

# Rollover. The model states a preference; these thresholds decide.
LEAD_MAX_HOURS = 6         # a new story may take over after this
LEAD_HARD_HOURS = 24       # nothing leads for longer than this
LEAD_STALE_HOURS = 8       # no new evidence for this long -> stop leading
SEVERITY_JUMP = 2          # a materially worse indictment wins immediately

# Lead-eligibility. A story may LEAD only while it is still being reported: it has
# an item dated within this window, or an item first seen this run (which covers
# the undated items Google News serves). A story whose reporting has dried up
# drops out of lead contention on its own and moves to "यह भी ब्रेकिंग", so a
# concluded event never dominates the live page a day later. Same value as the
# staleness ceiling by design — "no new evidence for LEAD_STALE_HOURS" and "not
# fresh enough to lead" are the same line.
LEAD_FRESH_HOURS = LEAD_STALE_HOURS

# Last resort ("filler"): when nothing currently clears the accountability gate,
# the page still leads with the most prominent CURRENT breaking story rather than
# sitting on a dead one. Filler is never sticky — any accountability story that
# surfaces reclaims the lead. FALLBACK_BEAT is outside BEATS on purpose (it is not
# an accountability verdict) and FALLBACK_MIN_QUESTIONS drops the accountability-
# questions floor for a general write-up.
FALLBACK_BEAT = "breaking"
FALLBACK_MIN_QUESTIONS = 0

# Continuation: the same news reported the next day must keep leading and keep
# its accumulated timeline instead of resetting to a fresh one-day page. The
# cluster id (a 14-word hash) drifts as an ongoing story's vocabulary shifts, so
# identity is decided by *content overlap* against the stored lead's distinctive
# words — a Jaccard at/above CONTINUATION_SIM, or an absolute overlap of at least
# CONTINUATION_OVERLAP words (containment, for when one day's report is much
# wordier than the other). Domain overlap is deliberately not used: unrelated
# Jaipur stories share the same big outlets. A continuation takes over regardless
# of the age ceilings, because it *is* the current lead continuing; a genuinely
# different story is still bound by SEVERITY_JUMP and the ceilings below.
CONTINUATION_SIM = 0.4
CONTINUATION_OVERLAP = 5

# Raw token overlap cannot see across scripts: a Hindi story and its English
# twin ("करणी सेना" / "Karni Sena") share not one word, so a lead anchored on a
# Hindi outlet reads as a *different story* the hour an English outlet's report
# wins the cluster — and the accumulated timeline is thrown away. The cross-script
# channel folds both vocabularies to a phonetic skeleton (hindi.fold_token) and
# needs this many distinct folded matches. Lower than CONTINUATION_OVERLAP on
# purpose: only proper nouns and loanwords survive transliteration cleanly, so
# the same real overlap yields fewer matches. It is consulted ONLY when the two
# vocabularies are in different scripts and share no raw word, so a same-script
# comparison behaves exactly as it always has.
CONTINUATION_CROSS_OVERLAP = 3

# Restatement folding. `development_key` hashes the first 64 normalised
# characters, so the same fact told again in different words survives as a new
# step: on 5 अगस्त the timeline carried "पुलिस ने जलधारा के बाद भी लाठीचार्ज जारी
# रखने का कारण ... बताया" four times over and the UGC rallies three times, 14 rows
# for 9 facts. Two rows are the same development when the smaller one's
# distinctive vocabulary is this far contained in the larger one's.
#
# CONTAINMENT, not Jaccard, and measured on this page's own timeline: Jaccard
# cannot separate these at all (the loosest true restatement scored 0.31, below
# the closest distinct pair at 0.33) because it penalises the length gap between
# a terse first report and a fuller retelling. On containment the true
# restatements chain together from 0.55 up while distinct rows never exceed 0.50.
# The value sits mid-band — above 0.50, below the 0.67 where the chains break.
#
# Deliberately conservative, for the reason store.py already records about the
# old ordinal-label cap: losing a sourced development is strictly worse than a
# repetitive-looking page, so this under-merges rather than over-merges.
DEVELOPMENT_SIM = 0.6

# ...and both rows must carry at least this many distinctive words before that
# containment means anything. A two-word row is "contained" in everything that
# shares those two words, so without a floor the shortest step on the page folds
# into whichever longer one happens to overlap it. Real developments on this page
# carry 5-10 distinctive words; only degenerate text falls below.
DEVELOPMENT_MIN_TERMS = 4

ARC_SPAN_DAYS = 7          # timeline points older than this are not this story
RECOVERABLE_ARCS = 3       # retired stories whose timeline is kept for recovery
ENRICH_MAX_AGE_DAYS = 3    # an item older than this cannot join a live story
SEEN_RETENTION_DAYS = 7
STORY_LOG_DAYS = 30

# Skip the expensive writer pass when the feeds returned nothing new and the
# current lead is still fresh.
MAX_STALE_HOURS = 3

# Closed set of non-clock timeline labels. Anything else the model invents is
# coerced away, so it can never fabricate a time it does not have.
DATE_LABELS = ("पृष्ठभूमि", "घटना के बाद", "जाँच के दौरान",
               "अब तक", "ताज़ा स्थिति", "आगे")

# An allegation needs an attribution marker in the same sentence, or the whole
# response is rejected. This is the defamation guard.
ALLEGATION_TOKENS = ("आरोप", "भ्रष्टाचार", "घोटाला", "रिश्वत", "घूस", "लापरवाही",
                     "गबन", "अनियमितता", "धोखाधड़ी", "मिलीभगत", "ज्यादती")
ATTRIBUTION_MARKERS = ("के अनुसार", "ने कहा", "ने आरोप", "के हवाले", "ने बताया",
                       "के मुताबिक", "रिपोर्ट में", "ने दावा", "के अनुसार,",
                       "ने माँग", "ने मांग", "के अनुसार।")

MAX_DROP_RATIO = 0.30      # >30% of generated items dropped -> reject the run

# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
# Bump to force every page to re-render after a template change even when the
# story itself has not moved.
RENDER_VERSION = "4"

# Auto-refresh on the live page only. The frozen archive pages never carry it.
LIVE_REFRESH_SECONDS = 900

CONTRACT_MODE = os.environ.get("BREAKING_CONTRACT_MODE", "strict")
DRY_RUN = os.environ.get("BREAKING_DRY_RUN", "false").lower() == "true"
