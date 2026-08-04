"""Devanagari formatting: dates, clock times and outlet names.

The page is Hindi-only, so anything that reaches a visible slot goes through
here first. Formats match the style already published under breaking/2026/:

    2 अगस्त 2026, दोपहर 12:12 बजे      (full)
    1 अगस्त, रात 11:12 बजे             (no year — same year as the page)
"""

from __future__ import annotations

import re
from datetime import datetime

from . import config
from .util import to_ist

HINDI_MONTHS = ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
                "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर")

HINDI_WEEKDAYS = ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार",
                  "शुक्रवार", "शनिवार", "रविवार")

# Devanagari names for the outlets that actually surface in Jaipur feeds. An
# unknown outlet keeps its Latin name rather than being mangled by a
# character-level transliteration — a recognisable "Hindustan Times" beats a
# garbled approximation, and the contract check exempts .info .src for exactly
# this reason.
HINDI_SOURCE = {
    "ani": "एएनआई",
    "asian news international": "एएनआई",
    "pti": "पीटीआई",
    "press trust of india": "पीटीआई",
    "ians": "आईएएनएस",
    "the times of india": "टाइम्स ऑफ़ इंडिया",
    "times of india": "टाइम्स ऑफ़ इंडिया",
    "the indian express": "इंडियन एक्सप्रेस",
    "indian express": "इंडियन एक्सप्रेस",
    "hindustan times": "हिन्दुस्तान टाइम्स",
    "the hindu": "द हिन्दू",
    "ndtv": "एनडीटीवी",
    "ndtv india": "एनडीटीवी इंडिया",
    "news18": "न्यूज़18",
    "news18 rajasthan": "न्यूज़18 राजस्थान",
    "news18 hindi": "न्यूज़18 हिंदी",
    "dainik bhaskar": "दैनिक भास्कर",
    "bhaskar english": "भास्कर इंग्लिश",
    "divya bhaskar": "दिव्य भास्कर",
    "rajasthan patrika": "राजस्थान पत्रिका",
    "patrika": "पत्रिका",
    "amar ujala": "अमर उजाला",
    "dainik jagran": "दैनिक जागरण",
    "jagran": "जागरण",
    "navbharat times": "नवभारत टाइम्स",
    "aaj tak": "आज तक",
    "abp news": "एबीपी न्यूज़",
    "abp live": "एबीपी लाइव",
    "zee news": "ज़ी न्यूज़",
    "zee rajasthan": "ज़ी राजस्थान",
    "etv bharat": "ईटीवी भारत",
    "first india news": "फ़र्स्ट इंडिया न्यूज़",
    "first india": "फ़र्स्ट इंडिया",
    "the news mill": "द न्यूज़ मिल",
    "the print": "द प्रिंट",
    "theprint": "द प्रिंट",
    "the wire": "द वायर",
    "scroll.in": "स्क्रॉल",
    "livemint": "लाइवमिंट",
    "mint": "मिंट",
    "business standard": "बिज़नेस स्टैंडर्ड",
    "economic times": "इकोनॉमिक टाइम्स",
    "the economic times": "इकोनॉमिक टाइम्स",
    "deccan herald": "डेक्कन हेराल्ड",
    "outlook india": "आउटलुक इंडिया",
    "india today": "इंडिया टुडे",
    "jantaserishta.com": "जनता से रिश्ता",
    "lallantop": "द लल्लनटॉप",
    "the lallantop": "द लल्लनटॉप",
    # Bare domains: Google News sometimes reports the outlet as a hostname
    # rather than a display name, and those must not surface as Latin either.
    "firstindia.co.in": "फ़र्स्ट इंडिया",
    "zoomnews.in": "ज़ूम न्यूज़",
    "bhaskarenglish.in": "भास्कर इंग्लिश",
    "zeenews.india.com": "ज़ी न्यूज़",
    "patrika news": "पत्रिका",
    "patrika.com": "पत्रिका",
    "abplive.com": "एबीपी लाइव",
    "jagran.com": "जागरण",
    "amarujala.com": "अमर उजाला",
    "bhaskar.com": "दैनिक भास्कर",
    "ndtv.com": "एनडीटीवी",
}

