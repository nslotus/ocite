"""Direct citation, or names from an uploaded document."""

from __future__ import annotations

import re
from dataclasses import replace

from citebot import jurisdictions
from citebot.eu_source import normalize_celex
from citebot.match import Named, Result, name_articles, named_from_row
from citebot.pack import article_select, connect
from citebot.sources import source_notice
from citebot.turkish import covers
from citebot.turkish import parse_cite as parse_law_number

# The name may run to four words ("AI Act", "AMLA Regulation", "SR 235.1"); the shortest one
# followed by an article number is taken.
_SIDE = re.compile(
    r"^(?P<name>[A-Za-z0-9./_-]+(?:\s+[A-Za-z0-9./_-]+){0,3}?)\s+(?:(?:art(?:icle)?|s(?:ec(?:tion)?)?|reg(?:ulation)?)\.?\s*)?(?P<article>\d+[a-z]*)"
    r"(?:\s+(?:para(?:graph)?\.?\s*)?(?P<paragraph>\d+))?$",
    re.IGNORECASE,
)

DISCLAIMER = (
    "The reply names the article held in the pack, with the date stored on the text. "
    "It is not a compliance opinion, and it is not a finding that the document complies. "
    "A Swiss article is not presented as the equivalent of an EU article."
)


def _side(text: str) -> tuple[str, str] | None:
    parsed = _SIDE.match(text.strip())
    if parsed is None:
        return None
    return parsed.group("name"), parsed.group("article").lower().lstrip("0") or "0"


def _named(code: str, name: str) -> str | None:
    """Native id for a typed act name: an alias or the short name the cards print ("AI Act",
    either side of "FADP/DSG"), ignoring case and spacing ("ai act", "AI-Act", "aiact")."""
    names = dict(jurisdictions.aliases(code))
    for inst in jurisdictions.instruments(code):
        for part in (inst.short_name, *inst.short_name.split("/")):
            names.setdefault(part.lower(), inst.native_id)
    names = {re.sub(r"[\s_-]+", "", key): native for key, native in names.items()}
    return names.get(re.sub(r"[\s_-]+", "", name.lower()))


def _parse_celex(code: str, text: str) -> tuple[str, str] | None:
    side = _side(text)
    if side is None:
        return None
    native = _named(code, side[0]) or normalize_celex(side[0])
    return (native, side[1]) if native else None


def _parse_sr(code: str, text: str) -> tuple[str, str] | None:
    side = _side(text)
    if side is None:
        return None
    native = _named(code, side[0]) or _sr(side[0])
    return (native, side[1]) if native else None


def _parse_number(code: str, text: str) -> tuple[str, str] | None:
    # Law numbers and multi-word names ("6698 sayılı Kanun Madde 11", "Banking Law 5").
    return parse_law_number(text)


def _parse_alias(code: str, text: str) -> tuple[str, str] | None:
    """Names only (UK: 'DPA 2018 s 19', 'FSMA 2000 19', 'UK GDPR 5', 'MLR 27'): the act must be one the
    registry lists. The longest name wins, so the year in 'FSMA 2000 19' belongs to the name."""
    words = text.replace("§", " ").split()  # German citations: 'ZAG § 17'
    found = jurisdictions.get(code)
    decimal = found is not None and found.decimal_numbers
    superscript = found is not None and found.superscript_numbers
    for length in range(min(4, len(words) - 1), 0, -1):
        native = _named(code, " ".join(words[:length]))
        pattern = _SUPERSCRIPT_REST if superscript else _DECIMAL_REST if decimal else _ARTICLE_REST
        rest = pattern.match(" ".join(words[length:]))
        if native and rest:
            article = rest.group("article").lower().replace(".", "d")
            if superscript and (index := rest.group("raised") or rest.group("index")):
                article += "s" + index.translate(_PLAIN_DIGITS)
            return native, article.lstrip("0") or "0"
    return None


_ARTICLE_REST = re.compile(
    r"^(?:(?:art(?:icle)?|s(?:ec(?:tion)?)?|reg(?:ulation)?)\.?\s*)?(?P<article>\d+[a-z]*)"
    r"(?:\s+(?:para(?:graph)?\.?\s*)?\d+)?$", re.IGNORECASE)


# Canada: '9.6', '4.01', or the stored key '9d6'; a subsection in brackets is dropped.
_DECIMAL_REST = re.compile(
    r"^(?:(?:s(?:ec(?:tion)?)?|reg(?:ulation)?)\.?\s*)?(?P<article>\d+(?:[.d]\d+)*)(?:\s*\(\d+\))?$", re.IGNORECASE)


