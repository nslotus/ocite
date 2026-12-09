"""Liechtenstein laws from gesetze.li (the government's consolidated law), German.

fetch() reads each law's page to find the current version number and downloads that version's PDF.
convert() reads the PDFs offline with pdfplumber: one provision per 'Art. N' heading, its numbered
paragraphs and letters on their own lines. The PDF draws bold text twice (removed by position), marks
footnotes with a small font (dropped) and prints the amendment notes in a small italic (dropped).
The text ends at the signature line, so transitional provisions of amending laws and annexes are not
held. A repealed article ('Aufgehoben') is left out.

Licence li-urg5 (citebot/licences.json): laws are not protected by copyright (URG Art. 5). The
consolidated text has no legal effect; the signed Landesgesetzblatt is authentic.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

SITE = "https://www.gesetze.li"
_ARTICLE = re.compile(r"^Art\.\s*(\d+)\s*([a-z]?(?:bis|ter|quater|quinquies)?)$")
_STAMP = re.compile(r"Fassung:\s*(\d{2})\.(\d{2})\.(\d{4})")
_RAISED = {"bis", "ter", "quater", "quinquies", "sexies", "septies", "octies", "novies"}
_STARTS = re.compile(r"^(\d+[a-z]?\)|[a-z]{1,2}(?:bis|ter|quater|quinquies)?\)|\d+\.\s)")
_KEEP_HYPHEN = re.compile(r"^(und|oder|bzw\.|sowie)\b")

# A line is (kind, left edge, text); kinds: body, italic, part (a chapter heading).
Line = tuple[str, float, str]


def join(first: str, then: str) -> str:
    """Two printed lines as one, undoing a hyphen at the line end ('Kor-' 'respondenz')."""
    if first.endswith("-") and len(first) > 1 and first[-2].isalpha():
        if then[:1].islower() and not _KEEP_HYPHEN.match(then):
            return first[:-1] + then
        if then[:1].isupper():
            return first + then
    return f"{first} {then}"


def articles(lines: list[Line]) -> list[tuple[str, str, str]]:
    """(number, heading, text) from the body's lines, up to the signature or an annex."""
    found: list[tuple[str, list[str], list[str]]] = []
    current: tuple[str, list[str], list[str]] | None = None
    raised = ""
    for kind, left, text in lines:
        if text.startswith("gez.") or re.match(r"^Anhang(\s+\d+)?$", text):
            break
        if text in _RAISED:
            raised = text
            continue
        if raised:
            text = re.sub(r"^([a-z0-9]+)\s*\)", lambda m: f"{m.group(1)}{raised})", text, count=1)
            raised = ""
        heading = _ARTICLE.match(text)
        if heading and left > 110:  # centred; a reference at the margin is body text
            current = (heading.group(1) + heading.group(2), [], [])
            found.append(current)
            continue
        if kind == "part":
            current = None
            continue
        if current is None:
            continue
        _number, title, body = current
        if kind == "italic" and not body:
            title.append(text)
        elif body and not _STARTS.match(text):
            body[-1] = join(body[-1], text)
        else:
            body.append(text)
    out, seen = [], set()
    for number, title, body in found:
        text = "\n".join(body).strip()
        if not text or text.startswith("Aufgehoben") or number in seen:
            continue
        seen.add(number)
        heading_text = title[0] if title else ""
        for more in title[1:]:
            heading_text = join(heading_text, more)
        out.append((number, heading_text, text))
    return out


def read_pdf(path: Path) -> tuple[str, list[Line]]:
    """(version date, body lines) of one consolidated PDF."""
    import pdfplumber

    version = ""
    lines: list[Line] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            clean = page.dedupe_chars().filter(lambda o: o.get("object_type") != "char" or o.get("size", 10) >= 7)
            for row in clean.extract_text_lines(return_chars=True, x_tolerance=1.2):
                text = " ".join(row["text"].split())
                stamp = _STAMP.search(text)
                if stamp:
                    version = version or f"{stamp.group(3)}-{stamp.group(2)}-{stamp.group(1)}"
                    continue
                if row["top"] < 45 or row["top"] > 555 or not text:
                    continue  # running head and page number
                size, font = Counter((round(c["size"], 1), c["fontname"]) for c in row["chars"]).most_common(1)[0][0]
                italic = "Italic" in font
                if italic and size < 9.5:
                    continue  # amendment notes
                kind = "part" if size >= 10.6 and not italic else ("italic" if italic else "body")
                lines.append((kind, row["x0"], text))
    return version, lines


def convert_file(path: Path, native_id: str, licence_id: str, short: str, title_de: str) -> Converted | None:
    version, lines = read_pdf(path)
    held = articles(lines)
    if not version or not held:
        return None
    uri = work_uri("li", "act", native_id[:4], str(int(native_id[4:7])))
    fetched = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expression = Expression(
        expr_uri=expr_uri(uri, "de", version), work_uri=uri, language="de", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=f"{SITE}/konso/{native_id}",
        source_format="pdf", licence_id=licence_id, fetched_at=fetched,
        note="Consolidated text from the PDF, for information only; the signed Landesgesetzblatt is authentic. "
             "Annexes and the transitional provisions of amending laws are not held.",
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(number), num=f"Art. {number}", heading=heading,
                  text=text, sort_key=sort_key(number), as_of=version)
        for number, heading, text in held
    ]
    work = Work(uri, "li", "act", native_id, short, title_de or short, ("de",))
    return work, expression, provisions


@register
class LiGesetzeConverter(Converter):
    name = "li-gesetze"
    jurisdiction = "li"
    licence_id = "li-urg5"
    min_interval = 5.0
    description = "Liechtenstein consolidated laws from gesetze.li (PDF, German)."

    def __init__(self, today: date | None = None, fetcher: Fetcher | None = None,
                 natives: list[str] | None = None) -> None:
        super().__init__()
        self.today = today
        self.fetcher = fetcher
        self.natives = natives

    def _targets(self) -> list[str]:
        from citebot import jurisdictions

        if self.natives is not None:
            return list(self.natives)
        return [inst.native_id for inst in jurisdictions.instruments("LI") if not inst.link_only]

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=240, retries=2)
        out: list[Path] = []
        for native in self._targets():
            folder = raw_dir / native
            fetcher.get(f"{SITE}/konso/{native}", folder / "page.html")
            page = (folder / "page.html").read_text(encoding="utf-8", errors="replace")
            found = re.search(rf"konso/pdf/{native}\?version=(\d+)", page)
            if not found:
                self.messages.append(f"{native}: no PDF link on its page; not fetched.")
                continue
            fetcher.get(f"{SITE}/konso/pdf/{native}?version={found.group(1)}", folder / "text.pdf")
            out.append(folder / "text.pdf")
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        out: list[Converted] = []
        for path in sorted(p for p in raw_paths if p.name == "text.pdf"):
            native = path.parent.name
            listed = jurisdictions.instrument(native, "LI")
            converted = convert_file(path, native, self.licence_id, listed.short_name if listed else native,
                                     listed.title_en if listed else "")
            if converted is None:
                self.messages.append(f"{native}: no held articles found; skipped.")
                continue
            out.append(converted)
        return out