# Devanagari for the acronyms and organisation short-forms that ride into
# otherwise-Hindi copy as Latin islands ("ACB", "RGHS", "SMS अस्पताल"). Only
# unambiguous ones for this beat — the drop gate removes anything left in Latin,
# so a missing entry costs a card, never a garbled name.
ACRONYMS = {
    "ACB": "एसीबी", "RGHS": "आरजीएचएस", "GCC": "जीसीसी", "JDA": "जेडीए",
    "JMC": "जेएमसी", "SMS": "एसएमएस", "RTI": "आरटीआई", "FIR": "एफआईआर",
    "FCRA": "एफसीआरए", "UGC": "यूजीसी", "DCP": "डीसीपी", "ACP": "एसीपी",
    "SHO": "एसएचओ", "IAS": "आईएएस", "IPS": "आईपीएस", "RAS": "आरएएस",
    "CBI": "सीबीआई", "ED": "ईडी", "BJP": "भाजपा", "CONGRESS": "कांग्रेस",
    "PWD": "पीडब्ल्यूडी", "NHAI": "एनएचएआई", "RTDC": "आरटीडीसी",
    "RSRTC": "आरएसआरटीसी", "JVVNL": "जेवीवीएनएल", "AIIMS": "एम्स",
}

_ACRONYM_RE = re.compile(r"\b[A-Za-z]{2,}\b")

# Compact (letters/digits only) index of the outlet map, so a hostname whose
# separators differ from the map key still resolves: "abplive" -> "abp live".
_COMPACT_SOURCE = {re.sub(r"[^a-z0-9]", "", key): value
                   for key, value in HINDI_SOURCE.items()}

# Latin fragments that routinely ride along in Google News titles and add
# nothing once the outlet name is shown separately.
_TITLE_NOISE = re.compile(
    r"\s*[-–—|]\s*(the\s+)?(times of india|indian express|hindustan times|ndtv|"
    r"news18|zee news|abp\s*(news|live)|aaj tak|india today|the hindu|"
    r"dainik bhaskar|patrika|amar ujala|jagran|first india\s*(news)?|etv bharat|"
    r"livemint|mint|business standard|economic times)\s*$",
    re.IGNORECASE,
)

_LATIN_RUN = re.compile(r"[A-Za-z][A-Za-z.&'’-]{1,}(?:\s+[A-Za-z][A-Za-z.&'’-]+)*")


def _normalise_outlet(name: str) -> str:
    """A hostname reduced towards its map key: scheme, www. and a trailing TLD
    stripped. Left alone when it already reads as a display name (has spaces)."""
    base = (name or "").strip().lower()
    base = re.sub(r"^https?://", "", base)
    base = re.sub(r"^www\.", "", base)
    if " " not in base:
        base = re.sub(r"\.(co\.in|com|in|org|net|news)$", "", base)
    return base.strip(" .")


def hindi_source(name: str | None) -> str:
    """Devanagari name for an outlet, falling back to the name as given."""
    name = (name or "").strip()
    if not name:
        return ""
    low = name.lower().strip(" .")
    if low in HINDI_SOURCE:
        return HINDI_SOURCE[low]
    base = _normalise_outlet(name)
    if base in HINDI_SOURCE:
        return HINDI_SOURCE[base]
    compact = re.sub(r"[^a-z0-9]", "", base)
    return _COMPACT_SOURCE.get(compact) or name


def enforce_hindi(text: str) -> str:
    """Devanagari-only rendering as far as a fixed dictionary can take it.

    Known outlet names and acronyms are converted; anything else Latin is left
    as-is for `is_hindi_only` to catch. This is the deterministic half of the
    Hindi guarantee — the render/validation layer drops whatever Latin survives.
    """
    text = to_hindi(text)
    return _ACRONYM_RE.sub(lambda m: ACRONYMS.get(m.group(0).upper(), m.group(0)),
                           text)


