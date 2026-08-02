# `/breaking` — agent guide

Orientation for AI agents (and humans) working on **`manzill.com/breaking`**. Everything this page
needs lives in **this folder**. For the rest of the site, see the repo-root
[`../AGENTS.md`](../AGENTS.md).

## What this is

An **AI-generated, fully-Hindi live single-story breaking-news page** for **Jaipur**: the city's top
story right now, one at a time. Coverage is **Jaipur-only**. There is **no SUBJECT filter** — crime,
civic, courts, administration and politics are all eligible — but the lead is gated on what the story
DOES, not what it is about. Four tests:

1. **local** — the story names Jaipur (`is_local`);
2. **currently happening** — its newest article is within `FRESH_LEAD_HOURS` (20);
3. **reported by the most media players** — distinct outlet count governs the rank, recency only
   breaks ties;
4. **against the system and government — a GATE, not a ranking.** The lead must be a story that
   holds power to account; freshness and coverage only choose *among* those. **Groq pass 1 decides it**
   (`groq_pick_lead`, key `GROQ_API_KEY_2`): it reads the candidate headlines *and each one's rotation
   facts*, names the story to lead right now, and must label the accountability category it picked.
   `WATCHDOG_KEYWORDS` alone cannot do this. On 31 Jul the pool held a power cut that
   stopped hospital surgeries, police clearing citizens off a road for a VIP, an eye-infection
   outbreak after government cataract surgery and a trial frozen four months for want of a judge —
   the keyword list scored all four False, because they describe accountability by its CONSEQUENCE
   and the list only knows its vocabulary. The page led with a toll-plaza announcement.
   **No tenure cap, cooldown or outlet ceiling overrides the editor's pick** —
   `WATCHDOG_AI_OVERRIDE_OUTLETS` and `WATCHDOG_OVERRIDE_RATIO` (3x) now apply only on the no-AI
   fallback path. The one thing that *can* reject a pick is the gate itself: a `beat` of `"none"` or
   an unrecognised category (see `BEAT_CATEGORIES`). **The call failing is safe**: `rotate_lead` and
   the keyword list decide instead, exactly as before the editor existed.
   Corporate PR (`is_press_release` — appointments, launches, awards) never leads or fills a card.

Coverage breadth answers "what is being talked about most", which is not "what matters most" — a
₹1 lakh ACB bribery trap on an ADM's PA carried two outlets against a domestic murder's three and sat
in the secondary pool while the murder led. That is the whole reason for test 4.

**Groq keys.** `GROQ_API_KEY` writes the page; `GROQ_API_KEY_2` (falling back to `GROQ_API_KEY_3`)
runs the classifier. Keys from the SAME Groq org **share the one 8000 TPM cap** — a second key is
extra headroom only when it belongs to a separate Groq account. The generator does not care either
way: the three passes are **paced a minute apart** (`GROQ_PASS_GAP_SECONDS`), so each gets its own
window and none has to be shrunk to fit alongside another. `check_tpm.py` prices all three separately
against the cap and fails if any one exceeds it. (An earlier design reserved the classifier's tokens
out of the write-up's budget and cut `GROQ_MAX_TOKENS` to 4000; pacing replaced it and the write-up
went back to 4500.)

Then, inside the winning story, the AI reads its sources: **if one challenges the government or the
system** (delay, cost, failure, criticism, protest), that source's **angle and tone** lead the
headline and the opening paragraph and its card goes first under स्रोत; **otherwise the story is
written as most outlets reported it.** Coverage breadth is counted **per event**, not per cluster
(see `merge_events`). On a day with no fresh Jaipur story the last page is kept. The page is
**bot-committed** by a GitHub Actions cron; do **not** hand-edit `index.html` (it is overwritten each
run). Full spec + operator guide: [`breaking-news.md`](breaking-news.md).

> A hard **political gate** used to govern the lead (`is_political`/`filter_political`,
> `POLITICAL_KEYWORDS`). It was removed: it cut ~106 Jaipur clusters to ONE on an ordinary day, and a
> one-story race cannot rotate, so the page camped on a single headline for a day and a half.
> `WATCHDOG_KEYWORDS` is **not** its replacement — it is a fallback signal, and it drops nothing from
> the pool. The gate that does exist (test 4) is applied by the AI editor to the LEAD only; every
> Jaipur story stays in the running for यह भी ब्रेकिंग whatever its subject.

## Files in this folder

