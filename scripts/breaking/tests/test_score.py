"""The accountability heuristic — what the page can and cannot see.

The scorer is the only stage that runs on every candidate on every run, and the
only one that still works when Groq is unreachable. Two properties matter most:
it must recognise the state harming a citizen as the beat, and it must not
mistake an ordinary crime report for one just because a policeman is quoted in
it. Those are the same sentence minus the actor, so they are tested together.
"""

from __future__ import annotations

import unittest

from breaking import config, score


class StateHarmTest(unittest.TestCase):
    """Harm caused by a state instrument is the beat; harm alone is not."""

    JEEP = "पुलिस जीप ने स्कूटी सवार दो युवतियों को मारी टक्कर, जयपुर रेफर"

    def test_a_state_vehicle_injuring_citizens_clears_the_lead_bar(self):
        self.assertGreaterEqual(score.score_text(self.JEEP), 30)

    def test_it_outranks_a_routine_civic_notice(self):
        notice = ("अकलेरा में ओबीसी महिला की होगी पालिकाध्यक्ष: मनोहरथाना सीट "
                  "अनारक्षित रखी गई, जयपुर में निकली लॉटरी")
        self.assertGreater(score.score_text(self.JEEP), score.score_text(notice))

    def test_the_same_harm_without_a_state_actor_scores_nothing(self):
        private = "जयपुर में स्कूटी सवार दो युवतियों को टक्कर, दोनों घायल"
        self.assertEqual(score.score_text(private), 0)

    def test_a_policeman_merely_registering_a_case_is_not_state_harm(self):
        """The commonest sentence on the wire. If naming any institution were
        enough, every road death in Rajasthan would read as accountability."""
        routine = "जयपुर में सड़क हादसे में एक की मौत, पुलिस ने मामला दर्ज किया"
        self.assertLess(score.score_text(routine), 30)

    def test_custodial_harm_still_scores_far_above_the_bar(self):
        custodial = "जयपुर में पुलिस हिरासत में युवक की मौत, परिजनों का प्रदर्शन"
        self.assertGreaterEqual(score.score_text(custodial), 50)


class BeatDerivationTest(unittest.TestCase):
    """The fallback path needs the real beat, not a hardcoded one."""

    def test_each_beat_is_derivable_from_its_own_vocabulary(self):
        cases = {
            "corruption": "नगर निगम के ठेके में भ्रष्टाचार, रिश्वत मांगने का आरोप",
            "state_excess": "जयपुर में प्रदर्शनकारियों पर पुलिस का लाठीचार्ज",
            "negligence": "जेडीए की लापरवाही से निर्माण में हादसा, जांच के आदेश",
            "citizen_demand": "जयपुर में किसानों का धरना और चक्काजाम, सरकार से मांग",
            "service_failure": "जयपुर में जलभराव और सीवर जाम से लोग परेशान, निगम मौन",
            "oversight": "हाईकोर्ट की फटकार, नगर निगम को अवमानना नोटिस",
        }
        for expected, headline in cases.items():
            with self.subTest(beat=expected):
                self.assertEqual(score.beat_for(headline), expected)

    def test_every_derived_beat_is_one_the_gate_accepts(self):
        for headline in ("नगर निगम में रिश्वत का आरोप",
                         "पुलिस जीप ने राहगीर को मारी टक्कर",
                         "बिजली कटौती और पेयजल संकट से जनता परेशान"):
            with self.subTest(headline=headline):
                self.assertIn(score.beat_for(headline), score._BY_BEAT)

    def test_a_story_with_no_accountability_vocabulary_has_no_beat(self):
        self.assertIsNone(score.beat_for("जयपुर में आज हल्की बारिश, मौसम सुहावना"))


class RegressionTest(unittest.TestCase):
    """Restructuring the dictionary must not move any existing score."""

    # Captured from the scorer before _ACCOUNTABILITY was split by beat.
    KNOWN = {
        "राज्य ने टाइल कार्यकर्ता की सुरक्षा में लापरवाही, ठेकेदार पर हत्या का मामला": 18,
        "ट्रैप कार्रवाई फेल, अब एसीबी में केस दर्ज: एडीएम के रीडर व वरिष्ठ सहायक ने "
        "फैसला पक्ष में सुनाने के नाम पर रिश्वत": 22,
        "बिजली कटौती से परेशान सांसद से की शिकायत": 10,
        "अकलेरा में ओबीसी महिला की होगी पालिकाध्यक्ष: मनोहरथाना सीट अनारक्षित रखी "
        "गई, जयपुर में निकली लॉटरी": 8,
    }

    def test_existing_headlines_score_exactly_as_before(self):
        for headline, expected in self.KNOWN.items():
            with self.subTest(headline=headline[:40]):
                self.assertEqual(score.score_text(headline), expected)

    def test_promotional_copy_is_still_filtered(self):
        self.assertEqual(score.score_text("मंत्री ने किया नए पुल का उद्घाटन"), 0)


