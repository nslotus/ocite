"""x402 exact-scheme challenge for USDC on Base.

Demo mode is the default. It checks the shape of an EIP-3009 authorization
and records the nonce. It does not recover the signature and it does not
broadcast a transaction. Settlement runs only when X402_SETTLE=1, a
facilitator URL is set, and the mode is testnet or mainnet.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.request
from dataclasses import dataclass

from citebot.pay import USDC_BASE

X402_VERSION = 2
USDC_SEPOLIA = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
DEMO_PAYTO = "0x000000000000000000000000000000000000dEaD"
_MAINNET_NETWORK = "eip155:8453"
_TESTNET_NETWORK = "eip155:84532"
_POLYGON_NETWORK = "eip155:137"
# Circle's own USDC on Polygon (name() "USD Coin", version 2, EIP-3009). Not the older bridged USDC.e.
USDC_POLYGON = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
_SIG = re.compile(r"^0x[0-9a-fA-F]{130}$")
_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")

# The EIP-712 domain name each USDC contract signs under (its name()). It differs between the two
# chains, and a payer who signs under the wrong one is rejected as an invalid signature.
_USDC_NAME = {_MAINNET_NETWORK: "USD Coin", _TESTNET_NETWORK: "USDC", _POLYGON_NETWORK: "USD Coin"}

_NETWORK_ALIASES = {
    "eip155:84532": _TESTNET_NETWORK,
    "base-sepolia": _TESTNET_NETWORK,
    "eip155:8453": _MAINNET_NETWORK,
    "base": _MAINNET_NETWORK,
    "eip155:137": _POLYGON_NETWORK,
    "polygon": _POLYGON_NETWORK,
}


class PaymentError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class AcceptedPayment:
    nonce: str
    payer: str
    amount: str
    network: str
    settled: bool
    transaction: str


def mode() -> str:
    raw = os.environ.get("X402_MODE", "").strip().lower() or "demo"
    if raw not in {"demo", "testnet", "mainnet"}:
        return "demo"
    return raw


def network() -> str:
    return _MAINNET_NETWORK if mode() == "mainnet" else _TESTNET_NETWORK


def asset() -> str:
    return USDC_BASE if mode() == "mainnet" else USDC_SEPOLIA


def offered() -> dict[str, str]:
    """Network -> USDC contract for every way this service takes a payment. The first is the default.
    Polygon is offered only on mainnet and only when X402_POLYGON=1."""
    options = {network(): asset()}
    if mode() == "mainnet" and os.environ.get("X402_POLYGON", "").strip() == "1":
        options[_POLYGON_NETWORK] = USDC_POLYGON
    return options


def pay_to() -> str:
    configured = os.environ.get("PAY_USDC_ADDRESS", "").strip()
    if configured:
        return configured
    if mode() == "demo":
        return DEMO_PAYTO
    return ""


def settlement_enabled() -> bool:
    """True only when a facilitator would be asked to move funds."""
    if os.environ.get("X402_SETTLE", "").strip() != "1":
        return False
    if mode() == "demo":
        return False
    if not os.environ.get("X402_FACILITATOR_URL", "").strip():
        return False
    return True


def requirements(amount_micro: int, resource_url: str, description: str) -> dict:
    destination = pay_to()
    if not destination:
        raise PaymentError("The USDC address is not set.")
    if mode() != "mainnet" and network() == _MAINNET_NETWORK:
        raise PaymentError("This mode does not quote mainnet.")
    return {
        "x402Version": X402_VERSION,
        "error": "PAYMENT-SIGNATURE header is required",
        "resource": {
            "url": resource_url,
            "description": description,
            "mimeType": "application/json",
            "serviceName": "Ocite",
        },
        "accepts": [
            {
                "scheme": "exact",
                "network": chain,
                "amount": str(amount_micro),
                "asset": token,
                "payTo": destination,
                "maxTimeoutSeconds": 300,
                "extra": {
                    "name": _USDC_NAME[chain],
                    "version": "2",
                    "assetTransferMethod": "eip3009",
                },
            }
            for chain, token in offered().items()
        ],
    }


def encode(body: dict) -> str:
    raw = json.dumps(body, separators=(",", ":")).encode()
    return base64.b64encode(raw).decode()


def decode_header(value: str) -> dict:
    text = value.strip()
    if not text:
        raise PaymentError("The payment header is empty.")
    padded = text + "=" * ((4 - len(text) % 4) % 4)
    try:
        decoded = base64.b64decode(padded, validate=False)
        body = json.loads(decoded.decode())
    except (ValueError, json.JSONDecodeError) as exc:
        raise PaymentError("The payment header is not valid JSON.") from exc
    if not isinstance(body, dict):
        raise PaymentError("The payment header is not an object.")
    return body


def accept(header: str, amount_micro: int, *, now: int | None = None) -> AcceptedPayment:
    """Accept a payment header or raise PaymentError. Demo does not settle."""
    payload = decode_header(header)
    version = payload.get("x402Version")
    if version not in (1, 2):
        raise PaymentError("Unsupported x402 version.")
    inner = payload.get("payload") or {}
    authorization = inner.get("authorization") or {}
    signature = inner.get("signature")
    if isinstance(signature, dict):
        signature = _join_signature(signature)
    if not isinstance(signature, str) or _SIG.fullmatch(signature) is None:
        raise PaymentError("The signature is missing.")
    payer = str(authorization.get("from") or "")
    destination = str(authorization.get("to") or "")
    value = str(authorization.get("value") or "")
    nonce = str(authorization.get("nonce") or "")
    if _ADDR.fullmatch(payer) is None or _ADDR.fullmatch(destination) is None:
        raise PaymentError("The authorization addresses are missing.")
    if destination.lower() != pay_to().lower():
        raise PaymentError("The payment is not addressed to this service.")
    try:
        paid = int(value)
    except ValueError as exc:
        raise PaymentError("The payment amount is not a number.") from exc
    if paid < amount_micro:
        raise PaymentError("The payment amount is short.")
    clock = int(time.time()) if now is None else now
    try:
        valid_after = int(str(authorization.get("validAfter") or "0"))
        valid_before = int(str(authorization.get("validBefore") or "0"))
    except ValueError as exc:
        raise PaymentError("The payment window is not a timestamp.") from exc
    if valid_after > clock or valid_before <= clock:
        raise PaymentError("The payment window is not open.")
    if not nonce:
        raise PaymentError("The payment nonce is missing.")
    chosen = payload.get("accepted") if isinstance(payload.get("accepted"), dict) else {}
    chosen_network = _NETWORK_ALIASES.get(str(chosen.get("network") or network()).lower(), str(chosen.get("network") or ""))
    if chosen_network not in offered():
        raise PaymentError("The payment network does not match the quote.")
    if chosen.get("asset") and str(chosen["asset"]).lower() != offered()[chosen_network].lower():
        raise PaymentError("The payment token does not match the quote.")
    if chosen_network == _MAINNET_NETWORK and mode() != "mainnet":
        raise PaymentError("Mainnet payments are refused in this mode.")
    scheme = str(chosen.get("scheme") or "exact")
    if scheme != "exact":
        raise PaymentError("Only the exact scheme is accepted.")
    settled = False
    transaction = ""
    if settlement_enabled():
        settled, transaction = _facilitate(payload, amount_micro, chosen_network)
    return AcceptedPayment(
        nonce=nonce.lower(),
        payer=payer,
        amount=str(paid),
        network=chosen_network,
        settled=settled,
        transaction=transaction,
    )


def settlement_body(payment: AcceptedPayment) -> dict:
    return {
        "success": True,
        "transaction": payment.transaction,
        "network": payment.network,
        "payer": payment.payer,
        "amount": payment.amount,
    }


def _join_signature(parts: dict) -> str:
    try:
        r = str(parts["r"])
        s = str(parts["s"])
        v = int(parts["v"])
    except (KeyError, TypeError, ValueError):
        return ""
    r = r.removeprefix("0x").rjust(64, "0")
    s = s.removeprefix("0x").rjust(64, "0")
    return "0x" + r + s + f"{v:02x}"


def _facilitate(payload: dict, amount_micro: int, chain: str) -> tuple[bool, str]:
    """Ask a facilitator to verify and settle. Not used in demo mode."""
    if mode() != "mainnet" and network() == _MAINNET_NETWORK:
        raise PaymentError("Refusing to settle mainnet from this mode.")
    base = os.environ.get("X402_FACILITATOR_URL", "").strip().rstrip("/")
    quoted = requirements(amount_micro, payload.get("resource", {}).get("url", ""), "Ocite")["accepts"]
    requirement = next(item for item in quoted if item["network"] == chain)
    body = {"x402Version": X402_VERSION, "paymentPayload": payload, "paymentRequirements": requirement}
    verified = _post(base + "/verify", body)
    if not verified.get("isValid"):
        raise PaymentError(str(verified.get("invalidReason") or "The facilitator rejected the payment."))
    settled = _post(base + "/settle", body)
    if not settled.get("success"):
        raise PaymentError(str(settled.get("errorReason") or "Settlement failed."))
    return True, str(settled.get("transaction") or "")


def _post(url: str, body: dict) -> dict:
    data = json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers={"content-type": "application/json", "accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        parsed = json.loads(response.read().decode())
    if not isinstance(parsed, dict):
        raise PaymentError("The facilitator returned an unexpected body.")
    return parsed
