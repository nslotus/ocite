"""Turkish acts from the local lcg corpus (TR_DB, opened read-only).

One Turkish expression per act in citebot/registry/tr.json, found by its law number
through the oid (tur.kanun.5.<number>) or the cite ("<number> sayılı Kanun ...").
Work URI /akn/tr/act/<enacted_date>/<number>. Articles get eIds art_N, art_35b,
art_ek_N, art_gecici_N, art_mukerrer_N. Each article keeps the newest text version
in force; the expression is dated by the newest of those. Acts not in the corpus are
reported as missing, never skipped silently. Reference edges that touch these acts
are kept for later concept work.
"""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from citebot import turkish
from citebot.ingest.base import Converted, Converter
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, expr_uri, sort_key, work_uri

DEFAULT_DB = Path(r"path\to\local\source")
ARTICLE_DEPTHS = ("madde", "ek_madde", "gecici_madde", "mukerrer_madde", "ek_gecici_madde")
_KIND_ORDER = {"": "0", "ek_": "1", "ek_gecici_": "2", "gecici_": "3", "mukerrer_": "4"}


def corpus_path() -> Path:
    return Path(os.environ.get("TR_DB", DEFAULT_DB))


def connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect("file:" + str(path).replace("\\", "/") + "?mode=ro", uri=True)


@register
class TrLcgConverter(Converter):
    name = "tr-lcg"
    jurisdiction = "tr"
    licence_id = "tr-mevzuat"
    description = "Turkish acts in citebot/registry/tr.json from the local lcg corpus (TR_DB, read-only)."

    def __init__(self, today: date | None = None) -> None:
        super().__init__()
        self.today = (today or date.today()).isoformat()
        self.missing: list[str] = []

    def fetch(self, raw_dir: Path) -> list[Path]:
        # The corpus is already on disk; nothing to download.
        return self.raw_files(raw_dir)

    def raw_files(self, raw_dir: Path) -> list[Path]:
        path = corpus_path()
        return [path] if path.exists() else []

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        self.missing = []
        if not raw_paths:
            self.missing = [_name(item) for item in turkish.acts()]
            self.messages.append(f"Turkish corpus not found at {corpus_path()}.")
            self.messages.append("Missing laws: " + ", ".join(self.missing))
            return []
        source = connect(raw_paths[0])
        fetched = _mtime(raw_paths[0])
        out: list[Converted] = []
        where: dict[str, tuple[str, str]] = {}  # source oid -> (work URI, eId)
        roots: list[int] = []
        try:
            for item in turkish.acts():
                root = _root(source, item["number"])
                if root is None:
                    self.missing.append(_name(item))
                    continue
                converted = self._one(source, item, root, fetched, where)
                if converted is not None:
                    out.append(converted)
                    roots.append(root[0])
            self.edges = _edges(source, roots, where)
        finally:
            source.close()
        self.messages.append("Missing laws: " + (", ".join(self.missing) if self.missing else "none"))
        self.messages.append(f"Reference edges kept: {len(self.edges)}")
        return out

    def _one(self, source, item: dict, root: tuple, fetched: str, where: dict) -> Converted | None:
        root_id, root_oid, title, enacted, canonical = root
        number = item["number"]
        if not enacted:
            self.messages.append(f"{_name(item)}: no enacted_date in the corpus; skipped.")
            self.missing.append(_name(item))
            return None
        uri = work_uri("tr", enacted, number)
        work = Work(uri, "tr", "act", number, item["short"], " ".join((title or "").split()), ("tr",))
        where[root_oid] = (uri, "")
        rows = _articles(source, root_id, self.today)
        seen: set[str] = set()
        picked = []
        no_text = []
        for oid, label, heading, text, version in rows:
            key = turkish.eid_suffix(oid.rsplit(".", 1)[-1])
            if key is None:
                continue
            key = _with_range(key, label)
            if text is None:
                no_text.append(label or oid)
                continue
            if key in seen:
                self.messages.append(f"{_name(item)}: {oid} repeats article {key}; kept the first.")
                continue
            seen.add(key)
            picked.append([oid, key, label, heading, text, version])
        if not picked:
            self.messages.append(f"{_name(item)}: no article text in the corpus; skipped.")
            self.missing.append(_name(item))
            return None
        for moved in _rejoin(picked):
            self.messages.append(f"{_name(item)}: {moved}")
        version = max(row[5] for row in picked if row[5]) if any(row[5] for row in picked) else self.today
        expression = Expression(
            expr_uri=expr_uri(uri, "tr", version), work_uri=uri, language="tr", version_date=version,
            authoritative=True, consolidated=True, source_url=canonical or _mevzuat_page(number),
            source_format="lcg", licence_id=self.licence_id, fetched_at=fetched,
            note="Turkish law is official in Turkish only. No English translation is held.",
        )
        provisions = []
        for oid, key, label, heading, text, as_of in picked:
            where[oid] = (uri, f"art_{key}")
            provisions.append(Provision(
                expr_uri=expression.expr_uri, eid=f"art_{key}", num=label or turkish.label(key),
                heading=" ".join((heading or "").split()), text=text, sort_key=_sort(key), as_of=as_of or "",
            ))
        if no_text:
            self.messages.append(f"{_name(item)}: no text for {', '.join(no_text)}; left out.")
        absent = [key for key in item.get("expect_articles", ()) if key not in seen]
        if absent:
            self.messages.append(
                f"{_name(item)}: expected articles not in the corpus: " + ", ".join(turkish.label(k) for k in absent)
            )
        self.messages.append(f"{_name(item)}: {len(provisions)} articles, text as of {version}.")
        return work, expression, provisions


_RANGE = re.compile(r"(\d+)\s*[–—-]\s*(\d+)")
_TERMINAL = (".", ")", ":", ";", "]")


