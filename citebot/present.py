"""Telegram layout for previews and paid replies. Output is Telegram HTML.

Every piece of law text is escaped. Tags are only the ones written here.
"""

from __future__ import annotations

import re
from html import escape as _escape

from citebot import jurisdictions
from citebot.aliases import SHORT
from citebot.lookup import heading_of, language_line
from citebot.match import Named
from citebot.sources import source_notice

def escape(text: str, quote: bool = False) -> str:
    """Escape < > & for Telegram HTML; quotes only inside attributes."""
    return _escape(text, quote=quote)


FOOTER = "This names the article on file. It is not a compliance opinion."
# The button that opens a held unofficial translation (Fedlex's English for Swiss acts).
ENGLISH_TOP = "English (unofficial translation)"
NOTES_LABEL = "Footnotes"
# Footnotes go on the paid card only while card and notes stay well under Telegram's 4096.
CARD_NOTES_LIMIT = 1500
EXCERPT = 1400

_MONTHS_DE = {
    "januar": "January", "februar": "February", "märz": "March", "maerz": "March", "april": "April",
    "mai": "May", "juni": "June", "juli": "July", "august": "August", "september": "September",
    "oktober": "October", "november": "November", "dezember": "December",
}
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December"]


def short_name(item: Named) -> str:
    return SHORT.get(item.instrument_id, item.instrument_id)


def article_label(item: Named) -> str:
    return jurisdictions.article_label(item.jurisdiction, item.article, item.instrument_id)


def flag(code: str) -> str:
    """The flag emoji for a jurisdiction code (EU, CH, TR); "" for a code that has none.
    A marker beside our own heading line, never part of the law text."""
    code = {"UK": "GB"}.get(code, code)
    if len(code) != 2 or not code.isascii() or not code.isalpha() or not code.isupper():
        return ""
    return "".join(chr(0x1F1E6 + ord(letter) - ord("A")) for letter in code)


def header(item: Named) -> str:
    """🇪🇺 <b>GDPR · Article 17 — Right to erasure (right to be forgotten)</b>"""
    heading = heading_of(item)
    text = f"{short_name(item)} · {article_label(item)}"
    if heading:
        text += f" — {heading}"
    mark = flag(item.jurisdiction)
    return (f"{mark} " if mark else "") + f"<b>{escape(text)}</b>"


def official_line(item: Named, link: bool = True) -> str:
    """Regulation (EU) 2016/679 · 4 May 2016 · EUR-Lex"""
    parts = [escape(official_title(item))]
    when = nice_date(item.text_date)
    if when:
        parts.append(escape(when))
    if link and item.url:
        source = jurisdictions.source_name(item.jurisdiction)
        parts.append(f'<a href="{escape(item.url, quote=True)}">{source}</a>')
    return " · ".join(parts)


def official_title(item: Named) -> str:
    return jurisdictions.official_title(item.jurisdiction, item.title, item.instrument_id)


def lead(item: Named) -> str:
    """One plain line saying what this is, without judging anything (registry lead template)."""
    found = jurisdictions.get(item.jurisdiction)
    if found is None:
        return f"This is {short_name(item)} {article_label(item)}."
    listed = jurisdictions.instrument(item.instrument_id, item.jurisdiction)
    values = {"heading": heading_of(item), "label": article_label(item), "short": short_name(item),
              "act": listed.act_name if listed else item.title}
    template = found.lead if ("{heading}" not in found.lead or values["heading"]) else found.lead_fallback
    return template.format(**values)


def nice_date(raw: str) -> str:
    raw = (raw or "").strip()
    found = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if found:
        year, month, day = found.groups()
        return f"{int(day)} {_MONTHS[int(month) - 1]} {year}"
    found = re.fullmatch(r"(\d{1,2})\.\s*([A-Za-zäÄ]+)\s+(\d{4})", raw)
    if found:
        day, month, year = found.groups()
        name = _MONTHS_DE.get(month.lower())
        if name:
            return f"{int(day)} {name} {year}"
    return raw


def body_text(item: Named) -> str:
    """The article text with numbered paragraphs and (a)/(b) points on their own lines. Plain.
    The registry's body_style picks the layout; no style adds, removes or changes a word,
    except that eurlex drops the 'Article N Heading' the text repeats above the card."""
    found = jurisdictions.get(item.jurisdiction)
    style = _BODY_STYLES.get(found.body_style if found else "", _fedlex_body)
    return style(item)