def is_hindi_only(text: str) -> bool:
    """True when no Latin letters remain — the keep/drop gate for visible text."""
    return not re.search(r"[A-Za-z]", text or "")


def clean_title(title: str, outlet: str | None = None) -> str:
    """Drop the trailing ' - Outlet Name' that Google News appends to titles."""
    title = (title or "").strip()
    title = _TITLE_NOISE.sub("", title)
    if outlet:
        for sep in (" - ", " – ", " — ", " | "):
            suffix = f"{sep}{outlet}"
            if title.lower().endswith(suffix.lower()):
                title = title[: -len(suffix)]
                break
    return title.strip(" -–—|")


def has_latin(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]", text or ""))


def to_hindi(text: str) -> str:
    """Best-effort Devanagari-only rendering of a visible string.

    Latin runs are replaced when a known outlet name matches; otherwise they are
    left alone. Silently deleting them would turn "SMS अस्पताल" into
    "अस्पताल" and lose the referent, which is worse than a stray Latin word.
    """
    text = (text or "").strip()
    if not text:
        return ""

    def sub(match: re.Match) -> str:
        run = match.group(0)
        return HINDI_SOURCE.get(run.lower().strip(" ."), run)

    return _LATIN_RUN.sub(sub, text)


# --------------------------------------------------------------------------- #
# Dates and clock times
# --------------------------------------------------------------------------- #
def _daypart(hour: int) -> str:
    if 4 <= hour < 12:
        return "सुबह"
    if 12 <= hour < 17:
        return "दोपहर"
    if 17 <= hour < 21:
        return "शाम"
    return "रात"


def hindi_clock(dt: datetime) -> str:
    """'दोपहर 12:12 बजे' — 12-hour clock, no leading zero, IST."""
    ist = to_ist(dt)
    hour12 = ist.hour % 12 or 12
    return f"{_daypart(ist.hour)} {hour12}:{ist.minute:02d} बजे"


def hindi_date(dt: datetime, *, year: bool = True) -> str:
    """'2 अगस्त 2026' (or '2 अगस्त' when year=False)."""
    ist = to_ist(dt)
    out = f"{ist.day} {HINDI_MONTHS[ist.month - 1]}"
    return f"{out} {ist.year}" if year else out


def hindi_datetime(dt: datetime, *, year: bool = True) -> str:
    """'2 अगस्त 2026, दोपहर 12:12 बजे'."""
    return f"{hindi_date(dt, year=year)}, {hindi_clock(dt)}"


def hindi_day_label(dt: datetime) -> str:
    """'रविवार, 2 अगस्त 2026' — used by the archive index."""
    ist = to_ist(dt)
    return f"{HINDI_WEEKDAYS[ist.weekday()]}, {hindi_date(ist)}"


def timeline_label(dt: datetime | None, *, reference: datetime | None = None) -> str:
    """Label for one timeline step.

    A real timestamp becomes a clock time; the year is dropped when it matches
    the reference (usually 'now'), matching how the published pages read. No
    timestamp at all yields '' and the caller substitutes a DATE_LABELS entry —
    the model is never allowed to invent a clock time it does not have.
    """
    if dt is None:
        return ""
    ref_year = to_ist(reference).year if reference else to_ist(dt).year
    return hindi_datetime(dt, year=to_ist(dt).year != ref_year)


def is_allowed_label(label: str) -> bool:
    """True for a closed-set label or a rendered clock time we could have made."""
    label = (label or "").strip()
    if not label:
        return True
    if label in config.DATE_LABELS:
        return True
    return bool(re.fullmatch(
        r"\d{1,2} (?:" + "|".join(HINDI_MONTHS) + r")(?: \d{4})?, "
        r"(?:सुबह|दोपहर|शाम|रात) \d{1,2}:\d{2} बजे", label))
