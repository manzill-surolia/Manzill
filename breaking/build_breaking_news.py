#!/usr/bin/env python3
"""Generate www.manzill.com/breaking — a live, AI-authored, single-story breaking-news page
for JAIPUR: the city's top story right now, one at a time. NO topic gate — crime, civic, courts,
administration and politics all compete on the same three tests: local, happening now, most covered.
Among those, WATCHDOG news leads (corruption, state excess, official failure, oversight acting on the
state), because coverage breadth answers "what is talked about most", not "what matters most".

Pipeline: fetch Google News RSS (Jaipur queries) -> drop digest/roundup items -> cluster, merge the
clusters that describe the SAME event (merge_events), keep Jaipur stories -> pick a single fresh
lead = the story the MOST media outlets are covering (source count governs) -> search the web for
RELATED coverage of that one story and fold it in (enrich_lead) -> archive every story's multi-day
arc (rolling 30 days) -> ask Groq (OpenAI-compatible) for a Hindi write-up with a rich, timestamped,
sourced timeline, led by whichever source challenges the government/system if one does -> render
breaking/index.html (+ RSS + news sitemap) and persist
breaking/data/{state,archive}.json. On a day with no fresh story the last page is kept.

Runs from GitHub Actions on a ~20 min cron. No server, no secrets in the page:
the Groq key is read from the GROQ_API_KEY environment variable only.

Usage:
    python breaking/build_breaking_news.py            # full run (needs GROQ_API_KEY)
    python breaking/build_breaking_news.py --no-ai    # render from feeds only
"""

from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # pragma: no cover - fallback if tzdata unavailable
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).resolve().parent.parent
OUT_HTML = ROOT / "breaking" / "index.html"
RSS_PATH = ROOT / "breaking" / "rss.xml"
NEWS_SITEMAP_PATH = ROOT / "breaking" / "sitemap.xml"
STATE_PATH = ROOT / "breaking" / "data" / "state.json"
# Rolling ~30-day archive of each ongoing story's development points, so the AI can
# narrate the full multi-day arc (Google News RSS only exposes ~24-48h).
ARCHIVE_PATH = ROOT / "breaking" / "data" / "archive.json"
ARCHIVE_DAYS = 30
# Optional manual pin: force a chosen story to lead (by keywords or an explicit URL).
# See load_override(); also fed by the FORCE_QUERY/FORCE_URL/FORCE_HEADLINE workflow inputs.
OVERRIDE_PATH = ROOT / "breaking" / "data" / "override.json"
# The page moved to /breaking; the retired /breaking-news folder is deleted each run.
OLD_DIR = ROOT / "breaking-news"

SITE = "https://www.manzill.com"
PAGE_URL = SITE + "/breaking"
NEWS_SITE = "https://news.manzill.com"

# Google-News sitemap field (see render_news_sitemap). Must match the publication name registered in
# Google Publisher Center, or the news markup is not honoured.
NEWS_PUBLICATION_NAME = "Manzill"

# Bump whenever the rendered output (template/RSS/sitemap format) changes. A mismatch
# with the value stored in state forces a one-time re-render even when the feed is
# unchanged, so a redesign rolls out on the next scheduled run without a manual push.
RENDER_VERSION = "50"

# --- Groq TPM budget ------------------------------------------------------- #
# Groq bills prompt_tokens + max_tokens against a per-minute cap; exceeding it returns HTTP 413 and
# the page falls back to the empty Hindi holding scaffold. The prompt is Devanagari-heavy (Hindi
# tokenizes expensively), so a growing prompt silently drifts over the cap. Check any prompt change
# with `python breaking/check_tpm.py` (offline estimate) or `--api` (Groq's exact prompt_tokens).
GROQ_TPM_LIMIT = 8000        # the account tier's tokens-per-minute cap
# Output cap; prompt + this must stay < GROQ_TPM_LIMIT (5200 → 413, so 4500 is the baseline). It was
# briefly cut to 4000 to squeeze the classifier into the same minute, and that broke the page: the
# write-up is produced by a REASONING model, so tokens go to thinking first, and at 4000 the answer
# stopped before its last four fields — the स्रोत titles, यह भी ब्रेकिंग, जवाबदेही के सवाल and आगे
# क्या all vanished from the live page. The passes are paced a minute apart now (see
# GROQ_PASS_GAP_SECONDS), so each owns a full window and this can stay at the known-good value.
GROQ_MAX_TOKENS = 4500
TPM_BUDGET = 7000            # design ceiling for (est. prompt + max_tokens); ~1000 tokens of margin

# --- The watchdog classifier ----------------------------------------------- #
# A SECOND, tiny Groq call that reads the day's candidate headlines and names the one that most holds
# power to account. It exists because WATCHDOG_KEYWORDS cannot: on 31 Jul the pool held a power cut
# that stopped surgeries at a government hospital, police clearing citizens off a road for a VIP, an
# eye-infection outbreak after cataract surgery, a trial frozen four months for want of a judge — and
# the keyword list scored every one of them False, because they describe accountability by its
# CONSEQUENCE and the list only knows its vocabulary (bribe, negligence, custodial). No word list
# fixes that; reading the headline does.
#
# Uses a separate key (GROQ_API_KEY_2), and note what that does and does not buy: keys from the SAME
# Groq org share the one 8000 TPM cap, so a second key is extra headroom only when it belongs to a
# separate account. This is written not to care — the request is ~60 output tokens, and whatever it
# costs is reserved out of the main write-up's budget (see groq_analyze), so a single shared cap still
# holds. If the keys really are separate orgs, that reservation is simply unused headroom.
CLASSIFY_KEY_ENVS = ("GROQ_API_KEY_2", "GROQ_API_KEY_3")
# 60 was not enough: gpt-oss-120b is a REASONING model and spends output tokens thinking before it
# answers, so the whole ceiling went to reasoning and Groq returned HTTP 400 json_validate_failed
# with an empty `failed_generation` — the classifier's first live run produced nothing at all.
# 300 -> 600: pass 1 now also returns an event PARTITION of the candidates (see _classify_messages /
# groq_editor), so the answer carries a list of index-groups on top of the scalar pick.
#
# 600 -> 2500, because 600 was still sized for the SCALAR pick. Partitioning up to GROUP_INPUT_MAX
# (40) headlines is a much larger answer AND much harder thinking, and on a reasoner the ceiling
# covers both. Every run after the grouping change died the same way:
#
#   lead editor: 29 headlines, est. 2616 + 600 tokens
#   ! Groq HTTP 400: {"code":"json_validate_failed","failed_generation":""}
#   lead editor: no verdict (HTTP 400) — mechanical rotation decides
#
# An EMPTY failed_generation is the signature of the ceiling going entirely to reasoning — the same
# way the 60-token version failed — so the AI editor was dead on every run and the page was being led
# by the mechanical fallback. Worst case is now 4082 + 2500 = 6582 against the 8000 cap.
# IF YOU RAISE GROUP_INPUT_MAX, RAISE THIS TOO: the answer scales with the number of headlines
# grouped, and test_the_editor_can_afford_to_group_what_it_is_shown holds the two in proportion.
CLASSIFY_MAX_TOKENS = 2500
CLASSIFY_HEADLINES = 20      # candidates shown to the LEAD pick, in coverage order
# The grouping pass sees MORE than the lead pick: the true accountability story is often low-coverage
# and fragmented, so a fragment must not fall off the list before the model can group it back together.
# The Hindi local press is shown here too (group_input), so pass 1 can match a Hindi headline to its
# English twin cross-script.
GROUP_INPUT_MAX = 40

# The Jaipur LOCAL PRESS — outlet-name substrings (lowercased), NOT a topic keyword list. Used to put
# these outlets' source cards first and to break EXACT coverage ties toward locally-covered events; a
# Hindi-edition (Devanagari-titled) source counts as local too (see _is_local_hindi_src).
LOCAL_HINDI_OUTLETS = frozenset({
    "bhaskar", "patrika", "amar ujala", "amarujala", "news18 rajasthan", "rajasthan news18",
    "news18 hindi", "first india", "firstindia", "dainik navajyoti", "navajyoti", "zee rajasthan",
    "etv rajasthan", "rajasthan tak", "pinkcity", "sach bedhadak",
})
LOCAL_HINDI_BONUS = 2.0      # score TIE-BREAK only: <= SOURCE_WEIGHT, so it never overturns coverage
ENRICH_MAX_AGE_DAYS = 14     # enrich_lead never folds an article older than this (no age bound before)
ARC_SPAN_DAYS = 21           # arc points older than the newest by more than this are dropped (outliers)

# --- Pacing the passes ------------------------------------------------------ #
# The run makes THREE Groq calls: pick the watchdog story, write it up, then fill in the critique,
# what-next, source titles and secondary cards. Groq's cap is tokens per MINUTE on a rolling window
# and every key here is on one org, so calls seconds apart share one 8000-token budget — only
# crossing the minute earns a fresh one. 65s of daylight between requests gives each pass a full
# window, which is why the write-up can afford GROQ_MAX_TOKENS 4500 and still leave room for the
# other two. Set GROQ_PASS_GAP_SECONDS=0 for local runs and tests.
GROQ_PASS_GAP_SECONDS = float(os.environ.get("GROQ_PASS_GAP_SECONDS", "65"))

# strftime has no Hindi locale, so map month names for the Hindi date/time strings.
HINDI_MONTHS = [
    "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
    "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
]

# Outlet brand names come from the feeds in English; transliterate the common ones to
# Devanagari so the page stays fully Hindi. Unknown outlets are dropped (no English label).
HINDI_SOURCE = {
    "times of india": "टाइम्स ऑफ इंडिया", "the times of india": "टाइम्स ऑफ इंडिया",
    "hindustan times": "हिंदुस्तान टाइम्स", "ndtv": "एनडीटीवी", "ndtv profit": "एनडीटीवी",
    "india today": "इंडिया टुडे", "the hindu": "द हिंदू", "news18": "न्यूज़18",
    "cnn-news18": "न्यूज़18", "zee news": "ज़ी न्यूज़", "abp news": "एबीपी न्यूज़",
    "abp live": "एबीपी लाइव", "amar ujala": "अमर उजाला", "dainik bhaskar": "दैनिक भास्कर",
    "dainik jagran": "दैनिक जागरण", "jagran": "जागरण", "patrika": "पत्रिका",
    "rajasthan patrika": "राजस्थान पत्रिका", "msn": "एमएसएन", "aaj tak": "आज तक",
    "the indian express": "द इंडियन एक्सप्रेस", "indian express": "इंडियन एक्सप्रेस",
    "economic times": "इकोनॉमिक टाइम्स", "the economic times": "इकोनॉमिक टाइम्स",
    "business standard": "बिज़नेस स्टैंडर्ड", "livemint": "लाइवमिंट", "mint": "मिंट",
    "deccan herald": "डेक्कन हेराल्ड", "firstpost": "फर्स्टपोस्ट", "oneindia": "वनइंडिया",
    "oneindia hindi": "वनइंडिया हिंदी", "jansatta": "जनसत्ता", "navbharat times": "नवभारत टाइम्स",
    "tv9": "टीवी9", "tv9 bharatvarsh": "टीवी9 भारतवर्ष", "the print": "द प्रिंट",
    "theprint": "द प्रिंट", "the wire": "द वायर", "news nation": "न्यूज़ नेशन",
    "free press journal": "फ्री प्रेस जर्नल", "the free press journal": "फ्री प्रेस जर्नल",
    "et now": "ईटी नाउ", "zee business": "ज़ी बिज़नेस", "outlook": "आउटलुक",
    "outlook india": "आउटलुक", "lokmat": "लोकमत", "lokmat times": "लोकमत",
    # Rajasthan-desk + wire + regional outlets that show up in the corruption feeds — added so the
    # source cards carry a real outlet name instead of blanking to "ताज़ा रिपोर्ट".
    "the new indian express": "द न्यू इंडियन एक्सप्रेस", "new indian express": "द न्यू इंडियन एक्सप्रेस",
    "udaipurtimes.com": "उदयपुर टाइम्स", "udaipurtimes": "उदयपुर टाइम्स", "udaipur times": "उदयपुर टाइम्स",
    "punjab kesari english": "पंजाब केसरी", "punjab kesari": "पंजाब केसरी",
    "zoomnews.in": "ज़ूम न्यूज़", "zoom news": "ज़ूम न्यूज़",
    "etv bharat": "ईटीवी भारत", "the news mill": "द न्यूज़ मिल", "edexlive": "एडेक्सलाइव",
    "india's news.net": "इंडियाज़ न्यूज़", "india news": "इंडिया न्यूज़",
    "news18 rajasthan": "न्यूज़18 राजस्थान", "news18 hindi": "न्यूज़18 हिंदी",
    "dna": "डीएनए", "dna india": "डीएनए", "ians": "आईएएनएस", "ani": "एएनआई", "pti": "पीटीआई",
    "the statesman": "द स्टेट्समैन", "national herald": "नेशनल हेराल्ड", "the tribune": "द ट्रिब्यून",
    "tribuneindia": "द ट्रिब्यून", "sambad english": "सम्बाद", "daily pioneer": "द पायनियर",
    "the pioneer": "द पायनियर", "catch news": "कैच न्यूज़", "the logical indian": "द लॉजिकल इंडियन",
    "jaipur stuff": "जयपुर स्टफ", "first india news": "फर्स्ट इंडिया", "first india": "फर्स्ट इंडिया",
    # Outlets observed carrying live Jaipur political stories but still unmapped, so their cards
    # rendered with no publisher at all. Genuine newsrooms only — syndication farms and aggregators
    # are deliberately left out, so they keep resolving to "" (time-only card) rather than getting a
    # Devanagari byline they haven't earned.
    "asianet newsable": "एशियानेट न्यूज़ेबल", "deccan chronicle": "डेक्कन क्रॉनिकल",
    "bhaskar english": "भास्कर", "ani news": "एएनआई", "patrika news": "पत्रिका",
    # The Hindi edition names its outlets by DOMAIN, and _squash_outlet's label fallback cannot
    # reach these: "bhaskar.com" squashes its longest label to "bhaskar", which matches neither
    # "dainikbhaskar" nor "bhaskarenglish". The first live Hindi run logged all three as unmapped,
    # so Dainik Bhaskar finally reached the page and still rendered without a byline.
    "bhaskar": "दैनिक भास्कर", "bhaskar.com": "दैनिक भास्कर",
    "bhaskardigital": "दैनिक भास्कर", "bhaskardigital.com": "दैनिक भास्कर",
    "ndtv rajasthan": "एनडीटीवी राजस्थान", "newstak": "न्यूज़तक", "news tak": "न्यूज़तक",
    "politalks news": "पॉलिटॉक्स", "politalks": "पॉलिटॉक्स",
    "first india news": "फ़र्स्ट इंडिया न्यूज़", "khaskhabar.com": "खास खबर",
    "the assam tribune": "द असम ट्रिब्यून", "the hans india": "द हंस इंडिया",
    "times now": "टाइम्स नाउ", "news on air": "न्यूज़ ऑन एयर", "orissa post": "ओडिशा पोस्ट",
    "the hawk": "द हॉक", "jaipur times": "जयपुर टाइम्स", "construction world": "कंस्ट्रक्शन वर्ल्ड",
    "et realty": "ईटी रियल्टी", "et infra": "ईटी इंफ्रा", "et hr world": "ईटी एचआर वर्ल्ड",
    # Edition-qualified spellings of outlets already mapped above. Squashing alone cannot reach these
    # ("abplive" != "abpliveenglish"), and stripping a trailing "english"/"india"/"hindi" generically
    # would collapse genuinely distinct desks — HINDI_SOURCE already keys "news18 hindi" separately
    # from "news18". So they are listed explicitly.
    "abp live english": "एबीपी लाइव", "construction world india": "कंस्ट्रक्शन वर्ल्ड",
    # Logged as unmapped by recent runs, so their स्रोत cards rendered with no byline at all
    # (PUBLISHER_COVERAGE warned 3 of 7 cards named an outlet). Genuine newsrooms only — "Social News
    # XYZ" is deliberately NOT here: it is a syndication farm, and the rule above is that aggregators
    # keep resolving to "" rather than earning a Devanagari byline.
    "careers360": "करियर्स360", "news24online.com": "न्यूज़24", "news24online": "न्यूज़24",
    "udaipur kiran": "उदयपुर किरण", "medical dialogues": "मेडिकल डायलॉग्स",
    "big news network": "बिग न्यूज़ नेटवर्क",
}

# Feeds spell one outlet three ways — brand ("The News Mill"), bare domain ("thenewsmill.com") and
# sub-domain ("timesofindia.indiatimes.com") — while HINDI_SOURCE is keyed by whichever form happened
# to be seen first. Squashing both sides to letters+digits makes those forms converge, so
# "lokmattimes.com" finds the existing "lokmat times" entry with no new key, and the map keeps
# self-normalising as it grows. Built once at import; both sides go through _squash_outlet so keys
# that already carry a TLD ("udaipurtimes.com", "india's news.net") keep matching too.
_OUTLET_TLD_RE = re.compile(r"\.(?:com|in|net|org|news|co\.[a-z]{2}|[a-z]{2})$")


def _squash_outlet(name: str) -> str:
    n = (name or "").strip().lower()
    n = re.sub(r"^(?:www\.|m\.)", "", n)
    n = _OUTLET_TLD_RE.sub("", n)
    return re.sub(r"[^a-z0-9]", "", n)


_HINDI_SOURCE_SQUASHED = {_squash_outlet(k): v for k, v in HINDI_SOURCE.items()}

# English acronyms / org names → their conventional Hindi form. The page is Devanagari-only, so the
# to_hindi() sanitizer rewrites any of these that slip through the AI's output. Well-known orgs get
# their full Hindi name; the rest are transliterated (see to_hindi). Keys are lowercased; matching is
# whole-token (Latin-boundary) so digits/dates are never touched. Curated to avoid ambiguous
# two-letter English words.
ORG_HI = {
    "jda": "जयपुर विकास प्राधिकरण", "jmc": "जयपुर नगर निगम", "jdc": "जयपुर विकास प्राधिकरण",
    "bjp": "भाजपा", "congress": "कांग्रेस", "inc": "कांग्रेस", "aap": "आम आदमी पार्टी",
    # Student wings and smaller parties that carry Jaipur campus/agitation stories. Without these the
    # Latin strip deletes the acronym outright and the headline loses its actor ("NSUI कार्यकर्ताओं ने"
    # became "कार्यकर्ताओं ने" — who?), or, in an all-Latin title, leaves only punctuation.
    "nsui": "एनएसयूआई", "abvp": "एबीवीपी", "bsp": "बसपा", "rlp": "आरएलपी", "ugc": "यूजीसी",
    "ed": "ईडी", "acb": "एसीबी", "cbi": "सीबीआई", "eow": "आर्थिक अपराध शाखा",
    "rghs": "आरजीएचएस", "rpsc": "आरपीएससी", "reet": "रीट", "neet": "नीट", "gst": "जीएसटी",
    "fir": "एफआईआर", "rti": "आरटीआई", "pil": "जनहित याचिका", "ncr": "एनसीआर",
    "ips": "आईपीएस", "ias": "आईएएस", "ras": "आरएएस", "sho": "एसएचओ", "dsp": "डीएसपी",
    "sdm": "एसडीएम", "sp": "एसपी", "dm": "डीएम", "cm": "मुख्यमंत्री", "pm": "प्रधानमंत्री",
    "mla": "विधायक", "acp": "एसीपी", "ssp": "एसएसपी", "adg": "एडीजी", "dgp": "डीजीपी",
    # Highways. The Latin strip left "NH-48" as a dangling "-48", so the 31 Jul page led with
    # "‑48 गुरुग्राम‑जयपुर कॉरिडोर…" and the timeline repeated it. The number has to survive with its
    # road name attached, and "nh" alone would mangle any word starting with those letters.
    "nh": "राष्ट्रीय राजमार्ग", "nhai": "भारतीय राष्ट्रीय राजमार्ग प्राधिकरण",
    "sh": "राज्य राजमार्ग", "rsrtc": "राजस्थान रोडवेज", "rrts": "आरआरटीएस",
    # District administration, utilities and the hospital every Jaipur referral names. Each was
    # observed being deleted outright by the Latin strip: "ACB ने ADM के पीए को" lost its subject and
    # read "एसीबी ने के पीए को" — an accountability headline with the accused office missing.
    "adm": "अतिरिक्त जिलाधिकारी", "ldm": "अग्रणी जिला प्रबंधक", "pa": "निजी सहायक",
    "pwd": "सार्वजनिक निर्माण विभाग", "phed": "जन स्वास्थ्य अभियांत्रिकी विभाग",
    "jvvnl": "जयपुर विद्युत वितरण निगम", "sms": "एसएमएस", "pocso": "पॉक्सो",
}

# Literal-translation traps: Hindi the model produces by translating an English phrase word-by-word,
# which is already Devanagari (so to_hindi's Latin strip never sees it) but means something else
# entirely. "groundbreaking ceremony" came back as "भूस्खलन समारोह" — भूस्खलन is a LANDSLIDE — on a
# live Jaipur Metro headline. Matched longest-first, and only in two shapes that cannot be a real
# landslide:
#   (a) the explicit compound — "भूस्खलन समारोह/कार्यक्रम";
#   (b) भूस्खलन governed by करना ("भूस्खलन किया/करने/करेंगे") — a landslide is a thing that HAPPENS
#       (भूस्खलन हुआ), never something an agent PERFORMS, so the verb form is always the mistranslation.
# Bare भूस्खलन is deliberately absent: a genuine landslide story must still be able to say it.
TERM_HI = {
    "भूस्खलन समारोह": "शिलान्यास समारोह",
    "भूस्खलन कार्यक्रम": "शिलान्यास कार्यक्रम",
    "भूस्खलन का समारोह": "शिलान्यास समारोह",
    "भूस्खलन किया": "शिलान्यास किया",
    "भूस्खलन करने": "शिलान्यास करने",
    "भूस्खलन करेंगे": "शिलान्यास करेंगे",
    "भूस्खलन कर ": "शिलान्यास कर ",
    "भूमि तोड़ समारोह": "शिलान्यास समारोह",
    "जमीन तोड़ समारोह": "शिलान्यास समारोह",
}

# --------------------------------------------------------------------------- #
# Feeds & scoring
# --------------------------------------------------------------------------- #
GNEWS = "https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
# The HINDI edition of the same search. `ceid=IN:en` above returns Google News's ENGLISH edition and
# nothing else, which is why Dainik Bhaskar, Rajasthan Patrika, Amar Ujala and News18 Rajasthan had
# never once appeared on this page: HINDI_SOURCE has mapped them all along, but the feed could not
# return them. (The one "Bhaskar" in the whole archive is `Bhaskar English`, its English edition.)
GNEWS_HI = "https://news.google.com/rss/search?q={q}&hl=hi&gl=IN&ceid=IN:hi"
# The beat is JAIPUR, whatever is happening. Queries are anchored to Jaipur so the feed stays local,
# and exactly ONE gate applies to the lead race — the locality gate (is_local). There is no topic
# filter: crime, civic, courts, administration and politics are all eligible, and the lead is simply
# the fresh Jaipur story the MOST media outlets cover (source count governs, recency breaks ties —
# see cluster_items/apply_lead). The queries below are broad on purpose, so whatever the city is
# actually talking about reaches the race.
FEED_QUERIES = [
    # Broad Jaipur catch — the day's top developing stories across the city.
    "Jaipur (breaking OR news OR incident OR update OR alert) when:1d",
    # Jaipur crime, accidents & emergencies.
    "Jaipur (crime OR murder OR robbery OR accident OR fire OR blast OR encounter OR arrest "
    "OR clash OR rape OR kidnap OR raid) when:2d",
    # Jaipur politics — parties, leaders, civic body, elections.
    "Jaipur (BJP OR Congress OR MLA OR minister OR politics OR election OR mayor OR councillor "
    "OR \"nagar nigam\" OR JDA OR party) when:2d",
    # Rajasthan state politics seated in Jaipur — assembly, CM, cabinet, secretariat.
    "Jaipur (assembly OR \"vidhan sabha\" OR cabinet OR \"chief minister\" OR government OR governor "
    "OR bill OR session OR protest) when:2d",
    # Jaipur civic life, infrastructure & public affairs.
    "Jaipur (civic OR traffic OR water OR power OR metro OR road OR development OR weather "
    "OR heritage OR health OR school) when:2d",
    # Jaipur protests, agitations & civil-society actions.
    "Jaipur (protest OR agitation OR dharna OR gherao OR rally OR march OR strike "
    "OR demonstration OR \"hunger strike\" OR morcha) when:2d",
    # Widest Jaipur net so a big Jaipur story is never missed by the narrower queries.
    "Jaipur news when:1d",
]

# Wider-window BACKFILL queries. Items from these seed a story's multi-week timeline (the archive)
# but are tagged archival and — being older than FRESH_LEAD_HOURS — can never become the "breaking"
# lead or a visible "यह भी ब्रेकिंग" card. They exist so a story that breaks today can show the
# weeks of prior coverage (background, earlier developments, court/probe steps) that preceded it.
ARCHIVAL_QUERIES = [
    "Jaipur (news OR incident OR case OR probe OR investigation OR court OR development) when:14d",
    "Jaipur (politics OR government OR BJP OR Congress OR MLA OR minister OR assembly "
    "OR election OR JDA OR \"nagar nigam\") when:7d",
]

# HINDI-edition queries — the Jaipur LOCAL PRESS (दैनिक भास्कर, राजस्थान पत्रिका, अमर उजाला,
# न्यूज़18 राजस्थान). Devanagari on purpose: an English query against the Hindi edition returns little,
# because the edition indexes what those outlets actually publish. Broadened to MIRROR FEED_QUERIES so
# the local press is well represented — this is a local page and its coverage should lead, not fill.
#
# These USED to be source-side only (barred from the lead), because a Hindi headline and its English
# twin share almost no tokens, so merge_events()/_headlines_link() could not fold them and the story
# would lead twice. Pass-1 LLM grouping now matches them CROSS-SCRIPT (see group_input /
# merge_by_groups / the hindi_only bar in lead_candidates), so a local-press event leads and its
# outlets appear as the lead's स्रोत. The bar is kept only on the no-AI fallback, where there is no
# cross-script matching. Titles are already Devanagari, so they need no AI translation.
HINDI_QUERIES = [
    "जयपुर समाचार when:1d",
    "जयपुर (अपराध OR हत्या OR लूट OR दुर्घटना OR आग OR मुठभेड़ OR गिरफ्तार OR झगड़ा OR दुष्कर्म OR छापा) when:2d",
    "जयपुर (भाजपा OR कांग्रेस OR विधायक OR मंत्री OR राजनीति OR चुनाव OR महापौर OR पार्षद OR \"नगर निगम\" OR जेडीए) when:2d",
    "जयपुर (विधानसभा OR कैबिनेट OR मुख्यमंत्री OR सरकार OR राज्यपाल OR बजट OR सत्र) when:2d",
    "जयपुर (यातायात OR पानी OR बिजली OR मेट्रो OR सड़क OR विकास OR मौसम OR विरासत OR स्वास्थ्य OR स्कूल) when:2d",
    "जयपुर (विरोध OR प्रदर्शन OR धरना OR घेराव OR रैली OR मार्च OR हड़ताल OR आंदोलन OR मोर्चा) when:2d",
    "जयपुर ताज़ा खबर when:1d",
]

# Hindi-edition BACKFILL (archival): seeds the local-press history of a developing story so its
# timeline can show prior Hindi coverage. Narrower window than the English backfill on purpose.
HINDI_ARCHIVAL_QUERIES = [
    "जयपुर (जांच OR मामला OR अदालत OR घटनाक्रम OR प्रकरण) when:7d",
]

# --------------------------------------------------------------------------- #
# Jaipur locality gate (Jaipur-only)
# --------------------------------------------------------------------------- #
# A story is kept only if it names Jaipur (is_jaipur). Every FEED_QUERIES entry is already
# "Jaipur …"-anchored, so keying on the city name covers the WHOLE city — no enumerated colony/
# landmark list to maintain or keep in sync. `normalize()` keeps "jaipur" in the raw text (it is
# only stripped for clustering, via STOPWORDS).
# "जयपुर" is not decoration: the locality gate reads normalize()d text, and a Hindi-edition headline
# spells the city in Devanagari, so without it every Hindi cluster failed is_jaipur() and was dropped
# by filter_local() before it could reach a यह भी ब्रेकिंग card.
JAIPUR_TERMS = {"jaipur", "jaipurite", "jaipurites", "जयपुर"}

# NOTE: there is no topic GATE. A POLITICAL_KEYWORDS list used to decide which Jaipur stories were
# allowed to lead (politics only, everything else dropped), which is why a quiet political day left
# the page camped on one story: the gate cut ~106 Jaipur clusters to one, and a one-story race cannot
# rotate. Every Jaipur story is eligible. What follows is a PRIORITY, not a gate — nothing is dropped.

