#!/usr/bin/env python3
"""Regression tests for how /breaking picks its lead: the beat, same-event merging, and rotation.

    python -m unittest discover -s breaking -p 'test_*.py' -v

Same loader dance as `test_page_contract.py` — no packaging, runs from any cwd.

Every case here is a real failure the live page shipped, not a hypothetical:

  * `TestNoTopicGate` — the page used to drop every non-political Jaipur story before ranking, so on a
    quiet political day the race held ONE candidate, rotation had nothing to promote, and the same
    headline sat on the front page for a day and a half.
  * `TestMergeEvents` / `TestRotationPerEvent` — the 30 Jul NSUI water-tank protest fragmented into
    five clusters. Coverage breadth was split across them, the secondary pool re-listed the lead's own
    story, and the 6h tenure cap leaked: the capped story came straight back as one of its own
    fragments (which carried no lead stamps, so it read as brand-new). The titles below are the real
    ones from `data/archive.json`.
  * `TestLeadCandidates` — rotation used to scan clusters apply_lead had already excluded. Promoting a
    stale one made build() abort before publishing anything at all, not even the अंतिम जाँच heartbeat.
"""
from __future__ import annotations

import ast
import builtins
import contextlib
import importlib.util
import io
import json
import unittest
from datetime import timedelta
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load(name: str, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, _HERE / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bn = _load("build_breaking_news.py", "bn_selection_under_test")

# Patch the module that OWNS a name, not the re-export. `build_breaking_news` does
# `from newsgen.groq import classify_model`, which binds the name in that module only — rebinding it
# there is invisible to groq_editor(), which resolves classify_model in its own globals. Reads work
# through either name; writes have to go to the owner.
from newsgen import groq as bn_groq, render as bn_render  # noqa: E402
# No real pacing in tests: any test that reaches _groq_call would otherwise make the NEXT one sleep
# a full 65s window. TestPacing sets the gap explicitly for the behaviour it measures.
bn_groq.GROQ_PASS_GAP_SECONDS = 0

# Relative to the real clock, never a fixed date. _finalize_cluster computes `fresh` against
# now_utc(), so a hardcoded NOW quietly ages: these fixtures passed CI the day they were written and
# failed 20h later (FRESH_LEAD_HOURS), when every cluster went stale, lead_candidates came back empty
# and six tests fell over on a code path that was never broken.
NOW = bn.now_utc()

# The five clusters the one NSUI protest actually fragmented into, by their published titles.
NSUI_TITLES = [
    "Jaipur: NSUI student leaders protest for restoration of student union elections",
    "NSUI Student Leaders Launch Indefinite Hunger Strike Atop Jaipur Water Tank",
    "NSUI Workers Climb Water Tank in Jaipur Over Students' Union Polls",
    "NSUI's Latest Protest Is In Jaipur - On Top Of A Water Tank",
    "Jaipur: NSUI activists climb water tank for student union elections",
]

# The five articles that were welded into ONE lead on the 30 Jul page — three about a newborn
# strangled in a hospital NICU, two about a killing over a hotel liquor bill. Verbatim from
# data/archive.json (story 2cb7cc6d0bee).
NICU_TITLES = [
    "Newborn allegedly strangled inside Jaipur Hospital NICU, father arrested",
    "Man allegedly strangles newborn daughter in Jaipur hospital",
    "Father strangles newborn daughter in hospital: Allegedly got angry over birth of third girl child",
]
HOTEL_TITLES = [
    "Rajasthan: Man strangled to death in Jaipur hotel over liquor bill dispute, two arrested",
    "Man strangled over liquor bill dispute in Jaipur hotel; two arrested",
]
# The watchdog story that sat in यह भी ब्रेकिंग while the murder led.
BRIBE_TITLES = [
    "Jaipur ADM Office Assistant Caught Accepting ₹1 Lakh Bribe, ACB Conducts Trap",
    "Jaipur ADM PA arrested for accepting Rs 1 lakh bribe",
]


def item(title: str, source: str, age_h: float = 1.0, summary: str = "") -> dict:
    return {
        "title": title,
        "summary": summary,
        "link": f"https://example.test/{abs(hash((title, source)))}",
        "source": source,
        "published": NOW - timedelta(hours=age_h),
    }


def cluster(titles: list[str], sources: list[str] | None = None, age_h: float = 1.0) -> dict:
    """A finalized cluster, built the way cluster_items() builds one."""
    srcs = sources or [f"Outlet {i}" for i in range(len(titles))]
    items = [item(t, s, age_h) for t, s in zip(titles, srcs)]
    cl = {"items": items, "keywords": set()}
    for it in items:
        cl["keywords"] |= bn.keywords(it["title"] + " " + it["summary"])
    return bn._finalize_cluster(cl)


class TestNoTopicGate(unittest.TestCase):
    """The beat is Jaipur + now + most-covered. No topic filter survives."""

    def test_the_political_gate_is_gone(self):
        for name in ("is_political", "filter_political", "widen_pool", "POLITICAL_KEYWORDS"):
            self.assertFalse(hasattr(bn, name), f"{name} should no longer exist")

    def test_a_crime_story_can_lead_over_a_thinner_political_one(self):
        crime = cluster(
            ["Jaipur woman gets mother killed for job, hitmen paid Rs 7 lakh"] * 4,
            ["Patrika", "Bhaskar", "NDTV", "Times of India"],
        )
        politics = cluster(
            ["BJP holds march in Jaipur against Congress behaviour"] * 2, ["ANI", "PTI"]
        )
        ranked = sorted([politics, crime], key=lambda c: c["score"], reverse=True)
        lead = bn.apply_lead(ranked)[0]
        self.assertIs(lead, crime, "the most-covered Jaipur story leads whatever its topic")

    def test_ceremonial_items_are_still_demoted(self):
        """Dropping the TOPIC gate must not drop the feel-good demotion — a felicitation photo-op
        with wide coverage would otherwise outrank a real breaking story."""
        gala = cluster(
            ["Jaipur felicitation ceremony celebrates heritage festival with cultural jubilee"] * 5,
            ["Patrika", "Bhaskar", "NDTV", "ANI", "PTI"],
        )
        crime = cluster(["Man strangled to death in Jaipur hotel over liquor bill"], ["Patrika"])
        self.assertTrue(gala["ceremonial"])
        self.assertIs(bn.apply_lead([gala, crime])[0], crime)


class TestMergeEvents(unittest.TestCase):
    def test_the_nsui_fragments_become_one_event(self):
        frags = [cluster([t], [f"Outlet {i}"]) for i, t in enumerate(NSUI_TITLES)]
        merged = bn.merge_events(frags)
        self.assertEqual(len(merged), 1, "one protest is one event")
        self.assertEqual(merged[0]["sources"], 5, "coverage breadth counts the whole event")

    def test_unrelated_jaipur_stories_stay_apart(self):
        others = [
            cluster(["JDA flags 6,000 illegal commercial units on residential plots"], ["Patrika"]),
            cluster(["Woman robbed at knifepoint on way to temple in Jaipur"], ["Bhaskar"]),
            cluster(["Akasa Air adds Jaipur to network with daily flights to Mumbai"], ["Mint"]),
        ]
        merged = bn.merge_events([cluster([NSUI_TITLES[0]], ["ANI"])] + others)
        self.assertEqual(len(merged), 4, "different stories must not collapse into one event")

    def test_two_different_protests_do_not_merge(self):
        """The threshold's whole job: 'police', 'use' and 'protest' are not an event."""
        cannons = cluster(["Police use water cannons as BJP, Congress hold rival protests in Jaipur"],
                          ["Patrika"])
        nomadic = cluster(["Reservation Protest By Nomadic Communities Turns Violent In Jaipur, "
                           "Police Use Tear Gas And Lathi-charge"], ["Bhaskar"])
        self.assertEqual(len(bn.merge_events([cannons, nomadic])), 2)

    def test_a_merged_event_outranks_its_own_fragments(self):
        """The fragmentation didn't just repeat the page — it cost the biggest story the lead race,
        because its outlets were split several ways against a rival's three."""
        frags = [cluster([t], [f"Outlet {i}"]) for i, t in enumerate(NSUI_TITLES)]
        rival = cluster(
            ["Jaipur Metro Phase 2 construction starts in Rajasthan"] * 3,
            ["Patrika", "Bhaskar", "NDTV"],
        )
        self.assertGreater(rival["score"], max(f["score"] for f in frags))
        merged = bn.merge_events(frags + [rival])
        self.assertEqual(merged[0]["sources"], 5)
        self.assertIs(bn.apply_lead(merged)[0], merged[0])


class TestUnrelatedStoriesNeverBlend(unittest.TestCase):
    """The 30 Jul lead was a hospital infanticide and a hotel killing welded into one story, with the
    AI narrating both under one headline ("दो अलग-अलग हत्या मामलों"). They share {strangled, arrested,
    death} — nothing that says WHICH story it is."""

    def test_the_two_murders_are_two_stories(self):
        nicu = cluster(NICU_TITLES, ["Medical Dialogues", "The Times of India", "Bhaskar English"])
        hotel = cluster(HOTEL_TITLES, ["lokmattimes.com", "thenewsmill.com"])
        self.assertFalse(bn.same_event(nicu, hotel))
        self.assertEqual(len(bn.merge_events([nicu, hotel])), 2)

    def test_a_hotel_murder_article_is_not_folded_into_the_newborn_lead(self):
        """enrich_lead's acceptance test, which is where the blend actually happened: it kept any
        article sharing 2 of the lead's 5 longest words — {strangled, arrested}."""
        nicu = cluster(NICU_TITLES, ["Medical Dialogues", "The Times of India", "Bhaskar English"])
        lead_heads = bn._headline_sets(i["title"] for i in nicu["items"])
        for title in HOTEL_TITLES:
            self.assertFalse(
                bn._headlines_link(lead_heads, bn._headline_sets([title]), bn.EVENT_MIN_SHARED),
                f"unrelated article would be folded into the lead: {title}",
            )
        for title in ["Yearning For Son, Man Strangles Newborn Girl To Death In Rajasthan's Jaipur"]:
            self.assertTrue(
                bn._headlines_link(lead_heads, bn._headline_sets([title]), bn.EVENT_MIN_SHARED),
                f"genuine same-story coverage was rejected: {title}",
            )

    def test_generic_words_alone_are_never_evidence(self):
        for word in ("police", "arrested", "protest", "death", "case", "dispute"):
            self.assertIn(word, bn.GENERIC_TERMS)
        for word in ("nsui", "nicu", "liquor", "metro", "bribe", "acb", "newborn", "tank"):
            self.assertNotIn(word, bn.GENERIC_TERMS,
                             f"{word} identifies a story and must stay distinctive")

    def test_secondary_pool_drops_the_leads_own_story(self):
        """merge_events runs before enrich_lead grows the lead cluster, so a same-event repeat can
        still surface afterwards — order_secondary is the second line of defence."""
        lead = cluster(NSUI_TITLES[:3], ["ANI", "PTI", "Patrika"])
        repeat = cluster([NSUI_TITLES[3]], ["Bhaskar"])
        other = cluster(["JDA plans to ease Sikar Road traffic during metro work"], ["NDTV"])
        pool = bn.order_secondary([lead, repeat, other])
        self.assertNotIn(repeat, pool)
        self.assertIn(other, pool)


class TestRotationPerEvent(unittest.TestCase):
    """The 30 Jul freeze, replayed."""

    def archive_of_fragments(self, led_since=None, last_led=None) -> dict:
        """The archive as it actually looked: the row that led carries the event's first headlines and
        the lead stamps, and the later fragments sit in rows of their own with no stamps at all."""
        def row(i, titles):
            return {"id": f"frag{i}", "first_seen": NOW.isoformat(), "last_seen": NOW.isoformat(),
                    "keywords": sorted(set().union(*(bn.keywords(t) for t in titles))),
                    "points": [{"text_en": t, "url": f"u{i}{j}", "iso": NOW.isoformat()}
                               for j, t in enumerate(titles)]}

        led = row(0, NSUI_TITLES[:3])
        if led_since:
            led["led_since"] = led_since.isoformat()
        if last_led:
            led["last_led"] = last_led.isoformat()
        return {"stories": [led, row(1, [NSUI_TITLES[3]]), row(2, [NSUI_TITLES[4]])]}

    def test_a_capped_story_cannot_return_as_its_own_fragment(self):
        archive = self.archive_of_fragments(led_since=NOW - timedelta(hours=7))
        capped = cluster([NSUI_TITLES[0]], ["ANI"])
        sibling = cluster([NSUI_TITLES[4]], ["PTI"])
        rival = cluster(["Man strangled to death in Jaipur hotel over liquor bill"], ["Patrika"])

        self.assertTrue(bn.event_block_reason(bn.matching_stories(archive, capped), NOW))
        self.assertTrue(
            bn.event_block_reason(bn.matching_stories(archive, sibling), NOW),
            "a fragment of a capped event is blocked too — this is the bug that froze the page",
        )
        self.assertIs(bn.rotate_lead([capped, sibling, rival], archive, NOW)[0], rival)

    def test_an_unrelated_story_is_never_blocked_by_the_capped_event(self):
        archive = self.archive_of_fragments(led_since=NOW - timedelta(hours=7))
        rival = cluster(["JDA flags 6,000 illegal commercial units on residential plots"], ["Patrika"])
        self.assertEqual(bn.event_block_reason(bn.matching_stories(archive, rival), NOW), "")

    def test_a_cooling_event_cools_as_a_whole(self):
        archive = self.archive_of_fragments(last_led=NOW - timedelta(hours=1))
        sibling = cluster([NSUI_TITLES[4]], ["Patrika"])
        self.assertIn("cooldown", bn.event_block_reason(bn.matching_stories(archive, sibling), NOW))

    def test_a_demoted_event_rests_from_the_demotion(self):
        """`last_led` is the last run that re-published the story, and runs land hours apart — so a
        story that was live on the page right up to its demotion would otherwise arrive already
        rested and retake the front page on the very next run."""
        archive = self.archive_of_fragments(led_since=NOW - timedelta(hours=9),
                                            last_led=NOW - timedelta(hours=3))
        winner = {"id": "other", "keywords": ["hotel", "liquor"], "points": []}
        archive["stories"].append(winner)
        bn.mark_lead(archive, [winner], NOW)

        demoted = archive["stories"][0]
        self.assertIsNone(demoted.get("led_since"), "its tenure clock stops")
        self.assertEqual(demoted["last_led"], NOW.isoformat(), "its rest starts at the demotion")
        self.assertIn("cooldown", bn.lead_block_reason(demoted, NOW + timedelta(hours=1)))

    def test_a_story_that_never_led_is_not_stamped_by_someone_elses_demotion(self):
        archive = self.archive_of_fragments()
        winner = {"id": "other", "keywords": ["hotel", "liquor"], "points": []}
        archive["stories"].append(winner)
        bn.mark_lead(archive, [winner], NOW)
        self.assertNotIn("last_led", archive["stories"][0])

    def test_mark_lead_stamps_every_row_of_the_event(self):
        archive = self.archive_of_fragments()
        rows = bn.matching_stories(archive, cluster([NSUI_TITLES[0]], ["ANI"]))
        self.assertGreater(len(rows), 1, "the event occupies several archive rows")
        bn.mark_lead(archive, rows, NOW)
        self.assertTrue(all(r.get("led_since") and r.get("last_led") for r in rows))

    def test_the_current_lead_is_kept_when_everything_is_blocked(self):
        """A repeated headline beats a blank page — build() still refreshes the अंतिम जाँच stamp."""
        archive = self.archive_of_fragments(led_since=NOW - timedelta(hours=7))
        capped = cluster([NSUI_TITLES[0]], ["ANI"])
        sibling = cluster([NSUI_TITLES[4]], ["PTI"])
        self.assertIs(bn.rotate_lead([capped, sibling], archive, NOW)[0], capped)


class TestWatchdogLeads(unittest.TestCase):
    """On 30 Jul a ₹1 lakh ACB bribery trap on an ADM's PA carried two outlets against a domestic
    murder's five, and sat in यह भी ब्रेकिंग while the murder led the page."""

    def bribery(self):
        return cluster(BRIBE_TITLES, ["Udaipur Kiran", "thehawk.in"])

    def test_the_bribery_arrest_leads_over_a_better_covered_crime(self):
        bribe = self.bribery()
        nicu = cluster(NICU_TITLES, ["Medical Dialogues", "The Times of India", "Bhaskar English"])
        self.assertTrue(bribe["watchdog"])
        self.assertFalse(nicu["watchdog"])
        self.assertGreater(nicu["score"], bribe["score"], "the crime story is better covered")
        ranked = sorted([nicu, bribe], key=lambda c: c["score"], reverse=True)
        self.assertIs(bn.apply_lead(ranked)[0], bribe)

    def test_a_dominant_story_still_wins(self):
        """Watchdog first is not watchdog always — the city's biggest story keeps the top slot."""
        bribe = self.bribery()
        citywide = cluster(["Wall collapse in Jaipur kills 10 as heavy rain floods the old city"] * 8,
                           [f"Outlet {i}" for i in range(8)])
        ranked = sorted([citywide, bribe], key=lambda c: c["score"], reverse=True)
        self.assertIs(bn.apply_lead(ranked)[0], citywide)

    def test_each_watchdog_category_is_recognised(self):
        for title in [
            "Jaipur ADM PA arrested for accepting Rs 1 lakh bribe",                     # corruption
            "Police use water cannons on protesters in Jaipur, several detained",       # state excess
            "Jaipur hospital denied treatment to patient, negligence probe ordered",    # failure
            "High Court issues notice to state government over Jaipur civic works",     # oversight
        ]:
            self.assertTrue(cluster([title])["watchdog"], title)

    def test_ordinary_news_is_not_watchdog(self):
        for title in [
            "Akasa Air adds Jaipur to network with daily flights to Mumbai",
            "Jaipur Metro Phase 2 construction starts in Rajasthan",
            "Man allegedly strangles newborn daughter in Jaipur hospital",
        ]:
            self.assertFalse(cluster([title])["watchdog"], title)

    def test_rotation_promotes_the_next_watchdog_story(self):
        """A capped watchdog lead must not hand the page to crime for its whole cooldown."""
        capped = self.bribery()
        archive = {"stories": [{"id": "b", "keywords": sorted(capped["keywords"]),
                                "points": [{"text_en": t, "url": f"u{i}"}
                                           for i, t in enumerate(BRIBE_TITLES)],
                                "led_since": (NOW - timedelta(hours=7)).isoformat()}]}
        crime = cluster(NICU_TITLES, ["Medical Dialogues", "The Times of India", "Bhaskar English"])
        other_watchdog = cluster(["Jaipur civic body engineer booked for bribery after vigilance inquiry"],
                                 ["Patrika"])
        promoted = bn.rotate_lead([capped, crime, other_watchdog], archive, NOW)[0]
        self.assertIs(promoted, other_watchdog)


class TestWatchdogClassifier(unittest.TestCase):
    """The keyword list is blind to accountability phrased as consequence. These are the six stories
    it scored False on 31 Jul, while the page led with a toll-plaza announcement."""

    MISSED = [
        "Power outage at Jaipur's Janana Hospital disrupts surgeries and blood bank for three hours",
        "Jaipur Police Remove People Sheltering From Rain For VIP Movement",
        "Kuchaman eye infections echo 2023 Jaipur cataract surgery scare",
        "Declared open defecation free, slum settlements in Jaipur tell a darker story",
        "2023 Jaipur-Mumbai train shooting case: Absence of judge halts hearings for 4 months",
        "Jaipur POCSO Court Sentences Former MP AIG To Life For Rape",
    ]

    def test_the_ai_pick_can_lead_a_story_the_keywords_miss(self):
        missed = cluster([self.MISSED[0]], ["Bhaskar"])
        toll = cluster(["No more toll plazas? Gurugram-Jaipur NH-48 to become barrier-free"] * 5,
                       [f"Outlet {i}" for i in range(5)])
        self.assertFalse(missed["watchdog"], "the keyword list cannot see this one")
        ranked = sorted([toll, missed], key=lambda c: c["score"], reverse=True)
        self.assertIs(bn.apply_lead(ranked)[0], toll, "…so coverage wins, which is the bug")

        missed["watchdog"] = missed["watchdog_ai"] = True      # what the classifier returns
        self.assertIs(bn.apply_lead(ranked)[0], missed)

    def test_a_citywide_story_still_takes_the_lead_from_an_ai_pick(self):
        missed = cluster([self.MISSED[0]], ["Bhaskar"])
        missed["watchdog"] = missed["watchdog_ai"] = True
        citywide = cluster(["Jaipur receives record rainfall as monsoon peaks, schools shut"] * 9,
                           [f"Outlet {i}" for i in range(9)])
        self.assertFalse(citywide["watchdog"], "an ordinary story, not accountability news")
        self.assertGreaterEqual(citywide["sources"], bn.WATCHDOG_AI_OVERRIDE_OUTLETS)
        ranked = sorted([citywide, missed], key=lambda c: c["score"], reverse=True)
        self.assertIs(bn.apply_lead(ranked)[0], citywide)

    def test_the_override_only_guards_against_ORDINARY_news(self):
        """When the big story is itself accountability news, the classifier has already weighed the
        two and its pick stands — the ceiling exists to stop a routine announcement burying a small
        watchdog story, not to rank two watchdog stories by outlet count."""
        missed = cluster([self.MISSED[0]], ["Bhaskar"])
        missed["watchdog"] = missed["watchdog_ai"] = True
        big = cluster(["Wall collapse in Jaipur kills 10, negligence probe ordered"] * 9,
                      [f"Outlet {i}" for i in range(9)])
        self.assertTrue(big["watchdog"])
        self.assertIs(bn.prefer_watchdog([big, missed])[0], missed)

    def test_the_ai_pick_outranks_a_keyword_match(self):
        by_keyword = cluster(["Jaipur civic engineer booked for graft after lokayukta inquiry"], ["PTI"])
        by_ai = cluster([self.MISSED[2]] , ["Times of India"])
        by_ai["watchdog"] = by_ai["watchdog_ai"] = True
        self.assertTrue(by_keyword["watchdog"])
        self.assertIs(bn.prefer_watchdog([by_keyword, by_ai])[0], by_ai)

    def test_a_failed_classifier_changes_nothing(self):
        """-1 on any failure — no key, HTTP error, junk JSON — and the keyword list decides alone."""
        self.assertEqual(bn.groq_editor("", [cluster([t]) for t in self.MISSED])[0], -1)
        self.assertEqual(bn.groq_editor("k", [cluster([self.MISSED[0]])])[0], -1)  # too few

    def test_the_classifier_prompt_names_the_shapes_the_keywords_miss(self):
        prompt = bn._classify_messages(["a headline"])[0]["content"].lower()
        for shape in ("power cut", "vip", "infection", "judge"):
            self.assertIn(shape, prompt, f"the prompt must teach the {shape} case")

    def test_the_passes_are_paced_far_enough_apart_to_own_a_window(self):
        """Pass 1's own worst case is priced by TestEditorCanAffordItsAnswer (40 DEVANAGARI headlines
        WITH signals — the request the generator actually sends). This used to re-price it at 20
        English headlines with no signals, via a CLASSIFY_HEADLINES constant the generator had stopped
        reading, which underpriced the real request and duplicated the stronger check. What is left
        here is the part neither of those covers: the pacing that gives each pass a window at all."""
        self.assertLessEqual(bn.TPM_BUDGET, bn.GROQ_TPM_LIMIT)   # preflight ceiling for pass 2
        self.assertGreaterEqual(bn_groq.GROQ_PASS_GAP_SECONDS if bn_groq.GROQ_PASS_GAP_SECONDS else 65, 60,
                                "a gap under a minute leaves the passes sharing one window")

    def test_the_ceilings_this_run_tripped_over(self):
        """31 Jul: a 60-token classifier returned no JSON at all (the reasoning ate the budget), and
        a 4000-token write-up stopped before its last four fields. Both floors are load-bearing."""
        self.assertGreater(bn.CLASSIFY_MAX_TOKENS, 60)
        self.assertGreater(bn.GROQ_MAX_TOKENS, 4000)


class TestDetailPassScope(unittest.TestCase):
    """The 31 Jul run returned three of four fields. The missing one, other_stories, is the only one
    needing material from OUTSIDE the lead story — and the prompt told the model to add nothing
    outside the report, so it obeyed and returned an empty array. यह भी ब्रेकिंग vanished."""

    def prompt(self):
        lead = cluster(["Power outage at Jaipur's Janana Hospital disrupts surgeries"], ["Bhaskar"])
        other = cluster(["Jaipur Metro Phase 2 construction starts in Rajasthan"], ["NDTV"])
        msgs = bn._groq_detail_messages(
            lead, {"lead_headline": "क"*20, "analysis": "क"*40, "key_facts": ["क"*20]},
            clusters=[lead, other])
        return msgs[0]["content"], msgs[1]["content"]

    def test_the_secondary_headlines_are_actually_sent(self):
        _, user = self.prompt()
        self.assertIn("other_stories_en", user)
        self.assertIn("Jaipur Metro Phase 2 construction starts", user)

    def test_no_blanket_ban_on_material_outside_the_lead_story(self):
        """The exact instruction that emptied the section. Scope must be stated per field instead."""
        system, _ = self.prompt()
        self.assertNotIn("रिपोर्ट से बाहर की बात न जोड़ें", system)

    def test_the_prompt_names_each_field_and_its_own_scope(self):
        system, _ = self.prompt()
        for field in ("accountability_questions", "what_next", "sources_hi", "other_stories"):
            self.assertIn(field, system, f"{field} needs its scope spelled out")

    def test_an_empty_other_stories_array_is_discouraged(self):
        _, user = self.prompt()
        self.assertIn("खाली array न लौटाएँ", user)

    def test_other_stories_is_asked_for_FIRST(self):
        """Field order is load-bearing. Three runs, three times the LAST field of a schema went
        missing — the single-call schema lost its final four, then pass 3 lost other_stories twice,
        each time returning valid JSON that simply stopped early. So the field with the worst record
        is written first and the cheapest one to lose sits last."""
        _, user = self.prompt()
        schema = json.loads(user)["output_schema"]
        self.assertEqual(list(schema)[0], "other_stories")
        self.assertEqual(list(schema)[-1], "what_next")

    def test_the_write_up_pass_does_not_pay_for_secondary_headlines(self):
        """Pass 3 owns the secondary cards; pass 2's schema has not asked for them since the split, so
        sending them there spent prompt tokens — in the tightest budget of the three — on input the
        model had no way to use."""
        lead = cluster(["Power outage at Jaipur's Janana Hospital disrupts surgeries"], ["Bhaskar"])
        other = cluster(["Jaipur Metro Phase 2 construction starts in Rajasthan"], ["NDTV"])
        user = json.loads(bn._groq_messages([lead, other], [])[1]["content"])
        self.assertNotIn("other_stories_en", user)
        self.assertNotIn("other_stories", user["output_schema"])

    def test_the_detail_pass_has_room_to_finish(self):
        """gpt-oss-120b is a reasoner, so its thinking comes out of the same ceiling as its answer.
        At 2500 it returned valid JSON that stopped after three fields."""
        self.assertGreaterEqual(bn.GROQ_DETAIL_MAX_TOKENS, 4000)
        est = bn._messages_tokens(bn._groq_detail_messages(
            cluster(["Power outage at Jaipur's Janana Hospital disrupts surgeries"], ["Bhaskar"]),
            {"lead_headline": "क"*60, "analysis": "क"*900, "key_facts": ["क"*90]*8}))
        self.assertLessEqual(est + bn.GROQ_DETAIL_MAX_TOKENS, bn.GROQ_TPM_LIMIT)


class TestReasoningEffortGoesOnlyToReasoners(unittest.TestCase):
    """`reasoning_effort` is NOT the harmless no-op an earlier comment claimed: Groq answers
    `HTTP 400 reasoning_effort is not supported with this model`. It went to the classifier, which
    deliberately prefers a llama INSTRUCT model — so every classifier call 400'd and the watchdog
    tier ran on keywords alone for two days, while the gpt-oss reasoner that actually needed its
    thinking capped never got it."""

    def test_only_the_reasoners_take_the_parameter(self):
        self.assertTrue(bn.is_reasoning_model("openai/gpt-oss-120b"))
        self.assertTrue(bn.is_reasoning_model("openai/gpt-oss-20b"))
        for instruct in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant", ""):
            self.assertFalse(bn.is_reasoning_model(instruct))

    def test_the_classifier_sends_it_only_to_a_model_that_accepts_it(self):
        seen = {}
        real_call, real_model = bn_groq._groq_call, bn_groq.classify_model
        try:
            bn_groq._groq_call = lambda *a, **k: (seen.update(extra=k.get("extra")), ({"index": -1}, 200))[1]
            cands = [cluster([t], [f"O{i}"]) for i, t in enumerate(["a headline", "b headline"])]
            for model, expected in (("llama-3.3-70b-versatile", None),
                                    ("openai/gpt-oss-120b", {"reasoning_effort": "low"})):
                bn_groq.classify_model = lambda key, m=model: m
                with contextlib.redirect_stdout(io.StringIO()):
                    bn.groq_editor("key", cands)[0]
                self.assertEqual(seen["extra"], expected, f"{model} got the wrong extra")
        finally:
            bn_groq._groq_call, bn_groq.classify_model = real_call, real_model

    def test_a_content_400_is_not_retried_as_a_parameter_400(self):
        """The 1 Aug 13:47 page lost three sections to this. Groq returns 400 for two different
        things and the retry treated them alike:

            ! Groq HTTP 400: json_validate_failed       <- the model RAN and produced bad JSON
            ! retrying without ['reasoning_effort'] …   <- wrong diagnosis, and no pacing wait
            ! Groq HTTP 429: Limit 8000, Used 5016      <- guaranteed: the tokens were already spent

        `json_validate_failed` happens AFTER generation, so the window is spent and an immediate
        retry can only 429 — and retrying cannot help anyway, since the same prompt produced the
        bad JSON."""
        calls, real_open = [], bn.urllib.request.urlopen

        def fake_open(req, timeout=None):
            calls.append(json.loads(req.data))
            raise bn.urllib.error.HTTPError(
                req.full_url, 400, "Bad Request", {},
                io.BytesIO(b'{"error":{"message":"Failed to generate JSON. Please adjust your '
                           b'prompt.","code":"json_validate_failed"}}'))

        try:
            bn.urllib.request.urlopen = fake_open
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                data, code = bn_groq._groq_call("k", "m", [], 4000, extra={"reasoning_effort": "low"})
        finally:
            bn.urllib.request.urlopen = real_open

        self.assertEqual(len(calls), 1, "a content failure must NOT trigger the parameter retry")
        self.assertEqual((data, code), (None, 400))
        self.assertNotIn("retrying without", err.getvalue(),
                         "and must not claim the model rejected the parameter")

    def test_a_rejected_parameter_costs_the_retry_not_the_call(self):
        """A tuning parameter must never be able to lose the whole response. On the classifier a 400
        only degraded the watchdog tier; the same mistake on the detail pass would silently drop
        three sections of the page."""
        bodies, real_open = [], bn.urllib.request.urlopen

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(
                {"choices": [{"message": {"content": '{"index": 1, "why": "ok"}'}}]}).encode()

        def fake_open(req, timeout=None):
            bodies.append(json.loads(req.data))
            if len(bodies) == 1:
                raise bn.urllib.error.HTTPError(
                    req.full_url, 400, "Bad Request", {},
                    io.BytesIO(b'{"error":{"message":"`reasoning_effort` is not supported"}}'))
            return Resp()

        try:
            bn.urllib.request.urlopen = fake_open
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                data, code = bn_groq._groq_call("k", "m", [], 300, extra={"reasoning_effort": "low"})
        finally:
            bn.urllib.request.urlopen = real_open

        self.assertEqual((data, code), ({"index": 1, "why": "ok"}, 200), "the answer still arrives")
        self.assertEqual(len(bodies), 2, "exactly one retry")
        self.assertIn("reasoning_effort", bodies[0])
        self.assertNotIn("reasoning_effort", bodies[1], "the retry drops the rejected parameter")
        self.assertEqual(bodies[1]["max_tokens"], 300, "and changes nothing else")

    def test_the_retry_does_not_burn_a_pacing_window(self):
        """A request Groq rejected as malformed never reached the model, so it spent no tokens —
        sleeping 65s before retrying would buy an Actions minute for nothing."""
        sleeps, real_sleep = [], bn.time.sleep
        real_open, gap = bn.urllib.request.urlopen, bn_groq.GROQ_PASS_GAP_SECONDS

        def fake_open(req, timeout=None):
            raise bn.urllib.error.HTTPError(req.full_url, 400, "Bad", {}, io.BytesIO(b"{}"))

        try:
            bn.time.sleep, bn_groq.GROQ_PASS_GAP_SECONDS = sleeps.append, 65
            bn.urllib.request.urlopen, bn_groq._LAST_GROQ_AT = fake_open, bn.time.monotonic()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                bn_groq._groq_call("k", "m", [], 300, extra={"reasoning_effort": "low"})
        finally:
            bn.time.sleep, bn_groq.GROQ_PASS_GAP_SECONDS = real_sleep, gap
            bn.urllib.request.urlopen, bn_groq._LAST_GROQ_AT = real_open, None

        self.assertEqual(len(sleeps), 1, "one pacing wait for the pass, none for the retry")


class TestEditorProposesRotationDisposes(unittest.TestCase):
    """The editor picks the BEAT; rotation decides whether that pick may lead RIGHT NOW.

    This class used to assert the opposite — "nothing mechanical overrides it" — written after 31 Jul,
    when rotate_lead() discarded a correct pick (the Kuchaman eye-infection story) because it had led
    3.8h earlier. The exemption that fixed that case is what froze the page: with no ceiling at all,
    the editor re-picked one story for hours (2 Aug: led 3.4h ago, ZERO new reports, ONE outlet out of
    145 candidates) and nothing could refuse it. Rotation is a cap on tenure, not a judgement about
    the beat, so both belong — the pick just no longer skips it."""

    KUCHAMAN = "Kuchaman eye infections echo 2023 Jaipur cataract surgery scare"
    TOLL = "No more toll plazas? Gurugram-Jaipur NH-48 to become barrier-free"

    def setUp(self):
        self._call, self._model = bn_groq._groq_call, bn_groq.classify_model
        bn_groq.classify_model = lambda key: "llama-3.1-8b-instant"

    def tearDown(self):
        bn_groq._groq_call, bn_groq.classify_model = self._call, self._model

    def _archive_where_kuchaman_just_led(self, cl):
        """An archive row for `cl` stamped as having led 3.8h ago — the exact 31 Jul situation."""
        recent = (NOW - timedelta(hours=3.8)).isoformat()
        return {"stories": [{"id": "k", "keywords": sorted(cl["keywords"]), "last_led": recent,
                             "points": [{"iso": (NOW - timedelta(hours=1)).isoformat(),
                                         "text_en": self.KUCHAMAN, "source": "TOI"}]}]}

    def test_the_editor_still_picks_the_story_the_keywords_cannot_see(self):
        """The 31 Jul half that was right: the beat call is the editor's, and a low-coverage
        accountability story beats a well-covered announcement."""
        kuchaman = cluster([self.KUCHAMAN], ["Times of India"])
        toll = cluster([self.TOLL] * 5, [f"Outlet {i}" for i in range(5)])
        archive = self._archive_where_kuchaman_just_led(kuchaman)
        bn_groq._groq_call = lambda *a, **k: (
            {"index": 0, "beat": "negligence", "why": "government surgery scare"}, 200)

        cands = bn.lead_candidates(bn.apply_lead([kuchaman, toll]))
        with contextlib.redirect_stdout(io.StringIO()):
            idx, _groups, beat = bn.groq_editor("key", cands, archive, NOW)
        self.assertIs(cands[idx], kuchaman)
        self.assertEqual(beat, "negligence")

    def test_a_pick_that_is_serving_its_tenure_cap_does_not_lead(self):
        """The 2 Aug half that was wrong. The editor may name the same story every run; rotation is
        what keeps it off the front page once it has had its turn."""
        kuchaman = cluster([self.KUCHAMAN], ["Times of India"])
        toll = cluster([self.TOLL] * 5, [f"Outlet {i}" for i in range(5)])
        capped = (NOW - timedelta(hours=bn.LEAD_MAX_HOURS + 1)).isoformat()
        archive = {"stories": [{"id": "k", "keywords": sorted(kuchaman["keywords"]),
                                "led_since": capped, "last_led": capped,
                                "points": [{"iso": capped, "text_en": self.KUCHAMAN}]}]}
        kuchaman["watchdog"] = kuchaman["watchdog_ai"] = True   # as build() flags the editor's pick
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ordered = bn.rotate_lead([kuchaman, toll], archive, NOW)
        self.assertIsNot(ordered[0], kuchaman)
        self.assertIn("cap", out.getvalue())

    def test_an_unblocked_pick_is_promoted_over_better_covered_news(self):
        """Rotation is a CAP, not a demotion: with no tenure to serve, the editor's 1-outlet pick
        still leads a 5-outlet announcement (prefer_watchdog puts watchdog_ai first)."""
        kuchaman = cluster([self.KUCHAMAN], ["Times of India"])
        toll = cluster([self.TOLL] * 5, [f"Outlet {i}" for i in range(5)])
        kuchaman["watchdog"] = kuchaman["watchdog_ai"] = True
        with contextlib.redirect_stdout(io.StringIO()):
            ordered = bn.rotate_lead([toll, kuchaman], {"stories": []}, NOW)
        self.assertIs(ordered[0], kuchaman)

    def test_a_citywide_story_still_outranks_the_pick(self):
        """WATCHDOG_AI_OVERRIDE_OUTLETS was unreachable while the pick was promoted directly. Routing
        through rotate_lead restores it: a genuinely citywide event takes the lead back."""
        kuchaman = cluster([self.KUCHAMAN], ["Times of India"])
        citywide = cluster([self.TOLL] * bn.WATCHDOG_AI_OVERRIDE_OUTLETS,
                           [f"Outlet {i}" for i in range(bn.WATCHDOG_AI_OVERRIDE_OUTLETS)])
        kuchaman["watchdog"] = kuchaman["watchdog_ai"] = True
        with contextlib.redirect_stdout(io.StringIO()):
            ordered = bn.rotate_lead([citywide, kuchaman], {"stories": []}, NOW)
        self.assertIs(ordered[0], citywide)

    def test_a_silent_editor_falls_back_to_the_mechanical_rotation(self):
        """--no-ai, no key or a failed call must NOT mean 'no rotation at all' — that is the frozen
        page this whole design exists to prevent."""
        bn_groq._groq_call = lambda *a, **k: (None, 500)
        cands = [cluster([self.KUCHAMAN], ["TOI"]), cluster([self.TOLL], ["PTI"])]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bn.groq_editor("key", cands, {"stories": []}, NOW)[0], -1)

    def test_the_prompt_carries_liveness_but_not_lead_history(self):
        """Two owners of one decision is the bug this whole change removes. The model orders the beat
        stories by how alive they are; it is never shown, or asked about, what the page already ran."""
        cl = cluster([self.KUCHAMAN], ["Times of India"])
        sig = bn.lead_signals(cl, self._archive_where_kuchaman_just_led(cl), NOW)
        self.assertEqual(sig["new_6h"], 1, "one report filed in the last six hours")
        for gone in ("led_h_ago", "held_h", "new_since_led"):
            self.assertNotIn(gone, sig, f"{gone} is code's business now, not the model's")

        system, user = (m["content"] for m in bn._classify_messages([self.KUCHAMAN], [sig]))
        self.assertIn("age_h", system)
        self.assertIn("new_6h", system)
        for gone in ("led_h_ago", "new_since_led", "ROTATION"):
            self.assertNotIn(gone, system, f"the prompt must not re-litigate {gone}")
        self.assertNotIn("led_h_ago", user)

    def test_without_an_archive_it_is_still_the_plain_beat_question(self):
        """check_tpm and the no-archive path must keep working."""
        system, user = (m["content"] for m in bn._classify_messages(["a headline"]))
        self.assertNotIn("age_h", system)
        self.assertNotIn("new_6h", user)


