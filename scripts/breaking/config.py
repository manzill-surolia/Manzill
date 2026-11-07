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
# The editor must go first to a model that accepts `response_format:
# json_schema`. Groq answers 400 "parameter refused" for gpt-oss-20b, and the
# client then drops to unconstrained json_object mode — where a 20b model
# returns answers malformed enough that the gate reads them as "nothing
# qualifies" and the page leads with a press release. 120b takes the schema; it
# is what the writer has been using successfully all along.
EDITOR_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b",
                 "llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
MODEL_EXCLUDE = ("whisper", "embed", "tts", "guard", "vision", "distil")

# The editor's answer is small — an index, a beat, a severity, a clause, and a
# partition of the slate. 2500 was headroom nobody used, and it was headroom
# charged against the same 7000 TPM the candidate list has to fit inside. Spent
# on candidates instead: see MAX_CANDIDATES.
EDITOR_MAX_TOKENS = 1600
WRITER_MAX_TOKENS = 4500
TAIL_MAX_TOKENS = 2000
EDITOR_TEMPERATURE = 0.2
WRITER_TEMPERATURE = 0.35

# Free-tier tokens-per-minute headroom. The editor and writer passes each fit
# under this on their own but not back to back, which is what
# MIN_CALL_GAP_SECONDS below exists to space out. Still used to size the editor
# slate (see MAX_CANDIDATES).
TPM_BUDGET = 7000

# Hard floor between two calls that actually SPENT tokens. The editor (~4.8k) and
# the writer (~6.1k) cannot share a minute under TPM_BUDGET, and pacing off
# util.estimate_tokens instead would be pacing off a guess — that helper is
# deliberately pessimistic about Devanagari, while Groq meters real consumption.
# A flat floor does not care whether the estimate was right.
#
# 65 rather than 60: the window is Groq's to define and its clock is not ours,
# so the extra five seconds is the margin that stops a boundary run 429ing.
MIN_CALL_GAP_SECONDS = 65

# The run's own clock. Each AI call costs about a minute of gap on the free
# tier, and the harness can now spend a few more than it used to — a tool round,
# a fixer pass, a second candidate — so every optional call first checks that
# its gap plus the call itself still fits before RUN_DEADLINE_SECONDS. Measured
# from Runner construction, which is before the feed sweep; the workflow's
# timeout-minutes keeps headroom above this for setup, the font step and the
# commit. The first editor and writer calls are never skipped: they are the run.
RUN_DEADLINE_SECONDS = 540
CALL_SECONDS_ESTIMATE = 40

# --------------------------------------------------------------------------- #
# Editorial policy
# --------------------------------------------------------------------------- #
# There is no beat enum. The gate used to be membership of a six-name tuple, and
# the editor prompt had to define all six for the model to answer in them —
# which is how a police raid led the page: "state_excess" was defined as
# "custodial harm, lathicharge, illegal detention", and a raid that detains
# eleven people matches that shape without being that thing. The gate is now the
# editor's own answer to one question (`against_state` in EDITOR_SCHEMA), and
# `beat` is free text kept for the writer's direction line and the story log.

# Below this nothing at all is being alleged against anyone. Kept low on
# purpose: the gate above is what decides whether a story is adversarial, and a
# small, local, single-outlet failure is still this page's beat. A high floor
# here only rejects the quiet stories the recheck pass exists to find.
MIN_SEVERITY = 3

# The heuristic pick's floor, used only when Groq gave no usable answer at all.
# It was 30, tuned against a keyword table that could not see a protest march;
# with the vocabulary score.py now carries, a real Jaipur protest scores in the
# 30s-60s and a genuinely empty day still lands under this.
HEURISTIC_FLOOR = 22

# The slate shown to the editor pass. Bigger than it looks like it needs to be
# because the slate is now ordered by *locality and activity*, not by keyword
# score (see cluster.rank_for_slate): the model is meant to read today's Jaipur
# news and decide for itself, so coverage matters more than depth per item.
# Sized against the free tier, not chosen round: EDITOR_SYSTEM (~1750 tokens)
# + EDITOR_MAX_TOKENS (1600) + ~73 tokens per compact candidate line has to stay
# under TPM_BUDGET. 44 lands near 6550 by util.estimate_tokens, which is
# deliberately pessimistic about Devanagari. Raising this means shortening the
# prompt or the per-candidate line first — check with estimate_tokens.
MAX_CANDIDATES = 44        # cluster headlines shown to the editor pass
RECHECK_CANDIDATES = 30    # the second, unseen slate handed to the recheck pass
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

# There is no filler. The page previously kept itself current between
# accountability events by leading with "the most prominent CURRENT breaking
# story", ranked by outlet count — which is a press-release detector, because
# government events are the most syndicated copy on the wire. That path put a
# BRICS tourism working-group meeting on the front page for an hour while a
# protest march sat below it, and 21 consecutive runs never left it.
#
# The order now is: editor pass -> recheck pass -> continue the running story's
# timeline -> keep the last page. A story that is not against the state does not
# lead, on any path. `lead["general"]` survives only so stored state and the
# frozen archive keep loading; it is never set true again.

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

