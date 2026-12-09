"""The small file the bot reads. Built on this PC, copied to the server.

Schema v2: every law is a Work, each language version on a date an Expression,
each article a Provision (see citebot/model.py). The old flat "articles" table is
now a view over those three, with exactly the columns and values it had, so the
bot's queries are unchanged. Older packs where "articles" is a table still work.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.aliases import CH_ARTICLES, EU, SHORT
from citebot.ch_source import enacted, latest_files, parse
from citebot.eu_source import articles as eu_articles
from citebot.eu_source import connect as connect_eu
from citebot.eu_source import root as eu_root
from citebot.model import Expression, Provision, Work, eid, eu_work, expr_uri, sha256, sort_key, work_uri
from citebot.sources import eli_from_celex, eurlex_url, fedlex_links

DEFAULT_PACK = Path(__file__).resolve().parents[1] / "data" / "pack.db"
SCHEMA_VERSION = 2

EU_LANGUAGES = (
    "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "ga", "hr", "hu", "it",
    "lt", "lv", "mt", "nl", "pl", "pt", "ro", "sk", "sl", "sv",
)
CH_LANGUAGES = ("de", "fr", "it")

# Who may reuse what, and the notice that has to travel with the text, live in
# citebot/licences.json (one source for the pack and for the ingest licence check).
LICENCE_COLUMNS = (
    "id", "name", "url", "attribution", "commercial_ok", "raw_resale_ok", "notice", "terms_url", "terms_checked_on",
)


def licence_rows() -> list[dict]:
    from citebot.ingest.registry import load_licences

    return [{column: licence[column] for column in LICENCE_COLUMNS} for licence in load_licences().values()]

SCHEMA = """
create table meta (key text primary key, value text not null);
create table licences (
    id text primary key,
    name text not null,
    url text not null,
    attribution text not null,
    commercial_ok integer not null,
    raw_resale_ok integer not null,
    notice text not null,
    terms_url text not null,
    terms_checked_on text not null
);
create table works (
    work_uri text primary key,
    jurisdiction text not null,
    doc_type text not null,
    native_id text not null,
    short_name text not null,
    title text not null,
    official_languages text not null,
    unique (jurisdiction, native_id)
);
create table expressions (
    expr_uri text primary key,
    work_uri text not null references works(work_uri),
    language text not null,
    authoritative integer not null,
    translation text not null,
    version_date text not null,
    in_force_from text not null,
    in_force_to text not null,
    consolidated integer not null,
    source_url text not null,
    source_format text not null,
    licence_id text not null references licences(id),
    fetched_at text not null,
    content_hash text not null,
    note text not null,
    eli text not null,
    -- Position of the language among the work's official languages (0 first); 99 for a
    -- language that is not official. The articles view shows the lowest-ranked one.
    rank integer not null default 99
);
create table provisions (
    id integer primary key,
    expr_uri text not null references expressions(expr_uri),
    eid text not null,
    num text not null,
    heading text not null,
    text text not null,
    parent_eid text not null,
    sort_key text not null,
    as_of text not null,
    text_hash text not null,
    unique (expr_uri, eid)
);
-- Cross-references from the source corpus (references / transposes / implements), kept
-- for later concept work. Oids are the corpus's; work URI and eId are filled in when the
-- provision is in this pack.
create table provision_edges (
    id integer primary key,
    source_oid text not null,
    source_work_uri text not null,
    source_eid text not null,
    target_oid text not null,
    target_work_uri text not null,
    target_eid text not null,
    target_raw text not null,
    edge_type text not null,
    confidence real
);
create index ix_expr_work on expressions(work_uri);
create index ix_prov_expr on provisions(expr_uri);
"""

EDGE_COLUMNS = (
    "source_oid", "source_work_uri", "source_eid", "target_oid", "target_work_uri", "target_eid", "target_raw",
    "edge_type", "confidence",
)

# A pack holding text under a licence whose terms were never checked. Only a demo
# process (ONFILE_DEMO=1) may serve it.
UNPUBLISHABLE = "unpublishable"


class UnpublishablePack(RuntimeError):
    """The pack is marked unpublishable and this process is not in demo mode."""


class UncheckedLicence(ValueError):
    """build_from was given text under an unchecked licence without allow_unchecked."""


def demo_mode() -> bool:
    return os.environ.get("ONFILE_DEMO", "").strip() == "1"


def is_unpublishable(path: Path | None = None) -> bool:
    db = Path(path or pack_path())
    if not db.is_file():
        return False
    try:
        con = connect(db)
    except sqlite3.OperationalError:
        return False
    try:
        row = con.execute("select value from meta where key = ?", (UNPUBLISHABLE,)).fetchone()
    except sqlite3.OperationalError:
        # A v1 pack has no meta table, so it cannot be marked.
        return False
    finally:
        con.close()
    return bool(row) and row[0] == "1"


def real_money_possible() -> list[str]:
    """Why this process could take real money, or [] when it cannot. Demo mode unlocks
    unpublishable packs and unsold articles, so it is only allowed when this is empty."""
    from citebot.pay import ton_address, usdc_address
    from citebot.x402pay import mode, settlement_enabled

    reasons = []
    if mode() != "demo":
        reasons.append(f"X402_MODE={mode()}")
    if settlement_enabled():
        reasons.append("X402_SETTLE=1")
    if ton_address():
        reasons.append("PAY_TON_ADDRESS is set")
    if usdc_address():
        reasons.append("PAY_USDC_ADDRESS is set")
    return reasons


def require_safe_demo() -> None:
    """The bot, the API and MCP refuse ONFILE_DEMO=1 in a process that could take real money:
    demo mode shows articles that are not sold."""
    reasons = real_money_possible() if demo_mode() else []
    if reasons:
        raise UnpublishablePack(
            "Refused: ONFILE_DEMO=1 shows unsold and unpublishable text, so it never runs where real money "
            f"can be taken ({'; '.join(reasons)})."
        )


def require_publishable(path: Path | None = None) -> None:
    """Refuse to serve a pack built with --allow-unchecked-licence, unless ONFILE_DEMO=1."""
    if is_unpublishable(path) and not demo_mode():
        raise UnpublishablePack(
            f"Refused: {path or pack_path()} is marked unpublishable (built with --allow-unchecked-licence). "
            "Set ONFILE_DEMO=1 to use it locally, or rebuild after recording the licence's terms_checked_on."
        )

def require_strict(path: Path | None = None) -> None:
    """Refuse to serve a pack that has not passed `pack --strict` (meta strict = 1), unless
    ONFILE_DEMO=1."""
    from citebot.strict import is_strict

    if not demo_mode() and not is_strict(Path(path or pack_path())):
        raise UnpublishablePack(
            f"Refused: {path or pack_path()} has not passed `python -m citebot pack --strict` (no meta strict=1). "
            "Build it with --strict, or set ONFILE_DEMO=1 to use it locally."
        )

# The pre-v2 "articles" table, as a view. Top-level articles of the current
# authoritative expression of each work, in insertion order, with the same values.
ARTICLES_VIEW = """
create view articles as
select
    p.id as id,
    upper(w.jurisdiction) as jurisdiction,
    w.native_id as instrument_id,
    w.title as title,
    substr(p.eid, 5) as article,
    p.heading as heading,
    p.text as text,
    p.as_of as text_date,
    case
        when w.jurisdiction = 'ch' and e.source_url <> '' then e.source_url || '#art_' || substr(p.eid, 5)
        else e.source_url
    end as url,
    e.consolidated as consolidated,
    e.language as language,
    e.eli as eli