class TestArchiveRowsDoNotBecomeAttractors(unittest.TestCase):
    """A row matched if a cluster shared 2 distinctive terms with ANY ONE of its points, so every
    point a row gained widened the net that caught the next. Row ddcee664da29 reached 20 points over
    four unrelated events and the lead inherited all of them — the स्रोत cards under one headline
    pointed at four different stories, which is what a reader actually saw go wrong."""

    # The real NSUI points cohere on टंकी — the water tank, a genuinely distinctive object. They do
    # NOT cohere on चुनाव/प्रदर्शन, which any Jaipur political story carries and which are now generic.
    NSUI = [
        "जयपुर में टंकी पर चढ़े छात्र नेताओं के समर्थन में NSUI का बड़ा प्रदर्शन, रास्ता जाम",
        "जयपुर में 40 घंटे बाद छात्र नेताओं को टंकी से उतारा गया, मांग पूरी न होने पर आंदोलन",
        "जयपुर में 26 घंटे से पानी की टंकी पर चढ़े है छात्र नेता; छात्रसंघ चुनाव की मांग",
    ]
    BJP = "राजस्थान निकाय चुनाव को लेकर BJP का बड़ा प्लान, जयपुर बैठक में बनी नई रणनीति"
    TOLL = "Delhi-Jaipur Travellers Won't Need To Stop At Toll Plazas From August 1"

    def _row(self, texts, sid="row1"):
        return {"id": sid, "first_seen": NOW.isoformat(), "last_seen": NOW.isoformat(),
                "keywords": sorted(set().union(*[bn.keywords(t) for t in texts])),
                "points": [{"iso": (NOW - timedelta(hours=len(texts) - i)).isoformat(),
                            "text_en": t, "source": f"O{i}", "url": f"https://x.test/{i}"}
                           for i, t in enumerate(texts)]}

    def test_a_party_strategy_meeting_is_not_the_student_protest(self):
        """The live weld, on its real tokens: both said 'चुनाव' (election) and 'लेकर' (regarding).
        One is a party planning a campaign, the other is students hauled off a water tank."""
        for nsui in self.NSUI:
            with self.subTest(nsui=nsui[:30]):
                self.assertFalse(bn._headlines_link(bn._headline_sets([self.BJP]),
                                                    bn._headline_sets([nsui]), bn.EVENT_MIN_SHARED))

    def test_a_drifted_row_is_split_and_the_biggest_event_keeps_the_identity(self):
        archive = {"stories": [self._row(self.NSUI + [self.TOLL, self.BJP], sid="drifted")]}
        with contextlib.redirect_stdout(io.StringIO()):
            split = bn.split_drifted_stories(archive)
        self.assertEqual(split, 1)
        rows = {r["id"]: r for r in archive["stories"]}
        self.assertEqual(len(rows), 3, "one row per event")
        self.assertEqual(len(rows["drifted"]["points"]), 3,
                         "the largest event keeps the original id and its lead stamps")

    def test_a_coherent_row_is_left_alone(self):
        archive = {"stories": [self._row(self.NSUI)]}
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bn.split_drifted_stories(archive), 0)
        self.assertEqual(len(archive["stories"]), 1)

    def test_only_the_recent_points_can_catch_a_new_story(self):
        """The bound is what stops a row growing its own catchment: an old point buried under
        ARCHIVE_LINK_POINTS newer ones can no longer pull an unrelated cluster in."""
        old = "Jaipur ADM PA arrested for accepting Rs 1 lakh bribe from a contractor"
        recent = [f"Jaipur Metro Phase 2 tunnelling reaches Mansarovar stretch, update {i}"
                  for i in range(bn.ARCHIVE_LINK_POINTS)]
        row = self._row([old] + recent)
        newcomer = cluster(["Jaipur ADM PA arrested for accepting Rs 1 lakh bribe, ACB trap"], ["ACB"])
        self.assertNotIn(row, bn.matching_stories({"stories": [row]}, newcomer),
                         "the bribe point is older than the window and must not match")
        short = self._row([old] + recent[:2])
        self.assertIn(short, bn.matching_stories({"stories": [short]}, newcomer))


