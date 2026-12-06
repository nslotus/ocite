"""Telegram webhook route, the cron payment sweep, and the Passenger entry point. No network."""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from citebot.api import create_app
from citebot.test_api import _pack

SECRET = "s3cret-webhook-value-0123456789"
START = {"update_id": 1, "message": {"chat": {"id": 42}, "text": "/start"}}


class WebhookTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        names = ("CITE_PACK", "BILLING_DB", "ORDERS_DB", "TELEGRAM_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "PAY_TON_ADDRESS")
        self._saved = {name: os.environ.get(name) for name in names}
        os.environ["CITE_PACK"] = str(self.root / "pack.db")
        os.environ["BILLING_DB"] = str(self.root / "billing.db")
        os.environ["ORDERS_DB"] = str(self.root / "orders.db")
        os.environ["TELEGRAM_BOT_TOKEN"] = "123:test"
        os.environ["TELEGRAM_WEBHOOK_SECRET"] = SECRET
        os.environ["PAY_TON_ADDRESS"] = ""
        _pack(self.root / "pack.db")
        from fastapi.testclient import TestClient

        self.client = TestClient(create_app())

    def tearDown(self) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def _post(self, path_secret: str, header: str | None, body: dict = START):
        headers = {} if header is None else {"X-Telegram-Bot-Api-Secret-Token": header}
        return self.client.post(f"/telegram/{path_secret}", json=body, headers=headers)

    def test_wrong_or_missing_secret_is_not_found(self) -> None:
        with mock.patch("citebot.bot.handle_update") as handled:
            self.assertEqual(self._post("wrong", SECRET).status_code, 404)
            self.assertEqual(self._post(SECRET, None).status_code, 404)
            self.assertEqual(self._post(SECRET, "wrong").status_code, 404)
            handled.assert_not_called()

    def test_route_is_off_without_a_long_secret(self) -> None:
        os.environ["TELEGRAM_WEBHOOK_SECRET"] = "short"
        with mock.patch("citebot.bot.handle_update") as handled:
            self.assertEqual(self._post("short", "short").status_code, 404)
            handled.assert_not_called()

    def test_start_is_answered_through_the_webhook(self) -> None:
        sent: list[tuple[str, dict]] = []

        def fake_call(_token: str, method: str, payload: dict, timeout: int = 40) -> dict:
            sent.append((method, payload))
            return {"ok": True, "result": {}}

        with mock.patch("citebot.bot._call", side_effect=fake_call):
            response = self._post(SECRET, SECRET)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        self.assertEqual([method for method, _ in sent], ["sendMessage"])
        self.assertEqual(sent[0][1]["chat_id"], 42)
        self.assertIn("Ask in ordinary words", sent[0][1]["text"])

    def test_a_failing_update_still_returns_200(self) -> None:
        # A 5xx would make Telegram resend the update and could send a reply twice.
        with mock.patch("citebot.bot.handle_update", side_effect=OSError("telegram down")):
            response = self._post(SECRET, SECRET)
        self.assertEqual(response.status_code, 200)

    def test_route_is_not_in_the_public_schema(self) -> None:
        self.assertNotIn("/telegram/{secret}", self.client.get("/openapi.json").json()["paths"])

    def test_collect_once_without_a_wallet_does_nothing(self) -> None:
        from citebot.bot import collect_once

        with mock.patch("citebot.bot.fetch_events") as fetched:
            collect_once()
            fetched.assert_not_called()


class PollWindowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        names = ("ORDERS_DB", "TELEGRAM_BOT_TOKEN", "PAY_TON_ADDRESS", "CITE_PACK")
        self._saved = {name: os.environ.get(name) for name in names}
        # A test pack, never the live data/pack.db.
        os.environ["CITE_PACK"] = str(self.root / "pack.db")
        _pack(self.root / "pack.db")
        os.environ["ORDERS_DB"] = str(self.root / "orders.db")
        os.environ["TELEGRAM_BOT_TOKEN"] = "123:test"
        os.environ["PAY_TON_ADDRESS"] = ""

    def tearDown(self) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def test_window_answers_then_confirms_and_stops(self) -> None:
        calls: list[tuple[str, dict]] = []
        batches = [{"ok": True, "result": [START]}]

        def fake_call(_token: str, method: str, payload: dict, timeout: int = 40) -> dict:
            calls.append((method, dict(payload)))
            if method == "getUpdates" and payload.get("timeout"):
                return batches.pop(0) if batches else {"ok": True, "result": []}
            return {"ok": True, "result": []}

        from citebot.bot import poll_window

        with mock.patch("citebot.bot._call", side_effect=fake_call), mock.patch("citebot.bot.time.sleep"):
            self.assertTrue(poll_window(1.5, self.root / "poll.lock"))
        methods = [method for method, _ in calls]
        self.assertIn("sendMessage", methods)
        # Every long poll stays inside the window.
        self.assertTrue(all(p["timeout"] <= 2 for m, p in calls if m == "getUpdates"))
        # The last call confirms update 1 so the next cron run does not answer it twice.
        self.assertEqual(calls[-1], ("getUpdates", {"timeout": 0, "offset": 2}))


class PassengerTest(unittest.TestCase):
    def test_wsgi_application_serves_health(self) -> None:
        with TemporaryDirectory() as tmp:
            saved = os.environ.get("CITE_PACK")
            os.environ["CITE_PACK"] = str(Path(tmp) / "pack.db")
            _pack(Path(tmp) / "pack.db")
            root = str(Path(__file__).resolve().parents[1])
            sys.path.insert(0, root)
            try:
                sys.modules.pop("passenger_wsgi", None)
                import passenger_wsgi

                status: list[str] = []
                environ = {
                    "REQUEST_METHOD": "GET",
                    "PATH_INFO": "/health",
                    "QUERY_STRING": "",
                    "SERVER_NAME": "test",
                    "SERVER_PORT": "443",
                    "SERVER_PROTOCOL": "HTTP/1.1",
                    "wsgi.url_scheme": "https",
                    "wsgi.input": io.BytesIO(b""),
                    "wsgi.errors": sys.stderr,
                    "wsgi.version": (1, 0),
                    "wsgi.multithread": True,
                    "wsgi.multiprocess": True,
                    "wsgi.run_once": False,
                }
                body = b"".join(passenger_wsgi.application(environ, lambda s, h, e=None: status.append(s)))
            finally:
                sys.path.remove(root)
                if saved is None:
                    os.environ.pop("CITE_PACK", None)
                else:
                    os.environ["CITE_PACK"] = saved
            self.assertEqual(status[0], "200 OK")
            self.assertEqual(json.loads(body)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
