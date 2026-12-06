"""Copy one article out of the full EU corpus. Read-only."""

from __future__ import annotations

import os
import re
import sqlite3

DEFAULT_DB = r"path\to\local\source"
_CELEX = re.compile(r"^[0-9]{5}[A-Z][0-9]{4}[A-Z0-9]*$")


def connect(path: str | None = None) -> sqlite3.Connection:
    db = path or os.environ.get("EU_DB", DEFAULT_DB)
    uri = "file:" + db.replace("\\", "/") + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def normalize_celex(token: str) -> str | None:
    raw = token.strip().upper().replace(" ", "")
    if _CELEX.match(raw):
        return raw
    return None


def root(con: sqlite3.Connection, celex: str) -> tuple[str, str, bool] | None:
    for oid, consolidated in ((f"eu.consol.{celex}", True), (f"eu.act.{celex}", False)):
        row = con.execute("select heading from provisions where oid = ?", (oid,)).fetchone()
        if row:
            return oid, clean(row[0]), consolidated
    return None


def articles(con: sqlite3.Connection, celex: str) -> list[tuple[str, str, str, str]]:
    found = root(con, celex)
    if found is None:
        return []
    root_oid, _title, _consolidated = found
    rows = con.execute(
        """
        select p.oid, p.heading, t.text_content, t.version_date
        from provisions p
        join provision_texts t on t.provision_id = p.id
        where p.oid >= ? and p.oid < ?
          and p.depth_name = 'article'
          and t.language = 'EN'
          and t.text_content is not null
        """,
        (root_oid + ".", root_oid + "/"),
    ).fetchall()
    out = []
    for oid, heading, text, version_date in rows:
        number = _article_number(oid)
        if number is None:
            continue
        out.append((number, clean(heading or ""), clean(text), version_date or ""))
    return out


def one(con: sqlite3.Connection, celex: str, article: str, paragraph: str | None = None) -> tuple[str, str, str, str, bool] | None:
    found = root(con, celex)
    if found is None:
        return None
    root_oid, title, consolidated = found
    number = article.lower().lstrip("0") or "0"
    if paragraph:
        suffix = f".art.{number}.para.{paragraph}"
        depth = "paragraph"
    else:
        suffix = f".art.{number}"
        depth = "article"
    row = con.execute(
        """
        select p.heading, t.text_content, t.version_date
        from provisions p
        join provision_texts t on t.provision_id = p.id
        where p.oid >= ? and p.oid < ?
          and p.depth_name = ?
          and substr(p.oid, -?) = ?
          and t.language = 'EN'
        limit 1
        """,
        (root_oid + ".", root_oid + "/", depth, len(suffix), suffix),
    ).fetchone()
    if row is None:
        return None
    heading, text, version_date = row
    return title, clean(heading or ""), clean(text), version_date or "", consolidated


def _article_number(oid: str) -> str | None:
    marker = ".art."
    index = oid.rfind(marker)
    if index < 0:
        return None
    rest = oid[index + len(marker):]
    if ".para." in rest or not re.fullmatch(r"\d+[a-z]?", rest):
        return None
    return rest


def clean(value: str) -> str:
    return " ".join(value.replace("\xa0", " ").split())