def _eurlex_body(item: Named) -> str:
    text = " ".join(item.text.split())
    text = re.sub(r"^Article\s+\S+\s+", "", text)
    heading = heading_of(item)
    if heading:
        plain = re.sub(r"[^\w]+", "", heading).lower()
        # Drop the heading the text repeats at its start, however it was punctuated.
        for end in range(min(len(text), len(heading) + 20), 0, -1):
            if re.sub(r"[^\w]+", "", text[:end]).lower() == plain:
                text = text[end:].lstrip(" .")
                break
    # A paragraph number starts a line only right after a sentence ends.
    text = re.sub(r"(?<=[.;:])\s+(?=\d{1,2}\.\s+[A-Z(‘'])", "\n\n", text)
    # A point starts a line only after ";" or ":", so "point (a) of Article 6(1)" stays put.
    text = re.sub(r"(?<=[;:])\s+(?=\((?:[a-z]{1,2}|[ivx]{1,5})\)\s)", "\n", text)
    return text.strip()


def _fedlex_body(item: Named) -> str:
    # Swiss text is shown as Fedlex prints it (Art. 49 let. a PublV: the content may not
    # be modified). Footnote numbers ("a.118", "für:117") and chapter titles stay, and no
    # word is added or removed. Only line breaks are inserted, before a paragraph number
    # right after a sentence ends and before a point letter after ";" or ":".
    text = " ".join(item.text.split())
    text = re.sub(r"(?<=[.;:])\s+(?=\d{1,2}(?:bis|ter|quater)?\s+[A-ZÄÖÜ])", "\n\n", text)
    text = re.sub(r"([;:]\d{0,3})\s+(?=[a-z]{1,3}\.\d{0,3}\s)", r"\1\n", text)
    text = re.sub(r"([;:]\d{0,3})\s+(?=[a-z](?:bis|ter|quater)\.\d{0,3}\s)", r"\1\n", text)
    return text.strip()


def _mevzuat_body(item: Named) -> str:
    return turkish_body(item.text)


def turkish_body(raw: str) -> str:
    """Turkish text as mevzuat.gov.tr prints it. No word is changed and nothing is translated.
    The PDF's line wraps are joined; a line still starts at a paragraph "(2)" and at a
    point "a)", "ç)" as in the source."""
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    out: list[str] = []
    for line in lines:
        if not line:
            continue
        starts = re.match(r"^(?:\(\d+\)|[a-zçğıöşü]{1,2}\)|MADDE\s|EK MADDE\s|GEÇİCİ MADDE\s)", line)
        if out and not starts:
            out[-1] += " " + line
        else:
            out.append(line)
    return "\n".join(out).strip()


def excerpt(text: str, limit: int = EXCERPT) -> tuple[str, bool]:
    """Cut at a paragraph, else a sentence, before `limit`. Returns (text, was_cut)."""
    if len(text) <= limit:
        return text, False
    cut = text.rfind("\n", 0, limit)
    if cut < limit // 2:
        cut = text.rfind(". ", 0, limit)
        cut = cut + 1 if cut >= limit // 2 else limit
    return text[:cut].rstrip() + " …", True


def _lines_body(item: Named) -> str:
    """Text whose paragraphs already sit on their own lines (UK): only spacing within a line is tidied."""
    lines = [" ".join(line.split()) for line in item.text.splitlines()]
    return chr(10).join(line for line in lines if line).strip()


_BODY_STYLES = {"eurlex": _eurlex_body, "fedlex": _fedlex_body, "mevzuat": _mevzuat_body, "lines": _lines_body}


def footer_notice(item: Named) -> str:
    """The notice and attribution the text's licence requires, from the pack's licences table."""
    return source_notice(item.jurisdiction, item.instrument_id)


def top_line(item: Named) -> str:
    """Which text this is: '<Country> text in <Language> (official language version)', or
    '(unofficial translation)' for a held translation such as Fedlex's English."""
    return language_line(item)


def notes_lines(notes: list[tuple[str, str]] | tuple = ()) -> list[str]:
    """Footnotes as Fedlex prints them, number then text, each on its own line. Plain."""
    return [f"{num} {' '.join(text.split())}".strip() for num, text in notes]


REPEALED_LABEL = "Repealed — no current text"