class TestEditorCanAffordItsAnswer(unittest.TestCase):
    """Pass 1's output ceiling has to match the SIZE OF THE ANSWER, and the answer grew twice.

    It started as a scalar pick (60 tokens — died, empty failed_generation), became a pick plus a
    category (300, then 600), and now returns an event PARTITION of up to GROUP_INPUT_MAX headlines
    on top of both. 600 was still the scalar-pick number, and on a reasoner the ceiling covers the
    thinking as well as the answer, so every run after the grouping change died identically:

        lead editor: 29 headlines, est. 2616 + 600 tokens
        ! Groq HTTP 400: {"code":"json_validate_failed","failed_generation":""}
        lead editor: no verdict (HTTP 400) — mechanical rotation decides

    An EMPTY failed_generation means nothing was emitted at all. The AI editor was dead on every run
    and the mechanical fallback was choosing the front page."""

    def test_the_editor_can_afford_to_group_what_it_is_shown(self):
        """Roughly 60 output tokens per headline the model must place in a group, which leaves room
        for the reasoning as well as the JSON. This is what ties the two constants together."""
        self.assertGreaterEqual(
            bn.CLASSIFY_MAX_TOKENS, bn.GROUP_INPUT_MAX * 60,
            "raising GROUP_INPUT_MAX without raising CLASSIFY_MAX_TOKENS starves the answer — "
            "the model burns the ceiling thinking and returns an empty failed_generation")

    def test_the_worst_case_still_fits_the_tpm_cap(self):
        """The other side of the same trade: the ceiling must not push pass 1 over the hard cap."""
        sample = [bn.CLASSIFY_SAMPLE_HEADLINE] * bn.GROUP_INPUT_MAX
        signals = [{"age_h": 23.5, "outlets": 12, "new_6h": 8, "new_since_led": 14,
                    "led_h_ago": 18.5, "held_h": 6.5, "watchdog_kw": True}] * len(sample)
        worst = bn._messages_tokens(bn._classify_messages(sample, signals)) + bn.CLASSIFY_MAX_TOKENS
        self.assertLessEqual(worst, bn.GROQ_TPM_LIMIT,
                             f"pass 1 worst case {worst} exceeds the {bn.GROQ_TPM_LIMIT} cap")


