"""The looser ways people type a citation. No network, no real pack."""

from __future__ import annotations

import unittest

from citebot import lookup


class ReadingsTest(unittest.TestCase):
    def test_name_moves_to_the_front_and_paragraphs_drop(self) -> None:
        for typed in ("Art. 17 GDPR", "Article 17 of the GDPR", "GDPR 17(1)", "GDPR, 17", "GDPR17", "GDPR 17.1"):
            self.assertIn("GDPR 17", lookup._readings(typed), typed)

    def test_a_decimal_section_number_is_never_shortened(self) -> None:
        self.assertNotIn("PCMLTFA 9", lookup._readings("PCMLTFA 9.99"))

    def test_pipeda_clauses_are_read_as_principles(self) -> None:
        for typed in ("PIPEDA 4.3", "PIPEDA 1.4.3", "PIPEDA 4.3.2", "PIPEDA principle 3", "PIPEDA Sch. 1 4.3"):
            found = lookup._PRINCIPLE.match(typed)
            self.assertIsNotNone(found, typed)
            self.assertEqual(found.group("principle") or found.group("clause"), "3", typed)
        self.assertIsNone(lookup._PRINCIPLE.match("PIPEDA 10.1"))


if __name__ == "__main__":
    unittest.main()
