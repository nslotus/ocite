"""Which EU articles a national article names, and which national articles name an EU article.

The national text says it itself ("Artikel 60 der Verordnung (EU) 2023/1114", "määruse (EL)
2023/1114 artikli 3"), so a link here only ever means "cites": not that the one law implements,
transposes or equals the other. Read when the pack is built, into provision_edges. A mention of an
EU act or article that is not held is kept with an empty target, to show what to add next.

Only an article number tied directly to an act number counts. A law that cites through a defined
name ("the GDPR", "de verordening") is not read, so no link is not proof there is none.
"""

from __future__ import annotations

import re
import sqlite3

from citebot.match import Named

# Languages whose citation form is read, by jurisdiction.
_FORMS = {"de": "de", "at": "de", "li": "de", "ee": "et"}


def read_from(jurisdiction: str) -> bool:
    return jurisdiction.lower() in _FORMS
_NUMBER = r"(?P<first>\d{1,4})/(?P<second>\d{1,4})"
_ARTICLES = r"\d+[a-z]?(?:\s*(?:,|und|oder|sowie|bis|ja|või|–)\s*\d+[a-z]?(?![\d/]))*"
_GERMAN = re.compile(
    r"\bArt(?:ikels?|ikeln|\.)\s*(?P<articles>" + _ARTICLES + r")"
    r"(?:\s*(?:Abs(?:atz|\.)|Unterabsatz|UAbs\.|Buchstaben?|lit\.|Nummer|Nr\.|Ziffer|Z|Satz)\s*[0-9a-z]+\)?"
    r"(?:\s*(?:,|und|oder|bis)\s*[0-9a-z]{1,3}\b\)?)*)*"
    r"\s+(?:der|des)\s+(?:delegierten\s+)?(?:Durchführungs)?(?P<kind>[Vv]erordnung|[Rr]ichtlinie)"
    r"\s*(?:\((?:EU|EG|EWG)\)\s*)?(?P<nr>Nr\.\s*)?" + _NUMBER)
_ESTONIAN = re.compile(
    r"(?P<kind>määrus|direktiiv)\w*\s*(?:\((?:EL|EÜ|EMÜ)\)\s*)?(?P<nr>nr\s*)?" + _NUMBER +
    r"(?:/(?:EL|EÜ|EMÜ))?\s+artik\w+\s+(?P<articles>" + _ARTICLES + r")")


def _celex(found: re.Match) -> str:
    """'(EU) 2023/1114' is year/number; '(EU) Nr. 575/2013' and 'nr 575/2013' are number/year."""
    first, second = found.group("first"), found.group("second")
    year_first = len(first) == 4 and first[:2] in ("19", "20") and not found.group("nr")
    year, number = (first, second) if year_first else (second, first)
    if len(year) != 4 or year[:2] not in ("19", "20"):
        return ""
    kind = "R" if found.group("kind").lower() in ("verordnung", "määrus") else "L"
    return f"3{year}{kind}{int(number):04d}"


def _numbers(listed: str) -> list[str]:
    """'15, 16 und 17' -> three; '15 bis 18' -> every article of the range."""
    parts = re.split(r"\s*(,|und|oder|sowie|bis|ja|või|–)\s*", listed)
    out = [parts[0]]
    for joint, number in zip(parts[1::2], parts[2::2]):
        if joint in ("bis", "–") and out[-1].isdigit() and number.isdigit() and 0 < int(number) - int(out[-1]) <= 30:
            out.extend(str(n) for n in range(int(out[-1]) + 1, int(number)))
        out.append(number)
    return out


def mentions(jurisdiction: str, text: str) -> list[tuple[str, str, str]]:
    """(CELEX, article, the words as printed) for every article of an EU act the text names."""
    form = _FORMS.get(jurisdiction.lower())
    if form is None:
        return []
    out, seen = [], set()
    for found in (_GERMAN if form == "de" else _ESTONIAN).finditer(text):
        celex = _celex(found)
        for article in _numbers(found.group("articles")) if celex else []:
            if (celex, article) not in seen:
                seen.add((celex, article))
                out.append((celex, article, " ".join(found.group(0).split())))
    return out


def edges(con: sqlite3.Connection) -> list[dict]:
    """provision_edges rows for the pack being built."""
    works = {native: uri for native, uri in con.execute("select native_id, work_uri from works where jurisdiction = 'eu'")}
    held = {(native, article) for native, article in
            con.execute("select instrument_id, article from articles where jurisdiction = 'EU'")}
    out = []
    rows = con.execute(
        "select w.work_uri, w.jurisdiction, a.article, a.text from articles a "
        "join provisions p on p.id = a.id join expressions e on e.expr_uri = p.expr_uri "
        "join works w on w.work_uri = e.work_uri").fetchall()
    for work_uri, jurisdiction, article, text in rows:
        for celex, number, words in mentions(jurisdiction, text):
            out.append({
                "source_oid": "", "source_work_uri": work_uri, "source_eid": f"art_{article}",
                "target_oid": celex, "target_work_uri": works.get(celex, ""),
                "target_eid": f"art_{number}" if (celex, number) in held else "",
                "target_raw": words, "edge_type": "cites", "confidence": None,
            })
    return out


# Not joined to the articles view, which takes seconds here: both ends were read from it when the pack
# was built, and linked() fetches each article through it anyway.
_LINKS = (
    "select upper(sw.jurisdiction), sw.native_id, substr(e.source_eid, 5), 'EU', tw.native_id, substr(e.target_eid, 5) "
    "from provision_edges e "
    "join works sw on sw.work_uri = e.source_work_uri "
    "join works tw on tw.work_uri = e.target_work_uri "
    "where e.edge_type = 'cites' and e.target_eid <> '' and ")


def _keys(item: Named) -> tuple[bool, list[tuple[str, str, str]]]:
    """(is this an EU article, the other ends of its links as (jurisdiction, instrument, article))."""
    from citebot.pack import connect

    eu = item.jurisdiction == "EU"
    work, column = ("tw", "e.target_eid") if eu else ("sw", "e.source_eid")
    con = connect()
    try:
        rows = con.execute(f"{_LINKS} upper({work}.jurisdiction) = ? and {work}.native_id = ? and {column} = ?",
                           (item.jurisdiction, item.instrument_id, f"art_{item.article}")).fetchall()
    except sqlite3.Error:
        return eu, []  # a pack from before the links
    finally:
        con.close()
    return eu, list(dict.fromkeys(row[0:3] if eu else row[3:6] for row in rows))


def linked(item: Named) -> list[Named]:
    """For an EU article, the national articles that cite it; for a national one, the EU articles it
    cites."""
    from citebot.lookup import _fetch

    _eu, keys = _keys(item)
    found = (_fetch(*key) for key in keys)
    return sorted((one for one in found if one is not None),
                  key=lambda one: (one.jurisdiction, one.instrument_id, len(one.article), one.article))


def link_count(item: Named) -> int:
    return len(_keys(item)[1])