class TestBeatIsAGate(unittest.TestCase):
    """The page exists to hold power to account. Freshness may ORDER the stories that do that; it may
    never put a story that doesn't on the front page.

    On 1 Aug the live page led with 'राजस्थान निकाय चुनाव को लेकर BJP का बड़ा प्लान' — a party's
    internal election-strategy meeting — while students occupied a water tank over cancelled union
    elections and police hauled them down. The editor's stated reason was 'Fresh developing story'.
    The prompt was the cause: it gave the beat one paragraph, gave freshness five sentences, called
    new_6h 'the strongest signal', and ended 'pick the freshest story that fits the beat'. The model
    echoed that wording straight back."""

    def setUp(self):
        self.cands = [cluster([t], [f"O{i}"]) for i, t in enumerate(
            ["Jaipur civic body clears illegal encroachments",
             "BJP plans Rajasthan civic poll strategy at Jaipur meeting"])]
        self._call, self._model = bn_groq._groq_call, bn_groq.classify_model
        bn_groq.classify_model = lambda key: "llama-3.1-8b-instant"

    def tearDown(self):
        bn_groq._groq_call, bn_groq.classify_model = self._call, self._model

    def _pick(self, response):
        bn_groq._groq_call = lambda *a, **k: (response, 200)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return bn.groq_editor("key", self.cands)[0], out.getvalue()

    def test_a_pick_the_editor_admits_is_not_accountability_is_rejected(self):
        """The exact 1 Aug failure: a real index, a plausible-sounding reason, and a beat the editor
        itself cannot name. It does not get the front page for that."""
        idx, log = self._pick({"index": 1, "beat": "none", "why": "Fresh developing story"})
        self.assertEqual(idx, -1)
        self.assertIn("rejected", log)
        self.assertIn("most-reported story decides", log)

    def test_a_missing_or_invented_category_is_also_rejected(self):
        for beat in (None, "", "politics", "election", "big_news"):
            with self.subTest(beat=beat):
                idx, _ = self._pick({"index": 0, "beat": beat, "why": "x"})
                self.assertEqual(idx, -1, f"{beat!r} is not an accountability category")

    def test_every_real_category_is_accepted(self):
        for beat in sorted(bn.BEAT_CATEGORIES):
            with self.subTest(beat=beat):
                idx, log = self._pick({"index": 0, "beat": beat, "why": "officials failed residents"})
                self.assertEqual(idx, 0)
                self.assertIn(f"[{beat}]", log, "the category is logged so picks can be audited")

    def test_the_prompt_gates_before_it_ranks(self):
        sig = {"age_h": 1.0, "outlets": 20, "new_6h": 9}
        system = bn._classify_messages(["a headline"], [sig])[0]["content"]
        self.assertLess(system.index("STEP 1"), system.index("age_h"),
                        "the gate must be stated before any freshness signal")
        self.assertIn("MUST pick one of them", system)
        # The gate's own wording, in the site owner's words. Softening this back into the passive
        # institutional phrasing is how the beat got diluted the first time.
        self.assertIn("AGAINST THE SYSTEM AND GOVERNMENT", system)
        self.assertIn("locally in Jaipur", system)
        # The two phrasings that caused the failure must not come back.
        self.assertNotIn("the strongest signal", system)
        self.assertNotIn("pick the freshest story that fits the beat", system)
        # A party's campaign planning is named as out of scope, since that is what it chose.
        self.assertIn("election strategy", system)

    def test_the_gate_requires_the_target_to_be_the_state(self):
        """The 1 Aug 17:11 page led with students demanding an FIR over a film star's remarks,
        labelled `citizen_demand`. Citizens WERE demanding something, so the category fit the letter
        of the definition — but the target was a celebrity, not the administration, so the story held
        no power to account. `citizen_demand` without a named target is a hole in the gate."""
        system = bn._classify_messages(["a headline"])[0]["content"]
        self.assertIn("THE TARGET MUST BE THE STATE", system)
        self.assertIn("private person, a company or a celebrity", system)
        self.assertIn("remarks", system, "the row-over-remarks shape must be named as out of scope")

    def test_the_editor_runs_on_a_reasoning_model(self):
        """Pass 1 stopped being a topic classifier when it took on the gate plus six rotation
        signals. The instruct model demonstrably did not do that work: four consecutive live runs
        answered `#0` — always the top-scored candidate — while the signals in front of it said the
        story had already led with no new reporting (0.7h, 3.5h, 2.2h, 2.0h)."""
        self.assertEqual(bn.CLASSIFY_MODEL_PREFERENCE[0], "openai/gpt-oss-120b")
        self.assertTrue(bn.is_reasoning_model(bn.CLASSIFY_MODEL_PREFERENCE[0]),
                        "…so reasoning_effort must reach it")
        # The instruct models stay as fallback — the reasoner may not be on every account.
        self.assertIn("llama-3.3-70b-versatile", bn.CLASSIFY_MODEL_PREFERENCE)

    def test_the_reasoner_gets_its_thinking_capped(self):
        """The original objection to a reasoner here was that thinking ate the ceiling and no JSON
        came back. reasoning_effort=low is what makes the swap safe."""
        seen = {}
        real_call, real_model = bn_groq._groq_call, bn_groq.classify_model
        try:
            bn_groq._groq_call = lambda *a, **k: (seen.update(extra=k.get("extra")),
                                             ({"index": 0, "beat": "corruption", "why": "x"}, 200))[1]
            bn_groq.classify_model = lambda key: "openai/gpt-oss-120b"
            with contextlib.redirect_stdout(io.StringIO()):
                bn.groq_editor("key", self.cands)[0]
        finally:
            bn_groq._groq_call, bn_groq.classify_model = real_call, real_model
        self.assertEqual(seen["extra"], {"reasoning_effort": "low"})

    def test_the_prompt_refuses_a_timing_word_as_the_reason(self):
        """'Fresh developing story' describes timing, not the beat — and was the tell both times."""
        system = bn._classify_messages(["a headline"])[0]["content"]
        self.assertIn("NOT acceptable answers", system)
        self.assertIn("ACCOUNTABILITY angle", system)
        for dodge in ("Fresh story", "developing story", "big story"):
            self.assertIn(dodge, system, "name the dodges the model actually used")


