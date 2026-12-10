"""Canadian federal Acts and regulations from Justice Canada's XML (github.com/justicecanada/laws-lois-xml).

fetch() downloads each instrument's consolidated XML from that official repository. convert() reads
the files offline: one provision per section of the Body, with its subsections and paragraphs on
their own lines. Left out: schedules, amending text quoted at the end of an Act, historical notes,
footnotes, and repealed sections.

One exception: PIPEDA's Schedule 1 (the ten fair information principles, which section 5 says to
comply with) is held as its own instrument, 'P-8.6-sch1', one provision per principle (4.1 to 4.10).

Canadian section numbers have decimals (9.6, 4.01). The pack keys drop punctuation, so a dot is
stored as 'd' (9.6 -> 9d6) and printed back as a dot (registry key decimal_numbers).

Licence ogl-ca (citebot/licences.json): Open Government Licence - Canada. The text is not an
official version and the card says so.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

RAW = "https://raw.githubusercontent.com/justicecanada/laws-lois-xml/main/eng"
SITE = "https://laws-lois.justice.gc.ca/eng"
_LIMS_PIT = "{http://justice.gc.ca/lims}pit-date"
_NUMBER = re.compile(r"^\d+(\.\d+)*$")
_PRINCIPLE = re.compile(r"^(\d+\.\d+)\s+(.*)$")
SCHEDULE_SUFFIX = "-sch1"
_SKIP = {"HistoricalNote", "Footnote", "FootnoteRef", "Repealed", "AmendedText", "FootnoteArea"}
_INLINE = {"Text", "FormulaText", "FormulaTerm", "FormulaConnector"}


def is_regulation(native_id: str) -> bool:
    return native_id.upper().startswith(("SOR-", "SI-"))


def paths(native_id: str) -> tuple[str, str]:
    """(download URL, page URL). A schedule instrument lives in its Act's file."""
    native_id = native_id.removesuffix(SCHEDULE_SUFFIX)
    folder = "regulations" if is_regulation(native_id) else "acts"
    return f"{RAW}/{folder}/{native_id}.xml", f"{SITE}/{folder}/{native_id}/"


