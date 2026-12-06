"""United States federal law: the US Code (USLM XML from the Office of the Law Revision Counsel,
uscode.house.gov) and the CFR (eCFR XML, ecfr.gov).

US Government works are in the public domain (17 U.S.C. 105; GovInfo's public-domain notice,
read 2026-12-06), so the licences `us-usc` and `us-ecfr` allow sale. What the cards must say:
  * US Code: a title not enacted into positive law (Title 26 is one) is prima facie evidence of the
    law, not the law itself (1 U.S.C. 204);
  * eCFR: an editorial compilation, not the official CFR.

fetch() reads the OLRC download page to find the current release point (it changes with each new
public law, so nothing is hard-coded), downloads that title's zip, and asks eCFR for one part as of
the date eCFR says it is up to date. convert() reads those files offline.

Only the sections a registry instrument lists in `articles_kept` are held (no list: every section).
Left out of every section: notes, the source credit, and a section marked repealed, omitted,
transferred or reserved.
"""

from __future__ import annotations

import gzip
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from urllib.parse import urljoin
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

OLRC = "https://uscode.house.gov"
ECFR = "https://www.ecfr.gov"
_RELEASE = re.compile(r'href="([^"]*/xml_usc(\d\d)@(\d+-\d+)\.zip)"')
_CURRENT = re.compile(r"current through Public Law (\d+-\d+)\s*\(([A-Za-z]+ \d{1,2}, \d{4})\)")
_SECTION_ID = re.compile(r"^/us/usc/t(\d+)/s([0-9]+[A-Za-z]*(?:[-\u2013]\d+)?)$")
_GONE = re.compile(r"^\s*\[?\s*(repealed|omitted|transferred|reserved|renumbered|expired)\b", re.IGNORECASE)
_HIERARCHY = {"subsection", "paragraph", "subparagraph", "clause", "subclause", "item", "subitem", "subsubitem"}
_BODY = {"chapeau", "content", "continuation", "p", "leadIn"}
_SKIP = {"notes", "note", "sourceCredit", "num", "heading", "toc", "ref_note"}


def make_keeper(kept):
    """Which section numbers a registry `articles_kept` list holds. None holds every section. An entry is
    an exact number ('1202', '174A'), a range of numbers ('1471..1474', which also takes 5318A and
    5318-1), or a prefix ('78*', which takes 78a, 78j-1 and 78lll but not 780x)."""
    if kept is None or callable(kept):
        return kept
    exact: set[str] = set()
    ranges: list[tuple[int, int]] = []
    prefixes: list[re.Pattern] = []
    for entry in kept:
        entry = str(entry).strip().lower()
        if ".." in entry:
            low, high = entry.split("..", 1)
            ranges.append((int(low), int(high)))
        elif entry.endswith("*"):
            prefixes.append(re.compile(rf"^{re.escape(entry[:-1])}[a-z]*(?:-\d+)?$"))
        else:
            exact.add(entry)

    def keep(number: str) -> bool:
        number = number.lower()
        base = re.match(r"\d+", number)
        return (number in exact or any(p.match(number) for p in prefixes)
                or (base is not None and any(low <= int(base.group()) <= high for low, high in ranges)))

    return keep


def split_native(native_id: str) -> tuple[str, str, str]:
    """'usc-26' -> ('usc', '26', ''); 'cfr-31-800' -> ('cfr', '31', '800')."""
    parts = native_id.split("-")
    return parts[0], parts[1], parts[2] if len(parts) > 2 else ""


def human_url(native_id: str, article: str = "") -> str:
    kind, title, part = split_native(native_id)
    if kind == "usc":
        return f"{OLRC}/view.xhtml?req=granuleid:USC-prelim-title{title}-section{article}&num=0&edition=prelim" if article \
            else f"{OLRC}/browse/prelim@title{title}"
    return f"{ECFR}/current/title-{title}/part-{part}"