from provisions p
join expressions e on e.expr_uri = p.expr_uri
join works w on w.work_uri = e.work_uri
where p.parent_eid = ''
  and p.eid like 'art\\_%' escape '\\'
  and e.authoritative = 1
  and e.version_date = (
      select max(e2.version_date) from expressions e2
      where e2.work_uri = e.work_uri and e2.authoritative = 1
  )
  and e.rank = (
      select min(e3.rank) from expressions e3
      where e3.work_uri = e.work_uri and e3.authoritative = 1 and e3.version_date = e.version_date
  )
order by p.id
"""


def pack_path() -> Path:
    return Path(os.environ.get("CITE_PACK", DEFAULT_PACK))


def connect(path: Path | None = None) -> sqlite3.Connection:
    db = path or pack_path()
    uri = "file:" + str(db).replace("\\", "/") + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def build(path: Path | None = None, today: date | None = None) -> tuple[int, int]:
    """The EU and Swiss pack from today's sources (lcg_eu.db and the Fedlex text files)."""
    con = _new_pack(path or pack_path())
    eu_count = _load_eu(con)
    ch_count = _load_ch(con, today or date.today())
    _finish(con)
    return eu_count, ch_count


def build_from(records, dest: Path, edges=(), allow_unchecked: bool = False, include_unsold: bool = False) -> int:
    """A pack from already converted (Work, Expression, [Provision]) records, e.g. AKN files.
    Returns the number of provisions.

    Text under a licence with commercial_ok = 0 (not sold, Turkey for now) is left out, unless
    include_unsold; build_from.left_out lists what was left out. A pack that includes it is
    marked unpublishable (meta unpublishable = 1), for demo and test builds only.

    Text under a licence whose terms were never checked is refused, unless allow_unchecked;
    then the pack is marked unpublishable too."""
    rows = {row["id"]: row for row in licence_rows()}
    records = list(records)
    unsold_ids = {licence_id for licence_id, row in rows.items() if int(row["commercial_ok"] or 0) != 1}
    unsold = [record for record in records if record[1].licence_id in unsold_ids]
    build_from.left_out = []  # type: ignore[attr-defined]
    if unsold and not include_unsold:
        build_from.left_out = [  # type: ignore[attr-defined]
            (expression.expr_uri, expression.licence_id, len(provisions)) for _work, expression, provisions in unsold
        ]
        dropped = {work.work_uri for work, _expression, _provisions in unsold}
        records = [record for record in records if record[1].licence_id not in unsold_ids]
        dropped -= {work.work_uri for work, _expression, _provisions in records}
        edges = [edge for edge in edges
                 if edge.get("source_work_uri") not in dropped and edge.get("target_work_uri") not in dropped]
    unchecked = sorted({
        expression.licence_id for _work, expression, _provisions in records
        if expression.licence_id in rows and not str(rows[expression.licence_id]["terms_checked_on"]).strip()
    })
    if unchecked and not allow_unchecked:
        raise UncheckedLicence(
            f"Licence terms never checked: {', '.join(unchecked)}. Record terms_checked_on in licences.json, "
            "or pass --allow-unchecked-licence for a local, unpublishable pack."
        )
    con = _new_pack(dest)
    count = 0
    try:
        for work, expression, provisions in records:
            if expression.licence_id not in rows:
                raise ValueError(f"{expression.expr_uri}: licence {expression.licence_id} is not in licences.json")
            count += insert(con, work, expression, provisions)
        from citebot import citations

        for edge in [*edges, *citations.edges(con)]:
            con.execute(
                f"insert into provision_edges ({', '.join(EDGE_COLUMNS)}) "
                f"values ({', '.join('?' for _ in EDGE_COLUMNS)})",
                tuple(edge.get(column, None if column == "confidence" else "") for column in EDGE_COLUMNS),
            )
        marks: dict[str, str] = {}
        if unchecked:
            marks.update({UNPUBLISHABLE: "1", "unchecked_licences": ",".join(unchecked)})
        included_unsold = sorted({record[1].licence_id for record in records if record[1].licence_id in unsold_ids})
        if included_unsold:
            marks.update({UNPUBLISHABLE: "1", "unsold_licences": ",".join(included_unsold)})
        _finish(con, marks or None)
    except Exception:
        con.close()
        raise
    return count


