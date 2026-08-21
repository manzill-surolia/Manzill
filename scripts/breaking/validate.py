"""Anti-fabrication validation of the writer pass.

The prompt asks the model to stay inside the evidence. This module is what makes
that stick, because prompting alone does not: every generated claim is checked
against the text of the sources it cites, and anything unsupported is dropped
before it can be rendered.

The checks, in order of how much they matter:

1. **Citations.** A fact or development with no usable `evidence_ids` is not a
   report, it is a guess. Dropped.
2. **Numbers.** Every digit run in a generated claim must appear in the evidence
   it cites. This is the single highest-value check — casualty counts, rupee
   amounts, section numbers and dates are exactly what a model invents most
   confidently and what does the most damage when wrong.
3. **Attribution.** An allegation without an attributing phrase in the same
   sentence is the defamation risk. One unattributed allegation rejects the
   whole response rather than being patched, because if the model is asserting
   in one place it is probably asserting elsewhere too.
4. **Questions stay questions.** The accountability section carries the page's
   editorial charge, and it is safe precisely because it interrogates rather
   than asserts. A declarative sentence in that list is dropped.
5. **Yield.** If enough of a response has been dropped, what is left is not
   trustworthy either. Reject and keep the previous page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config
from .hindi import clean_title, enforce_hindi, is_allowed_label, is_hindi_only
from .util import digits, normalize, to_ist, truncate

_SENTENCE_SPLIT = re.compile(r"(?<=[।?!])\s+|\n+")

# Small numbers are ambiguous ("दो-तीन दिन", "एक साल") and appear in ordinary
# prose without being claims. Guarding them produces false drops.
_TRIVIAL_NUMBERS = {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10",
                    "11", "12", "20", "24", "100"}

_AMOUNT_RE = re.compile(r"₹|रुपये|रुपए|करोड़|लाख|हज़ार|हजार|प्रतिशत|फ़ीसदी|फीसदी|%")


@dataclass
class Report:
    """What validation did, so the run can log and decide."""
    kept: int = 0
    dropped: int = 0
    reasons: list[str] = field(default_factory=list)
    fatal: str = ""
    # The offending sentence in FULL, when `fatal` came from the attribution
    # guard. `fatal` truncates it to 120 chars for the one-line log, which cuts
    # off exactly the verb that decides whether _attributed_by_subject matches —
    # so the untruncated text is kept here for the retry prompt and the log.
    unattributed: str = ""
    # Same idea for the number guard. "uncited number (3)" on its own cannot
    # distinguish a writer inventing a figure from a real one the matcher could
    # not find in the source — 3 is even on the trivial-number allowlist, so it
    # can only have been rejected under the strict amount rule. Two rejections
    # in one morning were undiagnosable for exactly this reason: the sentence
    # was never logged.
    uncited: str = ""

    def drop(self, reason: str) -> None:
        self.dropped += 1
        if len(self.reasons) < 12:
            self.reasons.append(reason)

    def keep(self) -> None:
        self.kept += 1

    @property
    def drop_ratio(self) -> float:
        total = self.kept + self.dropped
        return self.dropped / total if total else 0.0

    def summary(self) -> str:
        if self.fatal:
            return f"REJECTED — {self.fatal}"
        return (f"kept {self.kept}, dropped {self.dropped} "
                f"({self.drop_ratio:.0%})"
                + (f" — {'; '.join(self.reasons[:4])}" if self.reasons else ""))


def _evidence_text(ids, evidence) -> str:
    parts = []
    for index in ids:
        if isinstance(index, bool) or not isinstance(index, int):
            continue
        if 0 <= index < len(evidence):
            item = evidence[index]
            parts.append(f"{item.title} {item.summary} {item.outlet}")
            if item.published:
                ist = to_ist(item.published)
                # Only the calendar values a legitimate date reference would
                # use. Deliberately NOT the full timestamp: pulling in
                # HH:MM:SS would bless almost every two-digit number as
                # "supported" and quietly gut the number guard.
                parts.append(f"{ist.day} {ist.month} {ist.year}")
    return " ".join(parts)


def _valid_ids(ids, evidence) -> list[int]:
    out = []
    for index in ids or []:
        if isinstance(index, bool) or not isinstance(index, int):
            continue
        if 0 <= index < len(evidence) and index not in out:
            out.append(index)
    return out


def _numbers_supported(text: str, source: str, *, strict: bool = False) -> str | None:
    """Return the first unsupported number, or None when all check out."""
    supported = set(digits(source))
    for number in digits(text):
        if number in supported:
            continue
        if not strict and number in _TRIVIAL_NUMBERS:
            continue
        return number
    return None


def _sentence_with(text: str, number: str) -> str:
    """The one sentence of `text` carrying `number`.

    The write-up is 120-180 words; logging all of it to show one bad figure
    buries the finding. Splitting on Devanagari danda as well as the full stop,
    because the writer uses both.
    """
    for sentence in re.split(r"(?<=[।.?])\s+", text):
        if number in sentence:
            return sentence.strip()
    return ""


def unsupported_claim(text: str, source: str) -> str | None:
    """First number in `text` that its cited sources do not support.

    Amounts are checked **strictly**: "12 करोड़" is a claim about public money
    even though 12 is a small, ordinary-looking number, so the trivial-number
    allowance that keeps "दो-तीन दिन" from being flagged must not apply once a
    currency or scale word is in the sentence. Getting this wrong is how an
    invented embezzlement figure reaches the page.
    """
    return _numbers_supported(text, source, strict=bool(_AMOUNT_RE.search(text)))


def _attributed_by_subject(sentence: str) -> bool:
    """True when a named public body is the actor of an official act.

    "एसीबी ने … रिश्वत लेते गिरफ्तार किया" reports what an agency did. The agency
    is the source, so the sentence carries no relay phrase and never will — yet it
    contains an offence word, which is what made the guard reject it. Order is
    checked, not just co-occurrence: the body has to come before the "ने" that
    governs the act, so it is the one acting rather than the one being acted upon.
    """
    for body in config.ATTRIBUTING_BODIES:
        start = sentence.find(body)
        if start < 0:
            continue
        agent = sentence.find("ने", start + len(body))
        if agent < 0:
            continue
        if any(act in sentence[agent:] for act in config.ACTION_MARKERS):
            return True
    return False


def has_attribution(sentence: str) -> bool:
    """Either form: the claim is relayed from a source, or a named public body is
    reported doing something. Anything else asserting wrongdoing is the page
    speaking in its own voice, which is the case this guard exists to stop."""
    return (any(marker in sentence for marker in config.ATTRIBUTION_MARKERS)
            or _attributed_by_subject(sentence))


def is_allegation(sentence: str) -> bool:
    return any(token in sentence for token in config.ALLEGATION_TOKENS)


def check_attribution(text: str) -> str | None:
    """First unattributed allegation sentence IN FULL, or None.

    Returned whole, not truncated: the caller shortens it for the log line, and
    the retry pass has to quote the sentence back to the model verbatim. It is
    also the tail of the sentence — the verb — that decides whether
    _attributed_by_subject matches, so a clipped copy is the one thing that
    cannot be diagnosed from a run log.
    """
    for sentence in _SENTENCE_SPLIT.split(text or ""):
        sentence = sentence.strip()
        if len(sentence) < 12:
            continue
        if is_allegation(sentence) and not has_attribution(sentence):
            return sentence
    return None


def clean_items(raw, evidence, report: Report, *, kind: str) -> list[dict]:
    """Validate key_facts / developments. Returns the survivors."""
    out: list[dict] = []
    seen: set[str] = set()
    for entry in raw or []:
        if isinstance(entry, str):
            entry = {"text": entry, "evidence_ids": []}
        if not isinstance(entry, dict):
            report.drop(f"{kind}: not an object")
            continue

        text = enforce_hindi(str(entry.get("text") or "").strip())
        if len(text) < 12:
            report.drop(f"{kind}: too short")
            continue

        # A Latin run the harness could not convert — an outlet outside
        # HINDI_SOURCE, typically — is dropped here on the same terms as a card.
        # Left in, it reaches the timeline, where the publish-time guard turns it
        # into a hard failure and the page freezes for an hour.
        if not is_hindi_only(text):
            report.drop(f"{kind}: Latin survived the Hindi harness — "
                        f"{truncate(text, 60)}")
            continue

        fingerprint = normalize(text)[:70]
        if fingerprint in seen:
            report.drop(f"{kind}: duplicate")
            continue

        ids = _valid_ids(entry.get("evidence_ids"), evidence)
        if not ids:
            report.drop(f"{kind}: no usable citation — {truncate(text, 60)}")
            continue

        source = _evidence_text(ids, evidence)
        bad_number = unsupported_claim(text, source)
        if bad_number is not None:
            report.drop(f"{kind}: uncited number {bad_number} — {truncate(text, 60)}")
            continue

        item = {"text": text, "evidence_ids": ids}
        if kind == "development":
            label = str(entry.get("date_label") or "").strip()
            if not is_allowed_label(label):
                # An invented clock time is silently replaced with an honest
                # ordinal rather than dropping an otherwise good development.
                label = "जाँच के दौरान"
            item["date_label"] = label
        out.append(item)
        seen.add(fingerprint)
        report.keep()
    return out


def clean_questions(raw, report: Report) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw or []:
        text = enforce_hindi(str(entry or "").strip())
        if len(text) < 12:
            report.drop("question: too short")
            continue
        if not text.endswith("?"):
            report.drop(f"question: not interrogative — {truncate(text, 60)}")
            continue
        fingerprint = normalize(text)[:70]
        if fingerprint in seen:
            report.drop("question: duplicate")
            continue
        out.append(text)
        seen.add(fingerprint)
        report.keep()
    return out


def clean_cards(raw, evidence, report: Report, *, key: str = "title") -> list[dict]:
    """Validate sources_hi / other_stories, which carry an id and display text."""
    out: list[dict] = []
    seen: set[int] = set()
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        index = entry.get("id")
        if isinstance(index, bool) or not isinstance(index, int):
            continue
        if not (0 <= index < len(evidence)) or index in seen:
            continue
        title = enforce_hindi(str(entry.get(key) or "").strip())
        summary = enforce_hindi(str(entry.get("summary") or "").strip())
        item = evidence[index]
        source = f"{item.title} {item.summary}"

        # The summary is Hindi-or-nothing: a rewrite that carries Latin or an
        # uncited number is not shown.
        if summary and (not is_hindi_only(summary)
                        or unsupported_claim(summary, source) is not None):
            summary = ""

        # Title fallback chain, so a page never shows a Latin headline yet keeps
        # the source link wherever any Hindi text exists:
        #   model's Hindi rewrite -> the source's own headline through the
        #   harness -> the Hindi summary -> empty (pipeline then drops the card).
        if (not is_hindi_only(title)
                or unsupported_claim(title, source) is not None):
            fallback = enforce_hindi(clean_title(item.title, item.outlet))
            if is_hindi_only(fallback) and unsupported_claim(fallback, source) is None:
                title = fallback
            elif summary:
                # Promote the summary to the title and clear the description, so
                # the card is not the same sentence twice.
                title, summary = truncate(summary, 110), ""
            else:
                title = ""

        out.append({"index": index, "title": title,
                    "summary": truncate(summary, 220)})
        seen.add(index)
    return out


def validate_story(payload: dict, evidence, others, *,
                   general: bool = False) -> tuple[dict | None, Report]:
    """Full validation of a writer response.

    Returns (story, report). `story` is None when the response must be rejected
    outright and the previous page kept. In `general` (filler) mode the
    developments floor is relaxed — a single fresh event need not have a
    multi-step arc — but every anti-fabrication guard (numbers, attribution)
    stays fully on.
    """
    report = Report()
    if not isinstance(payload, dict):
        report.fatal = "response was not a JSON object"
        return None, report

    corpus = list(evidence) + list(others)

    headline = enforce_hindi(str(payload.get("lead_headline") or "").strip())
    analysis = enforce_hindi(str(payload.get("analysis") or "").strip())
    if len(headline) < 12:
        report.fatal = "no usable headline"
        return None, report
    if len(analysis) < 80:
        report.fatal = "write-up too short to publish"
        return None, report

    # The headline and the write-up are the two places a fabricated number does
    # the most damage, so they are checked against the whole evidence set.
    whole = _evidence_text(range(len(evidence)), evidence)
    bad = unsupported_claim(headline, whole)
    if bad is not None:
        report.uncited = headline
        report.fatal = f"headline asserts an uncited number ({bad})"
        return None, report
    bad = unsupported_claim(analysis, whole)
    if bad is not None:
        report.uncited = _sentence_with(analysis, bad) or analysis
        report.fatal = f"write-up asserts an uncited number ({bad})"
        return None, report

    unattributed = check_attribution(analysis)
    if unattributed:
        report.unattributed = unattributed
        report.fatal = f"unattributed allegation — “{truncate(unattributed, 120)}”"
        return None, report

    facts = clean_items(payload.get("key_facts"), evidence, report, kind="fact")
    developments = clean_items(payload.get("developments"), evidence, report,
                               kind="development")
    questions = clean_questions(payload.get("accountability_questions"), report)
    sources = clean_cards(payload.get("sources_hi"), evidence, report)
    other_cards = clean_cards(payload.get("other_stories"), corpus, report,
                              key="headline")

    what_next = enforce_hindi(str(payload.get("what_next") or "").strip())
    if what_next and unsupported_claim(what_next, whole) is not None:
        what_next = ""
    if what_next and check_attribution(what_next):
        what_next = ""

    if len(facts) < config.MIN_FACTS:
        report.fatal = f"only {len(facts)} sourced facts survived"
        return None, report
    min_dev = 1 if general else config.MIN_DEVELOPMENTS
    if len(developments) < min_dev:
        report.fatal = f"only {len(developments)} sourced developments survived"
        return None, report
    if report.drop_ratio > config.MAX_DROP_RATIO:
        report.fatal = (f"{report.drop_ratio:.0%} of generated items were "
                        "unsupported")
        return None, report

    return {
        "headline": headline,
        "analysis": analysis,
        "key_facts": facts,
        "developments": developments,
        "accountability_questions": questions,
        "what_next": what_next,
        "sources": sources,
        "other_stories": [c for c in other_cards
                          if c["index"] >= len(evidence)] or other_cards,
    }, report


def merge_tail(story: dict, payload: dict | None, report: Report) -> dict:
    """Fold a tail-pass response into a story that came back truncated."""
    if not isinstance(payload, dict):
        return story
    if len(story.get("accountability_questions", [])) < config.MIN_QUESTIONS:
        questions = clean_questions(payload.get("accountability_questions"), report)
        if questions:
            story["accountability_questions"] = questions
    if not story.get("what_next"):
        what_next = enforce_hindi(str(payload.get("what_next") or "").strip())
        if what_next and not check_attribution(what_next):
            story["what_next"] = what_next
    return story


def needs_tail(story: dict) -> bool:
    return (len(story.get("accountability_questions", [])) < config.MIN_QUESTIONS
            or not story.get("what_next"))
