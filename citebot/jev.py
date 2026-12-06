"""A small client for TypeSafe's Jev. Any failure is None, never an exception.

The key is TYPESAFE_API_KEY. Without it nothing is sent.

Cost control (data/jev_cache.db, or JEV_CACHE):
- ask_cached() keeps each answer under (sha256 of the normalised question, the content's hash,
  the Jev model). For one article the content hash is its text_hash, so a second identical
  question about the same article makes no call.
- Every real call is counted per day before it is sent. At JEV_DAILY_CAP (default 2000) ask()
  returns None, exactly like Jev being down: callers fail closed. Only counts and hashes are
  stored, never a question or an answer's text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_URL = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-latest"
# A reply waits on this call; Jev normally answers in well under a second.
TIMEOUT = 4
DEFAULT_DAILY_CAP = 2000


def enabled() -> bool:
    return bool(os.environ.get("TYPESAFE_API_KEY", "").strip())


def daily_cap() -> int:
    try:
        return max(0, int(os.environ.get("JEV_DAILY_CAP", "").strip() or DEFAULT_DAILY_CAP))
    except ValueError:
        return DEFAULT_DAILY_CAP


def ask(state: object, questions: dict, timeout: float = TIMEOUT) -> dict | None:
    """The `answers` object for these questions, or None (no key, down, timed out, or over
    today's cap)."""
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if not key:
        return None
    if not _take_call():
        return None
    body = json.dumps({"model": MODEL, "state": state, "questions": questions}).encode()
    request = urllib.request.Request(
        API_URL,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "OciteBot/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            reply = json.loads(response.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None
    answers = reply.get("answers") if isinstance(reply, dict) else None
    _record_tokens(reply.get("usage") if isinstance(reply, dict) else None, len(body))
    return answers if isinstance(answers, dict) else None


_REAL_ASK = ask


def normalise(question: str) -> str:
    """Lower-case, single spaces, no trailing punctuation: 'Can data go abroad?' == 'can data  go abroad'."""
    return re.sub(r"[\s?!.]+$", "", " ".join(question.casefold().split()))


def content_hash(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def cache_key(question: str, content: str) -> str:
    return f"{content_hash(normalise(question))}:{content}:{MODEL}"


def ask_cached(question: str, content: str, state: object, questions: dict) -> dict | None:
    """ask(), remembered under (question, content, model). `content` is a hash of what Jev
    reads besides the question: an article's text_hash, or the hash of an act or heading list.
    A test that replaces ask() bypasses the cache, so fakes are never stored."""
    if globals()["ask"] is not _REAL_ASK:
        return ask(state, questions)
    key = cache_key(question, content)
    found = _cache_get(key)
    if found is not None:
        _count("hits")
        return found
    answers = ask(state, questions)
    if answers is not None:
        _cache_put(key, answers)
    return answers


def cached_score(key: str) -> float | None:
    """One article's remembered score for a question, or None. Off while ask() is replaced."""
    if globals()["ask"] is not _REAL_ASK:
        return None
    found = _cache_get(key)
    if found is None or "score" not in found:
        return None
    _count("hits")
    return float(found["score"])


def remember_score(key: str, score: float) -> None:
    if globals()["ask"] is _REAL_ASK:
        _cache_put(key, {"score": score})


# --- The cache and the daily counter ------------------------------------------------------


def cache_path() -> Path:
    raw = os.environ.get("JEV_CACHE", "").strip()
    return Path(raw) if raw else Path(__file__).resolve().parents[1] / "data" / "jev_cache.db"


def _connect() -> sqlite3.Connection:
    path = cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # The cron bot and the web app share the file.
    con = sqlite3.connect(path, timeout=5, isolation_level=None)
    con.execute("pragma busy_timeout = 5000")
    con.execute("create table if not exists answers (key text primary key, answers text not null, created text not null)")
    con.execute(
        "create table if not exists usage (day text primary key, calls integer not null default 0, "
        "hits integer not null default 0, capped integer not null default 0)"
    )
    have = {row[1] for row in con.execute("pragma table_info(usage)")}
    for column in ("tokens", "tokens_est"):
        if column not in have:
            con.execute(f"alter table usage add column {column} integer not null default 0")
    return con


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def take_call() -> bool:
    """Count one real Jev call made elsewhere (the travel register's jev_match). False at the cap."""
    return _take_call()


def _take_call() -> bool:
    """Count one real call for today, atomically. False (and counted as capped) at the cap."""
    try:
        con = _connect()
    except sqlite3.Error:
        return False  # No counter, no call: fail closed.
    try:
        con.execute("begin immediate")
        day = _today()
        con.execute("insert or ignore into usage (day) values (?)", (day,))
        (calls,) = con.execute("select calls from usage where day = ?", (day,)).fetchone()
        if calls >= daily_cap():
            con.execute("update usage set capped = capped + 1 where day = ?", (day,))
            con.execute("commit")
            return False
        con.execute("update usage set calls = calls + 1 where day = ?", (day,))
        con.execute("commit")
        return True
    except sqlite3.Error:
        try:
            con.execute("rollback")
        except sqlite3.Error:
            pass
        return False
    finally:
        con.close()


def _count(column: str) -> None:
    try:
        con = _connect()
    except sqlite3.Error:
        return
    try:
        day = _today()
        con.execute("insert or ignore into usage (day) values (?)", (day,))
        con.execute(f"update usage set {column} = {column} + 1 where day = ?", (day,))
    except sqlite3.Error:
        pass
    finally:
        con.close()


def _cache_get(key: str) -> dict | None:
    try:
        con = _connect()
    except sqlite3.Error:
        return None
    try:
        row = con.execute("select answers from answers where key = ?", (key,)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return json.loads(row[0]) if row else None


def _cache_put(key: str, answers: dict) -> None:
    try:
        con = _connect()
    except sqlite3.Error:
        return
    try:
        con.execute(
            "insert or replace into answers (key, answers, created) values (?, ?, ?)",
            (key, json.dumps(answers), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
    except sqlite3.Error:
        pass
    finally:
        con.close()


def usage(days: int = 14) -> list[tuple[str, int, int, int]]:
    """(day, calls, cache hits, refused at the cap), newest first. Counts only."""
    try:
        con = _connect()
    except sqlite3.Error:
        return []
    try:
        return con.execute(
            "select day, calls, hits, capped from usage order by day desc limit ?", (days,)
        ).fetchall()
    finally:
        con.close()


# --- Token counts (what a call costs) -------------------------------------------------------

PRICE_PER_MILLION_INPUT_USD = 0.042  # TypeSafe's public price for Jev; output tokens are free.


def _record_tokens(usage_reply: object, request_bytes: int) -> None:
    """Add this call's input tokens to today's row. The API's own count when it reports one
    (`tokens`), otherwise an estimate of one token per four bytes (`tokens_est`). Counts only."""
    reported = usage_reply.get("input_tokens") if isinstance(usage_reply, dict) else None
    column, amount = ("tokens", int(reported)) if isinstance(reported, int) and reported >= 0 else (
        "tokens_est", max(1, request_bytes // 4))
    try:
        con = _connect()
    except sqlite3.Error:
        return
    try:
        day = _today()
        con.execute("insert or ignore into usage (day) values (?)", (day,))
        con.execute(f"update usage set {column} = {column} + ? where day = ?", (amount, day))
    except sqlite3.Error:
        pass
    finally:
        con.close()


def token_usage(days: int = 14) -> list[tuple[str, int, int, int, float]]:
    """(day, calls, reported tokens, estimated tokens, cost in USD), newest first. The cost is
    every counted token at PRICE_PER_MILLION_INPUT_USD, so it is an estimate, not a bill."""
    try:
        con = _connect()
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "select day, calls, tokens, tokens_est from usage order by day desc limit ?", (days,)
        ).fetchall()
    finally:
        con.close()
    return [(day, calls, tokens, est, round((tokens + est) * PRICE_PER_MILLION_INPUT_USD / 1_000_000, 6))
            for day, calls, tokens, est in rows]
