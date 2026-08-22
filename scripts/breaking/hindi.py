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
    "ommcom news": "ओमकॉम न्यूज़",
    "lallantop": "द लल्लनटॉप",
    "the lallantop": "द लल्लनटॉप",
    "livelaw": "लाइव लॉ",
    "live law": "लाइव लॉ",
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
    "livelaw.in": "लाइव लॉ",
    "indianexpress.com": "इंडियन एक्सप्रेस",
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


# --------------------------------------------------------------------------- #
# Cross-script folding
# --------------------------------------------------------------------------- #
# Devanagari -> Latin, one syllable at a time. This is deliberately NOT a
# faithful transliteration — nothing here is ever shown to a reader. It exists
# so that a Hindi token and its English twin land on the same string, which is
# what tells the rollover check that "करणी सेना" and "Karni Sena" are one story.
_DEV_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "k", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh",
    "फ़": "f", "य़": "y",
}

_DEV_VOWELS = {
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o",
}

# Dependent signs. The nukta maps to "" so a decomposed ज़ (ज + ़) folds like the
# precomposed form instead of picking up an inherent vowel between the two.
_DEV_SIGNS = {
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
    "ं": "n", "ँ": "n", "ः": "h", "़": "",
}

_VIRAMA = "्"

# Latin for the acronyms that are written out in Devanagari in Hindi copy. Folding
# यूजीसी through the transliterator gives "yujisi", which no rule can bring back
# to "ugc" — the map already in this file is the only thing that can.
_ACRONYM_LATIN = {value: key.lower() for key, value in ACRONYMS.items()}

_NON_ALPHA_RE = re.compile(r"[^a-z]")
_SOFT_C_RE = re.compile(r"c(?=[eiy])")
_REPEAT_RE = re.compile(r"(.)\1+")


def _transliterate(word: str) -> str:
    """Devanagari to a rough Latin reading, inherent vowels included."""
    chars = list(word)
    out: list[str] = []
    for index, char in enumerate(chars):
        if char in _DEV_CONSONANTS:
            out.append(_DEV_CONSONANTS[char])
            following = chars[index + 1] if index + 1 < len(chars) else ""
            # The inherent 'a' is only there when no sign takes its place.
            if following != _VIRAMA and following not in _DEV_SIGNS:
                out.append("a")
        elif char in _DEV_SIGNS:
            out.append(_DEV_SIGNS[char])
        elif char in _DEV_VOWELS:
            out.append(_DEV_VOWELS[char])
        elif char == _VIRAMA:
            continue
        else:
            out.append(char)
    return "".join(out)


def _skeleton(latin: str) -> str:
    """A spelling-insensitive consonant skeleton, applied to both scripts alike.

    Vowels and aspiration carry almost no identity and transliterate
    inconsistently ("Singh"/"सिंह", "Karni"/"करणी"), so they are dropped rather
    than reconciled. What survives is the consonant frame, which is stable.
    """
    text = _NON_ALPHA_RE.sub("", (latin or "").lower())
    text = text.replace("ph", "f")
    text = _SOFT_C_RE.sub("s", text)          # police -> polise, before c -> k
    text = (text.replace("c", "k").replace("q", "k").replace("x", "ks")
                .replace("w", "v").replace("z", "j"))
    text = re.sub(r"[aeiouh]", "", text)
    return _REPEAT_RE.sub(r"\1", text)


def fold_token(word: str) -> str:
    """Script-independent identity of one keyword, or "" when it has none.

    "करणी" and "karni" both fold to "krn"; "सेना" and "sena" to "sn". A token
    too short to leave a skeleton behind folds to "" and is simply not counted —
    a one-letter frame matches far too much to be evidence of anything.
    """
    word = (word or "").strip().lower()
    # A known acronym folds on either side of the script line ("यूजीसी"/"ugc")
    # and is exempt from the length floor, which it would otherwise fail.
    known = _ACRONYM_LATIN.get(word) or (word if word.upper() in ACRONYMS else "")
    if not known and len(word) < 4:
        # Below this a token is mostly frame-free ("मौत", "led") and folding it
        # invents matches between unrelated stories.
        return ""
    latin = known or _transliterate(word)
    skeleton = _skeleton(latin)
    return skeleton if len(skeleton) >= 2 else ""


def fold_words(words) -> set[str]:
    """The folded skeletons of a vocabulary, empties dropped."""
    return {folded for folded in (fold_token(w) for w in (words or [])) if folded}


def is_devanagari(text: str) -> bool:
    return bool(re.search(r"[ऀ-ॿ]", text or ""))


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
