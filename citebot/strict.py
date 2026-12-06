"""The strict check a pack must pass before the bot, the API or MCP serve it.

``python -m citebot pack --strict`` runs it. A pack that passes gets meta strict = 1;
outside demo mode (ONFILE_DEMO=1) the servers refuse a pack without it.

A pack fails when:
- a required instrument of a sold jurisdiction is missing, or has no provisions;
- an expression it serves was fetched longer ago than its instrument's max_age_days;
- a licence one of its expressions uses has an empty terms_checked_on;
- an eId appears twice within one expression (checked on the records, before the build);
- a provision has empty text (except a top-level article where the registry says empty
  text means repealed, as Fedlex prints repealed Swiss articles);
- meta unpublishable is set.

Required instruments of a jurisdiction whose licence is not sold (Turkey for now) and
link-only instruments are not expected in a pack; they are listed as skipped.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from citebot import jurisdictions

STRICT = "strict"


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems


def check_records(records) -> list[str]:
    """Problems that would stop the build itself: an eId twice in one expression."""
    problems = []
    for _work, expression, provisions in records:
        counts = Counter(provision.eid for provision in provisions)
        for eid, count in sorted(counts.items()):
            if count > 1:
                problems.append(f"{expression.expr_uri}: eId {eid} appears {count} times")
    return problems


def check(path: Path, today: date | None = None) -> Report:
    """Every strict rule against a built pack."""
    report = Report()
    con = sqlite3.connect(path)
    try:
        _required(con, report)
        _ages(con, report, today or date.today())
        _licences(con, report)
        _eids(con, report)
        _empty(con, report)
        meta = dict(con.execute("select key, value from meta"))
        if meta.get("unpublishable") == "1":
            why = meta.get("unsold_licences") or meta.get("unchecked_licences") or ""
            report.problems.append(f"meta unpublishable is set{f' ({why})' if why else ''}")
    finally:
        con.close()
    return report


def stamp(path: Path) -> None:
    """meta strict = 1, with the time it passed."""
    con = sqlite3.connect(path)
    try:
        con.execute("create table if not exists meta (key text primary key, value text not null)")
        con.execute("insert or replace into meta (key, value) values (?, '1')", (STRICT,))
        con.execute(
            "insert or replace into meta (key, value) values ('strict_checked_at', ?)",
            (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),),
        )
        con.commit()
    finally:
        con.close()


def is_strict(path: Path) -> bool:
    if not Path(path).is_file():
        return False
    uri = "file:" + str(path).replace("\\", "/") + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError:
        return False
    try:
        row = con.execute("select value from meta where key = ?", (STRICT,)).fetchone()
    except sqlite3.OperationalError:
        return False  # a v1 pack has no meta table
    finally:
        con.close()
    return bool(row) and row[0] == "1"


def _sold(code: str) -> bool:
    from citebot.ingest.registry import load_licences

    found = jurisdictions.get(code)
    licence = load_licences().get(found.licence) if found else None
    return bool(licence and int(licence.get("commercial_ok") or 0) == 1)


def _required(con: sqlite3.Connection, report: Report) -> None:
    held = {
        (jurisdiction.upper(), native): count
        for jurisdiction, native, count in con.execute(
            "select w.jurisdiction, w.native_id, count(p.id) from works w "
            "left join expressions e on e.work_uri = w.work_uri and e.authoritative = 1 "
            "left join provisions p on p.expr_uri = e.expr_uri group by w.work_uri"
        )
    }
    for item in jurisdictions.all_jurisdictions():
        sold = _sold(item.code)
        for inst in item.instruments:
            if not inst.required:
                continue
            name = f"{item.code} {inst.short_name} ({inst.native_id})"
            if not sold:
                report.skipped.append(f"{name}: required, but {item.code} text is not sold")
                continue
            if inst.link_only:
                report.skipped.append(f"{name}: required, link-only (text not held)")
                continue
            count = held.get((item.code, inst.native_id))
            if count is None:
                report.problems.append(f"required instrument missing: {name}")
            elif count == 0:
                report.problems.append(f"required instrument has 0 provisions: {name}")


def _ages(con: sqlite3.Connection, report: Report, today: date) -> None:
    rows = con.execute(
        "select w.jurisdiction, w.native_id, e.expr_uri, e.fetched_at from expressions e "
        "join works w on w.work_uri = e.work_uri where e.version_date = ("
        "select max(e2.version_date) from expressions e2 where e2.work_uri = e.work_uri and e2.authoritative = 1)"
    ).fetchall()
    for code, native, expr, fetched in rows:
        inst = jurisdictions.instrument(native, code.upper())
        limit = inst.max_age_days if inst else 0
        if not limit:
            continue
        if not fetched:
            report.problems.append(f"{expr}: no fetched_at, so its age is unknown (limit {limit} days)")
            continue
        age = (today - date.fromisoformat(fetched[:10])).days
        if age > limit:
            report.problems.append(f"{expr}: fetched {fetched[:10]}, {age} days ago (limit {limit} days)")


def _licences(con: sqlite3.Connection, report: Report) -> None:
    for licence_id, checked in con.execute(
        "select distinct l.id, l.terms_checked_on from expressions e join licences l on l.id = e.licence_id"
    ):
        if not str(checked or "").strip():
            report.problems.append(f"licence {licence_id}: terms_checked_on is empty")


def _eids(con: sqlite3.Connection, report: Report) -> None:
    for expr, eid, count in con.execute(
        "select expr_uri, eid, count(*) from provisions group by expr_uri, eid having count(*) > 1"
    ):
        report.problems.append(f"{expr}: eId {eid} appears {count} times")


def _empty(con: sqlite3.Connection, report: Report) -> None:
    rows = con.execute(
        "select w.jurisdiction, e.expr_uri, p.eid, p.parent_eid from provisions p "
        "join expressions e on e.expr_uri = p.expr_uri join works w on w.work_uri = e.work_uri "
        "where trim(p.text) = ''"
    ).fetchall()
    repealed = Counter()
    for code, expr, eid, parent in rows:
        found = jurisdictions.get(code)
        if found and found.empty_text_is_repealed and not parent and eid.startswith("art_"):
            repealed[code.upper()] += 1
            continue
        report.problems.append(f"{expr}: provision {eid} has empty text")
    for code, count in sorted(repealed.items()):
        report.skipped.append(f"{code}: {count} empty top-level articles read as repealed (registry rule)")
