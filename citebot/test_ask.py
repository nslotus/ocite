"""Topic menu, previews, same-topic wording, and watches. No network and no mainnet."""

from __future__ import annotations

import json
import os
import sqlite3
import unittest
from unittest import mock
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from citebot.ask import (
    Outgoing,
    followup_keyboard,
    on_equivalent,
    on_free_text,
    on_question,
    question_keyboard,
    start_keyboard,
    topics,
)
from citebot.explain import explain_text, llm_configured
from citebot.watch import add_watch, list_watches, pending_alerts


def _erasure_find(con, question, limit=3, jurisdiction=None, exclude=None):
    from citebot.lookup import cite

    return [cite("GDPR 17"), cite("FADP 6")][:limit]


_ERASURE = _erasure_find



# These tests pin the EU/CH/TR members reviewed before the UK and US were filed (2026-12-06).
_LEGACY = Path(__file__).resolve().parent / "fixtures" / "concept_members_v1.json"
_REAL_MEMBERS = None


def setUpModule() -> None:
    global _REAL_MEMBERS
    from citebot import concepts as _c

    _REAL_MEMBERS = _c.MEMBERS_PATH
    _c.MEMBERS_PATH = _LEGACY
    os.environ["CONCEPT_MEMBERS"] = str(_LEGACY)


def tearDownModule() -> None:
    from citebot import concepts as _c

    _c.MEMBERS_PATH = _REAL_MEMBERS
    os.environ.pop("CONCEPT_MEMBERS", None)

class AskTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._saved = {
            name: os.environ.get(name)
            for name in (
                "CITE_PACK", "ORDERS_DB", "EMBEDDING_PROVIDER", "LLM_PROVIDER", "LLM_API_KEY", "LLM_URL",
                "TYPESAFE_API_KEY",
            )
        }
        os.environ.pop("TYPESAFE_API_KEY", None)
        os.environ["CITE_PACK"] = str(self.root / "pack.db")
        os.environ["ORDERS_DB"] = str(self.root / "orders.db")
        os.environ["EMBEDDING_PROVIDER"] = "none"
        os.environ.pop("LLM_PROVIDER", None)
        os.environ.pop("LLM_API_KEY", None)
        os.environ.pop("LLM_URL", None)
        _pack(self.root / "pack.db")
        self._urlopen = urllib.request.urlopen
        urllib.request.urlopen = self._refuse_network

    def tearDown(self) -> None:
        urllib.request.urlopen = self._urlopen
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    @mock.patch.dict("os.environ", {"TRIP_ENABLED": "1"})  # /trip is off unless this is set
    def test_topics_and_start_buttons(self) -> None:
        found = topics()
        self.assertEqual(
            [item["id"] for item in found],
            ["privacy", "crypto", "aml", "payments", "investment", "travel"],
        )
        for topic in found:
            self.assertGreaterEqual(len(topic["questions"]), 4)
            self.assertLessEqual(len(topic["questions"]), 6)
        labels = [button["text"] for row in start_keyboard()["inline_keyboard"] for button in row]
        self.assertEqual(
            labels,
            ["🔒 Privacy", "🪙 Crypto (MiCA/DLT)", "🔎 AML", "💳 Payments", "📈 Investment services", "🧳 Travel"],
        )
        question = question_keyboard("privacy")["inline_keyboard"][0][0]
        self.assertEqual(question["callback_data"], "ask:privacy:0")
        self.assertLessEqual(len(question["callback_data"].encode()), 64)
        self.assertEqual(next(item for item in found if item["id"] == "travel")["questions"][0]["kind"], "trip")

    @mock.patch.dict("os.environ", {"TRIP_ENABLED": "1"})  # /trip is off unless this is set
    def test_plain_trip_message_goes_to_the_travel_register_when_jev_is_sure(self) -> None:
        with mock.patch("citebot.ask.trip_probability", return_value=0.95), mock.patch(
            "citebot.ask._trip", return_value=Outgoing("trip")
        ) as tripped, mock.patch("citebot.ask._search") as searched:
            self.assertEqual(on_free_text("taking my dog on the train to Germany").text, "trip")
        tripped.assert_called_once_with("taking my dog on the train to Germany")
        searched.assert_not_called()

    def test_plain_message_stays_with_law_search_when_jev_is_unsure_or_absent(self) -> None:
        for probability in (0.5, None):
            with mock.patch("citebot.ask.trip_probability", return_value=probability), mock.patch(
                "citebot.ask._trip"
            ) as tripped, mock.patch("citebot.ask.find", side_effect=_ERASURE):
                outgoing = on_free_text("customer wants their data deleted")
            tripped.assert_not_called()
            self.assertIn("Article 17", outgoing.text)

    def test_plain_question_preview_is_free_of_the_full_text(self) -> None:
        with mock.patch("citebot.ask.trip_probability", return_value=0.0), mock.patch(
            "citebot.ask.find", side_effect=_ERASURE
        ):
            outgoing = on_free_text("customer wants their data deleted")
            from_menu = on_question("privacy", 0)
        self.assertIsNone(outgoing.invoice)
        self.assertIn("Article 17", outgoing.text)
        self.assertIn("Art. 6", outgoing.text)
        self.assertIn("not a compliance opinion", outgoing.text)
        self.assertNotIn("without undue delay", outgoing.text)
        data = [button["callback_data"] for row in outgoing.keyboard["inline_keyboard"] for button in row]
        self.assertIn("open:EU:32016R0679:17", data)
        self.assertIn("open:CH:235.1:6", data)
        for item in data:
            self.assertLessEqual(len(item.encode()), 64)
        self.assertIn("Art. 6", from_menu.text)

    def test_bare_article_number_offers_only_acts_with_that_exact_article(self) -> None:
        with mock.patch("citebot.ask.trip_probability") as routed, mock.patch("citebot.ask.find") as searched:
            outgoing = on_free_text("Art. 17")
            other_spellings = [on_free_text(text).text for text in ("article 17?", "§ 17", "art 17 para 1")]
        routed.assert_not_called()
        searched.assert_not_called()
        self.assertIn("Article 17 is on file in this act", outgoing.text)
        self.assertIn("GDPR", outgoing.text)
        self.assertNotIn("without undue delay", outgoing.text)
        data = [button["callback_data"] for row in outgoing.keyboard["inline_keyboard"] for button in row]
        self.assertEqual(data, ["open:EU:32016R0679:17"])
        self.assertEqual(other_spellings, [outgoing.text] * 3)

    def test_bare_article_number_held_nowhere_is_free_and_names_no_lookalike(self) -> None:
        with mock.patch("citebot.ask.find") as searched:
            outgoing = on_free_text("Art. 17a")
        searched.assert_not_called()
        self.assertIn("No act on file has an Article 17a", outgoing.text)
        self.assertIsNone(outgoing.keyboard)
        self.assertIsNone(outgoing.invoice)

    def test_bare_article_number_in_more_acts_than_the_cap_lists_names_without_a_price(self) -> None:
        con = sqlite3.connect(self.root / "pack.db")
        con.execute(
            "insert into articles values ('EU', '32014L0065', 'Directive 2014/65/EU', '6', 'Exemptions', "
            "'This directive does not apply to insurers.', '2014-05-15', '', 1, 'en', '')"
        )
        con.commit()
        con.close()
        shown = on_free_text("Article 6")
        with mock.patch("citebot.ask.BARE_ARTICLE_MAX", 1):
            listed = on_free_text("Article 6")
        self.assertIn("Article 6 is on file in these acts", shown.text)
        self.assertEqual(len(shown.keyboard["inline_keyboard"]), 2)
        self.assertIn("Article 6 is in 2 acts on file: MiFID II, FADP", listed.text)
        self.assertIsNone(listed.keyboard)
        self.assertIsNone(listed.invoice)

    def test_multi_word_act_names_cite_in_any_spacing_or_case(self) -> None:
        from citebot.lookup import cite

        for text in ("MiFID II Article 1", "mifid ii art. 1", "MiFID-II 1", "mifid2 1"):
            found = cite(text)
            self.assertEqual((found.instrument_id, found.article) if found else None, ("32014L0065", "1"), text)
        self.assertEqual(cite("DSG Art. 6").instrument_id, "235.1")
        self.assertEqual(cite("SR 235.1 32").article, "32")
        self.assertEqual(cite("GDPR Article 17 paragraph 1").article, "17")
        for text in ("the MiFID II article 1", "what is MiFID II 1", "MiFID III 1", "MiFID II Article 99"):
            self.assertIsNone(cite(text), text)

    def test_a_plain_message_that_is_a_citation_answers_without_jev(self) -> None:
        with mock.patch("citebot.ask.trip_probability") as routed, mock.patch("citebot.ask.find") as searched:
            outgoing = on_free_text("MiFID II Article 1")
        routed.assert_not_called()
        searched.assert_not_called()
        self.assertIn("MiFID II Article 1 is on file", outgoing.text)
        self.assertNotIn("applies to investment firms", outgoing.text)
        self.assertIsNone(outgoing.invoice)
        data = [button["callback_data"] for row in outgoing.keyboard["inline_keyboard"] for button in row]
        self.assertEqual(data, ["open:EU:32014L0065:1"])

    def test_a_named_act_or_a_sentence_is_not_a_bare_article(self) -> None:
        from citebot.ask import bare_article

        for text in ("GDPR Article 17", "AI Act art 4a", "what does article 17 say", "17", "Article 4a in Switzerland"):
            self.assertIsNone(bare_article(text), text)
        self.assertEqual(bare_article("ART. 04A"), "4a")

    def test_same_topic_marks_verified_and_unverified_matches(self) -> None:
        checked = on_equivalent("32016R0679", "17")
        self.assertTrue(checked.text.startswith("Same topic elsewhere: CH"))
        self.assertIn("Topic: Erasure of personal data.", checked.text)
        self.assertIn("FADP (SR 235.1) Art. 6 — verified.", checked.text)
        self.assertIn("FADP (SR 235.1) Art. 32 — verified.", checked.text)
        self.assertIn("does not compare the laws", checked.text)
        self.assertNotIn("unverified match", checked.text)
        # The compliance disclaimer is on the paid reply, not repeated on follow-ups.
        self.assertNotIn("not a compliance opinion", checked.text)
        buttons = [button["callback_data"] for row in checked.keyboard["inline_keyboard"] for button in row]
        self.assertIn("open:CH:235.1:6", buttons)
        unverified = on_equivalent("32014L0065", "1")
        self.assertIn("FIDLEG (SR 950.1) (unverified match).", unverified.text)
        self.assertIn("suggestions on the same subject", unverified.text)
        # No Jev here, so no unchecked suggestion is offered.
        self.assertIn("No article on file in the other jurisdiction", unverified.text)
        self.assertIn("FINIG (SR 954.1)", unverified.text)
        self.assertIn("FinfraG (SR 958.1)", unverified.text)
        for reply in (checked, unverified):
            for word in ("equivalent", "stricter", "satisf", "compliant", "allowed"):
                self.assertNotIn(word, reply.text.lower())

    def test_followups_hide_explain_until_an_llm_is_configured(self) -> None:
        self.assertFalse(llm_configured())
        follow = {"articles": [{"jurisdiction": "EU", "instrument_id": "32016R0679", "article": "17"}], "trip": ""}
        labels = [button["text"] for row in followup_keyboard(follow)["inline_keyboard"] for button in row]
        self.assertEqual(labels, ["Show full text", "Same topic elsewhere: CH", "Related", "🔔 Watch changes"])
        self.assertEqual(len(followup_keyboard(follow)["inline_keyboard"]), 2)
        os.environ["LLM_PROVIDER"] = "openai"
        os.environ["LLM_API_KEY"] = "test-key"
        self.assertTrue(llm_configured())
        labels = [button["text"] for row in followup_keyboard(follow)["inline_keyboard"] for button in row]
        self.assertIn("Explain simply", labels)

    def test_watch_is_stored_and_alerts_stay_empty(self) -> None:
        message = add_watch(7, "EU", "32016R0679", "17")
        self.assertIn("if the text on file for this article changes", message)
        add_watch(7, "EU", "32016R0679", "17")
        self.assertEqual(list_watches(7), [("EU", "32016R0679", "17")])
        self.assertEqual(pending_alerts(), [])

    def test_explain_appends_the_disclaimer_and_does_not_call_mainnet(self) -> None:
        os.environ["LLM_PROVIDER"] = "openai"
        os.environ["LLM_API_KEY"] = "test-key"
        os.environ["LLM_URL"] = "https://example.test/v1/chat/completions"
        seen = {}

        def fake(request, timeout=30):
            seen["url"] = request.full_url
            self.assertNotIn("mainnet", request.full_url)
            payload = json.loads(request.data.decode())
            self.assertIn("compliance opinion", payload["messages"][0]["content"])
            body = json.dumps(
                {"choices": [{"message": {"content": "Article 17 lets a person ask for erasure."}}]}
            ).encode()

            class _Response:
                def read(self):
                    return body

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            return _Response()

        urllib.request.urlopen = fake
        text = explain_text("Regulation (EU) 2016/679", "17", "The data subject shall have the right to erasure.")
        self.assertIn("Article 17", text)
        self.assertIn("not a compliance opinion", text)
        self.assertEqual(seen["url"], "https://example.test/v1/chat/completions")

    def _refuse_network(self, *args, **kwargs):
        raise AssertionError("network disabled in tests")


