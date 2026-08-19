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

from . import config
from .cluster import Cluster
from .util import normalize

# Weight = how directly the term implicates public power. Grouped by beat so the
# heuristic can name which beat matched, not just how much it scored — the
# fallback path needs a real beat to hand the writer, and a hardcoded one meant a
# corruption story was written up as a negligence story whenever Groq was down.
_BY_BEAT: dict[str, dict[str, int]] = {
    "corruption": {
        "भ्रष्टाचार": 26, "रिश्वत": 26, "घूस": 26, "घोटाला": 26, "गबन": 24,
        "एसीबी": 24, "ट्रैप": 18, "अनियमितता": 20, "मिलीभगत": 20, "धांधली": 20,
        "corruption": 26, "bribe": 26, "bribery": 26, "scam": 24, "embezzl": 24,
        "kickback": 22, "graft": 22, "acb": 22, "irregularit": 20, "collusion": 18,
    },
    "state_excess": {
        "हिरासत": 24, "लॉकअप": 24, "लाठीचार्ज": 22, "ज्यादती": 22, "दमन": 20,
        "custodial": 26, "lockup": 22, "lathicharge": 22, "police excess": 24,
        "detained": 12, "crackdown": 14,
    },
    "negligence": {
        "लापरवाही": 22, "अनदेखी": 16, "निलंबित": 16, "बर्खास्त": 16, "मुअत्तल": 16,
        "negligence": 22, "suspended": 12, "dereliction": 20, "apathy": 16,
    },
    "citizen_demand": {
        "प्रदर्शन": 18, "धरना": 18, "घेराव": 18, "हड़ताल": 16, "आंदोलन": 16,
        "चक्काजाम": 18, "भूख हड़ताल": 20, "ज्ञापन": 10, "नाराज": 10, "आक्रोश": 14,
        "protest": 18, "dharna": 18, "gherao": 18, "strike": 14, "agitation": 16,
        "outrage": 14,
    },
    "oversight": {
        "फटकार": 22, "अवमानना": 20, "स्वत: संज्ञान": 20, "स्वत:संज्ञान": 20,
        "जांच के आदेश": 18, "जाँच के आदेश": 18, "लोकायुक्त": 20, "कैग": 20,
        "raps": 20, "contempt": 20, "suo motu": 20, "lokayukta": 20, "cag": 18,
        "audit": 12, "probe": 14, "inquiry": 12, "summons": 14,
    },
    "service_failure": {
        "जलभराव": 14, "बिजली कटौती": 14, "पेयजल": 12, "सीवर": 14, "गड्ढा": 12,
        "ठप": 14, "जर्जर": 14, "अधूरा": 12,
        "waterlogging": 14, "outage": 12, "potholes": 12, "sewage": 14,
    },
}

# Flattened, for scoring. Weights and membership are unchanged by the regrouping.
_ACCOUNTABILITY = {term: weight
                   for table in _BY_BEAT.values()
                   for term, weight in table.items()}

# Harm to a citizen. On its own this is not the beat — people are hurt in Jaipur
# every day and none of it indicts anyone. It becomes the beat when the state is
# the thing that did the hurting, so these pay out ONLY alongside a state
# instrument below, and are kept out of _ACCOUNTABILITY (which still pays half
# weight with no public body named) so an ordinary crime report gains nothing.
_STATE_HARM = {
    "टक्कर": 20, "कुचला": 24, "रौंदा": 24, "घायल": 14, "मौत": 18,
    "दम तोड़ा": 20, "फायरिंग": 22, "गोली": 20, "पिटाई": 20, "पीटा": 18,
    "बर्बरता": 24, "प्रताड़ित": 20,
}