def _new_pack(dest: Path) -> sqlite3.Connection:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    con = sqlite3.connect(dest)
    con.executescript(SCHEMA)
    con.execute(ARTICLES_VIEW)
    for licence in licence_rows():
        con.execute(
            "insert into licences (id, name, url, attribution, commercial_ok, raw_resale_ok, notice, terms_url, "
            "terms_checked_on) values (:id, :name, :url, :attribution, :commercial_ok, :raw_resale_ok, :notice, "
            ":terms_url, :terms_checked_on)",
            licence,
        )
    return con


def _finish(con: sqlite3.Connection, extra_meta: dict[str, str] | None = None) -> None:
    from citebot.concepts import write_tables

    # concepts and concept_members, from citebot/concepts.json and concept_members.json.
    write_tables(con)
    _write_meta(con)
    for key, value in (extra_meta or {}).items():
        con.execute("insert into meta (key, value) values (?, ?)", (key, value))
    con.commit()
    con.close()


def schema_version(con: sqlite3.Connection) -> int:
    """2 for a v2 pack; 1 for an older pack with a flat articles table."""
    has_meta = con.execute("select 1 from sqlite_master where type = 'table' and name = 'meta'").fetchone()
    if not has_meta:
        return 1
    row = con.execute("select value from meta where key = 'schema_version'").fetchone()
    return int(row[0]) if row else 1