if __name__ == "__main__":
    unittest.main()


class StatePoliticsTest(unittest.TestCase):
    """Organised pressure on the state, in the words Jaipur newsrooms use.

    Every headline here is real, and every one of them scored at or near zero
    against the lexicon this replaces — which is how a Congress march on the
    Vidhan Sabha against a media ban in schools was never shown to the editor
    pass at all, while a BRICS tourism working-group press release led the page.
    """

    MARCH = ("स्कूलों में मीडिया बैन पर कांग्रेस का हल्लाबोल, पोद्दार स्कूल से "
             "विधानसभा तक निकला पैदल मार्च")
    ASSEMBLY = ("राजस्थान विधानसभा के बाहर कांग्रेस का प्रदर्शन; बैरिकेड्स पर चढ़े "
                "विधायक, 21 मिनट में सदन स्थगित")

    def test_a_march_on_the_assembly_clears_the_lead_bar(self):
        self.assertGreaterEqual(score.score_text(self.MARCH), 30)

    def test_a_march_on_the_assembly_is_citizen_demand(self):
        self.assertEqual(score.beat_for(self.MARCH), "citizen_demand")

    def test_a_protest_outside_the_house_is_on_a_beat_the_gate_accepts(self):
        self.assertGreaterEqual(score.score_text(self.ASSEMBLY), 30)
        self.assertIn(score.beat_for(self.ASSEMBLY), score._BY_BEAT)

    def test_the_assembly_counts_as_a_public_body(self):
        """Without this the no-institution branch halves every House story."""
        self.assertIn("विधानसभा", config.INSTITUTIONS)
        self.assertIn("सदन", config.INSTITUTIONS)

    def test_a_venue_dateline_is_not_treated_as_out_of_area(self):
        """"पोद्दार स्कूल से विधानसभा तक" names neither जयपुर nor राजस्थान and is
        unmistakably Jaipur. It used to take the −12 out-of-area penalty."""
        self.assertTrue(score.is_local(self.MARCH))


class GovernmentPRTest(unittest.TestCase):
    """A ministry doing its job in public is not news against the state."""

    BRICS = ("जयपुर में द्वितीय ब्रिक्स 2026 पर्यटन कार्यसमूह की बैठक आयोजित, "
             "अंतरराष्ट्रीय प्रतिनिधियों ने सहयोग की पुष्टि की")

    def cluster_of(self, *titles):
        from breaking import cluster as clustering
        from breaking.feeds import Item
        from breaking.util import now_utc
        return clustering.Cluster(items=[
            Item(title=t, url=f"https://ex/{n}", summary="", published=now_utc(),
                 outlet=f"आउटलेट{n}", lang="hi", feed_id="f")
            for n, t in enumerate(titles)])

    def test_an_official_meeting_is_promotional(self):
        self.assertTrue(score.is_promotional(self.cluster_of(self.BRICS)))

    def test_it_is_promotional_however_many_outlets_carry_it(self):
        """Syndication is what made this outrank a single-outlet protest."""
        wide = self.cluster_of(self.BRICS,
                               "ब्रिक्स पर्यटन कार्यसमूह की बैठक जयपुर में हुई",
                               "जयपुर में ब्रिक्स कार्यसमूह की बैठक संपन्न")
        self.assertTrue(score.is_promotional(wide))

    def test_a_neutrally_worded_report_in_the_cluster_does_not_launder_it(self):
        """is_promotional used to read only the freshest headline, so one plain
        report was enough to smuggle the whole event past the check."""
        mixed = self.cluster_of("जयपुर में अंतरराष्ट्रीय प्रतिनिधि पहुंचे",
                                self.BRICS)
        self.assertTrue(score.is_promotional(mixed))

    def test_an_event_that_became_a_confrontation_is_not_promotional(self):
        """The bar is on PR, not on the word "बैठक". A meeting people erupted at
        is the state being confronted, and that is this page's beat."""
        angry = self.cluster_of(
            "जलदाय विभाग की बैठक में भड़के लोग, पेयजल संकट पर हंगामा")
        self.assertFalse(score.is_promotional(angry))

    def test_a_protest_march_is_never_promotional(self):
        self.assertFalse(score.is_promotional(
            self.cluster_of(StatePoliticsTest.MARCH)))


class _Clusters:
    @staticmethod
    def of(*titles):
        from breaking import cluster as clustering
        from breaking.feeds import Item
        from breaking.util import now_utc
        return clustering.Cluster(items=[
            Item(title=t, url=f"https://ex/{n}", summary="", published=now_utc(),
                 outlet=f"आउटलेट{n}", lang="hi", feed_id="f")
            for n, t in enumerate(titles)])


