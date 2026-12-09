"""Austria: turning printed RIS lines into sections. No network, no PDF, no real pack."""

from __future__ import annotations

import unittest

from citebot import jurisdictions, lookup
from citebot.ingest.at_ris import AtRisConverter, join, sections

_LINES = [
    ("part", 269.0, "1. Abschnitt"),
    ("bold", 250.0, "Sorgfaltspflichten"),
    ("body", 105.0, "§ 6. (1) Die Pflichten umfassen für Kryptowerte-"),
    ("body", 85.0, "Dienstleister:"),
    ("body", 109.0, "1. die Feststellung am"),
    ("body", 119.0, "31. Dezember,"),
    ("body", 120.0, "a) auch aus der Ferne"),
    ("body", 85.0, "soweit dies angemessen ist."),
    ("italic", 105.0, "(Anm.: Abs. 2 aufgehoben)"),
    ("italic", 105.0, "§ 7. (Anm.: aufgehoben)"),
    ("part", 85.0, "Beachte für folgende Bestimmung"),
    ("body", 85.0, "zum Bezugszeitraum vgl. § 28"),
    ("bold", 250.0, "Zeitpunkt"),
    ("body", 105.0, "§ 7a. Die Prüfung erfolgt vorher."),
    ("part", 470.0, "Anlage I"),
    ("body", 85.0, "Annex text."),
]


class AtSectionsTest(unittest.TestCase):
    def test_sections_items_notes_and_the_annex(self) -> None:
        held = sections(_LINES)
        self.assertEqual([(n, h) for n, h, _t in held], [("6", "Sorgfaltspflichten"), ("7a", "Zeitpunkt")])
        self.assertEqual(held[0][2], "(1) Die Pflichten umfassen für Kryptowerte-Dienstleister:\n"
                                     "1. die Feststellung am 31. Dezember,\na) auch aus der Ferne\n"
                                     "soweit dies angemessen ist.")
        self.assertEqual(held[1][2], "Die Prüfung erfolgt vorher.")

    def test_a_hyphen_before_und_keeps_its_space(self) -> None:
        self.assertEqual(join("Kredit-", "und Finanzinstitute"), "Kredit- und Finanzinstitute")

    def test_ris_is_never_fetched(self) -> None:
        self.assertTrue(AtRisConverter.offline_only)


class AtCitationTest(unittest.TestCase):
    def test_names_and_labels(self) -> None:
        self.assertEqual(lookup._parse_alias("AT", "FM-GwG § 6"), ("20009769", "6"))
        self.assertEqual(lookup._parse_alias("AT", "ZaDiG 2018 44"), ("20010182", "44"))
        self.assertEqual(lookup._parse_alias("AT", "DSG AT 1"), ("10001597", "1"))
        self.assertEqual(jurisdictions.article_label("AT", "7a", "20009769"), "§ 7a")


if __name__ == "__main__":
    unittest.main()
