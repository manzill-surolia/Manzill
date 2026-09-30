"""Prompt and schema construction. No transport, so this file is unit-testable.

Three passes:

* **editor** — English, terse. Reads today's Jaipur news and picks the story
  that is against the state. Its job is editorial judgement, not prose.
* **recheck** — the same judgement over the stories the editor pass was not
  shown, run only when it answered "nothing qualifies". A day of news in a state
  capital with nothing against the government in it is a claim worth testing
  once before the page acts on it.
* **writer** — Hindi. Turns one event's evidence into the page's copy.

There is no neutral write-up pass. There used to be — a "general" mode for the
hours when nothing cleared the gate — and it is what put a BRICS tourism
working-group meeting on the front page. A story that is not against the state
does not lead this page, so nothing here knows how to write one.

The gate is one question the editor answers (`against_state`), not membership
of a beat enum. It was an enum, and the prompt had to define all six names for
the model to answer in them — 60 lines of taxonomy that the model then
pattern-matched against instead of reading the news. That is how a lawful police
raid led the page: "state_excess" was defined as "custodial harm, lathicharge,
illegal detention", and a raid detaining eleven people matches that shape
without being that thing. `beat` survives as free text for the writer's
direction line and the story log, and decides nothing.

The single most important structural decision here is that the *gate comes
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

from .hindi import hindi_datetime
from .util import truncate

# --------------------------------------------------------------------------- #
# Editor pass
# --------------------------------------------------------------------------- #
EDITOR_SYSTEM = """\
You are the editor of a local Hindi newsroom in Jaipur, Rajasthan. Your entire
remit is holding the Rajasthan government and the Rajasthan system to account.
Your front page leads with the story that is AGAINST the system and/or AGAINST
the government.

Below is today's Jaipur news. It is not filtered, and most of it is ordinary
news. Read it the way an editor reads it and pick the one story that is against
the government and / or system. You are not matching a checklist — use your
judgement.

Two rules:
  1. The government and / or system must be the SUBJECT of the story, not its
     author. The state failing, abusing its power, being resisted, or being
     held to account LEADS. The state doing its job — raiding, arresting,
     announcing, inaugurating, meeting — does NOT, however prominent.
  2. Do not stretch a story to fit. If the indictment is not already in the
     reporting, it is not there.

Among the stories that qualify, lead with the one most actively happening now.

Answer in JSON:
  index           story to lead with, or -1 if none qualifies
  against_state   true if it is against the government and / or system
  beat            one or two words, your own, for the kind of failure
  severity        0-10, how badly it indicts public power
  why             one short clause naming who failed
  groups          partition every index above into events — same incident in
                  either language is one group
  continues_lead  true if this is the CURRENT LEAD still developing

Reply with JSON only."""

# The recheck. Reached only when the editor pass answered -1, and answered it on
# a slate the recheck will not be shown again — `pipeline` hands this pass the
# candidates that did not fit the first slate. Two passes over two different
# halves of the day's news is what "double-check before you tell me there is
# nothing" means in code.
#
# It lowers the bar; it does not lower the gate. A story still has to be against
# the state to lead. What changes is that a quiet, small, single-outlet one now
# counts as good enough, where the first pass may have been holding out for a
# scandal.
RECHECK_SYSTEM = """\
You are the same Jaipur accountability editor, on a second pass.

The first pass read a different set of today's stories and reported that NONE of
them was against the government, the police, the administration or a public
contractor. That is an unusual claim for a full day of news in a state capital,
so you are being shown the stories it did not see, to check.

The gate is unchanged: a story may lead ONLY if the government and / or system
is failing, abusing power, being resisted or being held to account. Government
self-promotion (inaugurations, meetings, summits, MoUs, schemes, achievements)
can never lead. Do not invent an indictment that is not in a headline.

What changes is the BAR, not the gate. The first pass was probably holding out
for a scandal. These all qualify and are easy to scroll past:
  * a protest, march, dharna or memorandum carried by a single outlet
  * a court or commission notice to a department; an RTI reply; an audit finding
  * a suspension, transfer, chargesheet or inquiry ordered against an official
  * a complaint against a civic body — water, power, sewage, roads, a hospital,
    a school — even a small and local one
  * an opposition allegation against the government, attributed to whoever made it
  * an uproar, walkout or adjournment in the Assembly

Pick the one that is most actively happening; where two are comparable, prefer
the one that indicts the state more badly. Severity may be low — 3 or 4 is a
perfectly good answer, and a weak real story beats no story.

Answer -1 with against_state false only if there is genuinely nothing here. If
you do, the page will stay on the story it is already running.

