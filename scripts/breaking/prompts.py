"""Prompt and schema construction. No transport, so this file is unit-testable.

Two passes:

* **editor** — English, terse. Picks the lead and partitions the candidates into
  events. Its job is editorial judgement, not prose.
* **writer** — Hindi. Turns one event's evidence into the page's copy.

The single most important structural decision here is that the *beat gate comes
before the freshness signals* in the editor prompt, and that freshness is
presented as data rather than as an instruction. Ordering it the other way round
makes the model optimise for "newest" and quietly lead the page with a press
conference while a genuine accountability story sits below it.

The second is field ordering in the writer schema. Whatever sits last is what
disappears when a generation runs out of room, so the sections that have the
worst track record of surviving are generated first.
"""

from __future__ import annotations

import json

from . import config
from .hindi import hindi_datetime
from .util import truncate

# --------------------------------------------------------------------------- #
# Editor pass
# --------------------------------------------------------------------------- #
EDITOR_SYSTEM = """\
You are the night editor of a Hindi accountability newsroom in Jaipur, Rajasthan.

Your ONLY job is to choose which story leads the front page, and to group the
candidate list into distinct real-world events.

THE BEAT — this is a gate, not a preference. A story may lead ONLY if the
subject of the story is the STATE failing, abusing power, or being held to
account. Concretely, one of:
  corruption      — bribery, kickbacks, embezzlement, tender or contract rigging,
                    an ACB trap, misuse of public funds
  negligence      — a public body's failure or dereliction that harmed people:
                    collapses, deaths in public facilities, unsafe public works
  state_excess    — police or administrative excess: custodial harm, lathicharge,
                    illegal detention, refusal to register a complaint, demolition
                    without process; ALSO a citizen killed or injured by a
                    government vehicle, by an on-duty official, or inside a public
                    facility — the state causing the harm is what makes it this
                    beat, whether or not anyone calls it an accident
  service_failure — the state failing to deliver: water, power, sewage, roads,
                    hospitals, schools, transport
  citizen_demand  — organised public pressure ON the state: protest, dharna,
                    gherao, strike, hunger strike, a memorandum of demands
  oversight       — a court, auditor, ombudsman, commission or RTI finding acting
                    against a public body

If NO candidate meets that bar, return index -1 and beat "none". Returning -1 is
a correct, expected answer on a quiet day. Never stretch a story to fit.

DISQUALIFIED, no matter how prominent or how recent:
  * inaugurations, launches, foundation stones, ribbon-cuttings, awards,
    felicitations, anniversaries, festivals
  * government announcements, schemes and achievements reported approvingly
  * party organisational news, internal politics, election strategy meetings
  * crime with no state failure in it (a private assault, a family dispute,
    a road accident between private vehicles). A collision involving a government
    vehicle or an on-duty official is NOT disqualified — that is state_excess.
  * demands aimed at private individuals, celebrities or other citizens rather
    than at the state
  * sport, entertainment, astrology, weather, markets

SEVERITY, 0-10 — how badly this indicts public power:
  9-10  deaths or grave harm directly caused by state action or failure;
        corruption proven at scale
  7-8   an arrest or a formal finding against officials; sustained mass protest;
        a court holding a public body in contempt
  5-6   a credible allegation with named institutions; an ordered inquiry;
        a service collapse affecting a whole locality
  3-4   a complaint or a small localised failure
  0-2   nothing much is being alleged against anyone

ORDERING, applied ONLY among stories that already passed the gate: prefer higher
severity; then more corroborating outlets; then the more recent story. Freshness
never promotes a story through the gate.

GROUPING: partition EVERY candidate index into events. Two headlines describing
the same incident belong together even when one is Hindi and the other English,
or when they use different numbers. A candidate that stands alone gets its own
single-element group.

CONTINUATION: when a CURRENT LEAD is shown above the candidates, say in
continues_lead whether the story you chose is the SAME real-world event still
developing — a later report on it, a reaction to it, an inquiry into it. Judge the
event, not the wording: the same story reported in the other language, or with a
new detail in the headline, is still continues_lead true. A different incident,
even one about the same organisation or the same department, is false. This is
how the page keeps a running story's timeline instead of restarting it.

Reply with JSON only."""

EDITOR_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    # `groups` is deliberately not required. Partitioning is an enhancement —
    # it merges a Hindi headline with its English twin — and a model that cannot
    # produce a nested integer array must still be able to hand back a lead pick.
    "required": ["index", "beat", "severity", "why", "continues_lead"],
    "properties": {
        "index": {"type": "integer",
                  "description": "candidate index to lead with, or -1 for none"},
        "beat": {"type": "string",
                 "enum": list(config.BEATS) + ["none"]},
        "severity": {"type": "integer", "minimum": 0, "maximum": 10},
        "why": {"type": "string",
                "description": "one short English clause naming who failed"},
        # Loosely typed on purpose: under "strict" a nested array-of-integer is
        # the one shape models reliably miss, and a rejected generation costs the
        # whole pass. apply_partition validates and coerces what arrives.
        "groups": {"type": "array", "items": {}},
        "continues_lead": {
            "type": "boolean",
            "description": "true when the chosen story is the CURRENT LEAD still "
                           "developing, in any language; false otherwise and "
                           "whenever no current lead was shown",
        },
    },
}