# The WATCHDOG beat — news that holds power to account. These stories lead over better-covered
# ordinary news (see is_watchdog/apply_lead), because coverage breadth alone answers "what is being
# talked about most", not "what matters most": a ₹1 lakh ACB bribery trap on an ADM's PA carried two
# outlets against a domestic murder's five, and sat in the secondary pool while the murder led.
#
# This IS a keyword list, and the page deliberately has none for judging an angle — but that rule is
# about FRAMING a story the AI has already read. Selection happens before the single Groq pass (the
# 8000 TPM cap allows exactly one), so it has to be decidable in code. The AI still chooses which
# source's angle and tone to lead with, inside whichever story wins.
#
# Single-word entries match as EXACT tokens (so "trap" never matches "entrapment"); multi-word
# entries match as substrings. Kept tight on purpose: broaden it and the tier stops meaning anything,
# because every day has some story with "delay" in it.
WATCHDOG_KEYWORDS = [
    # corruption
    "bribe", "bribery", "graft", "corruption", "corrupt", "acb", "kickback", "kickbacks",
    "embezzlement", "embezzled", "misappropriation", "scam", "ghotala", "rishwat", "trap",
    "disproportionate assets", "money laundering", "tender scam", "fake degree", "forgery",
    # state excess — power used against citizens
    "custodial", "custody death", "lathicharge", "lathi charge", "water cannon", "water cannons",
    "tear gas", "police firing", "illegal detention", "manhandled", "encounter killing",
    "human rights", "harassment",
    # NOT "detained" on its own: police detaining a murder suspect is ordinary policing, and it
    # marked "Jaipur man beaten to death; three held, minor detained" as accountability news.
    # official failure / negligence
    "negligence", "negligent", "dereliction", "apathy", "denied treatment", "denied admission",
    "unpaid dues", "pending dues", "delayed project", "stalled project", "sewage", "waterlogging",
    "potholes", "encroachment", "illegal construction", "demolition drive",
    # oversight acting on the state
    "strictures", "contempt", "notice to government", "notice to state", "chargesheet",
    "inquiry ordered", "probe ordered", "cag", "lokayukta",
    "vigilance", "ed raid", "cbi", "enforcement directorate", "pil",
    # Dropped as too eager, each observed firing on ordinary news: "collapse"/"collapsed" (a wall
    # falling in the rain), "trap" (any police sting), "suspended"/"suspension" (a match, a licence),
    # "audit" (a company's), "harassment" (a private complaint), "summons" (routine court process).
    # The classifier reads the headline and catches the real ones; this list is only the fallback.
]

# Corporate PR dressed as news — appointments, launches, awards, tie-ups. With the topic gate gone
# these entered the pool (30 Jul: "Hyatt Place Jaipur Malviya Nagar appoints Director of Sales and
# Chief Engineer" reached यह भी ब्रेकिंग). Demoted exactly like ceremonial items: never the lead, never
# a secondary card. A press release about a REAL incident still carries SERIOUS_WORDS and is kept.
PR_KEYWORDS = [
    "appoints", "appointed", "appointment", "elevates", "elevated", "names new", "joins as",
    "unveils", "launches new", "signs mou", "mou with", "partnership with", "ties up",
    "tie-up", "bags award", "wins award", "awarded to", "felicitated with", "announces expansion",
    "opens new outlet", "opens its", "record sales", "clocks", "q1 results", "q2 results",
]

# Words that mark a serious incident. Used ONLY by is_ceremonial() so a tragedy *at* a ceremony
# (a stampede/clash during a rally or yatra) is never demoted as feel-good.
SERIOUS_WORDS = [
    "death", "died", "killed", "dead", "injured", "injury", "stampede", "clash", "lathicharge",
    "lathi charge", "blast", "bomb", "firing", "violence", "attack", "hospitalised", "hospitalized",
]

# Ceremonial / feel-good news that must not lead the "breaking" slot (see is_ceremonial &
# apply_lead). Only demoted when the cluster carries none of SERIOUS_WORDS — a stampede or clash
# *at* a procession/rally is never treated as ceremonial.
CEREMONIAL_KEYWORDS = [
    "yatra", "rath", "procession", "shobha", "festival", "mela", "fair ", "celebration",
    "celebrat", "tradition", "heritage", "inaugurat", "foundation stone", "felicitat",
    "cultural", "jubilee", "anniversary", "devotees", "pilgrim", "temple event", "utsav",
    "mahotsav", "ribbon", "launch event", "felicitation",
]

# Digest / roundup articles ("Jaipur top news today: A, B and C") bundle several unrelated stories
# into one item. Left in, they cluster as a strong "lead" and the AI reproduces the bundle — which is
# exactly the merged-headline failure this page must avoid. Any item whose title matches one of these
# markers is dropped in gather_items() so it can never seed a cluster or contaminate keywords. The
# page is single-story: one incident per page. Matched as substrings against the normalized title.
ROUNDUP_MARKERS = [
    "top news", "top stories", "top 10", "top 5", "top ten", "top five", "news roundup",
    "round up", "roundup", "in brief", "news brief", "briefs", "morning headlines",
    "evening headlines", "headlines today", "today headlines", "top headlines", "news wrap",
    "wrap up", "newswrap", "bulletin", "news bulletin", "aaj ki badi khabar", "aaj ki pramukh",
    "badi khabren", "badi khabar", "mukhya samachar", "surkhiyan", "surkhiyaan",
    "din bhar", "day in pics", "weekly wrap", "recap", "at a glance", "key events",
    # "News Today / आज की खबर" digest family — the LatestLY-style "<City> News Today, <date>: A, B and
    # C" bundles that slipped through in the first run and became the lead. Strong digest signals.
    "news today", "today news", "aaj ki khabar", "aaj ka samachar", "aaj ki taaza khabar",
    "aaj ki taza khabar", "taaza khabar", "taza khabar", "news update", "morning news",
    "evening news", "day in pictures", "live updates", "live news",
]

# Digest lead-in words: when one of these appears BEFORE a colon whose tail is a comma-list of
# several topics ("<City> News Today, July 18: wall collapse, murder case and hospital"), the item is
# a multi-story digest even if its exact phrasing isn't in ROUNDUP_MARKERS. See is_roundup().
_ROUNDUP_LEADIN = ("news", "today", "khabar", "samachar", "roundup", "headline", "bulletin", "wrap")

# Ranking (see cluster_items): the lead is the Jaipur story the MOST media outlets are covering
# ("mode"/breadth of coverage) — no topic gate, so the city's biggest story of any kind leads.
# Coverage GOVERNS; recency (0..1) only breaks ties between equally-covered stories. Ceremonial/
# feel-good items are excluded by the gate in apply_lead / order_secondary rather than penalised, so
# there is no score penalty term. Coverage is counted per EVENT (see merge_events), not per cluster:
# one protest reported by twelve outlets used to split into five clusters of two or three, so the
# most-covered story was systematically undercounted.
SOURCE_WEIGHT = 100.0     # each extra covering outlet outranks any recency gap (recency is always <=1)
# A cluster may LEAD ("breaking now") only if its newest item is this fresh. Older clusters
# (e.g. pulled by the wider-window backfill queries) still seed the archive/timeline but are
# never presented as breaking. Kept moderate (was 36) so a day-old one-off story ages out of the
# lead by the next day and a fresher story takes over. See cluster_items()/apply_lead().
FRESH_LEAD_HOURS = 20.0

# Lead ROTATION. Coverage breadth alone is self-perpetuating: the most-covered story keeps attracting
# new articles, each of which renews its freshness, so it re-wins the lead on every run and the page
# shows one headline for a day or more (only its wording drifting as the AI re-translates it). These
# bound how long any ONE story may hold the top slot, and how long it must wait before retaking it.
# Tenure is measured in WALL-CLOCK hours (not runs), so the heavily-throttled cron can't stretch it.
# Identity comes from the ARCHIVE match (see match_story) — cluster_id() is not stable run-to-run.
LEAD_MAX_HOURS = 6.0       # max continuous hours one story may lead when a rival is comparable
LEAD_COOLDOWN_HOURS = 6.0  # after being demoted, how long before it may lead again

# ...but a genuinely big story shouldn't be bounced off the front page for a minor one every 6h. It
# gets a shorter COOLDOWN rather than a longer tenure, so it returns to the top quickly instead of
# camping there: ~75% of the front page instead of ~50%, while the page still visibly changes at
# least every 6h. "Big" = DOMINANCE, out-covering the best rival by this ratio of distinct outlets.
#
# Extending TENURE for a dominant story was tried and rejected — it re-admits the very bug above. The
# Metro story carried 12 distinct outlets against a next-best of 5, so it would have qualified as
# dominant and camped for two more days. Its 13 articles all describe ONE event (the 22 Jul
# groundbreaking), the last two being slow outlets re-reporting it on 28 Jul. A staleness guard keyed
# on `headline_iso` does not catch that either: that stamp tracks article PUBLICATION time, not
# whether new facts emerged, so a trailing re-report of a week-old ceremony is indistinguishable from
# a real development. Telling those apart needs event dates the feeds don't carry. Hence the weaker,
# bounded lever: a misjudged "dominant" costs a shorter cooldown, never a multi-day camp.
LEAD_DOMINANT_RATIO = 1.5
LEAD_DOMINANT_COOLDOWN_HOURS = 2.0

# How far an ordinary story must out-cover the best WATCHDOG story to lead ahead of it anyway (see
# prefer_watchdog). Deliberately NOT LEAD_DOMINANT_RATIO: that 1.5x answers "may this story come back
# to the top sooner?", where being wrong costs a few hours, and at 1.5x the 3-outlet murder edged out
# the 2-outlet bribery arrest — the exact outcome this change exists to prevent. Overriding the beat
# needs a much wider margin: a 2-outlet corruption story yields only to a 6-outlet one, i.e. to the
# story the city is genuinely living through, not merely to one more outlet having picked it up.
WATCHDOG_OVERRIDE_RATIO = 3.0

# ...and when the classifier picked the story, that bar rises to an absolute one: only a genuinely
# citywide story takes the lead off it. A ratio is the wrong shape here — an accountability story
# often carries ONE outlet (the Janana Hospital power cut did), and 3x of one outlet is three, so a
# routine toll-plaza announcement carried by five would have buried it. That is the complaint this
# whole change exists to answer. Coverage counts how re-reportable a story is; the classifier has
# actually read it, so it takes an event the whole city is covering to outrank its judgement.
WATCHDOG_AI_OVERRIDE_OUTLETS = 8

# Same-EVENT identity (see same_event/merge_events). Same-run clustering at jaccard 0.28 splits one
# real event into several clusters as the wording drifts between outlets — the 30 Jul NSUI water-tank
# protest became FIVE (archive entries cecbeef4ead6 / ac1d894705a8 / c1be718053d7 / 5a39ee95759e /
# 0aa69800b162, pairwise overlap 0.11-0.33). That broke three things at once: coverage breadth was
# split across the fragments, "यह भी ब्रेकिंग" re-listed the lead's own story, and the tenure cap
# below leaked (a capped story simply retook the lead as one of its own fragments, which carried no
# lead stamps and so read as brand-new).
#
# The test is HEADLINE LINKAGE: two clusters are one event when some headline in each shares at least
# this many keywords with the other's. Whole-cluster jaccard cannot do this job — a growing event's
# keyword set dilutes the ratio, so the very clusters that most need merging score lowest — and the
# "distinctive terms" heuristic _lead_query_terms uses for web search drops the subject words
# ("nsui", "water", "tank") in favour of the longest ones.
#
# Only DISTINCTIVE terms count toward these thresholds (see generic_terms). Counting every shared
# word is what put two unrelated murders on one page: the NICU newborn lead and a hotel liquor-bill
# killing shared {strangled, arrested}, which was enough for enrich_lead to fold the hotel story into
# the lead, and the AI then wrote them up as one narrative. Words like "police" and "arrested" say
# nothing about WHICH story this is; "nicu", "liquor" and "nsui" do.
#
# ONE threshold, and the data says where it goes. Replayed over the real headlines behind the 30 Jul
# page, same-story pairs share 2-5 distinctive terms and different-story pairs share 0-1 — the gap is
# between 1 and 2, with no overlap:
#
#   NICU newborn ↔ same story, another outlet      3-4  {allegedly, father, hospital, newborn}
#   hotel killing ↔ same story, another outlet     4    {bill, hotel, liquor, strangled}
#   ACB bribery trap ↔ same story, another outlet  4    {accepting, adm, bribe, lakh}
#   NSUI protest ↔ same story, another outlet      4-5  {climb, nsui, tank, union, water}
#   Metro phase 2 ↔ same story, another outlet     2    {metro, phase}
#   NICU newborn ↔ hotel killing                   1    {strangled}     ← the 30 Jul blend
#   BJP/Congress protest ↔ nomadic-community one   1    {use}
#   CM metro groundbreaking ↔ CM bus flag-off      0    {}
#
# Counting raw keywords needed a looser bar for rotation than for publishing, because the generic
# words drowned the signal; with them struck out one honest threshold serves both.
EVENT_MIN_SHARED = 2

# The GENERIC vocabulary — words that appear in any Jaipur story and so cannot say WHICH story this
# is. Struck out before the shared terms are counted (see distinctive/_headlines_link).
#
# This is a fixed list, and deriving it from the archive instead was tried and rejected. Counting how
# many archived STORIES a term appears in looks self-tuning, and on one snapshot it produced exactly
# the right split — but it is circular: the NSUI protest occupied five archive rows, so "nsui",
# "tank" and "water" each appeared in five "different" stories and were themselves marked generic,
# breaking the very merge the filter exists to make possible. Fragmentation is the disease; a measure
# that fragmentation corrupts cannot be the cure. A fixed list is stable, inspectable, and cheap to
# extend when a new filler word shows up in the logs.
#
# The test is: would this word be equally at home in a story about something else entirely? "police",
# "arrested" and "protest" would. "nsui", "nicu", "liquor" and "metro" would not — those stay out of
# this list, because they are exactly what identifies a story.
GENERIC_TERMS = frozenset("""
police arrested arrest arrests held detained detention custody case cases probe investigation
investigate accused alleged allegedly suspect suspects charged booked fir complaint
death deaths died dies dead killed kill murder murdered body victim injured
official officials officer officers administration department government govt authorities
minister cm chief bjp congress party leader leaders workers activists
protest protests protesting demonstration dharna strike agitation rally march
report reports reported reporting says said told statement claims claimed
big major latest breaking action taken order orders ordered issued
incident several people residents public city area local state district
launch launched launches begins began start started continues continued
demand demands demanded seeks sought row dispute clash use used using
crore crores lakh lakhs rs inr rupees cr project projects scheme schemes work works plan plans
lathi charge lathicharge tear gas cannon baton force
election elections poll polls polling vote votes voting electoral candidate candidates
meeting meet strategy plan planning campaign
court courts supreme high bench judge judges judicial hearing plea petition verdict ruling
""".split()) | frozenset("""
पुलिस गिरफ्तार गिरफ्तारी हिरासत आरोपी आरोप मामला मामले केस जांच जाँच पड़ताल दर्ज थाना
हत्या मौत मृत शव घायल हमला वारदात घटना अपराध चोरी लूट
अधिकारी अधिकारियों प्रशासन विभाग सरकार सरकारी मंत्री नेता कार्यकर्ता
प्रदर्शन विरोध धरना हड़ताल आंदोलन रैली जुलूस
रिपोर्ट बयान कहा बताया दावा आरोपों सूत्रों अनुसार
कार्रवाई आदेश निर्देश फैसला कदम शुरू जारी
लोग लोगों निवासी शहर इलाके क्षेत्र जिला राज्य
करोड़ लाख हजार रुपये रुपए परियोजना योजना काम
युवक युवती महिला पुरुष व्यक्ति शख्स छात्र छात्रा बच्ची बच्चा पिता माँ बेटा बेटी भाई बहन
किया किए की गई गए हुई हुए रहा रहे वाला वाली वाले बड़ा बड़ी सनसनी खुलासा
""".split())
# Devanagari half added after the Hindi edition went live: GENERIC_TERMS was English-only, so
# _headlines_link saw two unrelated Hindi crime stories share {पुलिस, गिरफ्तार, हत्या, किया} — the
# Devanagari spellings of words ALREADY on the English list — and merge_events' single-linkage
# chained them. One live run welded a hunger strike, a murder over eggs, a car crash, an exam scam
# and an infanticide into a single 52-outlet "event", and the स्रोत cards under the NSUI headline
# were five different stories. Same bug the English list exists to prevent, in the other script.
# The last two lines are the ones a reader will doubt, so: they were added because the replay merged
# the Metro Phase-2 groundbreaking with a Manglam Group property launch on {crore, project}, and the
# NSUI water-tank protest with both a Congress detention and a nomadic-communities reservation
# protest on {lathi, charge}. Money, scale and crowd-control words describe HOW a story looks, never
# which story it is. "water" and "phase" are deliberately NOT here — "water tank" and "Metro Phase 2"
# are what those two stories are called.

# Headline stability. When the lead story is unchanged the AI still re-translates its headline every
# run ("ग्राउंडब्रेकिंग" → "भूस्खलन" → "शिलान्यास" → "निर्माण कार्य शुरू" — one event, four wordings),
# which reads as churn and misdates "अंतिम अपडेट". Comparing the two HEADLINES cannot tell a reword
# from a real update: on the observed run of Metro headlines, consecutive rewords score 0.10-0.71
# keyword overlap while a genuinely different story scores 0.17 — the ranges overlap, so no threshold
# separates them. The sound signal is factual instead: keep the published headline while the story is
# the same archived story AND no strictly newer development has been reported (see build()).

# The feed-hash skip (see build()) avoids a Groq call + commit when the lead's coverage is
# unchanged. But a single-source lead's title set never changes, so without an upper bound the page
# — and its "अंतिम अपडेट" stamp — can sit frozen for the whole FRESH_LEAD_HOURS window. This caps
# that: once the last render is older than MAX_STALE_HOURS the run proceeds anyway (re-ranks the
# lead, re-runs enrichment, refreshes the timestamp). Runs are hours apart, so it stays TPM-safe.
MAX_STALE_HOURS = 3.0

# Floor on how many timeline steps the "घटनाक्रम" must show. A genuinely single-source breaking
# story has only one dated point; ensure_timeline_depth() then narrates a relative-labelled arc from
# the already-sourced key_facts/what_next so the timeline is never a lone entry (no fabricated times).
MIN_TIMELINE_STEPS = 4

# Max timeline points NARRATED per story. A weeks-long arc is down-sampled to this many points
# (keeping the first and last, see _arc_sample) so the "घटनाक्रम" still spans शुरुआत → अब. Kept
# deliberately modest (was 30) so each development can be a rich 2-3 sentence, sourced entry instead
# of a one-liner while the single Groq pass stays within the 8000 TPM budget. This only limits how
# many points are narrated in one render; the archive keeps up to ARCHIVE_MAX_POINTS per story.
TIMELINE_MAX = 14

STOPWORDS = set(
    "the a an of to in on for and or with at by from as is are was were be been "
    "over after amid new latest news update jaipur rajasthan india said says say "
    "will has have had its it this that these those into out up down off near "
    "day today man woman year old two three four five "
    # Hindi function words + the Devanagari spellings of the words already stopped above. Without
    # these, "में/से/के/की/और/पर" are the tokens two unrelated Hindi headlines most reliably share,
    # which is exactly how a jaccard threshold welds unrelated stories together.
    "में से के की का को और पर है हैं था थे ने कि जो यह वह इस उस एक दो तीन नहीं भी तक हुई हुए हुआ "
    "जयपुर राजस्थान समाचार खबर आज नई नए बड़ा बड़ी लिए साथ बाद".split()
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "manzill-breaking-news/1.0"
)

GROQ_BASE = "https://api.groq.com/openai/v1"
# Groq sits behind Cloudflare, which returns 403 "error code 1010" (banned browser
# signature) to requests that spoof a browser UA. Send Groq a plain client UA instead;
# the feeds keep using the browser-like USER_AGENT that Google News prefers.
GROQ_UA = "Manzill-BreakingNews/1.0 (+https://www.manzill.com)"
MODEL_PREFERENCE = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
]
# Pass 1 is no longer "pick one integer out of twenty headlines" — it is the EDITOR, weighing six
# rotation signals against an accountability gate, and that is work for a reasoner. The instruct model
# was chosen when this call was a one-line topic classification, and it shows: across four consecutive
# live runs llama-3.3-70b answered `#0` every time — always the top-scored candidate — and re-picked a
# story that had led 0.7h, 3.5h, 2.2h and 2.0h earlier with ZERO new reports since. It reads the
# signals and does not act on them; on 1 Aug it held the front page for four hours on one story.
#
# The original objection to a reasoner here was that thinking ate the token ceiling and returned no
# JSON. That is solved: `reasoning_effort: low` caps the thinking phase and is_reasoning_model() sends
# it only where it is accepted. Pass 1 is also the FIRST call of a run, so it never waits for a pacing
# window — the swap costs no Actions minutes.
CLASSIFY_MODEL_PREFERENCE = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
]


def is_reasoning_model(model: str) -> bool:
    """True if `model` thinks before it answers, and therefore accepts `reasoning_effort`.

    This is not cosmetic. Groq REJECTS the parameter outright on models that don't support it —
    `HTTP 400 "reasoning_effort is not supported with this model"` — so sending it blindly is not the
    harmless no-op an earlier comment here claimed. That claim cost the watchdog classifier its first
    two live runs: classify_model() deliberately prefers a llama INSTRUCT model, which is exactly the
    kind that 400s, so every classifier call failed and WATCHDOG_KEYWORDS decided alone.

    The parameter belongs on the opposite side of that split — the gpt-oss reasoners, where thinking
    tokens come out of the same max_tokens the answer needs. See groq_detail()."""
    return "gpt-oss" in (model or "")


# --------------------------------------------------------------------------- #
# Small utilities
# --------------------------------------------------------------------------- #
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_ist(dt: datetime) -> datetime:
    return dt.astimezone(IST)


def fmt_ist(dt: datetime) -> str:
    return to_ist(dt).strftime("%d %b %Y, %I:%M %p IST")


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


def is_roundup(item: dict) -> bool:
    """True if a feed item is a digest/roundup ("<City> News Today, <date>: A, B and C") that bundles
    several unrelated stories. Such items are dropped before clustering so the page stays single-story.

    Two detectors: (1) any ROUNDUP_MARKERS phrase in the normalized title; (2) a structural check on
    the RAW title — a digest lead-in word (news/today/khabar/…) before a colon whose tail is a
    comma-list of topics. The structural check catches new digest phrasings (e.g. the LatestLY
    "Jaipur News Today, July 18, 2026: wall collapse, murder case and hospital") that (1) would miss,
    while a plain single story ("ACB traps patwari: Rs 50,000 bribe recovered") has no lead-in word
    before its colon and is not flagged."""
    raw = item.get("title", "") or ""
    if any(m in normalize(raw) for m in ROUNDUP_MARKERS):
        return True
    head, sep, tail = raw.lower().partition(":")
    if sep and "," in tail and any(w in head for w in _ROUNDUP_LEADIN):
        return True
    return False


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _cluster_text(cluster: dict) -> str:
    return " ".join(
        normalize(i["title"] + " " + i.get("summary", "")) for i in cluster["items"]
    )


def is_ceremonial(cluster: dict) -> bool:
    """True for feel-good / ceremonial news (yatra, festival, inauguration, felicitation…) that must
    not lead the breaking slot — but NOT when the story carries a serious incident (SERIOUS_WORDS),
    so a stampede or clash *at* a procession/rally is never demoted as feel-good."""
    text = " " + _cluster_text(cluster) + " "
    if not any(c in text for c in CEREMONIAL_KEYWORDS):
        return False
    return not any(w in text for w in SERIOUS_WORDS)


# Built once from WATCHDOG_KEYWORDS: single words are matched as exact tokens, phrases as substrings
# (the same split is_political used, for the same reason — "trap" must not fire on "entrapment").
_WATCHDOG_TOKENS = {kw for kw in WATCHDOG_KEYWORDS if " " not in kw}
_WATCHDOG_PHRASES = [kw for kw in WATCHDOG_KEYWORDS if " " in kw]


def is_watchdog(cluster: dict) -> bool:
    """True when the story holds power to account — corruption, state excess, official failure, or
    oversight acting on the state. These lead over better-covered ordinary news (see apply_lead)."""
    text = " " + _cluster_text(cluster) + " "
    if any(ph in text for ph in _WATCHDOG_PHRASES):
        return True
    return bool(set(text.split()) & _WATCHDOG_TOKENS)


def is_press_release(cluster: dict) -> bool:
    """True for corporate PR — appointments, launches, awards, tie-ups — which is not breaking news
    and must neither lead nor fill a secondary card. A press release reporting a real incident
    (SERIOUS_WORDS) is kept, on the same reasoning that spares a stampede at a festival."""
    text = " " + _cluster_text(cluster) + " "
    if not any(p in text for p in PR_KEYWORDS):
        return False
    return not any(w in text for w in SERIOUS_WORDS)


# --------------------------------------------------------------------------- #
# Feed fetching
# --------------------------------------------------------------------------- #
def http_get(url: str, timeout: int = 20, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_pubdate(raw: str | None) -> datetime:
    if raw:
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            pass
    return now_utc()


def clean_summary(raw: str | None) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:400]


def fetch_feed(query: str, archival: bool = False, hindi: bool = False) -> list[dict]:
    url = (GNEWS_HI if hindi else GNEWS).format(q=urllib.request.quote(query))
    try:
        raw = http_get(url)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        print(f"  ! feed failed ({query}): {exc}", file=sys.stderr)
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        print(f"  ! feed parse error ({query}): {exc}", file=sys.stderr)
        return []

    items = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if not title or not link:
            continue
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None else ""
        # Google News titles look like "Headline - Source"; drop the suffix.
        if source and title.endswith(" - " + source):
            title = title[: -(len(source) + 3)].strip()
        elif " - " in title:
            head, _, tail = title.rpartition(" - ")
            if head and len(tail) < 40:
                title, source = head.strip(), source or tail.strip()
        items.append(
            {
                "title": title,
                "link": link,
                "source": source,
                "published": parse_pubdate(item.findtext("pubDate")),
                "summary": clean_summary(item.findtext("description")),
                # archival=True items come from the wider-window backfill queries: they seed the
                # timeline/archive but are too old to lead or show as a "breaking" card.
                "archival": archival,
                # hindi=True items come from the Hindi edition. Unlike archival ones these ARE fresh,
                # so age alone would let them lead — `hindi_only` is what holds them out of that race.
                "hindi": hindi,
            }
        )
    return items


def gather_items() -> list[dict]:
    seen: dict[str, dict] = {}

    def consider(it: dict) -> None:
        if is_roundup(it):
            return  # drop digest/roundup items — they merge unrelated stories into one headline
        key = normalize(it["title"])[:80]
        if not key:
            return
        prev = seen.get(key)
        # Prefer a fresh (non-archival) sighting over a backfill duplicate; otherwise the newest.
        # A tuple compare: (is_fresh, published) — True sorts above False, then newer wins.
        if prev is None or (not it.get("archival", False), it["published"]) > (
            not prev.get("archival", False), prev["published"]
        ):
            seen[key] = it

    # Log what each query CONTRIBUTED that no earlier query had, not how many items it returned.
    # Five of these queries are topic-shaped (crime / politics / assembly / civic / protest), left
    # over from the deleted politics beat; with no topic gate they may be earning their keep on
    # recall or may be pure duplication of the two broad queries. A week of these lines answers that
    # with data instead of an argument.
    for query in FEED_QUERIES:          # fresh sightings first (when:1d/2d)
        before = len(seen)
        for it in fetch_feed(query, archival=False):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · {query[:64]}")
    for query in ARCHIVAL_QUERIES:      # then wider-window backfill (when:14d/30d)
        before = len(seen)
        for it in fetch_feed(query, archival=True):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · [backfill] {query[:52]}")
    for query in HINDI_QUERIES:         # the local Hindi press (fresh; can now lead via grouping)
        before = len(seen)
        for it in fetch_feed(query, hindi=True):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · [hindi] {query[:52]}")
    for query in HINDI_ARCHIVAL_QUERIES:  # local-press backfill — seeds the Hindi timeline history
        before = len(seen)
        for it in fetch_feed(query, archival=True, hindi=True):
            consider(it)
        print(f"  feed +{len(seen) - before:3d} new · [hindi backfill] {query[:44]}")
    items = list(seen.values())
    items.sort(key=lambda x: x["published"], reverse=True)
    return items