def _with_range(key: str, label: str) -> str:
    """'146' with the label 'Madde 146–149' -> '146_149': one article printed as a range."""
    found = _RANGE.search(label or "")
    prefix = next((p for p in ("ek_gecici_", "gecici_", "mukerrer_", "ek_") if key.startswith(p)), "")
    if found and key[len(prefix):] == str(int(found.group(1))):
        return f"{key}_{int(found.group(2))}"
    return key


def _rejoin(picked: list[list]) -> list[str]:
    """Repair the corpus's page splits: where an article's text stops mid-sentence and the next
    article opens with the rest of that sentence (parsed as its heading too), move the line back.
    Words are moved, never changed. Returns one note per repair."""
    notes = []
    for previous, current in zip(picked, picked[1:]):
        lines = current[4].split("\n")
        first = lines[0].strip()
        # Trailing footnote numbers ("edilir.12") do not make a sentence unfinished.
        cut = not re.sub(r"\d{1,3}$", "", previous[4].rstrip()).endswith(_TERMINAL)
        starts_article = len(lines) > 1 and lines[1].lstrip().upper().startswith(("MADDE", "EK MADDE", "GEÇİCİ MADDE"))
        # A real heading never ends a sentence; the stray tail always does ("işlenmiştir.)", "eklenmiştir.13").
        tail = re.search(r"[.)]\d{0,3}$", first) is not None
        if cut and starts_article and tail and not first.upper().startswith("MADDE"):
            previous[4] = previous[4].rstrip() + "\n" + first
            current[4] = "\n".join(lines[1:])
            if " ".join((current[3] or "").split()) == " ".join(first.split()):
                current[3] = ""
            notes.append(f"moved '{first[:40]}' from {current[2] or current[1]} back to {previous[2] or previous[1]}")
    return notes


def _name(item: dict) -> str:
    return f"{item['short']} (Law No. {item['number']})"


def _root(source: sqlite3.Connection, number: str) -> tuple | None:
    """(id, oid, title, enacted_date, canonical_uri) of the act, by oid, else by an article's cite."""
    row = source.execute(
        "select id, oid, heading, enacted_date, canonical_uri from provisions "
        "where depth_name = 'kanun' and oid glob ? order by id limit 1",
        (f"tur.kanun.*.{number}",),
    ).fetchone()
    if row is not None:
        return row
    child = source.execute(
        "select parent_id from provisions where cite like ? and parent_id is not null limit 1",
        (f"{number} sayılı Kanun%",),
    ).fetchone()
    while child is not None and child[0] is not None:
        row = source.execute(
            "select id, oid, heading, enacted_date, canonical_uri, depth_name, parent_id from provisions where id = ?",
            (child[0],),
        ).fetchone()
        if row is None:
            return None
        if row[5] == "kanun":
            return row[:5]
        child = (row[6],)
    return None


def _articles(source: sqlite3.Connection, root_id: int, today: str) -> list[tuple]:
    """(oid, label, heading, text or None, version_date) for every article under the act, in
    source order. Per article the newest Turkish text dated on or before today, else the newest."""
    marks = ", ".join("?" for _ in ARTICLE_DEPTHS)
    rows = source.execute(
        f"""
        with recursive tree(id) as (
            select id from provisions where parent_id = ?
            union all
            select p.id from provisions p join tree t on p.parent_id = t.id
        )
        select p.id, p.oid, p.provision_label, p.heading from provisions p join tree t on t.id = p.id
        where p.depth_name in ({marks}) order by p.id
        """,
        (root_id, *ARTICLE_DEPTHS),
    ).fetchall()
    out = []
    for provision_id, oid, label, heading in rows:
        texts = source.execute(
            "select text_content, coalesce(version_date, '') from provision_texts "
            "where provision_id = ? and language = 'tr' order by version_date desc, id desc",
            (provision_id,),
        ).fetchall()
        in_force = [row for row in texts if row[1] and row[1] <= today]
        chosen = (in_force or texts or [(None, "")])[0]
        out.append((oid, label or "", heading or "", chosen[0], chosen[1]))
    return out


def _edges(source: sqlite3.Connection, roots: list[int], where: dict) -> list[dict]:
    """Edges whose source or target is one of these acts or their provisions."""
    if not roots:
        return []
    oids = list(where)
    marks = ", ".join("?" for _ in oids)
    rows = source.execute(
        f"""
        select s.oid, t.oid, e.target_raw, e.edge_type, e.confidence
        from provision_edges e
        join provisions s on s.id = e.source_id
        left join provisions t on t.id = e.target_id
        where s.oid in ({marks}) or t.oid in ({marks})
        order by e.id
        """,
        (*oids, *oids),
    ).fetchall()
    out = []
    for source_oid, target_oid, target_raw, edge_type, confidence in rows:
        source_work, source_eid = where.get(source_oid, ("", ""))
        target_work, target_eid = where.get(target_oid or "", ("", ""))
        out.append({
            "source_oid": source_oid, "source_work_uri": source_work, "source_eid": source_eid,
            "target_oid": target_oid or "", "target_work_uri": target_work, "target_eid": target_eid,
            "target_raw": target_raw or "", "edge_type": edge_type,
            "confidence": float(confidence) if confidence is not None else None,
        })
    return out


def _sort(key: str) -> str:
    prefix = next((p for p in ("ek_gecici_", "gecici_", "mukerrer_", "ek_") if key.startswith(p)), "")
    return _KIND_ORDER[prefix] + sort_key(key[len(prefix):])


def _mevzuat_page(number: str) -> str:
    return f"https://www.mevzuat.gov.tr/mevzuat?MevzuatNo={number}&MevzuatTur=1&MevzuatTertip=5"


def _mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return ""
