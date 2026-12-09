"""What the bot is used for: daily counts, questions it could not answer, support messages.

Kept in the orders database. Counts and missed questions carry no chat id, so they cannot be tied
to a person; a missed question is dropped after MISS_DAYS. A support message keeps the chat id,
because it has to be answered. Counting must never stop the bot replying, so a database error here
is swallowed.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager

from citebot.charges import orders_path

MISS_DAYS = 90
SUPPORT_PER_DAY = 5
_TABLES = (
    "create table if not exists events (day text, name text, n integer not null, primary key (day, name))",
    "create table if not exists misses (created_at text default current_timestamp, kind text, question text)",
    "create table if not exists support (id integer primary key, chat_id integer not null, message text not null, "
    "created_at text default current_timestamp)",
)


def owner_id() -> int | None:
    """OWNER_CHAT_ID: the operator's private chat, for /stats and forwarded support messages."""
    raw = os.environ.get("OWNER_CHAT_ID", "").strip()
    return int(raw) if raw.isdigit() else None


@contextmanager
def _db():
    con = sqlite3.connect(orders_path())
    try:
        for table in _TABLES:
            con.execute(table)
        con.execute("delete from misses where created_at < datetime('now', ?)", (f"-{MISS_DAYS} days",))
        yield con
        con.commit()
    finally:
        con.close()


def count(name: str) -> None:
    try:
        with _db() as con:
            con.execute("insert into events values (date('now'), ?, 1) "
                        "on conflict (day, name) do update set n = n + 1", (name,))
    except (sqlite3.Error, OSError):
        pass


def miss(kind: str, question: str) -> None:
    """A question that got no article: 'nothing', 'unavailable' (search down), 'citation',
    'country XX'."""
    try:
        with _db() as con:
            con.execute("insert into misses (kind, question) values (?, ?)", (kind, " ".join(question.split())[:300]))
    except (sqlite3.Error, OSError):
        pass


def save_support(chat_id: int, message: str) -> bool:
    """False when it could not be kept, or this chat has already sent SUPPORT_PER_DAY today."""
    try:
        with _db() as con:
            sent = con.execute("select count(*) from support where chat_id = ? and date(created_at) = date('now')",
                               (chat_id,)).fetchone()[0]
            if sent >= SUPPORT_PER_DAY:
                return False
            con.execute("insert into support (chat_id, message) values (?, ?)", (chat_id, message[:1000]))
        return True
    except (sqlite3.Error, OSError):
        return False


def _orders(con: sqlite3.Connection, since: str) -> list[str]:
    if not con.execute("select 1 from sqlite_master where type = 'table' and name = 'orders'").fetchone():
        return ["Orders: none yet"]
    columns = {row[1] for row in con.execute("pragma table_info(orders)")}
    if not {"asset", "amount", "refunded_at"} <= columns:
        return ["Orders: none yet"]
    skip = owner_id() or 0
    out = []
    for label, window in (("last period", since), ("all time", "-100 years")):
        paid, stars, refunded, free, buyers = con.execute(
            "select coalesce(sum(asset = 'XTR' and refunded_at is null), 0), "
            "coalesce(sum(case when asset = 'XTR' and refunded_at is null then amount end), 0), "
            "coalesce(sum(refunded_at is not null), 0), coalesce(sum(asset = 'FREE'), 0), "
            "count(distinct case when asset = 'XTR' and refunded_at is null then chat_id end) "
            "from orders where chat_id != ? and created_at >= datetime('now', ?)", (skip, window)).fetchone()
        out.append(f"Sales, {label}: {paid} paid ({stars} Stars, {buyers} buyers), {refunded} refunded, "
                   f"{free} free articles")
    return out


def report(days: int = 30) -> str:
    since = f"-{days} days"
    with _db() as con:
        events = con.execute("select name, sum(n) from events where day >= date('now', ?) group by name order by name",
                             (since,)).fetchall()
        kinds = con.execute("select kind, count(*) from misses where created_at >= datetime('now', ?) "
                            "group by kind order by 2 desc", (since,)).fetchall()
        latest = con.execute("select kind, question from misses order by rowid desc limit 10").fetchall()
        support = con.execute("select created_at, chat_id, message from support order by id desc limit 5").fetchall()
        lines = [f"Ocite, last {days} days" + ("" if owner_id() is None else " (your own orders left out)"),
                 *_orders(con, since)]
    lines.append("Use (counts include your own): " + (", ".join(f"{name} {n}" for name, n in events) or "none yet"))
    lines.append("Not answered: " + (", ".join(f"{kind} {n}" for kind, n in kinds) or "none"))
    lines += [f"  [{kind}] {question[:120]}" for kind, question in latest]
    if support:
        lines.append("Latest support messages:")
        lines += [f"  {when} chat {chat}: {message[:200]}" for when, chat, message in support]
    return "\n".join(lines)
