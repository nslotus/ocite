"""Watched articles. An alert is due when the text on file differs from the text last seen.

The check runs where the watches live (the bot host), against the pack it serves, so it
works however a new pack got there. It compares the text without presentation (spaces in
numbers, quote styles, footnote markers), as the weekly update report does.
"""

from __future__ import annotations

import hashlib
import sqlite3

from citebot.charges import orders_path
from citebot.lookup import cite
from citebot.match import Named
from citebot.pack import pack_path

_SCHEMA = """
create table if not exists watches (
    id integer primary key,
    chat_id integer,
    key_id text not null default '',
    jurisdiction text not null,
    instrument_id text not null,
    article text not null,
    created_at text default current_timestamp,
    unique (chat_id, key_id, jurisdiction, instrument_id, article)
)
"""
_GONE = "gone"


def ensure_watches() -> None:
    path = orders_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(_SCHEMA)
        cols = {row[1] for row in con.execute("pragma table_info(watches)")}
        for column in ("text_hash", "pack_sig"):
            if column not in cols:
                con.execute(f"alter table watches add column {column} text")
        con.commit()
    finally:
        con.close()


def add_watch(chat_id: int | None, jurisdiction: str, instrument_id: str, article: str, key_id: str = "") -> str:
    ensure_watches()
    item = _held(jurisdiction, instrument_id, article)
    if item is None:
        return "That article is not on file, so it cannot be watched."
    con = sqlite3.connect(orders_path())
    try:
        con.execute(
            """
            insert or ignore into watches
                (chat_id, key_id, jurisdiction, instrument_id, article, text_hash, pack_sig)
            values (?, ?, ?, ?, ?, ?, ?)
            """,
            (chat_id, key_id, jurisdiction, instrument_id, article, _hash(item), _pack_signature()),
        )
        con.commit()
    finally:
        con.close()
    return "🔔 Watching. I'll message you here if the text on file for this article changes. /watching lists your watches."


def list_watches(chat_id: int | None) -> list[tuple]:
    return [row[1:] for row in watch_rows(chat_id)]


def watch_rows(chat_id: int | None) -> list[tuple]:
    ensure_watches()
    con = sqlite3.connect(orders_path())
    try:
        return con.execute(
            "select id, jurisdiction, instrument_id, article from watches where chat_id is ? order by id",
            (chat_id,),
        ).fetchall()
    finally:
        con.close()


def remove_watch(chat_id: int, watch_id: int) -> bool:
    ensure_watches()
    con = sqlite3.connect(orders_path())
    try:
        gone = con.execute("delete from watches where id = ? and chat_id = ?", (watch_id, chat_id)).rowcount
        con.commit()
    finally:
        con.close()
    return gone > 0


def pending_alerts() -> list[dict]:
    """Watches whose article text changed. A watch stays pending until mark_alerted()."""
    ensure_watches()
    signature = _pack_signature()
    if not signature:
        return []
    con = sqlite3.connect(orders_path())
    try:
        rows = con.execute(
            """
            select id, chat_id, jurisdiction, instrument_id, article, text_hash from watches
            where chat_id is not null and jurisdiction != 'TRIP' and pack_sig is not ?
            """,
            (signature,),
        ).fetchall()
    finally:
        con.close()
    alerts = []
    for watch_id, chat_id, jurisdiction, instrument_id, article, seen in rows:
        item = _held(jurisdiction, instrument_id, article)
        now = _hash(item) if item is not None else _GONE
        if seen is None or seen == now:
            # An older watch has no baseline yet: take one, with nothing to report.
            mark_alerted(watch_id, now, signature)
            continue
        alerts.append({
            "id": watch_id, "chat_id": chat_id, "jurisdiction": jurisdiction,
            "instrument_id": instrument_id, "article": article, "item": item,
            "text_hash": now, "pack_sig": signature,
        })
    return alerts


def mark_alerted(watch_id: int, text_hash: str, pack_sig: str) -> None:
    con = sqlite3.connect(orders_path())
    try:
        con.execute("update watches set text_hash = ?, pack_sig = ? where id = ?", (text_hash, pack_sig, watch_id))
        con.commit()
    finally:
        con.close()


def _held(jurisdiction: str, instrument_id: str, article: str) -> Named | None:
    item = cite(f"{instrument_id} {article}")
    return item if item is not None and item.jurisdiction == jurisdiction else None


def _hash(item: Named) -> str:
    # Imported here: the update pipeline is not needed to start the bot.
    from citebot.update import presentation

    return hashlib.sha256(presentation(item.text).encode()).hexdigest()


def _pack_signature() -> str:
    try:
        found = pack_path().stat()
    except OSError:
        return ""
    return f"{found.st_mtime_ns}:{found.st_size}"
