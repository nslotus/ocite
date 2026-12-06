"""Concepts: topics that articles of any number of jurisdictions can join.

concepts.json lists the topics; concept_members.json lists the articles filed under
each (reviewed in git, the source the bot reads). ``write_tables`` copies both into a
pack so a shipped pack carries the same rows.

Two members of one concept are on the same topic. That is all a concept says: never
that two laws are equivalent, that one is stricter, or that one satisfies the other.

A member from a jurisdiction whose licence has commercial_ok = 0 (Turkey for now), or
from a jurisdiction with no registry file, may be stored but is never shown or offered.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path

from citebot import jurisdictions

CONCEPTS_PATH = Path(__file__).resolve().parent / "concepts.json"
MEMBERS_PATH = Path(__file__).resolve().parent / "concept_members.json"
ROLES = ("defines", "requires", "exempts", "sanctions", "supervises")
STATUSES = ("verified", "unverified")
METHODS = ("human", "jev", "migrated")
REVIEWER = "blockchain-lugano"
# How a jurisdiction is named on a button, where its code is not what people say.
_DISPLAY = {"GB": "UK"}
_EU_LETTER = {"regulation": "R", "directive": "L", "decision": "D"}

SCHEMA = """
create table concepts (
    concept_id text primary key,
    label text not null,
    parent text not null,
    definition text not null,
    example_questions text not null
);
create table concept_members (
    concept_id text not null references concepts(concept_id),
    work_uri text not null,
    eid text not null,
    role text not null,
    confidence real not null,
    status text not null,
    method text not null,
    verified_by text not null,
    verified_on text not null,
    note text not null,
    primary key (concept_id, work_uri, eid)
);
"""


@dataclass(frozen=True)
class Concept:
    id: str
    label: str
    parent: str
    definition: str
    example_questions: tuple[str, ...]


@dataclass(frozen=True)
class Member:
    concept_id: str
    work_uri: str
    eid: str  # empty: the whole act
    role: str
    confidence: float
    status: str
    method: str
    verified_by: str
    verified_on: str
    note: str
    # The id the pack's works table gives this work, when the reader had a pack; not stored.
    native: str = field(default="", compare=False)

    @property
    def key(self) -> str:
        return f"{self.concept_id}|{self.work_uri}|{self.eid}"

    @property
    def jurisdiction(self) -> str:
        parts = self.work_uri.split("/")
        return parts[2].upper() if len(parts) > 2 else ""

    @property
    def native_id(self) -> str:
        return self.native or native_id(self.work_uri)

    @property
    def article(self) -> str:
        """The article number as the pack's articles view has it (art_17 -> 17); for another
        unit, such as a section (sec_47), the eId itself."""
        return self.eid[4:] if self.eid.startswith("art_") else self.eid


@dataclass(frozen=True)
class Link:
    """One member of the same concept in another jurisdiction."""

    concept: Concept
    source: Member
    target: Member
    note: str = ""

    @property
    def status(self) -> str:
        # A match is verified only when both of its members are.
        return "verified" if self.source.status == self.target.status == "verified" else "unverified"


# --- Loading and saving ------------------------------------------------------------------


def members_path() -> Path:
    return Path(os.environ.get("CONCEPT_MEMBERS") or MEMBERS_PATH)


def load_concepts(path: Path | None = None) -> dict[str, Concept]:
    raw = json.loads((path or CONCEPTS_PATH).read_text(encoding="utf-8"))
    found: dict[str, Concept] = {}
    for row in raw["concepts"]:
        ident = row["id"]
        if ident in found:
            raise ValueError(f"Concept {ident} is listed twice.")
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", ident):
            raise ValueError(f"Concept id {ident} must be lower-case words joined by hyphens.")
        definition = str(row.get("definition") or "").strip()
        if not definition.endswith(".") or definition.count(". ") or not definition:
            raise ValueError(f"Concept {ident} needs a one-sentence definition.")
        found[ident] = Concept(
            id=ident, label=row["label"].strip(), parent=str(row.get("parent") or ""), definition=definition,
            example_questions=tuple(row.get("example_questions") or ()),
        )
    for concept in found.values():
        if concept.parent and concept.parent not in found:
            raise ValueError(f"Concept {concept.id} has unknown parent {concept.parent}.")
    return found


def _raw_members(path: Path | None = None) -> dict:
    target = path or members_path()
    if not target.exists():
        return {"members": [], "rejected": []}
    return json.loads(target.read_text(encoding="utf-8"))


def load_members(path: Path | None = None) -> list[Member]:
    concepts = load_concepts()
    members: list[Member] = []
    seen: set[str] = set()
    for row in _raw_members(path)["members"]:
        member = Member(
            concept_id=row["concept_id"], work_uri=row["work_uri"], eid=str(row.get("eid") or ""),
            role=row["role"], confidence=float(row["confidence"]), status=row["status"], method=row["method"],
            verified_by=str(row.get("verified_by") or ""), verified_on=str(row.get("verified_on") or ""),
            note=str(row.get("note") or "").strip(),
        )
        _check(member, concepts)
        if member.key in seen:
            raise ValueError(f"Concept member {member.key} is listed twice.")
        seen.add(member.key)
        members.append(member)
    return members


def load_rejected(path: Path | None = None) -> list[dict]:
    return list(_raw_members(path).get("rejected") or [])


def _check(member: Member, concepts: dict[str, Concept]) -> None:
    if member.concept_id not in concepts:
        raise ValueError(f"{member.key}: unknown concept.")
    if not member.work_uri.startswith("/akn/"):
        raise ValueError(f"{member.key}: work_uri must be an AKN work URI.")
    if member.role not in ROLES:
        raise ValueError(f"{member.key}: role must be one of {ROLES}.")
    if member.status not in STATUSES:
        raise ValueError(f"{member.key}: status must be verified or unverified.")
    if member.method not in METHODS:
        raise ValueError(f"{member.key}: method must be one of {METHODS}.")
    if not 0.0 <= member.confidence <= 1.0:
        raise ValueError(f"{member.key}: confidence must be between 0 and 1.")
    if member.status == "verified" and not member.verified_by:
        raise ValueError(f"{member.key}: a verified member needs verified_by.")
    if not member.note:
        raise ValueError(f"{member.key}: a member needs a note.")


def save(members: list[Member], rejected: list[dict], path: Path | None = None) -> None:
    target = path or members_path()
    raw = _raw_members(target) if target.exists() else {}
    out = {
        "note": raw.get("note", ""),
        "members": [{k: v for k, v in asdict(member).items() if k != "native"} for member in members],
        "rejected": rejected,
    }
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_tables(con: sqlite3.Connection, path: Path | None = None) -> int:
    """Copy concepts.json and concept_members.json (or `path`) into a pack. Returns the member count."""
    con.execute("drop table if exists concept_members")
    con.execute("drop table if exists concepts")
    con.executescript(SCHEMA)
    for concept in load_concepts().values():
        con.execute(
            "insert into concepts (concept_id, label, parent, definition, example_questions) values (?, ?, ?, ?, ?)",
            (concept.id, concept.label, concept.parent, concept.definition,
             json.dumps(list(concept.example_questions), ensure_ascii=False)),
        )
    members = load_members(path or MEMBERS_PATH)
    for member in members:
        con.execute(
            "insert into concept_members (concept_id, work_uri, eid, role, confidence, status, method, verified_by, "
            "verified_on, note) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (member.concept_id, member.work_uri, member.eid, member.role, member.confidence, member.status,
             member.method, member.verified_by, member.verified_on, member.note),
        )
    return len(members)


# --- Who may be shown ----------------------------------------------------------------------


def native_id(work_uri: str) -> str:
    """The id people cite a work by: CELEX for EU acts, else the last part of the URI.
    /akn/eu/act/regulation/2016/679 -> 32016R0679; /akn/ch/act/2020-09-25/235.1 -> 235.1."""
    parts = [part for part in work_uri.split("/") if part]
    if len(parts) >= 6 and parts[1] == "eu" and parts[3] in _EU_LETTER:
        return f"3{parts[4]}{_EU_LETTER[parts[3]]}{int(parts[5]):04d}"
    return parts[-1] if parts else ""


def shown(code: str) -> bool:
    """A jurisdiction's members may be shown: it has a registry file and its licence is sold."""
    from citebot.ingest.registry import load_licences

    found = jurisdictions.get(code)
    if found is None:
        return False
    licence = load_licences().get(found.licence)
    return bool(licence and int(licence.get("commercial_ok") or 0) == 1)


