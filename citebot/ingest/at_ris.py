"""Austrian federal laws from RIS (Bundeskanzleramt), read from PDFs saved by hand. German.

Offline only: nothing here contacts RIS. Its open-data terms limit automated queries (set hours, two
seconds apart, bulk use announced by email) and its FAQ asks for a manual download when only a few
laws are wanted. Save each law's whole-text PDF as data/raw/at/<Gesetzesnummer>/text.pdf, then
`python -m citebot ingest at-ris --offline`.

One provision per '§ N.' paragraph, its numbered paragraphs and list items on their own lines.
Left out: the table of contents, the editors' notes in italics, annexes and the transitional
provisions of amending laws. The version date is the 'Fassung vom' date printed on the PDF.

Licence at-ris-ccby (citebot/licences.json): CC BY 4.0. The consolidated text is not the authentic
one; the Bundesgesetzblatt is.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

SITE = "https://www.ris.bka.gv.at"
_SECTION = re.compile(r"^§\s*(\d+[a-z]?)\.(?:\s+(.*))?$")
_STAMP = re.compile(r"Fassung vom (\d{2})\.(\d{2})\.(\d{4})")
_NUMBERED = re.compile(r"^\d+[a-z]?\.\s")
_LETTERED = re.compile(r"^([a-z]{1,2}|[ivx]+)\)\s")
_KEEP_SPACE = re.compile(r"^(und|oder|bzw\.|sowie|als auch)\b")

# A line is (kind, left edge, text); kinds: body, italic, bold (a section's heading), part.
Line = tuple[str, float, str]


def join(first: str, then: str) -> str:
    """Two printed lines as one. RIS does not hyphenate words, so a hyphen at a line end belongs there."""
    if first.endswith("/"):
        return first + then
    if first.endswith("-") and len(first) > 1 and first[-2].isalnum() and not _KEEP_SPACE.match(then):
        return first + then
    return f"{first} {then}"


def sections(lines: list[Line]) -> list[tuple[str, str, str]]:
    """(number, heading, text) from the lines after the 'Text' heading."""
    found: list[tuple[str, str, list[str]]] = []
    body: list[str] | None = None
    heading: list[str] = []
    in_item = False
    for kind, left, text in lines:
        start = _SECTION.match(text) if 100 <= left <= 112 else None
        if start:
            title = ""
            for more in heading:
                title = join(title, more) if title else more
            rest = "" if kind == "italic" else (start.group(2) or "")
            body = [rest] if rest else []
            found.append((start.group(1), title, body))
            heading, in_item = [], False
            continue
        if kind == "part":  # a chapter, article or annex heading ends the section before it
            body, heading = None, []
            continue
        if kind == "italic":
            continue
        if kind == "bold":
            heading.append(text)
            continue
        if body is None:
            continue
        if heading:  # bold lines inside a section, not the next section's heading
            body.extend(heading)
            heading, in_item = [], False
        numbered = bool(_NUMBERED.match(text)) and 100 <= left <= 112
        lettered = bool(_LETTERED.match(text)) and left > 112
        indented = 100 <= left <= 112
        closing = in_item and left < 95  # text at the margin after a list
        if not body or numbered or lettered or indented or closing:
            body.append(text)
            in_item = numbered or lettered
        else:
            body[-1] = join(body[-1], text)
    out, seen = [], set()
    for number, title, parts in found:
        text = "\n".join(parts).strip()
        if not text or number in seen:
            continue
        seen.add(number)
        out.append((number, title, text))
    return out


def read_pdf(path: Path) -> tuple[str, list[Line]]:
    """(version date, lines after the 'Text' heading) of one whole-law PDF."""
    import pdfplumber

    version, started = "", False
    lines: list[Line] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for row in page.extract_text_lines(return_chars=True):
                text = " ".join(row["text"].replace("\xa0", " ").split())
                stamp = _STAMP.search(text)
                if stamp and not version:
                    version = f"{stamp.group(3)}-{stamp.group(2)}-{stamp.group(1)}"
                if row["top"] < 60 or row["top"] > 755 or not text:
                    continue  # running head and page number
                size, font = Counter((round(c["size"]), c["fontname"]) for c in row["chars"]).most_common(1)[0][0]
                if not started:
                    started = text == "Text" and size == 11
                    continue
                if "Italic" in font:
                    kind = "italic"
                elif "Bold" in font:
                    kind = "part" if size >= 11 else "bold"
                else:
                    kind = "body"
                lines.append((kind, row["x0"], text))
    return version, lines


def convert_file(path: Path, native_id: str, licence_id: str, short: str, title: str) -> Converted | None:
    version, lines = read_pdf(path)
    held = sections(lines)
    if not version or not held:
        return None
    uri = work_uri("at", "act", native_id)
    saved = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"{SITE}/GeltendeFassung.wxe?Abfrage=Bundesnormen&Gesetzesnummer={native_id}"
    expression = Expression(
        expr_uri=expr_uri(uri, "de", version), work_uri=uri, language="de", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=url,
        source_format="pdf", licence_id=licence_id, fetched_at=saved,
        note="Consolidated text from RIS, not the authentic one (Bundesgesetzblatt). Annexes, editors' notes and "
             "the transitional provisions of amending laws are not held.",
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(number), num=f"§ {number}", heading=heading,
                  text=text, sort_key=sort_key(number), as_of=version)
        for number, heading, text in held
    ]
    work = Work(uri, "at", "act", native_id, short, title or short, ("de",))
    return work, expression, provisions


@register
class AtRisConverter(Converter):
    name = "at-ris"
    jurisdiction = "at"
    licence_id = "at-ris-ccby"
    offline_only = True  # never fetched, so the weekly update leaves RIS alone
    description = "Austrian federal laws from RIS whole-law PDFs saved by hand (German)."

    def __init__(self, today: date | None = None, natives: list[str] | None = None) -> None:
        super().__init__()
        self.today = today
        self.natives = natives

    def fetch(self, raw_dir: Path) -> list[Path]:
        return self.raw_files(raw_dir)  # nothing is downloaded

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        out: list[Converted] = []
        for path in sorted(p for p in raw_paths if p.name == "text.pdf"):
            native = path.parent.name
            if self.natives is not None and native not in self.natives:
                continue
            listed = jurisdictions.instrument(native, "AT")
            converted = convert_file(path, native, self.licence_id, listed.short_name if listed else native,
                                     listed.title_en if listed else "")
            if converted is None:
                self.messages.append(f"{native}: no held sections found; skipped.")
                continue
            out.append(converted)
        return out
