"""Payment matching. No network."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from citebot.pay import USDT_MASTER, match_events, raw_address, usdc_amount

USDT_RAW = raw_address(USDT_MASTER)
OPEN = {"abc123"}


def _ton(comment: str, amount: int, status: str = "ok") -> dict:
    return {
        "event_id": "evt-ton",
        "actions": [{"type": "TonTransfer", "status": status, "TonTransfer": {"comment": comment, "amount": amount}}],
    }


def _usdt(comment: str, amount: int, master: str = USDT_RAW) -> dict:
    return {
        "event_id": "evt-usdt",
        "actions": [{
            "type": "JettonTransfer",
            "status": "ok",
            "JettonTransfer": {
                "comment": comment,
                "amount": str(amount),
                "jetton": {"address": master, "symbol": "USD₮"},
            },
        }],
    }


class PayTest(unittest.TestCase):
    def test_ton_comment_pays_the_order(self) -> None:
        hit = match_events([_ton("abc123", 1_500_000_000)], OPEN, ton_min=1_000_000_000, usdt_min=1_000_000)
        self.assertEqual(hit, [("abc123", "evt-ton", "TON")])

    def test_short_ton_and_other_comment_are_ignored(self) -> None:
        events = [_ton("abc123", 10), _ton("other", 5_000_000_000)]
        self.assertEqual(match_events(events, OPEN, 1_000_000_000, 1_000_000), [])

    def test_official_usdt_pays_and_a_lookalike_does_not(self) -> None:
        events = [
            _usdt("abc123", 1_000_000, master="0:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
            _usdt("abc123", 1_000_000),
        ]
        hit = match_events(events, OPEN, 1, 1_000_000)
        self.assertEqual(hit, [("abc123", "evt-usdt", "USDT")])

    def test_friendly_usdt_master_matches_the_raw_form(self) -> None:
        events = [_usdt("abc123", 2_000_000, master=USDT_MASTER)]
        hit = match_events(events, OPEN, 1, 1_000_000)
        self.assertEqual(hit[0][2], "USDT")

    def test_usdc_log_must_be_the_base_contract(self) -> None:
        our = "0x1111111111111111111111111111111111111111"
        padded = "0x" + "0" * 24 + our[2:]
        good = {
            "status": "0x1",
            "logs": [{
                "address": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                "topics": [
                    "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
                    "0x" + "ab" * 32,
                    padded,
                ],
                "data": hex(1_000_000),
            }],
        }
        self.assertEqual(usdc_amount(good, our, 1_000_000), 1_000_000)
        fake = {"status": "0x1", "logs": [{**good["logs"][0], "address": "0x" + "22" * 20}]}
        self.assertIsNone(usdc_amount(fake, our, 1_000_000))



class PaymentMethodsTest(unittest.TestCase):
    """Invoices and /start name only the methods this host has an address for."""

    def _with(self, ton: str, usdc: str):
        return mock.patch.dict(os.environ, {"PAY_TON_ADDRESS": ton, "PAY_USDC_ADDRESS": usdc, "PAY_DEMO": ""})

    def test_usdc_only_hides_ton(self) -> None:
        from citebot.pay import instructions, payment_methods

        with self._with("", "0x3aAa6b630Fb777C9580Ef1C715942B92eB5DA7E5"):
            text = instructions("abc123", "Preview.", None)
            self.assertIn("USDC on Base to 0x3aAa6b630Fb777C9580Ef1C715942B92eB5DA7E5", text)
            self.assertNotIn("TON", text)
            self.assertEqual(payment_methods(), "USDC on Base")

    def test_nothing_set_says_so(self) -> None:
        from citebot.pay import instructions, payment_methods

        with self._with("", ""):
            self.assertIn("cannot be paid for yet", instructions("abc123", "Preview.", None))
            self.assertEqual(payment_methods(), "not set up on this host yet")

    def test_start_text_names_stars_even_with_a_wallet_set(self) -> None:
        # Inside Telegram a digital good is paid in Stars only; a configured wallet is for the API.
        from citebot.bot import start_text

        with self._with("", "0x3aAa6b630Fb777C9580Ef1C715942B92eB5DA7E5"):
            text = start_text()
        self.assertIn("75 Telegram Stars", text)
        self.assertNotIn("USDC", text)


class ReceiptFallbackTest(unittest.TestCase):
    def test_a_refusing_endpoint_falls_through_to_the_next(self) -> None:
        import urllib.error

        from citebot import pay

        calls: list[str] = []

        def fake(url: str, tx_hash: str) -> dict:
            calls.append(url)
            if url == pay.BASE_RPC:
                raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
            return {"result": {"status": "0x1"}}

        with mock.patch.dict(os.environ, {"PAY_BASE_RPC": ""}), mock.patch.object(pay, "fetch_receipt_from", side_effect=fake):
            self.assertEqual(pay.fetch_receipt("0xabc"), {"result": {"status": "0x1"}})
        self.assertEqual(calls, [pay.BASE_RPC, pay.BASE_RPC_FALLBACK])

    def test_every_endpoint_refusing_raises(self) -> None:
        from citebot import pay

        with mock.patch.dict(os.environ, {"PAY_BASE_RPC": ""}), mock.patch.object(
            pay, "fetch_receipt_from", side_effect=OSError("down")
        ):
            with self.assertRaises(OSError):
                pay.fetch_receipt("0xabc")



class TestnetSwitchTest(unittest.TestCase):
    OUR = "0x3aAa6b630Fb777C9580Ef1C715942B92eB5DA7E5"

    def _receipt(self, contract: str) -> dict:
        return {
            "status": "0x1",
            "logs": [{
                "address": contract,
                "topics": [
                    "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
                    "0x" + "ab" * 32,
                    "0x" + "0" * 24 + self.OUR[2:].lower(),
                ],
                "data": hex(1_000_000),
            }],
        }

    def test_mainnet_is_the_default_and_refuses_testnet_usdc(self) -> None:
        from citebot import pay

        with mock.patch.dict(os.environ, {"PAY_NETWORK": ""}):
            self.assertEqual(pay.usdc_amount(self._receipt(pay.USDC_BASE), self.OUR, 1_000_000), 1_000_000)
            self.assertIsNone(pay.usdc_amount(self._receipt(pay.USDC_BASE_SEPOLIA), self.OUR, 1))
            self.assertIn("https://mainnet.base.org", pay.base_rpcs())
            self.assertEqual(pay.usdc_label(), "USDC on Base")

    def test_sepolia_switch_checks_testnet_usdc_and_says_so(self) -> None:
        from citebot import pay

        with mock.patch.dict(os.environ, {"PAY_NETWORK": "base-sepolia", "PAY_USDC_ADDRESS": self.OUR, "PAY_TON_ADDRESS": ""}):
            self.assertEqual(pay.usdc_amount(self._receipt(pay.USDC_BASE_SEPOLIA), self.OUR, 1_000_000), 1_000_000)
            self.assertIsNone(pay.usdc_amount(self._receipt(pay.USDC_BASE), self.OUR, 1))
            self.assertEqual(pay.base_rpcs(), list(pay.SEPOLIA_RPCS))
            self.assertIn("testnet (test tokens, not real money)", pay.instructions("abc", "Preview.", None))


if __name__ == "__main__":
    unittest.main()