def display_code(code: str) -> str:
    return _DISPLAY.get(code.upper(), code.upper())


def _unsold_works(con: sqlite3.Connection | None) -> set[str]:
    """Works a v2 pack holds under a licence that is not sold. Empty for a v1 pack."""
    if con is None:
        return set()
    tables = {row[0] for row in con.execute("select name from sqlite_master where type = 'table'")}
    if not {"expressions", "licences"} <= tables:
        return set()
    return {
        row[0] for row in con.execute(
            "select distinct e.work_uri from expressions e join licences l on l.id = e.licence_id "
            "where l.commercial_ok = 0"
        )
    }


def _article_eid(article: str) -> str:
    return "art_" + re.sub(r"[^0-9a-z_]", "", str(article).lower())


def links(con: sqlite3.Connection | None, jurisdiction: str, instrument_id: str, article: str,
          members: list[Member] | None = None) -> list[Link]:
    """Members of the same concepts in other jurisdictions, verified first.

    The article's own members are used when it has any; otherwise those filed for its whole
    act (eid empty). Nothing from an unsold or unknown jurisdiction is returned, either way."""
    code = jurisdiction.upper()
    if not shown(code):
        return []
    concepts = load_concepts()
    unsold = _unsold_works(con)
    held = {uri: native for (_code, native), uri in _work_uris(con).items()} if con is not None else {}
    pool = [
        replace(member, native=held.get(member.work_uri, ""))
        for member in (members if members is not None else load_members())
        if shown(member.jurisdiction) and member.work_uri not in unsold
    ]
    mine = [member for member in pool if member.jurisdiction == code and member.native_id == instrument_id]
    wanted = _article_eid(article)
    source = [member for member in mine if member.eid and member.eid == wanted] or [m for m in mine if not m.eid]
    found: list[Link] = []
    for member in source:
        for other in pool:
            if other.concept_id == member.concept_id and other.jurisdiction != code:
                found.append(Link(concepts[member.concept_id], member, other, _note(member, other, pool)))
    found.sort(key=lambda link: (link.status != "verified", link.target.jurisdiction, link.target.native_id,
                                 _sortable(link.target.article)))
    return found