# Trending (trendingnewscheck). "Is this story being actively reported right
# now?" — measured over a short window, because the page runs every hour or
# so and a story's pickup rate is what distinguishes a developing story from one
# the wire has moved past. Either threshold is enough; a story whose last three
# hours are slower than the three to nine before it is fading, not trending.
TREND_WINDOW_HOURS = 6
TREND_MIN_OUTLETS = 2      # distinct outlets inside the window
TREND_MIN_REPORTS = 3      # or this many reports inside the window

# Repetition (newsrepetitioncheck). New reports on the running story that add
# no development word the page has not already published, and fewer than this
# share of new distinctive words, are the story being re-told, not developing.
REPEAT_NOVELTY = 0.5
# Words that mark a new development in a running story, on top of the scorer's
# accountability vocabulary and ACTION_MARKERS.
DEVELOPMENT_MARKERS = ("इस्तीफा", "कोर्ट", "हाईकोर्ट", "सुनवाई", "जमानत",
                       "मुआवजा", "रिपोर्ट सौंपी", "बयान")
# A candidate the page already led and retired inside this window is tagged
# ALREADY LED for the orchestrator, so yesterday's story is not re-led unless it
# carries something new. story_log keeps `words` this long for that match.
RECENTLY_LED_DAYS = 3

ARC_SPAN_DAYS = 7          # timeline points older than this are not this story
RECOVERABLE_ARCS = 3       # retired stories whose timeline is kept for recovery
ENRICH_MAX_AGE_DAYS = 3    # an item older than this cannot join a live story
SEEN_RETENTION_DAYS = 7
STORY_LOG_DAYS = 30

# The run ledger (state["run_log"]): one compact entry per run, newest first,
# so "why has the page not moved?" is answered from state.json instead of by
# reading a day of Actions logs. check_breaking_health.py reads it, and calls a
# story stuck when it has led this long while runs kept trying to replace it.
RUN_LOG_MAX = 48
STALE_ALERT_HOURS = 18

# Skip the expensive writer pass when the feeds returned nothing new and the
# current lead is still fresh.
MAX_STALE_HOURS = 3

# Closed set of non-clock timeline labels. Anything else the model invents is
# coerced away, so it can never fabricate a time it does not have.
DATE_LABELS = ("पृष्ठभूमि", "घटना के बाद", "जाँच के दौरान",
               "अब तक", "ताज़ा स्थिति", "आगे")

# Public bodies. Shared by the scorer (a story only counts as accountability
# journalism when the *state* is the subject) and by the defamation guard below,
# which needs the same notion of "a named official actor". One definition, so the
# two can never disagree about what the state is.
INSTITUTIONS = (
    "सरकार", "प्रशासन", "नगर निगम", "जेडीए", "जलदाय", "डिस्कॉम", "विद्युत निगम",
    "पुलिस", "थाना", "कलेक्टर", "मंत्री", "विधायक", "सांसद", "महापौर", "आयुक्त",
    "तहसील", "पंचायत", "बोर्ड", "निगम", "विभाग", "सरकारी", "मंत्रालय", "अधिकारी",
    "ठेकेदार", "हाईकोर्ट", "उच्च न्यायालय", "नगर पालिका", "आरटीओ", "रीको",
    # The political layer of the state. Leaving these out meant a story about
    # the legislature named no "public body" as far as score_text could tell, so
    # every assembly story was HALVED by the no-institution branch — which is
    # most of how a protest march from Poddar School to the Vidhan Sabha scored
    # zero and was never shown to the editor pass at all.
    "विधानसभा", "सदन", "विपक्ष", "मुख्यमंत्री", "सीएम", "स्पीकर", "राज्यपाल",
    "सचिवालय", "शिक्षा विभाग", "जनप्रतिनिधि", "सत्तापक्ष",
    "government", "administration", "municipal", "corporation", "jda", "police",
    "collector", "minister", "mla", "mp ", "mayor", "commissioner", "department",
    "official", "contractor", "high court", "state", "civic", "phed", "discom",
    "assembly", "opposition", "chief minister", "speaker", "governor",
    "secretariat",
)

# Enforcement and oversight agencies. Kept separate from INSTITUTIONS on purpose:
# the scorer already credits these through its own keyword table, so folding them
# in would double-count them and move every existing score. The defamation guard
# uses INSTITUTIONS + AGENCIES, because for attribution what matters is only
# whether a real public body is named as the actor.
AGENCIES = ("एसीबी", "ब्यूरो", "सीबीआई", "ईडी", "एसओजी", "एटीएस", "विजिलेंस",
            "लोकायुक्त", "निगरानी", "acb", "cbi", "ed ", "sog", "ats")

