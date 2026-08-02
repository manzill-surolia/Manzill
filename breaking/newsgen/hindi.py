#!/usr/bin/env python3
"""Devanagari output: outlet names, dates, and the to_hindi() sanitizer that keeps the page Hindi-only.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import re
from datetime import datetime

from .util import (
    to_ist,
)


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