def _note(source: Member, target: Member, pool: list[Member]) -> str:
    """The note that belongs to this pair. Where one side is filed next to several members of
    the other jurisdiction, its own note covers them all, so the side with one partner speaks."""
    def partners(member: Member, other_code: str) -> int:
        return sum(1 for m in pool if m.concept_id == member.concept_id and m.jurisdiction == other_code)

    if partners(target, source.jurisdiction) > 1 and partners(source, target.jurisdiction) == 1:
        return source.note
    return target.note


def elsewhere(jurisdiction: str, instrument_id: str, article: str,
              con: sqlite3.Connection | None = None) -> list[str]:
    """Display codes of the other jurisdictions on the same topic, those with a verified match first."""
    order: list[str] = []
    verified: set[str] = set()
    for link in links(con, jurisdiction, instrument_id, article):
        code = link.target.jurisdiction
        if code not in order:
            order.append(code)
        if link.status == "verified":
            verified.add(code)
    order.sort(key=lambda code: code not in verified)
    return [display_code(code) for code in order]


def _sortable(article: str) -> tuple[int, str]:
    found = re.match(r"^(\d+)(.*)$", article or "")
    return (int(found.group(1)), found.group(2)) if found else (10**9, article or "")


# --- Suggest and review --------------------------------------------------------------------