# --------------------------------------------------------------------------- #
# Clustering / ranking
# --------------------------------------------------------------------------- #
def cluster_items(items: list[dict], threshold: float = 0.28) -> list[dict]:
    clusters: list[dict] = []
    for it in items:  # newest-first order preserves recency inside clusters
        kw = keywords(it["title"] + " " + it["summary"])
        best, best_sim = None, 0.0
        for cl in clusters:
            sim = jaccard(kw, cl["keywords"])
            if sim > best_sim:
                best, best_sim = cl, sim
        if best is not None and best_sim >= threshold:
            best["items"].append(it)
            best["keywords"] |= kw
        else:
            clusters.append({"items": [it], "keywords": set(kw)})

    for cl in clusters:
        _finalize_cluster(cl)
    clusters.sort(key=lambda c: c["score"], reverse=True)
    return clusters


def _is_devanagari_title(text: str) -> bool:
    """True when a headline is written in Devanagari — judged by SCRIPT, not by which feed fetched it.

    hindi_only used to trust a per-item `hindi` fetch-provenance flag, but the English edition
    (ceid=IN:en) returns genuinely-Hindi items for Jaipur queries and enrich_lead fetches with
    hindi=False, so a single Devanagari item tagged hindi=False flipped a wholly-Hindi cluster to
    "mixed" and let it evade the hindi_only lead-ban. The script is the fact that actually matters: a
    Devanagari headline shares almost no tokens with its English twin, which is the real reason it must
    not lead (merge_events cannot dedupe the two, so letting one lead double-runs the story). A stray
    Latin acronym (NSUI, BJP) inside a Hindi headline keeps it Devanagari — the test is a majority, not
    "any Latin at all"."""
    deva = sum(1 for ch in text if "ऀ" <= ch <= "ॿ")
    latin = sum(1 for ch in text if "a" <= ch.lower() <= "z")
    return deva > 0 and deva >= latin


def _is_local_hindi(title: str, source: str) -> bool:
    """A Jaipur LOCAL-PRESS signal: a Devanagari (Hindi-edition) headline, or one of the named local
    outlets (LOCAL_HINDI_OUTLETS). Used to put these outlets' source cards first and to break exact
    coverage ties toward locally-covered events — an outlet check, never a topic keyword list."""
    if _is_devanagari_title(title or ""):
        return True
    s = (source or "").strip().lower()
    return any(o in s for o in LOCAL_HINDI_OUTLETS)


def _finalize_cluster(cluster: dict) -> dict:
    """(Re)compute a cluster's derived fields — headline, coverage breadth, freshness, ceremonial flag
    and score. Called for every cluster cluster_items() builds AND for every cluster merge_events()
    folds together, so a merged event is ranked by exactly the same rules as a native cluster."""
    cluster["headline"] = cluster["items"][0]["title"]
    # How many distinct media outlets are covering this story ("mode"/breadth of coverage).
    # Dedupe by outlet name; an item with no named source falls back to its own link so genuine
    # multi-outlet coverage is never undercounted.
    cluster["sources"] = len({
        ((i.get("source") or "").strip().lower() or i.get("link", ""))
        for i in cluster["items"]
    })
    newest = max(i["published"] for i in cluster["items"])
    age_h = max((now_utc() - newest).total_seconds() / 3600, 0.0)
    recency = max(0.0, 24.0 - age_h) / 24.0    # 1.0 = brand new, 0 = ~24h old
    cluster["ceremonial"] = is_ceremonial(cluster)      # feel-good item that must not lead
    cluster["press_release"] = is_press_release(cluster)  # corporate PR, not breaking news
    cluster["watchdog"] = is_watchdog(cluster)           # holds power to account — leads (see apply_lead)
    cluster["fresh"] = age_h <= FRESH_LEAD_HOURS     # display/secondary eligibility (vs archive-only)
    # LEAD freshness — stricter than display `fresh`: judged on NON-archival items, and False when a
    # cluster is carried into freshness ONLY by a lone fresh re-report over an archival body (the
    # roof-collapse case: a 1-Aug re-report of a 6-Jul event). This enforces the `archival` flag's
    # documented "can never lead" intent, which `fresh` (newest-item-only) silently defeated.
    non_arch = [i for i in cluster["items"] if not i.get("archival")]
    n_arch = sum(1 for i in cluster["items"] if i.get("archival"))
    newest_fresh = max((i["published"] for i in non_arch), default=None)
    fresh_ok = (newest_fresh is not None
                and (now_utc() - newest_fresh).total_seconds() / 3600 <= FRESH_LEAD_HOURS)
    cluster["lead_fresh"] = fresh_ok and not (len(non_arch) <= 1 and n_arch >= 1)
    # The local Hindi press may now LEAD, not just fill secondary cards: pass 1 groups a Hindi headline
    # with its English twin cross-script, so a Hindi cluster that merges with an English one is no longer
    # hindi_only, and a PURE-Hindi cluster the editor SAW (editor_saw) is admitted by lead_candidates —
    # a local-only story can lead without double-running. On the no-AI path the bar still holds. Judged
    # by SCRIPT (see _is_devanagari_title), not the per-item `hindi` fetch flag.
    cluster["hindi_only"] = all(_is_devanagari_title(i.get("title", "")) for i in cluster["items"])
    # The lead is the Jaipur story the MOST outlets are covering — no topic gate. Coverage GOVERNS;
    # recency (0..1) breaks ties. A small LOCAL_HINDI_BONUS (<= SOURCE_WEIGHT, capped at 3 outlets)
    # breaks EXACT coverage ties toward the event the LOCAL PRESS covers — it can never overturn a
    # coverage difference or the accountability gate.
    n_local_hi = sum(1 for i in cluster["items"]
                     if _is_local_hindi(i.get("title", ""), i.get("source", "")))
    cluster["score"] = (cluster["sources"] * SOURCE_WEIGHT + recency
                        + LOCAL_HINDI_BONUS * min(n_local_hi, 3))
    return cluster


_TITLE_KW: dict[str, set[str]] = {}


def distinctive(terms: set[str]) -> set[str]:
    """The terms in `terms` that actually identify a story — the generic newsroom vocabulary removed.
    Every "is this the same story?" test reads this, so they cannot disagree about what counts as
    evidence. See GENERIC_TERMS.

    Bare numbers go too: "Rs 300 crore, 4,000 homes: Jaipur's housing project for poor turns into
    crime hub" and "Manglam Group launches ₹1,000 crore project, clocks ₹300 crore in sales" share
    {300, 000} and nothing else. A figure is a detail of a story, never its identity."""
    return {t for t in terms - GENERIC_TERMS if not t.isdigit()}


def title_keywords(text: str) -> set[str]:
    """keywords() memoised on the headline string. Same-event testing compares every headline against
    every other, so the same few hundred titles are tokenised over and over. Keyed by the text itself,
    never cached onto the item/point dicts — archive points are serialised to archive.json, and a
    cache key stashed on one would be committed with it."""
    kw = _TITLE_KW.get(text)
    if kw is None:
        kw = _TITLE_KW[text] = keywords(text)
    return kw


def _headline_sets(texts) -> list[set[str]]:
    return [kw for kw in (title_keywords(t) for t in texts if t) if kw]


def _headlines_link(a: list[set[str]], b: list[set[str]], min_shared: int) -> bool:
    """True when SOME headline on each side shares min_shared DISTINCTIVE keywords with one on the
    other. Generic words are struck out first: two Jaipur crime headlines will always share
    "police"/"arrested", and counting those is what welded a hospital infanticide to a hotel killing
    on the 30 Jul page."""
    return any(len(distinctive(x & y)) >= min_shared for x in a for y in b)


def same_event(a: dict, b: dict, min_shared: int = EVENT_MIN_SHARED) -> bool:
    """True when two clusters describe the SAME real-world event — see EVENT_MIN_SHARED for why the
    test is headline linkage and why the threshold differs by caller."""
    return _headlines_link(
        _headline_sets(i["title"] for i in a["items"]),
        _headline_sets(i["title"] for i in b["items"]),
        min_shared,
    )


def _fold_clusters(clusters: list[dict], link) -> list[dict]:
    """Union-find fold shared by merge_events and merge_by_groups. `link(i, j) -> bool` decides whether
    clusters i and j are the same event; everything else — single-linkage grouping, the component's
    highest-ranked cluster hosting it, the de-duped item merge and re-finalise, score order in/out — is
    identical for both callers, so they cannot disagree about anything except what "same event" means."""
    n = len(clusters)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            if find(i) != find(j) and link(i, j):
                parent[find(j)] = find(i)

    merged: list[dict] = []
    hosts: dict[int, dict] = {}
    folded = 0
    for i, cl in enumerate(clusters):
        host = hosts.get(find(i))
        if host is None:
            hosts[find(i)] = cl        # the component's highest-ranked cluster hosts it
            merged.append(cl)
            continue
        seen = {it.get("link") for it in host["items"]}
        host["items"].extend(it for it in cl["items"] if it.get("link") not in seen)
        host["items"].sort(key=lambda it: it["published"], reverse=True)  # newest first, as clustered
        host["keywords"] |= cl["keywords"]
        _finalize_cluster(host)
        folded += 1
    if folded:
        print(f"  events: merged {folded} fragment(s) into {len(merged)} event(s)")
    merged.sort(key=lambda c: c["score"], reverse=True)
    return merged


def merge_events(clusters: list[dict]) -> list[dict]:
    """Fold clusters that describe the same event into one, highest-ranked first (score order in,
    score order out).

    Same-run clustering keys on whole-title keyword overlap, so one event fragments as outlets word it
    differently — five clusters for one protest, each carrying two or three outlets. Everything
    downstream then reads those fragments as different stories: coverage breadth is split (so the
    most-covered story loses the lead race it should win), the secondary pool re-lists the lead's own
    story, and lead rotation's tenure cap leaks because a demoted story's fragment carries no lead
    stamps. Merging here fixes all three from one place.

    Grouping is single-linkage over ALL pairs (union-find), not "fold each cluster into the first host
    that matches". Two wordings of one event often link only through a third — of the five NSUI
    clusters, three linked to the fifth and to no other — so a one-pass greedy fold leaves an event
    split by nothing but the order it happened to see them in."""
    heads = [_headline_sets(i["title"] for i in cl["items"]) for cl in clusters]
    return _fold_clusters(
        clusters,
        lambda i, j: _headlines_link(heads[i], heads[j], EVENT_MIN_SHARED),
    )


def merge_by_groups(clusters: list[dict], group_of: dict[int, int]) -> list[dict]:
    """Fold clusters into events using pass 1's LLM partition as the PRIMARY signal, with headline
    linkage only as the fallback for clusters the model never saw.

    `group_of` maps a cluster's index in `clusters` to its LLM group label; a cluster the model was not
    shown — not a lead candidate (ceremonial, press-release, hindi-only) or beyond GROUP_INPUT_MAX — is
    absent. For two clusters the model DID see, its verdict decides BOTH ways: the same label merges,
    different labels never merge, even when they share tokens like {मांग, छात्राओं} (the exact overlap
    that welded a Kangana-Ranaut-FIR demand to a students'-union-election protest). For any pair
    involving an unseen cluster, fall back to _headlines_link, so a ceremonial fragment still folds into
    its event and a run with no grouping behaves exactly as merge_events did."""
    heads = [_headline_sets(i["title"] for i in cl["items"]) for cl in clusters]

    def link(i: int, j: int) -> bool:
        gi, gj = group_of.get(i), group_of.get(j)
        if gi is not None and gj is not None:
            return gi == gj
        return _headlines_link(heads[i], heads[j], EVENT_MIN_SHARED)

    return _fold_clusters(clusters, link)


def order_secondary(clusters: list[dict]) -> list[dict]:
    """The 'यह भी ब्रेकिंग' pool (max 5), excluding the lead — the day's other fresh, non-ceremonial
    Jaipur stories, in score order (a festival never fills the breaking slot). `clusters` is already
    score-sorted.

    Same-event repeats of the lead are dropped: merge_events() already folds the fragments it can see,
    but the lead cluster grows again in enrich_lead() (web-enrichment runs after the merge), so a
    secondary cluster can turn out to be the lead's own story only once the lead is final.

    Hindi-edition clusters ARE allowed here. This is where भास्कर/पत्रिका get a byline when they are not
    the lead, and their headlines arrive in Devanagari already.

    Two drops for the lead's own story: token `same_event` (English↔English), AND — because
    `same_event`/`_headlines_link` FAIL cross-script — the editor's `event_group` label, so when the
    lead is a Hindi story its English twin (grouped with it by pass 1) cannot re-appear here as a
    secondary card. Without the group drop, lifting the hindi_only lead-bar would double-run the story."""
    lead = clusters[0] if clusters else None
    lead_group = lead.get("event_group") if lead is not None else None
    return [c for c in clusters[1:]
            if c.get("fresh", True) and not c.get("ceremonial") and not c.get("press_release")
            and not (lead is not None and same_event(lead, c))
            and not (lead_group is not None and c.get("event_group") == lead_group)][:5]


def is_jaipur(cluster: dict) -> bool:
    """True if the cluster names Jaipur — the Jaipur-only locality gate. Reads the raw item text
    ("jaipur" survives normalize(); it is only a clustering stopword). Feeds are Jaipur-anchored, so
    this covers the whole city without an enumerated place list."""
    text = " ".join(
        normalize(i["title"] + " " + i.get("summary", "")) for i in cluster["items"]
    )
    return bool(set(text.split()) & JAIPUR_TERMS)


def is_local(cluster: dict) -> bool:
    """True if the cluster is a Jaipur story. Coverage is Jaipur-only, so this is exactly is_jaipur()."""
    return is_jaipur(cluster)


def filter_local(clusters: list[dict]) -> list[dict]:
    """Drop every cluster that is not a Jaipur story (keeps order)."""
    return [c for c in clusters if is_local(c)]


def lead_candidates(clusters: list[dict]) -> list[dict]:
    """The clusters eligible to lead, in rank order: fresh and non-ceremonial, falling back to any
    fresh cluster when every fresh one is ceremonial (a slow day still gets a page). Used by both
    apply_lead and rotate_lead, so rotation can never promote a cluster apply_lead would have
    refused — promoting a stale one made build() abort the whole run, publishing nothing at all and
    not even refreshing the अंतिम जाँच heartbeat.

    Two gates beyond ceremonial/PR:
    - `hindi_only` is admitted ONLY when the editor SAW it (`editor_saw`): pass 1 checked it for a
      cross-script twin and either folded it or found none, so letting it lead cannot double-run a
      story. On the no-AI / no-key / failed-call path `editor_saw` is never set, so the bar holds
      exactly as before (token merge cannot match a Hindi headline to its English twin).
    - freshness is judged on `lead_fresh` (a lone fresh re-report of an otherwise-archival event is not
      a fresh LEAD — see _finalize_cluster), falling back to `fresh`."""
    def _fresh(c: dict) -> bool:
        return c.get("lead_fresh", c.get("fresh", True))

    def _hi_ok(c: dict) -> bool:
        return (not c.get("hindi_only")) or bool(c.get("editor_saw"))

    fresh = [c for c in clusters
             if _fresh(c) and not c.get("ceremonial") and not c.get("press_release") and _hi_ok(c)]
    return fresh or [c for c in clusters if _fresh(c) and _hi_ok(c)]


def group_input(clusters: list[dict]) -> list[dict]:
    """The candidates SHOWN to pass 1 for grouping + the lead pick — a superset of lead_candidates that
    ALSO includes the local Hindi press (`hindi_only`), so the editor can match a Hindi headline to its
    English twin cross-script (it never sees them via lead_candidates, which bars them pre-editor).

    Score-sorted, capped at GROUP_INPUT_MAX. On a normal Jaipur day the union is well under the cap, so
    every Hindi cluster is shown; when it truncates, the lowest-scored fall off (coverage order)."""
    seen = {id(c) for c in clusters}
    base = lead_candidates(clusters)
    in_base = {id(c) for c in base}
    hindi = [c for c in clusters
             if id(c) in seen and id(c) not in in_base and c.get("hindi_only")
             and c.get("fresh", True) and not c.get("ceremonial") and not c.get("press_release")]
    merged = base + hindi
    merged.sort(key=lambda c: c.get("score", 0.0), reverse=True)
    return merged[:GROUP_INPUT_MAX]


def prefer_watchdog(candidates: list[dict]) -> list[dict]:
    """Sort an already coverage-sorted candidate list so WATCHDOG stories come first.

    Coverage breadth answers "what is being talked about most", which is not the same question as
    "what matters most": on 30 Jul a ₹1 lakh ACB bribery trap on an ADM's PA carried two outlets
    against a domestic murder's three and never left the secondary pool. So accountability news
    leads, and coverage orders the stories within each group.

    ALL of them move up, not just the best one, so a capped watchdog lead is replaced by the next
    watchdog story instead of handing the page to crime for the length of its cooldown.

    The exception is DOMINANCE. "Watchdog always wins" would let a minor bribery item outrank the
    story the whole city is actually living through, so a non-watchdog story out-covering the best
    watchdog one by WATCHDOG_OVERRIDE_RATIO keeps the lead. Returns `candidates` untouched when there
    is no watchdog story, or when one is out-covered that far."""
    # The AI's pick leads the watchdog group: it read the headline, the keyword list only matched
    # vocabulary, so where they disagree the reader wins by trusting the one that can see a power cut
    # stopping surgeries for what it is.
    watch = ([c for c in candidates if c.get("watchdog_ai")]
             + [c for c in candidates if c.get("watchdog") and not c.get("watchdog_ai")])
    if not watch:
        return candidates
    rival = max((c.get("sources", 0) for c in candidates if not c.get("watchdog")), default=0)
    ceiling = (WATCHDOG_AI_OVERRIDE_OUTLETS if watch[0].get("watchdog_ai")
               else WATCHDOG_OVERRIDE_RATIO * max(watch[0].get("sources", 0), 1))
    if rival >= ceiling:
        print(f"  watchdog: '{watch[0]['headline'][:56]}' held back — a {rival}-outlet story dominates")
        return candidates
    if candidates[0] is not watch[0]:
        print(f"  watchdog: leading with '{watch[0]['headline'][:56]}' "
              f"({watch[0].get('sources', 0)} outlet(s))")
    return watch + [c for c in candidates if not c.get("watchdog")]


def apply_lead(clusters: list[dict]) -> list[dict]:
    """Choose the lead (clusters[0]): the first fresh, non-ceremonial cluster in the ranked race,
    watchdog news first.

    There is no topic gate — the locality gate has already run in build() and `clusters` is
    coverage-sorted, so any Jaipur event can lead. Two editorial rules order the candidates:
    accountability news outranks better-covered ordinary news unless the latter dominates
    (prefer_watchdog), and feel-good or PR items never lead at all. Which SOURCE's angle and tone the
    write-up adopts is still the AI's call inside the chosen story (see the Groq prompt), as is the
    "जवाबदेही के सवाल" critique.

    - Only a FRESH cluster can lead — archive-only backfill items seed the timeline but never lead.
    - Ceremonial/feel-good and corporate-PR items are demoted so a photo-op never leads.
    - With nothing fresh at all the list comes back empty and build() keeps the last good page.

    Returns the clusters reordered with the chosen lead first, or [] when nothing fresh qualifies."""
    if not clusters:
        return []
    fresh = prefer_watchdog(lead_candidates(clusters))
    if not fresh:
        return []  # nothing fresh at all — build() keeps the last good page
    lead = fresh[0]
    return [lead] + [c for c in clusters if c is not lead]


def cluster_id(cluster: dict) -> str:
    # Hash the FULL keyword set (was the top 12 sorted, then the top ARCHIVE_KW_CAP), which collided:
    # two unrelated stories sharing their first N alphabetical keywords produced one id and were
    # double-counted in the archive. Now genuinely the whole set, as this comment always claimed.
    sig = " ".join(sorted(cluster["keywords"]))
    return hashlib.sha1(sig.encode()).hexdigest()[:12]


def cluster_sources(cluster: dict, limit: int = 8) -> list[dict]:
    out, seen = [], set()
    for it in cluster["items"]:
        key = normalize(it["title"])[:60]
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "title": it["title"],
                "url": it["link"],
                "source": it["source"] or "Google News",
                "published": it["published"].isoformat(),
            }
        )
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- #
# Groq (OpenAI-compatible)
# --------------------------------------------------------------------------- #
def groq_pick_model(api_key: str) -> str:
    env_model = os.environ.get("GROQ_MODEL")
    try:
        raw = http_get(
            f"{GROQ_BASE}/models",
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": GROQ_UA},
        )
        ids = {m.get("id") for m in json.loads(raw).get("data", [])}
    except Exception as exc:
        print(f"  ! model list failed, using default: {exc}", file=sys.stderr)
        return env_model or MODEL_PREFERENCE[0]
    if env_model and env_model in ids:
        return env_model
    for m in MODEL_PREFERENCE:
        if m in ids:
            return m
    # last resort: first non-embedding/whisper chat model
    for mid in sorted(ids):
        if mid and not any(x in mid for x in ("whisper", "embed", "tts", "guard")):
            return mid
    return env_model or MODEL_PREFERENCE[0]


def classify_model(api_key: str) -> str:
    """Model for the LEAD pick — the reasoner first, instruct models as fallback.

    This preference inverted once pass 1 stopped being a topic classifier. Weighing an accountability
    gate against six rotation signals is reasoning work, and the instruct model demonstrably did not
    do it: four consecutive live runs answered `#0` — always the top-scored candidate — while the
    signals in front of it said the story had already led with no new reporting.

    The old objection (thinking eats the ceiling, no JSON comes back) is handled by
    `reasoning_effort: low`, which groq_pick_lead sends only to models that accept it. Falls back to
    whatever groq_pick_model chooses when none of these is on the account."""
    try:
        raw = http_get(f"{GROQ_BASE}/models",
                       headers={"Authorization": f"Bearer {api_key}", "User-Agent": GROQ_UA})
        ids = {m.get("id") for m in json.loads(raw).get("data", [])}
    except Exception:
        return groq_pick_model(api_key)
    for m in CLASSIFY_MODEL_PREFERENCE:
        if m in ids:
            return m
    return groq_pick_model(api_key)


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


