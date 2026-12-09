"""API keys, prepaid balance, and the request log.

Balances are USDC atomic units. A top-up uses the same USDC and TON receipt
checks as the Telegram bot, and the same charge-id guard.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from collections import deque
from dataclasses import dataclass

from citebot.charges import billing_path, charge_used
from citebot.pay import USDT_MASTER, match_events, raw_address, usdc_amount
from citebot.pricing import format_usd, free_tier_calls, quote_micro, rate_limit_per_minute

_WINDOWS: dict[str, deque[float]] = {}


class BillingError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Key:
    id: str
    name: str
    prefix: str
    balance_micro: int
    free_remaining: int


@dataclass(frozen=True)
class Charge:
    charged_micro: int
    source: str


def ensure_schema() -> None:
    path = billing_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(
            """
            create table if not exists keys (
                id text primary key,
                name text not null,
                key_hash text not null unique,
                key_prefix text not null,
                balance_micro integer not null default 0,
                free_remaining integer not null,
                disabled integer not null default 0,
                created_at text default current_timestamp
            )
            """
        )
        con.execute(
            """
            create table if not exists ledger (
                id integer primary key,
                key_id text not null,
                amount_micro integer not null,
                reason text not null,
                asset text,
                charge_id text unique,
                created_at text default current_timestamp
            )
            """
        )
        con.execute(
            """
            create table if not exists requests (
                id integer primary key,
                created_at text default current_timestamp,
                key_prefix text,
                route text not null,
                status integer not null,
                charged_micro integer not null default 0,
                outcome text not null
            )
            """
        )
        con.commit()
    finally:
        con.close()


def create_key(name: str) -> tuple[Key, str]:
    ensure_schema()
    token = "cite_" + secrets.token_urlsafe(32)
    key_id = secrets.token_hex(8)
    prefix = token[:12]
    con = _connect()
    try:
        con.execute(
            """
            insert into keys (id, name, key_hash, key_prefix, balance_micro, free_remaining)
            values (?, ?, ?, ?, 0, ?)
            """,
            (key_id, name.strip() or "key", _hash(token), prefix, free_tier_calls()),
        )
        con.commit()
    finally:
        con.close()
    return lookup_token(token), token


def create_self_serve_key(name: str, *, free_calls: int, daily_cap: int) -> tuple[Key, str]:
    """A key anyone can ask for. It holds no balance, and only the free calls the operator allows.

    daily_cap bounds how many such keys are made per UTC day (0 turns self-serve off), so a
    script cannot fill the table or farm the free tier.
    """
    if daily_cap <= 0:
        raise BillingError("Self-serve keys are not open. Ask the operator for a key.")
    ensure_schema()
    con = _connect()
    try:
        made = con.execute(
            "select count(*) from keys where name like 'self:%' and date(created_at) = date('now')"
        ).fetchone()[0]
        if made >= daily_cap:
            raise BillingError("Today's self-serve keys are used up. Try again tomorrow.")
        token = "cite_" + secrets.token_urlsafe(32)
        key_id = secrets.token_hex(8)
        label = "self:" + (name.strip()[:40] or "agent")
        con.execute(
            "insert into keys (id, name, key_hash, key_prefix, balance_micro, free_remaining) values (?, ?, ?, ?, 0, ?)",
            (key_id, label, _hash(token), token[:12], max(0, free_calls)),
        )
        con.commit()
    finally:
        con.close()
    return lookup_token(token), token


def lookup_token(token: str) -> Key | None:
    if not token:
        return None
    ensure_schema()
    con = _connect()
    try:
        row = con.execute(
            """
            select id, name, key_prefix, balance_micro, free_remaining
            from keys
            where key_hash = ? and disabled = 0
            """,
            (_hash(token.strip()),),
        ).fetchone()
    finally:
        con.close()
    if row is None:
        return None
    return Key(*row)


def list_keys() -> list[Key]:
    ensure_schema()
    con = _connect()
    try:
        rows = con.execute(
            """
            select id, name, key_prefix, balance_micro, free_remaining
            from keys
            where disabled = 0
            order by created_at
            """
        ).fetchall()
    finally:
        con.close()
    return [Key(*row) for row in rows]


def allow(key_id: str, *, now: float | None = None) -> bool:
    limit = rate_limit_per_minute()
    clock = time.monotonic() if now is None else now
    window = _WINDOWS.setdefault(key_id, deque())
    while window and clock - window[0] >= 60:
        window.popleft()
    if len(window) >= limit:
        return False
    window.append(clock)
    return True


def reset_limits() -> None:
    _WINDOWS.clear()


def log_request(prefix: str, route: str, status: int, charged_micro: int, outcome: str) -> None:
    ensure_schema()
    con = _connect()
    try:
        con.execute(
            """
            insert into requests (key_prefix, route, status, charged_micro, outcome)
            values (?, ?, ?, ?, ?)
            """,
            (prefix, route, status, charged_micro, outcome),
        )
        con.commit()
    finally:
        con.close()


def recent_requests(limit: int = 20) -> list[tuple]:
    ensure_schema()
    con = _connect()
    try:
        return con.execute(
            """
            select key_prefix, route, status, charged_micro, outcome
            from requests
            order by id desc
            limit ?
            """,
            (limit,),
        ).fetchall()
    finally:
        con.close()


def spend(key: Key, kind: str) -> Charge | None:
    """Spend one free call or enough balance. None means the key cannot pay."""
    price = quote_micro(kind)
    if price <= 0:
        return Charge(0, "preview")
    con = _connect()
    try:
        con.execute("begin immediate")
        row = con.execute(
            "select free_remaining, balance_micro from keys where id = ? and disabled = 0",
            (key.id,),
        ).fetchone()
        if row is None:
            con.rollback()
            return None
        free_remaining, balance = int(row[0]), int(row[1])
        if free_remaining > 0:
            con.execute("update keys set free_remaining = free_remaining - 1 where id = ?", (key.id,))
            con.execute(
                "insert into ledger (key_id, amount_micro, reason, asset) values (?, 0, 'free_tier', 'FREE')",
                (key.id,),
            )
            con.commit()
            return Charge(0, "free_tier")
        if balance >= price:
            con.execute(
                "update keys set balance_micro = balance_micro - ? where id = ?",
                (price, key.id),
            )
            con.execute(
                "insert into ledger (key_id, amount_micro, reason, asset) values (?, ?, 'call', 'CREDIT')",
                (key.id, -price),
            )
            con.commit()
            return Charge(price, "credit")
        con.rollback()
        return None
    finally:
        con.close()


def record_x402(key: Key, kind: str, nonce: str, payer: str) -> Charge:
    price = quote_micro(kind)
    charge_id = f"x402:{nonce}"
    if charge_used(charge_id):
        raise BillingError("That payment has already been used.")
    con = _connect()
    try:
        con.execute("begin immediate")
        if con.execute("select 1 from ledger where charge_id = ?", (charge_id,)).fetchone():
            con.rollback()
            raise BillingError("That payment has already been used.")
        con.execute(
            """
            insert into ledger (key_id, amount_micro, reason, asset, charge_id)
            values (?, ?, 'x402', 'USDC', ?)
            """,
            (key.id, -price, charge_id),
        )
        con.commit()
    except sqlite3.IntegrityError as exc:
        raise BillingError("That payment has already been used.") from exc
    finally:
        con.close()
    _ = payer
    return Charge(price, "x402")


def add_credit(key_id: str, amount_micro: int, asset: str, charge_id: str) -> int:
    if amount_micro <= 0:
        raise BillingError("The payment amount is empty.")
    if charge_used(charge_id):
        raise BillingError("That transfer has already been used.")
    con = _connect()
    try:
        con.execute("begin immediate")
        if con.execute("select 1 from ledger where charge_id = ?", (charge_id,)).fetchone():
            con.rollback()
            raise BillingError("That transfer has already been used.")
        row = con.execute("select 1 from keys where id = ?", (key_id,)).fetchone()
        if row is None:
            con.rollback()
            raise BillingError("Unknown key.")
        con.execute(
            "update keys set balance_micro = balance_micro + ? where id = ?",
            (amount_micro, key_id),
        )
        con.execute(
            """
            insert into ledger (key_id, amount_micro, reason, asset, charge_id)
            values (?, ?, 'topup', ?, ?)
            """,
            (key_id, amount_micro, asset, charge_id),
        )
        balance = con.execute("select balance_micro from keys where id = ?", (key_id,)).fetchone()
        con.commit()
        return int(balance[0])
    except sqlite3.IntegrityError as exc:
        raise BillingError("That transfer has already been used.") from exc
    finally:
        con.close()


def credit_usdc(key: Key, tx_hash: str, receipt: dict, our_address: str) -> int:
    charge_id = tx_hash.strip().lower()
    amount = usdc_amount(receipt, our_address, 1)
    if amount is None:
        raise BillingError("That hash is not a USDC payment to this address.")
    return add_credit(key.id, amount, "USDC", charge_id)


def credit_events(key: Key, events: list[dict], ton_usd: float | None) -> int:
    """Credit TON or official USDT whose comment is this key id."""
    hits = match_events(events, {key.id}, ton_min=1, usdt_min=1)
    if not hits:
        raise BillingError("No TON or USDT transfer with this key id was found.")
    last = BillingError("No new transfer was found.")
    for _comment, event_id, asset in hits:
        if charge_used(event_id):
            last = BillingError("That transfer has already been used.")
            continue
        try:
            amount = _event_micro(events, event_id, asset, ton_usd)
        except BillingError as exc:
            last = exc
            continue
        if amount < 10_000:
            last = BillingError("That transfer is below the minimum top-up.")
            continue
        return add_credit(key.id, amount, asset, event_id)
    raise last


def grant_demo_credit(key: Key, amount_micro: int) -> int:
    """Local demo balance. Refuses to run unless the process is in demo mode."""
    from citebot.x402pay import mode

    if mode() != "demo":
        raise BillingError("Demo credit is only available when X402_MODE=demo.")
    charge_id = f"demo-grant:{key.id}:{secrets.token_hex(8)}"
    return add_credit(key.id, amount_micro, "DEMO", charge_id)


def _event_micro(events: list[dict], event_id: str, asset: str, ton_usd: float | None) -> int:
    usdt = raw_address(USDT_MASTER)
    for event in events:
        if str(event.get("event_id") or "") != event_id:
            continue
        for action in event.get("actions") or []:
            if asset == "TON" and action.get("type") == "TonTransfer":
                if ton_usd is None or ton_usd <= 0:
                    raise BillingError("The TON price is not set, so that transfer was not credited.")
                nanotons = int((action.get("TonTransfer") or {}).get("amount") or 0)
                return int(nanotons / 1_000_000_000 * ton_usd * 1_000_000)
            if asset == "USDT" and action.get("type") == "JettonTransfer":
                body = action.get("JettonTransfer") or {}
                jetton = body.get("jetton") or {}
                if raw_address(str(jetton.get("address") or "")) != usdt:
                    continue
                return int(body.get("amount") or 0)
    raise BillingError("The transfer amount could not be read.")


def costly_calls_today(prefix: str, routes: tuple[str, ...]) -> tuple[int, int]:
    """(this key's, all self-serve keys') answered calls today on routes that can cost a model call."""
    ensure_schema()
    marks = ",".join("?" for _ in routes)
    con = _connect()
    try:
        row = con.execute(
            "select coalesce(sum(r.key_prefix = ?), 0), count(*) from requests r "
            "join keys k on k.key_prefix = r.key_prefix where k.name like 'self:%' and r.status = 200 "
            f"and r.route in ({marks}) and date(r.created_at) = date('now')",
            (prefix, *routes),
        ).fetchone()
    finally:
        con.close()
    return int(row[0]), int(row[1])


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(billing_path())


def balance_usd(micro: int) -> str:
    return format_usd(micro)