def concept_question(concept: Concept) -> str:
    """The plain question Jev reads each candidate against."""
    examples = " ".join(concept.example_questions)
    return f"{concept.label}: {concept.definition} For example: {examples}".strip()


def suggest(concept_id: str, con: sqlite3.Connection, jurisdiction: str | None = None,
            path: Path | None = None) -> tuple[list[Member], str]:
    """Held articles BM25 finds and Jev reads as dealing with the concept, saved as unverified
    (method jev, confidence Jev's score). Existing and rejected members are not proposed again.
    Without Jev nothing is saved."""
    from citebot import jev
    from citebot.match import _rows
    from citebot.relevance import answering, keyword_candidates, max_candidates

    concepts = load_concepts()
    concept = concepts.get(concept_id)
    if concept is None:
        return [], f"Unknown concept {concept_id}. Concepts are listed in citebot/concepts.json."
    members = load_members(path)
    rejected = load_rejected(path)
    taken = {member.key for member in members} | {str(row.get("key")) for row in rejected}
    works = _work_uris(con)
    code = jurisdiction.upper() if jurisdiction else None
    if code == "UK":
        code = "GB"
    rows = []
    for row in _rows(con):
        if code and row[0] != code:
            continue
        uri = works.get((row[0], row[1]))
        if uri is None or f"{concept_id}|{uri}|{_article_eid(row[3])}" in taken:
            continue
        rows.append(row)
    if not rows:
        where = f" for {display_code(code)}" if code else ""
        return [], f"No held article{where} to suggest from (none in the pack, or all already proposed)."
    if not jev.enabled():
        return [], "Jev is not configured (TYPESAFE_API_KEY), so nothing was suggested."
    question = concept_question(concept)
    candidates = keyword_candidates(question, rows, max_candidates())
    scored = answering(question, candidates)
    if scored is None:
        return [], "Jev did not answer, so nothing was suggested."
    added = []
    for item, probability in scored:
        added.append(Member(
            concept_id=concept_id, work_uri=works[(item.jurisdiction, item.instrument_id)],
            eid=_article_eid(item.article), role="requires", confidence=round(float(probability), 3),
            status="unverified", method="jev", verified_by="", verified_on="",
            note=f"Proposed by BM25 and Jev from the article's text on {date.today().isoformat()}. "
                 "Not reviewed; the role is a default.",
        ))
    if added:
        save(members + added, rejected, path)
    return added, f"{len(added)} unverified member(s) saved for {concept_id}."


def _work_uris(con: sqlite3.Connection) -> dict[tuple[str, str], str]:
    tables = {row[0] for row in con.execute("select name from sqlite_master where type = 'table'")}
    if "works" not in tables:
        return {}
    return {(j.upper(), n): u for u, j, n in con.execute("select work_uri, jurisdiction, native_id from works")}


def unverified(path: Path | None = None) -> list[Member]:
    return sorted((m for m in load_members(path) if m.status == "unverified"),
                  key=lambda m: (m.concept_id, m.work_uri, _sortable(m.article)))


def accept(keys: list[str], path: Path | None = None, today: date | None = None) -> list[Member]:
    """Mark these members verified by the reviewer, today."""
    stamp = (today or date.today()).isoformat()
    members = load_members(path)
    done = []
    for index, member in enumerate(members):
        if member.key in keys and member.status == "unverified":
            members[index] = replace(member, status="verified", verified_by=REVIEWER, verified_on=stamp)
            done.append(members[index])
    save(members, load_rejected(path), path)
    return done


def reject(keys: list[str], path: Path | None = None, today: date | None = None) -> list[Member]:
    """Remove these unverified members and remember them so suggest does not propose them again."""
    stamp = (today or date.today()).isoformat()
    members = load_members(path)
    gone = [member for member in members if member.key in keys and member.status == "unverified"]
    kept = [member for member in members if member not in gone]
    rejected = load_rejected(path) + [{"key": member.key, "rejected_by": REVIEWER, "rejected_on": stamp}
                                      for member in gone]
    save(kept, rejected, path)
    return gone