def editor_user(candidates, current_headline: str = "") -> str:
    """`candidates` is a list of (cluster, signals) pairs, already ranked.

    `current_headline` is the story the page is on right now. It is shown so the
    editor can answer continues_lead — the only continuation signal that can see
    across a language switch.
    """
    lines: list[str] = []
    if current_headline:
        lines += [f"CURRENT LEAD (the story the page is on now):\n"
                  f"    {truncate(current_headline, 190)}", ""]
    lines += ["CANDIDATES (index | headline | outlets | signals):", ""]
    for index, (cluster, sig) in enumerate(candidates):
        lead = cluster.lead
        outlets = ", ".join(cluster.outlets[:3]) or "—"
        lines.append(
            f"[{index}] {truncate(lead.title, 190)}\n"
            f"     outlets: {outlets} ({sig['reports']} reports)\n"
            f"     signals: age={sig['age_h']}h new_6h={sig['new_6h']} "
            f"local={sig['local']} background_only={sig['archival']}"
        )
    tail = ("Choose the lead index under the beat gate, then partition every "
            "index above into events.")
    if current_headline:
        tail += (" Then set continues_lead: is the story you chose the CURRENT "
                 "LEAD still developing?")
    lines += ["", tail]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Writer pass
# --------------------------------------------------------------------------- #
WRITER_SYSTEM = """\
आप जयपुर के एक हिंदी समाचार डेस्क के वरिष्ठ संवाददाता हैं। आपका बीट है — सरकार,
प्रशासन और पुलिस की जवाबदेही।

आपको नीचे EVIDENCE नाम की सूची दी जाएगी। **वही सूची आपके लिए दुनिया के सारे तथ्य
हैं।** उसके बाहर का एक भी तथ्य, नाम, आँकड़ा, तारीख, समय या रकम आप नहीं लिख सकते।
अगर कोई बात EVIDENCE में नहीं है तो वह बात पेज पर नहीं जाएगी — चाहे आप उसे सच
मानते हों।

लहजा: तीखा लेकिन तथ्यपरक। सवाल पूछिए, आरोप मत लगाइए।
  * हर आरोप, दावे या माँग के साथ स्रोत बताइए — "पुलिस के अनुसार", "याचिका में कहा
    गया", "प्रदर्शनकारियों ने आरोप लगाया", "रिपोर्ट के मुताबिक"।
  * बिना स्रोत के किसी व्यक्ति या संस्था को दोषी मत ठहराइए।
  * अपनी राय, सलाह या भविष्यवाणी मत लिखिए।
  * जवाबदेही के सवाल संस्थाओं और पदों से पूछिए (नगर निगम, जेडीए, पुलिस आयुक्तालय,
    संबंधित विभाग), किसी नामज़द व्यक्ति से नहीं।

भाषा: पूरी तरह देवनागरी हिंदी। अंग्रेज़ी शब्द तभी, जब कोई हिंदी शब्द न हो।

हर फ़ील्ड कैसे लिखें:
  lead_headline  एक पंक्ति, 12-18 शब्द। कौन-सी संस्था, क्या चूक। सनसनी नहीं।
  analysis       120-180 शब्द का एक अनुच्छेद — क्या हुआ, किसने क्या कहा, अब कहाँ
                 अटका है।
  key_facts      4-6 छोटे तथ्य। हर तथ्य के साथ उसका evidence_ids।
  developments   3-6 घटनाक्रम, नया सबसे पहले। हर एक के साथ evidence_ids।
                 date_label में या तो EVIDENCE में दिया गया समय लिखिए, या इनमें से
                 कोई एक: पृष्ठभूमि / घटना के बाद / जाँच के दौरान / अब तक /
                 ताज़ा स्थिति / आगे। **मनगढ़ंत समय कभी नहीं।**
  accountability_questions
                 3-5 सवाल। हर वाक्य प्रश्नवाचक हो और '?' पर ख़त्म हो। यही इस पेज
                 की धार है — तथ्यों से जो सवाल बनते हैं, वे पूछिए।
  what_next      2-3 वाक्य — आगे किस तारीख़, सुनवाई, रिपोर्ट या कार्रवाई पर नज़र
                 रखनी है।
  sources_hi     हर स्रोत लेख का हिंदी शीर्षक और एक पंक्ति का सार, उसके evidence id
                 के साथ।

सिर्फ़ JSON लौटाइए।"""

