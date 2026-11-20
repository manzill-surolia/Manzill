"""Topic labels: the hand labels for published pages, and the classifier that
labels every new day.

The hand labels in data/topics.json are the editor's call and are
authoritative. The classifier only has to agree with them often enough to be
trusted with the days nobody labels: the test holds it to MIN_AGREEMENT, and
prints the score so a rule change that moves it is visible.
"""

from __future__ import annotations

import unittest
from html import unescape

from breaking import config, related, syndicate, topics

MIN_AGREEMENT = 0.85


class LabelFileTest(unittest.TestCase):
    def setUp(self):
        self.labels = topics.labels()
        self.on_disk = {d.slug for d in syndicate.scan_archive(config.BREAKING_DIR)}

    def test_every_label_is_a_known_topic(self):
        unknown = {slug: t for slug, t in self.labels.items() if t not in topics.TOPICS}
        self.assertEqual(unknown, {})

    def test_every_labelled_page_exists(self):
        # A day added since is fine (the classifier labels it); a label for a
        # page that does not exist is a typo.
        self.assertEqual(sorted(set(self.labels) - self.on_disk), [])

    def test_every_topic_has_pages(self):
        used = set(self.labels.values())
        self.assertEqual(sorted(set(topics.TOPICS) - used), [])


class ClassifierTest(unittest.TestCase):
    def test_the_classifier_agrees_with_the_hand_labels(self):
        labels = topics.labels()
        days = [d for d in syndicate.scan_archive(config.BREAKING_DIR)
                if d.slug in labels]
        agree = sum(topics.classify(unescape(d.headline), unescape(d.description))
                    == labels[d.slug] for d in days)
        rate = agree / len(days)
        print(f"\n  topic classifier agrees with {agree}/{len(days)} hand labels "
              f"({rate:.0%})")
        self.assertGreaterEqual(rate, MIN_AGREEMENT)

    def test_subject_beats_form(self):
        cases = {
            "नीट परीक्षा रद्द करने की मांग पर छात्रों का प्रदर्शन": "education",
            "एसीबी ने रिश्वत मामले में अदालत से जमानत खारिज करवाई": "corruption",
            "करणी सेना रैली पर पुलिस का लाठीचार्ज": "protest",
            "कांग्रेस कार्यकर्ताओं पर पुलिस लाठीचार्ज": "protest",
            "प्ले स्कूल में बच्ची के यौन उत्पीड़न का मामला": "crime",
            "सरकारी अस्पताल में प्रसूता की मौत": "health",
            "चुनाव आयोग ने बूथ पर दोबारा मतदान का आदेश दिया": "election",
            "जेडीए के बुलडोजर ने 60 दुकानें तोड़ीं": "civic",
        }
        for headline, expected in cases.items():
            with self.subTest(headline=headline):
                self.assertEqual(topics.classify(headline), expected)

    def test_an_unrecognised_story_has_no_topic(self):
        self.assertIsNone(topics.classify("आज का मौसम साफ रहेगा"))

    def test_a_hand_label_wins(self):
        labels = topics.labels()
        slug, label = next(iter(labels.items()))
        self.assertEqual(topics.topic_for(slug, "जेडीए के बुलडोजर ने दुकानें तोड़ीं"),
                         label)


class RealArchiveTest(unittest.TestCase):
    """The related days of real pages share their hand label."""

    def setUp(self):
        self.days = syndicate.scan_archive(config.BREAKING_DIR)
        self.by_slug = {d.slug: d for d in self.days}
        self.labels = topics.labels()

    def pick(self, slug: str):
        d = self.by_slug[slug]
        return related.pick({"headline": unescape(d.headline),
                             "analysis": unescape(d.description)},
                            self.days, page_slug=slug)

    def test_related_days_share_the_page_topic(self):
        for slug in ("2026/08/09", "2026/09/14", "2026/10/03", "2026/10/15",
                     "2026/11/07"):
            with self.subTest(slug=slug):
                topic, cards = self.pick(slug)
                self.assertEqual(topic, self.labels[slug])
                self.assertTrue(cards)
                for card in cards:
                    # A day published after topics.json was written has no
                    # hand label; it is labelled the way related.pick labels
                    # it, by the classifier.
                    other = card["url"].rsplit("/breaking/", 1)[1]
                    d = self.by_slug[other]
                    self.assertEqual(topics.topic_for(other, d.headline,
                                                      d.description),
                                     topic, card["title"])

    def test_every_published_page_has_something_to_show(self):
        empty = [d.slug for d in self.days if not self.pick(d.slug)[1]]
        self.assertEqual(empty, [])


if __name__ == "__main__":
    unittest.main()
