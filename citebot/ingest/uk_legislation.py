"""UK legislation from legislation.gov.uk, as Akoma Ntoso XML.

For each act in the UK registry, fetch() downloads the whole act as it is in force today
(https://www.legislation.gov.uk/<type>/<year>/<number>/data.akn). convert() reads those
files offline: one provision per section (or article, or regulation) with its numbered
paragraphs on their own lines.

What is left out, so an article that is no longer law is never served:
  * a section the file marks repealed or not yet in force (uk:status in the metadata),
    and a section whose only text is the repeal dots ". . . .";
  * text wrapped in <del> (words an amendment removed);
  * inside a held section, a paragraph marked repealed or prospective.
Schedules and anything else below the top level are not held in this first version.

Licence ogl-v3 (citebot/licences.json): Open Government Licence v3.0, with the attribution
"Contains public sector information licensed under the Open Government Licence v3.0."
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

BASE = "https://www.legislation.gov.uk"
AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"
UK = "{https://www.legislation.gov.uk/namespaces/UK-AKN}"

# eIds of the units held: section-19, article-5, regulation-27. A nested id (section-19-1,
# schedule-1-paragraph-2) is part of a unit or of a schedule.
_UNIT = re.compile(r"^(section|article|regulation)-[0-9]+[A-Za-z]*$")
_DOTS = re.compile(r"^[\s.…]*$")
_NUMBER = re.compile(r"^\s*(?:Article|Regulation|Section)?\s*([0-9]+[A-Za-z]*)\s*\.?\s*$")
_STRUCTURE = {"subsection", "paragraph", "level", "subparagraph", "division", "hcontainer", "item", "blockList"}
_SKIP = {"num", "heading", "subheading", "noteRef", "del", "authorialNote"}
_UNHELD = ("#status-repealed", "#status-prospective")


def native_parts(native_id: str) -> tuple[str, str, str]:
    """'ukpga-2018-12' -> ('ukpga', '2018', '12')."""
    kind, year, number = native_id.split("-")
    return kind, year, number


def data_url(native_id: str) -> str:
    kind, year, number = native_parts(native_id)
    return f"{BASE}/{kind}/{year}/{number}/data.akn"


def human_url(native_id: str) -> str:
    kind, year, number = native_parts(native_id)
    return f"{BASE}/{kind}/{year}/{number}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _squash(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _flat(element: ET.Element) -> str:
    """Text of an element without removed words, notes and numbers."""
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            if _local(child.tag) not in {"del", "noteRef", "authorialNote"}:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(element)
    return _squash("".join(parts))


class _Lines:
    """The lines of one unit: each numbered paragraph on its own line, text as printed."""

    def __init__(self, unheld: set[str]) -> None:
        self.unheld = unheld
        self.lines: list[str] = []

    def unit(self, element: ET.Element) -> None:
        self._children(element, "")

    def _num(self, element: ET.Element) -> str:
        found = element.find(f"{AKN}num")
        return _flat(found) if found is not None else ""

    def _children(self, element: ET.Element, number: str) -> None:
        pending = number
        for child in element:
            tag = _local(child.tag)
            if tag in _SKIP or child.get("eId") in self.unheld:
                continue
            if tag in _STRUCTURE:
                self._children(child, self._num(child))
                continue
            text = self._block(child)
            if text and not _DOTS.match(text):  # a repealed paragraph prints as dots
                self.lines.append(f"{pending} {text}".strip())
                pending = ""

    def _block(self, node: ET.Element) -> str:
        """A content/intro/wrapUp/p block as one text; a list's items stay on their own lines."""
        tag = _local(node.tag)
        if tag in {"content", "intro", "wrapUp"}:
            inner = [self._block(child) for child in node if _local(child.tag) not in _SKIP]
            own = _squash(node.text or "")
            return _squash(" ".join(part for part in [own, *inner] if part))
        if tag == "blockList":
            for item in node:
                if _local(item.tag) == "item":
                    number = self._num(item)
                    text = _squash(" ".join(self._block(c) for c in item if _local(c.tag) not in _SKIP))
                    if text and not _DOTS.match(text):
                        self.lines.append(f"{number} {text}".strip())
            return ""
        return _flat(node)


def _unheld_ids(root: ET.Element) -> set[str]:
    """eIds the file's metadata marks repealed or not yet in force."""
    found = set()
    for status in root.iter(f"{UK}status"):
        if status.get("refersTo") in _UNHELD:
            found.add((status.get("href") or "").lstrip("#"))
    return found


