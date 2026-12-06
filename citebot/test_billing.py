"""Credits, the shared charge-id guard, and x402 demo acceptance. No network."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import unittest
import urllib.request
from tempfile import TemporaryDirectory
from unittest import mock

from citebot.billing import (
    BillingError,
    create_key,
    credit_events,
    credit_usdc,
    grant_demo_credit,
    lookup_token,
    reset_limits,
    spend,
)
from citebot.charges import charge_used
from citebot.pay import USDC_BASE, USDT_MASTER
from citebot.x402pay import USDC_SEPOLIA, accept, requirements, settlement_enabled


OUR = "0x1111111111111111111111111111111111111111"
PAYER = "0x857b06519E91e3A54538791bDbb0E22373e36b66"


def _receipt(amount: int = 2_000_000) -> dict:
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


def _usdt(comment: str, amount: int, event_id: str = "evt-usdt") -> dict:
    return {
        "event_id": event_id,
        "actions": [{
            "type": "JettonTransfer",
            "status": "ok",
            "JettonTransfer": {
                "comment": comment,
                "amount": str(amount),
                "jetton": {"address": USDT_MASTER},
            },
        }],
    }


class BillingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self._env = {
            "BILLING_DB": os.environ.get("BILLING_DB"),
            "ORDERS_DB": os.environ.get("ORDERS_DB"),
            "X402_MODE": os.environ.get("X402_MODE"),
            "X402_SETTLE": os.environ.get("X402_SETTLE"),
            "X402_FACILITATOR_URL": os.environ.get("X402_FACILITATOR_URL"),
            "PAY_USDC_ADDRESS": os.environ.get("PAY_USDC_ADDRESS"),
            "FREE_TIER_CALLS": os.environ.get("FREE_TIER_CALLS"),
        }
        os.environ["BILLING_DB"] = str(self.tmp.name + "/billing.db")
        os.environ["ORDERS_DB"] = str(self.tmp.name + "/orders.db")
        os.environ["X402_MODE"] = "demo"
        os.environ["PAY_USDC_ADDRESS"] = OUR
        os.environ["FREE_TIER_CALLS"] = "1"
        os.environ.pop("X402_SETTLE", None)
        os.environ.pop("X402_FACILITATOR_URL", None)
        reset_limits()
        self._urlopen = urllib.request.urlopen
        urllib.request.urlopen = self._refuse_network

    def tearDown(self) -> None:
        urllib.request.urlopen = self._urlopen
        for name, value in self._env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def test_usdc_topup_is_single_use_and_blocks_a_telegram_claim(self) -> None:
        key, _token = create_key("agent")
        tx = "0x" + "ab" * 32
        balance = credit_usdc(key, tx, _receipt(), OUR)
        self.assertEqual(balance, 2_000_000)
        with self.assertRaises(BillingError):
            credit_usdc(key, tx, _receipt(), OUR)
        self.assertTrue(charge_used(tx))

    def test_a_telegram_charge_cannot_top_up(self) -> None:
        key, _token = create_key("agent")
        tx = "0x" + "cd" * 32
        con = sqlite3.connect(os.environ["ORDERS_DB"])
        con.execute("create table orders (id text primary key, charge_id text)")
        con.execute("insert into orders (id, charge_id) values ('order', ?)", (tx,))
        con.commit()
        con.close()
        with self.assertRaises(BillingError):
            credit_usdc(key, tx, _receipt(), OUR)

    def test_usdt_comment_credits_the_key_once(self) -> None:
        key, _token = create_key("agent")
        events = [_usdt(key.id, 1_500_000)]
        balance = credit_events(key, events, ton_usd=None)
        self.assertEqual(balance, 1_500_000)
        with self.assertRaises(BillingError):
            credit_events(key, events, ton_usd=None)

    def test_free_tier_then_balance_then_x402_nonce(self) -> None:
        key, token = create_key("agent")
        self.assertEqual(spend(key, "cite").source, "free_tier")
        self.assertIsNone(spend(lookup_token(token), "cite"))
        grant_demo_credit(lookup_token(token), 10_000)
        self.assertEqual(spend(lookup_token(token), "cite").source, "credit")
        self.assertFalse(settlement_enabled())
        os.environ["X402_SETTLE"] = "1"
        os.environ["X402_FACILITATOR_URL"] = "http://127.0.0.1:9"
        self.assertFalse(settlement_enabled())
        quoted = requirements(10_000, "http://127.0.0.1/v1/cite", "Name one held article")
        self.assertEqual(quoted["accepts"][0]["network"], "eip155:84532")
        self.assertEqual(quoted["accepts"][0]["asset"], USDC_SEPOLIA)
        self.assertNotEqual(quoted["accepts"][0]["asset"].lower(), USDC_BASE.lower())
        header = _signature(10_000, "aa")
        payment = accept(header, 10_000, now=1_800_000_000)
        self.assertFalse(payment.settled)
        self.assertEqual(payment.transaction, "")
        self.assertEqual(payment.network, "eip155:84532")

    def test_demo_credit_is_refused_outside_demo(self) -> None:
        key, _token = create_key("agent")
        os.environ["X402_MODE"] = "testnet"
        with self.assertRaises(BillingError):
            grant_demo_credit(key, 10_000)

    def _refuse_network(self, *args, **kwargs):
        raise AssertionError("network disabled in tests")


def _signature(amount: int, marker: str) -> str:
    body = {
        "x402Version": 2,
        "accepted": {
            "scheme": "exact",
            "network": "eip155:84532",
            "amount": str(amount),
            "asset": USDC_SEPOLIA,
            "payTo": OUR,
            "maxTimeoutSeconds": 60,
            "extra": {"name": "USDC", "version": "2"},
        },
        "payload": {
            "signature": "0x" + marker * 65,
            "authorization": {
                "from": PAYER,
                "to": OUR,
                "value": str(amount),
                "validAfter": "0",
                "validBefore": "4000000000",
                "nonce": "0x" + marker * 32,
            },
        },
    }
    return base64.b64encode(json.dumps(body).encode()).decode()


if __name__ == "__main__":
    unittest.main()