def _groq_messages(clusters: list[dict], points: list[dict], *,
                   snippets: int = 3, sources: int = 5,
                   history_max: int | None = None, source_objs: list[dict] | None = None) -> list[dict]:
    """Build the Groq chat `messages` (system + user JSON) for the lead's arc. The caps are parameters
    so groq_analyze's TPM preflight can shrink an over-budget request, and check_tpm.py can measure the
    exact request the generator sends. Kept lean — the prompt is Devanagari-heavy (see the TPM budget);
    the hard guarantees (Devanagari-only via to_hindi) live in code, not in prompt verbosity."""
    lead = clusters[0]
    # The arc sources are the lead story's own outlets, so the AI Hindi-titles the same cards the page
    # renders; fall back to the lead cluster's own sources.
    _src = source_objs if source_objs is not None else cluster_sources(lead, limit=sources)
    lead_sources = [s["title"] for s in _src[:max(sources, 6)]]
    lead_snippets = [i["summary"] for i in lead["items"] if i["summary"]][:max(snippets, 0)]
    pts = points if history_max is None else _arc_sample(points, history_max)
    history = [{"when": _hindi_point_label(p), "report": p.get("text_en", "")} for p in pts]

    # story_history is ALWAYS the ONE lead story's own coverage (built from the lead cluster's
    # articles), so the headline and the timeline describe the same story.
    mode_hint = (
        "story_history इसी एक विकासशील खबर का सिलसिला है — developments उसी एक मामले का कालक्रमिक "
        "घटनाक्रम हों (पृष्ठभूमि → घटना → कार्रवाई → ताज़ा स्थिति)। शीर्षक, पहला पैराग्राफ और हर चरण उसी "
        "एक खबर के हों — कोई असंबंधित खबर न मिलाएँ। सबसे नई घटना को लीड बनाएँ। ")

    system = (
        "आप जयपुर (राजस्थान, भारत) की एक हिंदी ब्रेकिंग-न्यूज़ वेबसाइट के वरिष्ठ समाचार संपादक हैं। यह पेज "
        "जयपुर की हर ताज़ा खबर कवर करता है — कोई विषय-सीमा नहीं (अपराध, दुर्घटना, नागरिक मुद्दे, अदालत, "
        "प्रशासन, राजनीति)। शैली हार्ड ब्रेकिंग-न्यूज़ की हो, संपादकीय/राय नहीं: तथ्यात्मक, "
        "स्रोत-आधारित, संतुलित रिपोर्टिंग। सभी स्रोत पढ़ें — कोई स्रोत सरकार/व्यवस्था पर सवाल उठाता हो "
        "(देरी/लागत/विफलता/आलोचना/विरोध) तो उसी का कोण व लहजा (हवाले से) अपनाएँ; वरना जैसा अधिकांश "
        "आउटलेट ने बताया वही तटस्थ रूप, सबसे नई/बड़ी घटना पहले (उल्टा पिरामिड)। कोई भी दावा, आरोप या माँग सम्बंधित पक्ष "
        "के हवाले से दें ('पुलिस के अनुसार', 'विपक्ष ने कहा', 'नागरिकों ने माँग की') — अपनी ओर से राय या "
        "उपदेश ('ऐसा होना चाहिए') कभी नहीं; किसी पक्ष की तरफ़दारी या निंदा नहीं। "
        + mode_hint +
        "developments = "
        "5-12 चरण: story_history का हर दिनांकित बिंदु (date_label = "
        "'when' से हूबहू) + तथ्यों से बने कथानक/घटनाक्रम-चरण। जहाँ पुष्ट तिथि हो वही दें, वरना "
        "सापेक्ष हिंदी लेबल (पृष्ठभूमि/घटना के बाद/जाँच के दौरान/अब तक/आगे) — मनगढ़ंत घड़ी-समय कभी नहीं। "
        "अपुष्ट बात का श्रेय असली प्राधिकरण/आउटलेट के हिंदी नाम से दें या कुछ नहीं। "
        "'accountability_questions' हमेशा भरें: कवरेज में आलोचना हो तो हवाले से दें; वरना उपलब्ध "
        "तथ्यों से जनहित के पैने सवाल उठाएँ (देरी/मुआवज़ा/बल-प्रयोग/ज़िम्मेदारी/लाभ/नागरिक अधिकार/धरोहर) "
        "— केवल सवाल-विश्लेषण, संस्था-स्तर; किसी नामित व्यक्ति पर मनगढ़ंत आरोप नहीं। "
        "मर्यादा: केवल स्रोतों में मौजूद तथ्य; किसी नामित व्यक्ति/पार्टी पर मनगढ़ंत आरोप, राशि "
        "या तथ्य कभी न गढ़ें। भाषा (कठोर): हर दृश्य फ़ील्ड पूर्णतः देवनागरी — कोई रोमन/अंग्रेज़ी अक्षर या "
        "संक्षिप्ति नहीं (जैसे JDA→जयपुर विकास प्राधिकरण, BJP→भाजपा, ED→ईडी); किसी इनपुट फ़ील्ड का नाम/टैग "
        "कोष्ठक में कभी नहीं ('(analysis)', '(lead_story)' वर्जित)। शब्दशः अनुवाद नहीं "
        "(groundbreaking = शिलान्यास, भूस्खलन नहीं)। केवल event_type अंग्रेज़ी "
        "enum में। सिर्फ़ मान्य JSON लौटाएँ।"
    )
    user = {
        "task": "जयपुर की ताज़ा खबर की एक समेकित, बहु-दिवसीय, तथ्यात्मक हार्ड-न्यूज़ "
                "कवरेज — सबसे नई/बड़ी घटना को लीड बनाकर।",
        "lead_story": {"headline": lead["headline"], "snippets": lead_snippets},
        "story_history": history,
        "lead_sources_en": lead_sources,
        # No other_stories_en here. Pass 3 owns the secondary cards, and pass 2's schema has not asked
        # for them since the split — so sending the headlines to this pass spent prompt tokens, in the
        # tightest budget of the three, on input the model was given no way to use.
        "output_schema": {
            "lead_headline": "संक्षिप्त, सटीक हिंदी शीर्षक — जवाबदेही/विफलता का पहलू (देरी/लागत/आलोचना/"
                             "विरोध) स्रोतों में हो तो उसी स्रोत के कोण से, वरना सबसे नई/बड़ी घटना; तथ्यात्मक "
                             "व सनसनी-रहित; तरफ़दारी/निंदा या मनगढ़ंत आलोचना नहीं",
            "lead_source_index": "जिस स्रोत का कोण अपनाया उसका lead_sources_en में क्रमांक (0 से), "
                                 "कोई न हो तो -1",
            "event_type": "one of: politics, election, government, civic, protest, court, party, "
                          "administration, development, other",
            "analysis": "हार्ड न्यूज़ रिपोर्ट (संपादकीय/राय नहीं) — पूरी खबर एक ही सतत पैराग्राफ में, "
                        "4-6 वाक्य; कोई नई-पंक्ति, लाइन-ब्रेक, सेपरेटर, क्रमांक या लेबल नहीं। शुरुआत "
                        "उसी अपनाए कोण से (उल्टा पिरामिड); फिर पृष्ठभूमि, कौन/कहाँ, क्या हुआ, अब तक का "
                        "घटनाक्रम, मौजूदा स्थिति और असर; कोई भी दावा/माँग/प्रतिक्रिया हवाले से "
                        "('पुलिस/विपक्ष/नागरिकों के अनुसार'), अपनी राय कभी नहीं",
            "key_facts": "6-8 हिंदी बिंदुओं की array — हर बिंदु एक स्वाभाविक पूरा वाक्य (कौन · कहाँ · "
                         "क्या हुआ · क्या नतीजा/कार्रवाई); डैश या कॉमा से जोड़ी फ़ील्ड-सूची नहीं, और मनगढ़ंत "
                         "तथ्य/धारा नहीं",
            "developments": "[{date_label, text}] की array, oldest→newest, 5-12 चरण (एक ही बिंदु होने पर "
                            "भी एक चरण पर न रुकें)। text = 2-3 हिंदी वाक्य: क्या हुआ, कहाँ/किसने, "
                            "क्या कार्रवाई, क्या असर। date_label = पुष्ट तिथि या सापेक्ष हिंदी "
                            "लेबल; मनगढ़ंत समय/तिथि नहीं; इनपुट फ़ील्ड का नाम कभी नहीं",
        },
    }
    return [{"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]


def _groq_detail_messages(lead: dict, core: dict, *, sources: int = 5, others: int = 4,
                          source_objs: list[dict] | None = None,
                          clusters: list[dict] | None = None) -> list[dict]:
    """PASS 3 — the four fields that the single-call schema kept losing.

    `accountability_questions`, `what_next`, `sources_hi` and `other_stories` sat at the TAIL of the
    old schema, so when the write-up ran short they were what went missing: the 31 Jul page shipped
    with no जवाबदेही card, no आगे क्या, no यह भी ब्रेकिंग, and स्रोत cards showing an outlet name
    where a headline should be. Asking for them separately means neither response has to be long.

    Grounded in what pass 2 actually wrote (`analysis`, `key_facts`) rather than in the raw feed, so
    the critique argues with the same telling of events the reader is looking at."""
    _src = source_objs if source_objs is not None else cluster_sources(lead, limit=sources)
    lead_sources = [s["title"] for s in _src[:max(sources, 6)]]
    others_cl = order_secondary(clusters or [lead])[:max(others, 0)]

    # The scope rule is stated PER FIELD, not as one blanket ban. A blanket "रिपोर्ट से बाहर की बात न
    # जोड़ें" ("add nothing outside this report") is right for the critique and wrong for
    # other_stories, which is by definition about OTHER stories — and the model obeyed the stronger
    # instruction and returned an empty array, so the 31 Jul page shipped with no यह भी ब्रेकिंग at
    # all. accountability_questions/what_next stay inside the report; sources_hi describes the listed
    # sources; other_stories summarises the supplied headlines.
    system = (
        "आप जयपुर (राजस्थान, भारत) की एक हिंदी ब्रेकिंग-न्यूज़ वेबसाइट के वरिष्ठ समाचार संपादक हैं। नीचे मुख्य "
        "खबर की प्रकाशित रिपोर्ट है, और उसके बाद दिन की दूसरी खबरों के शीर्षक। चारों फ़ील्ड भरें, हर एक अपने "
        "दायरे में: accountability_questions और what_next केवल इसी रिपोर्ट के तथ्यों से; sources_hi "
        "lead_sources_en की रिपोर्टों का ब्योरा; other_stories other_stories_en के शीर्षकों का — ये "
        "जान-बूझकर अलग खबरें हैं, इन्हें छोड़ें नहीं। कहीं भी नया तथ्य, आँकड़ा या आरोप न गढ़ें — जो शीर्षक/"
        "रिपोर्ट में है बस उसी को हिंदी में कहें। हर दावा हवाले से ('पुलिस के अनुसार', 'विपक्ष ने कहा')। "
        "भाषा (कठोर): हर फ़ील्ड पूर्णतः देवनागरी — कोई रोमन/अंग्रेज़ी अक्षर या संक्षिप्ति नहीं "
        "(जैसे जेडीए→जयपुर विकास प्राधिकरण)। सिर्फ़ मान्य JSON लौटाएँ।"
    )
    user = {
        "task": "प्रकाशित रिपोर्ट के पूरक हिस्से भरें।",
        "lead_headline": _ai_str(core.get("lead_headline") or lead.get("headline", "")),
        "analysis": _ai_str(core.get("analysis") or ""),
        "key_facts": _ai_str_list(core.get("key_facts"), 8),
        "lead_sources_en": lead_sources,
        "other_stories_en": [c["headline"] for c in others_cl],
        # FIELD ORDER IS LOAD-BEARING. Whatever sits last in this schema is what goes missing when
        # the model runs short of budget: the old single-call schema lost its last FOUR fields, and
        # pass 3 then lost its last ONE — other_stories — twice running, returning valid JSON that
        # simply ended early. So the field with the worst track record is written FIRST, and
        # what_next (one or two sentences, the least costly to lose) sits last.
        "output_schema": {
            "other_stories": "{headline, summary} की array हिंदी में — other_stories_en के हर शीर्षक के "
                             "लिए एक प्रविष्टि, उसी क्रम व संख्या में (खाली array न लौटाएँ)। ये मुख्य खबर "
                             "से अलग खबरें हैं: headline उसी शीर्षक का हिंदी रूप, summary उसी शीर्षक में जो "
                             "बताया गया है उसकी एक तथ्यात्मक पंक्ति — उससे आगे कुछ न जोड़ें",
            "accountability_questions": "3-5 हिंदी सवालों/बिंदुओं की array — सरकार/प्रशासन की जवाबदेही "
                                        "पर पैने सवाल; कवरेज में आलोचना हो तो हवाले से, वरना उपलब्ध तथ्यों "
                                        "पर आधारित सवाल; संस्था-स्तर, नामित व्यक्ति पर मनगढ़ंत आरोप नहीं",
            "sources_hi": "{title, summary} की array हिंदी में — lead_sources_en के समान क्रम व "
                          "संख्या; title एक-पंक्ति शीर्षक, summary उसी रिपोर्ट ने क्या बताया इसकी एक "
                          "तथ्यात्मक पंक्ति (analysis की नकल नहीं)",
            "what_next": "1-2 हिंदी वाक्य — आगे की अपेक्षित प्रक्रिया या घटनाक्रम (जाँच/सुनवाई/अगला कदम), "
                         "तथ्यात्मक व हवाले से; अपनी राय/उपदेश नहीं",
        },
    }
    return [{"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]


_LAST_GROQ_AT: float | None = None


def _wait_for_fresh_window() -> None:
    """Sleep until this run's previous Groq request is a full TPM window behind us.

    Groq's cap is tokens per MINUTE on a rolling window, so two requests seconds apart draw on one
    8000-token budget no matter how they are spaced; only crossing the minute gets a fresh one. All
    the repo's keys sit on one Groq org and therefore share that budget, so pacing is the only way to
    give each pass a window of its own.

    The wait is measured from the LAST REQUEST, not slept blindly: a call that itself took 20s only
    waits another 45, and the first call of a run never waits at all. That last part is what keeps
    the Actions bill down on a quiet day: the lead has to be chosen before build() can tell whether
    the story changed, so the classifier runs on every run — but it is the FIRST call, so it never
    sleeps, and a run that then takes the feed-hash heartbeat path exits at ~30s having paid for one
    billed minute, exactly as before this change."""
    if _LAST_GROQ_AT is None or GROQ_PASS_GAP_SECONDS <= 0:
        return
    wait = GROQ_PASS_GAP_SECONDS - (time.monotonic() - _LAST_GROQ_AT)
    if wait > 0:
        print(f"  pacing: waiting {wait:.0f}s for a fresh {GROQ_TPM_LIMIT}-token window")
        time.sleep(wait)


def _groq_call(api_key: str, model: str, messages: list[dict], max_tokens: int,
               extra: dict | None = None) -> tuple[dict | None, int]:
    """POST one chat-completion. Returns (parsed_json | None, http_status): 200 on success, the HTTP
    status on an HTTPError (e.g. 413 = over the TPM cap), or -1 on any other failure.

    `extra` merges into the request body — `reasoning_effort` on the gpt-oss reasoners, which
    otherwise spend the `max_tokens` their ANSWER needs on thinking (see is_reasoning_model).

    A 400 that names `extra` as unsupported retries ONCE without it, because a tuning parameter must
    never be able to cost us the whole call: the classifier's 400 only degraded the page's watchdog
    tier, but the same mistake on the detail pass would silently drop three sections. That retry skips
    the pacing wait, because a request rejected on its PARAMETERS never reached the model and burned
    no tokens.

    THE RETRY MUST READ THE ERROR, NOT JUST THE STATUS. Groq returns 400 for two entirely different
    things, and treating them alike cost the 1 Aug 13:47 page three sections:

        ! Groq HTTP 400: json_validate_failed          <- the model RAN and produced bad JSON
        ! retrying without ['reasoning_effort'] ...    <- wrong diagnosis, and no pacing wait
        ! Groq HTTP 429: Limit 8000, Used 5016         <- guaranteed: the tokens were already spent

    `json_validate_failed` happens AFTER generation, so the window is gone and an immediate retry can
    only 429. Retrying it also cannot help — the same prompt produced the bad JSON. So the retry now
    fires only when the error text actually names a key we sent in `extra`."""
    global _LAST_GROQ_AT
    last_error = ""

    def post(body: dict) -> tuple[dict | None, int]:
        nonlocal last_error
        last_error = ""
        req = urllib.request.Request(
            f"{GROQ_BASE}/chat/completions", data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                     "User-Agent": GROQ_UA}, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = json.loads(resp.read())
            content = payload["choices"][0]["message"]["content"]
            print(f"  Groq model {model} responded ({len(content)} chars, max_tokens={max_tokens})")
            return json.loads(content), 200
        except urllib.error.HTTPError as exc:
            last_error = exc.read()[:400].decode("utf-8", "replace")
            print(f"  ! Groq HTTP {exc.code}: {last_error[:200]!r}", file=sys.stderr)
            return None, exc.code
        except Exception as exc:
            print(f"  ! Groq call failed: {exc}", file=sys.stderr)
            return None, -1

    base = {
        "model": model,
        "messages": messages,
        "temperature": 0.35,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    _wait_for_fresh_window()
    _LAST_GROQ_AT = time.monotonic()
    data, code = post({**base, **(extra or {})})
    rejected = [k for k in (extra or {}) if k in last_error]
    if data is None and code == 400 and rejected:
        print(f"  ! retrying without {sorted(rejected)} — the model rejected it", file=sys.stderr)
        data, code = post(base)
    return data, code


def classify_key() -> str:
    """The key for the watchdog classifier, or "" when none is configured (the run then falls back to
    WATCHDOG_KEYWORDS alone). Kept separate from GROQ_API_KEY so the write-up never loses budget to a
    classifier failure, and so the two calls can sit on different Groq accounts."""
    for name in CLASSIFY_KEY_ENVS:
        key = os.environ.get(name, "").strip()
        if key:
            return key
    return ""


# The accountability categories the editor must classify its pick into. Asking for the CATEGORY as
# well as the index is what makes the beat enforceable in code rather than hopefully-obeyed prose:
# groq_pick_lead rejects a pick whose category is "none" or unrecognised, so a model that drifts off
# the beat and says so loses the lead instead of silently taking the front page with an announcement.
BEAT_CATEGORIES = frozenset({
    "corruption",       # bribery, graft, embezzlement, a scam
    "negligence",       # official failure, dereliction, a service that broke on citizens
    "state_excess",     # power used against people — force, detention, denial of rights
    "service_failure",  # a public service not delivered: water, power, health, transport
    # protest, strike, petition — people forced to act to be heard BY THE STATE. The target matters:
    # written without it, this category let a demand for an FIR over a film star's remarks about
    # students lead the 1 Aug 17:11 page as 'citizen_demand'. A grievance against a private person or
    # a celebrity is not this beat, however many citizens are demanding it.
    "citizen_demand",
    "oversight",        # court, audit, commission or agency acting against the state
})


def _classify_messages(headlines: list[str], signals: list[dict] | None = None) -> list[dict]:
    """Messages for the lead pick. English and terse on purpose: this is an internal judgement, never
    page content, and English tokenises a fraction of what the Hindi prompt costs.

    `signals` (one dict per headline, from lead_signals) turns this from "which story holds power to
    account?" into "…and should it lead right now?" — the rotation decision that used to belong to a
    fixed clock in rotate_lead(). Omitted, the prompt degrades to the pure accountability question.

    THE BEAT IS A GATE, NOT A TIEBREAK, and the ORDER of this prompt is the reason. The first version
    to carry rotation signals gave accountability ONE paragraph and freshness five sentences — one of
    them calling `new_6h` "the strongest signal" — and closed with "pick the freshest story that fits
    the beat, so the page keeps changing". The model obeyed the loudest instruction: on 31 Jul and
    1 Aug it answered "Fresh watchdog story" and "Fresh developing story", echoing that wording back,
    and led the page with a party's internal civic-poll strategy meeting while students occupied a
    water tank over cancelled union elections and police hauled them down. Campaign planning is the
    exact opposite of holding power to account. Freshness now only ORDERS the stories that already
    fit the beat; it can never put a non-beat story on the front page."""
    system = (
        "You are the news editor of a Jaipur newspaper choosing the ONE story to lead the front page "
        "right now. Your paper's whole reason to exist is holding power to account in Jaipur.\n"
        "STEP 1 — THE GATE. Read every headline and decide which ones are AGAINST THE SYSTEM AND "
        "GOVERNMENT, locally in Jaipur: corruption, misuse of power, official negligence or failure, "
        "a public service breaking down on citizens, citizens forced to protest or petition to be "
        "heard, or a court, audit or commission acting against the state. A story counts even when it "
        "never uses those words — a power cut that stops hospital surgeries, police clearing citizens "
        "off a road for a VIP, an infection outbreak after government surgery, a trial stalled for "
        "want of a judge, students on hunger strike because an election was cancelled are ALL "
        "accountability stories.\n"
        "THE TARGET MUST BE THE STATE. Ask: is a government, a public body, or an official being "
        "held to account here? If the story's target is a private person, a company or a celebrity, "
        "it FAILS the gate no matter how many citizens are angry about it — outrage at a film star's "
        "remarks is not this beat, even when students are demanding an FIR.\n"
        "These are NOT: a party's election strategy or campaign planning, a government announcement, "
        "launch or inauguration, a minister's speech or claim, a conference or ceremony, a crime "
        "between private individuals with no institutional failure, a row over a public figure's "
        "remarks, weather, sport, prices, or a company press release.\n"
        "STEP 2 — CHOOSE WITHIN THE GATE. If ANY headline passed step 1 you MUST pick one of them, "
        "even if it is smaller or less covered than the rest of the day's news. Only if NOTHING "
        "passes step 1 do you answer -1, and the page then falls back to the most-reported story on "
        "its own. Never pick a story that failed step 1 because it looked bigger or fresher."
    )
    system += (
        "\nSTEP 3 — GROUP THE HEADLINES BY EVENT. Partition EVERY headline into events: put the "
        "headlines that report the SAME real-world event (same incident, same place, same actors, "
        "one continuing story) in one group, and headlines about DIFFERENT events in different "
        "groups. A shared GENERIC word is NOT a shared event — a demand for an FIR against a "
        "celebrity, a students' union-election protest, a recruitment-waiting-list demand and a "
        "party's poll-strategy meeting are FOUR different events even though all four are 'people in "
        "Jaipur demanding something'. Every index appears in exactly one group. This partition, not "
        "word overlap, is what keeps four unrelated stories from sharing one headline and timeline.\n"
        "Headlines come in Hindi (Devanagari) and English. A Hindi headline and an English headline "
        "that report the SAME real-world event MUST go in the SAME group even though they share almost "
        "no words — match them by MEANING (same incident, same place, same actors), not by script or "
        "spelling. This is how the local Hindi press and the wire outlets covering one story are joined."
    )
    if signals:
        system += (
            "\nEach headline carries facts about it. Use them ONLY to choose between the stories that "
            "already passed the gate — never to let a non-accountability story in:\n"
            "- age_h: hours since the newest report. Among beat stories, prefer what is happening NOW.\n"
            "- new_6h: reports filed in the last 6 hours — the story is still developing.\n"
            "- outlets: how many outlets carry it. Breadth, not importance — a one-outlet story that "
            "holds power to account beats a twenty-outlet story that does not.\n"
            "- led_h_ago / held_h: this story ALREADY led the page that recently, for that long. "
            "new_since_led: reports filed since it last led.\n"
            "ROTATION: among the stories that passed the gate, one that already led may lead again "
            "ONLY if it has genuinely moved on since — new_since_led is meaningful, or it is the one "
            "hard-pressing accountability story of the day. Otherwise prefer another story that also "
            "passed the gate, so the page keeps changing. A story that already led still beats a "
            "story that failed the gate. This judgement is yours alone."
        )
    system += (
        "\nReply only as JSON: {\"index\": <number>, \"beat\": \"<category>\", \"why\": \"<max 8 "
        "words>\", \"groups\": [[<index>, <index>], [<index>], ...]}.\n"
        "groups MUST partition every headline index shown into events (STEP 3); each index appears "
        "exactly once. index is the ONE story to lead and must be a member of one of the groups.\n"
        f"beat MUST be one of: {', '.join(sorted(BEAT_CATEGORIES))}, or \"none\".\n"
        "`why` must name the ACCOUNTABILITY angle — who failed, who is being held to account, what "
        "citizens are being denied. \"Fresh story\", \"developing story\" and \"big story\" are NOT "
        "acceptable answers; they describe timing, not the beat.\n"
        "If nothing holds power to account, answer index -1 and beat \"none\". That is a legitimate "
        "answer on a quiet day and is better than promoting an announcement."
    )
    if signals:
        user = "\n".join(
            f"{i}. {h}\n   {json.dumps({k: v for k, v in s.items() if v is not None})}"
            for i, (h, s) in enumerate(zip(headlines, signals))
        )
    else:
        user = "\n".join(f"{i}. {h}" for i, h in enumerate(headlines))
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _parse_groups(raw: object, n: int) -> list[list[int]]:
    """Normalise pass 1's `groups` into a clean partition of range(n): keep valid, in-range, non-
    duplicate int indices, and put any index the model failed to place into its own singleton, so the
    result always partitions every shown headline. Returns [] when nothing usable came back — the
    caller then falls back to _headlines_link (the no-AI path), so a bad grouping call is still safe."""
    if not isinstance(raw, (list, tuple)):
        return []
    seen: set[int] = set()
    groups: list[list[int]] = []
    for g in raw:
        if not isinstance(g, (list, tuple)):
            continue
        members: list[int] = []
        for x in g:
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if 0 <= i < n and i not in seen:
                seen.add(i)
                members.append(i)
        if members:
            groups.append(members)
    if not groups:
        return []
    groups.extend([i] for i in range(n) if i not in seen)   # anything the model dropped is its own event
    return groups


def groq_editor(api_key: str, candidates: list[dict],
                archive: dict | None = None, now: datetime | None = None
                ) -> tuple[int, list[list[int]], str]:
    """PASS 1 — the editor. In ONE call it partitions the candidate headlines into events AND picks
    the ONE event to lead. Returns (lead_index, groups, beat); groq_pick_lead is the thin
    int-returning wrapper the rest of the code and the tests call.

    lead_index: index into `candidates` of the story that should LEAD the page right now, or -1.

    This is the editor, not just a topic classifier. Given `archive` and `now` it also sees each
    candidate's rotation facts (lead_signals) — freshness, whether coverage is still arriving, and
    whether the page already ran this story — and makes the rotation call itself. That decision used
    to sit in rotate_lead() on a fixed 6-hour cooldown, which had no idea whether a story had
    developed: on 31 Jul it discarded a correct pick (the Kuchaman eye-infection story) purely
    because that story had led 3.8h earlier.

    Failure of any kind returns -1. The caller then falls back to the mechanical rotation, which is
    what keeps a no-AI run (--no-ai, no key, Groq down) from freezing on one headline."""
    heads = [c.get("headline", "") for c in candidates[:GROUP_INPUT_MAX]]
    if len(heads) < 2:
        return -1, [], ""
    if not api_key:
        # Short-circuit: a keyless call can only ever 401. Without this it still returned -1, but only
        # after two real HTTPS round trips (the model list, then the completion) — wasted seconds on
        # every run with no classifier key configured, and the one place the unit tests touched the
        # network. The mechanical rotation decides, and says so.
        print("  lead editor: no key configured — mechanical rotation decides")
        return -1, [], ""
    signals = ([lead_signals(c, archive, now) for c in candidates[:GROUP_INPUT_MAX]]
               if archive is not None and now is not None else None)
    messages = _classify_messages(heads, signals)
    est = _messages_tokens(messages)
    print(f"  lead editor: {len(heads)} headlines, est. {est} + {CLASSIFY_MAX_TOKENS} tokens")
    # reasoning_effort caps the thinking phase that ate this call's token ceiling on its very first
    # run — but ONLY the reasoners accept the parameter, and classify_model() prefers an instruct
    # model precisely so there is no thinking phase to cap. Sending it anyway is what broke the two
    # runs after that fix: `HTTP 400 reasoning_effort is not supported with this model`, every run,
    # so the classifier never once returned a verdict. Send it only where it means something.
    model = classify_model(api_key)
    extra = {"reasoning_effort": "low"} if is_reasoning_model(model) else None
    data, code = _groq_call(api_key, model, messages, CLASSIFY_MAX_TOKENS, extra=extra)
    # EVERY exit says what happened. The first live run logged the request and then nothing at all,
    # because the parse-failure branch below returned -1 silently — so the run could not say whether
    # the call failed, the answer was unreadable, or the pool genuinely held no accountability story.
    # The page was fine either way (the keyword list decides on -1), but a signal that fails
    # invisibly cannot be tuned, and this one is meant to be tuned by reading the log.
    if not isinstance(data, dict):
        print(f"  lead editor: no verdict (HTTP {code}) — mechanical rotation decides")
        return -1, [], ""
    # The event PARTITION is the primary boundary signal; merge_by_groups() consumes it in place of
    # headline-token overlap (which welded four unrelated "demand"/"student" stories into one row).
    # It is independent of the pick, so it is still returned even when the beat gate rejects the lead.
    groups = _parse_groups(data.get("groups"), len(heads))
    raw = data.get("index")
    try:
        idx = int(raw)
    except (TypeError, ValueError):
        print(f"  lead editor: unreadable index {raw!r} in {str(data)[:120]!r} — "
              "mechanical rotation decides")
        return -1, groups, ""
    if not 0 <= idx < len(heads):
        print(f"  lead editor: no story fits the beat (index {idx}) — mechanical rotation decides")
        return -1, groups, ""
    # THE GATE, ENFORCED IN CODE. The editor must say which accountability category its pick falls
    # into; "none" or anything unrecognised means it has admitted the story does not hold power to
    # account, and it does not get the front page for it. Prose alone was not enough — the previous
    # prompt asked for the beat and still returned a party's election-strategy meeting, because
    # nothing checked. On rejection the page falls back to the most-reported story, which is the
    # documented behaviour for a day with no accountability news.
    beat = str(data.get("beat") or "").strip().lower().replace(" ", "_").replace("-", "_")
    # NOT _ai_str: that runs to_hindi(), which strips Latin for the Devanagari-only page — and the
    # editor answers in English, so the reason logged as '' even on a successful pick. This never
    # reaches the page; it exists to be read in the Actions log.
    why = str(data.get("why") or "").strip()[:48]
    if beat not in BEAT_CATEGORIES:
        print(f"  lead editor: pick #{idx} rejected — beat {beat or '(missing)'!r} is not "
              f"accountability news ({why!r}); most-reported story decides")
        return -1, groups, ""
    print(f"  lead editor: #{idx} [{beat}] — {why!r} {heads[idx][:64]!r}")
    # Nothing now stops the editor re-picking the same story indefinitely (that was the explicit
    # choice: no mechanical ceiling). So make a repeat VISIBLE — a freeze has to be readable in the
    # log even when nothing prevents it.
    if signals:
        s = signals[idx]
        if s.get("led_h_ago") is not None:
            print(f"  lead editor: this story already led {s['led_h_ago']}h ago "
                  f"({s.get('new_since_led') or 0} new report(s) since)")
    return idx, groups, beat


def groq_pick_lead(api_key: str, candidates: list[dict],
                   archive: dict | None = None, now: datetime | None = None) -> int:
    """Index into `candidates` of the story that should LEAD, or -1 — the int-returning wrapper over
    groq_editor (which also returns the event partition build() uses). Unchanged contract: the
    mechanical-rotation fallback and the unit tests call this one."""
    idx, _groups, _beat = groq_editor(api_key, candidates, archive, now)
    return idx


# A representative long Jaipur headline, used to price the classifier's worst case in check_tpm.py.
# Repeating a filler string instead underprices it — "x" * 60 tokenises to a fraction of what 60
# characters of real English does.
CLASSIFY_SAMPLE_HEADLINE = ("Power outage at Jaipur's Janana Hospital disrupts surgeries and blood "
                            "bank for three hours, officials order an inquiry")
# The Devanagari worst case: pass 1 now shows the local Hindi press too, and Devanagari tokenises about
# twice as expensively per character, so a Hindi headline is what check_tpm.py must price against.
CLASSIFY_SAMPLE_HEADLINE_HI = ("जयपुर के जनाना अस्पताल में तीन घंटे बिजली गुल रहने से सर्जरी और ब्लड बैंक "
                               "ठप, अधिकारियों ने जांच के आदेश दिए")


def groq_analyze(api_key: str, clusters: list[dict], points: list[dict],
                 source_objs: list[dict] | None = None, budget: int | None = None) -> dict | None:
    """Ask Groq for the deep HINDI package (analysis, key facts, dated developments, accountability
    questions, what-next, Hindi sources/secondary stories). Preflight-shrinks the request to the
    TPM budget before sending (Groq bills prompt+max_tokens against an 8000/min cap), and retries once
    with a minimal request on HTTP 413, so an unusually large day degrades to a smaller-but-real post
    instead of the empty holding page. `points` is the down-sampled arc — see _arc_sample/TIMELINE_MAX.
    `source_objs` (the lead story's arc sources) are Hindi-titled by the AI to match the rendered cards."""
    model = groq_pick_model(api_key)
    max_tokens = GROQ_MAX_TOKENS
    snippets, hist = 3, None
    budget = TPM_BUDGET if budget is None else budget
    messages = _groq_messages(clusters, points, snippets=snippets, history_max=hist,
                              source_objs=source_objs)
    # Preflight: shrink the request until the estimated prompt + output fits the TPM budget. On a
    # normal day the default already fits, so nothing is dropped; only a big enrichment day trims.
    for _ in range(8):
        if _messages_tokens(messages) + max_tokens <= budget:
            break
        if snippets:
            snippets = 0
        elif hist is None:
            hist = min(8, len(points)) or None
        elif hist and hist > 5:
            hist = 5
        elif max_tokens > 3500:
            max_tokens = 3500
        else:
            break
        messages = _groq_messages(clusters, points, snippets=snippets,
                                  history_max=hist, source_objs=source_objs)
    est = _messages_tokens(messages)
    print(f"  TPM: est. prompt {est} + max_tokens {max_tokens} = {est + max_tokens} "
          f"(budget {budget}, cap {GROQ_TPM_LIMIT})")

    data, code = _groq_call(api_key, model, messages, max_tokens)
    if data is None and code == 413:
        print("  ! Groq 413 — retrying once with a minimal request.", file=sys.stderr)
        messages = _groq_messages(clusters, points, snippets=0,
                                  history_max=min(8, len(points)) or None, source_objs=source_objs)
        data, _ = _groq_call(api_key, model, messages, 3500)
    return data


# Four fields, still far smaller than the write-up it accompanies — but NOT as small as it looks.
# gpt-oss-120b is a reasoner, so its thinking comes out of this same ceiling before a single character
# of answer is written. At 2500 the model returned VALID JSON that simply stopped after three fields
# (1495 chars, no truncation error) — the classic budget-pressure ending, and the third run in a row
# where the LAST field of a schema went missing. 4000 + reasoning_effort=low attacks both halves:
# less spent thinking, more left to answer. Still comfortably inside the cap — est. prompt ~1500 +
# 4000 = ~5500 against GROQ_TPM_LIMIT 8000, and check_tpm.py prices it on every PR.
GROQ_DETAIL_MAX_TOKENS = 4000


def groq_detail(api_key: str, lead: dict, core: dict, clusters: list[dict],
                source_objs: list[dict] | None = None) -> dict:
    """PASS 3 — the critique, what-next, Hindi source titles and secondary cards, in their own window.

    Returns {} on any failure. That is deliberate and is the one place this pipeline does NOT wait for
    a fully baked story: the core page (headline, body, timeline, facts) is already complete and
    publishing it beats serving yesterday's news, which is the freeze the whole rotation design exists
    to prevent. The missing sections simply don't render, and page_contract reports them as WARNs."""
    messages = _groq_detail_messages(lead, core, source_objs=source_objs, clusters=clusters)
    est = _messages_tokens(messages)
    print(f"  TPM (detail): est. prompt {est} + max_tokens {GROQ_DETAIL_MAX_TOKENS} = "
          f"{est + GROQ_DETAIL_MAX_TOKENS} (cap {GROQ_TPM_LIMIT})")
    model = groq_pick_model(api_key)
    extra = {"reasoning_effort": "low"} if is_reasoning_model(model) else None
    data, _ = _groq_call(api_key, model, messages, GROQ_DETAIL_MAX_TOKENS, extra=extra)
    if not isinstance(data, dict):
        print("  ! detail pass failed — publishing the core story without the जवाबदेही/आगे क्या/"
              "यह भी ब्रेकिंग sections", file=sys.stderr)
        return {}
    got = [k for k in ("accountability_questions", "what_next", "sources_hi", "other_stories")
           if data.get(k)]
    print(f"  detail pass: {', '.join(got) if got else 'nothing usable'}")
    return data


# --------------------------------------------------------------------------- #
# State + update decision
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text())
        except Exception:
            pass
    return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- #
# Story archive — a rolling ~30-day memory of how each story developed
# --------------------------------------------------------------------------- #
def load_archive() -> dict:
    if ARCHIVE_PATH.exists():
        try:
            data = json.loads(ARCHIVE_PATH.read_text())
            if isinstance(data, dict) and "stories" in data:
                return data
        except Exception:
            pass
    return {"stories": []}


def save_archive(archive: dict) -> None:
    ARCHIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
    ARCHIVE_PATH.write_text(json.dumps(archive, indent=2, ensure_ascii=False) + "\n")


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


# Cross-run "same story" matching. A slightly looser threshold and larger keyword memory than the
# same-run clustering keep a weeks-long arc mapped to ONE archive entry, instead of fragmenting into
# several one-day stories as the headline wording drifts day to day.
ARCHIVE_MATCH_MIN = 0.40   # raised (was 0.24) so distinct activities of the same body don't merge
ARCHIVE_KW_CAP = 40        # was 24

# Hard caps that keep archive.json small (it is committed on every ~20-min run, so its size drives
# both the working file and git-history growth). Without these it accumulated a point for every
# distinct Jaipur item seen (hit ~90 KB / 337 stories). The timeline is only the LEAD story's own arc
# and enrich_lead re-fetches its coverage each run, so aggressive pruning doesn't shorten it.
ARCHIVE_MAX_STORIES = 60   # keep only the most-recently-active stories
ARCHIVE_MAX_POINTS = 20    # points kept per story (a narrated arc is TIMELINE_MAX=14, down-sampled)
ARCHIVE_ONEOFF_DAYS = 4    # a single-point story older than this never recurred → noise, drop it


def _item_to_point(it: dict) -> dict:
    """One dated timeline point from a feed item (IST date/time, ISO, English title, outlet, url)."""
    return {
        "date": to_ist(it["published"]).strftime("%Y-%m-%d"),
        "time_ist": to_ist(it["published"]).strftime("%H:%M"),
        "iso": it["published"].isoformat(),
        "text_en": it["title"],
        "source": it["source"],
        "url": it["link"],
    }


def _cluster_points(cluster: dict) -> list[dict]:
    """Dated timeline points from a cluster's OWN items (deduped by url/title, oldest→newest). The
    narrated arc is built from this so the timeline and the AI headline come from the same coverage."""
    pts: list[dict] = []
    seen_urls: set[str] = set()
    seen_txt: set[str] = set()
    for it in cluster.get("items", []):
        url = it.get("link") or ""
        key = normalize(it.get("title", ""))[:80]
        if (url and url in seen_urls) or (key and key in seen_txt):
            continue
        seen_urls.add(url)
        seen_txt.add(key)
        pts.append(_item_to_point(it))
    pts.sort(key=lambda p: p.get("iso", ""))
    return pts


def match_story(archive: dict, cluster: dict) -> dict | None:
    """The archived story this cluster belongs to, or None if it is new. READ-ONLY — safe to call
    before the lead is chosen (see rotate_lead), unlike ingest_cluster which mutates the archive.

    This is the project's cross-run notion of "the same story": keyword Jaccard against the archive's
    accumulated keyword memory, which tolerates the day-to-day drift in a story's wording. cluster_id()
    is NOT a substitute for it — that is a hash, so it changes the moment the keyword set does, and the
    same story yields a different id run to run."""
    kw = set(cluster["keywords"])
    best, best_sim = None, 0.0
    for story in archive.get("stories", []):
        sim = jaccard(kw, set(story.get("keywords", [])))
        if sim > best_sim:
            best, best_sim = story, sim
    return best if best_sim >= ARCHIVE_MATCH_MIN else None


def matching_stories(archive: dict, cluster: dict) -> list[dict]:
    """EVERY archived story that is the same event as this cluster — match_story's set-valued sibling.

    match_story answers "which one row is this?", which is what ingest and headline stability need.
    Lead rotation needs the other question, "has this EVENT been on the front page?", and those differ:
    an event drifts into several rows as its wording moves (the 30 Jul protest held five), and a row
    with no lead stamps is indistinguishable from a story that has never led. So a row matches on the
    archive jaccard OR on headline linkage against the headlines it has archived."""
    kw = set(cluster["keywords"])
    heads = _headline_sets(i["title"] for i in cluster["items"])
    out = []
    for story in archive.get("stories", []):
        if jaccard(kw, set(story.get("keywords", []))) >= ARCHIVE_MATCH_MIN:
            out.append(story)
            continue
        if _headlines_link(heads, _recent_headline_sets(story), EVENT_MIN_SHARED):
            out.append(story)
    return out


# How many of a story's NEWEST points a new cluster may be linked against. Unbounded, this was a
# runaway: a row matched if the cluster shared two distinctive terms with ANY ONE of its points, so
# every point a row gained widened the net that caught the next one. Row ddcee664da29 reached 20
# points spanning four unrelated events — an NSUI hunger strike, the Gurugram-Jaipur toll plaza, a
# peon-recruitment demand and a party's civic-poll strategy — and the lead inherited all of them, so
# the स्रोत cards under one headline pointed at four different stories. Bounding the surface to the
# most recent points means a row is matched on what the story IS NOW, not on everything it has ever
# drifted through, and a row can no longer grow its own catchment.
ARCHIVE_LINK_POINTS = 8


def _recent_headline_sets(story: dict) -> list[set[str]]:
    """Headline token-sets for a story's newest ARCHIVE_LINK_POINTS points (points are oldest->newest)."""
    return _headline_sets(p.get("text_en", "") for p in story.get("points", [])[-ARCHIVE_LINK_POINTS:])


def _points_keywords(points: list[dict]) -> set[str]:
    out: set[str] = set()
    for p in points:
        out |= keywords(p.get("text_en", ""))
    return out


def _link_groups(points: list[dict]) -> list[list[dict]]:
    """Partition points into same-event groups by headline-linkage union-find (the token-overlap
    rule). The FALLBACK path for points with no persisted `event` tag — see _event_groups."""
    sets = [_headline_sets([p.get("text_en", "")]) for p in points]
    parent = list(range(len(points)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            if _headlines_link(sets[i], sets[j], EVENT_MIN_SHARED):
                parent[find(i)] = find(j)
    groups: dict[int, list[dict]] = {}
    for i, p in enumerate(points):
        groups.setdefault(find(i), []).append(p)
    return list(groups.values())


def _event_groups(points: list[dict]) -> list[list[dict]]:
    """Partition a row's points into same-event groups.

    PRIMARY: the persisted per-point `event` tag (set at ingest and by --heal-archive) — deterministic,
    and the only thing that can separate two Devanagari events a shared generic word would weld.
    FALLBACK: points with no tag are grouped by _link_groups (token overlap), so an archive written
    before tagging still heals. Reading order within a group is preserved."""
    tagged: dict[str, list[dict]] = {}
    untagged: list[dict] = []
    for p in points:
        ev = p.get("event")
        if ev:
            tagged.setdefault(ev, []).append(p)
        else:
            untagged.append(p)
    groups: list[list[dict]] = list(tagged.values())
    if untagged:
        groups.extend(_link_groups(untagged))
    return groups


def split_drifted_stories(archive: dict) -> int:
    """Split any archived row that has come to hold more than one event. Returns the number split.

    Self-healing for rows welded by earlier, looser rules — the alternative was hand-editing
    data/archive.json, which fixes today and not tomorrow. Runs once per build next to
    dedupe_stories(), BEFORE ingest, so a contaminated row cannot seed another run's timeline.

    The largest event keeps the original row (its id, first_seen and lead stamps, so rotation history
    survives); the rest become new rows with no stamps, which is the truthful record — they have never
    led under their own identity."""
    fresh: list[dict] = []
    split = 0
    for story in archive.get("stories", []):
        pts = story.get("points", [])
        if len(pts) < 2:
            continue
        groups = _event_groups(pts)
        if len(groups) < 2:
            continue
        groups.sort(key=len, reverse=True)
        story["points"] = groups[0]
        for p in groups[0]:                          # keep the tag = row-id invariant after a split
            p["event"] = story.get("id", "")
        story["keywords"] = sorted(_points_keywords(groups[0]))
        for extra in groups[1:]:
            seed = extra[0].get("url") or extra[0].get("text_en", "")
            new_id = hashlib.sha1((story.get("id", "") + seed).encode()).hexdigest()[:12]
            for p in extra:
                p["event"] = new_id
            fresh.append({
                "id": new_id,
                "first_seen": extra[0].get("iso") or story.get("first_seen", ""),
                "last_seen": extra[-1].get("iso") or story.get("last_seen", ""),
                "keywords": sorted(_points_keywords(extra)),
                "points": extra,
            })
        split += 1
    if fresh:
        archive.setdefault("stories", []).extend(fresh)
        print(f"  archive: split {split} drifted row(s) into {split + len(fresh)} — "
              f"they held more than one event")
    return split


def lead_signals(cluster: dict, archive: dict, now: datetime) -> dict:
    """The rotation facts about one candidate, for the AI editor to weigh (see groq_pick_lead).

    This is what turns a one-shot "which story holds power to account?" classifier into an editor
    that can also answer "…and should it lead RIGHT NOW?". Every value is derived, not guessed:

    - `age_h`        — hours since the newest article. Freshness.
    - `outlets`      — distinct outlets covering it. Breadth.
    - `new_6h`       — archived points filed in the last six hours. This is the "is it still moving?"
                       signal, and the agreed stand-in for "most searched": there is no search-volume
                       feed anywhere in this pipeline, and coverage ACCELERATION is the observable
                       that actually tracks a story blowing up.
    - `new_since_led`— points filed since it last led. A story the page already ran earns the slot
                       back by having genuinely moved on, not by waiting out a clock.
    - `led_h_ago` / `held_h` — what the page has already shown, and for how long.

    Hours are rounded to keep the prompt cheap; `led_h_ago` is None for a story that has never led."""
    stories = matching_stories(archive, cluster)
    newest = max((i["published"] for i in cluster["items"]), default=now)
    points = [p for s in stories for p in s.get("points", [])]

    last_led = max((s.get("last_led") for s in stories if s.get("last_led")), default=None)
    led_since = min((s.get("led_since") for s in stories if s.get("led_since")), default=None)

    def _newer_than(iso: str | None) -> int:
        if not iso:
            return len(points)
        return sum(1 for p in points if (p.get("iso") or "") > iso)

    six_h_ago = (now - timedelta(hours=6)).isoformat()
    return {
        "age_h": round(max((now - newest).total_seconds() / 3600, 0.0), 1),
        "outlets": cluster.get("sources", 0),
        "new_6h": _newer_than(six_h_ago),
        "new_since_led": _newer_than(last_led) if last_led else None,
        "led_h_ago": round(_hours_since(last_led, now), 1) if last_led else None,
        "held_h": round(_hours_since(led_since, now), 1) if led_since else None,
        "watchdog_kw": bool(cluster.get("watchdog")),
    }


def lead_block_reason(story: dict | None, now: datetime,
                      cooldown: float = LEAD_COOLDOWN_HOURS) -> str:
    """Why this story may not lead right now — "" when it may.

    A story carries two lead stamps (set by mark_lead): `led_since`, the start of its CURRENT
    unbroken run at the top, present only while it is the lead; and `last_led`, the last time it led
    at all. So a story is blocked either because it has held the slot too long, or because it was
    demoted too recently. `cooldown` is the rest period to apply — callers pass the shorter
    LEAD_DOMINANT_COOLDOWN_HOURS for a story out-covering its rivals (see rotate_lead). The tenure
    cap is deliberately NOT relaxed for those: see the LEAD_DOMINANT_RATIO note."""
    if not story:
        return ""  # brand-new story — never blocked
    led_since = story.get("led_since")
    if led_since:
        held = _hours_since(led_since, now)
        if held >= LEAD_MAX_HOURS:
            return f"has led for {held:.1f}h (cap {LEAD_MAX_HOURS:.0f}h)"
        return ""
    last_led = story.get("last_led")
    if last_led:
        rest = _hours_since(last_led, now)
        if rest < cooldown:
            return f"led {rest:.1f}h ago (cooldown {cooldown:.0f}h)"
    return ""


def event_block_reason(stories: list[dict], now: datetime,
                       cooldown: float = LEAD_COOLDOWN_HOURS) -> str:
    """The strictest lead_block_reason across every archived row of ONE event — "" only when all of
    them may lead.

    The archive holds a story per cluster, and one event can occupy several rows (see merge_events):
    on 30 Jul the NSUI protest held five, of which only the one carrying `led_since` was blocked when
    its 6h tenure expired. The other four had never led, so they answered "brand-new story — never
    blocked" and the same news retook the front page with a fresh clock — the tenure cap did nothing
    for nine hours. Judging the EVENT, not the row, is what closes that."""
    for story in stories:
        reason = lead_block_reason(story, now, cooldown)
        if reason:
            return reason
    return ""


def lead_dominates(clusters: list[dict], i: int) -> bool:
    """True when clusters[i] out-covers every OTHER cluster by LEAD_DOMINANT_RATIO distinct outlets.

    Used ONLY to shorten a story's cooldown, never to extend its tenure. The distinction matters:
    measured against the real archive this test is not a reliable "is it genuinely big?" signal — the
    Metro story scored 12 outlets to the next-best 5 and would pass, despite all 12 covering a single
    ceremony. Coverage breadth tracks how re-reportable an event is, not how much is still happening.
    So it is only trusted with the bounded decision (how fast may this return?), where a wrong answer
    costs a few hours of front-page share rather than days of a frozen page."""
    rival = max((c.get("sources", 0) for j, c in enumerate(clusters) if j != i), default=0)
    return clusters[i].get("sources", 0) >= LEAD_DOMINANT_RATIO * max(rival, 1)


def rotate_lead(clusters: list[dict], archive: dict, now: datetime) -> list[dict]:
    """Move the highest-ranked cluster that is not serving out a tenure cap or cooldown to the front.

    `clusters` arrives already ranked and lead-gated by apply_lead(); this only enforces rotation, so
    the promoted cluster is still the most-covered fresh non-ceremonial story among those eligible —
    and only clusters that could lead are considered (lead_candidates), because promoting a stale one
    makes build() abort without publishing anything. A story that DOMINATES its rivals serves a
    shorter cooldown (see LEAD_DOMINANT_RATIO), so a genuine multi-day event reclaims the top slot
    quickly instead of alternating evenly with a minor one — while still yielding often enough that
    the page visibly changes. Tenure and cooldown are judged per EVENT (event_block_reason), so a
    capped story cannot come straight back as one of its own fragments. If EVERY candidate is blocked
    the order is left untouched — a repeated headline beats an empty front page, and the caller still
    refreshes the "अंतिम जाँच" stamp."""
    if len(clusters) < 2:
        return clusters
    # Same ordering apply_lead used, so a demoted watchdog lead is replaced by the next watchdog
    # story rather than by crime for the length of its cooldown.
    eligible = prefer_watchdog(lead_candidates(clusters))
    for i, cl in enumerate(eligible):
        rest = LEAD_DOMINANT_COOLDOWN_HOURS if lead_dominates(eligible, i) else LEAD_COOLDOWN_HOURS
        reason = event_block_reason(matching_stories(archive, cl), now, rest)
        if not reason:
            if i:
                print(f"  lead rotation: promoting rank #{i} to lead")
            return [cl] + [c for c in clusters if c is not cl]
        if i == 0:
            print(f"  lead rotation: top story {reason} — looking for another")
    print("  lead rotation: every candidate is capped or cooling down — keeping the current lead")
    return clusters


def mark_lead(archive: dict, stories: list[dict], now: datetime) -> None:
    """Record that this EVENT is leading this run: start the tenure clock on every archived row of it
    that isn't already running, and end it everywhere else. Called once the lead is final (after
    enrichment), so the stamps track what was actually published. Stamping the whole event — not just
    the row ingest matched — is what makes the tenure cap survive an event that occupies several rows;
    they then cool down together instead of relaying the same story back to the front page."""
    leading = {id(s) for s in stories}
    for s in archive.get("stories", []):
        if id(s) in leading:
            continue
        if s.pop("led_since", None):
            # This story is being DEMOTED right now. Its rest has to start here, not at `last_led`:
            # that stamp is the last run in which it was re-published, and the runs are hours apart,
            # so a story that was live on the page until this very moment would already read as
            # rested. Observed: demoted at 16:40 having last led at 13:28, the 2h dominant cooldown
            # was "already served" and it retook the front page on the next run.
            s["last_led"] = now.isoformat()
    for s in stories:
        s.setdefault("led_since", now.isoformat())
        s["last_led"] = now.isoformat()


def _rank_keywords(terms: set[str], points: list[dict] = (), boost: set[str] = ()) -> list[str]:
    """Cap a story's keyword memory at ARCHIVE_KW_CAP, keeping the terms that actually identify it.

    This used to be `sorted(terms)[:ARCHIVE_KW_CAP]` — an ALPHABETICAL cut. As a story accumulated
    coverage its memory drifted toward its a-to-c vocabulary and its real subject fell off the end,
    so match_story stopped recognising the story's own newest sighting (measured on the committed
    archive: the lead's keywords against its newest point scored 0.20, well under the 0.40 floor) and
    the story forked into a fresh archive row. Rank by how often a term recurs across the story's own
    points instead — the words that keep coming back ARE the story — with a credit for the terms this
    run just contributed so a new development's vocabulary isn't crowded out by the oldest one's. The
    kept set is stored alphabetically: archive.json is committed on every run, so a stable order keeps
    the diffs (and the git history) small."""
    counts = Counter()
    for p in points:
        counts.update(t for t in keywords(p.get("text_en", "")) if t in terms)
    boosted = set(boost)
    ranked = sorted(terms, key=lambda t: (-(counts[t] + (1 if t in boosted else 0)), t))
    return sorted(ranked[:ARCHIVE_KW_CAP])


def ingest_cluster(archive: dict, cluster: dict, now: datetime) -> dict:
    """Match one cluster to an existing archived story (or start a new one) and append its items as
    new dated development points. Called for EVERY Jaipur-local cluster each run — not just the lead
    — so an ongoing story keeps gaining timeline points even on days it is not the headline, and the
    wider-window backfill items seed the weeks that preceded it. Returns the matched story. Does not
    prune — call prune_archive() once after all clusters are ingested."""
    kw = set(cluster["keywords"])
    best = match_story(archive, cluster)
    if best is None:
        best = {
            "id": cluster_id(cluster),
            "first_seen": now.isoformat(),
            "keywords": _rank_keywords(kw),
            "points": [],
        }
        archive["stories"].append(best)
    else:
        # keep the keyword set fresh as the story evolves
        best["keywords"] = _rank_keywords(set(best.get("keywords", [])) | kw, best["points"], kw)

    best["last_seen"] = now.isoformat()
    event_id = best.get("id", "")
    seen_urls = {p.get("url") for p in best["points"]}
    seen_titles = {normalize(p.get("text_en", ""))[:80] for p in best["points"]}
    for it in cluster["items"]:
        key = normalize(it["title"])[:80]
        if it["link"] in seen_urls or key in seen_titles:
            continue
        # Tag each point with the row (event) it belongs to. The arc filter in build() and
        # split_drifted_stories() key on this, so a point is placed by which story it IS rather than
        # re-guessed from headline-token overlap — the guess that welded four events into one row.
        best["points"].append({**_item_to_point(it), "event": event_id})
        seen_urls.add(it["link"])
        seen_titles.add(key)
    # Chronological history, oldest first.
    best["points"].sort(key=lambda p: p.get("iso", ""))
    return best


def dedupe_stories(archive: dict) -> None:
    """Merge archived stories that share an id, keeping the union of their points and keywords.

    The old cluster_id() hashed only the top-12 sorted keywords, so unrelated stories could collide
    and sit in the archive as two entries under one id (which then double-counted in the story cap).
    cluster_id() now hashes the full keyword set, but existing archives still carry the collisions.

    Call this ONCE, before ingest — merging drops the losing dict, so calling it after the lead has
    been stamped could discard the record holding that story's tenure stamps."""
    merged: dict[str, dict] = {}
    for s in archive.get("stories", []):
        first = merged.get(s.get("id", ""))
        if first is None:
            merged[s.get("id", "")] = s
            continue
        seen = {p.get("url") for p in first["points"]}
        first["points"].extend(p for p in s.get("points", []) if p.get("url") not in seen)
        first["points"].sort(key=lambda p: p.get("iso", ""))
        first["keywords"] = sorted(
            set(first.get("keywords", [])) | set(s.get("keywords", []))
        )[:ARCHIVE_KW_CAP]
        first["first_seen"] = min(first.get("first_seen", ""), s.get("first_seen", "")) or ""
        first["last_seen"] = max(first.get("last_seen", ""), s.get("last_seen", "")) or ""
    archive["stories"] = list(merged.values())


def prune_archive(archive: dict, now: datetime) -> None:
    """Trim the archive to a small, bounded size (run ONCE, after every cluster has been ingested).
    Per story: keep only points within ARCHIVE_DAYS, then the most-recent ARCHIVE_MAX_POINTS. Drop a
    story that has no points, is older than ARCHIVE_DAYS, or is a stale one-off (a single point older
    than ARCHIVE_ONEOFF_DAYS — it never developed and isn't leading). Finally hard-cap the total to
    the most-recently-active ARCHIVE_MAX_STORIES. The lead's own coverage is re-fetched by enrich_lead
    each run, so this aggressive pruning does not shorten the lead timeline."""
    kept = []
    for s in archive.get("stories", []):
        pts = [p for p in s.get("points", []) if _days_ago(p.get("iso", ""), now) <= ARCHIVE_DAYS]
        pts.sort(key=lambda p: p.get("iso", ""))
        s["points"] = pts[-ARCHIVE_MAX_POINTS:]
        if not s["points"]:
            continue
        age = _days_ago(s.get("last_seen", ""), now)
        if age > ARCHIVE_DAYS:
            continue
        if len(s["points"]) < 2 and age > ARCHIVE_ONEOFF_DAYS:
            continue
        kept.append(s)
    kept.sort(key=lambda s: s.get("last_seen", ""), reverse=True)
    archive["stories"] = kept[:ARCHIVE_MAX_STORIES]


def arc_sources(points: list[dict], limit: int = 6) -> list[dict]:
    """Distinct sources behind the lead story's arc — deduped by url — so the स्रोत cards show the
    varied outlets that reported the story instead of one repeated placeholder. Shape matches
    cluster_sources (title=English text_en for AI Hindi-titling, url, source outlet, published) so
    _groq_messages / _lead_from_ai consume it unchanged.

    LOCAL HINDI PRESS FIRST (this is a local page), then English wire outlets, each newest-first — and
    the ordering is applied BEFORE the dedup/cap so the local cards survive the 6-card limit.
    _lead_from_ai's lead_source_index (the accountability-angle source) still reorders last, on top of
    this base order."""
    out: list[dict] = []
    seen_url: set[str] = set()
    seen_title: set[str] = set()
    ordered = sorted(points, key=lambda p: p.get("iso", ""), reverse=True)   # newest first...
    ordered.sort(key=lambda p: not _is_local_hindi(p.get("text_en", ""), p.get("source", "")))  # ...local first (stable)
    for p in ordered:
        url = p.get("url") or ""
        # Dedupe by url AND by normalized title — two feed URLs for the same article can differ only
        # by a tracking suffix (e.g. ET Realty), so url-only dedupe left a duplicate source card.
        title_key = normalize(p.get("text_en", ""))[:60]
        if (url and url in seen_url) or (title_key and title_key in seen_title):
            continue
        seen_url.add(url)
        if title_key:
            seen_title.add(title_key)
        out.append({"title": p.get("text_en", ""), "url": url or PAGE_URL,
                    "source": p.get("source", "") or "Google News", "published": p.get("iso", "")})
        if len(out) >= limit:
            break
    return out


def minutes_since(iso: str | None) -> float:
    if not iso:
        return 1e9
    try:
        dt = datetime.fromisoformat(iso)
    except Exception:
        return 1e9
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now_utc() - dt).total_seconds() / 60.0


# --------------------------------------------------------------------------- #
# Manual override — force a chosen story to lead
# --------------------------------------------------------------------------- #
def load_override() -> dict:
    """A manual pin that forces a chosen story to lead — by keywords (`query`) or an explicit
    `url`+`headline`. Read from breaking/data/override.json, with the FORCE_QUERY/FORCE_URL/
    FORCE_HEADLINE env vars (workflow inputs) taking precedence. Returns {} when absent,
    empty, past its optional `expires`, or not actionable."""
    ov: dict = {}
    if OVERRIDE_PATH.exists():
        try:
            ov = json.loads(OVERRIDE_PATH.read_text() or "{}") or {}
        except Exception as exc:
            print(f"  ! override.json unreadable, ignoring: {exc}", file=sys.stderr)
            ov = {}

    env_query = os.environ.get("FORCE_QUERY", "").strip()
    env_url = os.environ.get("FORCE_URL", "").strip()
    env_headline = os.environ.get("FORCE_HEADLINE", "").strip()
    if env_query:
        ov = {**ov, "query": env_query}
    if env_url:
        ov = {**ov, "url": env_url}
    if env_headline:
        ov = {**ov, "headline": env_headline}
    if not ov:
        return {}

    expires = ov.get("expires")
    if expires:
        try:
            if now_utc() >= datetime.fromisoformat(str(expires).replace("Z", "+00:00")):
                print("  override present but expired; ignoring.")
                return {}
        except Exception:
            pass  # unparseable expiry -> treat the pin as still active

    if ov.get("query") or (ov.get("url") and ov.get("headline")):
        return ov
    print("  override present but not actionable (needs `query` or `url`+`headline`); ignoring.",
          file=sys.stderr)
    return {}


def _merge_items(items: list[dict], extra: list[dict]) -> list[dict]:
    """Fold an extra targeted feed into the main item list, deduping by title (newest wins)."""
    seen = {normalize(i["title"])[:80]: i for i in items if normalize(i["title"])[:80]}
    for it in extra:
        key = normalize(it["title"])[:80]
        if not key:
            continue
        prev = seen.get(key)
        if prev is None or it["published"] > prev["published"]:
            seen[key] = it
    merged = list(seen.values())
    merged.sort(key=lambda x: x["published"], reverse=True)
    return merged


def _build_cluster(items: list[dict]) -> dict:
    """Assemble a cluster dict (same shape cluster_items produces) from a list of items."""
    kw: set[str] = set()
    for it in items:
        kw |= keywords(it["title"] + " " + it.get("summary", ""))
    cl = {"items": items, "keywords": kw, "headline": items[0]["title"]}
    cl["sources"] = len({
        ((i.get("source") or "").strip().lower() or i.get("link", ""))
        for i in items
    })
    cl["ceremonial"] = is_ceremonial(cl)
    cl["fresh"] = True  # a manual pin is always eligible to lead
    cl["score"] = 1e6  # pinned to the front regardless of the usual newsworthiness score
    return cl


# Web-enrichment tuning. ENRICH_MAX caps how many related items are folded in per run; a fetched item
# is kept only when it is the SAME EVENT as the lead (see enrich_lead), by the same test merge_events
# uses. It used to be kept on sharing ENRICH_MIN_SHARED (2) of the lead's five longest tokens, which
# is how the 30 Jul page came to lead with two unrelated murders welded together: the NICU newborn
# lead's longest tokens were {allegedly, strangled, arrested, hospital, newborn}, and "Man strangled
# to death in Jaipur hotel over liquor bill dispute, two arrested" shares two of them. The generic
# filter alone would not have saved it — the ACCEPTANCE test has to be the same one that decides what
# is one story, or the two will keep drifting apart.
ENRICH_MAX = 16


def _lead_query_terms(cluster: dict, max_terms: int = 5) -> list[str]:
    """The most distinctive keywords for a related-coverage web search. Uses the first non-digest
    article title in the cluster (falling back to the headline) so the search terms describe ONE
    story, not a muddled digest's many topics.

    DISTINCTIVE terms come first — a search for the lead's rarest words ("nicu newborn") returns that
    story's coverage, while its commonest ones ("strangled arrested") return every similar crime in
    the city. Length breaks ties among equally distinctive tokens, which is the whole of what this
    used to sort on. Generic terms are kept as a tail rather than dropped, so a story whose every word
    is common still yields a query."""
    rep = next((it["title"] for it in cluster.get("items", []) if not is_roundup(it)),
               cluster.get("headline", ""))
    toks = sorted(keywords(rep),
                  key=lambda t: (t not in GENERIC_TERMS, len(t), t), reverse=True)
    return toks[:max_terms]


def enrich_lead(cluster: dict, items: list[dict]) -> dict:
    """Search Google News for related coverage of the CHOSEN lead story and fold matching items into
    the cluster, so the timeline gains more granular, timestamped points from many outlets. This is
    the 'go search the same news on the web and find related feeds' step. Only items that (a) are
    Jaipur-local, (b) are not digests, and (c) are the SAME EVENT as the lead by the same test
    merge_events uses are kept — so the page stays a single story. Returns the (possibly) enriched
    cluster; on a feed error or no matches, returns it unchanged with its headline/flags intact."""
    terms = _lead_query_terms(cluster)
    if len(terms) < 2:
        return cluster
    core = " ".join(terms)
    lead_heads = _headline_sets(i["title"] for i in cluster["items"])
    subject = terms[0]  # the single most distinctive token (a name / place / topic)
    # A Jaipur anchor keeps the related search local; the windows widen the arc from a fresh sighting
    # to the weeks of prior coverage, so the timeline gains earlier, sourced points on the same story.
    queries = [
        f"Jaipur {core} when:2d",   # today's developments so the timeline advances
        f"Jaipur {core} when:7d",
        f"{core} when:14d",
        f"Jaipur {subject} when:14d",
    ]

    seen = {normalize(i["title"])[:80] for i in cluster["items"]}
    extra: list[dict] = []
    for q in queries:
        for it in fetch_feed(q):
            if len(extra) >= ENRICH_MAX:
                break
            key = normalize(it["title"])[:80]
            if not key or key in seen or is_roundup(it):
                continue
            if not is_local({"items": [it]}):
                continue
            # Same story by the publishing threshold — the identical bar merge_events applies, so a
            # fetched article can never enter the lead on evidence too thin to have merged it.
            if not _headlines_link(lead_heads, _headline_sets([it["title"]]), EVENT_MIN_SHARED):
                continue
            # Age bound: never fold a stale namesake into a "breaking" lead. The roof-collapse bug
            # folded a month-old ANI piece via a when:30d window; a same-event article weeks old is
            # history, not a fresh development. (No age check existed here before.)
            if (now_utc() - it["published"]) > timedelta(days=ENRICH_MAX_AGE_DAYS):
                continue
            extra.append(it)
            seen.add(key)

    if not extra:
        return cluster
    enriched = dict(cluster)
    enriched["items"] = _merge_items(cluster["items"], extra)
    enriched["keywords"] = set(cluster["keywords"])
    for it in extra:
        enriched["keywords"] |= keywords(it["title"] + " " + it.get("summary", ""))
    print(f"  enrich: folded +{len(extra)} related item(s) into the lead "
          f"(search terms: {core!r})")
    return enriched


def _force_lead(clusters: list[dict], items: list[dict], ov: dict) -> list[dict]:
    """Return clusters reordered so the pinned story leads. `query` promotes the best-matching
    cluster (pulling an extra targeted feed so it still gets real multi-source coverage);
    `url`+`headline` injects a synthetic one-item cluster."""

    query = (ov.get("query") or "").strip()
    if query:
        # Pull FRESH targeted coverage of the pinned subject. Was windowless, which surfaced old
        # canonical articles for the phrase and froze/regressed the pin; when:2d matches the
        # FEED_QUERIES cadence so the pin's cluster pool is today's coverage.
        merged = _merge_items(items, fetch_feed(f"{query} when:2d"))
        clusters = cluster_items(merged)
        qkw = keywords(query)
        qnorm = normalize(query)

        def _match(cl: dict) -> float:
            sim = jaccard(qkw, cl["keywords"])
            if qnorm and qnorm in normalize(cl["headline"]):
                sim += 0.5  # nudge an exact phrase match ahead of a loose keyword overlap
            return sim

        # Lead with the strongest SUBSTANTIAL cluster about the subject. Rank on-subject clusters by
        # the coverage score (how many outlets cover it, recency breaking ties), NOT raw keyword
        # overlap — jaccard favours thin single-article clusters that Groq can't write up (empty
        # page). A manual pin bypasses the political gate (operator escape hatch). Prefer fresh;
        # fall back to the best on-subject cluster overall if none are fresh (hard pin still shows it).
        on_subject = [cl for cl in clusters if _match(cl) > 0]
        pool = [cl for cl in on_subject if cl.get("fresh", True)] or on_subject
        if pool:
            top = max(pool, key=lambda cl: cl["score"])
            clusters = [top] + [cl for cl in clusters if cl is not top]
            print(f"  override: pinned lead by query {query!r} "
                  f"(match={_match(top):.2f}, score={top['score']:.1f}, sources={len(top['items'])})")
        else:
            print(f"  override: no cluster matched query {query!r}; using auto rank")
        return clusters

    url = (ov.get("url") or "").strip()
    headline = (ov.get("headline") or "").strip()
    if url and headline:
        item = {
            "title": headline,
            "link": url,
            "source": (ov.get("source") or "").strip(),
            "published": now_utc(),
            "summary": (ov.get("summary") or "").strip(),
        }
        forced = _build_cluster([item])
        # Drop any existing cluster that is really the same story, then lead with the pin.
        clusters = [c for c in clusters if jaccard(forced["keywords"], c["keywords"]) < 0.6]
        clusters.insert(0, forced)
        print(f"  override: pinned manual lead {headline!r}")
        return clusters

    return clusters


def _group_of(clusters: list[dict], cands: list[dict],
              groups_idx: list[list[int]]) -> dict[int, int]:
    """Map each cluster's index in `clusters` to its LLM event-group label, for the candidates the
    editor grouped. Returns {} when there is no grouping (the no-AI path), so build() falls back to
    merge_events. `groups_idx` partitions positions in `cands`; translate those to positions in the
    full `clusters` list by object identity (cands are drawn from clusters)."""
    if not groups_idx:
        return {}
    pos = {id(c): i for i, c in enumerate(clusters)}
    out: dict[int, int] = {}
    for label, group in enumerate(groups_idx):
        for ci in group:
            if 0 <= ci < len(cands):
                i = pos.get(id(cands[ci]))
                if i is not None:
                    out[i] = label
    return out


def _find_merged(clusters: list[dict], picked: dict) -> dict | None:
    """The merged cluster that carries `picked` after the fold — `picked` itself if it hosted its
    event, else the host that absorbed its items (matched by a shared item link)."""
    for c in clusters:
        if c is picked:
            return c
    links = {it.get("link") for it in picked.get("items", [])}
    for c in clusters:
        if links & {it.get("link") for it in c.get("items", [])}:
            return c
    return None


def heal_archive(archive: dict, api_key: str) -> int:
    """One-off: re-derive per-event tags for every archived point with the pass-1 grouping model, then
    split the rows that turn out to hold more than one event. This is what dismantles rows welded by
    the old token-overlap rule — e.g. the 20-point attractor ddcee664da29, four unrelated events under
    one id — which predate per-point tagging and cannot be split by the (same) broken token test.

    Each row's point headlines are grouped; every point gets a transient `{row_id}:{group}` tag, and
    split_drifted_stories() then partitions the row by those tags. Afterwards every point is normalised
    to its (possibly new) row id, restoring the tag = row-id invariant that ingest maintains from then
    on. A row the model can't group (call failed) is left for split's headline-linkage fallback.
    Returns the number of rows split."""
    for story in archive.get("stories", []):
        pts = story.get("points", [])
        if len(pts) < 2:
            continue
        cands = [{"headline": p.get("text_en", "")} for p in pts]
        _idx, groups_idx, _beat = groq_editor(api_key, cands)
        if not groups_idx:
            print(f"  heal: row {story.get('id', '')[:12]} — no grouping, left to the fallback split")
            continue
        for label, group in enumerate(groups_idx):
            tag = f"{story.get('id', '')}:{label}"
            for i in group:
                if 0 <= i < len(pts):
                    pts[i]["event"] = tag
        if len(groups_idx) > 1:
            print(f"  heal: row {story.get('id', '')[:12]} — {len(pts)} points in "
                  f"{len(groups_idx)} events")
    healed = split_drifted_stories(archive)
    # Post-split every row is a single event; normalise every point's tag to its row id so future
    # ingest stays consistent (the `{row_id}:{group}` tags were only a scaffold for the split).
    for story in archive.get("stories", []):
        rid = story.get("id", "")
        for p in story.get("points", []):
            p["event"] = rid
    return healed


def build() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-ai", action="store_true", help="skip Groq, render from feeds only")
    parser.add_argument("--heal-archive", action="store_true",
                        help="one-off: LLM-group each archive row's points, tag them, split drifted "
                             "rows, and rewrite data/archive.json (needs a classifier key). Then exit.")
    args = parser.parse_args()

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    use_ai = bool(api_key) and not args.no_ai
    ai_watchdog_key = classify_key() if use_ai else ""
    if args.no_ai:
        print("Running in --no-ai mode (feeds only).")
    elif not api_key:
        print("GROQ_API_KEY not set — running in feeds-only fallback mode.")
    elif not ai_watchdog_key:
        print(f"No classifier key ({'/'.join(CLASSIFY_KEY_ENVS)}) — the watchdog beat falls back to "
              "WATCHDOG_KEYWORDS, which misses accountability phrased as consequence.")

    # ONE-OFF MAINTENANCE: re-tag and split archive rows welded by the old token-overlap rule, then
    # exit. Fetches no feeds and writes no page — it only rewrites data/archive.json. Needs a
    # classifier key (the grouping model). Run once after this change ships; ingest keeps rows coherent
    # thereafter, so it never runs on the cron.
    if args.heal_archive:
        heal_key = classify_key()
        if not heal_key:
            print(f"--heal-archive needs a classifier key ({'/'.join(CLASSIFY_KEY_ENVS)} or "
                  "GROQ_API_KEY); nothing changed.")
            return
        archive = load_archive()
        dedupe_stories(archive)
        n = heal_archive(archive, heal_key)
        prune_archive(archive, now_utc())
        save_archive(archive)
        print(f"Healed archive: split {n} drifted row(s); rewrote {ARCHIVE_PATH}.")
        return

    # The page moved to /breaking; delete the retired /breaking-news folder.
    cleanup_old_dir()

    print("Fetching feeds...")
    items = gather_items()
    print(f"  {len(items)} unique items")
    now = now_utc()
    ist_day = to_ist(now).strftime("%Y-%m-%d")

    state = load_state()
    if state.get("ist_day") != ist_day:
        state = {"ist_day": ist_day, "lead": None, "other_stories": [], "last_feed_hash": None}

    if not items:
        # Feeds unreachable/empty: keep the last good page untouched (no commit).
        if not OUT_HTML.exists():
            render(state, now)
            save_state({**state, "last_updated": now.isoformat(),
                        "render_version": RENDER_VERSION})
            print("No feed items; wrote initial placeholder.")
        else:
            print("No feed items; keeping existing page (no commit).")
        return

    # Loaded before ANY same-story test runs: the archive both remembers which story has been leading
    # and for how long (state is wiped at IST midnight, so tenure can't live there) and supplies the
    # background word frequencies that tell a story's own vocabulary from the city's common one.
    archive = load_archive()
    # Merge any id-collided entries ONCE, up front. This must happen before ingest_cluster/mark_lead
    # run: merging discards the losing story dict, so doing it later could throw away the very record
    # the lead's tenure stamps and headline were just written to.
    dedupe_stories(archive)
    # ...then split any row that has drifted into holding several events. Order matters: dedupe MERGES
    # id-collided rows and this SPLITS incoherent ones, so splitting second means a row merged a moment
    # ago is also checked for coherence.
    split_drifted_stories(archive)

    clusters = cluster_items(items)
    clusters = filter_local(clusters)  # Jaipur only — drop out-of-area stories
    print(f"  {len(clusters)} Jaipur cluster(s) after locality gate")

    # A manual pin (override.json / FORCE_* inputs) can force a chosen story to lead.
    override = load_override()

    # PASS 1 — THE EDITOR, now BEFORE the merge. It sees the RAW candidate clusters (merging first
    # collapses each event's fragments into one representative headline, so the model could no longer
    # separate the pieces) and returns TWO things in one call: an event PARTITION of the candidates —
    # the primary same-event signal, replacing headline-token overlap, which welded four unrelated
    # "demand"/"student" stories into one row — and the lead pick with its accountability beat. Skipped
    # for a manual pin and on the no-AI paths, which fall back to merge_events + rotate_lead as before.
    pick_idx, groups_idx, group_cands = -1, [], []
    if not override and use_ai and ai_watchdog_key:
        # group_input, NOT lead_candidates: it ALSO shows the editor the local Hindi press, so pass 1
        # can match a Hindi headline to its English twin cross-script (lead_candidates bars hindi_only
        # pre-editor). The grouping folds the twins into one event carrying both scripts' sources.
        group_cands = group_input(clusters)
        pick_idx, groups_idx, _beat = groq_editor(ai_watchdog_key, group_cands, archive, now)

    # Fold the clusters that are really ONE event, so coverage breadth is counted per event (the lead
    # race's whole basis). The LLM partition decides it when we have one; headline linkage (merge_events)
    # is the fallback for a no-AI run or a failed call — so "the call failing is safe" still holds.
    group_of = _group_of(clusters, group_cands, groups_idx)
    if group_of:
        # The editor SAW these clusters (checked each for a cross-script twin), so lead_candidates may
        # now admit a hindi_only one. And stamp each cluster's event-group label — BEFORE the merge, so
        # a merged host inherits it — so order_secondary can drop a Hindi lead's English twin (token
        # same_event can't match across scripts).
        for c in group_cands:
            c["editor_saw"] = True
        for i, c in enumerate(clusters):
            if i in group_of:
                c["event_group"] = group_of[i]
    clusters = merge_by_groups(clusters, group_of) if group_of else merge_events(clusters)

    if override:
        clusters = _force_lead(clusters, items, override)
        # Honour the explicit pin as the lead, but keep the secondary pool Jaipur-local.
        if clusters:
            clusters = [clusters[0]] + filter_local(clusters[1:])
    else:
        # The beat is JAIPUR, no topic gate: rank the fresh, non-ceremonial events — a protest, a
        # crime, a court order or a civic failure are all eligible. With nothing fresh at all this
        # comes back empty and we keep the last good page.
        ranked = apply_lead(clusters)
        # Promote the editor's pick. Its choice is final — no tenure cap, cooldown or outlet ceiling
        # overrides it. The picked RAW cluster may have been folded into a merged event, so locate the
        # merged cluster that now carries its items. `ranked or clusters` guards an all-local-Hindi day:
        # the editor already vetted the pick, so promote it even if apply_lead's ranking came back thin.
        chosen = None
        if 0 <= pick_idx < len(group_cands):
            chosen = _find_merged(ranked or clusters, group_cands[pick_idx])
        if chosen is not None:
            chosen["watchdog"] = chosen["watchdog_ai"] = True
            pool = ranked or clusters
            clusters = [chosen] + [c for c in pool if c is not chosen]
        else:
            # No editor this run (--no-ai, no key, the call failed/was unreadable, or the beat gate
            # rejected the pick). Fall back to the mechanical rotation — otherwise these runs have
            # nothing to stop the most-covered story renewing its own freshness and holding the slot
            # forever, the frozen page this whole design exists to prevent.
            clusters = rotate_lead(ranked, archive, now)
    if not clusters:
        print("No fresh Jaipur lead; keeping last page (no commit).")
        return

    top = clusters[0]
    # Never headline a stale item as "breaking now": if the auto-picked lead isn't fresh, keep the last
    # good page. `lead_fresh` (not `fresh`) is the test — a lone fresh re-report of an archival event is
    # not a fresh lead (the roof-collapse case). Manual pins are exempt.
    if not override and not top.get("lead_fresh", top.get("fresh", True)):
        print("No fresh Jaipur lead; keeping existing page (no commit).")
        return

    # Web enrichment: search for related coverage of the CHOSEN story across many outlets and fold it
    # into the lead cluster, so the timeline gains more granular, timestamped points from multiple
    # sources (and the AI has richer, well-attributed material). Run it for the auto-picked lead AND
    # for a query pin, so a pinned story keeps gathering fresh dated developments each run and its
    # title — which foregrounds the newest development — evolves day to day instead of freezing (a
    # 3-day pin would otherwise show one unchanging headline). A url+headline pin is a synthetic
    # one-item cluster with no real coverage to deepen, so it stays skipped.
    if not override or override.get("query"):
        top = enrich_lead(top, items)
        clusters[0] = top

    # Order-independent hash of the lead's (base + enriched) headline set: it changes when genuinely
    # new coverage appears — base feed or related-coverage enrichment — so the timeline grows, but not
    # on mere RSS reordering. A RENDER_VERSION bump still forces a one-time re-render.
    feed_hash = hashlib.sha1(
        "|".join(sorted({normalize(i["title"]) for i in top["items"] if i["title"]})).encode()
    ).hexdigest()[:16]

    # Skip the REWRITE when the top-story feed is unchanged AND already rendered by this output
    # version (no Groq call). A RENDER_VERSION bump forces a one-time re-render.
    # An active override always re-renders so the pinned story takes effect immediately.
    # Exception: never sit frozen past MAX_STALE_HOURS — a single-source lead's title set never
    # changes, so without this the page would stall on a stale lead for the whole
    # FRESH_LEAD_HOURS window. Once stale we proceed anyway to re-rank, re-enrich and re-write.
    feed_changed = feed_hash != state.get("last_feed_hash")
    up_to_date = state.get("render_version") == RENDER_VERSION
    stale_h = _hours_since(state.get("last_updated"), now)
    too_stale = stale_h >= MAX_STALE_HOURS
    if (OUT_HTML.exists() and state.get("lead") and not feed_changed
            and up_to_date and not override and not too_stale):
        # Nothing new to SAY, but the run did happen — record it as a heartbeat and re-render so
        # the page can show "अंतिम जाँच" (last checked) next to "अंतिम अपडेट" (last content change).
        # Without this the page looks dead to a reader whenever coverage is quiet: runs land hours
        # apart (GitHub throttles the cron heavily), so a skipped run left the stamp frozen for
        # 4h+ with everything green. Cheap — render() is local; no Groq call, no invented content.
        print(f"No change in top-story feed and page is fresh ({stale_h:.1f}h old); "
              "keeping the story, refreshing the अंतिम जाँच stamp only.")
        state["last_checked"] = now.isoformat()
        render(state, now)
        save_state(state)
        return

    # Accumulate EVERY local story's multi-day history — not just the lead — so ongoing stories keep
    # building their arc even on days they aren't the headline, and the wider-window backfill seeds
    # the weeks that preceded today. Then narrate the lead's full arc.
    story = ingest_cluster(archive, top, now)   # the lead — capture its arc for the AI
    for cl in clusters[1:]:
        ingest_cluster(archive, cl, now)
    # The lead is final now (post-enrichment), so start/extend the tenure clock on every archived row
    # of this EVENT and stop every other story's. rotate_lead() reads these stamps on the next run.
    # Ingest runs first, so a row created for the lead this run is already in the matched set.
    lead_rows = matching_stories(archive, top)
    if not any(s is story for s in lead_rows):   # identity, not ==: these are big dicts
        lead_rows.append(story)
    mark_lead(archive, lead_rows, now)
    prune_archive(archive, now)
    # The timeline ("घटनाक्रम") is ALWAYS the ONE lead story's own chronology, built from the ENRICHED
    # LEAD CLUSTER's own articles (top["items"]) — the exact coverage the AI titles from — so the
    # headline and the timeline can never describe different stories. Older points from the 30-day
    # archive are folded in only when they are the SAME EVENT: a point that carries an `event` tag must
    # match the lead row's, so a DIFFERENT event sitting in the same row (the four-events-one-row bug)
    # is excluded even when it shares a generic word like मांग/छात्राओं with the lead. Untagged legacy
    # points fall back to headline linkage until --heal-archive tags them.
    cluster_pts = _cluster_points(top)
    cluster_urls = {p.get("url") for p in cluster_pts}
    lead_heads = _headline_sets(i["title"] for i in top["items"])
    lead_event = story.get("id", "")

    def _same_event_point(p: dict) -> bool:
        ev = p.get("event")
        if ev:
            return ev == lead_event
        return _headlines_link(lead_heads, _headline_sets([p.get("text_en", "")]), EVENT_MIN_SHARED)

    extra_pts = [p for p in story.get("points", [])
                 if p.get("url") not in cluster_urls and _same_event_point(p)]
    all_pts = sorted(cluster_pts + extra_pts, key=lambda p: p.get("iso", ""))
    # Anchor the arc on the fresh burst: drop points older than the newest by more than ARC_SPAN_DAYS,
    # so a stale namesake point can't stretch a "breaking" timeline across weeks or mis-date the update
    # stamp (the roof-collapse arc spanned 6 Jul -> 1 Aug). A genuine multi-week arc is kept; outliers go.
    if all_pts:
        newest_dt = _iso_or(all_pts[-1].get("iso", ""), now)
        all_pts = [p for p in all_pts if _days_ago(p.get("iso", ""), newest_dt) <= ARC_SPAN_DAYS]
    arc = _arc_sample(all_pts, TIMELINE_MAX)
    tl_heading, tl_note = "घटनाक्रम", "इसी खबर का सिलसिला — नवीनतम अपडेट सबसे ऊपर।"
    print(f"  archive: {len(archive['stories'])} story(ies); lead cluster {len(cluster_pts)} own "
          f"point(s) + {len(extra_pts)} archived; narrating {len(arc)}")

    # The स्रोत (Source) cards come from the timeline arc's own events — the outlets behind the
    # घटनाक्रम points — so the bottom links always match the timeline shown. Falls back to the lead
    # cluster's own sources only if the arc somehow yields none (see _lead_from_ai).
    src_objs = arc_sources(arc) or None

    lead = None
    other_stories: list[dict] = []
    if use_ai:
        print("Asking Groq for analysis...")
        # The classifier's tokens are reserved out of this budget, so the two requests fit the cap
        # together even when both keys draw on one Groq org.
        core = groq_analyze(api_key, clusters, arc, source_objs=src_objs)
        if core:
            # PASS 3, a fresh token window later: the critique, what-next, Hindi source titles and
            # secondary cards. Merging the two responses means _lead_from_ai reads exactly the shape
            # it always has — it cannot tell the story arrived in two pieces.
            ai = {**core, **groq_detail(api_key, top, core, clusters, source_objs=src_objs)}
            lead, other_stories = _lead_from_ai(ai, clusters, source_objs=src_objs)

    ai_headline = lead is not None   # a holding-page headline must never be remembered as the story's
    if lead is None:
        # No AI / Groq failed: a clean Hindi holding page — never English feed text.
        print("Groq unavailable — rendering Hindi holding page.")
        lead, other_stories = _holding_lead(), []

    # Stamp the timeline with real archived date+time where the mapping is unambiguous.
    attach_dev_times(lead, arc)
    # Safety net: a single-source story can still come back with one development — expand it into a
    # relative-labelled arc from the already-sourced key_facts/what_next so the timeline is never a
    # lone entry (no fabricated times or facts).
    
    ensure_timeline_depth(lead)

    # Never overwrite a good page with a blank one: if the AI came back with no body and no timeline
    # (e.g. a thin cluster it couldn't write up), keep the last rendered page instead of publishing
    # an empty "developing" shell. A brand-new day (no prior lead) still falls through to render.
    if (not (lead.get("analysis") or "").strip() and not lead.get("developments")
            and OUT_HTML.exists() and state.get("lead")):
        print("AI lead came back empty; keeping last good page (no commit).")
        return

    # Hold the headline steady while the FACTS are unchanged (see the HEADLINE_KEEP note above). The
    # test is factual, not textual: same archived story, and no development newer than the one that
    # produced the current headline. A real new development lifts newest_iso and the AI's fresh
    # headline is adopted. Both stamps live on the ARCHIVE story, so they survive the IST-midnight
    # state reset — `story` is the archive record rotate_lead/mark_lead track.
    # A holding page is skipped entirely: its generic wording is not this story's headline.
    newest_iso = story["points"][-1].get("iso", "") if story.get("points") else ""
    prev_headline = (story.get("headline") or "").strip()
    if ai_headline:
        if prev_headline and newest_iso and newest_iso <= (story.get("headline_iso") or ""):
            if (lead.get("headline") or "").strip() != prev_headline:
                print("  no development newer than the current headline — keeping the published wording")
            lead["headline"] = prev_headline
        else:
            story["headline_iso"] = newest_iso
        story["headline"] = (lead.get("headline") or "").strip() or prev_headline

    state.update(
        {
            "ist_day": ist_day,
            "last_updated": now.isoformat(),
            "last_checked": now.isoformat(),
            "last_feed_hash": feed_hash,
            "render_version": RENDER_VERSION,
            "lead": lead,
            "other_stories": other_stories,
            "timeline_heading": tl_heading,
            "timeline_note": tl_note,
        }
    )
    render(state, now)
    save_state(state)
    save_archive(archive)
    print(f"Done. Lead: {lead.get('headline','')!r} "
          f"({top.get('sources', 0)} outlet(s)) "
          f"— {len(lead.get('developments', []))} development(s), "
          f"{len(other_stories)} other stor(y/ies).")


def _lead_from_ai(ai: dict, clusters: list[dict],
                  source_objs: list[dict] | None = None) -> tuple[dict | None, list[dict]]:
    """Map the Groq Hindi JSON onto the render model. Returns (lead, other_stories). `source_objs`
    (the lead story's arc sources) render as the स्रोत cards when given, else the lead cluster's sources."""
    top = clusters[0]
    # to_hindi() strips English/acronyms/field-name tags from every VISIBLE field (not the
    # event_type enum, which is a non-visible tag) so the page stays Devanagari-only.
    headline = to_hindi((ai.get("lead_headline") or "").strip())
    if not headline:
        headline = to_hindi(top.get("headline", ""))   # de-Latinised cluster headline as fallback
    if not headline:
        return None, []
    event_type = (ai.get("event_type") or "other").strip().lower()
    analysis = to_hindi((ai.get("analysis") or "").strip())

    # key_facts / developments must be flat arrays of strings / {date_label,text} objects. The model
    # sometimes nests them (an array-in-an-array, or the whole developments list dropped into
    # key_facts); coerce defensively so a raw structure repr NEVER reaches the page.
    key_facts = _ai_str_list(ai.get("key_facts"), 8)
    accountability = _ai_str_list(ai.get("accountability_questions"), 5)
    what_next = to_hindi((ai.get("what_next") or "").strip())

    developments: list[dict] = []

    def add_dev(d) -> None:
        if len(developments) >= TIMELINE_MAX:
            return
        if isinstance(d, dict):
            text = _ai_str(d.get("text") or d.get("") or "")
            label = _ai_str(d.get("date_label") or d.get("label") or d.get("_") or "")
            if text:
                developments.append({"label": label, "text": text})
        elif isinstance(d, (list, tuple)):
            for i in d:            # recover a nested [{date_label,text}, …] the model wrapped in a list
                add_dev(i)
        elif isinstance(d, str):
            t = to_hindi(d.strip())
            if t:
                developments.append({"label": "", "text": t})
        # any other type: skip — never str() it onto the page

    for d in (ai.get("developments") or []):
        add_dev(d)

    src_objs = source_objs if source_objs is not None else cluster_sources(top, limit=6)
    sources_hi = ai.get("sources_hi") or []
    sources = []
    for i, s in enumerate(src_objs):
        # sources_hi is {title, summary} (so the स्रोत card can carry a description like the
        # यह भी ब्रेकिंग cards do), but a bare title string is still accepted: a model that answers in
        # the older shape then renders title-only cards instead of losing every source. Same
        # dict-or-str tolerance as add_dev above.
        raw = sources_hi[i] if i < len(sources_hi) else None
        if isinstance(raw, dict):
            hi = _ai_str(raw.get("title") or raw.get("headline") or "") or None
            summary_hi = _ai_str(raw.get("summary") or "")
        elif isinstance(raw, str):
            hi, summary_hi = _ai_str(raw), ""
        else:
            hi, summary_hi = None, ""
        # Drop a source only when the card would carry NOTHING that identifies it — no Hindi title,
        # no summary, and no resolvable outlet. Dropping on a missing title alone throws away good
        # content: when the model echoes the English titles it still writes the summaries in Hindi
        # (commit 9bff1fb — 4 junk titles, 4 perfect summaries), so a title-only test would have
        # emptied the whole स्रोत section on a run where every description was fine. With a title
        # missing, the render's fallback chain (title_hi or hindi_source or "ताज़ा रिपोर्ट") supplies
        # the heading and the card keeps its description, publisher and timestamp — the shape commit
        # 9207fe5 already shipped, where four cards were headed by their outlet name and read fine.
        if not hi and not summary_hi and not hindi_source(s["source"]):
            continue
        sources.append({"title_hi": hi or "", "summary_hi": summary_hi, "url": s["url"],
                        "source": s["source"], "published": s["published"]})

    # The source whose angle and tone the write-up adopted leads the स्रोत cards, so a reader can see
    # WHO reported the story that way. Reordering happens AFTER the positional sources_hi mapping
    # above — the Hindi title for card i belongs to src_objs[i], so moving anything before that pairs
    # each card with another outlet's headline. -1 (or a malformed index) means no source challenged
    # the government/system, and the cards keep their coverage order.
    lead_src = ai.get("lead_source_index")
    if isinstance(lead_src, str) and lead_src.strip().lstrip("-").isdigit():
        lead_src = int(lead_src.strip())
    if isinstance(lead_src, int) and 0 <= lead_src < len(src_objs):
        url = src_objs[lead_src].get("url")
        pick = next((i for i, s in enumerate(sources) if s["url"] == url), None)
        if pick:  # 0 is already first; None means the card was dropped as unidentifiable
            sources.insert(0, sources.pop(pick))
            print(f"  angle: leading with source #{lead_src} ({src_objs[lead_src].get('source') or '?'})")

    # Outlets the feed named but HINDI_SOURCE cannot render in Devanagari lose their byline on the
    # page. Nothing downstream can report which alias is missing — by design the English name never
    # reaches the HTML — so name them in the Actions log, where the next whitelist edit is a
    # copy-paste. Log-only: an unknown outlet is not an error.
    unmapped = sorted({s["source"] for s in src_objs if s.get("source") and not hindi_source(s["source"])})
    if unmapped:
        print(f"  note: no HINDI_SOURCE entry for {', '.join(unmapped)} — cards render without a byline")

    lead = {
        "id": cluster_id(top),
        "headline": headline,
        "event_type": event_type,
        "analysis": analysis,
        "key_facts": key_facts,
        "accountability_questions": accountability,
        "what_next": what_next,
        "developments": developments,
        "sources": sources,
    }

    others = order_secondary(clusters)  # other fresh political stories, most-covered first
    os_ai = ai.get("other_stories") or []
    other_stories = []
    for i, c in enumerate(others):
        if i >= len(os_ai) or not isinstance(os_ai[i], dict):
            continue
        hl = to_hindi((os_ai[i].get("headline") or "").strip())
        summary = to_hindi((os_ai[i].get("summary") or "").strip())
        src = cluster_sources(c, limit=1)
        src_hi = hindi_source(src[0]["source"]) if src else ""
        # Same degrade as the स्रोत cards above: an echoed English headline blanks, but the Hindi
        # summary usually survives, so keep the card whenever it still has a summary or a nameable
        # outlet and let the render fall back for the heading. Drop only the truly contentless ones.
        if not hl and not summary and not src_hi:
            continue
        other_stories.append({
            "headline": hl,
            "summary": summary,
            "url": src[0]["url"] if src else PAGE_URL,
            "source": src[0]["source"] if src else "",
        })
    return lead, other_stories


def _holding_lead() -> dict:
    """A fully-Hindi holding lead used only when Groq is unreachable (no English)."""
    return {
        "id": "holding",
        "headline": "जयपुर: ताज़ा खबरें अपडेट हो रही हैं",
        "event_type": "other",
        "analysis": "विस्तृत हिंदी कवरेज तैयार हो रहा है। कृपया कुछ ही देर में दोबारा देखें — "
                    "यह पेज दिनभर अपने-आप अपडेट होता रहता है।",
        "developments": [],
        "sources": [],
    }


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def esc(text: str) -> str:
    return html.escape(text or "", quote=True)


def _hindi_clock(d: datetime) -> str:
    """Fully-Hindi clock, e.g. 'शाम 5:22 बजे' (no AM/PM/IST)."""
    h = d.hour
    period = ("रात" if (h < 4 or h >= 19) else "सुबह" if h < 12
              else "दोपहर" if h < 16 else "शाम")
    return f"{period} {h % 12 or 12}:{d.minute:02d} बजे"


def _hindi_datetime(dt: datetime) -> str:
    d = to_ist(dt)
    return f"{d.day} {HINDI_MONTHS[d.month - 1]} {d.year}, {_hindi_clock(d)}"


def hindi_source(name: str) -> str:
    """Devanagari outlet name for the common outlets; empty for unknown ones so no
    English brand text leaks onto the page.

    Tries, in order: the exact key, the squashed key (so "lokmattimes.com" reaches the "lokmat times"
    entry), and then each label of a sub-domain, longest first — "timesofindia.indiatimes.com" is
    resolved by its "timesofindia" label, "realty.economictimes.indiatimes.com" by "economictimes".
    An outlet that matches nothing still returns "" and renders as a time-only card: an unrecognised
    brand must never leak onto the page as Latin text."""
    raw = (name or "").strip()
    if not raw:
        return ""
    hit = HINDI_SOURCE.get(raw.lower())
    if hit:
        return hit
    hit = _HINDI_SOURCE_SQUASHED.get(_squash_outlet(raw))
    if hit:
        return hit
    if "." in raw:
        for label in sorted(raw.lower().split("."), key=len, reverse=True):
            hit = _HINDI_SOURCE_SQUASHED.get(_squash_outlet(label))
            if hit:
                return hit
    return ""


# Internal JSON field names the model sometimes echoes as a bogus "(source)" tag — always stripped.
_PROVENANCE_TAGS = {
    "analysis", "lead_story", "lead story", "other_stories", "other stories", "story_history",
    "story history", "key_facts", "key facts", "what_next", "developments", "development",
    "sources", "source", "sources_hi", "lead_sources_en", "other_stories_en", "output_schema",
    "लीड स्रोत", "लीड-स्रोत", "स्रोत", "मुख्य स्रोत",
}
_LATIN_RE = re.compile(r"[A-Za-z]")
_DEVANAGARI_RE = re.compile(r"[ऀ-ॿ]")
# Punctuation left orphaned at a field's edges once the English around it has been stripped. The two
# ends need different sets: a field may not START with sentence punctuation (the leading ".." on the
# live page is a stripped outlet name), but it may legitimately END with a full stop, so "." and ","
# are trimmed from the head only. The danda (।) and the double quote are never trimmed — they close
# and wrap real Hindi sentences.
_EDGE_JUNK_LEAD = " \t'‘’`#&*/\\|+=_~^:;,.-–—"
_EDGE_JUNK_TAIL = " \t'‘’`#&*/\\|+=_~^:;-–—"
_PAREN_RE = re.compile(r"[（(]\s*([^()（）]*?)\s*[)）]")
# The model sometimes copies the schema's own structural labels into the prose, so a paragraph opens
# "पहला पैराग्राफ — राज्य सरकार पर…" instead of the sentence itself. _PROVENANCE_TAGS only catches the
# Latin, parenthesised form of that mistake; this catches the Devanagari ordinal form. MULTILINE so it
# fires at the head of EVERY paragraph, not just the start of the field.
_PARA_LABEL_RE = re.compile(
    # Horizontal whitespace only ([^\S\n], not \s) — \s would swallow the blank line BETWEEN
    # paragraphs and collapse the \n\n breaks that render() splits the body on.
    r"^[^\S\n]*"
    r"(?:पहला|पहली|पहले|दूसरा|दूसरी|दूसरे|तीसरा|तीसरी|तीसरे|चौथा|चौथी|चौथे"
    r"|पाँचवाँ|पाँचवीं|पांचवां|पांचवीं|अंतिम)\s*"
    r"(?:पैराग्राफ|पैरा|अनुच्छेद|खंड)\s*"
    r"[—–\-:.)]+\s*",
    re.MULTILINE,
)
# Longest-first so "भूस्खलन समारोह" wins over any shorter key that overlaps it.
_TERM_RE = re.compile("|".join(re.escape(k) for k in sorted(TERM_HI, key=len, reverse=True)))
# Whole-token match of a known acronym/org (Latin boundaries so digits/dates are untouched).
_ORG_RE = re.compile(
    r"(?<![A-Za-z])(" + "|".join(re.escape(k) for k in sorted(ORG_HI, key=len, reverse=True)) + r")(?![A-Za-z])",
    re.IGNORECASE,
)


def to_hindi(text: str) -> str:
    """Force a visible AI text field to Devanagari-only.

    The /breaking page must never show English. The model sometimes (a) appends its input field
    name as a fake citation — '(analysis)', '(lead_story)', '(other_stories)', (b) copies the
    schema's structural labels into the prose — 'पहला पैराग्राफ — …', (c) leaves English acronyms
    (JDA, BJP, ED, ACB, FIR…) in the prose, and (d) translates an English phrase word-by-word into
    Devanagari that means something else ('groundbreaking ceremony' → 'भूस्खलन समारोह', i.e. a
    LANDSLIDE). This deterministic pass, applied to every visible field in _lead_from_ai,
    guarantees a clean page regardless of the model:
      1. drop echoed paragraph labels at the head of any paragraph — 'दूसरा पैराग्राफ —';
      2. drop provenance/Latin parenthetical tags — '(analysis)', '(JDA)', '(लीड स्रोत)';
      3. correct known literal-translation traps (TERM_HI);
      4. rewrite known acronyms to their conventional Hindi form (ORG_HI);
      5. strip any residual Latin run (unknown English) — 'not allowed at all';
      6. tidy whitespace, empty brackets and stray space before Hindi punctuation;
      7. ANNIHILATION GUARD — if step 5 ate the whole field, return '' instead of the residue.
    Numbers and dates (10-12, 9:32) are preserved; newlines (paragraph breaks) are kept."""
    if not text:
        return text
    # A literal escape token the model sometimes emits ('\\n') must become a REAL newline BEFORE the
    # Latin strip below — otherwise the strip deletes the 'n' and leaves a bare '\' on the page (the
    # old '\\' paragraph-separator artifact). render() later collapses newlines into one paragraph.
    text = text.replace("\\n", "\n")

    def _drop_paren(m: "re.Match") -> str:
        inner = m.group(1).strip()
        low = inner.lower()
        if low in _PROVENANCE_TAGS:
            return ""
        # a parenthetical that is purely Latin/acronym (e.g. '(analysis)', '(JDA)', '(policy)')
        if inner and _LATIN_RE.search(inner) and re.fullmatch(r"[A-Za-z0-9 _./&'\-]+", inner):
            return ""
        return m.group(0)

    text = _PARA_LABEL_RE.sub("", text)
    text = _PAREN_RE.sub(_drop_paren, text)
    text = _TERM_RE.sub(lambda m: TERM_HI[m.group(0)], text)
    text = _ORG_RE.sub(lambda m: ORG_HI[m.group(1).lower()], text)
    dropped_latin = len(_LATIN_RE.findall(text))  # measured for the annihilation guard below
    text = _LATIN_RE.sub("", text)               # strip any leftover English letters
    text = re.sub(r"[（(]\s*[)）]", "", text)      # drop now-empty brackets
    text = re.sub(r"[（(]\s+", "(", text)
    text = re.sub(r"\s+[)）]", ")", text)
    text = re.sub(r"[^\S\n]+", " ", text)         # collapse spaces/tabs, keep newlines
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\s+([।,;:.!?])", r"\1", text)  # no space before punctuation
    # Orphaned Latin typography left at the edges once its English words are gone — the apostrophe in
    # "Rajasthan CM's remark" survives the strip as a trailing "मुख्यमंत्री'". Only characters that can
    # never legitimately open or close a Hindi field are trimmed; the Devanagari danda (।) and double
    # quotes are deliberately left alone.
    text = text.lstrip(_EDGE_JUNK_LEAD).rstrip(_EDGE_JUNK_TAIL).strip()

    # Annihilation guard. The Latin strip at step 5 deletes letters CHARACTER BY CHARACTER and keeps
    # digits/punctuation, so a field the model answered in English collapses to its residue rather
    # than to nothing: 'Social News XYZ: Jaipur protest' -> ':', 'Jaipur Metro Phase 2 begins' -> '2',
    # 'NSUI leaders protest: #StudentUnion' -> ': #'. Those are non-empty strings, so every caller's
    # `if not hi: continue` drop sailed past them and the residue shipped as a source-card headline
    # (commits 9bff1fb / 13776d9).
    #
    # The test is PROPORTIONAL, not "did any Devanagari survive": step 4 rewrites known acronyms, so
    # an English headline carrying one of them leaves a Devanagari stub rather than nothing
    # ('NSUI leaders protest in Jaipur' -> 'एनएसयूआई'), which is just as unusable as ':' and would
    # sail past a presence check. Comparing what was deleted against what was kept catches both, and
    # needs no magic threshold: if English outweighed Hindi, the model answered in English — report
    # empty so the caller drops the field or falls back.
    #
    # Safe by construction, in the other direction: `dropped_latin` is counted AFTER the ORG_HI/TERM_HI
    # rewrites, so a field that is Latin-only on input but fully mapped ('BJP' -> 'भाजपा',
    # 'JDA ने कहा') deletes nothing and can never be blanked. A field with no Latin at all
    # ('2026-07-13', '10-12') is likewise untouched, and a long Hindi paragraph carrying a few stray
    # English words keeps far more Devanagari than it loses. Verified against 40 committed revisions
    # of data/state.json (2,556 visible strings): the only fields it blanks are the known bad ones.
    if text and dropped_latin > len(_DEVANAGARI_RE.findall(text)):
        return ""
    return text


def _ai_str(x) -> str:
    """Coerce ONE AI value to a clean Hindi string. A str is sanitized via to_hindi; anything else
    (a list/dict the model wrongly nested) becomes '' — we NEVER str() a list/dict, because that dumps
    a raw JSON/Python repr onto the page (the '[{\'_\': …}]' / 'key","key2"' garbage seen when Groq
    returns a mis-shaped array). See _ai_str_list and _lead_from_ai."""
    return to_hindi(x.strip()) if isinstance(x, str) else ""


def _ai_str_list(x, limit: int) -> list[str]:
    """Flatten an AI 'array of strings' field into clean Hindi strings. Tolerates nested lists (the
    model sometimes wraps items in sub-lists) and silently drops dicts/None, so a mis-shaped
    key_facts/sources array yields real strings instead of a stringified structure."""
    out: list[str] = []

    def walk(v) -> None:
        if len(out) >= limit:
            return
        if isinstance(v, str):
            s = to_hindi(v.strip())
            if s:
                out.append(s)
        elif isinstance(v, (list, tuple)):
            for i in v:
                walk(i)
        # dicts / other types: skip — a dict is the wrong shape for a strings array

    walk(x)
    return out[:limit]


def _src_time(s: dict) -> str:
    try:
        dt = datetime.fromisoformat(s["published"])
    except Exception:
        return ""
    d = to_ist(dt)
    return f"{d.day} {HINDI_MONTHS[d.month - 1]}, {_hindi_clock(d)}"


def _source_card(s: dict) -> str:
    """One स्रोत card. The heading prefers the AI's Hindi title and falls back to the outlet name.

    When it DOES fall back, the outlet name is dropped from the byline below — otherwise the card
    prints the same words twice, which is what the 31 Jul page shipped: "एबीपी लाइव / एबीपी लाइव ·
    31 जुलाई, रात 12:47". The timestamp alone reads as a deliberate short card rather than a bug."""
    name_hi = hindi_source(s.get("source", ""))
    title = _ai_str(s.get("title_hi") or "")
    heading = title or name_hi or "ताज़ा रिपोर्ट"
    byline = "" if not title else name_hi     # heading already IS the outlet — don't repeat it
    return (
        f'<div class="card-text fade-in">'
        f'<a href="{esc(s["url"])}" rel="nofollow">'
        f'<h3>{esc(heading)}</h3>'
        + (f'<p class="desc">{esc(s["summary_hi"])}</p>' if s.get("summary_hi") else "")
        + f'<div class="info">{_src_meta(byline, _src_time(s))}</div>'
        f'</a></div>'
    )


def _src_meta(name_hi: str, time_hi: str) -> str:
    """Build the '.info' row from a Hindi source name + Hindi time, omitting blanks."""
    parts = []
    if name_hi:
        parts.append(f'<span class="src">{esc(name_hi)}</span>')
    if time_hi:
        parts.append(f'<span>{esc(time_hi)}</span>')
    return '<span class="dot"></span>'.join(parts)


def _hindi_point_label(point: dict) -> str:
    """Compact Hindi date+time (IST) for one archived development point, e.g.
    '13 जुलाई, दोपहर 4:06 बजे'. Uses the stored `iso`; falls back to `date`+`time_ist`.
    Returns "" only when the point carries no usable timestamp."""
    iso = point.get("iso")
    if iso:
        try:
            d = to_ist(datetime.fromisoformat(iso))
            return f"{d.day} {HINDI_MONTHS[d.month - 1]}, {_hindi_clock(d)}"
        except Exception:
            pass
    date, time_ist = point.get("date", ""), point.get("time_ist", "")
    try:
        y, m, day = (int(x) for x in date.split("-"))
    except Exception:
        return date or ""
    label = f"{day} {HINDI_MONTHS[m - 1]}"
    try:
        hh, mm = (int(x) for x in time_ist.split(":"))
        return f"{label}, {_hindi_clock(datetime(y, m, day, hh, mm))}"
    except Exception:
        return label


def _arc_sample(points: list[dict], n: int) -> list[dict]:
    """Down-sample a long point list to <=n items while keeping chronological order and always the
    first and last points, so a weeks-long arc narrated to the AI still spans शुरुआत → अब."""
    if len(points) <= n or n <= 0:
        return points
    step = (len(points) - 1) / (n - 1)
    idxs = sorted({round(i * step) for i in range(n)})  # includes 0 and len-1 (first & last)
    return [points[i] for i in idxs]


def attach_dev_times(lead: dict, points: list[dict]) -> None:
    """Stamp each timeline development with a real archived timestamp + source outlet where the mapping
    is unambiguous — never fabricated.

    Two cases:
    - Counts match (devs == points): the AI narrated exactly one development per dated point in order,
      so align by index and use each point's exact IST date+time and reporting outlet.
    - Richer timeline (devs != points): the AI added process-milestone steps beyond the dated points
      (relative labels like 'शिकायत के बाद' for undated ones). We can't align by index, so we attach
      the outlet only to steps whose date_label exactly matches an archived point's Hindi label, and
      leave the relative-label steps as the AI wrote them (text still shows; no invented time)."""
    devs = lead.get("developments") or []
    if not devs or not points:
        return
    if len(devs) == len(points):
        for dev, point in zip(devs, points):
            label = _hindi_point_label(point)
            if label:
                dev["label"] = label
            src_hi = hindi_source(point.get("source", ""))
            if src_hi:
                dev["source_hi"] = src_hi
        return
    # Richer timeline: map each archived point's Hindi label -> its outlet, then stamp the outlet onto
    # any development the AI dated to that exact label.
    src_by_label: dict[str, str] = {}
    for point in points:
        label = _hindi_point_label(point)
        if label:
            src_by_label.setdefault(label, hindi_source(point.get("source", "")))
    for dev in devs:
        src_hi = src_by_label.get((dev.get("label") or "").strip())
        if src_hi:
            dev["source_hi"] = src_hi


def ensure_timeline_depth(lead: dict) -> None:
    """Guarantee the timeline is never a lone entry.

    A genuinely single-source breaking story has only one dated archive point, so the AI can hand
    back just one development even though the (now generalized) prompt asks for a multi-step arc.
    When there are fewer than MIN_TIMELINE_STEPS, expand into a narrative arc using ONLY content the
    AI already produced from sources — the lead's own key_facts and what_next — with RELATIVE Hindi
    labels and NO timestamps or outlet stamps. This invents no facts and no times; it re-narrates
    already-sourced content as ordered steps so 'घटनाक्रम' reads as शुरुआत → अब. The one real dated
    development keeps its real time/outlet at the top; the forward-looking 'आगे' step sits last as
    the live/developing point. The prompt is the primary path — this is a best-effort safety net."""
    devs = lead.get("developments") or []
    if len(devs) >= MIN_TIMELINE_STEPS:
        return
    seen = {(d.get("text") or "").strip() for d in devs if (d.get("text") or "").strip()}

    context_steps: list[dict] = []
    for fact in (lead.get("key_facts") or []):
        if not isinstance(fact, str):   # key_facts are already clean strings; skip any stray non-string
            continue
        text = fact.strip()
        if text and text not in seen:
            context_steps.append({"label": "मामले में", "text": text})
            seen.add(text)

    what_next = (lead.get("what_next") or "").strip()
    tail = [{"label": "आगे", "text": what_next}] if what_next and what_next not in seen else []

    need = MIN_TIMELINE_STEPS - len(devs)
    context_steps = context_steps[:max(need - len(tail), 0)]
    if context_steps or tail:
        lead["developments"] = devs + context_steps + tail


BRAND_SUFFIX = "ब्रेकिंग जयपुर न्यूज़"

_CONTRACT = None


def _contract():
    """Load the sibling page_contract module by path, once.

    By path rather than `import page_contract` because this file is itself loaded by path — both
    check_page.py and the tests use spec_from_file_location from whatever cwd CI happens to run in,
    and then `breaking/` is not on sys.path. The dependency runs one way only (generator →
    page_contract), so there is no import cycle."""
    global _CONTRACT
    if _CONTRACT is None:
        spec = importlib.util.spec_from_file_location(
            "breaking_page_contract", Path(__file__).resolve().with_name("page_contract.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CONTRACT = mod
    return _CONTRACT


def _assert_valid_body(analysis_html: str) -> None:
    """Post-output guard for the पूरी खबर body: exactly ONE non-empty <p>, and no stray backslash or
    leaked line-break token. Raise ValueError so render() aborts before a malformed page is written
    (hence before it is committed or snapshotted).

    The rules themselves now live in page_contract.assert_valid_body, alongside the rest of the page
    contract; this stays as the name check_page.py and render() already call. PageContractError
    subclasses ValueError, so every existing `except ValueError` keeps working."""
    _contract().assert_valid_body(analysis_html)


def render(state: dict, now: datetime) -> None:
    lead = state.get("lead") or {}
    other_stories = state.get("other_stories") or []
    # Two distinct stamps, so a quiet news hour can't be mistaken for a dead pipeline:
    #   अंतिम अपडेट = when the STORY last changed (state["last_updated"]);
    #   अंतिम जाँच  = when the bot last checked the feeds (state["last_checked"], every run).
    # Falls back to `now` for a first render / pre-heartbeat state file. The check stamp is hidden
    # when it isn't meaningfully newer than the update stamp — no point showing both on a run that
    # just rewrote the page.
    updated_ist = _hindi_datetime(_iso_or(state.get("last_updated"), now))
    checked_dt = _iso_or(state.get("last_checked"), now)
    checked_ist = _hindi_datetime(checked_dt)
    show_checked = checked_ist != updated_ist

    headline = lead.get("headline") or "जयपुर: ताज़ा खबरें अपडेट हो रही हैं"
    headline_html = esc(headline)
    title = (f"{headline} | {BRAND_SUFFIX}" if lead.get("headline")
             else f"{BRAND_SUFFIX} — लाइव अपडेट | जयपुर न्यूज़")

    # पूरी खबर is ONE flowing paragraph. Strip any legacy separator/backslash artifact and collapse
    # every break so the body renders as a single <p> (no scatter, and no separator token survives).
    body = (lead.get("analysis") or "").replace("\\n", " ").replace("\\", " ")
    body = re.sub(r"\s+", " ", body).strip()
    analysis_html = f"<p>{esc(body)}</p>" if body else "<p>खबर विकसित हो रही है।</p>"

    # मुख्य तथ्य (key facts)
    key_facts = lead.get("key_facts", [])
    if key_facts:
        kf = "\n          ".join(f"<li>{esc(f)}</li>" for f in key_facts)
        key_facts_html = (
            '<section class="feed">\n'
            '        <div class="section-head"><h2>मुख्य तथ्य</h2></div>\n'
            f'        <ul class="facts">\n          {kf}\n        </ul>\n'
            '      </section>'
        )
    else:
        key_facts_html = ""

    # जवाबदेही के सवाल (accountability questions) — the fourth-pillar critique: fact-grounded questions
    # the coverage isn't asking. Labelled as ANALYSIS (disclaimer note) so it's never read as straight
    # reporting; shown for every political lead (hidden only if the AI returned nothing).
    aq = lead.get("accountability_questions") or []
    if isinstance(aq, str):
        aq = [aq]
    aq = [q for q in aq if isinstance(q, str) and q.strip()]
    if aq:
        aq_items = "\n          ".join(f"<li>{esc(q)}</li>" for q in aq)
        police_html = (
            '<section class="accountability fade-in">\n'
            '        <h2>जवाबदेही के सवाल</h2>\n'
            '        <p style="opacity:.7;font-size:.85em;margin:.1em 0 .7em">'
            'उपलब्ध तथ्यों पर आधारित विश्लेषणात्मक सवाल।</p>\n'
            f'        <ul class="facts">\n          {aq_items}\n        </ul>\n'
            '      </section>'
        )
    else:
        police_html = ""

    # आगे क्या (what next)
    what_next = (lead.get("what_next") or "").strip()
    what_next_html = (
        '<section class="feed">\n'
        '        <div class="section-head"><h2>आगे क्या</h2></div>\n'
        f'        <p class="whatnext">{esc(what_next)}</p>\n'
        '      </section>'
    ) if what_next else ""

    # Sources — Hindi title, then what that report said, then "publisher · time". Same card shape as
    # the यह भी ब्रेकिंग grid below (.card-text .desc is already styled, 3-line clamp); the description
    # is omitted when the AI gave none, so a summary-less source never renders an empty <p>.
    # Links open in the SAME tab.
    sources = lead.get("sources", [])
    if sources:
        source_items = "\n".join(_source_card(s) for s in sources)
    else:
        source_items = '<div class="empty-note">स्रोत जुटाए जा रहे हैं।</div>'

    # Developments — a past→present chain (oldest at top, newest at bottom). Each entry carries a
    # real timestamp (<time>), a 2-3 sentence account (<p>), and, when known, the reporting outlet.
    developments = lead.get("developments", [])
    if developments:
        # Newest first (descending) — the live/developing dot pulses on the FIRST (top) item. --i gives
        # each item a tiny stagger for the scroll-triggered reveal (see the observer <script> + CSS).
        timeline_html = "\n".join(
            f'<li class="tl-item" style="--i:{i}">'
            + (f'<time>{esc(d.get("label"))}</time>' if d.get("label") else "")
            + f'<p>{esc(d.get("text"))}</p>'
            + (f'<span class="tl-src">{esc(d.get("source_hi"))}</span>' if d.get("source_hi") else "")
            + '</li>'
            for i, d in enumerate(reversed(developments))
        )
    else:
        timeline_html = '<li class="tl-item"><p>अपडेट हो रहा है।</p></li>'
    # The timeline is always the lead story's own chronology ("घटनाक्रम"). Heading/note come from
    # build() via state.
    tl_heading = (state.get("timeline_heading") or "घटनाक्रम").strip()
    tl_note = (state.get("timeline_note") or "नवीनतम अपडेट सबसे ऊपर।").strip()
    update_count = f"{len(developments)} घटनाक्रम" if developments else "अपडेट हो रहा है"

    # Secondary "अन्य ताज़ा खबरें" — Hindi, links in the same tab.
    if other_stories:
        cards = "\n".join(
            f'<div class="card-text fade-in">'
            f'<a href="{esc(o["url"])}" rel="nofollow">'
            f'<h3>{esc(o.get("headline") or hindi_source(o.get("source", "")) or "ताज़ा रिपोर्ट")}</h3>'
            + (f'<p class="desc">{esc(o["summary"])}</p>' if o.get("summary") else "")
            + f'<div class="info">{_src_meta(hindi_source(o.get("source", "")), "")}</div>'
            f'</a></div>'
            for o in other_stories
        )
        other_section = (
            '<section class="feed">\n'
            '        <div class="section-head"><h2>यह भी ब्रेकिंग</h2></div>\n'
            f'        <div class="grid-text">\n{cards}\n        </div>\n'
            '      </section>'
        )
    else:
        other_section = ""

    # JSON-LD: publisher (NewsMediaOrganization) + this live coverage (LiveBlogPosting), hi-IN.
    news_org = {
        "@type": "NewsMediaOrganization",
        "name": "जयपुर न्यूज़ | Jaipur News",
        "url": NEWS_SITE + "/",
        "inLanguage": "hi-IN",
        "logo": {"@type": "ImageObject", "url": NEWS_SITE + "/icon-512.png",
                 "width": 512, "height": 512},
        "image": NEWS_SITE + "/og-image.png",
        "description": "जयपुर, राजस्थान, भारत और दुनिया की ताज़ा खबरें हिंदी में | Jaipur News",
    }
    liveblog = {
        "@type": "LiveBlogPosting",
        "headline": headline,
        "url": PAGE_URL,
        "inLanguage": "hi-IN",
        "datePublished": now.isoformat(),
        "dateModified": now.isoformat(),
        "coverageStartTime": now.isoformat(),
        "about": {"@type": "Place", "name": "जयपुर, राजस्थान, भारत"},
        "publisher": {"@type": "NewsMediaOrganization",
                      "name": "जयपुर न्यूज़ | Jaipur News", "url": NEWS_SITE + "/"},
        "liveBlogUpdate": [
            {"@type": "BlogPosting", "headline": d.get("text", "")[:110],
             "datePublished": now.isoformat(), "articleBody": d.get("text", "")}
            for d in developments[:20]
        ],
    }
    ld = {"@context": "https://schema.org", "@graph": [news_org, liveblog]}
    ld_json = json.dumps(ld, ensure_ascii=False, indent=2)

    replacements = {
        "{{TITLE}}": esc(title),
        "{{HEADLINE}}": headline_html,
        "{{ANALYSIS}}": analysis_html,
        "{{KEY_FACTS}}": key_facts_html,
        "{{POLICE}}": police_html,
        "{{WHAT_NEXT}}": what_next_html,
        "{{SOURCES}}": source_items,
        "{{TIMELINE}}": timeline_html,
        "{{TIMELINE_HEADING}}": esc(tl_heading),
        "{{TIMELINE_NOTE}}": esc(tl_note),
        "{{OTHER_STORIES}}": other_section,
        "{{UPDATED_IST}}": esc(updated_ist),
        "{{CHECKED_IST}}": (f'<span class="checked">अंतिम जाँच {esc(checked_ist)}</span>'
                            if show_checked else ""),
        "{{UPDATE_COUNT}}": esc(update_count),
        "{{LDJSON}}": ld_json,
    }
    page = PAGE_TEMPLATE
    for token, value in replacements.items():
        page = page.replace(token, value)

    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    # Kept alongside the page-level contract below: this one sees the body fragment directly, while
    # the contract's BODY_SHAPE rule has to re-extract it from the assembled HTML. If the two ever
    # disagree, the extraction is what is broken.
    _assert_valid_body(analysis_html)
    # Pre-write gate: check the WHOLE assembled page, not just the body, and check it before anything
    # touches the disk — so a page that violates the contract is never written, and therefore never
    # committed by the workflow nor frozen into a dated snapshot. WARNs are printed for the Actions
    # log; a FAIL raises and the last good page stays live. check_page.py re-runs the identical rules
    # on the file afterwards, which is what catches a drift between this call site and CI.
    for finding in _contract().assert_page_contract(page):
        print(f"  ⚠ [{finding.rule}] {finding.message}")
    OUT_HTML.write_text(page)
    render_rss(state, now)
    render_news_sitemap(state, now)


def _xml_esc(text: str) -> str:
    return html.escape(text or "", quote=True)


def _rss_item(title: str, desc: str, guid: str, pub: datetime) -> str:
    return (
        "    <item>\n"
        f"      <title>{_xml_esc(title)}</title>\n"
        f"      <link>{PAGE_URL}</link>\n"
        f'      <guid isPermaLink="false">{_xml_esc(guid)}</guid>\n'
        f"      <pubDate>{format_datetime(pub)}</pubDate>\n"
        f"      <description>{_xml_esc(desc)}</description>\n"
        "    </item>"
    )


def render_rss(state: dict, now: datetime) -> None:
    """Emit breaking/rss.xml (Hindi): the lead plus one item per development."""
    lead = state.get("lead") or {}
    lead_id = lead.get("id", "bn")
    items = []
    if lead.get("headline"):
        analysis = re.sub(r"\s+", " ", (lead.get("analysis") or "").replace("\\", " ")).strip()
        items.append(_rss_item(lead["headline"], analysis or lead["headline"],
                               f"{lead_id}-lead", now))
        for i, d in enumerate(lead.get("developments", [])):
            text = d.get("text", "")
            if text:
                items.append(_rss_item(text, text, f"{lead_id}-dev-{i}", now))
    if not items:
        items.append(_rss_item(
            "जयपुर की ताज़ा खबरें अपडेट हो रही हैं",
            "विस्तृत हिंदी कवरेज तैयार हो रहा है। यह फ़ीड घटनाओं के विकसित होने पर अपडेट होता रहता है।",
            f"bn-idle-{to_ist(now).strftime('%Y%m%d')}", now))

    feed = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>जयपुर न्यूज़ &#8212; ब्रेकिंग</title>\n"
        f"    <link>{PAGE_URL}</link>\n"
        f'    <atom:link href="{PAGE_URL}/rss.xml" rel="self" type="application/rss+xml"/>\n'
        "    <description>जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें हिंदी में &#8212; दिन की "
        "प्रमुख खबर और लगातार अपडेट।</description>\n"
        "    <language>hi-IN</language>\n"
        f"    <lastBuildDate>{format_datetime(now)}</lastBuildDate>\n"
        "    <ttl>20</ttl>\n"
        + "\n".join(items) + "\n"
        "  </channel>\n"
        "</rss>\n"
    )
    RSS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RSS_PATH.write_text(feed)


def _url_block(loc: str, lastmod: str, changefreq: str, priority: str) -> str:
    return (
        "  <url>\n"
        f"    <loc>{loc}</loc>\n"
        f"    <lastmod>{lastmod}</lastmod>\n"
        f"    <changefreq>{changefreq}</changefreq>\n"
        f"    <priority>{priority}</priority>\n"
        "  </url>\n"
    )


def _news_block(loc: str, lastmod: str, changefreq: str, priority: str,
                title: str, published: str) -> str:
    """A <url> block carrying Google-News markup as well as the ordinary sitemap fields.

    Google News reads <news:news> only for URLs published in the last couple of days, so this is used
    for the live page alone — see render_news_sitemap() for why the dated archives stay plain."""
    return (
        "  <url>\n"
        f"    <loc>{loc}</loc>\n"
        f"    <lastmod>{lastmod}</lastmod>\n"
        f"    <changefreq>{changefreq}</changefreq>\n"
        f"    <priority>{priority}</priority>\n"
        "    <news:news>\n"
        "      <news:publication>\n"
        f"        <news:name>{_xml_esc(NEWS_PUBLICATION_NAME)}</news:name>\n"
        "        <news:language>hi</news:language>\n"
        "      </news:publication>\n"
        f"      <news:publication_date>{published}</news:publication_date>\n"
        f"      <news:title>{_xml_esc(title)}</news:title>\n"
        "    </news:news>\n"
        "  </url>\n"
    )


def render_news_sitemap(state: dict, now: datetime) -> None:
    """Emit breaking/sitemap.xml: the live page plus every dated archive snapshot.

    The live ``/breaking`` page leads with a fresh lastmod; each ``breaking/YYYY/MM/DD/index.html``
    archive is listed after it (newest first) as a static, self-canonical page so search engines can
    index each day on its own. The date glob never matches ``breaking/index.html`` or ``data/``.

    The live entry carries <news:news> (headline + publication date), which is what makes this a
    Google NEWS sitemap rather than a plain one — without it Google News has no title or publication
    date to read for a page whose whole purpose is breaking news.

    Only the live page gets news markup. The dated snapshots deliberately do not, for two reasons:
    snapshot.py copies breaking/index.html verbatim, so TODAY's snapshot is a byte-for-byte duplicate
    of /breaking and marking both would file two news entries for one story; and a snapshot's own
    headline is not stored anywhere, so its <news:title> could only be a generic "brand — dd/mm/yyyy",
    which is worse than no news entry. Archives are yearly/0.5 — indexable pages, not news."""
    lastmod = to_ist(now).strftime("%Y-%m-%dT%H:%M:%S+05:30")
    # Guarded exactly as render_rss does: an idle/holding page has no lead, and the brand line is a
    # truthful title for it. publication_date is when the STORY last changed, not when this ran.
    headline = ((state.get("lead") or {}).get("headline") or "").strip() or BRAND_SUFFIX
    published = _iso_or(state.get("last_updated"), now).astimezone(IST).strftime(
        "%Y-%m-%dT%H:%M:%S+05:30")
    blocks = [_news_block(PAGE_URL, lastmod, "hourly", "0.9", headline, published)]

    dated = NEWS_SITEMAP_PATH.parent.glob(
        "[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/index.html")
    for idx in sorted(dated, key=lambda p: p.parent.parts[-3:], reverse=True):
        yyyy, mm, dd = idx.parent.parts[-3:]
        blocks.append(_url_block(
            f"{PAGE_URL}/{yyyy}/{mm}/{dd}", f"{yyyy}-{mm}-{dd}T12:00:00+05:30", "yearly", "0.5"))

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"\n'
        '        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">\n'
        + "".join(blocks)
        + "</urlset>\n"
    )
    NEWS_SITEMAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    NEWS_SITEMAP_PATH.write_text(xml)


def cleanup_old_dir() -> None:
    """Delete the retired /breaking-news folder. Idempotent — the workflow stages the
    removal with `git add -A`, so the first post-merge run drops it from the repo."""
    if OLD_DIR.exists():
        shutil.rmtree(OLD_DIR, ignore_errors=True)


PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="hi">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="robots" content="index, follow">
    <meta name="theme-color" content="#b71c1c">
    <!-- Page is regenerated on the server every ~20 min; refresh to pull the latest. -->
    <meta http-equiv="refresh" content="180">

    <title>{{TITLE}}</title>
    <meta name="description" content="जयपुर, राजस्थान की ताज़ा ब्रेकिंग खबरें हिंदी में। दिन की प्रमुख खबर और लगातार लाइव अपडेट।">
    <meta name="keywords" content="जयपुर न्यूज़, ब्रेकिंग न्यूज़, जयपुर ब्रेकिंग न्यूज़, राजस्थान न्यूज़, जयपुर आज, हिंदी न्यूज़">
    <meta name="news_keywords" content="जयपुर, जयपुर न्यूज़, राजस्थान, ब्रेकिंग न्यूज़, जयपुर ब्रेकिंग न्यूज़, हिंदी न्यूज़">
    <meta name="author" content="जयपुर न्यूज़">

    <link rel="canonical" href="https://www.manzill.com/breaking">
    <link rel="icon" href="/breaking/favicon.svg" type="image/svg+xml">
    <link rel="apple-touch-icon" href="/breaking/favicon.svg">
    <link rel="alternate" type="application/rss+xml" title="जयपुर न्यूज़ — ब्रेकिंग" href="/breaking/rss.xml">

    <meta property="og:type" content="website">
    <meta property="og:site_name" content="जयपुर न्यूज़">
    <meta property="og:locale" content="hi_IN">
    <meta property="og:title" content="{{TITLE}}">
    <meta property="og:description" content="जयपुर की ताज़ा ब्रेकिंग खबरें हिंदी में — दिन की प्रमुख खबर और लाइव अपडेट।">
    <meta property="og:url" content="https://www.manzill.com/breaking">
    <meta property="og:image" content="https://news.manzill.com/og-image.png">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{{TITLE}}">
    <meta name="twitter:description" content="जयपुर की ताज़ा ब्रेकिंग खबरें हिंदी में — लाइव अपडेट।">
    <meta name="twitter:image" content="https://news.manzill.com/og-image.png">

    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+Devanagari:wght@400;600;700;800;900&display=swap">

    <style>
:root {
  --brand: #b71c1c;
  --brand-dark: #7f0000;
  /* Lighter tint of --brand, for the SETTLED timeline steps. The newest step keeps the full --brand
     plus its glow, so the chain now reads as one red family fading back in time instead of a red
     head on an amber tail. Only .tl-item::before uses this; --accent stays amber everywhere else. */
  --brand-soft: #e57373;
  --accent: #f5b400;
  --bg: #fafafa;
  --surface: #ffffff;
  --text: #1a1a1a;
  --muted: #6b6b6b;
  --border: #e5e5e5;
  --shadow: 0 1px 3px rgba(0,0,0,.06), 0 4px 12px rgba(0,0,0,.04);
  --radius: 12px;
  --maxw: 1100px;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f0f10;
    --surface: #18181b;
    --text: #f1f1f1;
    --muted: #a1a1aa;
    --border: #2a2a2e;
    --shadow: 0 1px 3px rgba(0,0,0,.4), 0 4px 12px rgba(0,0,0,.3);
  }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  font-family: 'Noto Sans Devanagari', system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
a { color: inherit; text-decoration: none; }
img { display: block; max-width: 100%; height: auto; }

header.site {
  background: var(--brand);
  color: #fff;
  border-bottom: 3px solid var(--accent);
  box-shadow: var(--shadow);
}
.bar {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: 12px 16px;
  display: flex;
  align-items: center;
  gap: 12px;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 800;
  font-size: 1.4rem;
}
.brand .logo {
  width: 34px; height: 34px;
  background: #fff;
  color: var(--brand);
  border-radius: 8px;
  display: grid;
  place-items: center;
  font-weight: 900;
  font-size: 1.15rem;
}
.date-strip {
  margin-left: auto;
  font-size: .82rem;
  opacity: .92;
  display: flex;
  gap: 10px;
  align-items: center;
}
.date-strip .archive-link {
  background: rgba(255,255,255,.15);
  border: 1px solid rgba(255,255,255,.28);
  color: #fff;
  padding: 6px 12px;
  border-radius: 999px;
}
.date-strip .archive-link:hover { background: rgba(255,255,255,.25); }
.refresh-btn {
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--brand);
  padding: 3px 10px;
  border-radius: 999px;
  font-size: .76rem;
  cursor: pointer;
  font-family: inherit;
}
.refresh-btn:hover { background: rgba(183,28,28,.08); border-color: var(--brand); }
.refresh-btn[aria-busy="true"] { opacity: .6; pointer-events: none; }
#status { align-items: center; }

.hero { margin: 8px 0 4px; }
.hero h1 { font-size: 1.5rem; margin: 0; font-weight: 800; }

main {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: 20px 16px 60px;
}

section.feed { margin-bottom: 36px; }
.section-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin: 8px 0 14px;
}
.section-head h2 {
  font-size: 1.25rem;
  margin: 0;
  padding-left: 12px;
  border-left: 4px solid var(--brand);
  font-weight: 800;
}
.section-head .count {
  color: var(--muted);
  font-size: .82rem;
}

.tabs {
  display: flex;
  gap: 6px;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: thin;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 6px;
  margin: 4px 0 22px;
  position: sticky;
  top: 8px;
  z-index: 10;
  box-shadow: var(--shadow);
}
.tabs::-webkit-scrollbar { height: 4px; }
.tab {
  flex: 0 0 auto;
  background: transparent;
  border: 0;
  color: var(--text);
  text-decoration: none;
  padding: 8px 14px;
  border-radius: 999px;
  font-family: inherit;
  font-size: .92rem;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background .15s ease, color .15s ease;
}
.tab:hover { background: rgba(183,28,28,.08); }
.tab[aria-selected="true"] {
  background: var(--brand);
  color: #fff;
}
.tab .badge {
  background: rgba(0,0,0,.08);
  font-size: .72rem;
  padding: 1px 7px;
  border-radius: 999px;
  font-weight: 700;
}
.tab[aria-selected="true"] .badge { background: rgba(255,255,255,.22); }
.tab--cta { color: var(--brand); font-weight: 700; }
.tab--cta:hover { background: rgba(183,28,28,.12); }
.tab-ext { font-size: .78em; opacity: .85; }
@media (prefers-color-scheme: dark) {
  .tab:hover { background: rgba(255,255,255,.06); }
  .tab .badge { background: rgba(255,255,255,.10); }
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 18px;
}
.grid-text {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 12px;
}
.card-text {
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 4px solid var(--brand);
  border-radius: 10px;
  padding: 14px 16px;
  box-shadow: var(--shadow);
  transition: transform .15s ease, box-shadow .15s ease;
}
.card-text:hover { transform: translateY(-1px); box-shadow: 0 6px 18px rgba(0,0,0,.10); }
.card-text a { display: block; }
.card-text h3 {
  font-size: 1rem;
  margin: 0 0 6px;
  line-height: 1.45;
  font-weight: 700;
}
.card-text .desc {
  font-size: .88rem;
  color: var(--muted);
  margin: 0 0 8px;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.card-text .info {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: .76rem;
  color: var(--muted);
  flex-wrap: wrap;
}
.card-text .info .src { font-weight: 700; color: var(--brand); }
.card-text .info .dot { width: 3px; height: 3px; background: currentColor; border-radius: 50%; opacity: .5; }

.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  transition: transform .15s ease, box-shadow .15s ease;
}
.card:hover { transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0,0,0,.10); }
.card .thumb {
  aspect-ratio: 16/9;
  background: linear-gradient(135deg, #2a2a2a, #555);
  overflow: hidden;
}
.card .thumb img {
  width: 100%; height: 100%;
  object-fit: cover;
}
.card .body {
  padding: 14px 16px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex: 1;
}
.card h3 {
  font-size: 1.04rem;
  margin: 0;
  line-height: 1.4;
  font-weight: 700;
}
.card .desc {
  font-size: .9rem;
  color: var(--muted);
  margin: 0;
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.card .info {
  margin-top: auto;
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: .78rem;
  color: var(--muted);
  flex-wrap: wrap;
}
.card .info .src { font-weight: 700; color: var(--brand); }
.card .info .dot { width: 3px; height: 3px; background: currentColor; border-radius: 50%; opacity: .5; }

.skeleton .card {
  background: var(--surface);
  pointer-events: none;
}
.skeleton .thumb {
  background: linear-gradient(90deg, var(--border) 25%, rgba(0,0,0,.04) 50%, var(--border) 75%);
  background-size: 200% 100%;
  animation: shimmer 1.2s infinite;
}
.skeleton .body > * {
  background: var(--border);
  border-radius: 4px;
  height: 12px;
  animation: shimmer 1.2s infinite;
  background-size: 200% 100%;
}
.skeleton .body h3 { height: 18px; width: 90%; }
.skeleton .body .desc { height: 12px; width: 75%; }
@keyframes shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

.empty-note {
  padding: 16px;
  background: var(--surface);
  border: 1px dashed var(--border);
  border-radius: var(--radius);
  color: var(--muted);
  font-size: .9rem;
  grid-column: 1/-1;
}

.editorial-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 4px solid var(--accent);
  border-radius: var(--radius);
  padding: 18px 20px;
  margin-bottom: 18px;
  box-shadow: var(--shadow);
}
.editorial-card h2 {
  margin: 0 0 10px;
  font-size: 1.1rem;
  font-weight: 800;
  color: var(--brand);
}
.editorial-card p {
  margin: 0 0 12px;
  font-size: .95rem;
  line-height: 1.7;
}
.editorial-card .byline {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  font-size: .85rem;
  color: var(--muted);
}
.editorial-card .byline strong { color: var(--text); }

.error-box {
  padding: 24px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  text-align: center;
  color: var(--muted);
}
.error-box button {
  margin-top: 12px;
  background: var(--brand);
  color: #fff;
  border: 0;
  padding: 8px 18px;
  border-radius: 999px;
  cursor: pointer;
  font-family: inherit;
}

.fade-in { animation: fade .35s ease-out both; }
@keyframes fade {
  from { opacity: 0; transform: translateY(6px); }
  to   { opacity: 1; transform: translateY(0); }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation: none !important; transition: none !important; }
  /* animations are off here, so make sure the reveal-animated timeline stays visible */
  .tl-item { opacity: 1 !important; transform: none !important; }
}

/* --- breaking page additions: live badge, editorial byline, timeline, footer --- */
@keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .3; } }
.date-strip .live-pill {
  display: inline-flex; align-items: center; gap: 6px;
  background: rgba(255,255,255,.16); border: 1px solid rgba(255,255,255,.30);
  padding: 5px 11px; border-radius: 999px; font-weight: 800;
  letter-spacing: .05em; font-size: .72rem;
}
.date-strip .live-pill .dot {
  width: 7px; height: 7px; border-radius: 50%; background: var(--accent);
  animation: pulse 1.4s infinite;
}
/* Meta strip under the red header: अंतिम अपडेट · रिफ्रेश · brand link, above the headline. */
.livebar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 6px 0 8px; }
.livebar .brand-link { margin-left: auto; color: var(--brand); font-weight: 800; font-size: .9rem; }
.updated { font-size: .82rem; color: var(--muted); }
/* "अंतिम जाँच" — shown only when the bot checked more recently than the story last changed, so a
   quiet news hour reads as "checked, nothing new" instead of a frozen page. Secondary to अंतिम अपडेट. */