| Path | What it is |
|------|-----------|
| `build_breaking_news.py` | **Entry point and pipeline**: `build()`, the manual pin (`load_override`/`_force_lead`), web enrichment (`enrich_lead`) and the one-off `--heal-archive`. Re-exports every name in `newsgen/`, so this is still the only file a caller needs to import. |
| `newsgen/` | The generator in one-way layers — see below. Was one 4,600-line file until the split. |
| `snapshot.py` | Copies the live `index.html` into a dated archive folder (`breaking/2026/07/20/`) for the daily 12:00 IST snapshot. |
| `page_contract.py` | The **page contract** — what a renderable page must look like, section by section. Run by `render()` before writing and by `check_page.py` in CI. See "The page contract" below. |
| `check_page.py` | CI gate: re-checks the written `index.html` against `page_contract`. |
| `test_page_contract.py` | Unit tests for the contract and the Hindi sanitiser (`python -m unittest discover -s breaking -p 'test_*.py'`). |
| `test_selection.py` | Unit tests for the beat, same-event merging and lead rotation (same runner). |
| `check_tpm.py` | Groq TPM budget checker — prices all THREE passes separately against the 8000 cap; run before shipping any prompt change. |
| `breaking-news.md` | Full spec + operator guide. |
| `breaking-benchmark.md` | The golden "good-to-follow" worked example (a single lead story's chronology) + the standards the output must match. |
| `breaking-cases.json` | The same two use cases in machine-readable form (a **reference**, not runtime-injected). |
| `index.html` | The rendered page (**bot-committed** — do not hand-edit). |
| `<YYYY>/<MM>/<DD>/index.html` | Daily archive snapshots (e.g. `2026/07/20/`) — static copies of the live page, published at 12:00 IST. |
| `rss.xml`, `sitemap.xml`, `favicon.svg` | Hindi RSS feed, news sitemap, Hawa Mahal favicon. |
| `data/state.json`, `data/archive.json`, `data/override.json` | Last-render state (+ `render_version` gate), rolling 30-day story archive, optional manual pin. |

### `newsgen/` — the layers

Every arrow points one way; there are no cycles, so a module can only ever be broken by something
below it.

```
config → util → hindi → feeds → clustering → archive → selection → groq → render
```

| Module | Owns |
|--------|------|
| `config.py` | Every tunable constant, feed query and keyword list. Nothing that acts. |
| `util.py` | Time, text and HTTP primitives (`now_utc`, `normalize`, `keywords`, `jaccard`, `http_get`). |
| `hindi.py` | Devanagari output: `to_hindi()`, outlet names, Hindi dates. |
| `feeds.py` | Google News RSS → deduped feed items. |
| `clustering.py` | Items → stories, scoring, and "are these two clusters one event?". |
| `archive.py` | The rolling 30-day memory, plus `state.json` load/save. |
| `selection.py` | Which story leads: candidate gates, beat ordering, and **lead rotation**. |
| `groq.py` | All three Groq passes, their prompts and their pacing. |
| `render.py` | `index.html`, `rss.xml`, the news sitemap, and the page template. |

Two things to know before editing:

- **`breaking/` is never on `sys.path`.** Everything here is loaded by path with
  `spec_from_file_location` from whatever cwd CI runs in, so `build_breaking_news.py` bootstraps the
  package from `__file__` (never cwd) before importing it. Don't replace that with a plain import.
- **Patch the module that OWNS a name, not the re-export.** `from newsgen.groq import classify_model`
  binds the name in `build_breaking_news` only; `groq_editor()` resolves it in *its* globals. Tests
  therefore write to `newsgen.groq.classify_model` / `newsgen.render.OUT_HTML` and read through
  either. Getting this wrong fails loudly (a test that patched `OUT_HTML` on the wrong module wrote
  to the real `index.html`).

## How it builds & deploys

`build_breaking_news.py` → `../.github/workflows/breaking-news.yml` (cron `7 */2 * * *` — every two
hours, 12 runs/day — plus manual dispatch. Minute 7 rather than :00 because GitHub drops most
scheduled runs queued at the contended `:00/:20/:40` slots; expect runs to slip, and see "The cost"
below for why the cadence is two-hourly.)
The page is a **single-story news desk for Jaipur**: it covers ONE story at a time — the top fresh
Jaipur story of the day, on any subject. Flow: fetch Google News RSS (Jaipur queries + wider-window
backfill) → **drop digest/roundup items** (`is_roundup`,
so unrelated stories never merge into one headline) → cluster → keep **Jaipur** stories (`is_local`,
exactly `is_jaipur`) → **merge the clusters that are one event** (`merge_events`, so coverage breadth
is counted per event) → pick a single fresh **lead** (`apply_lead`: the **most-covered** fresh,
non-ceremonial cluster, watchdog news first — distinct source count governs, recency breaks ties) →
**the editor picks the lead** (`groq_pick_lead`, see below), falling back to `rotate_lead` when there
is no AI. **Negativity
is NOT decided by a keyword list** (the old `is_negative`/`NEGATIVE_KEYWORDS` selector was removed):
the AI reads the chosen story's sources and, **when one of them challenges the government/system**
(delay/cost/criticism/failure/protest), **adopts that source's angle and tone** for the headline and
the opening paragraph, returns its `lead_source_index` so its स्रोत card leads, and fills the
"जवाबदेही के सवाल" critique. When no source does, the story is written **as most outlets reported
it** → **web-enrich**: search related coverage of that one story and fold it
in (`enrich_lead`, which accepts only same-event articles) → archive **every** story's multi-day arc (rolling 30 days) → call **Groq** for a
Hindi write-up with a rich, **multi-step, sourced** timeline — a generic story arc (पृष्ठभूमि →
घटना → कार्रवाई → आधिकारिक प्रतिक्रिया → प्रतिक्रियाएँ → आगे) as 2–3 sentence dated/relative-labelled
steps, not one-liners; a single-source scoop is padded from its own `key_facts`/`what_next` to
`MIN_TIMELINE_STEPS` (`ensure_timeline_depth`) so the timeline is **never a lone entry** — no
fabricated times/facts → render `index.html` (+ RSS + news sitemap), commit only on change. A story
stays eligible to lead for `FRESH_LEAD_HOURS` (20) so a day-old one-off ages out, and the "feed
unchanged → skip" gate is overridden once the page is older than `MAX_STALE_HOURS` (3) so it never
freezes on a stale lead.

**THE EDITOR PICKS THE LEAD (`groq_pick_lead`) — and nothing mechanical overrides it.** Pass 1 is not
a topic classifier any more. It sees every cluster that could legitimately lead (all the gates below
have already run) plus each one's rotation facts from `lead_signals()` — `age_h`, `outlets`,
`new_6h`, `new_since_led`, `led_h_ago`, `held_h` — and answers both questions at once: which story
holds power to account, *and* should it lead right now. Its choice is final: no tenure cap, no
cooldown, no outlet-count ceiling. This was a deliberate call by the site owner, made against the
alternative of a 12h backstop.

**THE BEAT IS A GATE, NOT A TIEBREAK — and the prompt's ORDER is load-bearing.** The first version to
carry rotation signals gave accountability one paragraph and freshness five sentences, called `new_6h`
"the strongest signal", and closed with *"pick the freshest story that fits the beat, so the page keeps
changing"*. The model obeyed the loudest instruction and echoed the wording straight back: on 31 Jul
and 1 Aug it answered **"Fresh watchdog story"** and **"Fresh developing story"**, and led the page
with a party's internal civic-poll strategy meeting while students occupied a water tank over
cancelled union elections and police hauled them down. Campaign planning is the exact opposite of
holding power to account.

The prompt now runs **STEP 1 (the gate)** before any signal is mentioned, and the signals are
explicitly *"ONLY to choose between the stories that already passed the gate"*. The gate is worded in
the site owner's own terms — *"decide which ones are AGAINST THE SYSTEM AND GOVERNMENT, locally in
Jaipur"* — and a test asserts that exact phrase, because softening it back into passive institutional
language is how the beat got diluted the first time. **If you edit this prompt, keep the gate first
and keep freshness subordinate to it.**

**The gate is enforced in code, not just prose.** The editor must return a `beat` category from
`BEAT_CATEGORIES`; `"none"` or anything unrecognised means it has admitted the story is not
accountability news, so `groq_pick_lead` rejects the pick and the page falls back to the most-reported
story. Prose alone was not enough — the previous prompt already asked for the beat and still returned
the party meeting, because nothing checked. The category is logged
(`lead editor: #3 [negligence] — …`) so picks can be audited from the run log.

`new_6h` (reports filed in the last six hours) is the stand-in for "what is most searched". There is
no search-volume feed anywhere in this pipeline and Google News RSS carries none; coverage
**acceleration** is the observable that actually tracks a story blowing up. Don't add a Google Trends
dependency without re-reading that trade-off.

**Nothing now prevents a frozen page — so it has to be visible.** When the editor re-picks a story
that already led, the run logs `this story already led Nh ago (M new report(s) since)`. That line is
the only warning you get, and it is how the camping was caught: four consecutive runs answered `#0`
— always the top-scored candidate — on stories that had led 0.7h, 3.5h, 2.2h and 2.0h earlier with
**zero** new reports. On 1 Aug that held the front page for four hours.

**That is why pass 1 runs on the REASONER** (`CLASSIFY_MODEL_PREFERENCE[0]` = `openai/gpt-oss-120b`).
The instruct model was chosen when this call was a one-line topic classification; weighing a gate
against six rotation signals is different work, and it demonstrably read the signals without acting
on them. `reasoning_effort: low` answers the original objection (thinking ate the ceiling, no JSON
came back), and pass 1 is the FIRST call of a run so it never waits for a pacing window — the swap
costs no Actions minutes. If camping returns on the reasoner, the prompt is next, not a mechanical cap.

**The gate's target must be the STATE.** `citizen_demand` without that qualifier is a hole: on
1 Aug 17:11 the page led with students demanding an FIR over a film star's remarks, correctly
labelled `citizen_demand` by the letter of the definition and holding no power to account at all.
The prompt now asks explicitly whether a government, public body or official is being held to
account, and names "a row over a public figure's remarks" as out of scope.

**`rotate_lead` is now the NO-AI fallback only.** `--no-ai`, no classifier key, or a failed/unreadable
call, and the mechanical rotation below decides — because otherwise those runs have nothing at all to
stop the most-covered story renewing its own freshness forever. Left unbounded the Metro Phase-2 story
led for **29 hours straight** with only its wording changing. On that path a story may hold the top
slot for at most `LEAD_MAX_HOURS` (6) of **wall-clock** time (not runs — the cron is throttled hard),
after which the next eligible cluster is promoted; a demoted story then waits `LEAD_COOLDOWN_HOURS`
(6) before it may lead again. If *every* candidate is capped or cooling down the current lead is kept
— a repeated headline beats a blank page.

**The Hindi edition is SOURCE-SIDE ONLY (`GNEWS_HI` / `HINDI_QUERIES` / `hindi_only`).** `GNEWS` is
`ceid=IN:en` — Google News's **English** edition and nothing else. That single parameter is why दैनिक
भास्कर, राजस्थान पत्रिका and अमर उजाला had never once appeared on this page: `HINDI_SOURCE` has mapped
them all along, but the feed could not return them. (The only "Bhaskar" in the whole archive is
`Bhaskar English`.) `GNEWS_HI` adds the `IN:hi` edition with **Devanagari** queries — an English query
against it returns little, because that edition indexes what those outlets actually publish.

**This is a LOCAL page — the Hindi press is PRIORITIZED, not barred.** A cluster whose every item is
Devanagari is `hindi_only` (judged by SCRIPT, `_is_devanagari_title`). It used to be barred from the
lead because a Hindi headline and its English twin share almost no tokens, so
`merge_events`/`_headlines_link` could not fold them and the story would lead twice. **Pass-1 LLM
grouping now matches them cross-script** (it reads both scripts), so:

- `group_input` shows the editor the local Hindi press ALONGSIDE the English candidates (`lead_candidates`
  still bars `hindi_only` pre-editor). The STEP-3 prompt tells it to put a Hindi headline and its English
  twin in the SAME group by meaning. `merge_by_groups` folds them into ONE event that carries both
  scripts' sources — so a locally-covered event out-covers a wire-only one, and भास्कर/पत्रिका appear as
  the lead's स्रोत.
- The `hindi_only` lead-bar is **lifted only when the editor SAW the cluster** (`editor_saw`, set in
  `build()` once a grouping is returned): pass 1 checked it for a twin and either folded it or found
  none, so a merged event (no longer `hindi_only`) or a pure-Hindi local story can lead **without
  double-running**. `arc_sources` puts the local outlets' cards first; `LOCAL_HINDI_BONUS` breaks exact
  coverage ties toward locally-covered events (never overturns coverage or the accountability gate).

**Double-run safety.** The merge itself is the protection — grouped twins become one survivor carrying
both scripts, nothing to duplicate. Two guards catch the residual: `lead_candidates` keeps the bar on
the **no-AI / no-key / failed-call** path (no `editor_saw` → `hindi_only` barred, since token merge
can't match cross-script), and `order_secondary` drops the lead's twin by the editor's `event_group`
label (token `same_event` fails cross-script). The only irreducible residual is an editor MISS (twins
wrongly split) → one duplicated **secondary** card, never a duplicated front page — the tolerance the
secondary pool already accepts.

Four things had to change for Devanagari to survive at all, and all of them were found by replaying
the pipeline, not by reading it:

1. `normalize()` keeps `[ऀ-ॿ]`. It used to strip to `[a-z0-9 ]`, so a Hindi headline normalized to
   the **empty string** — `gather_items()` dropped every one on its `if not key` guard.
2. `JAIPUR_TERMS` contains `जयपुर`. The locality gate reads normalized text, so without it
   `filter_local()` deleted every Hindi cluster.
3. `STOPWORDS` and `GENERIC_TERMS` both carry Devanagari entries. They are the tokens any two Hindi
   headlines share, i.e. exactly how a threshold welds unrelated stories: the first live Hindi run
   shipped without them and published a **52-outlet "event"** that was a hunger strike, a murder over
   eggs, a car crash, an exam scam and an infanticide chained by single-linkage — the स्रोत cards
   under the NSUI headline were five different stories. They are load-bearing today, but see the
   warning below: **do not grow them further.**
4. `HINDI_SOURCE` carries the outlets' DOMAIN spellings (`bhaskar.com`, `bhaskardigital.com`), which
   is how the Hindi edition names them; the squash fallback cannot reach those on its own.

**A row must not become an attractor (`ARCHIVE_LINK_POINTS`, `split_drifted_stories`).** A cluster
joined an archived row by sharing 2 distinctive terms with **any one** of its points — so every point
a row gained widened the net that caught the next. Row `ddcee664da29` reached 20 points across four
unrelated events (an NSUI hunger strike, the Gurugram–Jaipur toll plaza, a peon-recruitment demand, a
party's poll strategy) and the lead inherited all of them: the स्रोत cards under one headline pointed
at four different stories. Two defences, and you need both:

- **Bound the surface.** `matching_stories` links against a row's newest `ARCHIVE_LINK_POINTS` (8)
  points only, so a row is matched on what the story IS NOW rather than everything it has drifted
  through, and cannot grow its own catchment.
- **Heal what already drifted.** `split_drifted_stories()` runs once per build, after
  `dedupe_stories()` and before ingest, splitting any row whose points form more than one event under
  the current rule. The largest event keeps the row's id and lead stamps; the rest become new rows
  with none, which is the truthful record. On the live archive it split 6 rows into 17 and the NSUI
  row went from 20 mixed points to 13 that are all the protest.

> **Do not fix this class of bug by growing a word list.** `GENERIC_TERMS` already carries the cost of
> that approach in two scripts. Two language-agnostic replacements were measured against every weld
> the live page actually shipped and BOTH failed: document frequency puts `nsui` and `court` at the
> same value, and an IDF sum scores the false pairs 14.1/21.2 against true pairs 16.0/24.7/23.4 —
> overlapping ranges. The route that actually retires the lists is to have **pass 1 group the
> same-story headlines** in the call it already makes; the model knows "police" and "election" are
> generic vocabulary.
>
> **This is now the primary path (`groq_editor`/`merge_by_groups`).** Pass 1 runs BEFORE the merge, on
> the RAW candidate clusters, and returns an event `groups` partition alongside the lead pick.
> `merge_by_groups()` folds by that partition — the model's verdict decides both ways, so two Devanagari
> stories that share only `{मांग, छात्राओं}` are NOT welded, and two wordings of one event ARE merged
> even when the tokens miss. Points are tagged with their event at ingest (`ingest_cluster`); the arc
> filter and `split_drifted_stories` key on that tag, with `_headlines_link` kept as the deterministic
> **fallback** for `--no-ai`, a missing key, a failed call, or an untagged legacy point — so "the call
> failing is safe" still holds. Rows welded before tagging existed are repaired once by
> `build_breaking_news.py --heal-archive` (needs a classifier key), which LLM-groups each row's points,
> tags them, and splits the drifted rows; ingest keeps rows coherent thereafter.

**Multi-day stories get a shorter cooldown, never a longer tenure.** A story out-covering its best
rival by `LEAD_DOMINANT_RATIO` (1.5x distinct outlets) rests only `LEAD_DOMINANT_COOLDOWN_HOURS` (2)
instead of 6, so a genuine multi-day event reclaims the top slot quickly — roughly 75% of the front
page rather than 50% — while the page still visibly changes at least every 6h. **Extending tenure for
a dominant story was tried and rejected:** it re-admits the original bug. Metro carried 12 distinct
outlets against a next-best of 5, so it would have qualified and camped for two more days. Its 13
articles all cover ONE event (the 22 Jul groundbreaking), the last two being slow outlets re-reporting
it on 28 Jul. A staleness guard keyed on `headline_iso` does not catch that either — that stamp is
article *publication* time, not evidence new facts emerged, so a trailing re-report is
indistinguishable from a real development. Coverage breadth measures how re-reportable an event is,
not how much is still happening; separating the two would need event dates the feeds don't carry. So
dominance is trusted only with the bounded decision (how fast may this return?), where a wrong answer
costs hours of share instead of days of a frozen page.
Story identity for these stamps (`led_since`, `last_led`, set by `mark_lead`) comes from the
**archive match**, never `cluster_id()`: state is wiped at IST midnight, and
`cluster_id` is neither stable for one story nor unique across stories. A manual pin is exempt.

**The cap is judged per EVENT, not per archive row — this is what makes it work at all.** The 30 Jul
NSUI water-tank protest occupied **five** archive rows (pairwise keyword overlap 0.11–0.33, all under
`ARCHIVE_MATCH_MIN` 0.40). Only the row holding `led_since` was ever blocked; the other four had never
led, so `lead_block_reason` answered "brand-new story — never blocked" and the same news retook the
front page under a different identity. It led for **9 hours** with a 6-hour cap in force. So
`rotate_lead` blocks on `event_block_reason(matching_stories(...))` — the strictest verdict across
**every** row of the event — and `mark_lead` stamps them all, so an event cools down as a whole.
Two more parts of the same fix:

- **A demoted story's rest starts at the demotion.** `last_led` is the last run that re-published it,
  and runs land hours apart, so a story live on the page until this very run already read as rested
  (demoted at 16:40 having last led at 13:28, its 2h dominant cooldown was "already served") and came
  straight back on the next run. `mark_lead` now stamps `last_led = now` on whatever it demotes.
- **Rotation only considers clusters that could actually lead** (`lead_candidates`, the same gate
  `apply_lead` uses). It used to scan the whole ranked list; promoting a stale cluster then made
  `build()` abort before publishing anything — no new page *and* no अंतिम जाँच heartbeat.

**One story means one story — `distinctive()` and `GENERIC_TERMS`.** On 30 Jul the page led with a
hospital infanticide and a hotel liquor-bill killing **welded into one story**: five source cards and
one interleaved timeline, with the AI narrating "दो अलग-अलग हत्या मामलों" under a single headline. The
weld came from `enrich_lead`, which kept any fetched article sharing 2 of the lead's five *longest*
words — for that lead, `{allegedly, strangled, arrested, hospital, newborn}`, and a hotel strangling
shares two. So every same-story test now counts only **distinctive** terms: `GENERIC_TERMS` strikes
out the vocabulary any Jaipur story could use (police, arrested, protest, crore, lathi, charge…) plus
bare numbers, and the three tests that ask "is this the same story?" — `merge_events`, `enrich_lead`'s
acceptance filter, and the timeline's archive fold — all go through `_headlines_link` at the one
threshold `EVENT_MIN_SHARED` (2). Measured on the real headlines: same-story pairs share 2–5
distinctive terms, unrelated pairs 0–1, and the threshold sits in that gap.
**Deriving the generic list from the archive was tried and rejected** — counting how many archived
stories a term appears in is circular, because the NSUI protest held five rows and so made "nsui",
"tank" and "water" look common, breaking the merge the filter exists to enable.

**Headline stability.** While the lead is unchanged the AI re-translates its headline every run (one
groundbreaking became "ग्राउंडब्रेकिंग" → "भूस्खलन" → "शिलान्यास" → "निर्माण कार्य शुरू"), which reads
as churn and misdates **अंतिम अपडेट**. The published wording is therefore held until a **strictly newer
development** is reported (`headline`/`headline_iso` on the archive story). Note the test is factual,
not textual: comparing the two headlines cannot work — across the observed Metro headlines consecutive
rewords scored 0.10–0.71 keyword overlap while a genuinely *different* story scored 0.17, so the ranges
overlap and no similarity threshold separates them. A skipped run is **not** a no-op: it still re-renders and commits a
refreshed `last_checked`, so the page carries **two** stamps — **अंतिम अपडेट** (when the story last
changed) and **अंतिम जाँच** (when the bot last looked, shown only when it is newer). Without that a
quiet news hour plus a dropped cron made a healthy page look dead for 4h+. On a day with no fresh
Jaipur story at all the **last page is kept** rather than headlining a stale item. Only
genuinely-sourced stories are ranked up; the AI never fabricates (`CEREMONIAL_KEYWORDS` and
`ROUNDUP_MARKERS` are top-of-file config; there is **no** topic keyword list and **no** hardcoded
"negative" list — the AI judges the angle).

**Voice = hard breaking-news, balanced:** the lead article opens with the newest development
(inverted pyramid) and reports facts through **attributed** claims/demands ("पुलिस के अनुसार", "विपक्ष
ने कहा") — factual and sensation-free, never the outlet's own opinion, and no taking-sides for or
against any party/authority. Ceremonial/feel-good items (`is_ceremonial`) are kept out of the lead
slot so a felicitation photo-op never leads over a real breaking story — unless the item carries a
`SERIOUS_WORDS` incident (a stampede/clash *at* a rally is not treated as feel-good). The secondary
"यह भी ब्रेकिंग" pool is the day's other fresh stories, most-covered first, with **same-event repeats
of the lead dropped** (`order_secondary`) — 8 of the 10 cards on the 30 Jul page were the lead's own
protest, because clustering had split it and nothing checked the pool against the headline.

**Fourth-pillar critique ("जवाबदेही के सवाल").** Every lead carries an accent-styled
accountability section (the AI `accountability_questions` array; render → `{{POLICE}}`, formerly the
police-only card). When the coverage already criticises the government the AI summarises it
**attributed**; when it doesn't, the AI raises the accountability questions the facts invite —
*delay/compensation/proportionality of force/who is accountable/who benefits/why civic rights or
heritage are ignored*. Hard rules baked into the prompt: **questions/analysis only, grounded in the
reported facts, institution-level, never a fabricated fact/figure or an accusation of a crime against
a named private individual.** The card shows a "उपलब्ध तथ्यों पर आधारित विश्लेषणात्मक सवाल" disclaimer
so it reads as analysis, not reportage; the hard-news body stays factual and attributed. Beyond the
card, the **`lead_headline` and opening paragraph themselves lead with the accountability angle** when
the story's sources carry one (delay/cost/criticism/failure) instead of the govt's ceremony framing —
AI-judged from the sources, **no keyword list**.

**Timeline = the lead story's own chronology ("घटनाक्रम").** There is ONE mode: the timeline is
always the developing lead story's own arc, built from the **enriched lead cluster's own articles**
(`_cluster_points(top)`), so the **headline and the timeline always describe the same story** — they
are generated by Groq from the same coverage. Older same-story points from the 30-day archive are
folded in only when they share ≥`ENRICH_MIN_SHARED` of the lead's distinctive title terms, so a
different activity of the same body never leaks in. A genuine one-off is padded from its own
`key_facts`/`what_next` (`ensure_timeline_depth`). The list is **descending (newest first)** and
reveals on scroll (`IntersectionObserver`). The bottom **स्रोत (Source)** cards come from the
timeline arc's own events (`arc_sources` + expanded `HINDI_SOURCE`), so the source links always match
the timeline (they fall back to the lead cluster's own sources only if the arc yields none). Target
output is the golden [`breaking-benchmark.md`](breaking-benchmark.md) (machine-readable copy in
[`breaking-cases.json`](breaking-cases.json)).

The AI's `key_facts`/`developments` arrays are defensively coerced (`_ai_str`/`_ai_str_list`) so a
malformed (nested) response never dumps raw structures onto the page. **Devanagari-only is enforced
in code**, not just prompted: `to_hindi()` (with the `ORG_HI` acronym map) strips every English
word/acronym and the model's `(analysis)`/`(lead_story)` field-name tags from all visible fields in
`_lead_from_ai`. It also strips **echoed structural labels** (`पहला पैराग्राफ —`, which the model
copies out of the `analysis` schema text) and corrects **literal-translation traps** via `TERM_HI`
(`भूस्खलन समारोह` → `शिलान्यास समारोह`; भूस्खलन is a *landslide*, not a groundbreaking). Both are
Devanagari, so the Latin-based guards never saw them — add new traps to `TERM_HI`, in the compound
form only, so a genuine landslide story can still use the word. Needs the repo secret
**`GROQ_API_KEY`** (without it, a Hindi holding page shows).

## Daily archive snapshots

`snapshot.py` → `../.github/workflows/breaking-archive.yml` (cron `30 6 * * *` = **12:00 IST** +
manual dispatch). Once a day it copies the live `breaking/index.html` into a dated folder
`breaking/<YYYY>/<MM>/<DD>/index.html` (e.g. `breaking/2026/07/20/`) and commits it, so each day's
front page stays permanently readable at a stable URL — `www.manzill.com/breaking/2026/07/20`. The
live page uses **absolute** asset paths (`/breaking/favicon.svg`, `/breaking/rss.xml`) and an
absolute canonical, so a verbatim copy renders correctly from the subfolder and its canonical
consolidates to the live `/breaking` page (the snapshot is an archive, not a duplicate to rank on its
own). Run on demand: **Actions → Breaking News Daily Snapshot → Run workflow** (optional `date` input
to backfill a slug), or `python breaking/snapshot.py --date 2026/07/20`.

## The page contract (`page_contract.py`)

Devanagari-only is enforced in code, but for a long time **nothing checked the page it produced**
beyond the पूरी खबर paragraph. That is how commits `9bff1fb`/`13776d9` published स्रोत cards headed by
a bare `:`, `: #` and `2`: `to_hindi()` strips Latin **character by character**, so a title the model
answered in English collapsed to its punctuation residue, and `if not hi: continue` never fired
because `":"` is a non-empty string. `page_contract.py` states what a renderable page looks like and
is enforced **twice from one implementation** — `render()` calls `assert_page_contract(page)` before
`OUT_HTML.write_text`, and `check_page.py` re-checks the file in CI — so the two cannot drift.

**Two severities, and the split is the design.**

- **FAIL** — structure the *renderer* controls, plus signatures of confirmed past incidents. Aborts
  before the page is written, so the last good page stays live. Rules: `TEMPLATE_TOKEN`, `HEADLINE`,
  `SECTIONS_PRESENT`, `SECTION_ORDER`, `BODY_SHAPE`, `NO_BACKSLASH`, `NO_LATIN`, `H3_DEVANAGARI`,
  `CARD_HREF`, `NO_EMPTY_ELEMENTS`, `TIMELINE_NONEMPTY`.
- **WARN** — anything that depends on how much the *model* returned, or on feed quality. Printed,
  never fatal: `SOURCE_COUNT`, `TIMELINE_DEPTH`, `PUBLISHER_COVERAGE`, `OPTIONAL_SECTION_MISSING`,
  `DUPLICATE_H3`, `SHORT_BODY`.

**A FAIL that fires on a legitimate page is worse than the bug it guards.** The workflow simply skips
its commit step, so `/breaking` quietly serves a stale story behind a red X on a cron nobody watches.
Hence: every FAIL rule was replayed against 42 committed renders + the 10 dated snapshots before being
added, and fires on none of them; volume-dependent rules are WARN *on purpose* (`SOURCE_COUNT` would
have frozen the page on commits `3bf6c4a` (1 source card) and `74f6363` (3), both good pages, and
`TIMELINE_DEPTH` would make the Groq-down holding page permanently unpublishable). `TestAntiFreeze`
locks both properties in. `H3_DEVANAGARI`'s threshold of 4 is calibrated, not guessed: across those
renders the shortest legitimate card heading is 7 Devanagari chars and the junk ones have 0.

If a rule ever does block a good page: **Actions → Breaking News Update → Run workflow →
`contract_mode: warn`** publishes that one run while you fix the rule (`BREAKING_CONTRACT_MODE=warn`
locally). Don't change the default — a warn-by-default contract is decorative. A failing run also
opens/comments a single tracking issue, so the freeze is never silent.

**Adding a rule:** put it in `check_contract`, decide its tier by the FAIL/WARN test above, add a
mutation test asserting it fires, then run the unit tests — `TestAntiFreeze` will tell you
immediately if it rejects a page that was already published.

## Editing the page

- Change `build_breaking_news.py` (it owns the HTML template, the Groq prompt, and the pipeline) and
  **bump `RENDER_VERSION`** so the next run repaints even if the feed is unchanged. Do **not**
  hand-edit `index.html` — it is overwritten by the bot.
- **Publish immediately** (don't wait for cron): **Actions → Breaking News Update → Run workflow → main**.
- The workflow commits with `git add -A breaking`; only files under `breaking/` are published.

## Three paced passes — read before touching the Groq calls

A run makes **three** Groq requests, deliberately spaced `GROQ_PASS_GAP_SECONDS` (65) apart:

| pass | what | max_tokens |
|---|---|---|
| 1 | `groq_editor` — partition the candidates into events (`groups`) AND which one leads NOW | `CLASSIFY_MAX_TOKENS` 600 |
| 2 | `groq_analyze` — headline, body, key facts, timeline | `GROQ_MAX_TOKENS` 4500 |
| 3 | `groq_detail` — जवाबदेही के सवाल, आगे क्या, स्रोत titles, यह भी ब्रेकिंग | `GROQ_DETAIL_MAX_TOKENS` 4000 |

**Why paced, not batched.** Groq's cap is tokens per MINUTE on a rolling window, and every key in
this repo is on one Groq org, so requests seconds apart share a single 8000-token budget however they
are spaced — only crossing the minute earns a fresh one. `_wait_for_fresh_window()` measures from the
last request, so a slow call counts toward the gap and the FIRST call never waits.

**Why split at all.** `openai/gpt-oss-120b` is a reasoning model: it spends output tokens thinking
before it answers. On 31 Jul the single-call schema ran out mid-answer and its last four fields —
`sources_hi`, `other_stories`, `accountability_questions`, `what_next` — never arrived, so the live
page shipped with no यह भी ब्रेकिंग, no जवाबदेही card, and स्रोत cards showing an outlet name where a
headline should be. Split, neither response has to be long. Same reasoning for `CLASSIFY_MAX_TOKENS`
being 300 and not 60: at 60 the classifier thought until the ceiling and returned HTTP 400
`json_validate_failed` with an empty `failed_generation`.

**Whatever is LAST in a schema is what goes missing.** Three runs, three times: the single-call
schema lost its final four fields; pass 3 then lost `other_stories` twice, each time returning
*valid* JSON that simply stopped early — budget pressure, not truncation, so nothing errored. Two
defences, and you need both. Order the schema so the field with the worst record comes **first**
(`other_stories`) and the cheapest to lose comes last (`what_next`); and leave real headroom —
`GROQ_DETAIL_MAX_TOKENS` went 2500 → 4000 because the reasoner's *thinking* comes out of that same
ceiling before a character of answer is written.

**`reasoning_effort` goes only to the reasoners** (`is_reasoning_model` — the `gpt-oss` family).
Groq **rejects it outright** on models that don't support it — `HTTP 400 reasoning_effort is not
supported with this model` — so it is *not* the harmless no-op an earlier comment in this repo
claimed. It was being sent to the classifier, which `classify_model()` deliberately points at a
llama **instruct** model precisely so there is no thinking phase to cap; the result was that every
classifier call 400'd for two days and the watchdog tier silently ran on `WATCHDOG_KEYWORDS` alone.
The parameter belongs on pass 3, where the reasoner competes with its own answer for tokens.
`_groq_call` retries once without `extra` on a 400 that **names it** — a tuning parameter must never
be able to cost the whole call — and that retry skips the pacing wait, because a request rejected on
its PARAMETERS never reached the model and burned no tokens.

**Read the error, not just the status.** Groq returns 400 for two different things, and treating them
alike cost the 1 Aug 13:47 page three sections: a `json_validate_failed` 400 (the model ran and
produced bad JSON) was misdiagnosed as a parameter rejection, retried with no pacing wait, and hit
`429 Limit 8000, Used 5016` — guaranteed, because those tokens were already spent. That kind of 400
happens AFTER generation, so retrying it immediately can only 429 and retrying it at all cannot help,
the same prompt having produced the bad JSON. The retry now fires only when the error text names a
key that was actually sent in `extra`.

**Pass 3 failing is not fatal.** It returns `{}` and the core page publishes without those sections —
a complete story beats a frozen page, which is what the rotation work exists for.

**The cost.** Two 65s waits turn a 27s job into ~2.6 min, and Actions bills each job rounded UP to the
whole minute. The cron is therefore `7 */2 * * *` (12 runs/day) — at most 1,080 min/month against a
3,000 Pro allowance, typically ~240. Quiet runs pay for the classifier only (the first call never
waits) and exit on the heartbeat path at ~30s. **If you add a fourth pass or shorten the cron, redo
that arithmetic.**


## ⚠️ Groq TPM gotcha — read before touching the generator

The Groq account's tier caps **8,000 tokens per minute (TPM)**, and Groq counts
**`prompt_tokens + max_tokens` per request** against it (not just output). The Hindi prompt tokenizes
expensively, so a prompt edit can silently drift over the cap → `HTTP 413` → the empty holding page.

- **Check every prompt change with the TPM tool:** `python breaking/check_tpm.py` (offline
  conservative estimate of a worst-case request; non-zero exit on FAIL — CI-gateable) or
  `python breaking/check_tpm.py --api` (Groq's exact `usage.prompt_tokens`). The budget knobs live at
  the top of `build_breaking_news.py`: `GROQ_TPM_LIMIT=8000`, `GROQ_MAX_TOKENS=4500`, `TPM_BUDGET=7000`.
- **Self-healing:** `groq_analyze` runs a **preflight** (`estimate_tokens`/`_messages_tokens`) that
  shrinks the request (drop snippets → other-stories → down-sample history → lower max_tokens) to fit
  `TPM_BUDGET` before sending, and **retries once** with a minimal request on a 413 before falling
  back to the holding page. The message building is `_groq_messages` (shared with `check_tpm.py`).
- Keep any single request's **`max_tokens ≤ ~5000`**; known-good baseline `4500`.
- Passes must be **spaced across separate minutes**, never batched — see "Three paced passes" above.
  Two requests seconds apart share one 8000-token budget however they are ordered; only crossing the
  minute earns a fresh one.
- Extra API keys from the **same Groq org share the one cap** — no added headroom. Only a higher
  tier or keys in *separate* orgs give independent budgets.
- **Symptom of violating this:** `HTTP 413 "Request too large … TPM: Limit 8000"` → the script falls
  back to the empty Hindi holding page. (A redesign that raised `max_tokens` to 7000 hit exactly this
  and was reverted.) The TPM-safe way to expand is in
  [`breaking-news.md` → "Future work — TPM-safe enhancements"](breaking-news.md).

## Conventions

- **Fully-Hindi output** (Devanagari only; outlet names transliterated). Details in
  [`breaking-news.md`](breaking-news.md).
- **Bot commits use `GITHUB_TOKEN`**, which does **not** trigger other workflows — that's why
  `sitemap.yml` also has a daily cron (so the sitemap's `lastmod` still refreshes after the news bot
  pushes).

## Local dev / testing

- Install deps: `pip install -r ../scripts/requirements.txt` (only `tzdata`).
- Run without AI/secrets: `python breaking/build_breaking_news.py --no-ai` (renders from
  feeds/holding only — no `GROQ_API_KEY` needed).
- Snapshot the current page: `python breaking/snapshot.py` (or `--date 2026/07/20`).
- Check the Groq prompt's TPM budget: `python breaking/check_tpm.py`.
- Run the tests: `python -m unittest discover -s breaking -p 'test_*.py' -v`.
- Check a page against the contract: `python breaking/check_page.py breaking/index.html`
  (or `python breaking/page_contract.py <path…>` for several at once; `--warn-only` to report
  without failing). PRs touching `breaking/**` run all of this via `breaking-checks.yml`, which is
  also where `check_tpm.py` is now gated.