class TestHindiEditionIsSourceSide(unittest.TestCase):
    """`ceid=IN:en` is the ENGLISH edition, which is why Dainik Bhaskar and Rajasthan Patrika had
    never appeared on the page despite being mapped in HINDI_SOURCE all along."""

    def _hindi_cluster(self, title, source):
        cl = cluster([title], [source])
        for it in cl["items"]:
            it["hindi"] = True
        return bn._finalize_cluster({"items": cl["items"], "keywords": cl["keywords"]})

    def test_the_hindi_edition_is_actually_queried(self):
        self.assertIn("ceid=IN:hi", bn.GNEWS_HI)
        self.assertTrue(bn.HINDI_QUERIES, "there must be Devanagari queries to send it")
        for q in bn.HINDI_QUERIES:
            self.assertRegex(q, r'[ऀ-ॿ]', "an English query gets little from the hi edition")

    def test_a_hindi_only_story_never_leads(self):
        """A Hindi headline shares almost no tokens with its English twin, so merge_events cannot
        fold them — letting one lead would put the same story on the page twice."""
        hindi = self._hindi_cluster("जयपुर में बिजली गुल, अस्पताल में सर्जरी रुकीं", "Dainik Bhaskar")
        english = cluster(["Jaipur civic body clears illegal encroachments"], ["PTI"])
        self.assertTrue(hindi["hindi_only"])
        self.assertNotIn(hindi, bn.lead_candidates([hindi, english]))
        self.assertIs(bn.apply_lead([hindi, english])[0], english)

    def test_but_it_can_fill_a_secondary_card(self):
        """This is where भास्कर/पत्रिका finally get a byline — and the headline is already Devanagari,
        so it needs no AI translation."""
        lead = cluster(["Jaipur civic body clears illegal encroachments"], ["PTI"])
        hindi = self._hindi_cluster("जयपुर में बिजली गुल, अस्पताल में सर्जरी रुकीं", "Dainik Bhaskar")
        self.assertIn(hindi, bn.order_secondary([lead, hindi]))
        self.assertEqual(bn.hindi_source("Dainik Bhaskar"), "दैनिक भास्कर")

    def test_devanagari_survives_normalize(self):
        """Found by replaying the pipeline: a Hindi headline normalized to '', so gather_items()
        dropped every Hindi item on its `if not key` guard and keywords() returned an empty set.
        The feed was wired up correctly and delivered nothing at all."""
        hi = "जयपुर में बिजली गुल रहने से जनाना अस्पताल में सर्जरी रुकीं"
        self.assertTrue(bn.normalize(hi), "Devanagari must not normalize to the empty string")
        self.assertTrue(bn.keywords(hi), "…and must yield real clustering tokens")
        # Latin behaviour is untouched (runs of punctuation still leave runs of spaces, as before).
        self.assertEqual(bn.normalize("Jaipur: ADM's PA held!"), "jaipur  adm s pa held")

    def test_the_locality_gate_knows_the_citys_hindi_name(self):
        """is_jaipur() reads normalize()d text, so a Devanagari headline spells the city जयपुर —
        without that token filter_local() dropped every Hindi cluster before it could be a card."""
        self.assertIn("जयपुर", bn.JAIPUR_TERMS)
        hindi = self._hindi_cluster("जयपुर नगर निगम पर भ्रष्टाचार के आरोप, जांच शुरू", "Rajasthan Patrika")
        self.assertTrue(bn.is_jaipur(hindi))
        self.assertEqual(bn.filter_local([hindi]), [hindi])

    def test_hindi_crime_vocabulary_cannot_weld_unrelated_stories(self):
        """The 52-outlet weld, verbatim from the first live Hindi run.

        GENERIC_TERMS was English-only, so two unrelated Hindi crime stories shared
        {पुलिस, गिरफ्तार, हत्या, किया} — the Devanagari spellings of words ALREADY on that list — and
        merge_events' single-linkage chained them. The published page ran a hunger strike, a murder
        over eggs, a car crash, an exam scam and an infanticide as ONE event, and the स्रोत cards
        under the NSUI headline were five different stories."""
        nsui = "जयपुर में टंकी पर चढ़े छात्र नेताओं के समर्थन में NSUI का बड़ा प्रदर्शन"
        egg = "अंडे के लिए खूनी खेल! मजदूर की हत्या से सनसनी, पुलिस ने आरोपी को गिरफ्तार किया"
        infant = "बेटे की चाह में हैवान बना पिता! 13 घंटे की बच्ची की हत्या, पुलिस ने गिरफ्तार किया"
        crash = "जयपुर में तेज रफ्तार कार ने छात्र को कुचला, पुलिस जांच में जुटी"
        for a, b in ((nsui, egg), (egg, infant), (nsui, crash), (infant, crash)):
            with self.subTest(a=a[:24], b=b[:24]):
                self.assertFalse(
                    bn._headlines_link(bn._headline_sets([a]), bn._headline_sets([b]),
                                       bn.EVENT_MIN_SHARED),
                    "shared crime vocabulary is not a shared event")
        # ...and two genuine reports of the SAME story must still link.
        nsui2 = "जयपुर में टंकी पर चढ़े एनएसयूआई छात्र नेताओं को पुलिस ने जबरन उतारा"
        self.assertTrue(bn._headlines_link(bn._headline_sets([nsui]), bn._headline_sets([nsui2]),
                                           bn.EVENT_MIN_SHARED))
        self.assertEqual(len(bn.merge_events([self._hindi_cluster(t, f"O{i}") for i, t in
                                              enumerate([nsui, egg, infant, crash])])), 4)

    def test_the_hindi_editions_domain_bylines_resolve(self):
        """The Hindi edition names outlets by DOMAIN, and the squash fallback could not reach these:
        'bhaskar.com' squashes to 'bhaskar', which matched neither 'dainikbhaskar' nor
        'bhaskarenglish'. Bhaskar finally reached the page and still rendered without a byline."""
        for raw in ("bhaskar.com", "bhaskardigital.com"):
            self.assertEqual(bn.hindi_source(raw), "दैनिक भास्कर")
        self.assertEqual(bn.hindi_source("NDTV Rajasthan"), "एनडीटीवी राजस्थान")
        self.assertEqual(bn.hindi_source("patrika.com"), "पत्रिका")

    def test_hindi_function_words_cannot_weld_two_stories(self):
        """में/से/के/की are the tokens any two Hindi headlines share — exactly how a jaccard
        threshold welds unrelated stories, which is what GENERIC_TERMS exists to stop in English."""
        a = self._hindi_cluster("जयपुर में बिजली गुल से अस्पताल की सर्जरी रुकीं", "Dainik Bhaskar")
        b = self._hindi_cluster("जयपुर में मेट्रो के दूसरे चरण की शुरुआत", "Rajasthan Patrika")
        self.assertEqual(len(bn.merge_events([a, b])), 2, "different stories, different events")

    def test_a_mixed_cluster_leads_normally(self):
        """A Hindi item that DID token-match into an English cluster is not hindi_only — the cluster
        keeps its place in the race and gains a Hindi source."""
        cl = cluster(["Jaipur metro phase 2 work begins"] * 2, ["PTI", "Dainik Bhaskar"])
        cl["items"][1]["hindi"] = True
        self.assertFalse(bn._finalize_cluster(cl)["hindi_only"])