def _squash(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_bytes(path: Path) -> bytes:
    """A raw file's bytes: gunzipped if the server compressed it (eCFR insists on compression)."""
    data = path.read_bytes()
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


def _flat(node: ET.Element) -> str:
    """Text of an element without notes."""
    parts: list[str] = []

    def walk(item: ET.Element) -> None:
        if item.text:
            parts.append(item.text)
        for child in item:
            if _local(child.tag) not in {"notes", "note", "sourceCredit"}:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(node)
    return _squash("".join(parts))


# --- US Code (USLM) -----------------------------------------------------------------------


class _UscLines:
    """One line per numbered level of a section: '(a) Heading — text'."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def level(self, node: ET.Element, lead: str = "") -> None:
        num = next((c for c in node if _local(c.tag) == "num"), None)
        heading = next((c for c in node if _local(c.tag) == "heading"), None)
        head = " ".join(part for part in (_flat(num) if num is not None else "", _flat(heading) if heading is not None else "") if part)
        text = _squash(" ".join(_flat(c) for c in node if _local(c.tag) in _BODY))
        line = head if not text else (f"{head} — {text}" if head and heading is not None else f"{head} {text}".strip())
        if line:
            self.lines.append(line)
        for child in node:
            if _local(child.tag) in _HIERARCHY:
                self.level(child)


def usc_sections(data: bytes, title: str, kept) -> list[tuple[str, str, str]]:
    """(number, heading, body) for the held sections of one title's USLM file."""
    keep = make_keeper(kept)
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for _event, node in ET.iterparse(io.BytesIO(data), events=("end",)):
        if _local(node.tag) != "section":
            continue
        found = _SECTION_ID.match(node.get("identifier") or "")
        if not found or found.group(1) != title:
            continue
        number = found.group(2).replace(chr(0x2013), "-")  # USLM prints 78c–1 with an en dash
        if (keep is not None and not keep(number)) or number.lower() in seen:
            node.clear()
            continue
        heading_node = next((c for c in node if _local(c.tag) == "heading"), None)
        heading = _flat(heading_node) if heading_node is not None else ""
        collector = _UscLines()
        direct = _squash(" ".join(_flat(c) for c in node if _local(c.tag) in _BODY))
        if direct:
            collector.lines.append(direct)
        for child in node:
            if _local(child.tag) in _HIERARCHY:
                collector.level(child)
        body = "\n".join(collector.lines)
        node.clear()
        if not body or _GONE.match(heading) or _GONE.match(body):
            continue
        seen.add(number.lower())
        out.append((number, heading, body))
    return out


def _usc_version(raw_dir: Path) -> tuple[str, str]:
    """(ISO date, 'Public Law 119-149') from the saved download page, else ('', '')."""
    page = raw_dir / "download.html"
    if not page.exists():
        return "", ""
    found = _CURRENT.search(page.read_text(encoding="utf-8", errors="replace"))
    if not found:
        return "", ""
    when = datetime.strptime(found.group(2), "%B %d, %Y").date().isoformat()
    return when, f"Public Law {found.group(1)}"


# --- eCFR ---------------------------------------------------------------------------------


def cfr_sections(data: bytes, part: str, kept) -> list[tuple[str, str, str]]:
    """(number after 'part.', heading, body) for every section of one eCFR part."""
    keep = make_keeper(kept)
    root = ET.fromstring(data)
    out: list[tuple[str, str, str]] = []
    for node in root.iter():
        if node.tag != "DIV8" or node.get("TYPE") != "SECTION":
            continue
        label = node.get("N", "")
        if not label.startswith(part + "."):
            continue
        number = label[len(part) + 1:]
        if keep is not None and not keep(number):
            continue
        head = _squash("".join(next((c for c in node if c.tag == "HEAD"), ET.Element("x")).itertext()))
        heading = re.sub(r"^§\s*[\d.]+[A-Za-z]*\s*", "", head).rstrip(" .")
        lines = [_squash("".join(c.itertext())) for c in node if c.tag not in {"HEAD", "CITA", "SECAUTH", "EDNOTE", "EFFDNOTE"}]
        body = "\n".join(line for line in lines if line)
        if not body or _GONE.match(heading) or _GONE.match(body):
            continue
        out.append((number, heading, body))
    return out


# --- Converting ---------------------------------------------------------------------------


def _mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def convert_usc(zip_path: Path, native_id: str, licence_id: str, short: str, title_en: str, kept,
                messages: list[str] | None = None) -> Converted | None:
    _kind, title, _ = split_native(native_id)
    with zipfile.ZipFile(zip_path) as archive:
        name = next((n for n in archive.namelist() if n.lower().endswith(".xml")), None)
        if name is None:
            return None
        data = archive.read(name)
    held = usc_sections(data, title, kept)
    if not held:
        return None
    version, release = _usc_version(zip_path.parent)
    if not version:
        version = _mtime(zip_path)[:10]
        release = ""
        if messages is not None:
            messages.append(f"{native_id}: no release date on the saved OLRC download page; used the file date {version}.")
    uri = work_uri("us", "usc", title)
    positive = b'is-positive-law">yes' in data[:4000]
    expression = Expression(
        expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version, authoritative=True,
        consolidated=True, in_force_from=version, source_url=human_url(native_id), source_format="uslm",
        licence_id=licence_id, fetched_at=_mtime(zip_path),
        note=f"United States Code, Title {title}, current through {release or version}. "
             + ("Enacted into positive law. " if positive else "Not enacted into positive law: prima facie evidence of the law (1 U.S.C. 204). ")
             + "Notes and the source credit are left out; only the sections listed are held.",
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(number), num=f"§ {number}", heading=heading, text=body,
                  sort_key=sort_key(number), as_of=version)
        for number, heading, body in held
    ]
    work = Work(uri, "us", "act", native_id, short, title_en or short, ("en",))
    return work, expression, provisions


