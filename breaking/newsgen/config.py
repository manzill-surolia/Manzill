#!/usr/bin/env python3
"""Every tunable constant, feed query and keyword list for /breaking, and nothing that acts.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # pragma: no cover - fallback if tzdata unavailable
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
# newsgen/config.py -> newsgen -> breaking -> repo root (one level deeper than the
# entry point this was split out of).
ROOT = Path(__file__).resolve().parent.parent.parent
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
RENDER_VERSION = "51"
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
# The grouping pass sees MORE than the lead pick: the true accountability story is often low-coverage
# and fragmented, so a fragment must not fall off the list before the model can group it back together.
# The Hindi local press is shown here too (group_input), so pass 1 can match a Hindi headline to its
# English twin cross-script.
GROUP_INPUT_MAX = 40
# The Jaipur LOCAL PRESS — outlet-name substrings (lowercased), NOT a topic keyword list. Used to put
# these outlets' source cards first and to break EXACT coverage ties toward locally-covered events; a
# Hindi-edition (Devanagari-titled) source counts as local too (see _is_local_hindi).
LOCAL_HINDI_OUTLETS = frozenset({
    "bhaskar", "patrika", "amar ujala", "amarujala", "news18 rajasthan", "rajasthan news18",
    "news18 hindi", "first india", "firstindia", "dainik navajyoti", "navajyoti", "zee rajasthan",
    "etv rajasthan", "rajasthan tak", "pinkcity", "sach bedhadak",
})
LOCAL_HINDI_BONUS = 2.0      # score TIE-BREAK only: <= SOURCE_WEIGHT, so it never overturns coverage
# enrich_lead never folds an article older than this. It had NO bound at all, which is how a 6-Jul ANI
# article was folded into a 2-Aug "breaking" lead and put "6 जुलाई दोपहर 12:30 बजे" on the live page.
# 14 was the first bound and is still three weeks of slack on a page whose whole claim is "right now";
# a same-event article three days old is background, and the archive (ARCHIVE_DAYS) is where a long
# arc belongs.
ENRICH_MAX_AGE_DAYS = 3
ARC_SPAN_DAYS = 7            # arc points older than the newest by more than this are dropped (outliers)
# --- Pacing the passes ------------------------------------------------------ #
# The run makes THREE Groq calls: pick the watchdog story, write it up, then fill in the critique,
# what-next, source titles and secondary cards. Groq's cap is tokens per MINUTE on a rolling window
# and every key here is on one org, so calls seconds apart share one 8000-token budget — only
# crossing the minute earns a fresh one. 65s of daylight between requests gives each pass a full
# window, which is why the write-up can afford GROQ_MAX_TOKENS 4500 and still leave room for the
# other two. Set GROQ_PASS_GAP_SECONDS=0 for local runs and tests.
GROQ_PASS_GAP_SECONDS = float(os.environ.get("GROQ_PASS_GAP_SECONDS", "65"))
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
# and exactly ONE gate applies to the lead race — the locality gate (is_jaipur). There is no topic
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
#
# BULLETIN FURNITURE (video / वीडियो / देखिए / खास): the local Hindi video desks title every clip the
# same way — "जयपुर …, देखिए खास रिपोर्ट" / "जयपुर: VIDEO: …". Those framing words are NOT the story, yet
# they were distinctive (only "रिपोर्ट" was already listed), so two unrelated First India News bulletins
# — a swimming meet and the student protest — "linked" on {देखिए, video} alone and were folded into one
# event, seeding the स्रोत cards with off-topic outlets. Struck out here so a bulletin is matched on its
# subject, not its desk's boilerplate.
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
video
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
वीडियो देखिए खास
""".split())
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
# The accountability categories the editor must classify its pick into. Asking for the CATEGORY as
# well as the index is what makes the beat enforceable in code rather than hopefully-obeyed prose:
# groq_editor rejects a pick whose category is "none" or unrecognised, so a model that drifts off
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
# A representative long Jaipur headline, used to price the classifier's worst case in check_tpm.py.
# Repeating a filler string instead underprices it — "x" * 60 tokenises to a fraction of what 60
# characters of real English does.
CLASSIFY_SAMPLE_HEADLINE = ("Power outage at Jaipur's Janana Hospital disrupts surgeries and blood "
                            "bank for three hours, officials order an inquiry")
# The Devanagari worst case: pass 1 now shows the local Hindi press too, and Devanagari tokenises about
# twice as expensively per character, so a Hindi headline is what check_tpm.py must price against.
CLASSIFY_SAMPLE_HEADLINE_HI = ("जयपुर के जनाना अस्पताल में तीन घंटे बिजली गुल रहने से सर्जरी और ब्लड बैंक "
                               "ठप, अधिकारियों ने जांच के आदेश दिए")
# Four fields, still far smaller than the write-up it accompanies — but NOT as small as it looks.
# gpt-oss-120b is a reasoner, so its thinking comes out of this same ceiling before a single character
# of answer is written. At 2500 the model returned VALID JSON that simply stopped after three fields
# (1495 chars, no truncation error) — the classic budget-pressure ending, and the third run in a row
# where the LAST field of a schema went missing. 4000 + reasoning_effort=low attacks both halves:
# less spent thinking, more left to answer. Still comfortably inside the cap — est. prompt ~1500 +
# 4000 = ~5500 against GROQ_TPM_LIMIT 8000, and check_tpm.py prices it on every PR.
GROQ_DETAIL_MAX_TOKENS = 4000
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
# How many of a story's NEWEST points a new cluster may be linked against. Unbounded, this was a
# runaway: a row matched if the cluster shared two distinctive terms with ANY ONE of its points, so
# every point a row gained widened the net that caught the next one. Row ddcee664da29 reached 20
# points spanning four unrelated events — an NSUI hunger strike, the Gurugram-Jaipur toll plaza, a
# peon-recruitment demand and a party's civic-poll strategy — and the lead inherited all of them, so
# the स्रोत cards under one headline pointed at four different stories. Bounding the surface to the
# most recent points means a row is matched on what the story IS NOW, not on everything it has ever
# drifted through, and a row can no longer grow its own catchment.
ARCHIVE_LINK_POINTS = 8
# Web-enrichment tuning. ENRICH_MAX caps how many related items are folded in per run; a fetched item
# is kept only when it is the SAME EVENT as the lead (see enrich_lead), by the same test merge_events
# uses. It used to be kept on sharing ENRICH_MIN_SHARED (2) of the lead's five longest tokens, which
# is how the 30 Jul page came to lead with two unrelated murders welded together: the NICU newborn
# lead's longest tokens were {allegedly, strangled, arrested, hospital, newborn}, and "Man strangled
# to death in Jaipur hotel over liquor bill dispute, two arrested" shares two of them. The generic
# filter alone would not have saved it — the ACCEPTANCE test has to be the same one that decides what
# is one story, or the two will keep drifting apart.
ENRICH_MAX = 16
BRAND_SUFFIX = "ब्रेकिंग जयपुर न्यूज़"