def _pack(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute(
        """
        create table articles (
            jurisdiction text, instrument_id text, title text, article text,
            heading text, text text, text_date text, url text,
            consolidated integer, language text, eli text
        )
        """
    )
    rows = [
        (
            "EU", "32016R0679", "Regulation (EU) 2016/679", "17", "Right to erasure",
            "The data subject shall have the right to erasure of personal data without undue delay.",
            "2016-04-27", "", 1, "en", "",
        ),
        (
            "CH", "235.1", "Bundesgesetz über den Datenschutz", "6", "Grundsätze",
            "Personendaten werden vernichtet oder anonymisiert und unrichtige Daten werden gelöscht.",
            "2023-09-01", "", 1, "de", "",
        ),
        (
            "CH", "235.1", "Bundesgesetz über den Datenschutz", "32", "Rechtsansprüche",
            "Personendaten können gelöscht oder vernichtet werden.",
            "2023-09-01", "", 1, "de", "",
        ),
        (
            "EU", "32014L0065", "Directive 2014/65/EU", "1", "Scope",
            "This directive applies to investment firms.",
            "2014-05-15", "", 1, "en", "",
        ),
    ]
    con.executemany(
        """
        insert into articles
        (jurisdiction, instrument_id, title, article, heading, text, text_date, url, consolidated, language, eli)
        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    con.commit()
    con.close()


if __name__ == "__main__":
    unittest.main()