# The state as the instrument or the place of the harm. This is deliberately
# narrower than INSTITUTIONS: "पुलिस ने मामला दर्ज किया" appears in nearly every
# crime story on the wire, and if merely naming a force were enough, every road
# death in Rajasthan would read as an accountability story.
_STATE_INSTRUMENT = (
    "पुलिस जीप", "पुलिस वाहन", "पुलिस की गाड़ी", "पुलिस गाड़ी", "पुलिस बस",
    "सरकारी वाहन", "सरकारी गाड़ी", "सरकारी बस", "रोडवेज", "पुलिसकर्मी",
    "पुलिसकर्मियों", "सिपाही", "थानाधिकारी", "एएसआई", "हिरासत", "लॉकअप",
    "थाने में", "थाने के", "जेल में", "सरकारी अस्पताल", "सरकारी स्कूल",
    "आंगनबाड़ी", "नगर निगम की", "जेडीए की", "पुलिस की",
)

# Harm plus a state instrument is worth more than the sum: the conjunction is the
# story. Capped alongside the harm total so a pile-up of injury words cannot on
# its own outweigh a proven corruption case.
_STATE_HARM_BONUS = 6
_STATE_HARM_CAP = 40

# Public bodies live in config so the scorer and the defamation guard share one
# definition of "the state"; drifting copies would mean a story could be scored
# as accountability and then rejected as unattributed.
_INSTITUTIONS = config.INSTITUTIONS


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


def _harm_weight(blob: str) -> int:
    return sum(weight for term, weight in _STATE_HARM.items() if term in blob)


def _matched_weight(blob: str, table: dict[str, int]) -> int:
    return sum(weight for term, weight in table.items() if term in blob)


def beat_for(title: str, summary: str = "") -> str | None:
    """Which beat this story is on, or None when it is not on one.

    Used when the editor pass is unavailable: the beat has to come from the
    vocabulary that actually matched, because it is passed to the writer and
    shapes how the story is written up. Every value returned is a member of
    config.BEATS, so the gate that reads it cannot be handed something it does
    not recognise.
    """
    blob = normalize(f"{title} {title} {summary}")
    if not blob:
        return None

    scored = {beat: _matched_weight(blob, table)
              for beat, table in _BY_BEAT.items()}
    # State-inflicted harm is state_excess, and only counts with an instrument
    # named — the same gate score_text applies.
    if _hits(blob, _STATE_INSTRUMENT):
        scored["state_excess"] = (scored.get("state_excess", 0)
                                  + min(_STATE_HARM_CAP, _harm_weight(blob)))

    beat, weight = max(scored.items(), key=lambda kv: (kv[1], kv[0]))
    return beat if weight else None


def cluster_beat(cluster: Cluster) -> str | None:
    """The beat of the cluster's strongest headline."""
    if not cluster.items:
        return None
    best = max(cluster.items, key=lambda i: score_text(i.title, i.summary))
    return beat_for(best.title, best.summary)


def has_institution(cluster: Cluster) -> bool:
    """True when any headline in the cluster names a public body. The fallback
    path requires this: accountability words with nobody to hold to account are
    a private dispute, and must not lead an accountability page."""
    return any(_hits(normalize(f"{i.title} {i.summary}"), _INSTITUTIONS)
               or _hits(normalize(f"{i.title} {i.summary}"), _STATE_INSTRUMENT)
               for i in cluster.items)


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
    instrument = _hits(blob, _STATE_INSTRUMENT)
    if institution or instrument:
        score += min(14, 6 + 2 * (institution + instrument))
    elif score:
        # Accountability vocabulary with no public body named is usually a
        # private matter. Halve it rather than zero it — the editor pass can
        # still see it, it just will not lead.
        score //= 2

    # "पुलिस जीप ने दो युवतियों को टक्कर मारी" and "दो युवतियों को टक्कर, दोनों
    # घायल" are the same sentence minus the actor, and only the first is this
    # page's beat. The instrument gate is what separates them.
    if instrument:
        score += min(_STATE_HARM_CAP, _harm_weight(blob)) + _STATE_HARM_BONUS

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
