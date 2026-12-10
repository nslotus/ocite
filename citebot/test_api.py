"""HTTP API. Demo mode, no network, no mainnet settlement."""

from __future__ import annotations

import base64
import io
import json
import os
import sqlite3
import unittest
from unittest import mock
import urllib.request
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from citebot import strict
from citebot.api import create_app
from citebot.billing import create_key, recent_requests, reset_limits
from citebot.pay import USDC_BASE
from citebot.x402pay import USDC_SEPOLIA

OUR = "0x1111111111111111111111111111111111111111"
PAYER = "0x857b06519E91e3A54538791bDbb0E22373e36b66"


class ApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._saved = {name: os.environ.get(name) for name in (
            "CITE_PACK", "BILLING_DB", "ORDERS_DB", "X402_MODE", "X402_SETTLE",
            "X402_FACILITATOR_URL", "PAY_USDC_ADDRESS", "PAY_BASE_RPC",
            "FREE_TIER_CALLS", "RATE_LIMIT_PER_MINUTE", "PRICE_CITE_USD", "TYPESAFE_API_KEY", "X402_ALLOW_UNSETTLED", "X402_TOPUPS", "X402_POLYGON",
            "SELF_SERVE_FREE_CALLS", "SELF_SERVE_KEYS_PER_DAY", "SELF_SERVE_COSTLY_PER_KEY_DAY", "SELF_SERVE_COSTLY_PER_DAY",
        )}
        os.environ.pop("TYPESAFE_API_KEY", None)
        os.environ["CITE_PACK"] = str(self.root / "pack.db")
        os.environ["BILLING_DB"] = str(self.root / "billing.db")
        os.environ["ORDERS_DB"] = str(self.root / "orders.db")
        os.environ["X402_MODE"] = "demo"
        os.environ["X402_ALLOW_UNSETTLED"] = "1"  # the tests below exercise the unsettled test path
        os.environ["PAY_USDC_ADDRESS"] = OUR
        os.environ["FREE_TIER_CALLS"] = "1"
        os.environ["RATE_LIMIT_PER_MINUTE"] = "30"
        os.environ.pop("X402_SETTLE", None)
        os.environ.pop("X402_FACILITATOR_URL", None)
        os.environ.pop("PAY_BASE_RPC", None)
        os.environ.pop("PRICE_CITE_USD", None)
        reset_limits()
        _pack(self.root / "pack.db")
        self.key, self.token = create_key("agent")
        self._urlopen = urllib.request.urlopen
        urllib.request.urlopen = self._refuse_network
        from fastapi.testclient import TestClient

        self.client = TestClient(create_app())
        self.headers = {"X-API-Key": self.token}

    def tearDown(self) -> None:
        urllib.request.urlopen = self._urlopen
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def test_health_openapi_and_disclaimer(self) -> None:
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["articles"], 2)
        self.assertEqual(body["x402_mode"], "demo")
        self.assertEqual(body["network"], "eip155:84532")
        self.assertFalse(body["settlement"])
        self.assertIn("not a compliance opinion", body["disclaimer"])
        spec = self.client.get("/openapi.json")
        paths = spec.json()["paths"]
        for path in ("/health", "/v1/cite", "/v1/search", "/v1/match", "/v1/trip", "/v1/compare"):
            self.assertIn(path, paths)
        self.assertIn("not a compliance opinion", spec.json()["info"]["description"])

    def test_miss_is_free_and_a_hit_then_requires_payment(self) -> None:
        miss = self.client.get("/v1/cite", params={"instrument": "GDPR", "article": "99"}, headers=self.headers)
        self.assertEqual(miss.status_code, 200)
        self.assertFalse(miss.json()["held"])
        self.assertFalse(miss.json()["charged"])
        self.assertEqual(miss.json()["payment"], "miss")
        self.assertEqual(self.client.get("/v1/account", headers=self.headers).json()["free_remaining"], 1)

        hit = self.client.post("/v1/cite", json={"instrument": "GDPR", "article": "17"}, headers=self.headers)
        self.assertEqual(hit.status_code, 200)
        article = hit.json()["article"]
        self.assertEqual(article["article"], "17")
        self.assertEqual(article["language"], "en")
        self.assertEqual(article["version_date"], "2016-04-27")
        self.assertIn("eur-lex.europa.eu", article["url"])
        self.assertEqual(article["eli"], "http://data.europa.eu/eli/reg/2016/679/oj")
        self.assertIn("European Union", article["source_notice"])
        self.assertIn("erasure", article["text"])
        self.assertIn("not a compliance opinion", article["disclaimer"])
        self.assertEqual(hit.json()["payment"], "free_tier")
        self.assertEqual(hit.json()["charged_usd"], "0.00")

        blocked = self.client.get("/v1/cite", params={"instrument": "GDPR", "article": "17"}, headers=self.headers)
        self.assertEqual(blocked.status_code, 402)
        self.assertNotIn("right to erasure", blocked.text.lower())
        self.assertIn("payment_required", blocked.json())
        self.assertEqual(blocked.json()["payment_required"]["accepts"][0]["asset"], USDC_SEPOLIA)
        self.assertTrue(blocked.headers.get("PAYMENT-REQUIRED"))
        blob = " ".join(str(cell) for row in recent_requests(20) for cell in row)
        self.assertNotIn(self.token, blob)

    def test_x402_demo_payment_is_not_reusable_and_does_not_settle(self) -> None:
        self.client.post("/v1/cite", json={"instrument": "GDPR", "article": "17"}, headers=self.headers)
        header = _signature(10_000, "ab")
        paid = self.client.post(
            "/v1/cite",
            json={"instrument": "FADP", "article": "6"},
            headers={**self.headers, "PAYMENT-SIGNATURE": header},
        )
        self.assertEqual(paid.status_code, 200, paid.text)
        body = paid.json()
        self.assertEqual(body["payment"], "x402")
        self.assertEqual(body["charged_usd"], "0.01")
        self.assertEqual(body["article"]["language"], "de")
        self.assertIn("fedlex.admin.ch", body["article"]["url"])
        self.assertIn("keine amtliche Veröffentlichung", body["article"]["source_notice"])
        self.assertEqual(body["payment_response"]["transaction"], "")
        self.assertTrue(paid.headers.get("PAYMENT-RESPONSE"))
        again = self.client.post(
            "/v1/cite",
            json={"instrument": "FADP", "article": "6"},
            headers={**self.headers, "PAYMENT-SIGNATURE": header},
        )
        self.assertEqual(again.status_code, 402)
        self.assertIn("already been used", again.json()["detail"])

    def test_payments_are_closed_until_mainnet_settles(self) -> None:
        """Testnet only format-checks a header and a Sepolia receipt, so neither may buy calls or credit."""
        os.environ.pop("X402_ALLOW_UNSETTLED")
        os.environ["X402_MODE"] = "testnet"
        self.client.post("/v1/cite", json={"instrument": "GDPR", "article": "17"}, headers=self.headers)  # the free call
        made_up = self.client.post(
            "/v1/cite", json={"instrument": "FADP", "article": "6"},
            headers={**self.headers, "PAYMENT-SIGNATURE": _signature(10_000, "cd")},
        )
        self.assertEqual(made_up.status_code, 403, made_up.text)
        self.assertIn("not open yet", made_up.json()["detail"])
        self.assertIsNone(made_up.headers.get("PAYMENT-REQUIRED"))
        topup = self.client.post("/v1/credits/topup", json={"asset": "USDC", "tx_hash": "0x" + "1" * 64}, headers=self.headers)
        self.assertEqual(topup.status_code, 403)
        self.assertIn("Do not send funds", topup.json()["detail"])

    def test_mainnet_opens_payment_headers_but_not_top_ups(self) -> None:
        """A transaction hash is public, so a top-up can be taken by whoever posts it first. Only the
        signed payment header is tied to the payer, so mainnet opens that and keeps top-ups shut."""
        from citebot.gate import payments_open, topups_open

        os.environ.pop("X402_ALLOW_UNSETTLED")
        os.environ.update({"X402_MODE": "mainnet", "X402_SETTLE": "1", "X402_FACILITATOR_URL": "http://127.0.0.1:9"})
        self.assertTrue(payments_open())
        self.assertFalse(topups_open())
        refused = self.client.post("/v1/credits/topup", json={"asset": "USDC", "tx_hash": "0x" + "2" * 64}, headers=self.headers)
        self.assertEqual(refused.status_code, 403)
        self.assertIn("Do not send funds", refused.json()["detail"])
        os.environ["X402_TOPUPS"] = "1"
        self.assertTrue(topups_open())
        os.environ["X402_MODE"] = "testnet"
        self.assertFalse(topups_open())  # not on testnet, whatever the switch says

    def test_the_quote_names_each_usdc_contract_as_it_signs(self) -> None:
        """Both contracts report version 2, but name() is "USD Coin" on Base and "USDC" on Base Sepolia."""
        from citebot.x402pay import requirements

        for mode_name, expected in (("mainnet", "USD Coin"), ("testnet", "USDC")):
            os.environ["X402_MODE"] = mode_name
            extra = requirements(10_000, "https://example.test/v1/cite", "x")["accepts"][0]["extra"]
            self.assertEqual((extra["name"], extra["version"]), (expected, "2"), mode_name)

    def test_polygon_is_quoted_and_settled_on_its_own_chain(self) -> None:
        from citebot import x402pay

        os.environ.update({"X402_MODE": "mainnet", "X402_SETTLE": "1", "X402_FACILITATOR_URL": "http://127.0.0.1:9"})
        self.assertEqual(list(x402pay.offered()), ["eip155:8453"])  # off until the switch is set
        os.environ["X402_POLYGON"] = "1"
        quoted = x402pay.requirements(10_000, "https://example.test/v1/cite", "x")["accepts"]
        self.assertEqual([item["network"] for item in quoted], ["eip155:8453", "eip155:137"])
        self.assertEqual(quoted[1]["asset"], x402pay.USDC_POLYGON)

        def header(chosen: dict) -> str:
            body = x402pay.decode_header(_signature(10_000, "ef"))
            body["accepted"] = chosen
            return x402pay.encode(body)

        sent = []

        def post(url: str, body: dict) -> dict:
            sent.append(body["paymentRequirements"])
            return {"isValid": True, "success": True, "transaction": "0xabc"}

        with mock.patch.object(x402pay, "_post", side_effect=post):
            paid = x402pay.accept(header(quoted[1]), 10_000)
            self.assertEqual((paid.network, paid.settled), ("eip155:137", True))
            self.assertEqual({(item["network"], item["asset"]) for item in sent}, {("eip155:137", x402pay.USDC_POLYGON)})
            for wrong in ({**quoted[1], "asset": quoted[0]["asset"]}, {**quoted[1], "network": "eip155:1"}):
                with self.assertRaises(x402pay.PaymentError):
                    x402pay.accept(header(wrong), 10_000)
            os.environ.pop("X402_POLYGON")
            with self.assertRaises(x402pay.PaymentError):
                x402pay.accept(header(quoted[1]), 10_000)

    def test_agent_text_says_whether_paid_calls_are_open(self) -> None:
        self.assertIn("Paid calls are not open yet", self.client.get("/llms.txt").text)
        os.environ.update({"X402_MODE": "mainnet", "X402_SETTLE": "1", "X402_FACILITATOR_URL": "http://127.0.0.1:9"})
        text = self.client.get("/llms.txt").text
        self.assertIn("Paid calls are open", text)
        self.assertIn("USDC on Base)", text)
        self.assertNotIn("once paid calls open", text)
        self.assertIn("top-ups are closed", text)

    def test_free_keys_have_a_daily_allowance_on_costly_routes(self) -> None:
        from citebot.billing import create_self_serve_key
        from citebot.test_relevance import fake_find

        os.environ["SELF_SERVE_COSTLY_PER_KEY_DAY"] = "2"
        patcher = mock.patch("citebot.relevance.find", side_effect=fake_find({"erasure": ["GDPR 17"]}))
        patcher.start()
        self.addCleanup(patcher.stop)
        _key, token = create_self_serve_key("agent", free_calls=5, daily_cap=3)
        headers = {"Authorization": f"Bearer {token}"}
        for _ in range(2):
            self.assertEqual(self.client.get("/v1/search", params={"q": "erasure"}, headers=headers).status_code, 200)
        limited = self.client.get("/v1/search", params={"q": "erasure"}, headers=headers)
        self.assertEqual(limited.status_code, 429)
        self.assertIn("allowance", limited.json()["detail"])
        # A cite is local and not limited; an operator key is not limited either.
        self.assertEqual(self.client.get("/v1/cite", params={"instrument": "GDPR", "article": "17"}, headers=headers).status_code, 200)
        for _ in range(3):
            self.assertEqual(self.client.get("/v1/search", params={"q": "erasure"}, headers=self.headers).status_code, 200)

    def test_search_compare_and_document_match(self) -> None:
        from citebot.test_relevance import fake_find

        table = {"erasure": ["GDPR 17"], "erasure Auskunft": ["GDPR 17", "FADP 6"]}
        patcher = mock.patch("citebot.relevance.find", side_effect=fake_find(table))
        patcher.start()
        self.addCleanup(patcher.stop)
        empty = self.client.get("/v1/search", params={"q": "zzzzqqqplugh"}, headers=self.headers)
        self.assertEqual(empty.status_code, 200)
        self.assertFalse(empty.json()["held"])
        self.assertEqual(empty.json()["payment"], "miss")
        found = self.client.get("/v1/search", params={"q": "erasure"}, headers=self.headers)
        self.assertEqual(found.status_code, 200)
        self.assertEqual(found.json()["articles"][0]["instrument_id"], "32016R0679")
        self.assertEqual(found.json()["articles"][0]["preview"], "Right to erasure")
        self.assertNotIn("without undue delay", found.text)
        self.assertEqual(found.json()["payment"], "preview")
        self.assertFalse(found.json()["charged"])
        self.assertEqual(self.client.get("/v1/account", headers=self.headers).json()["free_remaining"], 1)
        self.client.post("/v1/cite", json={"instrument": "GDPR", "article": "17"}, headers=self.headers)
        compared = self.client.post(
            "/v1/compare",
            json={"query": "erasure Auskunft"},
            headers=self.headers,
        )
        self.assertEqual(compared.status_code, 402)
        paid = self.client.post(
            "/v1/compare",
            json={"eu": "GDPR 17", "ch": "FADP 6"},
            headers={**self.headers, "PAYMENT-SIGNATURE": _signature(20_000, "cd")},
        )
        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertTrue(paid.json()["both"])
        self.assertFalse(paid.json()["crosswalk"])
        self.assertIn("not an EU equivalent", paid.json()["note"])
        self.assertEqual(paid.json()["charged_usd"], "0.02")
        upload = self.client.post(
            "/v1/match",
            headers={**self.headers, "PAYMENT-SIGNATURE": _signature(50_000, "ef")},
            files={"file": ("notes.txt", _ERASURE.encode(), "text/plain")},
        )
        self.assertEqual(upload.status_code, 200, upload.text)
        self.assertEqual(upload.json()["charged_usd"], "0.05")
        self.assertEqual(upload.json()["articles"][0]["article"], "17")
        docx = self.client.post(
            "/v1/match",
            headers=self.headers,
            files={"file": ("notes.docx", _docx("Nothing about statutes here at all."), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        self.assertEqual(docx.status_code, 200)
        self.assertFalse(docx.json()["held"])
        bad = self.client.post("/v1/match", headers=self.headers, files={"file": ("notes.docx", b"nope", "application/octet-stream")})
        self.assertEqual(bad.status_code, 400)

    def test_trip_miss_and_rate_limit_and_demo_topup_refusal(self) -> None:
        trip = self.client.post("/v1/trip", json={"text": ""}, headers=self.headers)
        self.assertEqual(trip.status_code, 200)
        self.assertFalse(trip.json()["held"])
        self.assertFalse(trip.json()["charged"])
        self.assertNotIn("the trip is allowed", trip.json()["text"].lower())
        missing = self.client.get("/v1/cite", params={"instrument": "GDPR", "article": "17"})
        self.assertEqual(missing.status_code, 401)
        os.environ["RATE_LIMIT_PER_MINUTE"] = "2"
        reset_limits()
        self.assertEqual(self.client.get("/v1/account", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/v1/account", headers=self.headers).status_code, 200)
        blocked = self.client.get("/v1/account", headers=self.headers)
        self.assertEqual(blocked.status_code, 429)
        os.environ["RATE_LIMIT_PER_MINUTE"] = "30"
        reset_limits()
        refused = self.client.post("/v1/credits/topup", json={"asset": "USDC", "tx_hash": "0x" + "11" * 32}, headers=self.headers)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Demo mode", refused.json()["detail"])

    def test_testnet_topup_reads_the_patched_receipt(self) -> None:
        os.environ["X402_MODE"] = "testnet"
        os.environ["PAY_BASE_RPC"] = "https://sepolia.base.org"
        tx = "0x" + "22" * 32

        def fake(url: str, tx_hash: str) -> dict:
            self.assertEqual(url, "https://sepolia.base.org")
            self.assertNotIn("mainnet", url)
            return {"result": _receipt(1_000_000)}

        with mock.patch("citebot.api.fetch_receipt_from", fake):
            response = self.client.post(
                "/v1/credits/topup",
                json={"asset": "USDC", "tx_hash": tx},
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["balance_usd"], "1.00")
        with mock.patch("citebot.api.fetch_receipt_from", fake):
            again = self.client.post(
                "/v1/credits/topup",
                json={"asset": "USDC", "tx_hash": tx},
                headers=self.headers,
            )
        self.assertEqual(again.status_code, 400)
        self.assertIn("already been used", again.json()["detail"])
        os.environ["PAY_BASE_RPC"] = "https://mainnet.base.org"
        refused = self.client.post(
            "/v1/credits/topup",
            json={"asset": "USDC", "tx_hash": "0x" + "33" * 32},
            headers=self.headers,
        )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("mainnet", refused.json()["detail"])

    def test_self_serve_key_is_closed_in_demo_and_by_default(self) -> None:
        demo = self.client.post("/v1/keys", json={"name": "x"})
        self.assertEqual(demo.status_code, 503)
        os.environ["X402_MODE"] = "testnet"
        os.environ.pop("SELF_SERVE_KEYS_PER_DAY", None)
        closed = self.client.post("/v1/keys", json={"name": "x"})
        self.assertEqual(closed.status_code, 403)
        self.assertIn("not open", closed.json()["detail"])

    def test_self_serve_key_has_no_balance_a_daily_cap_and_works_once_made(self) -> None:
        os.environ["X402_MODE"] = "testnet"
        os.environ["SELF_SERVE_KEYS_PER_DAY"] = "2"
        os.environ.pop("SELF_SERVE_FREE_CALLS", None)
        try:
            first = self.client.post("/v1/keys", json={"name": "research agent"})
            self.assertEqual(first.status_code, 201, first.text)
            body = first.json()
            self.assertTrue(body["api_key"].startswith("cite_"))
            self.assertEqual(body["account"]["balance_micro"], 0)
            self.assertEqual(body["account"]["free_remaining"], 0)
            account = self.client.get("/v1/account", headers={"Authorization": "Bearer " + body["api_key"]})
            self.assertEqual(account.status_code, 200)
            self.assertEqual(self.client.post("/v1/keys", json={}).status_code, 201)
            third = self.client.post("/v1/keys", json={})
            self.assertEqual(third.status_code, 403)
            self.assertIn("used up", third.json()["detail"])
        finally:
            os.environ.pop("SELF_SERVE_KEYS_PER_DAY", None)

    def test_instruments_and_llms_txt_are_open(self) -> None:
        listed = self.client.get("/v1/instruments")
        self.assertEqual(listed.status_code, 200)
        codes = {item["jurisdiction"] for item in listed.json()["instruments"]}
        self.assertTrue({"EU", "CH", "GB", "US"} <= codes)
        text = self.client.get("/llms.txt")
        self.assertEqual(text.status_code, 200)
        self.assertIn("text/plain", text.headers["content-type"])
        self.assertIn("/v1/keys", text.text)
        self.assertIn("not legal advice", text.text)

    def test_env_example_has_names_only(self) -> None:
        path = Path(__file__).resolve().parents[1] / ".env.example"
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            name, sep, value = stripped.partition("=")
            self.assertTrue(sep)
            self.assertTrue(name)
            self.assertEqual(value, "")

    def _refuse_network(self, *args, **kwargs):
        raise AssertionError("network disabled in tests")


_ERASURE = (
    "The data subject shall have the right to erasure of personal data without undue delay "
    "where the personal data are no longer necessary."
)


def _pack(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute(
        """
        create table articles (
            id integer primary key,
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
            "2016-04-27",
            "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02016R0679",
            1, "en", "http://data.europa.eu/eli/reg/2016/679/oj",
        ),
        (
            "CH", "235.1", "Bundesgesetz über den Datenschutz", "6", "Auskunft",
            "Die betroffene Person kann Auskunft über ihre Personendaten verlangen.",
            "2023-09-01",
            "https://www.fedlex.admin.ch/eli/cc/2022/491/de#art_6",
            1, "de", "https://fedlex.data.admin.ch/eli/cc/2022/491/20230901",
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
    # The servers only start on a pack that passed `pack --strict`.
    strict.stamp(path)


def _signature(amount: int, marker: str) -> str:
    body = {
        "x402Version": 2,
        "accepted": {
            "scheme": "exact",
            "network": "eip155:84532",
            "amount": str(amount),
            "asset": USDC_SEPOLIA,
            "payTo": OUR,
        },
        "payload": {
            "signature": "0x" + (marker * 65),
            "authorization": {
                "from": PAYER,
                "to": OUR,
                "value": str(amount),
                "validAfter": "0",
                "validBefore": "4000000000",
                "nonce": "0x" + (marker * 32),
            },
        },
    }
    return base64.b64encode(json.dumps(body).encode()).decode()


def _docx(text: str) -> bytes:
    document = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def _receipt(amount: int) -> dict:
    padded = "0x" + "0" * 24 + OUR[2:]
    return {
        "status": "0x1",
        "logs": [{
            "address": USDC_BASE,
            "topics": [
                "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
                "0x" + "ab" * 32,
                padded,
            ],
            "data": hex(amount),
        }],
    }


if __name__ == "__main__":
    unittest.main()
