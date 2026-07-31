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

import importlib.util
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
        other_watchdog = cluster(["Jaipur civic body engineer suspended after audit finds fake bills"],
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
        by_keyword = cluster(["Jaipur civic engineer suspended after audit finds fake bills"], ["PTI"])
        by_ai = cluster([self.MISSED[2]] , ["Times of India"])
        by_ai["watchdog"] = by_ai["watchdog_ai"] = True
        self.assertTrue(by_keyword["watchdog"])
        self.assertIs(bn.prefer_watchdog([by_keyword, by_ai])[0], by_ai)

    def test_a_failed_classifier_changes_nothing(self):
        """-1 on any failure — no key, HTTP error, junk JSON — and the keyword list decides alone."""
        self.assertEqual(bn.groq_pick_watchdog("", [cluster([t]) for t in self.MISSED]), -1)
        self.assertEqual(bn.groq_pick_watchdog("k", [cluster([self.MISSED[0]])]), -1)  # too few

    def test_the_classifier_prompt_names_the_shapes_the_keywords_miss(self):
        prompt = bn._classify_messages(["a headline"])[0]["content"].lower()
        for shape in ("power cut", "vip", "infection", "judge"):
            self.assertIn(shape, prompt, f"the prompt must teach the {shape} case")

    def test_both_requests_fit_the_cap_together(self):
        """Keys from one Groq org share the 8000 TPM cap, so the pair is the real constraint."""
        sample = [bn.CLASSIFY_SAMPLE_HEADLINE] * bn.CLASSIFY_HEADLINES
        classify = bn._messages_tokens(bn._classify_messages(sample)) + bn.CLASSIFY_MAX_TOKENS
        worst_write_up = bn.TPM_BUDGET   # the preflight never exceeds the budget it is given
        self.assertLessEqual(worst_write_up + classify, bn.GROQ_TPM_LIMIT)

    def test_the_reserve_is_an_upper_bound_on_a_real_request(self):
        import os
        os.environ["GROQ_API_KEY_2"] = "test"
        try:
            real = bn._messages_tokens(bn._classify_messages(self.MISSED)) + bn.CLASSIFY_MAX_TOKENS
            self.assertGreaterEqual(bn.classify_reserve(), real)
        finally:
            os.environ.pop("GROQ_API_KEY_2", None)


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


if __name__ == "__main__":
    unittest.main()
