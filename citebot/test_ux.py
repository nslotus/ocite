"""Friendliness of the chat: no silent dead ends, menu navigation, typing, prices on buttons.
Telegram is faked; nothing is sent."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from citebot import test_failclosed


class UxTest(unittest.TestCase):
    setUp = test_failclosed.FailClosedTest.setUp
    tearDown = test_failclosed.FailClosedTest.tearDown

    def _handle(self, update: dict, fail: tuple[str, ...] = ()) -> list[tuple[str, dict]]:
        from citebot import bot

        def fake_call(_token, method, payload, timeout=40):
            if method in fail:
                raise OSError("telegram down")
            self.sent.append((method, dict(payload)))
            return {"ok": True, "result": {}}

        with mock.patch("citebot.bot._call", side_effect=fake_call):
            bot._init_orders()
            bot._handle("123:test", update)
        return self.sent

    def _say(self, text: str, fail: tuple[str, ...] = (), **extra) -> list[tuple[str, dict]]:
        message = {"chat": {"id": 42}, **extra}
        if text:
            message["text"] = text
        return self._handle({"update_id": 1, "message": message}, fail)

    def _tap(self, data: str, fail: tuple[str, ...] = ()) -> list[tuple[str, dict]]:
        callback = {"id": "q", "data": data, "message": {"message_id": 7, "chat": {"id": 42}}}
        return self._handle({"update_id": 2, "callback_query": callback}, fail)

    def _methods(self) -> list[str]:
        return [method for method, _ in self.sent]

    @mock.patch.dict("os.environ", {"TRIP_ENABLED": "1"})  # /trip is off unless this is set
    def test_help_lists_the_commands_and_the_price(self) -> None:
        text = self._say("/help")[-1][1]["text"]
        for expected in ("/cite", "/trip", "/in", "75 Telegram Stars", "/paysupport", "/privacy"):
            self.assertIn(expected, text)

    @mock.patch.dict("os.environ", {"TRIP_ENABLED": "1"})  # /trip is off unless this is set
    def test_empty_commands_show_how_to_use_them(self) -> None:
        self.assertIn("/cite GDPR 17", self._say("/cite")[-1][1]["text"])
        self.sent.clear()
        reply = self._say("/trip")[-1][1]
        self.assertIn("/trip cheese", reply["text"])
        self.assertIn("ask:travel:0", reply["reply_markup"])
        self.assertNotIn("sendInvoice", self._methods())

    def test_trip_is_off_by_default(self) -> None:
        """No TRIP_ENABLED: no command, no topic button, no Jev routing, no invoice."""
        self.assertNotIn("/trip", self._say("/help")[-1][1]["text"])
        self.sent.clear()
        reply = self._say("/trip cheese from CH to IT by road")[-1][1]
        self.assertIn("switched off", reply["text"])
        self.assertNotIn("sendInvoice", self._methods())
        from citebot import ask

        self.assertNotIn("travel", [topic["id"] for topic in ask.topics()])
        self.assertEqual(ask.on_question("travel", 0).text, "That question is not in the menu.")
        with mock.patch("citebot.ask.trip_probability") as routed, mock.patch("citebot.ask._search") as searched:
            ask.on_free_text("taking my dog on the train to Germany")
        routed.assert_not_called()
        searched.assert_called_once()

    def test_unknown_command_and_unreadable_message_get_an_answer(self) -> None:
        self.assertIn("/help", self._say("/nonsense")[-1][1]["text"])
        self.sent.clear()
        self.assertIn("typed questions", self._say("", photo=[{"file_id": "x"}])[-1][1]["text"])

    def test_groups_and_service_messages_are_left_alone(self) -> None:
        self._handle({"update_id": 1, "message": {"chat": {"id": -5, "type": "group"}, "text": "/nonsense"}})
        self._say("", new_chat_title="x")
        self.assertEqual(self.sent, [])

    def test_a_citation_miss_offers_a_next_step_and_nothing_for_sale(self) -> None:
        self._say("/cite NOPE 1")
        self.assertEqual(self._methods(), ["sendMessage"])
        self.assertIn("/cite GDPR 17", self.sent[0][1]["text"])

    def test_typing_is_shown_and_its_failure_never_loses_the_reply(self) -> None:
        self._say("GDPR Article 17")
        self.assertEqual(self._methods(), ["sendChatAction", "sendMessage"])
        self.sent.clear()
        self._say("GDPR Article 17", fail=("sendChatAction",))
        self.assertEqual(self._methods(), ["sendMessage"])

    def test_unlock_buttons_show_the_price(self) -> None:
        keyboard = json.loads(self._say("GDPR Article 17")[-1][1]["reply_markup"])
        self.assertTrue(keyboard["inline_keyboard"][0][0]["text"].endswith("· 75 ⭐"))

    def test_menu_taps_redraw_the_menu_and_back_returns(self) -> None:
        self._tap("topic:privacy")
        edited = self.sent[-1]
        self.assertEqual(edited[0], "editMessageText")
        self.assertEqual(edited[1]["message_id"], 7)
        self.assertIn('"home"', edited[1]["reply_markup"])
        self.sent.clear()
        self._tap("home")
        self.assertIn("pick a topic", self.sent[-1][1]["text"])

    def test_a_menu_that_cannot_be_edited_is_sent_anew(self) -> None:
        self._tap("topic:privacy", fail=("editMessageText",))
        self.assertEqual(self._methods()[-1], "sendMessage")

    def test_only_menu_taps_edit_a_message(self) -> None:
        self._tap("open:EU:32016R0679:17")
        self.assertNotIn("editMessageText", self._methods())

    def test_headings_carry_a_flag_and_topics_an_icon(self) -> None:
        from citebot.ask import topics
        from citebot.present import flag

        self.assertEqual((flag("EU"), flag("CH"), flag("UK"), flag("TRIP")), ("🇪🇺", "🇨🇭", "🇬🇧", ""))
        self._say("FADP Art. 6")
        self.assertIn("🇨🇭 <b>FADP", self.sent[-1][1]["text"])
        self.assertTrue(all(not topic["label"][0].isascii() for topic in topics()))

    # --- the free article ---

    def _free_button(self) -> str:
        for method, payload in self.sent:
            if method == "sendMessage" and "free:" in payload.get("reply_markup", ""):
                return json.loads(payload["reply_markup"])["inline_keyboard"][0][0]["callback_data"]
        return ""

    def test_the_first_article_is_free_once_per_person(self) -> None:
        self._say("/cite GDPR 17")
        first = self._free_button()
        self.assertTrue(first)
        self.sent.clear()
        self._tap(first)
        self.assertIn("Right to erasure", self.sent[-1][1]["text"])
        self.sent.clear()
        self._tap(first)
        self.assertNotIn("Right to erasure", json.dumps(self.sent))
        self.sent.clear()
        self._say("/cite FADP 6")
        self.assertIn("sendInvoice", self._methods())
        self.assertEqual(self._free_button(), "")

    def test_start_stops_promising_the_free_article_once_used(self) -> None:
        self.assertIn("🎁", self._say("/start")[-1][1]["text"])
        self._say("/cite GDPR 17")
        self._tap(self._free_button())
        self.assertNotIn("🎁", self._say("/start")[-1][1]["text"])
        self._tap("home")
        self.assertNotIn("🎁", self.sent[-1][1]["text"])

    def test_a_free_article_that_does_not_arrive_is_not_used_up(self) -> None:
        self._say("/cite GDPR 17")
        button = self._free_button()
        with self.assertRaises(OSError):
            self._tap(button, fail=("sendMessage",))
        self.sent.clear()
        self._tap(button)
        self.assertIn("Right to erasure", self.sent[-1][1]["text"])

    def test_another_chat_cannot_spend_it_on_my_order(self) -> None:
        self._say("/cite GDPR 17")
        button = self._free_button()
        self.sent.clear()
        callback = {"id": "q", "data": button, "message": {"message_id": 1, "chat": {"id": 99}}}
        self._handle({"update_id": 3, "callback_query": callback})
        self.assertNotIn("Right to erasure", json.dumps(self.sent))

    def test_free_unlocks_can_be_switched_off(self) -> None:
        with mock.patch.dict("os.environ", {"FREE_UNLOCKS": "0"}):
            self._say("/cite GDPR 17")
            self.assertEqual(self._free_button(), "")
            self.sent.clear()
            self.assertNotIn("🎁", self._say("/start")[-1][1]["text"])

    # --- explain ---

    def test_explain_only_for_an_opened_article_and_a_failure_is_said(self) -> None:
        env = {"LLM_PROVIDER": "openai", "LLM_API_KEY": "k"}
        with mock.patch.dict("os.environ", env), mock.patch(
            "citebot.ask.explain_text", side_effect=OSError("down")
        ) as explain:
            self._tap("exp:EU:32016R0679:17")
            explain.assert_not_called()
            self._say("/cite GDPR 17")
            self._tap(self._free_button())
            self.sent.clear()
            self._tap("exp:EU:32016R0679:17")
        self.assertIn("did not answer", self.sent[-1][1]["text"])

    # --- snippets ---

    def test_a_snippet_is_a_cut_opening_and_never_most_of_the_article(self) -> None:
        from citebot.lookup import cite
        from citebot.present import preview_block, snippet
        from dataclasses import replace

        item = cite("GDPR 17")
        self.assertEqual(snippet(item), "")  # one short sentence: quoting it would give it away
        sentence = "The data subject shall have the right to erasure without undue delay. "
        long = replace(item, text=sentence + "A further condition applies to the controller. " * 20)
        quoted = snippet(long)
        self.assertEqual(quoted, sentence.strip() + " …")
        self.assertLess(len(quoted), len(long.text) // 3 + 3)
        self.assertIn("<blockquote>", preview_block(1, long))
        self.assertNotIn("<blockquote>", preview_block(1, long, quoted=False))
        self.assertEqual(snippet(replace(long, jurisdiction="TR")), "")
        breach = replace(item, text="In the case of a personal data breach, the controller shall without undue delay "
                                    "and not later than 72 hours after becoming aware of it notify it. " * 6)
        teaser = snippet(breach)
        self.assertTrue(breach.text.startswith(teaser[:-2] + " "))  # cut between words, nothing changed
        self.assertLessEqual(len(teaser), 82)
        self.assertNotIn("72", teaser)

    # --- watches ---

    def _watch_after_free(self) -> None:
        self._say("/cite GDPR 17")
        self._tap(self._free_button())
        self._tap("wat:EU:32016R0679:17")
        self.sent.clear()

    def _change_the_text(self, text: str) -> None:
        import os
        import sqlite3

        con = sqlite3.connect(os.environ["CITE_PACK"])
        con.execute("update articles set text = ? where instrument_id = '32016R0679'", (text,))
        con.commit()
        con.close()
        found = os.stat(os.environ["CITE_PACK"])
        os.utime(os.environ["CITE_PACK"], ns=(found.st_atime_ns, found.st_mtime_ns + 10**9))

    def _alerts(self, error: Exception | None = None) -> int:
        from citebot import bot

        def fake_call(_token, method, payload, timeout=40):
            if error:
                raise error
            self.sent.append((method, dict(payload)))
            return {"ok": True, "result": {}}

        with mock.patch("citebot.bot._call", side_effect=fake_call):
            return bot.send_alerts("123:test")

    def test_a_watcher_is_told_once_when_the_text_changes(self) -> None:
        self._watch_after_free()
        self.assertEqual(self._alerts(), 0)
        self._change_the_text("The data subject shall have a different right.")
        self.assertEqual(self._alerts(OSError("down")), 0)  # still pending
        self.assertEqual(self._alerts(), 1)
        self.assertIn("has changed", self.sent[-1][1]["text"])
        self.assertNotIn("different right", self.sent[-1][1]["text"])
        self.assertEqual(self._alerts(), 0)

    def test_a_cron_poll_run_sends_due_alerts(self) -> None:
        import os
        from pathlib import Path

        from citebot import bot

        self._watch_after_free()
        self._change_the_text("Changed.")

        def fake_call(_token, method, payload, timeout=40):
            self.sent.append((method, dict(payload)))
            return {"ok": True, "result": []}

        lock = Path(os.environ["ORDERS_DB"]).with_name("poll.lock")
        with mock.patch("citebot.bot._call", side_effect=fake_call), mock.patch("citebot.bot.load_env"):
            self.assertTrue(bot.poll_window(0, lock_path=lock))
        self.assertIn("has changed", self.sent[0][1]["text"])

    def test_a_person_who_blocked_the_bot_is_unwatched(self) -> None:
        import urllib.error

        from citebot.watch import list_watches

        self._watch_after_free()
        self._change_the_text("Changed.")
        self._alerts(urllib.error.HTTPError("u", 403, "blocked", {}, None))
        self.assertEqual(list_watches(42), [])

    def test_watch_needs_an_opened_article_and_can_be_stopped(self) -> None:
        from citebot.watch import list_watches, watch_rows

        self._tap("wat:EU:32016R0679:17")
        self.assertEqual(list_watches(42), [])
        self._watch_after_free()
        self.assertIn("unw:", self._say("/watching")[-1][1]["reply_markup"])
        self._tap(f"unw:{watch_rows(42)[0][0]}")
        self.assertEqual(list_watches(42), [])


if __name__ == "__main__":
    unittest.main()