class EntertainmentBarTest(unittest.TestCase):
    """16-17 Nov: a Rajasthan High Court stay on a Sunny Deol film led the page
    for a day. A court ruling on a film is not the state being held to account."""

    # The two clusters the editor actually picked, as the feeds carried them.
    FILM_16 = ("राजस्थान हाईकोर्ट ने सनी देओल की सूर्या को लेकर जारी किया नोटिस, 3 "
               "दिनों में मांगा",
               "हाईकोर्ट का आदेश: सनी देओल की फिल्म 'सूर्या' के प्रदर्शन पर लगाई "
               "रोक, निर्माता को जारी किया नोटिस")
    FILM_17 = ("सनी देओल की ‘सूर्या’ पर मंडराया कानूनी संकट, राजस्थान हाईकोर्ट ने "
               "तीन दिन में मांगा जवाब",
               "राजस्थान हाईकोर्ट ने सनी देओल की फिल्म सूर्या पर लगाई रोक")

    def test_the_film_stay_is_entertainment(self):
        for titles in (self.FILM_16, self.FILM_17):
            with self.subTest(titles=titles[0]):
                cluster = _Clusters.of(*titles)
                self.assertTrue(score.is_entertainment(cluster))
                self.assertEqual(score.barred(cluster), "entertainment news")

    def test_an_english_film_headline_is_entertainment(self):
        self.assertTrue(score.is_entertainment(_Clusters.of(
            "Rajasthan HC stays release of Sunny Deol film Soorya")))

    def test_the_state_acting_against_people_over_a_film_is_still_the_beat(self):
        for title in ("फिल्म की शूटिंग के दौरान पुलिस का लाठीचार्ज, कई घायल",
                      "करणी सेना का फिल्म के विरोध में प्रदर्शन, पुलिस ने हिरासत "
                      "में लिया"):
            with self.subTest(title=title):
                self.assertFalse(score.is_entertainment(_Clusters.of(title)))

    def test_film_style_crime_and_lotteries_are_not_film_news(self):
        for title in ("जयपुर में फिल्मी अंदाज में लूट, बदमाश फरार",
                      "Lottery scam in Jaipur: police arrest three"):
            with self.subTest(title=title):
                self.assertFalse(score.is_entertainment(_Clusters.of(title)))


class OutOfStateBarTest(unittest.TestCase):
    """Stories the editor led with that were another state's news."""

    OTHER_STATES = (
        "अगर किसी ने बरती कोताही तो उसकी खैर नहीं..., पढ़िए गुरुग्राम नगर निगम "
        "का फरमान, अब लापरवाही पर नपेंगे अफसर",
        "करनाल सरकारी अस्पताल में मातृ-शिशु मृत्यु पर लापरवाही का आरोप",
        "हिमाचल में पेंशनरों का सुक्खू सरकार के खिलाफ मोर्चा, डीसी ऑफिस के बाहर "
        "प्रदर्शन",
        "दिल्ली पुलिस ने तिरंगा मार्च से पहले सुरक्षा उपायों को कड़ा किया",
        "Gurugram civic body orders action against negligent officers",
    )

    # Rajasthan stories that must keep their place on the ballot.
    RAJASTHAN = (
        "धौलपुर में पंचायत चुनाव से पहले खूनी संघर्ष, गोलीबारी में युवक की मौत "
        "के बाद 10 हिरासत में",
        "भिलवाड़ा में एसीबी ने दो अधिकारी पर एक लाख रुपये की रिश्वत मांगने के "
        "आरोप में केस दर्ज किया",
        "राजस्थान कोटा से मुंबई तक टाइगर श्रॉफ फायरिंग के आरोपियों को ले जाने में "
        "पुलिस की भूमिका",
        "सुप्रीम कोर्ट ने महेश जोशी को जमानत दी, रिपोर्ट देने की शर्त के साथ",
        "पंजाब नेशनल बैंक की शाखा में 2 करोड़ का घोटाला, मैनेजर गिरफ्तार",
        "दिल्ली रोड पर जेडीए का बुलडोजर, 40 दुकानें तोड़ीं",
    )

    def test_other_states_news_is_barred(self):
        for title in self.OTHER_STATES:
            with self.subTest(title=title):
                cluster = _Clusters.of(title)
                self.assertTrue(score.is_out_of_state(cluster))
                self.assertEqual(score.barred(cluster), "another state's news")

    def test_rajasthan_news_is_not(self):
        for title in self.RAJASTHAN:
            with self.subTest(title=title):
                self.assertFalse(score.is_out_of_state(_Clusters.of(title)))
                self.assertIsNone(score.barred(_Clusters.of(title)))

    def test_one_rajasthan_headline_in_the_cluster_keeps_it_local(self):
        self.assertFalse(score.is_out_of_state(_Clusters.of(
            "दिल्ली में ईडी की छापेमारी",
            "राजस्थान के पूर्व मंत्री के ठिकानों पर ईडी की छापेमारी")))

    def test_government_pr_is_still_named_first(self):
        self.assertEqual(score.barred(_Clusters.of(GovernmentPRTest.BRICS)),
                         "government PR")
