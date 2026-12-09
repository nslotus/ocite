"""Source URLs and the notices the texts have to carry.

The notice and the attribution on a reply come from the pack's licences table (copied
from citebot/licences.json when the pack is built), so they always match the licence the
text was ingested under. EUR-Lex ELIs are derived from the CELEX number. Fedlex ELIs are
the classified-compilation identifiers for the instruments this pack holds. An SR number
is not itself an ELI path.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from functools import lru_cache
from pathlib import Path

# Human page and data ELI share the path after /eli/.
# Confirmed against fedlex.admin.ch for each SR this pack loads.
FEDLEX_CC = {
    "220": "cc/27/317_321_377",
    "235.1": "cc/2022/491",
    "235.11": "cc/2022/568",
    "950.1": "cc/2019/758",
    "950.11": "cc/2019/759",
    "951.31": "cc/2006/822",
    "951.311": "cc/2006/859",
    "952.0": "cc/51/117_121_129",
    "952.02": "cc/2014/273",
    "954.1": "cc/2018/801",
    "954.11": "cc/2019/763",
    "955.0": "cc/1998/892_892_892",
    "955.01": "cc/2015/791",
    "955.033.0": "cc/2015/390",
    "955.3": "cc/2026/323",
    "956.1": "cc/2008/736",
    "958.1": "cc/2015/853",
    "958.11": "cc/2015/854",
}

_ELI_KIND = {"R": "reg", "L": "dir", "D": "dec", "H": "reco"}
_CELEX = re.compile(r"[03](\d{4})([A-Z])(\d{4})[A-Z0-9]*")

# PublV art. 49 para. 1 let. c requires this sentence on reused Fedlex text.
FEDLEX_NOTICE = (
    "Dies ist keine amtliche Veröffentlichung. Massgebend ist allein die Veröffentlichung durch die Bundeskanzlei. "
    "This is not an official publication. Only the publication by the Federal Chancellery is authoritative."
)


def eurlex_notice(year: int | None = None) -> str:
    shown = date.today().year if year is None else year
    return (
        f"© European Union, https://eur-lex.europa.eu/, 1998–{shown}. "
        "The text is taken from EUR-Lex. Reuse is authorised provided the source is acknowledged."
    )


def licence_for(jurisdiction: str, instrument_id: str | None = None) -> dict:
    """The licence row (id, name, url, attribution, notice) the pack records for this
    jurisdiction's text, or for one instrument. A pack that records none (a v1 pack) falls back
    to the jurisdiction's licence in its registry file, read from licences.json."""
    from citebot.pack import pack_path

    path = pack_path()
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        stamp = None
    table = _licence_table(str(path), stamp) if stamp is not None else {}
    found = table.get((jurisdiction.upper(), instrument_id or "")) or table.get((jurisdiction.upper(), ""))
    return found or _registry_licence(jurisdiction)


def _registry_licence(jurisdiction: str) -> dict:
    from citebot.ingest.registry import load_licences
    from citebot.jurisdictions import get

    item = get(jurisdiction)
    row = load_licences().get(item.licence) if item and item.licence else None
    if not row:
        return {}
    return {key: row[key] for key in ("id", "name", "url", "attribution", "notice")}


@lru_cache(maxsize=4)
def _licence_table(path: str, _stamp: int) -> dict:
    from citebot.pack import connect

    try:
        con = connect(Path(path))
    except sqlite3.OperationalError:
        return {}
    try:
        rows = con.execute(
            "select upper(w.jurisdiction), w.native_id, l.id, l.name, l.url, l.attribution, l.notice, e.fetched_at "
            "from licences l join expressions e on e.licence_id = l.id join works w on w.work_uri = e.work_uri "
            "where e.authoritative = 1 order by e.version_date"
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    finally:
        con.close()
    table: dict = {}
    for jurisdiction, native_id, licence_id, name, url, attribution, notice, fetched_at in rows:
        # A licence may ask for the day the text was downloaded (Australia's register does).
        notice = (notice or "").replace("{downloaded}", str(fetched_at or "")[:10])
        row = {"id": licence_id, "name": name, "url": url, "attribution": attribution, "notice": notice}
        table[(jurisdiction, native_id)] = row
        table.setdefault((jurisdiction, ""), row)
    return table


def source_notice(jurisdiction: str, instrument_id: str | None = None) -> str:
    """The notice the text's licence requires, as the pack's licences table records it, with the
    attribution added when the notice does not already name the source."""
    licence = licence_for(jurisdiction, instrument_id)
    notice = (licence.get("notice") or "").strip()
    attribution = (licence.get("attribution") or "").strip()
    name = attribution.split(",")[0].strip()
    if attribution.startswith("Source:"):  # the label is added below; do not print it twice
        attribution = attribution.removeprefix("Source:").strip()
        name = name.removeprefix("Source:").split(" (")[0].strip()
    if attribution and name not in notice:
        notice = f"{notice} Source: {attribution}.".strip()
    extra = " ".join(part for part in (_notice_extra(jurisdiction, instrument_id), _text_note(jurisdiction, instrument_id)) if part)
    return f"{notice} {extra}".strip() if extra else notice


def _text_note(jurisdiction: str, instrument_id: str | None) -> str:
    """A caveat about the held text itself (registry key text_note), shown with the notice."""
    from citebot import jurisdictions

    listed = jurisdictions.instrument(instrument_id, jurisdiction) if instrument_id else None
    return str(listed.extra.get("text_note", "")).strip() if listed is not None else ""


def _notice_extra(jurisdiction: str, instrument_id: str | None) -> str:
    """A sentence an instrument adds to its licence's notice (registry key notice_extra): UK GDPR is
    EU text, so it also carries the EUR-Lex attribution."""
    from citebot import jurisdictions

    listed = jurisdictions.instrument(instrument_id, jurisdiction) if instrument_id else None
    return str(listed.extra.get("notice_extra", "")).strip() if listed is not None else ""


def attribution(jurisdiction: str, instrument_id: str | None = None) -> str:
    base = (licence_for(jurisdiction, instrument_id).get("attribution") or "").strip()
    extra = _notice_extra(jurisdiction, instrument_id)
    return f"{base}. {extra}".strip() if extra else base


def eli_from_celex(celex: str) -> str | None:
    raw = celex.strip().upper().replace(" ", "")
    match = _CELEX.fullmatch(raw)
    if match is None:
        return None
    year, kind, number = match.groups()
    eli_kind = _ELI_KIND.get(kind)
    if eli_kind is None:
        return None
    return f"http://data.europa.eu/eli/{eli_kind}/{year}/{int(number)}/oj"


def eurlex_url(celex: str, consolidated: bool) -> str:
    link = celex
    if consolidated and celex.startswith("3") and len(celex) > 1:
        link = "0" + celex[1:]
    return f"https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:{link}"


def fedlex_links(sr: str, version_date: str, article: str) -> tuple[str, str]:
    """Return (human URL with article fragment, point-in-time ELI)."""
    path = FEDLEX_CC.get(sr)
    if not path:
        return "", ""
    fragment = re.sub(r"[^0-9a-z]", "", article.lower())
    human = f"https://www.fedlex.admin.ch/eli/{path}/de"
    if fragment:
        human = f"{human}#art_{fragment}"
    eli = f"https://fedlex.data.admin.ch/eli/{path}"
    compact = version_date.replace("-", "")
    if re.fullmatch(r"\d{8}", compact):
        eli = f"{eli}/{compact}"
    return human, eli