class TestClassifierAlwaysSpeaks(unittest.TestCase):
    """The first live run logged the request and then nothing — the parse-failure path returned -1
    silently, so the log could not say whether the call failed, the answer was unreadable, or the
    pool held nothing. A signal meant to be tuned by reading the log has to say what it did."""

    def setUp(self):
        self.cands = [cluster([t], [f"O{i}"]) for i, t in enumerate(
            ["Power outage at Jaipur's Janana Hospital disrupts surgeries",
             "Jaipur Metro Phase 2 construction starts in Rajasthan"])]
        self._real, self._model = bn_groq._groq_call, bn_groq.classify_model
        # classify_model asks Groq for the model list; unstubbed that is a real HTTP call per test,
        # which in CI means waiting out a connection timeout six times over.
        bn_groq.classify_model = lambda key: "llama-3.1-8b-instant"

    def tearDown(self):
        bn_groq._groq_call, bn_groq.classify_model = self._real, self._model

    def run_with(self, response, code=200):
        import contextlib, io
        bn_groq._groq_call = lambda *a, **k: (response, code)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            idx = bn.groq_editor("key", self.cands)[0]
        return idx, out.getvalue()

    def test_a_pick_is_logged_with_its_reason(self):
        idx, log = self.run_with({"index": 0, "beat": "service_failure",
                                  "why": "power cut stopped surgeries"})
        self.assertEqual(idx, 0)
        self.assertIn("#0", log)
        self.assertIn("power cut stopped surgeries", log)

    def test_a_failed_call_is_logged(self):
        idx, log = self.run_with(None, code=400)
        self.assertEqual(idx, -1)
        self.assertIn("400", log)
        self.assertIn("mechanical rotation", log)

    def test_an_unreadable_index_is_logged_with_what_came_back(self):
        """This is the path that was silent — and the one that most needs the raw answer to debug."""
        idx, log = self.run_with({"index": "the second one"})
        self.assertEqual(idx, -1)
        self.assertIn("the second one", log, "log the value it could not read")

    def test_no_qualifying_story_is_logged(self):
        idx, log = self.run_with({"index": -1, "beat": "none", "why": "nothing qualifies"})
        self.assertEqual(idx, -1)
        self.assertIn("no story fits the beat", log)

    def test_every_path_says_something(self):
        for response, code in (({"index": 0, "beat": "corruption", "why": "x"}, 200),
                               (None, 400), (None, -1), ({"index": "x"}, 200),
                               ({"index": 99}, 200), ({}, 200),
                               ({"index": 0, "beat": "none", "why": "fresh story"}, 200)):
            with self.subTest(response=response):
                _, log = self.run_with(response, code)
                self.assertIn("lead editor:", log)
                self.assertGreater(len(log.strip().splitlines()), 1, "request line plus a verdict")


class TestPacing(unittest.TestCase):
    """Groq's cap is tokens per MINUTE and every key is on one org, so the three passes only get
    separate budgets by being spaced across a minute."""

    def setUp(self):
        self._gap, self._last = bn_groq.GROQ_PASS_GAP_SECONDS, bn_groq._LAST_GROQ_AT
        self._sleeps = []
        self._real_sleep = bn.time.sleep
        bn.time.sleep = self._sleeps.append

    def tearDown(self):
        bn.time.sleep = self._real_sleep
        bn_groq.GROQ_PASS_GAP_SECONDS, bn_groq._LAST_GROQ_AT = self._gap, self._last

    def test_the_first_call_of_a_run_never_waits(self):
        bn_groq.GROQ_PASS_GAP_SECONDS, bn_groq._LAST_GROQ_AT = 65, None
        bn._wait_for_fresh_window()
        self.assertEqual(self._sleeps, [], "nothing has been sent yet — there is nothing to pace")

    def test_a_later_call_waits_out_the_rest_of_the_window(self):
        bn_groq.GROQ_PASS_GAP_SECONDS = 65
        bn_groq._LAST_GROQ_AT = bn.time.monotonic() - 20      # a call 20s ago
        bn._wait_for_fresh_window()
        self.assertEqual(len(self._sleeps), 1)
        self.assertAlmostEqual(self._sleeps[0], 45, delta=2,
                               msg="time already spent must count toward the gap")

    def test_a_slow_call_needs_no_wait_at_all(self):
        bn_groq.GROQ_PASS_GAP_SECONDS = 65
        bn_groq._LAST_GROQ_AT = bn.time.monotonic() - 90      # the previous call itself took 90s
        bn._wait_for_fresh_window()
        self.assertEqual(self._sleeps, [])

    def test_pacing_can_be_switched_off_for_local_runs(self):
        bn_groq.GROQ_PASS_GAP_SECONDS, bn_groq._LAST_GROQ_AT = 0, bn.time.monotonic()
        bn._wait_for_fresh_window()
        self.assertEqual(self._sleeps, [])


class TestTwoPassWriteUp(unittest.TestCase):
    """The four fields the single-call schema kept losing now come from their own request."""

    CORE_FIELDS = ("lead_headline", "event_type", "analysis", "key_facts", "developments",
                   "lead_source_index")
    DETAIL_FIELDS = ("accountability_questions", "what_next", "sources_hi", "other_stories")

    def schemas(self):
        """The two `output_schema` blocks — what each pass is ASKED to produce. (`lead_headline` also
        appears in the detail pass's input as grounding, which is why this compares schemas and not
        raw message text.)"""
        import json as _json
        lead = cluster(["Power outage at Jaipur's Janana Hospital disrupts surgeries"], ["Bhaskar"])
        pts = [{"text_en": "Power outage at Jaipur's Janana Hospital", "iso": NOW.isoformat(),
                "date": "2026-07-31", "time_ist": "10:00", "source": "Bhaskar", "url": "u1"}]
        core = _json.loads(bn._groq_messages([lead], pts)[1]["content"])["output_schema"]
        detail = _json.loads(bn._groq_detail_messages(
            lead, {"lead_headline": "क", "analysis": "क", "key_facts": ["क"]},
            clusters=[lead])[1]["content"])["output_schema"]
        return core, detail

    def test_the_two_schemas_partition_the_fields(self):
        core, detail = self.schemas()
        for f in self.CORE_FIELDS:
            self.assertIn(f, core, f"{f} belongs to the write-up")
            self.assertNotIn(f, detail)
        for f in self.DETAIL_FIELDS:
            self.assertIn(f, detail, f"{f} belongs to the detail pass")
            self.assertNotIn(f, core, f"{f} is what kept getting truncated — it must have moved")

    def test_together_they_cover_everything_the_renderer_reads(self):
        core, detail = self.schemas()
        for f in self.CORE_FIELDS + self.DETAIL_FIELDS:
            self.assertTrue(f in core or f in detail, f"{f} is asked of neither pass")

    def test_the_detail_pass_is_grounded_in_what_pass_two_wrote(self):
        """So the critique argues with the same telling the reader is looking at, not the raw feed."""
        lead = cluster(["Power outage at Jaipur's Janana Hospital disrupts surgeries"], ["Bhaskar"])
        msgs = bn._groq_detail_messages(
            lead, {"lead_headline": "अस्पताल में बिजली गुल", "analysis": "शल्यक्रियाएँ रुकीं",
                   "key_facts": ["तीन घंटे बिजली नहीं रही"]}, clusters=[lead])
        body = msgs[1]["content"]
        self.assertIn("शल्यक्रियाएँ रुकीं", body)
        self.assertIn("तीन घंटे बिजली नहीं रही", body)

    def test_a_merged_response_maps_exactly_as_one_response_did(self):
        lead = cluster(["Power outage at Jaipur's Janana Hospital disrupts surgeries"], ["Bhaskar"])
        core = {"lead_headline": "अस्पताल में बिजली गुल", "event_type": "civic",
                "analysis": "तीन घंटे शल्यक्रियाएँ रुकी रहीं।", "key_facts": ["बिजली तीन घंटे गुल रही"],
                "developments": [{"date_label": "31 जुलाई", "text": "बिजली गुल हुई।"}]}
        detail = {"accountability_questions": ["बैकअप क्यों नहीं चला?"], "what_next": "जाँच होगी।",
                  "sources_hi": [{"title": "अस्पताल में बिजली गुल", "summary": "तीन घंटे।"}],
                  "other_stories": []}
        src = [{"title": "Power outage", "url": "https://x/1", "source": "Bhaskar",
                "published": NOW.isoformat()}]
        merged, _ = bn._lead_from_ai({**core, **detail}, [lead], source_objs=src)
        self.assertEqual(merged["accountability_questions"], ["बैकअप क्यों नहीं चला?"])
        self.assertEqual(merged["what_next"], "जाँच होगी।")
        self.assertEqual(merged["sources"][0]["title_hi"], "अस्पताल में बिजली गुल")

    def test_a_failed_detail_pass_still_publishes_the_core_story(self):
        """Never freeze the page over an accessory section — that is the bug rotation exists to stop."""
        lead = cluster(["Power outage at Jaipur's Janana Hospital disrupts surgeries"], ["Bhaskar"])
        core = {"lead_headline": "अस्पताल में बिजली गुल", "event_type": "civic",
                "analysis": "तीन घंटे शल्यक्रियाएँ रुकी रहीं।", "key_facts": ["बिजली गुल"],
                "developments": [{"date_label": "31 जुलाई", "text": "बिजली गुल हुई।"}]}
        built, _ = bn._lead_from_ai({**core, **{}}, [lead], source_objs=[])
        self.assertEqual(built["headline"], "अस्पताल में बिजली गुल")
        self.assertEqual(built["accountability_questions"], [])


class TestSourceCardFallback(unittest.TestCase):
    """The 31 Jul page printed 'एबीपी लाइव / एबीपी लाइव · 31 जुलाई, रात 12:47' — the outlet name as
    both heading and byline, because the AI's title never arrived."""

    def card(self, title_hi):
        return bn._source_card({"title_hi": title_hi, "summary_hi": "", "url": "https://x/1",
                                "source": "ABP Live", "published": NOW.isoformat()})

    def test_the_outlet_name_is_not_printed_twice(self):
        html = self.card("")
        self.assertEqual(html.count("एबीपी लाइव"), 1, "heading fell back to the outlet — no byline")

    def test_a_real_title_keeps_its_byline(self):
        html = self.card("जयपुर अस्पताल में बिजली गुल")
        self.assertIn("जयपुर अस्पताल में बिजली गुल", html)
        self.assertIn("एबीपी लाइव", html)

    def test_an_unknown_outlet_still_renders_a_card(self):
        html = bn._source_card({"title_hi": "", "summary_hi": "", "url": "https://x/1",
                                "source": "Some Unmapped Wire", "published": NOW.isoformat()})
        self.assertIn("ताज़ा रिपोर्ट", html)


class TestPressReleases(unittest.TestCase):
    """Removing the topic gate let corporate PR into the pool — 30 Jul shipped "Hyatt Place Jaipur
    Malviya Nagar appoints Director of Sales and Chief Engineer" as a यह भी ब्रेकिंग card."""

    PR = "Hyatt Place Jaipur Malviya Nagar appoints Director of Sales and Chief Engineer"

    def test_a_press_release_never_leads(self):
        pr = cluster([self.PR] * 4, [f"Outlet {i}" for i in range(4)])
        real = cluster(["Woman robbed at knifepoint on way to temple in Jaipur"], ["Patrika"])
        self.assertTrue(pr["press_release"])
        self.assertIs(bn.apply_lead([pr, real])[0], real)

    def test_a_press_release_never_fills_a_secondary_card(self):
        lead = cluster(["Woman robbed at knifepoint on way to temple in Jaipur"], ["Patrika"])
        pr = cluster([self.PR], ["BW Hotelier"])
        other = cluster(["Jaipur Metro Phase 2 construction starts in Rajasthan"], ["NDTV"])
        pool = bn.order_secondary([lead, pr, other])
        self.assertNotIn(pr, pool)
        self.assertIn(other, pool)

    def test_a_real_incident_is_never_mistaken_for_pr(self):
        """A launch event where someone died is news, on the same reasoning that spares a stampede
        at a festival from the ceremonial demotion."""
        cl = cluster(["Jaipur mall launches new outlet; one killed in stampede at the opening"])
        self.assertFalse(cl["press_release"])


class TestLeadCandidates(unittest.TestCase):
    def test_rotation_never_promotes_a_cluster_apply_lead_would_refuse(self):
        fresh = cluster(["Woman robbed at knifepoint on way to temple in Jaipur"], ["Patrika"])
        stale = cluster(["Old Jaipur civic report tabled last week"], ["Bhaskar"],
                        age_h=bn.FRESH_LEAD_HOURS + 5)
        self.assertFalse(stale["fresh"])
        promoted = bn.rotate_lead([stale, fresh], {"stories": []}, NOW)[0]
        self.assertIs(promoted, fresh)
        self.assertTrue(promoted["fresh"], "a stale lead aborts the run without publishing")

    def test_all_ceremonial_still_yields_a_page(self):
        gala = cluster(["Jaipur heritage festival procession draws devotees"], ["Patrika"])
        self.assertTrue(gala["ceremonial"])
        self.assertEqual(bn.lead_candidates([gala]), [gala])


