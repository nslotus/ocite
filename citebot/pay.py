"""A paid reply is released after a USDC, USDT, or TON transfer.

USDT is the official Tether jetton on TON. USDC is Circle's contract on Base.
A jetton is accepted only when its master address matches that Tether contract.
Cards are not taken.
"""

from __future__ import annotations

import base64
import json
import math
import os
import urllib.request

USDT_MASTER = "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
TONAPI = "https://tonapi.io/v2/accounts/{address}/events?limit=50"
BASE_RPC = "https://mainnet.base.org"
BASE_RPC_FALLBACK = "https://base-rpc.publicnode.com"
USER_AGENT = "OciteBot/1.0 (+https://t.me/OCite_bot)"
# PAY_NETWORK=base-sepolia is for a short test window only: anyone can pay with
# free testnet USDC while it is set. Anything else means Base mainnet.
SEPOLIA = "base-sepolia"
USDC_BASE_SEPOLIA = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
SEPOLIA_RPCS = ("https://sepolia.base.org", "https://base-sepolia-rpc.publicnode.com")
PRICE_URL = "https://api.coingecko.com/api/v3/simple/price?ids=the-open-network&vs_currencies=usd"


def price_usd() -> float:
    raw = os.environ.get("PRICE_USD", "1")
    return float(raw)


# Inside Telegram apps a digital good is paid in Telegram Stars only (Bot Developer Terms
# 6.2); the transfers in this module are for the API and MCP, never the bot.
DEFAULT_PRICE_STARS = 75


def stars_price() -> int:
    """PRICE_STARS: what one paid reply costs in the bot, in whole Stars."""
    raw = os.environ.get("PRICE_STARS", "").strip()
    return max(1, int(raw)) if raw else DEFAULT_PRICE_STARS


def ton_address() -> str:
    return os.environ.get("PAY_TON_ADDRESS", "").strip()


def usdc_address() -> str:
    return os.environ.get("PAY_USDC_ADDRESS", "").strip()


def payment_methods() -> str:
    """The methods this host has an address for, in words for the /start text."""
    methods = []
    if usdc_address():
        methods.append(usdc_label())
    if ton_address():
        methods.append("USDT or TON on TON")
    if not methods:
        return "not set up on this host yet"
    return " or ".join(methods)


def demo_enabled() -> bool:
    return os.environ.get("PAY_DEMO", "").strip() == "1"


def stable_units() -> int:
    return int(math.ceil(price_usd() * 1_000_000))


def ton_nanoton(ton_usd: float) -> int:
    tons = math.ceil((price_usd() / ton_usd) * 100) / 100
    return int(round(tons * 1_000_000_000))


def raw_address(addr: str) -> str:
    text = addr.strip()
    if not text:
        return ""
    head, sep, tail = text.partition(":")
    if sep and head.lstrip("-").isdigit() and all(ch in "0123456789abcdefABCDEF" for ch in tail):
        return f"{int(head)}:{tail.lower()}"
    padded = text.replace("-", "+").replace("_", "/")
    padded += "=" * ((4 - len(padded) % 4) % 4)
    data = base64.b64decode(padded)
    if len(data) < 34:
        return ""
    workchain = data[1]
    if workchain >= 128:
        workchain -= 256
    return f"{workchain}:{data[2:34].hex()}"


def match_events(events: list[dict], open_ids: set[str], ton_min: int, usdt_min: int) -> list[tuple[str, str, str]]:
    """Return (order id, event id, asset) for transfers that pay an open order."""
    usdt = raw_address(USDT_MASTER)
    found: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for event in events:
        event_id = str(event.get("event_id") or "")
        for action in event.get("actions") or []:
            if action.get("status") not in (None, "ok"):
                continue
            kind = action.get("type")
            if kind == "TonTransfer":
                body = action.get("TonTransfer") or {}
                comment = str(body.get("comment") or "").strip()
                amount = int(body.get("amount") or 0)
                if comment in open_ids and comment not in seen and amount >= ton_min:
                    found.append((comment, event_id, "TON"))
                    seen.add(comment)
            elif kind == "JettonTransfer":
                body = action.get("JettonTransfer") or {}
                jetton = body.get("jetton") or {}
                if raw_address(str(jetton.get("address") or "")) != usdt:
                    continue
                comment = str(body.get("comment") or "").strip()
                amount = int(body.get("amount") or 0)
                if comment in open_ids and comment not in seen and amount >= usdt_min:
                    found.append((comment, event_id, "USDT"))
                    seen.add(comment)
    return found