.checked { font-size: .74rem; color: var(--muted); opacity: .75; }
.checked::before { content: "·"; margin-right: 6px; opacity: .6; }
.editorial-card.fade-in { margin-bottom: 26px; }
ul.timeline { list-style: none; margin: 0; padding: 0; max-width: 760px; }
.tl-item {
  position: relative; padding: 0 0 18px 22px; border-left: 2px solid var(--border);
  /* scroll-triggered reveal: hidden until the item enters the viewport, then a fade-in-up (the
     observer <script> adds .in). --i gives a tiny per-item stagger. */
  opacity: 0; transform: translateY(10px);
  transition: opacity .5s ease, transform .5s ease; transition-delay: calc(var(--i, 0) * 0.05s);
}
.tl-item.in { opacity: 1; transform: none; }
.tl-item:last-child { padding-bottom: 0; }
.tl-item::before {
  content: ""; position: absolute; left: -7px; top: 3px;
  width: 12px; height: 12px; border-radius: 50%;
  background: var(--brand-soft); border: 2px solid var(--surface);
}
/* newest development (TOP of the chain, since the list is newest-first) = the "live/developing"
   step — glowing pulse */
.tl-item:first-child::before {
  background: var(--brand); animation: tl-glow 1.3s ease-in-out infinite;
}
@keyframes tl-glow {
  0%, 100% { box-shadow: 0 0 0 0 rgba(183,28,28,.55), 0 0 4px var(--brand); }
  50%      { box-shadow: 0 0 0 5px rgba(183,28,28,0), 0 0 16px var(--brand); }
}
.tl-item time { display: block; font-size: .74rem; font-weight: 800; color: var(--brand); letter-spacing: .03em; }
/* multi-sentence, sourced developments — give them room to read as short paragraphs */
.tl-item p { margin: 4px 0 0; line-height: 1.7; }
.tl-item .tl-src {
  display: inline-block; margin-top: 5px; font-size: .72rem; font-weight: 700;
  color: var(--muted); letter-spacing: .02em;
}
.tl-item .tl-src::before { content: "— "; opacity: .7; }
.note { font-size: .8rem; color: var(--muted); margin-top: 14px; }
footer { max-width: var(--maxw); margin: 0 auto; padding: 0 16px 48px; font-size: .82rem; color: var(--muted); }
footer a { color: var(--brand); font-weight: 600; }
@media (max-width: 560px) {
  .date-strip > span:not(.live-pill) { display: none; }
}