def repealed_card(item: Named, notes: list[tuple[str, str]] | tuple = ()) -> str:
    """A repealed article, free: what Fedlex prints, its number and the footnote saying
    by what and since when it was repealed."""
    lines = []
    if top_line(item):
        lines.append(f"<i>{escape(top_line(item))}</i>")
    lines.append(f"<b>{escape(REPEALED_LABEL)}</b>")
    lines.append(header(item))
    lines.append(official_line(item))
    shown = notes_lines(notes)
    if shown:
        lines.append("")
        lines.append(f"<i>{escape(NOTES_LABEL)}</i>")
        lines.extend(escape(line) for line in shown)
    lines.append("")
    lines.append(f"<i>{escape(footer_notice(item))}</i>")
    lines.append(escape(FOOTER))
    return "\n".join(lines)


def paid_card(item: Named, notes: list[tuple[str, str]] | tuple = ()) -> str:
    """The paid reply for one article: excerpt, with the full text one button away.
    Footnotes are shown under the article when they fit; otherwise under the full text."""
    lines = []
    if top_line(item):
        lines.append(f"<i>{escape(top_line(item))}</i>")
    lines.append(escape(lead(item)))
    lines.append(header(item))
    lines.append(official_line(item))
    lines.append("")
    text, cut = excerpt(body_text(item))
    if text:
        lines.append(escape(text))
    if cut:
        lines.append("")
        lines.append("<i>Excerpt. Tap Show full text for the whole article.</i>")
    shown = notes_lines(notes)
    if shown and len("\n".join(shown)) <= CARD_NOTES_LIMIT:
        lines.append("")
        lines.append(f"<i>{escape(NOTES_LABEL)}</i>")
        lines.extend(escape(line) for line in shown)
    elif shown:
        lines.append("")
        lines.append(f"<i>{escape(NOTES_LABEL)}: tap Show full text.</i>")
    lines.append("")
    lines.append(f"<i>{escape(footer_notice(item))}</i>")
    lines.append(escape(FOOTER))
    return "\n".join(lines)


def full_text_chunks(item: Named, size: int = 3800, notes: list[tuple[str, str]] | tuple = ()) -> list[str]:
    """The whole article for a paid reader, footnotes under it and the licence's notice last,
    split for Telegram's 4096-character limit (the notice goes on its own chunk if it does
    not fit on the last one)."""
    head = (f"<i>{escape(top_line(item))}</i>\n" if top_line(item) else "") + header(item) + "\n"
    pieces = [escape(paragraph) + "\n" for paragraph in body_text(item).split("\n")]
    if notes:
        pieces.append(f"\n<i>{escape(NOTES_LABEL)}</i>\n")
        pieces.extend(escape(line) + "\n" for line in notes_lines(notes))
    if footer_notice(item):
        pieces.append(f"\n<i>{escape(footer_notice(item))}</i>\n")
    chunks: list[str] = []
    current = head
    for piece in pieces:
        while len(piece) > size:
            if current.strip():
                chunks.append(current.rstrip())
                current = ""
            chunks.append(piece[:size])
            piece = piece[size:]
        if len(current) + len(piece) > size:
            chunks.append(current.rstrip())
            current = ""
        current += piece
    if current.strip():
        chunks.append(current.rstrip())
    return chunks


TRIP_PREVIEW = "Travel register entries that match this trip. The preview is free; the full answer is paid."
TRIP_FOOTER = "This names the register entry. It is not a finding that the trip is allowed."


def trip_preview(entries: tuple[dict, ...], route: str) -> str:
    """Free preview of a travel-register answer: which rules, from where, how well
    checked, what they are about. Never what they require or allow."""
    lines = [escape(TRIP_PREVIEW)]
    if route:
        lines.append(escape(f"Route: {route}"))
    for index, entry in enumerate(entries[:4], start=1):
        lines.append("")
        title = f"{entry['jurisdiction']} · {entry['name']}" if entry.get("jurisdiction") else entry["name"]
        lines.append(f"{index}. <b>{escape(title)}</b>")
        status = entry.get("status") or ""
        if status.startswith("verified "):
            status = "verified " + nice_date(status[len("verified "):])
        details = [part for part in (entry.get("source"), status, entry.get("scope")) if part]
        lines.append(escape(" · ".join(details)))
        lines.append(escape(entry.get("covers") or ""))
    lines.append("")
    lines.append(escape(TRIP_FOOTER))
    return "\n".join(lines)


TRIP_FOOTER_PAID = "This is the register entry, with its verification status. It is not a finding that the trip is allowed."