ATTRIBUTING_BODIES = INSTITUTIONS + AGENCIES

# An allegation needs an attribution marker in the same sentence, or the whole
# response is rejected. This is the defamation guard.
ALLEGATION_TOKENS = ("आरोप", "भ्रष्टाचार", "घोटाला", "रिश्वत", "घूस", "लापरवाही",
                     "गबन", "अनियमितता", "धोखाधड़ी", "मिलीभगत", "ज्यादती")
ATTRIBUTION_MARKERS = ("के अनुसार", "ने कहा", "ने आरोप", "के हवाले", "ने बताया",
                       "के मुताबिक", "रिपोर्ट में", "ने दावा", "के अनुसार,",
                       "ने माँग", "ने मांग", "के अनुसार।")

# The same attributions with words between the speaker's "ने" and the verb. The
# fixed markers above only see the adjacent form, so "परिवार ने यह दावा किया"
# read as unattributed and rejected a whole run on 29 Sep. The gaps are closed
# sets rather than wildcards on purpose: "अधिकारियों ने घूस लेकर कहा" is the page
# asserting a bribe, not relaying anyone's claim, and must stay rejected.
ATTRIBUTION_PATTERNS = (
    r"ने\s+(?:(?:यह|ऐसा|भी|फिर|साफ|स्पष्ट|खुलकर)\s+)+(?:दावा|आरोप|कहा|बताया|माँग|मांग)",
    # "X ने Y पर … आरोप लगाया" — someone named accusing someone named.
    r"ने\s+(?:\S+\s+){1,3}?पर\s+(?:\S+\s+){0,2}?आरोप",
    r"का\s+(?:कहना|आरोप|दावा)\s+है",
)

# Names that contain an allegation token without alleging anything. "भ्रष्टाचार
# निरोधक ब्यूरो" is the ACB — the anti-corruption agency — and reading its name
# as a corruption allegation rejected two write-ups in one run on 28 Sep. These
# are masked before ALLEGATION_TOKENS are looked for; any other offence word in
# the same sentence is still checked.
ALLEGATION_EXEMPT_PHRASES = ("भ्रष्टाचार निरोधक", "भ्रष्टाचार निरोधी",
                             "भ्रष्टाचार निवारण", "भ्रष्टाचार विरोधी")

# The second admissible form of attribution. A sentence like "एसीबी ने … रिश्वत
# लेते गिरफ्तार किया" reports an official act; the agency IS the source, so it
# carries no "के अनुसार" and never will. Requiring a relay phrase there rejected
# precisely the stories this page exists to publish — an ACB arrest, a department
# ordering an inquiry — and one rejection discards the whole run. So a named
# public body followed by "ने" and one of these acts attributes the sentence to
# that body. Naming a department without an act does NOT: that is still the page
# asserting wrongdoing on its own authority, which is what the guard is for.
ACTION_MARKERS = ("गिरफ्तार", "पकड़ा", "ट्रैप", "मामला दर्ज", "मुकदमा दर्ज",
                  "एफआईआर", "प्राथमिकी", "कार्रवाई", "जांच के आदेश",
                  "जाँच के आदेश", "जांच शुरू", "जाँच शुरू", "निलंबित",
                  "बर्खास्त", "मुअत्तल", "आरोप पत्र", "चालान पेश", "नोटिस जारी",
                  "नोटिस", "सील", "जब्त", "बरामद", "छापा", "सस्पेंड")

MAX_DROP_RATIO = 0.30      # >30% of generated items dropped -> reject the run

# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
# Bump to force every page to re-render after a template change even when the
# story itself has not moved.
RENDER_VERSION = "6"

# संबंधित खबरें — other dated pages with the same topic as the page's lead (see
# related.py and topics.py), at most RELATED_LIMIT. When no other day shares the
# topic, the section is "और खबरें" with the latest RELATED_FALLBACK days.
RELATED_LIMIT = 6
RELATED_FALLBACK = 3
# A story that held the page for several days left a snapshot on each, and only
# one of them is shown. "The same story" is the clusterer's merge threshold on
# the headlines, within this many days of each other: headline overlap alone
# cannot tell two ACB arrests apart, since their headlines share a formula.
RELATED_SAME_STORY_DAYS = 3

# The footer sitemap lists one month's days, only its newest SITEMAP_DAYS of them
# ("सितंबर 2026 — 30 · 29 · 28 · 27 · 26 · 25 · 24"); every other day is reached
# through the archive link. news.manzill.com's footer uses the same cap
# (DAY_LINKS_MAX in its scripts/gen-daily.js), so the two stay consistent.
SITEMAP_DAYS = 7

# Auto-refresh on the live page only. The frozen archive pages never carry it.
LIVE_REFRESH_SECONDS = 900

CONTRACT_MODE = os.environ.get("BREAKING_CONTRACT_MODE", "strict")
DRY_RUN = os.environ.get("BREAKING_DRY_RUN", "false").lower() == "true"
