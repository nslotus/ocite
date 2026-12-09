"""Liechtenstein: turning printed PDF lines into articles. No network, no PDF, no real pack."""

from __future__ import annotations

import unittest

from citebot import jurisdictions, lookup
from citebot.ingest.li_gesetze import articles, join

_LINES = [
    ("part", 145.0, "I. Allgemeine Bestimmungen"),
    ("body", 208.0, "Art. 1"),
    ("italic", 170.0, "Gegenstand und Zweck"),
    ("body", 76.0, "1) Dieses Gesetz regelt die Korre-"),
    ("body", 51.0, "spondenz und die Ein-"),
    ("body", 51.0, "und Ausfuhr nach"),
    ("body", 51.0, "Art. 5"),
    ("body", 40.0, "ter"),
    ("body", 37.0, "l ) eine Adresse."),
    ("body", 208.0, "Art. 2"),
    ("body", 76.0, "Aufgehoben"),
    ("body", 208.0, "Art. 3a"),
    ("body", 76.0, "Dieses Gesetz tritt in Kraft."),
    ("body", 76.0, "gez. Alois"),
    ("body", 208.0, "Art. 4"),
    ("body", 76.0, "Transitional text of an amending law."),
]


class LiArticlesTest(unittest.TestCase):
    def test_articles_headings_paragraphs_and_the_end_of_the_law(self) -> None:
        held = articles(_LINES)
        self.assertEqual([n for n, _h, _t in held], ["1", "3a"])  # 2 is repealed, 4 follows the signature
        number, heading, text = held[0]
        self.assertEqual(heading, "Gegenstand und Zweck")
        self.assertEqual(text, "1) Dieses Gesetz regelt die Korrespondenz und die Ein- und Ausfuhr nach Art. 5\n"
                               "lter) eine Adresse.")

    def test_a_hyphen_before_a_capital_is_part_of_the_word(self) -> None:
        self.assertEqual(join("VT-", "Dienstleister"), "VT-Dienstleister")


class LiCitationTest(unittest.TestCase):
    def test_names_and_labels(self) -> None:
        self.assertEqual(lookup._parse_alias("LI", "TVTG 2"), ("2019301000", "2"))
        self.assertEqual(jurisdictions.article_label("LI", "7a", "2009047000"), "Art. 7a")


if __name__ == "__main__":
    unittest.main()