# Estonia: '63¹', '63^1', '63-1' or the stored key '63s1' is the inserted section, never 631. A
# subsection ('(2)', 'lg 2') and a point ('p 3') are dropped.
_SUPERSCRIPT_REST = re.compile(
    r"^(?:(?:s(?:ec(?:tion)?)?|par(?:agraph)?)\.?\s*)?(?P<article>\d+)(?:(?P<raised>[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|[\^s-](?P<index>\d+))?"
    r"(?:\s*\(\d+\)|\s+(?:lg\.?\s*)?\d+)?(?:\s+p\.?\s*\d+)?\.?$", re.IGNORECASE)
_PLAIN_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


_USC = re.compile(r"^(?P<title>\d{1,2})\s*u\.?\s*s\.?\s*c\.?\s*(?:§+\s*|sec(?:tion)?\.?\s*)?(?P<article>\d+[a-z]*(?:-\d+)?)(?:[^\w-].*)?$", re.IGNORECASE)
_CFR = re.compile(r"^(?P<title>\d{1,2})\s*c\.?\s*f\.?\s*r\.?\s*(?:§+\s*|part\s+)?(?P<part>\d+)\.(?P<article>\d+[a-z]*)(?:\W.*)?$", re.IGNORECASE)


def _parse_us(code: str, text: str) -> tuple[str, str] | None:
    """US: '26 USC 1202', '26 U.S.C. § 1202(a)', '31 CFR 800.241', or a name ('IRC 1202'). Only an
    instrument the registry lists counts, so '15 USC 78j' is not read as a held article."""
    flat = " ".join(text.split())
    found = _USC.match(flat)
    if found:
        native, article = f"usc-{int(found.group('title'))}", found.group("article").replace("-", "")
    else:
        found = _CFR.match(flat)
        if found:
            native, article = f"cfr-{int(found.group('title'))}-{int(found.group('part'))}", found.group("article")
        else:
            return _parse_alias(code, flat.replace("§", " "))
    if jurisdictions.instrument(native, code) is None:
        return None
    return native, article.lower().lstrip("0") or "0"


# How each registry id_style reads a typed citation into (native id, article key).
_PARSERS = {"celex": _parse_celex, "sr": _parse_sr, "law_number": _parse_number, "alias": _parse_alias, "us": _parse_us}


def cite(text: str) -> Named | None:
    """The held article a typed citation names, or a button's '<native id> <stored key>'.
    What is typed is read as written first; only on a miss is it read the looser ways
    people write citations ('Art. 17(1) of the GDPR')."""
    found = _cite_typed(text) or _cite_stored(text)
    if found is not None:
        return found
    for candidate in _readings(text):
        found = _cite_typed(candidate) or _cite_principle(candidate)
        if found is not None:
            return found
    return None


_UNIT = r"(?:art(?:icle)?|s(?:ec(?:tion)?)?|reg(?:ulation)?|clause|§)"
_NUMBER_FIRST = re.compile(
    rf"^(?:{_UNIT}\.?\s*)?(?P<number>\d+[a-z]*(?:\.\d+)*)\s+(?P<name>[^\d\s].*)$", re.IGNORECASE)
_SUBDIVISION = re.compile(r"\s+(?:abs|para(?:graph)?|lit|point)\.?\s*[0-9a-z]{1,3}\b", re.IGNORECASE)


def _readings(text: str) -> list[str]:
    """Other ways to read what was typed, most literal first. None of them changes the
    article number: they move the act's name to the front and drop paragraph numbers."""
    plain = re.sub(r"^\s*/cite(?:@\w+)?\s+", "", text)
    plain = re.sub(r"[,;]|\bof the\b|\bof\b", " ", plain, flags=re.IGNORECASE)
    plain = re.sub(r"(?<=\d)[a-z]?(?:\s?\([0-9a-z]{1,4}\))+", lambda m: m.group(0).split("(")[0].strip(), plain)
    plain = " ".join(_SUBDIVISION.sub("", plain).split()).rstrip(".")
    out = [plain]
    moved = _NUMBER_FIRST.match(plain)
    if moved:
        out.append(f"{moved.group('name')} {moved.group('number')}")
    for reading in list(out):
        glued = re.fullmatch(r"([A-Za-z]{3,})(\d+[a-z]?)", reading)
        if glued:
            out.append(f"{glued.group(1)} {glued.group(2)}")
        part = re.fullmatch(r"(?:§\s*)?((?:10|5|8)\d\d\.\d+)", reading)
        if part:
            out.append(f"31 CFR {part.group(1)}")
        # 'GDPR 17.1' is paragraph 1 of Article 17. Where the country numbers its sections
        # with dots (Canada's 9.6) the dot is part of the number and stays.
        dotted = re.fullmatch(rf"(.+?)\s+(?:{_UNIT}\.?\s*)?(\d+[a-z]*)(?:\.\d+)+", reading, re.IGNORECASE)
        if dotted and _named_without_dots(dotted.group(1)):
            out.append(f"{dotted.group(1)} {dotted.group(2)}")
    return list(dict.fromkeys(out))