def _squash(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _flat(node: ET.Element) -> str:
    parts: list[str] = []

    def walk(item: ET.Element) -> None:
        if item.text:
            parts.append(item.text)
        for child in item:
            if child.tag not in _SKIP:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(node)
    return _squash("".join(parts))


def _lines(section: ET.Element) -> list[str]:
    out: list[str] = []
    waiting: list[str] = []  # labels not yet printed: '(1)' before a first paragraph

    def put(text: str) -> None:
        if text:
            out.append(" ".join([*waiting, text]))
            waiting.clear()

    def walk(node: ET.Element, top: bool) -> None:
        for child in node:
            if child.tag in _SKIP:
                continue
            if child.tag == "Label":
                if not top:
                    waiting.append(_flat(child))
            elif child.tag == "MarginalNote":
                if not top:
                    out.append(_flat(child))
            elif child.tag in _INLINE:
                put(_flat(child))
            elif child.tag == "row":
                put(" | ".join(cell for cell in (_flat(entry) for entry in child) if cell))
            elif len(child):
                before = len(waiting)
                walk(child, False)
                del waiting[before:]  # a repealed paragraph leaves no stray label
            else:
                put(_flat(child))

    walk(section, True)
    return out


def sections(root: ET.Element) -> list[tuple[str, str, str]]:
    """(number, heading, text) for every held section of the Body."""
    body = root.find("Body")
    if body is None:
        return []
    amended = {inner for quoted in body.iter("AmendedText") for inner in quoted.iter("Section")}
    out, seen = [], set()
    for section in body.iter("Section"):
        label = section.find("Label")
        number = _flat(label) if label is not None else ""
        if section in amended or not _NUMBER.match(number) or number in seen:
            continue  # '84 to 96' is a repealed range
        lines = _lines(section)
        if not lines:
            continue
        note = section.find("MarginalNote")
        seen.add(number)
        out.append((number, _flat(note) if note is not None else "", "\n".join(lines)))
    return out


def _clause_lines(provision: ET.Element) -> list[str]:
    """The lines of one Schedule 1 clause: '4.1.3 ...', '(a) ...', 'Note: ...'."""
    out: list[str] = []
    waiting: list[str] = []  # '4.1.1' or '(a)', printed before the text that follows it

    def walk(node: ET.Element) -> None:
        for child in node:
            if child.tag in _SKIP:
                continue
            if child.tag == "Label":
                waiting.append(_flat(child))
            elif child.tag == "Text" and re.fullmatch(r"\d+(\.\d+)+", _flat(child)):
                waiting.append(_flat(child))
            elif child.tag == "Text":
                out.append(" ".join([*waiting, _flat(child)]))
                waiting.clear()
            else:
                walk(child)

    walk(provision)
    return out


def principles(root: ET.Element) -> list[tuple[str, str, str]]:
    """(number, heading, text) for each principle of Schedule 1."""
    for schedule in root.findall("Schedule"):
        label = schedule.find("ScheduleFormHeading/Label")
        if label is not None and _flat(label).upper() == "SCHEDULE 1":
            break
    else:
        return []
    held: list[tuple[str, str, list[str]]] = []
    for item in schedule.find("DocumentInternal") or []:
        if item.tag == "GroupHeading":
            found = _PRINCIPLE.match(_flat(item))
            if found:
                held.append((found.group(1), found.group(2), []))
        elif held:
            wrapper = ET.Element("wrapper")
            wrapper.append(item)
            held[-1][2].extend(_clause_lines(wrapper))
    return [(number, heading, "\n".join(lines)) for number, heading, lines in held if lines]


def convert_file(path: Path, native_id: str, licence_id: str, short: str, title_en: str) -> Converted | None:
    root = ET.parse(path).getroot()
    version = root.get(_LIMS_PIT, "")
    schedule = native_id.endswith(SCHEDULE_SUFFIX)
    held = principles(root) if schedule else sections(root)
    if not version or not held:
        return None
    uri = work_uri("ca", "regulation" if is_regulation(native_id) else "act", native_id)
    fetched = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expression = Expression(
        expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=paths(native_id)[1],
        source_format="html", licence_id=licence_id, fetched_at=fetched,
        note="Justice Canada's consolidated XML, not an official version. " + (
            "Schedule 1 only: the principles section 5 of the Act says to comply with." if schedule
            else "Sections only; repealed sections and historical notes are not held. Schedules are not held"
                 + (", except Schedule 1, held separately." if native_id == "P-8.6" else ".")),
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(number.replace(".", "d")),
                  num=f"{'Clause' if schedule else 'Section'} {number}", heading=heading, text=text,
                  # 4.10 follows 4.9 in the schedule, so its principles sort on the padded number.
                  sort_key=sort_key("{}d{:02d}".format(*map(int, number.split("."))) if schedule
                                    else number.replace(".", "d")),
                  as_of=version)
        for number, heading, text in held
    ]
    kind = "regulation" if is_regulation(native_id) else "act"
    work = Work(uri, "ca", kind, native_id, short, title_en or short, ("en",))
    return work, expression, provisions


@register
class CaJusticeConverter(Converter):
    name = "ca-justice"
    jurisdiction = "ca"
    licence_id = "ogl-ca"
    min_interval = 2.0
    description = "Canadian federal Acts and regulations from Justice Canada's consolidated XML."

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
        return [inst.native_id for inst in jurisdictions.instruments("CA") if not inst.link_only]

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=240, retries=2)
        out: list[Path] = []
        for native in dict.fromkeys(n.removesuffix(SCHEDULE_SUFFIX) for n in self._targets()):
            dest = raw_dir / native / "text.xml"
            fetcher.get(paths(native)[0], dest)
            out.append(dest)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        out: list[Converted] = []
        files = {p.parent.name: p for p in raw_paths if p.name == "text.xml"}
        for native in sorted(self._targets()):
            path = files.get(native.removesuffix(SCHEDULE_SUFFIX))
            if path is None:
                continue
            listed = jurisdictions.instrument(native, "CA")
            converted = convert_file(path, native, self.licence_id, listed.short_name if listed else native,
                                     listed.title_en if listed else "")
            if converted is None:
                self.messages.append(f"{native}: no held sections found; skipped.")
                continue
            out.append(converted)
        return out
