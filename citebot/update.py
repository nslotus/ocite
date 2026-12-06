"""Update: fetch, rebuild pack.next.db, check it strictly, report the diff, swap on success.

    python -m citebot update [--jur ch] [--no-swap]
    python -m citebot rollback

1. Each converter whose licence is sold and checked fetches its source (the Fetcher sends
   conditional requests, so an unchanged file is not downloaded again). --jur limits which
   converters fetch; the rebuild always uses everything in data/akn.
2. pack.next.db is built (unsold text left out) and checked with --strict.
3. data/reports/diff-<date>.md lists, per instrument, new / removed / changed provisions
   with a short text diff, other versions held, and versions that apply from a later date.
   Concept members whose provision text changed or went away are listed; once the swap
   happens they go back to unverified in concept_members.json.
4. Only when strict passes, and something changed (or pack.db has not passed strict
   itself), pack.db is copied to pack.<date>.db, pack.next.db becomes pack.db, and only
   the last three dated packs are kept. rollback puts the newest dated pack back.
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from citebot import concepts, jurisdictions, strict

KEEP = 3
_DATED = re.compile(r"^pack\.(\d{4}-\d{2}-\d{2})(?:-(\d+))?\.db$")
ROLLED_BACK = "pack.rolledback.db"


@dataclass
class Change:
    work_uri: str
    label: str
    new: list[tuple[str, str]] = field(default_factory=list)  # (eid, text)
    removed: list[tuple[str, str]] = field(default_factory=list)
    changed: list[tuple[str, str, str]] = field(default_factory=list)  # (eid, old, new)
    versions: list[str] = field(default_factory=list)
    # Provisions whose text differs only in presentation (see presentation_only): counted, not listed.
    cosmetic: int = 0

    @property
    def wording(self) -> bool:
        return bool(self.new or self.removed or self.changed or self.versions)

    @property
    def empty(self) -> bool:
        return not (self.wording or self.cosmetic)


@dataclass
class Diff:
    changes: list[Change]
    members: list[concepts.Member]  # whose provision text changed or went away
    note: str = ""

    @property
    def empty(self) -> bool:
        return all(change.empty for change in self.changes) and not self.members

    @property
    def wording(self) -> bool:
        return any(change.wording for change in self.changes) or bool(self.members)


@dataclass
class Result:
    report: Path
    passed: bool
    swapped: bool
    diff: Diff
    problems: list[str]
    messages: list[str]


# --- Reading a pack ------------------------------------------------------------------------


def _current(path: Path) -> tuple[dict[tuple[str, str], tuple[str, str]], dict[str, str], dict[str, list[str]]]:
    """Provisions of each work's current expression, keyed by (work_uri, eid) -> (hash, text);
    a label per work; and every expression held per work as 'language@date (kind)'."""
    if not Path(path).is_file():
        return {}, {}, {}
    con = sqlite3.connect("file:" + str(path).replace("\\", "/") + "?mode=ro", uri=True)
    try:
        tables = {row[0] for row in con.execute("select name from sqlite_master where type = 'table'")}
        if not {"works", "expressions", "provisions"} <= tables:
            return {}, {}, {}
        labels = {
            uri: f"{code.upper()} {short or native} ({native})"
            for uri, code, short, native in con.execute("select work_uri, jurisdiction, short_name, native_id from works")
        }
        rows = con.execute(
            """
            select e.work_uri, p.eid, p.text_hash, p.text from provisions p
            join expressions e on e.expr_uri = p.expr_uri
            where e.authoritative = 1
              and e.version_date = (select max(e2.version_date) from expressions e2
                                    where e2.work_uri = e.work_uri and e2.authoritative = 1)
              and e.rank = (select min(e3.rank) from expressions e3
                            where e3.work_uri = e.work_uri and e3.authoritative = 1
                              and e3.version_date = e.version_date)
            """
        ).fetchall()
        held: dict[str, list[str]] = {}
        for uri, language, version, consolidated, authoritative in con.execute(
            "select work_uri, language, version_date, consolidated, authoritative from expressions "
            "order by work_uri, version_date, language"
        ):
            kind = "consolidated" if consolidated else "original"
            if not authoritative:
                kind += ", translation"
            held.setdefault(uri, []).append(f"{language}@{version} ({kind})")
    finally:
        con.close()
    return {(uri, eid): (digest, text) for uri, eid, digest, text in rows}, labels, held


def diff_packs(old: Path, new: Path, members: list[concepts.Member] | None = None) -> Diff:
    before, old_labels, old_held = _current(old)
    after, labels, held = _current(new)
    labels = {**old_labels, **labels}
    note = "" if before or not Path(old).is_file() else "The previous pack has no v2 tables; nothing to compare."
    works = sorted({uri for uri, _eid in before} | {uri for uri, _eid in after}, key=lambda uri: labels.get(uri, uri))
    changes = []
    for uri in works:
        change = Change(uri, labels.get(uri, uri))
        old_eids = {eid for (u, eid) in before if u == uri}
        new_eids = {eid for (u, eid) in after if u == uri}
        for eid in sorted(new_eids - old_eids):
            change.new.append((eid, after[(uri, eid)][1]))
        for eid in sorted(old_eids - new_eids):
            change.removed.append((eid, before[(uri, eid)][1]))
        for eid in sorted(old_eids & new_eids):
            if before[(uri, eid)][0] != after[(uri, eid)][0]:
                old_text, new_text = before[(uri, eid)][1], after[(uri, eid)][1]
                if presentation_only(old_text, new_text):
                    change.cosmetic += 1
                else:
                    change.changed.append((eid, old_text, new_text))
        if old_held.get(uri, []) != held.get(uri, []):
            gone = [item for item in old_held.get(uri, []) if item not in held.get(uri, [])]
            added = [item for item in held.get(uri, []) if item not in old_held.get(uri, [])]
            change.versions += [f"now held: {item}" for item in added] + [f"no longer held: {item}" for item in gone]
        if not change.empty:
            changes.append(change)
    touched = []
    if before:
        for member in members if members is not None else concepts.load_members():
            if not member.eid:
                continue
            key = (member.work_uri, member.eid)
            if key not in before:
                continue
            # A presentation-only difference does not send a member back to review.
            if key not in after or (before[key][0] != after[key][0]
                                    and not presentation_only(before[key][1], after[key][1])):
                touched.append(member)
    return Diff(changes, touched, note)


_FOOTNOTE = re.compile(r"\(\s+\*?\d+\s+\)")  # ( *1 ), ( 2 ): a footnote marker in a consolidated text
_GROUPED = re.compile(r"(?<=\d)[   ](?=\d{3}\b)")  # 1 500 000
_QUOTES = re.compile("[‘’‚“”„«»‹›'`\"]")  # ‘ ’ ‚ “ ” „ « » ‹ ›
_BEFORE = re.compile(r"\s+([.,;:)\]])")
_AFTER = re.compile(r"([(\[])\s+")


def presentation(text: str) -> str:
    """The text without what only changes its look: spaces in numbers, quote styles, footnote
    markers, and spaces next to punctuation."""
    text = _QUOTES.sub("", _GROUPED.sub("", _FOOTNOTE.sub(" ", text)))
    return " ".join(_AFTER.sub(r"\1", _BEFORE.sub(r"\1", text)).split())


def presentation_only(old: str, new: str) -> bool:
    return old != new and presentation(old) == presentation(new)


def short_diff(old: str, new: str, limit: int = 400) -> str:
    """The words that changed, as '[-old-] {+new+}', clipped."""
    a, b = old.split(), new.split()
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            words = a[i1:i2]
            out.append(" ".join(words) if len(words) <= 6 else f"{' '.join(words[:3])} … {' '.join(words[-3:])}")
            continue
        if i2 > i1:
            out.append("[-" + " ".join(a[i1:i2]) + "-]")
        if j2 > j1:
            out.append("{+" + " ".join(b[j1:j2]) + "+}")
    text = " ".join(out)
    return text if len(text) <= limit else text[:limit] + " …"


def _clip(text: str, limit: int = 200) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit] + " …"


# --- The report -----------------------------------------------------------------------------


def write_report(path: Path, diff: Diff, today: date, passed: bool, swapped: bool, problems: list[str],
                 future: list[dict], messages: list[str], applied: bool) -> Path:
    lines = [f"# Update {today.isoformat()}", ""]
    lines.append(f"Strict check: {'passed' if passed else 'FAILED'}. "
                 + ("pack.next.db became pack.db." if swapped else "pack.db was not replaced."))
    for problem in problems:
        lines.append(f"- {problem}")
    lines.append("")
    if diff.note:
        lines += [diff.note, ""]
    if diff.empty:
        lines += ["No changes.", ""]
    elif not diff.wording:
        lines += ["No changes in wording.", ""]
    cosmetic = sum(change.cosmetic for change in diff.changes)
    if cosmetic:
        lines += [f"{cosmetic} provision(s) differ only in presentation (spaces in numbers, quote styles, "
                  "footnote markers); not listed.", ""]
    for change in diff.changes:
        lines.append(f"## {change.label}")
        lines.append("")
        for eid, text in change.new:
            lines.append(f"- new {eid}: {_clip(text)}")
        for eid, text in change.removed:
            lines.append(f"- removed {eid}: {_clip(text)}")
        for eid, old, new in change.changed:
            lines.append(f"- changed {eid}: {short_diff(old, new)}")
        for version in change.versions:
            lines.append(f"- version {version}")
        if change.cosmetic:
            lines.append(f"- presentation only, not listed: {change.cosmetic} provision(s)")
        lines.append("")
    if diff.members:
        state = "went back to unverified" if applied else "would go back to unverified (pack not swapped)"
        lines.append(f"## Concept members whose text changed ({state})")
        lines.append("")
        for member in diff.members:
            lines.append(f"- {member.key} (was {member.status})")
        lines.append("")
    lines.append("## Versions that apply from a later date")
    lines.append("")
    if future:
        for item in sorted(future, key=lambda row: (row["date"], row["jurisdiction"], row["native_id"])):
            found = jurisdictions.instrument(item["native_id"], item["jurisdiction"].upper())
            name = f"{found.short_name} ({item['native_id']})" if found else item["native_id"]
            lines.append(f"- {item['jurisdiction'].upper()} {name}: from {item['date']} ({item.get('source', '')})")
    else:
        lines.append("None listed.")
    lines.append("")
    if messages:
        lines += ["## Converter messages", ""] + [f"- {message}" for message in messages] + [""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# --- Members --------------------------------------------------------------------------------


def unverify(touched: list[concepts.Member], today: date, path: Path | None = None) -> int:
    """Put members whose text changed back to unverified, with a line in their note."""
    keys = {member.key for member in touched}
    members = concepts.load_members(path)
    count = 0
    for index, member in enumerate(members):
        if member.key in keys and member.status == "verified":
            members[index] = replace(
                member, status="unverified", verified_by="", verified_on="",
                note=f"{member.note} Text changed in the update of {today.isoformat()}; review again.",
            )
            count += 1
    if count:
        concepts.save(members, concepts.load_rejected(path), path)
    return count


# --- Swap and rollback ----------------------------------------------------------------------


def dated_packs(data: Path) -> list[Path]:
    found = []
    for path in data.glob("pack.*.db"):
        match = _DATED.match(path.name)
        if match:
            found.append((match.group(1), int(match.group(2) or 0), path))
    return [path for _day, _n, path in sorted(found)]


def swap(data: Path, today: date) -> Path | None:
    """pack.db -> pack.<date>.db (never over an earlier copy of the same day), pack.next.db ->
    pack.db, then keep the last KEEP dated packs. Returns the backup, or None if there was no
    pack.db. If pack.db is locked, nothing is replaced and the error is raised."""
    live, nxt = data / "pack.db", data / "pack.next.db"
    backup = None
    made = False
    if live.exists():
        # A dated copy of this very pack already there (e.g. made by hand) is the backup.
        digest = _sha256(live)
        backup = next((path for path in reversed(dated_packs(data)) if _sha256(path) == digest), None)
        if backup is None:
            backup = data / f"pack.{today.isoformat()}.db"
            n = 2
            while backup.exists():
                backup = data / f"pack.{today.isoformat()}-{n}.db"
                n += 1
            shutil.copy2(live, backup)
            made = True
    try:
        os.replace(nxt, live)
    except OSError:
        if made:
            backup.unlink(missing_ok=True)
        raise
    for old in dated_packs(data)[:-KEEP]:
        old.unlink()
    return backup


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def rollback(data: Path) -> tuple[Path, bool]:
    """The newest dated pack becomes pack.db again; the pack it replaces is kept as
    pack.rolledback.db. Returns the pack restored and whether it passed strict."""
    packs = dated_packs(data)
    if not packs:
        raise FileNotFoundError(f"No dated pack (pack.<date>.db) in {data} to roll back to.")
    restored = packs[-1]
    live = data / "pack.db"
    if live.exists():
        os.replace(live, data / ROLLED_BACK)
    os.replace(restored, live)
    return restored, strict.is_strict(live)


# --- The whole update ----------------------------------------------------------------------


def _converters(jurisdiction: str | None, messages: list[str]):
    from citebot.ingest.registry import converters, is_test_licence, load_licences, terms_checked

    licences = load_licences()
    chosen = []
    for name, cls in converters().items():
        converter = cls()
        licence = licences.get(converter.licence_id) or {}
        if jurisdiction and converter.jurisdiction != jurisdiction.lower():
            continue
        if is_test_licence(converter.licence_id, licences):
            continue
        if converter.offline_only:
            messages.append(f"{name}: offline fallback, not run by update.")
            continue
        if int(licence.get("commercial_ok") or 0) != 1 or not terms_checked(licence):
            messages.append(f"{name}: licence {converter.licence_id} is not sold or not checked; not fetched.")
            continue
        chosen.append((name, converter))
    return chosen


def run(jurisdiction: str | None = None, data: Path | None = None, today: date | None = None,
        do_swap: bool = True, fetch: bool = True, members: Path | None = None) -> Result:
    from citebot.ingest.run import RAW_ROOT, UNCHECKED_AKN_ROOT, ingest, load_all, load_edges
    from citebot.pack import DEFAULT_PACK, build_from

    data = data or DEFAULT_PACK.parent
    today = today or date.today()
    akn, raw = data / "akn", (RAW_ROOT if data == DEFAULT_PACK.parent else data / "raw")
    unchecked = UNCHECKED_AKN_ROOT if data == DEFAULT_PACK.parent else data / "akn-unchecked"
    messages: list[str] = []
    future: list[dict] = []
    if fetch:
        for name, converter in _converters(jurisdiction, messages):
            ingest(name, fetch=True, raw_root=raw, akn_root=akn, converter=converter)
            messages += [f"{name}: {line}" for line in converter.messages]
            future += converter.future
    roots = [root for root in (akn, unchecked) if (root / "manifest.jsonl").exists()]
    records = [record for root in roots for record in load_all(root)]
    edges = [edge for root in roots for edge in load_edges(root)]
    nxt, live = data / "pack.next.db", data / "pack.db"
    problems = strict.check_records(records)
    passed = False
    if not problems:
        build_from(records, nxt, edges=edges)
        messages += [f"left out (licence not sold): {uri}" for uri, _licence, _n in build_from.left_out]
        report = strict.check(nxt, today)
        problems = report.problems
        passed = report.passed
        if passed:
            strict.stamp(nxt)
    found = diff_packs(live, nxt, concepts.load_members(members))
    swapped = applied = False
    if passed and do_swap and (not found.empty or not strict.is_strict(live)):
        if found.members:
            unverify(found.members, today, members)
            applied = True
            con = sqlite3.connect(nxt)
            try:
                concepts.write_tables(con, members)
                con.commit()
            finally:
                con.close()
        swap(data, today)
        swapped = True
    path = write_report(data / "reports" / f"diff-{today.isoformat()}.md", found, today, passed, swapped,
                        problems, future, messages, applied)
    return Result(path, passed, swapped, found, problems, messages)