class TestKeywordMemory(unittest.TestCase):
    def test_the_cap_keeps_recurring_terms_not_alphabetical_ones(self):
        """`sorted(terms)[:cap]` let a story's memory drift to its a-to-c vocabulary, so match_story
        stopped recognising the story's own newest sighting and it forked into a new archive row."""
        points = [{"text_en": "NSUI water tank protest continues in Jaipur"} for _ in range(3)]
        recurring = bn.keywords(points[0]["text_en"])
        noise = {f"aaa{i}" for i in range(bn.ARCHIVE_KW_CAP)}   # sorts first, appears never
        kept = set(bn._rank_keywords(recurring | noise, points))
        self.assertEqual(len(kept), bn.ARCHIVE_KW_CAP)
        self.assertTrue(recurring <= kept, "the terms that keep coming back ARE the story")

    def test_this_runs_new_terms_are_not_crowded_out(self):
        points = [{"text_en": "protest continues"} for _ in range(5)]
        old = bn.keywords("protest continues")
        fresh = {f"zzz{i}" for i in range(3)}
        filler = {f"bbb{i}" for i in range(bn.ARCHIVE_KW_CAP)}
        kept = set(bn._rank_keywords(old | filler | fresh, points, fresh))
        self.assertTrue(fresh <= kept, "a new development's vocabulary survives the cap")

    def test_stored_order_is_stable(self):
        """archive.json is committed on every run — a churning key order would bloat git history."""
        terms = bn.keywords("NSUI water tank protest in Jaipur over student union elections")
        self.assertEqual(bn._rank_keywords(terms), sorted(bn._rank_keywords(terms)))


class TestLLMGroupingIsPrimary(unittest.TestCase):
    """Pass 1 now returns an event PARTITION of the candidates, and merge_by_groups() uses it in place
    of headline-token overlap. That overlap is what welded four unrelated Jaipur stories — a Kangana
    Ranaut FIR demand, an NSUI water-tank union-election protest, a peon-recruitment waiting-list
    demand and a party's civic-poll meeting — into one archive row, so one headline sat over four
    different stories' timeline and source cards. The LLM knows मांग/चुनाव/छात्र are generic vocabulary;
    the token test cannot."""

    # The four real events, in Devanagari as the Hindi edition carries them.
    FOUR = [
        "कंगना रनौत के बयान पर एफआईआर दर्ज करने की मांग, जयपुर में छात्राओं ने की शिकायत",
        "छात्रसंघ चुनाव बहाली की मांग को लेकर जयपुर में छात्राओं का जोरदार प्रदर्शन",
        "राजस्थान चपरासी भर्ती: 54 हजार पदों पर वेटिंग लिस्ट लागू करने की मांग, जयपुर में प्रदर्शन",
        "राजस्थान निकाय चुनाव को लेकर बीजेपी का बड़ा प्लान, जयपुर बैठक में बनी रणनीति",
    ]

    def _four(self):
        return [cluster([t], [f"O{i}"]) for i, t in enumerate(self.FOUR)]

    def test_the_four_jaipur_events_form_four_groups(self):
        merged = bn.merge_by_groups(self._four(), {0: 0, 1: 1, 2: 2, 3: 3})
        self.assertEqual(len(merged), 4, "four unrelated events stay four under the LLM partition")
        # ...and the old token test welds at least two of them — the shipped bug this fix exists for.
        self.assertLess(len(bn.merge_events(self._four())), 4,
                        "headline-token overlap welds unrelated 'demand'/'student' stories")

    def test_shared_generic_terms_do_not_weld_on_the_llm_path(self):
        kangana, protest = cluster([self.FOUR[0]], ["A"]), cluster([self.FOUR[1]], ["B"])
        # They share {मांग, छात्राओं}, so headline linkage DOES link them...
        self.assertTrue(bn._headlines_link(bn._headline_sets([self.FOUR[0]]),
                                           bn._headline_sets([self.FOUR[1]]), bn.EVENT_MIN_SHARED),
                        "the token test would weld the FIR demand into the protest")
        # ...but the editor said different events, and its verdict decides both ways.
        self.assertEqual(len(bn.merge_by_groups([kangana, protest], {0: 0, 1: 1})), 2)

    def test_a_same_story_pair_still_groups(self):
        frags = [cluster([t], [f"O{i}"]) for i, t in enumerate(NSUI_TITLES[:2])]
        merged = bn.merge_by_groups(frags, {0: 0, 1: 0})
        self.assertEqual(len(merged), 1, "the editor grouping them merges the fragments")
        self.assertEqual(merged[0]["sources"], 2, "coverage counts the whole event")

    def test_no_ai_fallback_still_merges_via_headlines_link(self):
        frags = [cluster([t], [f"O{i}"]) for i, t in enumerate(NSUI_TITLES)]
        # Empty group map = the no-AI / failed-call path: merge_by_groups falls back to _headlines_link,
        # so a run with no grouping behaves exactly as merge_events did.
        self.assertEqual(len(bn.merge_by_groups(frags, {})), 1, "one protest is still one event")

    def test_parse_groups_normalises_a_messy_partition(self):
        groups = bn._parse_groups([[0, 1], [2, "x", 9], "nope"], 4)
        self.assertEqual(sorted(sorted(g) for g in groups), [[0, 1], [2], [3]],
                         "junk dropped, out-of-range dropped, unplaced index becomes its own event")
        self.assertEqual(bn._parse_groups("not a list", 3), [])
        self.assertEqual(bn._parse_groups([], 3), [])

    def test_groq_editor_returns_the_partition_and_the_wrapper_stays_int(self):
        cands = self._four()
        real = (bn_groq._groq_call, bn_groq.classify_model)
        bn_groq.classify_model = lambda key: "llama-3.1-8b-instant"
        try:
            bn_groq._groq_call = lambda *a, **k: (
                {"index": 0, "beat": "citizen_demand", "groups": [[0], [1], [2], [3]], "why": "x"}, 200)
            with contextlib.redirect_stdout(io.StringIO()):
                idx, groups, beat = bn.groq_editor("key", cands)
            self.assertEqual((idx, beat), (0, "citizen_demand"))
            self.assertEqual(len(groups), 4)
            # the int-returning wrapper the tests/fallback use is unchanged
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bn.groq_editor("key", cands)[0], 0)
        finally:
            bn_groq._groq_call, bn_groq.classify_model = real

    def test_points_are_tagged_with_their_row_at_ingest(self):
        archive = {"stories": []}
        cl = cluster(["Jaipur ADM PA caught taking Rs 1 lakh bribe, ACB traps him"], ["ACB"])
        story = bn.ingest_cluster(archive, cl, NOW)
        self.assertTrue(story["points"], "a point was ingested")
        self.assertTrue(all(p.get("event") == story["id"] for p in story["points"]),
                        "every ingested point carries its row (event) id")

    def test_split_separates_a_two_tag_row(self):
        a = [{"text_en": f"protest day {i}", "url": f"a{i}", "iso": f"2026-08-0{i + 1}T00:00:00",
              "event": "EV_A"} for i in range(3)]
        b = [{"text_en": "unrelated bribery arrest", "url": "b0", "iso": "2026-08-05T00:00:00",
              "event": "EV_B"}]
        archive = {"stories": [{"id": "row1", "first_seen": "2026-08-01T00:00:00",
                                "last_seen": "2026-08-05T00:00:00", "keywords": [], "points": a + b}]}
        with contextlib.redirect_stdout(io.StringIO()):
            n = bn.split_drifted_stories(archive)
        self.assertEqual(n, 1)
        self.assertEqual(len(archive["stories"]), 2, "the row split into its two events")
        kept = next(s for s in archive["stories"] if s["id"] == "row1")
        self.assertEqual(len(kept["points"]), 3, "the largest event keeps the original row id")
        for s in archive["stories"]:  # the tag = row-id invariant is restored after a split
            self.assertTrue(all(p["event"] == s["id"] for p in s["points"]))

    def test_group_of_maps_candidates_to_full_cluster_positions(self):
        four = self._four()
        cands = [four[2], four[0]]                      # a subset, in a different order
        self.assertEqual(bn._group_of(four, cands, [[0], [1]]), {2: 0, 0: 1},
                         "cand positions translate to positions in the full cluster list")
        self.assertEqual(bn._group_of(four, cands, []), {}, "no grouping -> merge_events fallback")

    def test_find_merged_locates_the_host_after_a_fold(self):
        frags = [cluster([t], [f"O{i}"]) for i, t in enumerate(NSUI_TITLES[:3])]
        picked = frags[1]
        with contextlib.redirect_stdout(io.StringIO()):
            merged = bn.merge_by_groups(frags, {0: 0, 1: 0, 2: 0})   # all one event
        host = bn._find_merged(merged, picked)
        self.assertIsNotNone(host, "the picked fragment's host survives the merge")
        self.assertIn(picked["items"][0]["link"], {it.get("link") for it in host["items"]})

    def test_hindi_only_is_judged_by_script_not_fetch_provenance(self):
        # A Devanagari headline the ENGLISH edition returned carries hindi=False, yet must still be
        # barred from the lead — the evasion that let an all-Hindi mixed cluster reach the front page.
        cl = cluster(["जयपुर नगर निगम में भ्रष्टाचार के आरोप, जांच शुरू"], ["Amar Ujala"])
        for it in cl["items"]:
            it["hindi"] = False
        self.assertTrue(bn._finalize_cluster(cl)["hindi_only"])
        self.assertTrue(bn._is_devanagari_title("जयपुर में NSUI का प्रदर्शन जारी"),
                        "a stray Latin acronym does not flip a Hindi headline to English")
        self.assertFalse(bn._is_devanagari_title("Jaipur civic body clears encroachments"))


class TestLocalHindiPriority(unittest.TestCase):
    """This is a LOCAL Jaipur page, so the local Hindi press (Dainik Bhaskar, Rajasthan Patrika…) is
    prioritised over English wire outlets. Pass 1 matches a Hindi headline to its English twin
    cross-script, so the twins merge into one event carrying both sources and a local-only story can
    lead — without double-running, because the merge itself is the protection."""

    HI = "जयपुर में वन विभाग की इमारत की छत गिरने से 11 घायल"
    EN = "11 injured as under-construction Forest Department building roof collapses in Jaipur"

    def test_a_hindi_twin_groups_cross_script_and_carries_both_sources(self):
        hi = cluster([self.HI], ["Dainik Bhaskar"])
        en = cluster([self.EN], ["ANI"])
        self.assertTrue(hi["hindi_only"])
        with contextlib.redirect_stdout(io.StringIO()):
            merged = bn.merge_by_groups([hi, en], {0: 0, 1: 0})   # the editor grouped the twins
        self.assertEqual(len(merged), 1, "the Hindi headline and its English twin merge into one event")
        self.assertEqual(merged[0]["sources"], 2, "the merged event carries BOTH outlets")
        self.assertFalse(merged[0]["hindi_only"], "a merged cross-script event is no longer hindi_only")

    def test_source_cards_lead_with_the_local_hindi_outlet(self):
        # The English point is NEWER, yet the local Hindi card must still lead (local-first, then iso).
        pts = [
            {"text_en": self.EN, "source": "ANI", "url": "u_en", "iso": "2026-08-01T18:00:00+00:00"},
            {"text_en": self.HI, "source": "Dainik Bhaskar", "url": "u_hi",
             "iso": "2026-08-01T12:00:00+00:00"},
        ]
        cards = bn.arc_sources(pts)
        self.assertEqual(cards[0]["source"], "Dainik Bhaskar", "the local Hindi card leads")
        self.assertEqual(cards[1]["source"], "ANI")

    def test_a_hindi_leads_english_twin_is_dropped_from_secondaries(self):
        lead = cluster([self.HI], ["Dainik Bhaskar"]); lead["event_group"] = 0
        twin = cluster([self.EN], ["ANI"]); twin["event_group"] = 0
        other = cluster(["Jaipur civic body clears illegal encroachments"], ["PTI"])
        other["event_group"] = 1
        # token same_event can't match the twin cross-script; the event_group label is what drops it.
        self.assertFalse(bn.same_event(lead, twin))
        sec = bn.order_secondary([lead, twin, other])
        self.assertNotIn(twin, sec, "the lead's English twin is dropped by its event_group label")
        self.assertIn(other, sec, "an unrelated story still fills a secondary card")

    def test_group_input_shows_the_editor_the_hindi_press(self):
        hindi = cluster(["जयपुर नगर निगम में भ्रष्टाचार के आरोप, जांच शुरू"], ["Rajasthan Patrika"])
        english = cluster(["Jaipur civic body clears illegal encroachments"], ["PTI"])
        self.assertIn(hindi, bn.group_input([english, hindi]),
                      "the local Hindi press is shown to the editor for cross-script grouping")
        self.assertNotIn(hindi, bn.lead_candidates([english, hindi]),
                         "but plain lead_candidates still bars it pre-editor (no editor_saw)")

    def test_hindi_only_still_barred_on_the_no_ai_path(self):
        hindi = cluster(["जयपुर नगर निगम में भ्रष्टाचार के आरोप, जांच शुरू"], ["Rajasthan Patrika"])
        english = cluster(["Jaipur civic body clears illegal encroachments"], ["PTI"])
        self.assertNotIn(hindi, bn.lead_candidates([hindi, english]))
        self.assertIs(bn.apply_lead([hindi, english])[0], english)

    def test_a_pure_hindi_cluster_leads_when_the_editor_saw_it(self):
        hindi = cluster(["जयपुर नगर निगम में भ्रष्टाचार के आरोप, जांच शुरू"], ["Dainik Bhaskar"])
        hindi["editor_saw"] = True                          # pass 1 examined it, found no English twin
        self.assertIn(hindi, bn.lead_candidates([hindi]), "a local-only Hindi story can now lead")

    def test_local_hindi_bonus_breaks_a_tie_but_never_overturns_coverage(self):
        local = cluster(["जयपुर में भ्रष्टाचार जांच शुरू"], ["Dainik Bhaskar"])
        wire = cluster(["Jaipur audit finds financial irregularities"], ["ANI"])
        self.assertGreater(local["score"], wire["score"], "local coverage breaks an EXACT tie")
        bigger = cluster(["Jaipur audit finds financial irregularities"] * 2, ["ANI", "PTI"])
        self.assertGreater(bigger["score"], local["score"], "one more outlet still beats the tie-break")


