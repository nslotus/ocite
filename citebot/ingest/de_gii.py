"""German federal laws from gesetze-im-internet.de (BMJ and BfJ), XML (gii-norm), German.

fetch() downloads each law's xml.zip. convert() reads them offline: one provision per '§ N' norm,
its paragraphs and list items on their own lines. Left out: footnotes, the table of contents,
annexes, and a section marked '(weggefallen)' (repealed). The version date is the newest date the
file's own status lines name (the last amending act).

Licence de-urg5 (citebot/licences.json): statutes carry no copyright (§ 5(1) UrhG). The
consolidated text is not the official one; the Bundesgesetzblatt is.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

SITE = "https://www.gesetze-im-internet.de"
_SECTION = re.compile(r"^§\s*(\d+[a-z]?)$")
_DATE = re.compile(r"v\.\s*(\d{1,2})\.(\d{1,2})\.(\d{4})")
_BLOCKS = {"DL", "table", "P"}


def _squash(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _lines(node: ET.Element) -> list[str]:
    """The text of a node as printed lines: running text, then each list item and table row."""
    out: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        text = _squash("".join(buffer))
        if text:
            out.append(text)
        buffer.clear()

    def walk(item: ET.Element) -> None:
        if item.text:
            buffer.append(item.text)
        for child in item:
            if child.tag == "DL":
                flush()
                label = ""
                for part in child:
                    if part.tag == "DT":
                        label = _squash("".join(part.itertext()))
                    elif part.tag == "DD":
                        inner = _lines(part)
                        if inner:
                            out.append(f"{label} {inner[0]}".strip())
                            out.extend(inner[1:])
                        label = ""
            elif child.tag == "row":
                flush()
                cells = [_squash(" ".join(_lines(cell))) for cell in child.findall("entry")]
                out.append(" | ".join(cell for cell in cells if cell))
            elif child.tag == "BR":
                flush()
            elif child.tag in _BLOCKS:
                flush()
                walk(child)
                flush()
            else:
                walk(child)
            if child.tail:
                buffer.append(child.tail)

    walk(node)
    flush()
    return [line for line in out if line]


def version_of(root: ET.Element) -> str:
    """The newest date in the law's status lines ('Zuletzt geändert durch ... v. 29.6.2026')."""
    dates = []
    first = root.find("norm/metadaten")
    if first is None:
        return ""
    for status in first.findall("standangabe"):
        comment = status.findtext("standkommentar") or ""
        pending = "nicht berücksichtigt" in comment  # announced, not yet in the text
        if status.findtext("standtyp") in ("Stand", "Hinweis") and not pending:
            for day, month, year in _DATE.findall(comment):
                dates.append(f"{year}-{int(month):02d}-{int(day):02d}")
    dates = dates or [first.findtext("ausfertigung-datum") or ""]
    return max(dates)


def sections(root: ET.Element) -> list[tuple[str, str, str]]:
    """(number, heading, text) for every '§' norm still in force."""
    out, seen = [], set()
    for norm in root.findall("norm"):
        found = _SECTION.match(_squash(norm.findtext("metadaten/enbez") or ""))
        content = norm.find("textdaten/text/Content")
        if not found or content is None or found.group(1) in seen:
            continue
        heading_node = norm.find("metadaten/titel")
        heading = _squash("".join(heading_node.itertext())) if heading_node is not None else ""
        lines = _lines(content)
        if not lines or heading == "(weggefallen)" or lines[0] == "(weggefallen)" and len(lines) == 1:
            continue
        seen.add(found.group(1))
        out.append((found.group(1), heading, "\n".join(lines)))
    return out


def convert_file(path: Path, native_id: str, licence_id: str, short: str, title: str) -> Converted | None:
    with zipfile.ZipFile(path) as archive:
        name = next((n for n in archive.namelist() if n.endswith(".xml")), "")
        if not name:
            return None
        root = ET.fromstring(archive.read(name))
    version = version_of(root)
    held = sections(root)
    if not version or not held:
        return None
    uri = work_uri("de", "act", native_id)
    fetched = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expression = Expression(
        expr_uri=expr_uri(uri, "de", version), work_uri=uri, language="de", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=f"{SITE}/{native_id}/",
        source_format="html", licence_id=licence_id, fetched_at=fetched,
        note="Consolidated text from gesetze-im-internet.de, not the official one (Bundesgesetzblatt). "
             "Annexes, footnotes and repealed sections are not held.",
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(number), num=f"§ {number}", heading=heading,
                  text=text, sort_key=sort_key(number), as_of=version)
        for number, heading, text in held
    ]
    work = Work(uri, "de", "act", native_id, short, title or short, ("de",))
    return work, expression, provisions


@register
class DeGiiConverter(Converter):
    name = "de-gii"
    jurisdiction = "de"
    licence_id = "de-urg5"
    min_interval = 3.0
    description = "German federal laws from gesetze-im-internet.de (XML, German)."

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
        return [inst.native_id for inst in jurisdictions.instruments("DE") if not inst.link_only]

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=240, retries=2)
        out: list[Path] = []
        for native in self._targets():
            dest = raw_dir / native / "xml.zip"
            fetcher.get(f"{SITE}/{native}/xml.zip", dest)
            out.append(dest)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        out: list[Converted] = []
        for path in sorted(p for p in raw_paths if p.name == "xml.zip"):
            native = path.parent.name
            listed = jurisdictions.instrument(native, "DE")
            converted = convert_file(path, native, self.licence_id, listed.short_name if listed else native,
                                     listed.title_en if listed else "")
            if converted is None:
                self.messages.append(f"{native}: no held sections found; skipped.")
                continue
            out.append(converted)
        return out