def usdc_amount(receipt: dict, our_address: str, minimum: int) -> int | None:
    if str(receipt.get("status")) != "0x1":
        return None
    ours = our_address.lower().removeprefix("0x")
    for log in receipt.get("logs") or []:
        if str(log.get("address") or "").lower() != usdc_contract().lower():
            continue
        topics = [str(topic).lower() for topic in log.get("topics") or []]
        if len(topics) < 3 or topics[0] != TRANSFER_TOPIC:
            continue
        if topics[2][-40:] != ours[-40:]:
            continue
        amount = int(str(log.get("data") or "0x0"), 16)
        if amount >= minimum:
            return amount
    return None


def instructions(order_id: str, preview: str, ton_usd: float | None) -> str:
    price = price_usd()
    lines = [
        preview,
        "",
        f"Order {order_id}.",
    ]
    base = usdc_address()
    if base:
        lines.append(f"Pay {price:.2f} {usdc_label()} to {base}, then send /paid and the transaction hash.")
    wallet = ton_address()
    if wallet and ton_usd:
        tons = ton_nanoton(ton_usd) / 1_000_000_000
        lines.append(
            f"{'Or pay' if base else 'Pay'} {tons:.2f} TON or {price:.2f} USDT on TON to {wallet}, "
            f"with exactly this comment: {order_id}"
        )
    elif wallet:
        lines.append(
            f"{'Or pay' if base else 'Pay'} {price:.2f} USDT on TON to {wallet}, "
            f"with exactly this comment: {order_id}"
        )
    if not wallet and not base:
        lines.append("No payment address is set on this host, so the reply cannot be paid for yet.")
    if demo_enabled():
        lines.append("")
        lines.append("Demo mode is on. /paid demo delivers this reply without a transfer.")
    return "\n".join(lines)


def fetch_json(url: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    # mainnet.base.org answers 403 to Python's default User-Agent, which would
    # leave every USDC payment unverified.
    headers = {"content-type": "application/json", "accept": "application/json", "user-agent": USER_AGENT}
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode())


def ton_usd_price() -> float | None:
    try:
        body = fetch_json(PRICE_URL)
        return float(body["the-open-network"]["usd"])
    except (KeyError, TypeError, ValueError, OSError):
        return None


def fetch_events(address: str) -> list[dict]:
    body = fetch_json(TONAPI.format(address=address))
    events = body.get("events")
    return events if isinstance(events, list) else []


def fetch_receipt(tx_hash: str) -> dict:
    """The receipt from the first Base endpoint that answers.

    The public endpoints rate-limit by IP, and a shared host shares its IP.
    """
    last: OSError | None = None
    for rpc_url in base_rpcs():
        try:
            return fetch_receipt_from(rpc_url, tx_hash)
        except OSError as exc:
            last = exc
    assert last is not None
    raise last


def testnet() -> bool:
    return os.environ.get("PAY_NETWORK", "").strip().lower() == SEPOLIA


def usdc_contract() -> str:
    return USDC_BASE_SEPOLIA if testnet() else USDC_BASE


def usdc_label() -> str:
    return "USDC on Base Sepolia testnet (test tokens, not real money)" if testnet() else "USDC on Base"


def base_rpcs() -> list[str]:
    if testnet():
        return list(SEPOLIA_RPCS)
    configured = os.environ.get("PAY_BASE_RPC", "").strip()
    urls = [configured] if configured else []
    return urls + [url for url in (BASE_RPC, BASE_RPC_FALLBACK) if url not in urls]


def fetch_receipt_from(rpc_url: str, tx_hash: str) -> dict:
    return fetch_json(rpc_url, {"jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionReceipt", "params": [tx_hash]})