def _unapplied(root: ET.Element) -> list[tuple[str, str]]:
    """(affected provisions, amending act) for each amendment the file says it has not applied yet."""
    return [(node.get("AffectedProvisions", ""), node.get("AffectingURI", "").rsplit("/id/", 1)[-1])
            for node in root.iter() if _local(node.tag) == "UnappliedEffect"]


def _version(root: ET.Element) -> str:
    for node in root.iter(f"{AKN}FRBRdate"):
        if node.get("name") == "validFrom":
            return node.get("date", "")
    return ""


def _title(root: ET.Element, fallback: str) -> str:
    for node in root.iter(f"{AKN}docTitle"):
        text = _flat(node)
        if text:
            return text
    return fallback


def convert_file(path: Path, native_id: str, licence_id: str, short: str, title_en: str = "",
                 messages: list[str] | None = None) -> Converted | None:
    """One act: (Work, Expression, [section Provisions]), or None without a held section.
    `messages` receives a line when legislation.gov.uk lists amendments it has not applied yet."""
    root = ET.parse(path).getroot()
    version = _version(root)
    if not version:
        return None
    kind, year, number = native_parts(native_id)
    uri = work_uri("gb", kind, year, number)
    unheld = _unheld_ids(root)
    pending = _unapplied(root)
    if pending and messages is not None:
        acts = sorted({act for _provisions, act in pending if act})
        messages.append(f"{native_id}: legislation.gov.uk lists {len(pending)} amendments it has not applied yet "
                        f"(by {', '.join(acts[:6])}{' ...' if len(acts) > 6 else ''}); the text may lack them.")
    expression = Expression(
        expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=human_url(native_id),
        source_format="akn", licence_id=licence_id, fetched_at=_mtime(path),
        note="Text in force on the version date, as legislation.gov.uk prints it. Repealed words and "
             "provisions not yet in force are left out; schedules are not held."
             + (f" legislation.gov.uk lists {len(pending)} amendments it has not applied to this text yet."
                if pending else ""),
    )
    provisions: list[Provision] = []
    seen: set[str] = set()
    for element in root.iter():
        unit_id = element.get("eId") or ""
        if not _UNIT.match(unit_id) or unit_id in unheld or _local(element.tag) not in {"section", "article", "hcontainer"}:
            continue
        num_node = element.find(f"{AKN}num")
        num = _NUMBER.match(_flat(num_node) if num_node is not None else "")
        if not num:
            continue
        article = num.group(1)
        if article.lower() in seen:
            continue
        heading_node = element.find(f"{AKN}heading")
        heading = _flat(heading_node) if heading_node is not None else ""
        collector = _Lines(unheld)
        collector.unit(element)
        body = "\n".join(collector.lines)
        if _DOTS.match(body.replace("\n", " ")):
            continue  # repealed: nothing but the repeal dots
        seen.add(article.lower())
        label = {"section": "Section", "article": "Article", "hcontainer": "Regulation"}[_local(element.tag)]
        provisions.append(Provision(
            expr_uri=expression.expr_uri, eid=eid(article), num=f"{label} {article}", heading=heading,
            text=body, sort_key=sort_key(article), as_of=version,
        ))
    if not provisions:
        return None
    work = Work(uri, "gb", "act", native_id, short, _title(root, title_en or short), ("en",))
    return work, expression, provisions


def _mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@register
class UkLegislationConverter(Converter):
    name = "uk-legislation"
    jurisdiction = "gb"
    licence_id = "ogl-v3"
    # legislation.gov.uk asks for modest use; a few files a week, two seconds apart.
    min_interval = 2.0
    description = "UK acts and regulations from legislation.gov.uk (Akoma Ntoso), as in force today."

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
        return [inst.native_id for inst in jurisdictions.instruments("GB") if not inst.link_only]

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=240, retries=2)
        out: list[Path] = []
        for native in self._targets():
            dest = raw_dir / native / "data.akn"
            fetcher.get(data_url(native), dest, headers={"Accept": "application/akn+xml"})
            out.append(dest)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        out: list[Converted] = []
        for path in sorted(p for p in raw_paths if p.name == "data.akn"):
            native = path.parent.name
            listed = jurisdictions.instrument(native, "GB")
            short = listed.short_name if listed else native
            converted = convert_file(path, native, self.licence_id, short, listed.title_en if listed else "",
                                     self.messages)
            if converted is None:
                self.messages.append(f"{native}: no held sections found in {path.name}; skipped.")
                continue
            out.append(converted)
        return out