def article_select(con: sqlite3.Connection) -> str:
    """The articles the bot, the API and MCP may show. Callers append their own where clause.

    An article whose licence has commercial_ok = 0 is not sold, so it is left out here: it is
    not cited, searched, previewed or matched. Only a demo process (ONFILE_DEMO=1) sees it."""
    cols = {row[1] for row in con.execute("pragma table_info(articles)")}
    language = "language" if "language" in cols else "'' as language"
    eli = "eli" if "eli" in cols else "'' as eli"
    source = "articles"
    if not demo_mode() and _has_licences(con):
        source = (
            "(select a.* from articles a join provisions p on p.id = a.id "
            "join expressions e on e.expr_uri = p.expr_uri join licences l on l.id = e.licence_id "
            "where l.commercial_ok = 1)"
        )
    return (
        "select jurisdiction, instrument_id, title, article, heading, text, text_date, url, "
        f"{language}, {eli} from {source}"
    )


def _has_licences(con: sqlite3.Connection) -> bool:
    # A v1 pack has a flat articles table and no licences; nothing to filter.
    names = {row[0] for row in con.execute("select name from sqlite_master where name in ('licences', 'provisions')")}
    return names == {"licences", "provisions"}


def unsold_licences(con: sqlite3.Connection) -> list[str]:
    """Licences in the pack whose texts are held but not sold (commercial_ok = 0)."""
    if not _has_licences(con):
        return []
    return [row[0] for row in con.execute(
        "select distinct l.id from licences l join expressions e on e.licence_id = l.id where l.commercial_ok = 0"
    )]


# No reply carries more full texts than this. A licence with raw_resale_ok = 0 forbids
# bulk or raw resale, so there is no export or download route; see bulk_export_allowed.
MAX_TEXTS_PER_REPLY = 5


def bulk_export_allowed(con: sqlite3.Connection) -> bool:
    """True only when every licence with text in the pack allows raw resale. Any bulk or
    export route must check this first; today none exists (Fedlex forbids it)."""
    if not _has_licences(con):
        return False
    row = con.execute(
        "select count(*) from licences l join expressions e on e.licence_id = l.id where l.raw_resale_ok = 0"
    ).fetchone()
    return row[0] == 0


def insert(con: sqlite3.Connection, work: Work, expression: Expression, provisions: list[Provision]) -> int:
    """One work with one expression and its provisions. Returns the number of provisions."""
    con.execute(
        "insert or ignore into works (work_uri, jurisdiction, doc_type, native_id, short_name, title, official_languages) "
        "values (?, ?, ?, ?, ?, ?, ?)",
        (work.work_uri, work.jurisdiction, work.doc_type, work.native_id, work.short_name, work.title,
         json.dumps(list(work.official_languages))),
    )
    content_hash = sha256("".join(provision.text_hash for provision in provisions))
    con.execute(
        "insert into expressions (expr_uri, work_uri, language, authoritative, translation, version_date, "
        "in_force_from, in_force_to, consolidated, source_url, source_format, licence_id, fetched_at, "
        "content_hash, note, eli, rank) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (expression.expr_uri, expression.work_uri, expression.language, int(expression.authoritative),
         expression.translation, expression.version_date, expression.in_force_from, expression.in_force_to,
         int(expression.consolidated), expression.source_url, expression.source_format, expression.licence_id,
         expression.fetched_at, content_hash, expression.note, expression.eli,
         _rank(work, expression)),
    )
    for provision in provisions:
        con.execute(
            "insert into provisions (expr_uri, eid, num, heading, text, parent_eid, sort_key, as_of, text_hash) "
            "values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (provision.expr_uri, provision.eid, provision.num, provision.heading, provision.text,
             provision.parent_eid, provision.sort_key, provision.as_of, provision.text_hash),
        )
    return len(provisions)


