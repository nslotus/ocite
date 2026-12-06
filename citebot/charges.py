"""One charge id can pay for one thing.

Telegram orders and API credit ledger share this check, so a Base
transaction or a TON event cannot release a chat reply and also top up a key.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1] / "data"


def orders_path() -> Path:
    return Path(os.environ.get("ORDERS_DB", _ROOT / "orders.db"))


def billing_path() -> Path:
    return Path(os.environ.get("BILLING_DB", _ROOT / "billing.db"))


def charge_used(charge_id: str) -> bool:
    if not charge_id:
        return True
    return _orders_has(charge_id) or _ledger_has(charge_id)


def ledger_has(charge_id: str) -> bool:
    return bool(charge_id) and _ledger_has(charge_id)


def _orders_has(charge_id: str) -> bool:
    path = orders_path()
    if not path.is_file():
        return False
    con = sqlite3.connect(path)
    try:
        tables = {row[0] for row in con.execute("select name from sqlite_master where type = 'table'")}
        if "orders" not in tables:
            return False
        row = con.execute("select 1 from orders where charge_id = ?", (charge_id,)).fetchone()
        return row is not None
    finally:
        con.close()


def _ledger_has(charge_id: str) -> bool:
    path = billing_path()
    if not path.is_file():
        return False
    con = sqlite3.connect(path)
    try:
        tables = {row[0] for row in con.execute("select name from sqlite_master where type = 'table'")}
        if "ledger" not in tables:
            return False
        row = con.execute("select 1 from ledger where charge_id = ?", (charge_id,)).fetchone()
        return row is not None
    finally:
        con.close()
