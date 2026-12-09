"""Jev-narrowed search: acts, then articles, then answers. A fake Jev, no network."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot import relevance
from citebot.pack import connect
from citebot.test_api import _pack


def _fake_jev(acts: set[str], pick: str, answers: set[str]):
    """Yes for the named acts, a Choice for `pick`, yes for articles in `answers`."""

    def ask(state, questions, timeout=4):
        if "article" in questions:
            options = questions["article"]["criteria"]
            key = next((k for k, v in options.items() if pick in v), "none")
            return {"article": {"choice": key, "probabilities": {key: 0.9}}}
        out = {}
        for name, question in questions.items():
            text = question["instructions"]
            if name.startswith("act"):
                out[name] = {"noul": 0.9 if any(f"Act: {relevance.ACTS[a]}" in text for a in acts) else 0.05}
            else:
                index = int(name[1:])
                item = state["articles"][index]
                out[name] = {"noul": 0.9 if item["article"] in answers else 0.1}
        return out

    return ask


class RelevanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        path = Path(self.tmp.name) / "pack.db"
        _pack(path)
        patcher = mock.patch.dict(os.environ, {"CITE_PACK": str(path), "TYPESAFE_API_KEY": "test-key",
                                                  "JEV_CACHE": str(Path(self.tmp.name) / "jev_cache.db")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.con = connect()

    def tearDown(self) -> None:
        self.con.close()
        self.tmp.cleanup()

    def test_no_act_applies_means_nothing_held(self) -> None:
        with mock.patch("citebot.jev.ask", side_effect=_fake_jev(set(), "", set())):
            self.assertEqual(relevance.find(self.con, "best pizza in Zurich"), [])

    def test_the_answering_article_is_found_through_its_act(self) -> None:
        with mock.patch("citebot.jev.ask", side_effect=_fake_jev({"32016R0679"}, "Art. 17", {"17"})):
            found = relevance.find(self.con, "customer wants their data deleted")
        self.assertEqual([(item.instrument_id, item.article) for item in found], [("32016R0679", "17")])

    def test_a_candidate_that_does_not_answer_is_dropped(self) -> None:
        with mock.patch("citebot.jev.ask", side_effect=_fake_jev({"32016R0679"}, "Art. 17", set())):
            self.assertEqual(relevance.find(self.con, "customer wants their data deleted"), [])

    def test_jev_failing_returns_none_so_plain_search_stays(self) -> None:
        with mock.patch("citebot.jev.ask", return_value=None):
            self.assertIsNone(relevance.find(self.con, "customer wants their data deleted"))

    def test_without_a_key_jev_is_not_asked(self) -> None:
        os.environ.pop("TYPESAFE_API_KEY", None)
        with mock.patch("citebot.jev.ask") as asked:
            self.assertIsNone(relevance.find(self.con, "customer wants their data deleted"))
        asked.assert_not_called()

    def test_every_held_act_has_an_english_description(self) -> None:
        from citebot.aliases import CH, EU

        self.assertFalse(set(EU.values()) - set(relevance.ACTS))
        self.assertFalse(set(CH.values()) - set(relevance.ACTS))

    def test_passage_keeps_the_part_that_matches(self) -> None:
        text = "filler " * 1000 + "stablecoin means an e-money token " + "filler " * 1000
        self.assertIn("stablecoin", relevance.passage(text, "what is a stablecoin", size=500))


class SearchReplyTest(RelevanceTest):
    def test_nothing_held_is_said_and_nothing_is_offered(self) -> None:
        from citebot.ask import on_free_text

        with mock.patch("citebot.ask.trip_probability", return_value=0.0), mock.patch(
            "citebot.jev.ask", side_effect=_fake_jev(set(), "", set())
        ):
            outgoing = on_free_text("best pizza in Zurich")
        self.assertIn("No article held answers this", outgoing.text)
        self.assertIsNone(outgoing.keyboard)

    def test_swiss_preview_says_german(self) -> None:
        from citebot.ask import _preview_lines
        from citebot.match import Named

        swiss = Named("CH", "235.1", "Datenschutzgesetz", "6", "Grundsätze", "Text", "2025", "", 0, language="de")
        self.assertIn("Swiss text in German (official language version)", _preview_lines([swiss]))


def fake_find(table: dict):
    """A stand-in for relevance.find: returns held articles listed per query, else nothing held."""
    from citebot.lookup import cite

    def find(con, question, limit=3, jurisdiction=None, exclude=None):
        refs = table.get(question, [])
        items = [cite(ref) for ref in refs]
        return [item for item in items if item is not None and (jurisdiction is None or item.jurisdiction == jurisdiction)][:limit]

    return find


def setUpModule() -> None:
    # Searches are counted; keep that out of the real orders database.
    from tempfile import mkdtemp
    from unittest import mock

    global _ORDERS
    _ORDERS = mock.patch.dict(os.environ, {"ORDERS_DB": os.path.join(mkdtemp(), "orders.db")})
    _ORDERS.start()


def tearDownModule() -> None:
    _ORDERS.stop()


if __name__ == "__main__":
    unittest.main()
