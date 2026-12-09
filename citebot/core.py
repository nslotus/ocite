"""Transport-independent calls. Telegram, HTTP, and MCP all use these."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from citebot.lookup import DISCLAIMER, cite, from_document, render_named, render_result
from citebot.match import Named, Result, is_free, is_repealed, search_articles
from citebot.pack import MAX_TEXTS_PER_REPLY, connect
from citebot.pricing import quote_micro
from citebot.sources import attribution, source_notice
from citebot.travel_door import TripReply
from citebot.travel_door import answer as trip_answer

COMPARE_NOTE = (
    "These articles were retrieved separately. A Swiss article is not an EU equivalent. "
    "No EU–Swiss crosswalk is applied."
)


@dataclass(frozen=True)
class Compare:
    eu: Named | None
    ch: Named | None
    note: str = COMPARE_NOTE

    @property
    def both(self) -> bool:
        return self.eu is not None and self.ch is not None


def cite_query(text: str) -> Named | None:
    return cite(text)


def cite_article(instrument: str, article: str) -> Named | None:
    return cite(f"{instrument} {article}")


@dataclass(frozen=True)
class Scope:
    """Which jurisdictions a search may use. held None: no filter. held []: only countries that
    are not held yet were named, so nothing is searched."""

    held: list[str] | None
    not_held: list


def search_scope(question: str, codes=None) -> Scope:
    """An explicit list (Telegram /in uk,sg; the API's and MCP's jurisdictions) wins; otherwise
    the countries the question names ("in Singapore", "UK", "FCA"). Unknown codes count as not
    held yet. A question naming an EU member state searches EU law too, which applies there; an
    explicit list is taken as written."""
    from citebot import jurisdictions

    if codes:
        raw = codes if isinstance(codes, (list, tuple)) else [part for part in str(codes).replace(";", ",").replace(" ", ",").split(",")]
        raw = [str(part).strip() for part in raw if str(part).strip()]
        named = jurisdictions.parse_codes(raw)
        known = {code for country in named for code in (country.code, *country.codes)}
        unknown = [jurisdictions.Country(part.upper(), part.upper(), False, (), (), ()) for part in raw
                   if part.upper() not in known]
        countries = named + unknown
    else:
        countries = jurisdictions.detect(question)
    if not countries:
        return Scope(held=None, not_held=[])
    # Held means this pack offers its articles now: a registry file is not enough (no rows in
    # the pack, or a licence that is not sold outside demo mode).
    offered = offered_jurisdictions()
    held = [c for c in countries if c.held and c.code in offered]
    searched = [c.code for c in held]
    if not codes and "EU" in offered and "EU" not in searched and any(
            getattr(jurisdictions.get(code), "eu_member", False) for code in searched):
        searched.append("EU")
    return Scope(held=searched, not_held=[c for c in countries if c not in held])


def offered_jurisdictions() -> set[str]:
    """Upper-case codes the current pack shows articles for (after the sales filter), plus
    any with a link-only instrument, which is offered as a free card."""
    import os

    from citebot import jurisdictions
    from citebot.pack import demo_mode, pack_path

    links = {inst.jurisdiction for inst in jurisdictions.instruments() if inst.link_only}
    path = pack_path()
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return links
    return _offered(str(path), stamp, demo_mode()) | links


@lru_cache(maxsize=8)
def _offered(path: str, _stamp: int, _demo: bool) -> set[str]:
    import sqlite3
    from pathlib import Path

    from citebot.pack import article_select

    try:
        con = connect(Path(path))
    except sqlite3.OperationalError:
        return set()
    try:
        return {row[0] for row in con.execute(f"select distinct jurisdiction from ({article_select(con)})")}
    except sqlite3.OperationalError:
        return set()
    finally:
        con.close()


def not_held_text(countries) -> str:
    """'United Kingdom and Singapore law is not held yet.' Empty when nothing is missing."""
    names = [country.name for country in countries]
    if not names:
        return ""
    shown = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"{shown} law is not held yet."


def search_answering(query: str, limit: int = 5, jurisdictions: list[str] | None = None) -> list[Named]:
    """Held articles that Jev judges to answer `query`, limited to `jurisdictions` when given.
    Fails closed: no Jev, no hits.

    Anything priced or charged on a plain-language query goes through here.
    """
    from citebot.relevance import find

    if jurisdictions == []:
        return []
    bounded = max(1, min(int(limit), 8))
    con = connect()
    try:
        found = (find(con, query, limit=bounded) if jurisdictions is None
                 else find(con, query, limit=bounded, jurisdictions=jurisdictions))
    finally:
        con.close()
    return found or []


def scoped_search(query: str, limit: int = 5, codes=None) -> tuple[list[Named], Scope]:
    """search_answering with the country filter applied, and the scope used (for the reply)."""
    scope = search_scope(query, codes)
    return search_answering(query, limit, scope.held), scope


def search(query: str, limit: int = 5) -> list[Named]:
    bounded = max(1, min(int(limit), 20))
    con = connect()
    try:
        return search_articles(con, query, bounded)
    finally:
        con.close()


def one_line(item: Named) -> str:
    heading = " ".join((item.heading or "").split())
    if heading:
        return heading[:180]
    flat = " ".join(item.text.split())
    stop = flat.find(". ")
    if 40 <= stop <= 180:
        return flat[: stop + 1]
    return flat[:180]


def preview_dict(item: Named) -> dict:
    shown = article_dict(item)
    shown.pop("text", None)
    shown["preview"] = shown.get("note", "") if item.link_only else one_line(item)
    return shown


def match_text(text: str) -> Result:
    # Never more full texts in one reply than MAX_TEXTS_PER_REPLY: no route is a bulk export.
    found = from_document(text)
    return Result(named=found.named[:MAX_TEXTS_PER_REPLY], unnamed=found.unnamed)


def trip(text: str) -> TripReply:
    return trip_answer(text)


def compare(query: str = "", eu: str = "", ch: str = "") -> Compare:
    if eu or ch:
        return Compare(cite(eu) if eu else None, cite(ch) if ch else None)
    found = search_answering(query, limit=8)
    eu_hit = next((item for item in found if item.jurisdiction == "EU"), None)
    ch_hit = next((item for item in found if item.jurisdiction == "CH"), None)
    return Compare(eu_hit, ch_hit)


def price_kind_compare(found: Compare) -> str | None:
    # A repealed article or a link-only card is free, so it does not make a comparison a sale.
    eu, ch = _priced(found.eu), _priced(found.ch)
    if eu and ch:
        return "compare"
    if eu or ch:
        return "cite"
    return None


def _priced(item: Named | None) -> bool:
    return item is not None and not is_free(item)


def price_kind_cite(item: Named | None) -> str | None:
    """'cite' for a held article with text; None (free) for a miss, a repealed article or a
    link-only card."""
    return "cite" if _priced(item) else None


def article_dict(item: Named) -> dict:
    from citebot import jurisdictions
    from citebot.lookup import language_line

    if item.link_only:
        return link_only_dict(item)
    language = item.language or jurisdictions.default_language(item.jurisdiction)
    return {
        # First, so a client that prints fields in order shows which text this is before the text.
        "language_note": language_line(item),
        "label": jurisdictions.article_label(item.jurisdiction, item.article, item.instrument_id),
        "jurisdiction": item.jurisdiction,
        "instrument": item.title,
        "instrument_id": item.instrument_id,
        "article": item.article,
        "heading": item.heading,
        "text": item.text,
        "repealed": is_repealed(item),
        "language": language,
        "version_date": item.text_date,
        "url": item.url or None,
        "eli": item.eli or None,
        "source_notice": source_notice(item.jurisdiction, item.instrument_id),
        "attribution": attribution(item.jurisdiction, item.instrument_id),
        "disclaimer": DISCLAIMER,
    }


def link_only_dict(item: Named) -> dict:
    """A link-only instrument: title and official link, no text. Never priced."""
    from citebot.jurisdictions import LINK_ONLY_NOTE

    return {
        "jurisdiction": item.jurisdiction,
        "instrument": item.title,
        "instrument_id": item.instrument_id,
        "link_only": True,
        "text_held": False,
        "note": LINK_ONLY_NOTE,
        "url": item.url or None,
        "disclaimer": DISCLAIMER,
    }


def quote(kind: str) -> int:
    return quote_micro(kind)


__all__ = [
    "DISCLAIMER",
    "COMPARE_NOTE",
    "Compare",
    "article_dict",
    "cite_article",
    "cite_query",
    "compare",
    "match_text",
    "price_kind_compare",
    "preview_dict",
    "one_line",
    "quote",
    "render_named",
    "render_result",
    "search",
    "trip",
]