def _named_without_dots(name: str) -> bool:
    return any(_named(item.code, name) for item in jurisdictions.all_jurisdictions() if not item.decimal_numbers)


# PIPEDA's Schedule 1 is cited by its clause alone ('PIPEDA 4.3'), also as 'principle 3' or
# '1.4.3' (Schedule 1, clause 4.3). A section of the Act with the same number wins ('4.1').
_PRINCIPLE = re.compile(
    r"^pipeda\s+(?:(?:schedule|sch\.?)\s*1\s+)?(?:principle\s+(?P<principle>\d{1,2})|"
    r"(?:(?:principle|clause|s|sec(?:tion)?)\.?\s*)?(?:1\.)?4\.(?P<clause>\d{1,2})(?:\.\d+)*)$",
    re.IGNORECASE)


def _cite_principle(text: str) -> Named | None:
    found = _PRINCIPLE.match(text)
    if found is None:
        return None
    number = int(found.group("principle") or found.group("clause"))
    return _fetch("CA", "P-8.6-sch1", f"4d{number}")


def _cite_stored(text: str) -> Named | None:
    native, _, article = text.rpartition(" ")
    listed = jurisdictions.instrument(native) if native else None
    return _fetch(listed.jurisdiction, native, article) if listed is not None else None


def _cite_typed(text: str) -> Named | None:
    """The held article a typed citation names. Jurisdictions are tried in their registry
    cite_priority; the first that recognises the name answers, even with a miss, so a name
    is never re-read as another jurisdiction's (AMLA 5 is the EU regulation or nothing)."""
    for item in jurisdictions.all_jurisdictions():
        parsed = _PARSERS[item.id_style](item.code, text)
        if parsed is None:
            continue
        native, article = parsed
        listed = jurisdictions.instrument(native, item.code)
        if listed is not None and listed.link_only:
            return link_only_item(listed, article)
        return _fetch(item.code, native, article) or _fetch_range(item.code, native, article)
    return None


def link_only_item(listed: jurisdictions.Instrument, article: str = "") -> Named:
    """A free card for an instrument whose text is not held: title and official link only."""
    title = listed.extra.get("title") or listed.title_en or listed.short_name
    return Named(jurisdiction=listed.jurisdiction, instrument_id=listed.native_id, title=title, article=article,
                 heading="", text="", text_date="", url=listed.official_url, score=0, link_only=True)


def from_document(text: str) -> Result:
    con = connect()
    try:
        return name_articles(con, text)
    finally:
        con.close()


def render_named(item: Named) -> str:
    ident = jurisdictions.id_label(item.jurisdiction, item.instrument_id)
    if item.link_only:
        return "\n".join([item.title, ident, *([item.url] if item.url else []), "", jurisdictions.LINK_ONLY_NOTE])
    label = jurisdictions.article_label(item.jurisdiction, item.article, item.instrument_id)
    lines = [
        language_line(item),
        item.title,
        f"{label} — {_heading(item)}".strip(" —"),
        ident,
        f"Date: {item.text_date or 'not stored'}",
    ]
    if item.url:
        lines.append(item.url)
    if item.eli and item.eli != item.url:
        lines.append(item.eli)
    notice = source_notice(item.jurisdiction, item.instrument_id)
    if notice:
        lines.extend(["", notice])
    lines.extend(["", _quote(item.text)])
    return "\n".join(lines)


def language_line(item: Named) -> str:
    """'<Country> text in <Language> (official language version)' or '(unofficial translation)'."""
    language = item.language or jurisdictions.default_language(item.jurisdiction)
    return jurisdictions.top_line(item.jurisdiction, language)


def _heading(item: Named) -> str:
    return heading_of(item)


def heading_of(item: Named) -> str:
    """The article's heading, whole. A registry heading_style of repair_from_text reads a
    heading back from the article text where the corpus cut it at a quote mark ("Right to
    erasure ("); as_printed shows it as the source prints it (Fedlex: Art. 49 let. a PublV)."""
    found = jurisdictions.get(item.jurisdiction)
    if found is not None and found.heading_style == "repair_from_text":
        return repair_eu_heading(item.heading, item.text)
    return " ".join((item.heading or "").split())