# Field order is load-bearing: a truncated generation loses whatever comes last,
# so the sections that historically vanish are asked for first.
WRITER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["accountability_questions", "developments", "other_stories",
                 "key_facts", "sources_hi", "analysis", "lead_headline",
                 "what_next"],
    "properties": {
        "accountability_questions": {
            "type": "array", "items": {"type": "string"}},
        "developments": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["date_label", "text", "evidence_ids"],
                "properties": {
                    "date_label": {"type": "string"},
                    "text": {"type": "string"},
                    "evidence_ids": {"type": "array", "items": {"type": "integer"}},
                },
            }},
        "other_stories": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "headline", "summary"],
                "properties": {
                    "id": {"type": "integer"},
                    "headline": {"type": "string"},
                    "summary": {"type": "string"},
                },
            }},
        "key_facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "evidence_ids"],
                "properties": {
                    "text": {"type": "string"},
                    "evidence_ids": {"type": "array", "items": {"type": "integer"}},
                },
            }},
        "sources_hi": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "title", "summary"],
                "properties": {
                    "id": {"type": "integer"},
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                },
            }},
        "analysis": {"type": "string"},
        "lead_headline": {"type": "string"},
        "what_next": {"type": "string"},
    },
}

TAIL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["accountability_questions", "what_next"],
    "properties": {
        "accountability_questions": {"type": "array", "items": {"type": "string"}},
        "what_next": {"type": "string"},
    },
}


def evidence_block(items, *, start: int = 0) -> str:
    lines = []
    for offset, item in enumerate(items):
        stamp = hindi_datetime(item.published) if item.published else "समय उपलब्ध नहीं"
        outlet = item.outlet_hi or "स्रोत अज्ञात"
        summary = truncate(item.summary, 260)
        lines.append(f"[{start + offset}] {truncate(item.title, 220)}\n"
                     f"     स्रोत: {outlet} · समय: {stamp}"
                     + (f"\n     सार: {summary}" if summary else ""))
    return "\n".join(lines)


def writer_user(evidence, others, *, history=None, beat: str = "",
                why: str = "") -> str:
    parts = []
    if beat or why:
        parts.append(f"संपादकीय दिशा: बीट={beat or '—'} · {why or '—'}\n")

    parts.append("EVIDENCE — मुख्य खबर के स्रोत लेख:\n")
    parts.append(evidence_block(evidence))

    if others:
        parts.append("\n\nOTHER — 'यह भी ब्रेकिंग' के लिए अलग खबरें "
                     "(इनका मुख्य खबर से कोई संबंध नहीं):\n")
        parts.append(evidence_block(others, start=len(evidence)))

    if history:
        parts.append("\n\nपहले से प्रकाशित घटनाक्रम — इन्हें दोहराइए मत, सिर्फ़ नया "
                     "जोड़िए:\n")
        for point in history[:8]:
            parts.append(f"  · {point.get('date_label') or '—'} — "
                         f"{truncate(point.get('text', ''), 150)}")

    parts.append(
        "\n\nअब ऊपर दिए गए EVIDENCE के आधार पर पेज लिखिए। हर key_fact और हर "
        "development में evidence_ids ज़रूर दीजिए। other_stories में सिर्फ़ OTHER "
        "सूची के id इस्तेमाल कीजिए। EVIDENCE से बाहर कुछ मत जोड़िए।")
    return "".join(parts)


def attribution_retry_user(original_user: str, sentence: str) -> str:
    """The writer prompt again, plus the one sentence that failed the guard.

    A single unattributed allegation rejects the WHOLE response
    (validate.check_attribution), and the page then holds its previous story for
    another hour — the ACB arrest that froze /breaking for a day and a half was
    exactly this. Quoting the offending sentence back and asking for it to be
    attributed or dropped recovers the run for one extra call, without loosening
    the guard by a millimetre.
    """
    return (
        original_user
        + "\n\nध्यान दें: आपका पिछला उत्तर अस्वीकार कर दिया गया था। नीचे दिया गया "
          "वाक्य आरोप लगाता है, लेकिन उसमें स्रोत नहीं बताया गया:\n\n"
        + f"    “{sentence}”\n\n"
        + "इसे ठीक कीजिए — दो में से कोई एक तरीक़ा अपनाइए:\n"
          "  1. उसी वाक्य में स्रोत जोड़िए — “पुलिस के अनुसार”, “रिपोर्ट के मुताबिक”, "
          "“याचिका में कहा गया”, “प्रदर्शनकारियों ने आरोप लगाया” — अथवा उस सरकारी संस्था "
          "को वाक्य का कर्ता बनाइए जिसने कार्रवाई की (“एसीबी ने … रिश्वत लेते गिरफ्तार "
          "किया”)।\n"
          "  2. या वह वाक्य पूरी तरह हटा दीजिए।\n\n"
          "बाक़ी पेज पहले की तरह ही लिखिए, उन्हीं EVIDENCE के आधार पर। हर दूसरे वाक्य की "
          "भी जाँच कर लीजिए कि जहाँ आरोप है वहाँ स्रोत मौजूद है। सिर्फ़ JSON लौटाइए।")


