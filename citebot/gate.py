"""Decide whether a call is a free miss, a free-tier call, a credit debit, or an x402 payment."""

from __future__ import annotations

import os
from dataclasses import dataclass

from citebot.billing import BillingError, Key, costly_calls_today, lookup_token, record_x402, spend
from citebot.billing import allow as allow_key
from citebot.pricing import format_usd, quote_micro
from citebot.x402pay import PaymentError, accept, encode, mode, requirements, settlement_body, settlement_enabled


class GateDenied(Exception):
    def __init__(self, status: int, detail: str, payment: dict | None = None, headers: dict | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.payment = payment
        self.headers = headers or {}


@dataclass(frozen=True)
class Collected:
    key: Key
    charged_micro: int
    outcome: str
    settlement: dict | None
    headers: dict


# Routes that can send a question to the language model, and so cost money even when the call is free.
COSTLY_ROUTES = ("/v1/search", "/v1/match", "mcp/search", "mcp/match_document")


def payments_open() -> bool:
    """Payment headers and top-ups are taken only when real money would move: mainnet, with a facilitator
    settling. Before that, testnet mode only format-checks a header, so taking it would give calls away.
    X402_ALLOW_UNSETTLED=1 re-opens the test path for the operator's own tests; never set it on a server."""
    if mode() == "mainnet" and settlement_enabled():
        return True
    return os.environ.get("X402_ALLOW_UNSETTLED", "").strip() == "1"


def topups_open() -> bool:
    """Prepaid top-ups credit whoever posts a transaction hash first, because a USDC transfer does not name
    the key it was meant for. So they stay closed on mainnet until X402_TOPUPS=1 is set on purpose.
    A payment header is different: the payer signs it for this service, so it cannot be taken by someone else."""
    if os.environ.get("X402_ALLOW_UNSETTLED", "").strip() == "1":
        return True
    return payments_open() and os.environ.get("X402_TOPUPS", "").strip() == "1"


def _limit(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, "").strip() or default))
    except ValueError:
        return default


def guard(key: Key, route: str) -> None:
    """A self-serve key gets a small daily allowance on routes that cost a model call, and all such keys
    together get a daily total, so free keys cannot use up what the Telegram bot's searches need."""
    if not key.name.startswith("self:") or route not in COSTLY_ROUTES:
        return
    own, everyone = costly_calls_today(key.prefix, COSTLY_ROUTES)
    if own >= _limit("SELF_SERVE_COSTLY_PER_KEY_DAY", 25) or everyone >= _limit("SELF_SERVE_COSTLY_PER_DAY", 250):
        raise GateDenied(429, "Today's search and match allowance for free keys is used up. Try again tomorrow.")


def authenticate(token: str | None) -> Key:
    key = lookup_token(token or "")
    if key is None:
        raise GateDenied(401, "API key required.")
    if not allow_key(key.id):
        raise GateDenied(429, "Rate limit exceeded for this key.")
    return key


def collect(
    key: Key,
    kind: str | None,
    payment_header: str | None,
    resource_url: str,
    description: str,
) -> Collected:
    """Charge for a hit. A miss (`kind is None`) is free and does not use the free tier."""
    if kind is None:
        return Collected(key, 0, "miss", None, {})
    spent = spend(key, kind)
    if spent is not None:
        return Collected(key, spent.charged_micro, spent.source, None, {})
    if not payments_open():
        raise GateDenied(403, "This key's free calls are used up, and paid calls are not open yet.")
    header = (payment_header or "").strip()
    if header:
        try:
            payment = accept(header, quote_micro(kind))
            record_x402(key, kind, payment.nonce, payment.payer)
        except (PaymentError, BillingError) as exc:
            raise _required(kind, resource_url, description, exc.reason) from exc
        body = settlement_body(payment)
        return Collected(
            key,
            quote_micro(kind),
            "x402",
            body,
            {"PAYMENT-RESPONSE": encode(body)},
        )
    raise _required(kind, resource_url, description, "PAYMENT-SIGNATURE header is required")


def _required(kind: str, resource_url: str, description: str, error: str) -> GateDenied:
    try:
        body = requirements(quote_micro(kind), resource_url, description)
    except PaymentError as exc:
        return GateDenied(503, exc.reason)
    body["error"] = error
    return GateDenied(
        402,
        error,
        payment=body,
        headers={"PAYMENT-REQUIRED": encode(body)},
    )


def charged_usd(micro: int) -> str:
    return format_usd(micro)