/* Red LIVE breaking banner — this is the page header (full-width, scrolls with the page) */
.breaking-banner {
  background: linear-gradient(90deg, #e0112b, #b71c1c);
  color: #fff; box-shadow: var(--shadow);
  border-bottom: 3px solid var(--accent);
}
.breaking-banner .bn-inner {
  max-width: var(--maxw); margin: 0 auto; padding: 12px 16px;
  display: flex; align-items: center; gap: 10px 12px; flex-wrap: wrap;
  font-weight: 800; letter-spacing: .03em;
}
.breaking-banner .live-chip {
  display: inline-flex; align-items: center; gap: 7px;
  background: #fff; color: #b71c1c; padding: 4px 10px; border-radius: 5px;
  font-size: .72rem; font-weight: 900; text-transform: uppercase;
  animation: blink 1s steps(1) infinite; flex: 0 0 auto;
}
.breaking-banner .live-chip .ping {
  width: 8px; height: 8px; border-radius: 50%; background: #b71c1c;
  animation: pulse 1.2s infinite;
}
.breaking-banner .bn-label {
  font-size: .98rem; text-transform: uppercase; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap;
}
@keyframes blink { 50% { opacity: .4; } }

/* Key facts list */
ul.facts { margin: 0; padding-left: 20px; max-width: 760px; }
ul.facts li { margin: 0 0 8px; line-height: 1.6; }

/* Police accountability — accent-bordered card, only shown when sourced */
.accountability {
  background: var(--surface); border: 1px solid var(--border);
  border-left: 5px solid var(--brand); border-radius: var(--radius);
  padding: 16px 20px; margin-bottom: 32px; box-shadow: var(--shadow);
}
.accountability h2 { margin: 0 0 8px; font-size: 1.1rem; font-weight: 800; color: var(--brand); }
.accountability p { margin: 0 0 10px; line-height: 1.7; }
.accountability p:last-child { margin-bottom: 0; }
.whatnext { max-width: 760px; line-height: 1.7; }
</style>

    <script type="application/ld+json">
{{LDJSON}}
    </script>
</head>
<body>
    <header class="breaking-banner">
      <div class="bn-inner">
        <span class="live-chip"><span class="ping"></span>लाइव</span>
        <span class="bn-label">लाइव ब्रेकिंग न्यूज़</span>
      </div>
    </header>

    <main>
      <div class="livebar">
        <span class="updated">अंतिम अपडेट {{UPDATED_IST}}</span>
        {{CHECKED_IST}}
        <button class="refresh-btn" type="button" onclick="location.reload()" aria-label="रिफ्रेश">&#8635; रिफ्रेश</button>
        <a class="brand-link" href="https://news.manzill.com">जयपुर न्यूज़</a>
      </div>

      <section class="hero">
        <h1>{{HEADLINE}}</h1>
      </section>

      <div class="editorial-card fade-in">
        <h2>पूरी खबर</h2>
        {{ANALYSIS}}
        <div class="byline">सार्वजनिक जयपुर न्यूज़ फ़ीड से संकलित &middot; समय भारतीय मानक समयानुसार।</div>
      </div>

      <section class="feed">
        <div class="section-head">
          <h2>{{TIMELINE_HEADING}}</h2>
          <span class="count">{{UPDATE_COUNT}}</span>
        </div>
        <ul class="timeline">
          {{TIMELINE}}
        </ul>
        <p class="note">{{TIMELINE_NOTE}} खबर के विकसित होते ही यह पेज अपने-आप रिफ्रेश होता रहता है।</p>
      </section>

      {{KEY_FACTS}}

      {{POLICE}}

      {{WHAT_NEXT}}

      <section class="feed">
        <div class="section-head">
          <h2>स्रोत</h2>
        </div>
        <div class="grid-text">
          {{SOURCES}}
        </div>
      </section>

      {{OTHER_STORIES}}
    </main>

    <footer>
      <p>जयपुर की ब्रेकिंग खबरें सार्वजनिक न्यूज़ फ़ीड से संकलित। रिपोर्टें प्रारंभिक हो सकती हैं &mdash; महत्वपूर्ण जानकारी की पुष्टि आधिकारिक स्रोतों से करें।</p>
      <p><a href="/breaking/rss.xml">आरएसएस फ़ीड</a> &middot; <a href="https://news.manzill.com">जयपुर न्यूज़ हिंदी में</a></p>
      <p>&copy; 2026 जयपुर न्यूज़</p>
    </footer>
    <script>
      // Scroll-triggered timeline reveal: each .tl-item animates in as it enters the viewport.
      // Graceful fallback (no IntersectionObserver, or reduced motion) → reveal everything at once.
      (function () {
        var items = document.querySelectorAll('.tl-item');
        var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!('IntersectionObserver' in window) || reduce) {
          for (var i = 0; i < items.length; i++) items[i].classList.add('in');
          return;
        }
        var io = new IntersectionObserver(function (entries) {
          entries.forEach(function (e) {
            if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); }
          });
        }, { threshold: 0.15, rootMargin: '0px 0px -8% 0px' });
        items.forEach(function (el) { io.observe(el); });
      })();
    </script>
</body>
</html>
"""

if __name__ == "__main__":
    build()
