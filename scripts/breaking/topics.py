"""The subject of a /breaking day, from a fixed list, for संबंधित खबरें.

Related stories are the days with the same subject. The editorial beats in
score.py (corruption, state excess, negligence, …) are not subjects: under
"negligence" a hospital death, a school canteen death and an overcrowded hostel
all looked related, and a reader following one of them wanted none of the
others.

Two sources, in this order:

* `data/topics.json` — a label per dated page, written by hand for every page
  published before this module existed. It is authoritative: to correct a
  page's topic, edit this file.
* `classify()` — keyword rules for everything else: each new day, and the live
  page. The rules are checked against the hand labels by the test suite, so a
  change that makes them disagree with the editor shows up there.

A story is labelled by what it is about, not by its form: a protest over the
NEET exam is `education`, a court granting bail in a bribery case is
`corruption`. That is why the rules run in priority order, subject first, and
`protest` — a form, not a subject — comes last.
"""

from __future__ import annotations

import json
from functools import lru_cache

from . import config
from .util import normalize

TOPICS_PATH = config.DATA / "topics.json"

# key -> the label shown beside the संबंधित खबरें heading.
TOPICS: dict[str, str] = {
    "corruption": "भ्रष्टाचार",
    "police": "पुलिस ज्यादती व हिरासत",
    "protest": "प्रदर्शन",
    "election": "चुनाव",
    "health": "स्वास्थ्य",
    "education": "शिक्षा व भर्ती",
    "court": "अदालत",
    "crime": "अपराध",
    "politics": "राजनीति",
    "civic": "नगर व जन सेवाएँ",
}

# (topic, terms), in priority order: the first topic with a matching term wins.
# Terms are matched as substrings of the normalised text, so a stem such as
# "रिश्वत" also matches "रिश्वतखोरी".
_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("corruption", ("रिश्वत", "घूस", "एसीबी", "भ्रष्टाचार", "घोटाल", "एंटी कोरप्शन",
                    "आय से अधिक", "कर अनियमितता", "लॉकर से")),
    ("police", ("हिरासत में मौत", "हिरासत मौत", "अवैध हिरासत", "पुलिस हिरासत में",
                "टॉर्चर", "एनकाउंटर", "छेड़छाड़", "बल प्रयोग", "बेगुनाह", "लॉकअप",
                "पुलिस की लापरवाही")),
    # Before education: abuse at a school is a crime story, not a school story.
    ("crime", ("हत्या", "फायरिंग", "गोलीबारी", "स्पा", "यौन उत्पीड़न", "दुष्कर्म",
               "गैंगस्टर")),
    ("education", ("छात्र", "स्कूल", "शिक्षक", "शिक्षा", "नीट", "एनईईटी", "एनटीए",
                   "परीक्षा", "भर्ती", "विश्वविद्यालय", "हॉस्टल", "मिड डे मील",
                   "एनएसयूआई", "कुलपति")),
    ("election", ("मतदान", "री पोल", "वोटिंग", "निर्वाचन", "चुनाव आयोग", "पंचायत चुनाव",
                  "पंचायती राज", "नगर निगम चुनाव", "आरक्षण लॉटरी", "बूथ", "चुनाव")),
    ("health", ("अस्पताल", "प्रसूता", "प्रसूति", "मातृ", "मरीज", "दवा", "स्टेंट",
                "स्वास्थ्य", "मोतियाबिंद", "सर्जरी")),
    ("court", ("हाईकोर्ट", "हाई कोर्ट", "उच्च न्यायालय", "सुप्रीम कोर्ट", "अदालत",
               "जमानत")),
    # A lathicharge or water cannon is the story whoever was marching: before
    # politics, so "लाठीचार्ज on Congress workers" is a protest story.
    ("protest", ("लाठीचार्ज", "लाठी चार्ज", "जलधारा")),
    ("politics", ("कांग्रेस", "भाजपा", "मंत्री", "सांसद", "विधायक", "कारण बताओ",
                  "सरकार पर")),
    ("civic", ("जेडीए", "बुलडोजर", "मेट्रो", "बिजली", "पानी", "जल ", "फ्लाइट",
               "हवाई अड्डे", "बस ", "रोडवेज", "छत गिर", "इमारत", "किलाबंदी", "धरोहर",
               "प्रोजेक्ट", "सड़क")),
    ("protest", ("प्रदर्शन", "लाठीचार्ज", "लाठी चार्ज", "जलधारा", "धरना", "रैली",
                 "मार्च", "विरोध", "हिरासत")),
]
_RULES = [(topic, tuple(normalize(t) + (" " if t.endswith(" ") else "") for t in terms))
          for topic, terms in _RULES]


def _match(text: str) -> str | None:
    padded = f" {normalize(text)} "
    for topic, terms in _RULES:
        if any(term in padded for term in terms):
            return topic
    return None


def classify(headline: str, description: str = "") -> str | None:
    """The topic of a story, or None when no rule recognises it.

    The headline decides when it can; the description is only consulted when
    the headline alone matches nothing, because a description mentions side
    details (the police who arrested a bribe-taker, the court that will hear a
    protest case) that are not what the story is about.
    """
    return _match(headline) or _match(f"{headline} {description}")


@lru_cache(maxsize=1)
def labels() -> dict[str, str]:
    """The hand-written labels, {slug: topic}. Empty when the file is absent."""
    if not TOPICS_PATH.exists():
        return {}
    return json.loads(TOPICS_PATH.read_text(encoding="utf-8"))


def topic_for(slug: str, headline: str, description: str = "") -> str | None:
    """A page's topic: its hand label when it has one, else the classifier's."""
    return labels().get(slug) or classify(headline, description)
