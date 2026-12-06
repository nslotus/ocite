"""Same topic, other jurisdiction: read from the concepts (citebot/concepts.py).

The old EU-CH pairs (crosswalk.json) were migrated into concept_members.json; the file
is kept as citebot/fixtures/crosswalk_v1.json for the parity test. A reply names the
articles filed under the same topic and quotes their notes. It never says the laws are
equivalent, that one is stricter, or that one satisfies the other.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from citebot import concepts, jurisdictions
from citebot.match import Named, _rows, named_from_row

_LABELS = {
    ("EU", "32016R0679"): "GDPR",
    ("CH", "235.1"): "FADP",
    ("EU", "32015L0849"): "AMLD",
    ("CH", "955.0"): "GwG",
    ("EU", "32014L0065"): "MiFID II",
    ("CH", "950.1"): "FIDLEG",
    ("EU", "32023R1114"): "MiCA",
    ("EU", "32022R0858"): "DLT Pilot Regime",
    ("EU", "32015L2366"): "PSD2",
    ("EU", "32009L0110"): "EMD2",
    ("EU", "32023R1113"): "TFR",
    ("EU", "32024R1624"): "AMLR",
    ("CH", "954.1"): "FINIG",
    ("CH", "952.0"): "BankG",
    ("CH", "958.1"): "FinfraG",
    ("CH", "220"): "OR",
    ("CH", "955.033.0"): "GwV-FINMA",
    ("CH", "955.3"): "TJPG",
}

NOT_A_COMPARISON = (
    "Listed because they are filed under the same topic. This does not compare the laws: "
    "each article is the text of its own law."
)


@dataclass(frozen=True)
class Equivalent:
    text: str
    hits: list[Named]
    mapped: bool


def equivalent_for(con: sqlite3.Connection, item: Named) -> Equivalent:
    """Articles filed under the same concept in another jurisdiction, verified first."""
    found = _unique(concepts.links(con, item.jurisdiction, item.instrument_id, item.article))
    if not found:
        return _suggestions(con, item, "No article in another jurisdiction is filed under the same topic as this one.")
    codes = []
    for link in found:
        code = concepts.display_code(link.target.jurisdiction)
        if code not in codes:
            codes.append(code)
    head = [f"Same topic elsewhere: {' · '.join(codes)}", f"Topic: {_topics(found)}."]
    article_links = [link for link in found if link.target.eid]
    act_links = [link for link in found if not link.target.eid]
    if not article_links:
        # Filed there for whole acts, not for an article.
        lines = head + ["Filed there for the whole act, not for an article:"]
        lines += [_line(link) for link in act_links]
        return _suggestions(con, item, "\n".join(lines))
    lines = head + [NOT_A_COMPARISON, ""]
    hits: list[Named] = []
    for link in article_links:
        lines.append(_line(link))
        target = link.target
        held = _held(con, target.jurisdiction, target.native_id, target.article)
        if held is not None:
            hits.append(held)
    if act_links:
        lines.append("Also filed under this topic as whole acts, not articles: "
                     + ", ".join(_name(link.target) for link in act_links) + ".")
    return Equivalent("\n".join(lines), hits, True)


def _unique(found: list[concepts.Link]) -> list[concepts.Link]:
    """One line per target; links come verified first, so a verified one wins."""
    seen: set[tuple[str, str]] = set()
    out = []
    for link in found:
        key = (link.target.work_uri, link.target.eid)
        if key not in seen:
            seen.add(key)
            out.append(link)
    return out


def _topics(found: list[concepts.Link]) -> str:
    labels: list[str] = []
    for link in found:
        if link.concept.label not in labels:
            labels.append(link.concept.label)
    return "; ".join(labels)


def _line(link: concepts.Link) -> str:
    mark = " — verified." if link.status == "verified" else " (unverified match)."
    return f"{_name(link.target)}{mark} {link.note}".rstrip()


_UNITS = {"sec": "Section", "reg": "Regulation", "rule": "Rule"}


def _name(member: concepts.Member) -> str:
    kind, _sep, number = member.eid.partition("_")
    if kind in _UNITS and "__" not in member.eid:
        return f"{_label(member.jurisdiction, member.native_id)} {_UNITS[kind]} {number}"
    return _label(member.jurisdiction, member.native_id, member.article)


def _suggestions(con: sqlite3.Connection, item: Named, lead: str) -> Equivalent:
    """Nothing filed at article level. The caller adds suggestions only after Jev's same-subject check."""
    lines = [
        lead,
        "Any lines below are suggestions on the same subject, not filed under a topic. "
        "Each article is the text of its own law.",
    ]
    return Equivalent("\n".join(lines), [], False)


def _held(con: sqlite3.Connection, jurisdiction: str, instrument: str, article: str) -> Named | None:
    for row in _rows(con, include_repealed=True):
        if row[0] == jurisdiction and row[1] == instrument and row[3] == article:
            return named_from_row(row, 0)
    return None


def _label(jurisdiction: str, instrument: str, article: str = "") -> str:
    name = _LABELS.get((jurisdiction, instrument)) or jurisdictions.short_names().get(instrument, instrument)
    if jurisdiction == "CH":
        ident, art = f"SR {instrument}", f"Art. {article}"
    elif jurisdiction == "EU":
        ident, art = f"CELEX {instrument}", f"Article {article}"
    else:
        ident = jurisdictions.id_label(jurisdiction, instrument)
        art = jurisdictions.article_label(jurisdiction, article, instrument) if article else ""
    return f"{name} ({ident}) {art}" if article else f"{name} ({ident})"
