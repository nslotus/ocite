"""Nothing is priced unless Jev has read it: Jev down, no key, or a timeout all mean
"nothing held", no Unlock button and no invoice. Also the paid-reply layout rules.
No network, demo payments only."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import unittest
import urllib.error
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot.test_api import _pack

QUESTION = "customer wants their data deleted"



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

class FailClosedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        _pack(root / "pack.db")
        env = {
            "CITE_PACK": str(root / "pack.db"),
            "ORDERS_DB": str(root / "orders.db"),
            "BILLING_DB": str(root / "billing.db"),
            "TYPESAFE_API_KEY": "test-key",
            "JEV_CACHE": str(root / "jev_cache.db"),
            "TELEGRAM_BOT_TOKEN": "123:test",
            "PAY_USDC_ADDRESS": "0x3aAa6b630Fb777C9580Ef1C715942B92eB5DA7E5",
            "PAY_TON_ADDRESS": "",
            "PAY_DEMO": "1",
            "X402_MODE": "demo",
            "EMBEDDING_PROVIDER": "none",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Routing is not under test: every message is a law question here.
        route = mock.patch("citebot.ask.trip_probability", return_value=0.0)
        route.start()
        self.addCleanup(route.stop)
        self.sent: list[tuple[str, dict]] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _telegram(self, text: str) -> list[tuple[str, dict]]:
        from citebot import bot

        def fake_call(_token, method, payload, timeout=40):
            self.sent.append((method, dict(payload)))
            return {"ok": True, "result": {}}

        with mock.patch("citebot.bot._call", side_effect=fake_call):
            bot._init_orders()
            bot._handle("123:test", {"update_id": 1, "message": {"chat": {"id": 42}, "text": text}})
        return self.sent

    def _orders(self) -> int:
        con = sqlite3.connect(os.environ["ORDERS_DB"])
        try:
            return con.execute("select count(*) from orders").fetchone()[0]
        finally:
            con.close()

    def _assert_nothing_held(self) -> None:
        messages = [payload for method, payload in self.sent if method == "sendMessage"]
        self.assertEqual(len(messages), 1)
        self.assertIn("No article held answers this", messages[0]["text"])
        self.assertNotIn("reply_markup", messages[0])
        self.assertEqual(self._orders(), 0)

    def test_jev_down_gives_nothing_held(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            self._telegram(QUESTION)
        self._assert_nothing_held()

    def test_missing_key_gives_nothing_held(self) -> None:
        os.environ.pop("TYPESAFE_API_KEY")
        with mock.patch("citebot.jev.ask") as asked:
            self._telegram(QUESTION)
        asked.assert_not_called()
        self._assert_nothing_held()

    def test_timeout_gives_nothing_held(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=socket.timeout("timed out")):
            self._telegram(QUESTION)
        self._assert_nothing_held()

    def test_api_and_mcp_search_fail_closed(self) -> None:
        from citebot.core import compare, search_answering

        with mock.patch("citebot.jev.ask", return_value=None):
            self.assertEqual(search_answering(QUESTION), [])
            found = compare(QUESTION)
        self.assertIsNone(found.eu)
        self.assertIsNone(found.ch)

    def test_related_and_equivalent_fail_closed(self) -> None:
        from citebot.ask import on_equivalent, on_related
        from citebot.crosswalk import Equivalent

        unmapped = Equivalent("No article in another jurisdiction is filed under the same topic as this one.", [], False)
        with mock.patch("citebot.jev.ask", return_value=None), mock.patch(
            "citebot.ask.equivalent_for", return_value=unmapped
        ):
            related = on_related("32016R0679", "17")
            equivalent = on_equivalent("32016R0679", "17")
        self.assertIn("No related article", related.text)
        self.assertIsNone(related.keyboard)
        self.assertIn("No article on file in the other jurisdiction", equivalent.text)
        self.assertIsNone(equivalent.keyboard)


class PaidReplyTest(FailClosedTest):
    def _paid(self, text: str = "/cite GDPR 17") -> list[dict]:
        self._telegram(text)
        self.sent.clear()
        self._telegram("/paid demo")
        return [payload for method, payload in self.sent if method == "sendMessage"]

    def _update(self, update: dict) -> None:
        from citebot import bot

        def fake_call(_token, method, payload, timeout=40):
            self.sent.append((method, dict(payload)))
            return {"ok": True, "result": {}}

        with mock.patch("citebot.bot._call", side_effect=fake_call):
            bot._init_orders()
            bot._handle("123:test", update)

    def _order_id(self) -> str:
        return next(payload for method, payload in self.sent if method == "sendInvoice")["payload"]

    def _pay(self, order_id: str, charge: str = "charge-1") -> None:
        self._update({"update_id": 2, "message": {
            "chat": {"id": 42}, "from": {"id": 42},
            "successful_payment": {"currency": "XTR", "total_amount": 75,
                                   "invoice_payload": order_id, "telegram_payment_charge_id": charge}}})

    def test_the_invoice_is_in_stars_and_names_no_other_payment(self) -> None:
        with mock.patch.dict(os.environ, {"PRICE_STARS": "75"}):
            self._telegram("/cite GDPR 17")
        invoice = next(p for m, p in self.sent if m == "sendInvoice")
        self.assertEqual(invoice["currency"], "XTR")
        self.assertEqual(invoice["provider_token"], "")
        self.assertEqual(json.loads(invoice["prices"]), [{"label": "Paid reply", "amount": 75}])
        self.assertLessEqual(len(invoice["description"]), 255)
        texts = " ".join(p.get("text", "") for m, p in self.sent) + invoice["description"]
        for word in ("USDC", "USDT", "TON", "0x3aAa"):
            self.assertNotIn(word, texts)

    def test_pre_checkout_is_approved_only_for_an_open_order(self) -> None:
        self._telegram("/cite GDPR 17")
        order_id = self._order_id()
        self._update({"update_id": 3, "pre_checkout_query": {"id": "q1", "currency": "XTR", "invoice_payload": order_id}})
        self._update({"update_id": 4, "pre_checkout_query": {"id": "q2", "currency": "XTR", "invoice_payload": "gone"}})
        answers = [p for m, p in self.sent if m == "answerPreCheckoutQuery"]
        self.assertEqual([(a["pre_checkout_query_id"], a["ok"]) for a in answers], [("q1", "true"), ("q2", "false")])
        self.assertIn("error_message", answers[1])

    def test_a_stars_payment_delivers_once_and_keeps_the_payer_for_a_refund(self) -> None:
        self._telegram("/cite GDPR 17")
        order_id = self._order_id()
        self.sent.clear()
        self._pay(order_id)
        cards = [p for m, p in self.sent if m == "sendMessage"]
        self.assertEqual(len(cards), 1)
        self.assertIn("Article 17", cards[0]["text"])
        con = sqlite3.connect(os.environ["ORDERS_DB"])
        try:
            row = con.execute("select charge_id, asset, payer_id, amount from orders where id = ?", (order_id,)).fetchone()
        finally:
            con.close()
        self.assertEqual(row, ("charge-1", "XTR", 42, 75))
        # The same order paid again: nothing is delivered twice and the Stars go back.
        self.sent.clear()
        self._pay(order_id, charge="charge-2")
        refunds = [p for m, p in self.sent if m == "refundStarPayment"]
        self.assertEqual(refunds, [{"user_id": 42, "telegram_payment_charge_id": "charge-2"}])
        self.assertFalse(any("Article 17" in p.get("text", "") for m, p in self.sent))

    def test_paysupport_privacy_and_start_say_stars(self) -> None:
        for command, expected in (("/paysupport", "refunded in full, in Stars"),
                                  ("/privacy", "TypeSafe (Jev)"),
                                  ("/start", "Telegram Stars")):
            self.sent.clear()
            self._telegram(command)
            text = self.sent[-1][1]["text"]
            self.assertIn(expected, text)
            self.assertNotIn("USDC", text)

    def test_paid_card_layout_and_one_row_of_buttons_on_the_same_message(self) -> None:
        messages = self._paid()
        self.assertEqual(len(messages), 1)
        card = messages[0]
        self.assertEqual(card["parse_mode"], "HTML")
        lines = card["text"].split("\n")
        # Every card opens with the language line (chunk 5), then the plain lead.
        self.assertEqual(lines[0], "<i>EU text in English (official language version)</i>")
        lines = lines[1:]
        self.assertTrue(lines[0].startswith("This is EU law:"))
        self.assertEqual(lines[1], "🇪🇺 <b>GDPR · Article 17 — Right to erasure</b>")
        self.assertTrue(lines[2].startswith("Regulation (EU) 2016/679"))
        self.assertEqual(card["text"].count("not a compliance opinion"), 1)
        rows = json.loads(card["reply_markup"])["inline_keyboard"]
        self.assertEqual([[b["text"] for b in row] for row in rows],
                         [["Show full text", "Same topic elsewhere: CH", "Related"], ["🔔 Watch changes"]])
        self.assertFalse(any("Next to this answer" in m["text"] for m in messages))

    def test_swiss_card_says_german_at_the_top(self) -> None:
        card = self._paid("/cite FADP 6")[0]["text"]
        self.assertTrue(card.startswith("<i>Swiss text in German (official language version)</i>"))

    def test_law_text_is_escaped(self) -> None:
        from citebot.bot import _send

        with mock.patch("citebot.bot._call") as call:
            _send("123:test", 42, "a < b & <script>")
        self.assertEqual(call.call_args.args[2]["text"], "a &lt; b &amp; &lt;script&gt;")

    def test_show_full_text_only_after_payment(self) -> None:
        from citebot.bot import _dispatch, _init_orders

        _init_orders()
        self.assertIn("paid for", _dispatch(42, "full:EU:32016R0679:17").text)
        self._paid()
        full = _dispatch(42, "full:EU:32016R0679:17")
        self.assertTrue(full.html)
        self.assertIn("Right to erasure", full.text)
        # Another chat has not paid.
        self.assertIn("paid for", _dispatch(7, "full:EU:32016R0679:17").text)



ENTRY = {
    "name": "Meat and milk products (personal import, non-EU origin)",
    "jurisdiction": "EU",
    "source": "Commission Delegated Regulation (EU) 2019/2122",
    "status": "verified 2026-10-14",
    "scope": "exemption recorded for this route",
    "covers": "Covers meat and milk products (personal import, non-EU origin), on this route.",
    "label": "Out of scope for this trip",
    "details": ["An exemption covers this trip."],
}
FULL = "Route: from CH to IT on 2026-11-24\nOUT OF SCOPE: meat and milk products. An exemption covers this trip."


class TripPreviewTest(FailClosedTest):
    def _trip_reply(self, charge: bool = True, entries: tuple = (ENTRY,)):
        from citebot.travel_door import TripReply

        body = FULL if charge else "Nothing in the travel register matches this."
        return TripReply(
            charge, "A travel-register answer is ready.", body, entries if charge else (), "CH → IT",
            read_from="can I bring parmesan from Switzerland to Italy", on_date="2026-11-24",
        )

    @mock.patch.dict("os.environ", {"TRIP_ENABLED": "1"})  # /trip is off unless this is set
    def test_trip_shows_a_free_preview_and_no_invoice_until_unlock(self) -> None:
        with mock.patch("citebot.ask.trip_probability", return_value=0.95), mock.patch(
            "citebot.ask.trip", return_value=self._trip_reply()
        ):
            self._telegram("can I bring parmesan from Switzerland to Italy")
        messages = [payload for method, payload in self.sent if method == "sendMessage"]
        self.assertEqual(len(messages), 1)
        preview = messages[0]
        self.assertEqual(preview["parse_mode"], "HTML")
        self.assertIn("<b>EU · Meat and milk products (personal import, non-EU origin)</b>", preview["text"])
        self.assertIn("Commission Delegated Regulation (EU) 2019/2122 · verified 14 October 2026 · exemption recorded for this route", preview["text"])
        self.assertIn("Covers meat and milk products", preview["text"])
        for verdict in ("allowed", "banned", "permitted", "prohibited", "may not", "OUT OF SCOPE"):
            self.assertNotIn(verdict, preview["text"].replace("not a finding that the trip is allowed", ""))
        self.assertNotIn("Pay ", preview["text"])
        rows = json.loads(preview["reply_markup"])["inline_keyboard"]
        self.assertEqual([[b["text"] for b in row] for row in rows], [["Unlock full answer · 75 ⭐"]])
        self.assertEqual(self._orders(), 0)
        # Tapping the button creates the order and only then shows payment instructions.
        from citebot import bot

        buy = rows[0][0]["callback_data"]
        self.sent.clear()
        with mock.patch("citebot.bot._call", side_effect=lambda _t, m, p, timeout=40: self.sent.append((m, dict(p))) or {"ok": True}):
            bot._handle("123:test", {"update_id": 2, "callback_query": {"id": "q", "data": buy, "message": {"chat": {"id": 42}}}})
        invoice = [p for m, p in self.sent if m == "sendInvoice"][0]
        self.assertEqual(invoice["currency"], "XTR")
        self.assertEqual(self._orders(), 1)
        # The paid reply is the full register answer, escaped.
        self.sent.clear()
        self._telegram("/paid demo")
        paid_message = [p for m, p in self.sent if m == "sendMessage"][0]
        paid = paid_message["text"]
        self.assertEqual(paid_message["parse_mode"], "HTML")
        # The same card layout as a paid article, never the old plain text.
        lines = paid.split("\n")
        self.assertEqual(lines[0], "This is the travel register entry for this trip.")
        self.assertEqual(lines[1], "<b>Travel register · CH → IT</b>")
        self.assertIn("<b>EU · Meat and milk products (personal import, non-EU origin)</b>", paid)
        self.assertIn("Commission Delegated Regulation (EU) 2019/2122 · verified 14 October 2026", paid)
        self.assertIn("<i>Out of scope for this trip</i>", paid)
        self.assertIn("An exemption covers this trip.", paid)
        self.assertEqual(paid.count("not a finding that the trip is allowed"), 1)
        self.assertNotIn("OUT OF SCOPE:", paid)
        self.assertNotIn("Route: from", paid)

    @mock.patch.dict("os.environ", {"TRIP_ENABLED": "1"})  # /trip is off unless this is set
    def test_no_matching_rule_says_nothing_held_and_sends_no_invoice(self) -> None:
        with mock.patch("citebot.ask.trip_probability", return_value=0.95), mock.patch(
            "citebot.ask.trip", return_value=self._trip_reply(charge=False)
        ):
            self._telegram("can I bring a unicorn to Italy")
        messages = [payload for method, payload in self.sent if method == "sendMessage"]
        self.assertEqual(len(messages), 1)
        self.assertIn("Nothing in the travel register matches this", messages[0]["text"])
        self.assertNotIn("reply_markup", messages[0])
        self.assertEqual(self._orders(), 0)

    def test_an_offer_cannot_be_bought_from_another_chat(self) -> None:
        from citebot.ask import Invoice
        from citebot.bot import _dispatch, _init_orders, _save_pending

        _init_orders()
        offer_id = _save_pending(42, Invoice("trip", "ready", "body", ""))
        self.assertIn("no longer open", _dispatch(7, f"buy:{offer_id}").text)
        self.assertIsNotNone(_dispatch(42, f"buy:{offer_id}").invoice)



class DocumentCardTest(FailClosedTest):
    def test_paid_document_reply_uses_the_card_layout_with_one_footer(self) -> None:
        from citebot.lookup import cite
        from citebot.present import documents_card

        card = documents_card([cite("GDPR 17"), cite("FADP 6")], ["A paragraph with no match."])
        self.assertIn("<b>GDPR · Article 17 — Right to erasure</b>", card)
        self.assertIn("<b>FADP/DSG · Art. 6", card)
        self.assertIn("Swiss text in German (official language version)", card)
        self.assertIn("• A paragraph with no match.", card)
        self.assertEqual(card.count("not a compliance opinion"), 1)
        self.assertIn("not a finding that the document complies", card)



class SourceFidelityTest(unittest.TestCase):
    """Swiss text as Fedlex prints it; EUR-Lex attribution per CC BY 4.0; the Fedlex usage rule."""

    SWISS = (
        "Die Aufsicht über die Einhaltung der Pflichten nach dem 2. Kapitel liegt für:117 a.118 "
        "Finanzintermediäre nach Artikel 2 Absatz 2: bei der FINMA; b.119 Finanzintermediäre nach "
        "Artikel 2 Absatz 3: bei den Selbstregulierungsorganisationen. 6. Kapitel: Besondere Bestimmungen"
    )

    def _swiss(self, heading: str = "Zuständigkeit"):
        from citebot.match import Named

        return Named("CH", "955.0", "Geldwäschereigesetz", "12", heading, self.SWISS, "1. Oktober 2026", "", 0,
                     language="de")

    def test_swiss_text_keeps_every_word_footnote_number_and_chapter_title(self) -> None:
        from citebot.present import body_text

        shown = body_text(self._swiss())
        self.assertEqual(shown.split(), self.SWISS.split())
        for kept in ("für:117", "a.118", "b.119", "6. Kapitel: Besondere Bestimmungen", "nach dem 2. Kapitel liegt"):
            self.assertIn(kept, shown)
        # Layout only: the point letters start their own lines.
        self.assertIn("für:117\na.118", shown)
        self.assertIn("FINMA;\nb.119", shown)

    def test_swiss_heading_is_not_cleaned_up(self) -> None:
        from citebot.lookup import heading_of

        self.assertEqual(heading_of(self._swiss("Aufgaben ‘der’ FINMA (")), "Aufgaben ‘der’ FINMA (")

    def test_eurlex_footer_names_the_licence_and_the_layout_change(self) -> None:
        from citebot.lookup import cite
        from citebot.present import documents_card, paid_card

        footer = "Source: EUR-Lex, © European Union, CC BY 4.0. Layout adapted by Ocite."
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _pack(Path(tmp) / "pack.db")
            with mock.patch.dict(os.environ, {"CITE_PACK": str(Path(tmp) / "pack.db")}):
                gdpr = cite("GDPR 17")
                self.assertIn(footer, paid_card(gdpr))
                self.assertIn(footer, documents_card([gdpr], []))

    def test_fedlex_licence_says_value_added_only_never_raw(self) -> None:
        from citebot.ingest.registry import load_licences

        fedlex = load_licences()["fedlex-publv"]
        self.assertEqual(fedlex["raw_resale_ok"], 0)
        self.assertIn("never bulk Swiss text or a raw dump", fedlex["usage_note"])


if __name__ == "__main__":
    unittest.main()