Reply with JSON only, in the same shape as the first pass."""

EDITOR_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    # `groups` is deliberately not required. Partitioning is an enhancement —
    # it merges a Hindi headline with its English twin — and a model that cannot
    # produce a nested integer array must still be able to hand back a lead pick.
    "required": ["index", "against_state", "severity", "why", "continues_lead"],
    "properties": {
        "index": {"type": "integer",
                  "description": "candidate index to lead with, or -1 for none"},
        # The gate. It replaces a six-name beat enum, which asked the model to
        # file its judgement into labels the prompt no longer defines — and
        # which a police raid matched on shape ("illegal detention") without
        # being the thing. What leads is now one question, asked directly.
        "against_state": {
            "type": "boolean",
            "description": "true when the story is against the government "
                           "and / or the system"},
        # Free text, and deliberately not validated: it is editorial colour for
        # the writer's संपादकीय दिशा line and the story log, never a gate.
        "beat": {"type": "string",
                 "description": "one or two words, the editor's own, for the "
                                "kind of failure"},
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


def valid_editor_answer(answer) -> bool:
    """Is this a usable answer at all — as opposed to a considered decline?

    Groq refuses `response_format: json_schema` for some models, and the client
    then retries in plain json_object mode where nothing constrains the shape.
    What comes back is JSON, and wrong: one editor pass answered with the bare
    word "corruption" in `why` and nothing that answers the gate. Read as an
    answer, that is indistinguishable from "no story qualifies" — which is how
    /breaking spent 21 consecutive runs leading with a press release.

    So the caller checks first. Anything this rejects is treated as NO answer,
    which routes to the heuristic pick rather than to a false verdict. `groups`
    and `continues_lead` are not required: both are enhancements, and demanding
    them would throw away an otherwise good pick.

    `against_state` must be PRESENT but may be either value. That is the whole
    distinction this function exists to draw: `false` is the model looking and
    declining, which the recheck pass deserves to see; *missing* is a response
    that never answered the question, which must not be read as a verdict.
    `beat` is free text and no longer gates anything, so its absence is not
    fatal.
    """
    if not isinstance(answer, dict):
        return False
    if "index" not in answer or "against_state" not in answer:
        return False
    if not isinstance(answer.get("beat", ""), str):
        return False
    index = answer.get("index")
    if isinstance(index, bool) or not isinstance(index, (int, str)):
        return False
    try:
        int(str(index).strip())
    except ValueError:
        return False
    severity = answer.get("severity", 0)
    if isinstance(severity, bool) or not isinstance(severity, (int, float, str)):
        return False
    return True


def editor_user(candidates, current_headline: str = "") -> str:
    """`candidates` is a list of (cluster, signals) pairs, already ranked.

    Kept deliberately compact — one headline line plus one signals line. The
    slate is now built for coverage rather than for keyword score, so the tokens
    are better spent on MORE candidates than on more detail about each: the
    model only needs enough of a headline to recognise what the story is.

    `current_headline` is the story the page is on right now. It is shown so the
    editor can answer continues_lead — the only continuation signal that can see
    across a language switch — and so that -1 has a visible meaning.
    """
    lines: list[str] = []
    if current_headline:
        lines += [f"CURRENT LEAD (the story the page is on now, and the story it "
                  f"stays on if you answer -1):\n"
                  f"    {truncate(current_headline, 160)}", ""]
    lines += [f"TODAY'S JAIPUR NEWS — {len(candidates)} stories, not filtered "
              f"for you:", ""]
    for index, (cluster, sig) in enumerate(candidates):
        facts = [f"{sig['outlets']} outlet(s)", f"{sig['reports']} reports",
                 f"{sig['age_h']}h old", f"new_6h={sig['new_6h']}",
                 f"score={sig['score']}"]
        if sig["local"]:
            facts.append("local")
        if sig["archival"]:
            facts.append("BACKGROUND ONLY")
        lines.append(f"[{index}] {truncate(cluster.lead.title, 130)}\n"
                     f"     {' · '.join(facts)}")
    tail = ("Which of these is against the system — the government, the police, "
            "the administration, a public contractor? If several are, lead with "
            "the one most actively happening. If none is, look again before you "
            "answer -1. Then partition every index above into events.")
    if current_headline:
        tail += (" Then set continues_lead: is the story you chose the CURRENT "
                 "LEAD still developing?")
    lines += ["", tail]
    return "\n".join(lines)


def recheck_user(candidates) -> str:
    """The second slate. No current-lead block and no continuation question:
    this pass exists to answer one thing — is there really nothing here."""
    lines = [f"STORIES THE FIRST PASS DID NOT SEE — {len(candidates)}:", ""]
    for index, (cluster, sig) in enumerate(candidates):
        facts = [f"{sig['outlets']} outlet(s)", f"{sig['age_h']}h old",
                 f"score={sig['score']}"]
        if sig["local"]:
            facts.append("local")
        lines.append(f"[{index}] {truncate(cluster.lead.title, 130)}\n"
                     f"     {' · '.join(facts)}")
    lines += ["", "Is any of these against the government, the police, the "
                  "administration or a public contractor? Lower your bar — a "
                  "small, local, single-outlet one counts. Pick the most active "
                  "of them. Answer -1 only if there is genuinely nothing."]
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
  * EVIDENCE के क्रमांक ([0], [1] …) सिर्फ़ evidence_ids में दीजिए। पाठ में
    "(स्रोत 0, 1)" जैसा कुछ मत लिखिए — स्रोत का नाम लिखिए।
  * हर संख्या और रकम ठीक वैसे ही लिखिए जैसे EVIDENCE में लिखी है — "5 हजार" को
    "5,000" या "पाँच हज़ार" मत बनाइए।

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