def _rank(work: Work, expression: Expression) -> int:
    """0 for the work's first official language; 99 when the language is not official."""
    if expression.language in work.official_languages:
        return list(work.official_languages).index(expression.language)
    return 99


def _load_eu(con: sqlite3.Connection) -> int:
    source = connect_eu()
    from citebot.eu_source import DEFAULT_DB

    fetched = _mtime(os.environ.get("EU_DB", DEFAULT_DB))
    count = 0
    try:
        for celex in sorted(set(EU.values())):
            found = eu_root(source, celex)
            if found is None:
                continue
            _root_oid, title, consolidated = found
            uri, doc_type, native = eu_work(celex)
            rows = eu_articles(source, celex)
            dates = sorted({version_date for *_rest, version_date in rows if version_date})
            version = dates[-1] if dates else (date.today().isoformat())
            work = Work(uri, "eu", doc_type, native, SHORT.get(celex, celex), title, EU_LANGUAGES)
            expression = Expression(
                expr_uri=expr_uri(uri, "en", version),
                work_uri=uri,
                language="en",
                version_date=version,
                authoritative=True,
                consolidated=bool(consolidated),
                source_url=eurlex_url(celex, consolidated),
                source_format="lcg",
                licence_id="eurlex-2011-833",
                fetched_at=fetched,
                eli=eli_from_celex(celex) or "",
                note="EU legislation is equally authentic in all official languages.",
            )
            provisions = [
                Provision(
                    expr_uri=expression.expr_uri,
                    eid=eid(number),
                    num=f"Article {number}",
                    heading=heading,
                    text=text,
                    sort_key=sort_key(number),
                    as_of=version_date,
                )
                for number, heading, text, version_date in rows
            ]
            count += insert(con, work, expression, provisions)
    finally:
        source.close()
    return count


def _load_ch(con: sqlite3.Connection, today: date) -> int:
    count = 0
    for sr, version_date, path in latest_files(today=today):
        title, _short, stand, rows = parse(path)
        stored = stand or version_date
        keep = CH_ARTICLES.get(sr)
        made = enacted(path)
        uri = work_uri("ch", made, sr) if made else work_uri("ch", sr)
        doc_type = "ordinance" if title.lower().startswith("verordnung") else "act"
        base_url, eli = fedlex_links(sr, version_date, "")
        work = Work(uri, "ch", doc_type, sr, SHORT.get(sr, sr), title, CH_LANGUAGES)
        expression = Expression(
            expr_uri=expr_uri(uri, "de", version_date),
            work_uri=uri,
            language="de",
            version_date=version_date,
            authoritative=True,
            in_force_from=version_date,
            consolidated=True,
            source_url=base_url,
            source_format="fedlex-txt",
            licence_id="fedlex-publv",
            fetched_at=_mtime(str(path)),
            eli=eli,
            note="Swiss federal law is official in German, French and Italian.",
        )
        provisions = [
            Provision(
                expr_uri=expression.expr_uri,
                eid=eid(number),
                num=f"Art. {number}",
                heading=heading,
                text=text,
                sort_key=sort_key(number),
                as_of=stored,
            )
            for number, heading, text in rows
            if text and (keep is None or number in keep)
        ]
        count += insert(con, work, expression, provisions)
    return count


def _write_meta(con: sqlite3.Connection) -> None:
    built = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for key, value in (("schema_version", str(SCHEMA_VERSION)), ("built_at", built), ("git_commit", _git_commit())):
        con.execute("insert into meta (key, value) values (?, ?)", (key, value))


def _git_commit() -> str:
    """HEAD, with "+dirty" when citebot/ has uncommitted changes, so a pack never
    claims a commit it was not built from."""
    here = Path(__file__).resolve().parent
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=here, capture_output=True, text=True, timeout=10, check=False,
        )
        status = subprocess.run(
            ["git", "status", "--porcelain", "--", "."], cwd=here, capture_output=True, text=True, timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if head.returncode != 0:
        return ""
    return head.stdout.strip() + ("+dirty" if status.stdout.strip() else "")


def _mtime(path: str) -> str:
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return ""
    return datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