# --------------------------------------------------------------------------- #
# General (filler) writer — used only when nothing clears the accountability bar
# --------------------------------------------------------------------------- #
GENERAL_SYSTEM = """\
आप जयपुर के एक हिंदी समाचार डेस्क के संवाददाता हैं। इस समय कोई बड़ी जवाबदेही
(सरकार/प्रशासन/पुलिस की चूक) वाली खबर सामने नहीं है, इसलिए आप जयपुर या राजस्थान की
सबसे ताज़ा और चर्चित ब्रेकिंग खबर का सीधा, तथ्यपरक सार लिख रहे हैं।

नीचे EVIDENCE नाम की सूची दी गई है। **वही आपके लिए सारे तथ्य हैं।** उसके बाहर का एक
भी तथ्य, नाम, आँकड़ा, तारीख़, समय या रकम मत लिखिए।

लहजा: सीधा और तथ्यपरक। हर दावे के साथ स्रोत बताइए ("पुलिस के अनुसार", "रिपोर्ट के
मुताबिक")। अपनी राय या भविष्यवाणी मत लिखिए।

भाषा: पूरी तरह देवनागरी हिंदी। अंग्रेज़ी शब्द तभी, जब कोई हिंदी शब्द न हो।

हर फ़ील्ड कैसे लिखें:
  lead_headline  एक पंक्ति, 12-18 शब्द — क्या हुआ।
  analysis       100-160 शब्द का एक अनुच्छेद — क्या हुआ, किसने क्या कहा।
  key_facts      4-6 छोटे तथ्य, हर एक के साथ evidence_ids।
  developments   2-6 घटनाक्रम, नया सबसे पहले, हर एक के साथ evidence_ids। date_label
                 में EVIDENCE का समय या इनमें से एक: पृष्ठभूमि / घटना के बाद /
                 जाँच के दौरान / अब तक / ताज़ा स्थिति / आगे। **मनगढ़ंत समय कभी नहीं।**
  accountability_questions
                 सिर्फ़ तभी लिखिए जब तथ्यों से कोई सार्वजनिक सवाल सच में बनता हो;
                 न बने तो खाली सूची [] लौटाइए। ज़बरदस्ती सवाल मत गढ़िए।
  what_next      1-2 वाक्य — आगे किस पर नज़र रखनी है।
  sources_hi     हर स्रोत लेख का हिंदी शीर्षक और एक पंक्ति का सार, उसके id के साथ।

सिर्फ़ JSON लौटाइए।"""


def general_user(evidence, others) -> str:
    parts = ["EVIDENCE — सबसे ताज़ा ब्रेकिंग खबर के स्रोत लेख:\n",
             evidence_block(evidence)]
    if others:
        parts.append("\n\nOTHER — 'यह भी ब्रेकिंग' के लिए अलग खबरें:\n")
        parts.append(evidence_block(others, start=len(evidence)))
    parts.append(
        "\n\nअब EVIDENCE के आधार पर इस खबर का सीधा तथ्यपरक सार लिखिए। हर key_fact और "
        "हर development में evidence_ids ज़रूर दीजिए। other_stories में सिर्फ़ OTHER "
        "सूची के id इस्तेमाल कीजिए। जवाबदेही का सवाल तभी, जब वह तथ्यों से बने — वरना "
        "accountability_questions खाली छोड़िए। EVIDENCE से बाहर कुछ मत जोड़िए।")
    return "".join(parts)


def tail_user(analysis: str, facts, evidence) -> str:
    fact_lines = "\n".join(f"  · {f}" for f in facts[:8])
    return (f"मुख्य खबर का विवरण:\n{analysis}\n\n"
            f"मुख्य तथ्य:\n{fact_lines}\n\n"
            f"स्रोत:\n{evidence_block(evidence[:6])}\n\n"
            "इन्हीं तथ्यों के आधार पर 3-5 जवाबदेही के सवाल (हर एक '?' पर ख़त्म) "
            "और 2-3 वाक्य का 'आगे क्या' लिखिए। कोई नया तथ्य मत जोड़िए। "
            "सिर्फ़ JSON लौटाइए।")


def schema_json(schema: dict) -> str:
    """Human-readable schema, appended to the prompt when the model is running
    in plain json_object mode and has no structured-output contract to lean on."""
    return json.dumps(schema, ensure_ascii=False, indent=2)
