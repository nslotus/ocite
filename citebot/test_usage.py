"""Usage counts, unanswered questions, /terms and support messages. No network, no real database."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot import bot, usage


class UsageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"ORDERS_DB": str(Path(self.tmp.name) / "orders.db"), "OWNER_CHAT_ID": "99"})
        self.env.start()
        bot._init_orders()
        self.sent: list[tuple[int, str]] = []
        self.send = mock.patch.object(bot, "_send", side_effect=lambda _t, chat, text, *a, **k: self.sent.append((chat, text)))
        self.send.start()

    def tearDown(self) -> None:
        self.send.stop()
        self.env.stop()
        self.tmp.cleanup()

    def say(self, chat: int, text: str) -> None:
        bot._handle("token", {"message": {"chat": {"id": chat, "type": "private"}, "text": text}})

    def test_counts_and_misses_are_reported_without_a_chat_id(self) -> None:
        usage.count("search")
        usage.count("search")
        usage.miss("nothing", "who   regulates\nbeekeeping")
        report = usage.report()
        self.assertIn("search 2", report)
        self.assertIn("[nothing] who regulates beekeeping", report)
        with usage._db() as con:
            self.assertEqual([row[1] for row in con.execute("pragma table_info(misses)")], ["created_at", "kind", "question"])

    def test_old_misses_are_dropped(self) -> None:
        with usage._db() as con:
            con.execute("insert into misses values (datetime('now', '-91 days'), 'nothing', 'old')")
        self.assertNotIn("old", usage.report(days=365))

    def test_sales_leave_out_the_owner_and_refunds(self) -> None:
        with usage._db() as con:
            for order, chat, asset, amount, refunded in (("a", 1, "XTR", 75, None), ("b", 1, "XTR", 75, "x"),
                                                         ("c", 99, "XTR", 75, None), ("d", 2, "FREE", None, None)):
                con.execute("insert into orders (id, chat_id, request, body, asset, amount, refunded_at) "
                            "values (?, ?, '', '', ?, ?, ?)", (order, chat, asset, amount, refunded))
        self.assertIn("all time: 1 paid (75 Stars, 1 buyers), 1 refunded, 1 free articles", usage.report())

    def test_a_support_message_reaches_the_owner(self) -> None:
        self.say(5, "/paysupport nothing arrived")
        self.assertEqual([chat for chat, _text in self.sent], [99, 5])
        self.assertIn("nothing arrived", self.sent[0][1])
        self.assertEqual(self.sent[1][1], bot.SUPPORT_SENT)
        self.assertIn("chat 5: nothing arrived", usage.report())

    def test_support_alone_explains_and_is_capped(self) -> None:
        self.say(5, "/paysupport")
        self.assertEqual(self.sent, [(5, bot.PAYSUPPORT)])
        for _ in range(usage.SUPPORT_PER_DAY):
            self.assertTrue(usage.save_support(5, "x"))
        self.assertFalse(usage.save_support(5, "x"))

    def test_stats_is_only_for_the_owner(self) -> None:
        self.say(5, "/stats")
        self.say(99, "/stats")
        self.assertEqual(self.sent[0], (5, bot.UNKNOWN_COMMAND))
        self.assertTrue(self.sent[1][1].startswith("Ocite, last 30 days"))

    def test_terms_name_the_price_and_fit_one_message(self) -> None:
        self.say(5, "/terms")
        self.assertIn(f"{bot.stars_price()} Telegram Stars", self.sent[0][1])
        self.assertLess(len(self.sent[0][1]), 4096)


if __name__ == "__main__":
    unittest.main()