def convert_cfr(xml_path: Path, native_id: str, licence_id: str, short: str, title_en: str, kept) -> Converted | None:
    _kind, title, part = split_native(native_id)
    held = cfr_sections(read_bytes(xml_path), part, kept)
    if not held:
        return None
    found = re.search(r"@(\d{4}-\d{2}-\d{2})", xml_path.name)
    version = found.group(1) if found else _mtime(xml_path)[:10]
    uri = work_uri("us", "cfr", title, part)
    expression = Expression(
        expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version, authoritative=True,
        consolidated=True, in_force_from=version, source_url=human_url(native_id), source_format="ecfr",
        licence_id=licence_id, fetched_at=_mtime(xml_path),
        note=f"Electronic Code of Federal Regulations, Title {title} Part {part}, up to date as of {version}. "
             "The eCFR is an editorial compilation, not the official CFR. Authority and source notes are left out.",
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(number), num=f"§ {part}.{number}", heading=heading, text=body,
                  sort_key=sort_key(number), as_of=version)
        for number, heading, body in held
    ]
    work = Work(uri, "us", "regulation", native_id, short, title_en or short, ("en",))
    return work, expression, provisions


class _UsConverter(Converter):
    """Shared by the two US sources; a subclass names its instrument prefix and licence."""

    jurisdiction = "us"
    min_interval = 2.0
    prefix = ""

    def __init__(self, fetcher: Fetcher | None = None, natives: list[str] | None = None, today: date | None = None) -> None:
        super().__init__()
        self.fetcher = fetcher
        self.natives = natives
        self.today = today

    def _listed(self):
        from citebot import jurisdictions

        return [inst for inst in jurisdictions.instruments("US")
                if not inst.link_only and inst.native_id.startswith(self.prefix)
                and (self.natives is None or inst.native_id in self.natives)]

    @staticmethod
    def _kept(listed):
        return make_keeper(listed.articles_kept) if listed and listed.articles_kept is not None else None


@register
class UsUscConverter(_UsConverter):
    name = "us-usc"
    licence_id = "us-usc"
    prefix = "usc-"
    description = "US Code titles from the Office of the Law Revision Counsel (USLM XML), sections listed in the registry."

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=300, retries=2)
        out: list[Path] = []
        for inst in self._listed():
            title = split_native(inst.native_id)[1]
            folder = raw_dir / inst.native_id
            page = fetcher.get(f"{OLRC}/download.html", folder / "download.html").path
            links = {t: href for href, t, _rp in _RELEASE.findall(page.read_text(encoding="utf-8", errors="replace"))}
            if title not in links:
                self.messages.append(f"{inst.native_id}: no Title {title} XML link on the OLRC download page; skipped.")
                continue
            href = links[title]
            out.append(fetcher.get(urljoin(OLRC + "/", href), folder / "usc.zip").path)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        out: list[Converted] = []
        for path in sorted(p for p in raw_paths if p.name == "usc.zip"):
            native = path.parent.name
            listed = jurisdictions.instrument(native, "US")
            done = convert_usc(path, native, self.licence_id, listed.short_name if listed else native,
                               listed.title_en if listed else "", self._kept(listed), self.messages)
            if done is None:
                self.messages.append(f"{native}: no held sections found in {path.name}; skipped.")
            else:
                out.append(done)
        return out


@register
class UsEcfrConverter(_UsConverter):
    name = "us-ecfr"
    licence_id = "us-ecfr"
    prefix = "cfr-"
    description = "CFR parts from the eCFR (XML), as up to date on the date eCFR states."

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=300, retries=2)
        gzip_header = {"Accept-Encoding": "gzip"}  # eCFR refuses a request that does not accept compression
        out: list[Path] = []
        for inst in self._listed():
            _kind, title, part = split_native(inst.native_id)
            folder = raw_dir / inst.native_id
            listing = fetcher.get(f"{ECFR}/api/versioner/v1/titles.json", folder / "titles.json", headers=gzip_header).path
            stamp = next((t["up_to_date_as_of"] for t in json.loads(read_bytes(listing))["titles"]
                          if str(t["number"]) == title), "")
            if not stamp:
                self.messages.append(f"{inst.native_id}: eCFR lists no date for Title {title}; skipped.")
                continue
            url = f"{ECFR}/api/versioner/v1/full/{stamp}/title-{title}.xml?part={part}"
            out.append(fetcher.get(url, folder / f"part@{stamp}.xml", headers=gzip_header).path)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        latest: dict[str, Path] = {}
        for path in sorted(raw_paths):
            if path.name.startswith("part@") and path.suffix == ".xml":
                latest[path.parent.name] = path  # sorted by date: the newest wins
        out: list[Converted] = []
        for native, path in latest.items():
            listed = jurisdictions.instrument(native, "US")
            done = convert_cfr(path, native, self.licence_id, listed.short_name if listed else native,
                               listed.title_en if listed else "", self._kept(listed))
            if done is None:
                self.messages.append(f"{native}: no held sections found in {path.name}; skipped.")
            else:
                out.append(done)
        return out