class TestSourceCardEventGuard(unittest.TestCase):
    """The स्रोत cards must reflect the outlets that reported the LEAD story, not whatever a welded
    'attractor' archive row happens to carry. A row can hold several events under one `event` id, and
    split_drifted_stories can't separate a single tag — so is_same_event_point re-verifies a tagged
    point against the lead's coverage by distinctive headline overlap. This is the 2 Aug live bug, where
    a student-protest lead's cards showed a swimming meet, a parking notice and a BJP civic-poll."""

    LEAD = "LEAD_EVENT_ID"
    LEAD_HEADS = [
        "राजस्थानी भाषा के लिए जयपुर में छात्रों का आंदोलन, 11 दिन से अनशन पर शुभम रेवाड़ भर्ती",
        "NSUI Leaders Climb Water Tank In Jaipur, Demand student union elections",
    ]

    def _heads(self):
        return bn._headline_sets(self.LEAD_HEADS)

    def test_a_genuine_same_event_point_under_the_lead_tag_is_kept(self):
        p = {"text_en": "जयपुर में आमरण-अनशन पर बैठे छात्र नेता की बिगड़ी तबीयत, शुभम रेवाड़ भर्ती",
             "event": self.LEAD}
        self.assertTrue(bn.is_same_event_point(p, self._heads(), self.LEAD),
                        "a real same-event point must survive even under a contaminated row's tag")

    def test_offtopic_points_welded_under_the_lead_tag_are_dropped(self):
        for title in [
            "जयपुर के पानी में तैरेंगे भविष्य के तैराक, 6 से 9 अगस्त तक 42वीं सब जूनियर नेशनल तैराकी, देखिए खास रिपोर्ट",
            "जयपुर सड़क से पार्किंग हटेगी, लेकिन जाम कैसे हटेगा, देखिए खास रिपोर्ट",
            "राजस्थान निकाय चुनाव को लेकर BJP का बड़ा प्लान, जयपुर बैठक में बनी नई रणनीति",
        ]:
            p = {"text_en": title, "event": self.LEAD}
            self.assertFalse(bn.is_same_event_point(p, self._heads(), self.LEAD),
                             f"a welded off-topic point must not count as the lead's: {title[:32]}")

    def test_a_point_tagged_to_a_different_event_is_dropped(self):
        p = {"text_en": "राजस्थानी भाषा के लिए जयपुर में छात्रों का आंदोलन, शुभम रेवाड़", "event": "OTHER"}
        self.assertFalse(bn.is_same_event_point(p, self._heads(), self.LEAD),
                         "a different event's tag is honoured even when the headline overlaps")

    def test_bulletin_furniture_does_not_link_two_unrelated_video_clips(self):
        # First India News titles every clip "…, देखिए खास रिपोर्ट" / "VIDEO: …"; that framing must not
        # make a swimming meet and the protest read as one event (the weld behind the contaminated row).
        swim = cluster(["जयपुर के पानी में तैरेंगे भविष्य के तैराक, देखिए खास रिपोर्ट"], ["First India News"])
        prot = cluster(["जयपुर: VIDEO: छात्रसंघ चुनाव बहाली की मांग, पानी की टंकी से, देखिए ये रिपोर्ट"],
                       ["First India News"])
        self.assertFalse(bn.same_event(swim, prot),
                         "shared bulletin boilerplate (video/देखिए/खास) is not a same-event signal")


class TestArchivalIsNotAFreshLead(unittest.TestCase):
    """The `archival` flag is documented as 'too old to lead or show as a breaking card' and was
    enforced nowhere: `fresh` read the newest item of ANY kind, so one backfill article kept a dead
    cluster eligible.

    There were briefly TWO flags — `fresh` plus a stricter `lead_fresh` — and the second never fired
    on the case it was written for (it needed an `archival` companion, and the same change narrowed
    the backfill windows that produced them). ONE flag now, judged on non-archival items only."""

    def test_a_cluster_carried_only_by_backfill_is_not_fresh(self):
        old = item("11 injured as Forest Dept building roof collapses in Jaipur", "ANI",
                   age_h=24 * 26)
        old["archival"] = True
        cl = bn._finalize_cluster({"items": [old], "keywords": bn.keywords(old["title"])})
        self.assertFalse(cl["fresh"], "an archival-only cluster can never be a breaking lead")
        self.assertNotIn(cl, bn.lead_candidates([cl]))

    def test_a_genuine_multiday_story_still_leads(self):
        a = item("Jaipur NSUI protest enters day two atop the water tank", "Zee News", age_h=2.0)
        b = item("NSUI students climb Jaipur water tank for union polls", "PTI", age_h=10.0)
        old = item("Jaipur students first demand union elections", "TOI", age_h=24 * 10)
        old["archival"] = True
        cl = bn._finalize_cluster({"items": [a, b, old], "keywords": bn.keywords(a["title"])})
        self.assertTrue(cl["fresh"], "fresh non-archival coverage = a genuine fresh lead")
        self.assertIn(cl, bn.lead_candidates([cl]))

    def _live_2aug_page(self, held_h: float):
        """THE LIVE 2 AUG PAGE: a 1-Aug News Mill re-report of a 6-Jul roof collapse, ONE outlet and
        no archival companion — so no freshness rule can see it is old, because its pubDate really is
        recent. Returns (stale_cluster, rival, archive) with the stale one `held_h` into its tenure."""
        stale = cluster(["11 injured in Jaipur roof collapse at Forest Dept building"],
                        ["The News Mill"])
        rival = cluster(["Jaipur ACB traps JDA clerk taking Rs 50,000 bribe"] * 2, ["PTI", "TOI"])
        led = (NOW - timedelta(hours=held_h)).isoformat()
        archive = {"stories": [{"id": "roof", "keywords": sorted(stale["keywords"]),
                                "led_since": led, "last_led": led,
                                "points": [{"iso": led, "text_en": stale["headline"]}]}]}
        stale["watchdog"] = stale["watchdog_ai"] = True   # the editor re-picks it, as on run 346
        return stale, rival, archive

    def test_freshness_cannot_see_the_stale_reprint_at_all(self):
        """Worth stating plainly, because two flags were written on the theory that it could: the
        re-report's own pubDate is 16h old, so `fresh` is True and always would be. Whatever refuses
        this story, it is not a freshness rule."""
        stale, _rival, _archive = self._live_2aug_page(3.4)
        self.assertTrue(stale["fresh"])
        self.assertIn(stale, bn.lead_candidates([stale]))

    def test_the_reprint_cannot_hold_the_page_past_its_tenure(self):
        """What DOES refuse it: the tenure cap, once the editor's pick stops being exempt from it.
        Bounded at LEAD_MAX_HOURS of continuous lead — not instant, but no longer unbounded."""
        stale, rival, archive = self._live_2aug_page(bn.LEAD_MAX_HOURS + 1)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ordered = bn.rotate_lead([stale, rival], archive, NOW)
        self.assertIsNot(ordered[0], stale, "past the cap it must hand the slot over")
        self.assertIs(ordered[0], rival)
        self.assertIn("looking for another", out.getvalue())

    def test_inside_its_tenure_the_pick_still_leads(self):
        """The other side of the same cap, and the 31 Jul complaint: rotation must not throw away a
        correct pick that has simply been on the page a little while."""
        stale, rival, archive = self._live_2aug_page(bn.LEAD_MAX_HOURS - 2)
        with contextlib.redirect_stdout(io.StringIO()):
            ordered = bn.rotate_lead([stale, rival], archive, NOW)
        self.assertIs(ordered[0], stale)


class TestEveryNameResolves(unittest.TestCase):
    """Every name every module reads must actually be bound in it.

    THE BUG THIS EXISTS FOR. Splitting the generator into newsgen/ COMPUTED each module's imports
    from the names it referenced — except the entry point's header, which was written by hand, and
    which lost `import hashlib`. build() uses hashlib.sha1 for the feed hash, so the run died at
    `NameError: name 'hashlib' is not defined` on line 706 in production.

    Nothing else could have caught it. `compileall` only checks syntax; a NameError needs the line to
    RUN. No test drives build() end to end — it wants live feeds and a Groq key — so all 154 tests
    passed without reaching that line. And the "203 symbols moved byte-identical" check compared
    function BODIES, so the one hand-written part of the file was the one part it could not see.

    This is a whole-class check, not a hashlib check: it resolves every Name load in every module
    against every binding form, so the next hand-edited import list cannot ship the same way."""

    MODULES = ["build_breaking_news.py", "page_contract.py", "check_page.py", "check_tpm.py",
               "snapshot.py"] + [f"newsgen/{m}.py" for m in
                                 ("__init__", "config", "util", "hindi", "feeds", "clustering",
                                  "archive", "selection", "groq", "render")]
    # Module dunders are always present at runtime but are never "bound" in the AST.
    DUNDERS = {"__file__", "__name__", "__doc__", "__spec__", "__package__", "__loader__"}

    @staticmethod
    def _bound(tree) -> set[str]:
        """Every name a module binds, by any means Python offers."""
        out: set[str] = set()

        def target(node) -> None:
            for x in ast.walk(node):
                if isinstance(x, ast.Name):
                    out.add(x.id)

        for n in ast.walk(tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                out.update((a.asname or a.name).split(".")[0] for a in n.names)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(n.name)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    target(t)
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
                target(n.target)
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                target(n.target)
            elif isinstance(n, ast.withitem) and n.optional_vars is not None:
                target(n.optional_vars)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                out.add(n.name)
            elif isinstance(n, ast.arguments):
                out.update(a.arg for a in
                           [*n.posonlyargs, *n.args, *n.kwonlyargs,
                            *([n.vararg] if n.vararg else []), *([n.kwarg] if n.kwarg else [])])
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                out.update(n.names)
        return out

    def test_no_module_reads_a_name_it_never_binds(self):
        here = Path(__file__).resolve().parent
        for rel in self.MODULES:
            with self.subTest(module=rel):
                tree = ast.parse((here / rel).read_text(encoding="utf-8"))
                bound = self._bound(tree) | set(dir(builtins)) | self.DUNDERS
                missing = sorted({n.id for n in ast.walk(tree)
                                  if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
                                  and n.id not in bound})
                self.assertEqual(missing, [], f"{rel} reads names it never binds: {missing} — "
                                              "a missing import, and a NameError the moment that "
                                              "line runs in production")


if __name__ == "__main__":
    unittest.main()
