"""Heuristic accountability scoring.

This is the editorial line expressed as arithmetic: how badly does a story
indict a government body, the police, an elected official or a public
contractor? The score pre-ranks candidates for the editor pass and — when Groq
is unreachable — is good enough on its own to pick a lead, which is what keeps
the page publishing through an outage.

Nothing here decides truth. It ranks *subject matter*, over headlines that were
written by real newsrooms.
"""

from __future__ import annotations

import re

from .cluster import Cluster
from .util import normalize

# Weight = how directly the term implicates public power.
_ACCOUNTABILITY = {
    # institutional wrongdoing — the core of the beat
    "भ्रष्टाचार": 26, "रिश्वत": 26, "घूस": 26, "घोटाला": 26, "गबन": 24,
    "एसीबी": 24, "ट्रैप": 18, "अनियमितता": 20, "मिलीभगत": 20, "धांधली": 20,
    "corruption": 26, "bribe": 26, "bribery": 26, "scam": 24, "embezzl": 24,
    "kickback": 22, "graft": 22, "acb": 22, "irregularit": 20, "collusion": 18,

    # state excess
    "हिरासत": 24, "लॉकअप": 24, "लाठीचार्ज": 22, "ज्यादती": 22, "दमन": 20,
    "custodial": 26, "lockup": 22, "lathicharge": 22, "police excess": 24,
    "detained": 12, "crackdown": 14,

    # negligence and its consequences
    "लापरवाही": 22, "अनदेखी": 16, "निलंबित": 16, "बर्खास्त": 16, "मुअत्तल": 16,
    "negligence": 22, "suspended": 12, "dereliction": 20, "apathy": 16,

    # citizen pressure
    "प्रदर्शन": 18, "धरना": 18, "घेराव": 18, "हड़ताल": 16, "आंदोलन": 16,
    "चक्काजाम": 18, "भूख हड़ताल": 20, "ज्ञापन": 10, "नाराज": 10, "आक्रोश": 14,
    "protest": 18, "dharna": 18, "gherao": 18, "strike": 14, "agitation": 16,
    "outrage": 14,

    # oversight and adjudication
    "फटकार": 22, "अवमानना": 20, "स्वत: संज्ञान": 20, "स्वत:संज्ञान": 20,
    "जांच के आदेश": 18, "जाँच के आदेश": 18, "लोकायुक्त": 20, "कैग": 20,
    "raps": 20, "contempt": 20, "suo motu": 20, "lokayukta": 20, "cag": 18,
    "audit": 12, "probe": 14, "inquiry": 12, "summons": 14,

    # service failure
    "जलभराव": 14, "बिजली कटौती": 14, "पेयजल": 12, "सीवर": 14, "गड्ढा": 12,
    "ठप": 14, "जर्जर": 14, "अधूरा": 12,
    "waterlogging": 14, "outage": 12, "potholes": 12, "sewage": 14,
}

# Public bodies. A story only counts as accountability journalism when the
# *state* is the subject; a private dispute using the same vocabulary is not.
_INSTITUTIONS = (
    "सरकार", "प्रशासन", "नगर निगम", "जेडीए", "जलदाय", "डिस्कॉम", "विद्युत निगम",
    "पुलिस", "थाना", "कलेक्टर", "मंत्री", "विधायक", "सांसद", "महापौर", "आयुक्त",
    "तहसील", "पंचायत", "बोर्ड", "निगम", "विभाग", "सरकारी", "मंत्रालय", "अधिकारी",
    "ठेकेदार", "हाईकोर्ट", "उच्च न्यायालय", "नगर पालिका", "आरटीओ", "रीको",
    "government", "administration", "municipal", "corporation", "jda", "police",
    "collector", "minister", "mla", "mp ", "mayor", "commissioner", "department",
    "official", "contractor", "high court", "state", "civic", "phed", "discom",
)

# Announcement/PR copy: a ribbon-cutting is the opposite of this page's beat.
_PROMOTIONAL = (
    "उद्घाटन", "शिलान्यास", "लोकार्पण", "शुभारंभ", "सौगात", "घोषणा की",
    "बधाई", "सम्मानित", "पुरस्कार", "जयंती", "महोत्सव",
    "inaugurat", "launch", "felicitat", "award", "celebrat", "foundation stone",
    "unveil", "flag off", "flagged off",
)

_LOCAL = ("जयपुर", "राजस्थान", "jaipur", "rajasthan")

_MULTIWORD = re.compile(r"\s")


def _hits(text: str, terms) -> int:
    return sum(1 for term in terms if term in text)


def score_text(title: str, summary: str = "") -> int:
    """0-100 accountability score for one headline."""
    blob = normalize(f"{title} {title} {summary}")   # title counts double
    if not blob:
        return 0

    score = 0
    matched: set[str] = set()
    for term, weight in _ACCOUNTABILITY.items():
        needle = normalize(term) if _MULTIWORD.search(term) else term
        if needle and needle in blob and term not in matched:
            matched.add(term)
            score += weight
    score = min(score, 78)          # a keyword pile-up is not proof of severity

    institution = _hits(blob, _INSTITUTIONS)
    if institution:
        score += min(14, 6 + 2 * institution)
    elif score:
        # Accountability vocabulary with no public body named is usually a
        # private matter. Halve it rather than zero it — the editor pass can
        # still see it, it just will not lead.
        score //= 2

    if not _hits(blob, _LOCAL):
        score -= 12                 # not obviously a Jaipur/Rajasthan story

    score -= 9 * _hits(blob, _PROMOTIONAL)
    return max(0, min(100, score))


def is_promotional(cluster: Cluster) -> bool:
    """True for ribbon-cutting / PR copy — never eligible even as filler."""
    return _hits(normalize(cluster.lead.title), _PROMOTIONAL) > 0


def score_cluster(cluster: Cluster) -> int:
    """Cluster score: its best headline, plus credit for corroboration."""
    if not cluster.items:
        return 0
    best = max(score_text(i.title, i.summary) for i in cluster.items)
    corroboration = min(8, 3 * (len(cluster.outlets) - 1))
    penalty = 10 if cluster.archival_only else 0   # background can never lead
    return max(0, min(100, best + corroboration - penalty))


def signals(cluster: Cluster) -> dict:
    """Compact per-candidate facts for the editor prompt.

    Freshness travels as *data*, never as instruction: the beat gate decides
    what may lead, and these only order what already qualifies.
    """
    newest = cluster.newest
    return {
        "score": score_cluster(cluster),
        "outlets": len(cluster.outlets),
        "reports": len(cluster.items),
        "new_6h": cluster.fresh_count(6),
        "age_h": round((cluster.items[0].age_hours() if newest is None
                        else min(i.age_hours() for i in cluster.items
                                 if i.published)), 1),
        "local": bool(_hits(normalize(cluster.lead.title), _LOCAL)),
        "archival": cluster.archival_only,
    }
