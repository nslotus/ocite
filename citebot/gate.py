"""Decide whether a call is a free miss, a free-tier call, a credit debit, or an x402 payment."""

from __future__ import annotations

from dataclasses import dataclass

from citebot.billing import BillingError, Key, lookup_token, record_x402, spend
from citebot.billing import allow as allow_key
from citebot.pricing import format_usd, quote_micro
from citebot.x402pay import PaymentError, accept, encode, requirements, settlement_body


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
