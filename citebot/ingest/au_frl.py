"""Australian Commonwealth Acts from the Federal Register of Legislation (legislation.gov.au).

fetch() asks the public API for each Act's latest compilation (versions/find) and downloads its
EPUB. convert() reads those files offline. The EPUB is a Word export: a section starts at a
paragraph of class ActHead5 (the number in a CharSectno span) and runs to the next heading.

An instrument id is the register's title id ('C2004A03712'), or '<title id>-sch1' for the numbered
clauses of Schedule 1 (the Privacy Act's Australian Privacy Principles). Other schedules and the
endnotes are not held. A compilation holds only provisions in force, so repealed ones are absent.

Licence au-frl (citebot/licences.json): CC BY 4.0 with the register's attribution wording. The
EPUB is not the authorised version (the stamped PDF is), and the card says so.
"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

API = "https://api.prod.legislation.gov.au/v1"
SITE = "https://www.legislation.gov.au"
SCHEDULE_SUFFIX = "-sch1"

_BODY = {"subsection", "subsection2", "paragraph", "paragraphsub", "paragraphsub-sub", "Definition",
         "SubsectionHead", "notetext", "notepara", "notemargin", "Penalty", "SOText", "SOPara", "SOBullet",
         "SOHeadItalic", "SOHeadBold", "SOTextNote", "Formula", "Tabletext", "Tablea", "Tablei",
         "TableHeading", "BoxText", "BoxPara", "BoxList", "BoxStep", "BoxNote", "subsectionhead",
         "ListParagraph", "Item", "ItemHead"}
_ENDS = re.compile(r"^(ActHead\d|ENotes)")


def title_id(native_id: str) -> str:
    return native_id.removesuffix(SCHEDULE_SUFFIX)


def _squash(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").replace("‑", "-").split())


class _Paragraphs(HTMLParser):
    """The document as a list of (class, text, section number). A table row is one line."""

    def __init__(self) -> None:
        super().__init__()
        self.out: list[tuple[str, str, str]] = []
        self._class: str | None = None
        self._text: list[str] = []
        self._number: list[str] = []
        self._spans: list[str] = []
        self._row: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        found = dict(attrs)
        if tag == "p":
            self._class, self._text, self._number, self._spans = found.get("class") or "", [], [], []
        elif tag == "span" and self._class is not None:
            self._spans.append(found.get("class") or "")
        elif tag == "tr":
            self._row = []
        elif tag == "img":
            if self._class is not None:
                self._text.append(" [image in the source, not reproduced] ")
            else:
                self.out.append(("Formula", "[image in the source, not reproduced]", ""))

    def handle_endtag(self, tag):
        if tag == "p" and self._class is not None:
            text = _squash("".join(self._text))
            if self._row is not None and self._class in _BODY:
                if text:
                    self._row.append(text)
            else:
                self.out.append((self._class, text, _squash("".join(self._number))))
            self._class = None
        elif tag == "span" and self._spans:
            self._spans.pop()
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.out.append(("Tabletext", " | ".join(self._row), ""))
            self._row = None

    def handle_data(self, data):
        if self._class is not None:
            self._text.append(data)
            if "CharSectno" in self._spans:
                self._number.append(data)


def paragraphs(epub: Path) -> list[tuple[str, str, str]]:
    parser = _Paragraphs()
    with zipfile.ZipFile(epub) as archive:
        names = sorted(n for n in archive.namelist() if re.search(r"/document_\d+\.x?html$", n))
        for name in names:
            parser.feed(archive.read(name).decode("utf-8"))
    return parser.out


def sections(items: list[tuple[str, str, str]], schedule_one: bool) -> list[tuple[str, str, str]]:
    """(number, heading, text) for the body's sections, or for Schedule 1's numbered clauses."""
    found: list[tuple[str, str, list[str]]] = []
    inside = not schedule_one
    current: list[str] | None = None
    for css, text, number in items:
        if css.startswith("ENotes"):
            break
        if css == "ActHead1" and text.startswith("Schedule"):
            current = None
            if schedule_one and re.match(r"^Schedule 1\b", text):
                inside = True
                continue
            if inside:
                break
            continue
        if _ENDS.match(css):
            current = None
            if css == "ActHead5" and inside:
                # APP headings carry the number as plain text, sections in a CharSectno span.
                num = number or (re.match(r"^(\d+[A-Z]*)\s", text) or ["", ""])[1]
                if num:
                    current = []
                    found.append((num, text[len(num):].strip(), current))
            continue
        if current is not None and css in _BODY and text:
            current.append(text)
    seen: set[str] = set()
    out = []
    for num, heading, lines in found:
        if lines and num.lower() not in seen:
            seen.add(num.lower())
            out.append((num, heading, "\n".join(lines)))
    return out


def convert_file(epub: Path, native_id: str, licence_id: str, short: str, title_en: str,
                 messages: list[str] | None = None) -> Converted | None:
    meta = json.loads((epub.parent / "version.json").read_text(encoding="utf-8"))
    version = str(meta.get("start", ""))[:10]
    if not version:
        return None
    schedule = native_id.endswith(SCHEDULE_SUFFIX)
    held = sections(paragraphs(epub), schedule)
    if not held:
        return None
    title = title_id(native_id)
    # 'C2004A03712' is a register id; the work is named by the Act's own year and number.
    uri = work_uri("au", "act", str(meta["year"]), str(meta["number"]) + (SCHEDULE_SUFFIX if schedule else ""))
    pending = bool(meta.get("hasUnincorporatedAmendments"))
    if pending and messages is not None:
        messages.append(f"{native_id}: the register says this compilation has unincorporated amendments.")
    fetched = datetime.fromtimestamp(epub.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expression = Expression(
        expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=f"{SITE}/{title}/latest",
        source_format="html", licence_id=licence_id, fetched_at=fetched,
        note=f"Compilation No. {meta.get('compilationNumber')} ({meta.get('registerId')}) from the EPUB, which is not "
             "the authorised version. " + ("Schedule 1 clauses only." if schedule else "Sections only; schedules are not held.")
             + (" The register lists amendments not incorporated yet." if pending else ""),
    )
    label = "APP" if schedule else "Section"
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(num), num=f"{label} {num}", heading=heading,
                  text=text, sort_key=sort_key(num), as_of=version)
        for num, heading, text in held
    ]
    work = Work(uri, "au", "act", native_id, short, title_en or short, ("en",))
    return work, expression, provisions


@register
class AuFrlConverter(Converter):
    name = "au-frl"
    jurisdiction = "au"
    licence_id = "au-frl"
    # legislation.gov.au's robots.txt asks for ten seconds between requests.
    min_interval = 10.0
    description = "Australian Commonwealth Acts from the Federal Register of Legislation (latest compilation, EPUB)."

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
        return [inst.native_id for inst in jurisdictions.instruments("AU") if not inst.link_only]

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=240, retries=2)
        out: list[Path] = []
        for title in dict.fromkeys(title_id(native) for native in self._targets()):
            folder = raw_dir / title
            fetcher.get(f"{API}/versions/find(titleid='{title}',asatspecification='Latest')", folder / "version.json")
            version = json.loads((folder / "version.json").read_text(encoding="utf-8"))
            fetcher.get(f"{API}/titles('{title}')", folder / "title.json")
            facts = json.loads((folder / "title.json").read_text(encoding="utf-8"))
            version.update(year=facts["year"], number=facts["number"])
            (folder / "version.json").write_text(json.dumps(version), encoding="utf-8")
            epub = folder / "text.epub"
            # A second volume would hold the rest of the Act; stop rather than hold half of it.
            fetcher.get(f"{API}/documents/find(titleid='{title}',asatspecification='Latest',type='Primary',"
                        "format='Epub',uniqueTypeNumber=0,volumeNumber=0,rectificationVersionNumber=0)", epub)
            out.append(epub)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        epubs = {p.parent.name: p for p in raw_paths if p.name == "text.epub"}
        out: list[Converted] = []
        for native in self._targets():
            epub = epubs.get(title_id(native))
            if epub is None:
                continue
            listed = jurisdictions.instrument(native, "AU")
            converted = convert_file(epub, native, self.licence_id, listed.short_name if listed else native,
                                     listed.title_en if listed else "", self.messages)
            if converted is None:
                self.messages.append(f"{native}: no held sections found; skipped.")
                continue
            out.append(converted)
        return out
