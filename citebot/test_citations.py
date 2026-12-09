"""Article citations between national and EU law, and the EU scope of member states. No network."""

from __future__ import annotations

import unittest
from unittest import mock

from citebot import citations, core


def found(code: str, text: str) -> list[tuple[str, str]]:
    return [(celex, article) for celex, article, _words in citations.mentions(code, text)]


class MentionsTest(unittest.TestCase):
    def test_german_forms(self) -> None:
        self.assertEqual(found("de", "nach Artikel 60 Absatz 1 der Verordnung (EU) 2023/1114."), [("32023R1114", "60")])
        self.assertEqual(found("li", "Art. 9 Abs. 2 der Richtlinie (EU) 2015/849"), [("32015L0849", "9")])
        self.assertEqual(found("at", "des Art. 4 Abs. 1 Nr. 36 der Verordnung (EU) Nr. 575/2013"), [("32013R0575", "4")])
        self.assertEqual(found("at", "Art. 56 Unterabsatz 1 lit. g der Richtlinie 2013/36/EU"), [("32013L0036", "56")])

    def test_estonian_forms(self) -> None:
        self.assertEqual(found("ee", "määruse (EL) 2016/679 artiklis 57"), [("32016R0679", "57")])
        self.assertEqual(found("ee", "direktiivi (EL) 2015/849 artikli 31 lõike 10 alusel"), [("32015L0849", "31")])

    def test_lists_and_ranges_but_not_paragraph_numbers(self) -> None:
        self.assertEqual([a for _c, a in found("de", "Artikel 15, 16 und 18 der Verordnung (EU) 2016/679")], ["15", "16", "18"])
        self.assertEqual([a for _c, a in found("de", "Artikeln 15 bis 18 der Verordnung (EU) 2016/679")], ["15", "16", "17", "18"])
        self.assertEqual([a for _c, a in found("de", "Art. 6 Abs. 1 und 4 der Verordnung (EU) 2016/679")], ["6"])

    def test_an_article_not_tied_to_the_act_is_not_a_link(self) -> None:
        self.assertEqual(found("de", "Art. 5 dieses Gesetzes und die Verordnung (EU) 2016/679"), [])
        self.assertEqual(found("ch", "Art. 5 der Verordnung (EU) 2016/679"), [])


class EuScopeTest(unittest.TestCase):
    def scope(self, question: str, codes: str | None = None) -> list[str] | None:
        offered = {"EU", "DE", "EE", "LI", "CH", "NL", "AT"}
        with mock.patch.object(core, "offered_jurisdictions", return_value=offered):
            return core.search_scope(question, codes).held

    def test_a_member_state_in_the_question_brings_eu_law(self) -> None:
        self.assertEqual(self.scope("in Germany, when must a data breach be reported"), ["DE", "EU"])
        self.assertEqual(self.scope("Estonian rules for crypto-asset service providers"), ["EE", "EU"])

    def test_others_and_explicit_lists_are_unchanged(self) -> None:
        self.assertEqual(self.scope("in Switzerland, who must report"), ["CH"])
        self.assertEqual(self.scope("in Liechtenstein, who must report"), ["LI"])
        self.assertEqual(self.scope("who must report", "de"), ["DE"])


class RepliesTest(unittest.TestCase):
    def test_an_explicit_list_without_eu_says_how_to_add_it(self) -> None:
        from citebot import ask

        self.assertIn("/in de,eu", ask._eu_hint(["DE"]))
        self.assertEqual(ask._eu_hint(["DE", "EU"]), "")
        self.assertEqual(ask._eu_hint(["CH"]), "")

    def test_a_law_that_is_not_read_is_not_reported_as_citing_nothing(self) -> None:
        from citebot import ask
        from citebot.match import Named

        item = Named(jurisdiction="CH", instrument_id="235.1", title="FADP", article="6", heading="", text="x",
                     text_date="", url="", score=0)
        with mock.patch.object(citations, "linked", return_value=[]):
            self.assertIn("only read from", ask._citations(item).text)


if __name__ == "__main__":
    unittest.main()
