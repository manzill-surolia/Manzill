#!/usr/bin/env python3
"""Every Groq call — the editor (pass 1), the write-up (pass 2), the detail pass (pass 3) — and their prompts and pacing.

Part of the /breaking generator, split out of build_breaking_news.py. That file is still the entry
point and re-exports every public name here, so `python breaking/build_breaking_news.py`, check_page,
check_tpm, snapshot and the tests all keep working unchanged.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from .config import (
    BEAT_CATEGORIES,
    CLASSIFY_KEY_ENVS,
    CLASSIFY_MAX_TOKENS,
    CLASSIFY_MODEL_PREFERENCE,
    GROQ_BASE,
    GROQ_DETAIL_MAX_TOKENS,
    GROQ_MAX_TOKENS,
    GROQ_PASS_GAP_SECONDS,
    GROQ_TPM_LIMIT,
    GROQ_UA,
    GROUP_INPUT_MAX,
    MODEL_PREFERENCE,
    TPM_BUDGET,
)

from .util import (
    _messages_tokens,
    http_get,
)

from .hindi import (
    _ai_str,
    _ai_str_list,
    _hindi_point_label,
)

from .clustering import (
    cluster_sources,
)

from .archive import (
    _arc_sample,
)

from .selection import (
    lead_signals,
    order_secondary,
)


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
    `reasoning_effort: low`, which groq_editor sends only to models that accept it. Falls back to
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
def _classify_messages(headlines: list[str], signals: list[dict] | None = None) -> list[dict]:
    """Messages for the lead pick. English and terse on purpose: this is an internal judgement, never
    page content, and English tokenises a fraction of what the Hindi prompt costs.

    `signals` (one dict per headline, from lead_signals) lets the model ORDER the stories that pass
    the gate by how alive each one is. It no longer carries lead history: asking the model to also
    decide rotation gave that decision two owners and it was never the model's — see lead_signals.
    Omitted, the prompt degrades to the pure accountability question.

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
            "Rank the stories that passed the gate by which is most ALIVE right now. You are not "
            "being asked whether the page has run a story before: rotation is decided after you "
            "answer, so pick on the merits and let it be enforced."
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
    the ONE event to lead. Returns (lead_index, groups, beat).

    lead_index: index into `candidates` of the story that should LEAD the page right now, or -1.

    This is the editor, not just a topic classifier. Given `archive` and `now` it also sees how alive
    each candidate is (lead_signals: freshness, breadth, whether coverage is still arriving) and
    orders the beat stories by that.

    It does NOT decide rotation. It was given that job — and the lead stamps to do it with — and did
    not do it: four consecutive llama runs answered `#0`, and on 2 Aug gpt-oss re-picked a story that
    had led 3.4h earlier with zero new reports. build() now feeds the pick to rotate_lead(), which
    can refuse it, so this returns a PREFERENCE rather than a verdict.

    Failure of any kind returns -1, and rotate_lead simply ranks on coverage instead — which is also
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
    # A repeat used to be logged here, because nothing prevented one. rotate_lead() now refuses it and
    # prints WHY ("top story has led for 7.0h (cap 6h) — looking for another"), so a second line here
    # would only be a quieter duplicate of the decision that actually gets made.
    return idx, groups, beat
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