def trip_card(reply) -> str:
    """The paid travel-register answer, in the same card layout as a paid article."""
    lines = [escape("This is the travel register entry for this trip.")]
    route = reply.route or "this trip"
    lines.append(f"<b>{escape('Travel register · ' + route)}</b>")
    meta = []
    if reply.read_from:
        meta.append(f'Read from: "{reply.read_from}"')
    when = nice_date(getattr(reply, "on_date", ""))
    if when:
        meta.append(f"checked for {when}")
    if meta:
        lines.append(escape(" · ".join(meta)))
    if getattr(reply, "note", ""):
        lines.append(f"<i>{escape(reply.note)}</i>")
    for entry in reply.entries:
        lines.append("")
        title = f"{entry['jurisdiction']} · {entry['name']}" if entry.get("jurisdiction") else entry["name"]
        lines.append(f"<b>{escape(title)}</b>")
        status = entry.get("status") or ""
        if status.startswith("verified "):
            status = "verified " + nice_date(status[len("verified "):])
        source = " · ".join(part for part in (entry.get("source"), status) if part)
        if source:
            lines.append(escape(source))
        lines.append(f"<i>{escape(entry.get('label') or '')}</i>")
        for detail in entry.get("details") or []:
            lines.append(escape(detail))
    lines.append("")
    lines.append(escape(TRIP_FOOTER_PAID))
    return "\n".join(lines)


def documents_card(named: list[Named], unnamed: list[str]) -> str:
    """The paid reply to an uploaded document: each named article as a card section,
    one footer for the whole reply."""
    # One language line per kind of text in the reply, first, as on every card.
    languages = list(dict.fromkeys(top_line(item) for item in named if top_line(item)))
    lines = [f"<i>{escape(line)}</i>" for line in languages]
    lines.append(escape("These are the articles on file closest to your document."))
    for item in named:
        lines.append("")
        lines.append(header(item))
        lines.append(official_line(item))
        text, _cut = excerpt(body_text(item), 900)
        lines.append(escape(text))
    if unnamed:
        lines.append("")
        lines.append("<b>Not named</b>")
        lines.extend(escape(f"• {line}") for line in unnamed)
    lines.append("")
    notices = {footer_notice(item) for item in named}
    lines.extend(f"<i>{escape(notice)}</i>" for notice in sorted(notices))
    lines.append(escape(FOOTER + " It is not a finding that the document complies."))
    return "\n".join(lines)


def short_address(address: str) -> str:
    """0x3aAa6b…DA7E5 -> 0x3aAa…A7E5"""
    return address if len(address) <= 14 else f"{address[:6]}…{address[-4:]}"


# A teaser, short enough to stop before the rule itself in a long first sentence.
SNIPPET_LIMIT = 80
SNIPPET_MIN = 40
SNIPPET_MAX_HITS = 3
# Text that is sold and may be quoted. Turkish text is not sold, so it is never quoted free.
SNIPPET_JURISDICTIONS = {"EU", "CH"}


def snippet(item: Named) -> str:
    """The opening of an article for the free preview: its first sentence, never more than a
    third of the article, cut at a word and marked "…". No word is changed. "" for a short
    article, which a snippet would largely give away."""
    if item.link_only or item.jurisdiction not in SNIPPET_JURISDICTIONS:
        return ""
    text = " ".join(body_text(item).split())
    limit = min(SNIPPET_LIMIT, len(text) // 3)
    if limit < SNIPPET_MIN:
        return ""
    end = re.compile(r"(?<=[.;:])\s").search(text, SNIPPET_MIN)
    if end and end.start() <= limit:
        return text[: end.start()] + " …"
    cut = text.rfind(" ", 0, limit + 1)
    return text[:cut].rstrip() + " …" if cut >= SNIPPET_MIN // 2 else ""


def preview_block(index: int, item: Named, quoted: bool = True) -> str:
    """One numbered preview entry. Free: the heading and, when quoted, the opening words."""
    if item.link_only:
        return f"{index}. " + link_only_card(item)
    lines = [f"{index}. {header(item)}"]
    if top_line(item):
        lines.append(f"<i>{escape(top_line(item))}</i>")
    lines.append(official_line(item, link=False))
    opening = snippet(item) if quoted else ""
    if opening:
        lines.append(f"<blockquote>{escape(opening)}</blockquote>")
    return "\n".join(lines)


def link_only_card(item: Named) -> str:
    """An instrument whose text is not held: title, official link, and why. Free, never priced."""
    lines = [f"<b>{escape(short_name(item))}</b> · {escape(item.title)}"]
    if item.url:
        lines.append(f'<a href="{escape(item.url, quote=True)}">{escape(jurisdictions.source_name(item.jurisdiction))}</a>')
    lines.append(f"<i>{escape(jurisdictions.LINK_ONLY_NOTE)}</i>")
    return "\n".join(lines)