def repair_eu_heading(raw_heading: str, text: str) -> str:
    """The lcg corpus cuts some EU headings at a quote mark ("Right to erasure ("); the
    whole heading is read back from the article text, which repeats it."""
    heading = " ".join((raw_heading or "").split())
    match = re.match(r"Article\s+\S+\s+(.*?)(?:\s+1\.\s|\s+\(1\)\s|$)", " ".join(text.split()))
    lead = match.group(1).strip() if match else ""
    if lead and len(lead) <= 200 and (not heading or heading.endswith("(") or len(lead) > len(heading) + 3):
        heading = lead
    heading = re.sub(r"\(\s+", "(", heading)
    heading = re.sub(r"\s+\)", ")", heading)
    heading = heading.replace("‘", "").replace("’", "").replace("'", "")
    if heading.count("(") > heading.count(")"):
        heading = heading.rstrip(" (")
    return heading


def _quote(text: str, limit: int = 1200) -> str:
    if len(text) <= limit:
        return text
    cut = text.rfind(". ", 0, limit)
    if cut < 400:
        cut = limit
    return text[: cut + 1].rstrip() + " ..."


def render_result(result: Result) -> str:
    if not result.named:
        return "No article in the pack was close enough to name."
    parts = [render_named(item) for item in result.named]
    if result.unnamed:
        parts.append("Not named:\n" + "\n".join(f"- {line}" for line in result.unnamed))
    parts.append(DISCLAIMER)
    return "\n\n".join(parts)


def _fetch(jurisdiction: str, instrument_id: str, article: str) -> Named | None:
    con = connect()
    try:
        row = con.execute(
            article_select(con) + " where jurisdiction = ? and instrument_id = ? and article = ? limit 1",
            (jurisdiction, instrument_id, article),
        ).fetchone()
    finally:
        con.close()
    if row is None:
        return None
    return named_from_row(row, 0)


def _fetch_range(jurisdiction: str, instrument_id: str, article: str) -> Named | None:
    """A number inside an article the source prints as a range: 6362 Art. 147 is the card
    'Madde 146–149'."""
    con = connect()
    try:
        rows = con.execute(
            article_select(con) + " where jurisdiction = ? and instrument_id = ? and article like '%\\_%' escape '\\'",
            (jurisdiction, instrument_id),
        ).fetchall()
    finally:
        con.close()
    row = next((row for row in rows if covers(row[3], article)), None)
    return named_from_row(row, 0) if row else None


def notes_for(item: Named) -> list[tuple[str, str]]:
    """The footnotes printed with the article, as (number, text), in the item's language.
    Empty for a pack without footnotes (v1, or a source that has none)."""
    con = connect()
    try:
        found = _expression_of(con, item, item.language)
        if found is None:
            return []
        expr, article_eid = found
        return [
            (num, text)
            for num, text in con.execute(
                "select num, text from provisions where expr_uri = ? and parent_eid = ? "
                "and instr(eid, '__note_') > 0 order by sort_key",
                (expr, article_eid),
            )
        ]
    finally:
        con.close()


def translation_of(item: Named, language: str) -> Named | None:
    """The same article in another expression of the same version (Fedlex's English
    translation), or None when the pack holds none."""
    con = connect()
    try:
        found = _expression_of(con, item, language)
        if found is None:
            return None
        expr, article_eid = found
        row = con.execute(
            "select p.heading, p.text, p.as_of, e.source_url, e.eli from provisions p "
            "join expressions e on e.expr_uri = p.expr_uri where p.expr_uri = ? and p.eid = ?",
            (expr, article_eid),
        ).fetchone()
    finally:
        con.close()
    if row is None:
        return None
    heading, text, as_of, source_url, eli = row
    found = jurisdictions.get(item.jurisdiction)
    anchored = found is not None and found.anchor_urls
    url = f"{source_url}#{article_eid}" if anchored and source_url else source_url
    return replace(item, heading=heading, text=text, text_date=as_of, url=url, language=language, eli=eli or "")


def _expression_of(con, item: Named, language: str) -> tuple[str, str] | None:
    """(expression URI, article eId) for the item's article in `language`, same version
    as the articles view shows. None for a v1 pack."""
    if con.execute("select 1 from sqlite_master where name = 'provisions'").fetchone() is None:
        return None
    row = con.execute(
        "select p.eid, e.work_uri, e.version_date, e.expr_uri, e.language from articles a "
        "join provisions p on p.id = a.id join expressions e on e.expr_uri = p.expr_uri "
        "where a.jurisdiction = ? and a.instrument_id = ? and a.article = ? limit 1",
        (item.jurisdiction, item.instrument_id, item.article),
    ).fetchone()
    if row is None:
        return None
    article_eid, work, version, expr, shown = row
    if language and language != shown:
        other = con.execute(
            "select expr_uri from expressions where work_uri = ? and language = ? and version_date = ?",
            (work, language, version),
        ).fetchone()
        if other is None:
            return None
        expr = other[0]
    return expr, article_eid


def _sr(token: str) -> str | None:
    raw = token.strip().upper().replace("SR", "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)*", raw):
        return raw
    return None
