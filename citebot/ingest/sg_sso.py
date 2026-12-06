"""Singapore statutes from Singapore Statutes Online (SSO, sso.agc.gov.sg), as HTML.

SSO publishes no Akoma Ntoso. fetch() downloads one whole-Act page per Act; convert() reads those
files offline: one provision per section, each numbered paragraph on its own line, with the
amendment notes ("[34/2012]") kept as SSO prints them.

How SSO may be used (Terms of Use, clause 13, read 2026-12-06): automated extraction only between
03:00 and 07:00 Singapore time (19:00-23:00 UTC), and SSO sits behind a WAF that answers quick or
repeated requests with an empty HTTP 202 or a 403. So this converter does NOT use the generic
Fetcher (which retries): it asks for one page every 65 seconds, only inside the window, and stops
at the first refusal. Outside the window it uses the files already on disk and says so.

The licence entry `sso-agc` keeps terms_checked_on empty until the owner approves selling under
the Terms; with it empty, `update` never fetches or builds Singapore text.
"""

from __future__ import annotations

import html
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:  # ingest-only dependency (pip install "citebot[ingest]"); the running bot never needs it
    from bs4 import BeautifulSoup, NavigableString, Tag
except ImportError:  # pragma: no cover
    BeautifulSoup = NavigableString = Tag = None

from citebot.ingest.base import Converted, Converter, user_agent
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

BASE = "https://sso.agc.gov.sg"
WINDOW_UTC = (19, 23)  # 03:00-07:00 in Singapore (UTC+8)
SPACING = 65  # seconds between two requests; SSO's WAF answers faster ones with an empty 202
_CODE = re.compile(r"^([A-Za-z]+)([0-9]{4})$")
_NUMBER = re.compile(r"^\s*([0-9]+[A-Za-z]*)\s*\.?\s*$")
_VERSION = re.compile(r"Current version\s+as at\s+(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})")
_REPEALED = re.compile(r"^\[?\s*(repealed|deleted|omitted|spent)\b", re.IGNORECASE)
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_LEVEL = re.compile(r"^p\d_1$")


def in_window(now: datetime | None = None) -> bool:
    """True from 19:00 to 23:00 UTC, which is 03:00-07:00 in Singapore."""
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return WINDOW_UTC[0] <= moment.hour < WINDOW_UTC[1]


def next_window(now: datetime | None = None) -> datetime:
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start = moment.replace(hour=WINDOW_UTC[0], minute=0, second=0, microsecond=0)
    return start if moment < start else start + timedelta(days=1)


def act_url(code: str) -> str:
    return f"{BASE}/Act/{code}"


def whole_url(code: str) -> str:
    return f"{BASE}/Act/{code}?WholeDoc=1"


def native_parts(code: str) -> tuple[str, str]:
    """'SFA2001' -> ('SFA', '2001')."""
    found = _CODE.match(code)
    if not found:
        raise ValueError(f"Not an SSO Act code: {code}")
    return found.group(1), found.group(2)


def _squash(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _classes(tag: Tag) -> list[str]:
    return tag.get("class") or []


class _Lines:
    """Lines of one section. Plain text is gathered into a buffer; a numbered-paragraph table
    (class p1_1, p2_1 ...) flushes the buffer and puts each of its rows on its own line."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.buffer: list[str] = []

    def flush(self) -> None:
        text = _squash("".join(self.buffer))
        self.buffer = []
        if text:
            self.lines.append(text)

    def walk(self, node: Tag) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                self.buffer.append(str(child))
            elif child.name in {"script", "style"}:
                continue
            elif child.name == "a" and child.get("name") and not child.get_text(strip=True):
                continue
            elif child.name == "table" and any(_LEVEL.match(c) for c in _classes(child)):
                self.flush()
                for row in child.find_all("tr", recursive=False) or child.find("tbody").find_all("tr", recursive=False):
                    self.row(row)
            elif child.name == "div" and "amendNote" in _classes(child):
                self.buffer.append(" " + child.get_text())  # "[34/2012]", kept as SSO prints it
            elif child.name in {"table", "tr", "tbody", "td", "div", "span", "em", "strong", "i", "b", "sup", "sub", "a"}:
                prose = child.name == "td" and any(c.endswith("Txt") and c.startswith("prov") for c in _classes(child))
                if prose:
                    self.flush()
                self.walk(child)
            else:
                self.buffer.append(child.get_text())

    def row(self, row: Tag) -> None:
        cells = row.find_all("td", recursive=False)
        if len(cells) < 2:
            self.walk(row)
            self.flush()
            return
        number = _squash(cells[0].get_text())
        self.buffer = [number, " "]
        for cell in cells[1:]:
            self.walk(cell)
        self.flush()


def _version(page: str) -> str:
    found = _VERSION.search(_squash(html.unescape(re.sub(r"<[^>]+>", " ", page))))
    if not found or found.group(2).lower() not in _MONTHS:
        return ""
    return f"{int(found.group(3)):04d}-{_MONTHS[found.group(2).lower()]:02d}-{int(found.group(1)):02d}"


def _title(soup: BeautifulSoup, fallback: str) -> str:
    node = soup.select_one(".legis-title") or soup.find("title")
    text = _squash(node.get_text()) if node else ""
    text = re.sub(r"\s*[-–—|]\s*Singapore Statutes Online.*$", "", text).strip()
    return text or fallback


def sections(page: str) -> list[tuple[str, str, str]]:
    """(number, heading, body) for every section the page prints; a repealed one is left out."""
    soup = BeautifulSoup(page, "html.parser")
    root = soup  # a saved file may hold several pages, each with its own legisContent
    found: list[tuple[str, str, str]] = []
    for block in root.find_all("div", class_="prov1"):
        header = block.find("td", class_="prov1Hdr")
        body_cell = block.find("td", class_="prov1Txt")
        strong = body_cell.find("strong") if body_cell else None
        number = _NUMBER.match(_squash(strong.get_text())) if strong else None
        if not number:
            continue
        heading = _squash(header.get_text()) if header else ""
        strong.extract()
        collector = _Lines()
        collector.walk(body_cell)
        collector.flush()
        if collector.lines:  # SSO prints a dash between "287." and "(1)"
            collector.lines[0] = collector.lines[0].lstrip("—–- ")
        body = "\n".join(collector.lines)
        if not body or _REPEALED.match(_squash(body)) or _REPEALED.match(heading):
            continue
        found.append((number.group(1), heading, body))
    return found


def convert_file(path: Path, code: str, licence_id: str, short: str, title_en: str = "") -> Converted | None:
    """One Act: (Work, Expression, [section Provisions]), or None without a section or a version stamp."""
    page = path.read_text(encoding="utf-8", errors="replace")
    version = _version(page)
    held = sections(page)
    if not version or not held:
        return None
    kind, year = native_parts(code)
    uri = work_uri("sg", "act", year, code)
    expression = Expression(
        expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=act_url(code),
        source_format="html", licence_id=licence_id, fetched_at=_mtime(path),
        note="Text as Singapore Statutes Online prints it for the current version on the version date, "
             "with the amendment notes SSO prints. Schedules are not held.",
    )
    provisions: list[Provision] = []
    seen: set[str] = set()
    for number, heading, body in held:
        if number.lower() in seen:
            continue
        seen.add(number.lower())
        provisions.append(Provision(
            expr_uri=expression.expr_uri, eid=eid(number), num=f"Section {number}", heading=heading,
            text=body, sort_key=sort_key(number), as_of=version,
        ))
    soup = BeautifulSoup(page, "html.parser")
    work = Work(uri, "sg", "act", code, short, _title(soup, title_en or short), ("en",))
    return work, expression, provisions


def _mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def looks_whole(page: str, minimum: int = 5) -> bool:
    """A whole-Act page prints many sections; a WAF page, an empty body or a lazy-load shell does not."""
    return len(re.findall(r'class="prov1"', page)) >= minimum


@register
class SgSsoConverter(Converter):
    name = "sg-sso"
    jurisdiction = "sg"
    licence_id = "sso-agc"
    min_interval = float(SPACING)
    description = "Singapore Acts from Singapore Statutes Online, as in force today (HTML)."

    def __init__(self, acts: list[str] | None = None, now=None, opener=None, sleep=time.sleep) -> None:
        super().__init__()
        self.acts = acts
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.opener = opener or self._open
        self.sleep = sleep

    def _targets(self) -> list[str]:
        from citebot import jurisdictions

        if self.acts is not None:
            return list(self.acts)
        return [inst.native_id for inst in jurisdictions.instruments("SG") if not inst.link_only]

    @staticmethod
    def _open(url: str) -> tuple[int, bytes]:
        request = urllib.request.Request(url, headers={"User-Agent": user_agent()})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b""

    def fetch(self, raw_dir: Path) -> list[Path]:
        out: list[Path] = []
        asked = False
        stopped = False
        for code in self._targets():
            dest = raw_dir / code / "whole.html"
            if stopped or not in_window(self.now()):
                if dest.exists():
                    out.append(dest)
                if not stopped:
                    self.messages.append(
                        f"{code}: outside the SSO extraction window (19:00-23:00 UTC); "
                        f"{'kept the file on disk' if dest.exists() else 'nothing on disk, not fetched'}.")
                continue
            if asked:
                self.sleep(SPACING)
            asked = True
            status, body = self.opener(whole_url(code))
            page = body.decode("utf-8", errors="replace")
            if status != 200 or not looks_whole(page):
                stopped = True  # no retry after a refusal: a second quick request makes the block longer
                self.messages.append(
                    f"{code}: SSO answered HTTP {status} ({len(body)} bytes, "
                    f"{'not a whole-Act page' if status == 200 else 'refused'}); stopped, nothing more fetched tonight.")
                if dest.exists():
                    out.append(dest)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(body)
            out.append(dest)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        out: list[Converted] = []
        for path in sorted(p for p in raw_paths if p.suffix == ".html"):
            code = path.parent.name
            listed = jurisdictions.instrument(code, "SG")
            short = listed.short_name if listed else code
            converted = convert_file(path, code, self.licence_id, short, listed.title_en if listed else "")
            if converted is None:
                self.messages.append(f"{code}: no sections or version stamp found in {path.name}; skipped.")
                continue
            out.append(converted)
        return out


def main(argv: list[str]) -> int:
    """python -m citebot.ingest.sg_sso probe CODE [CODE ...]  (inside the window only)
    Fetches each page once, 65 s apart, into a scratch folder and prints what was found."""
    if len(argv) < 3 or argv[1] != "probe":
        print(main.__doc__)
        return 2
    scratch = Path(argv[2]) if argv[2].startswith(("/", ".")) or ":" in argv[2] else None
    codes = argv[3:] if scratch else argv[2:]
    scratch = scratch or Path("data/raw-probe/sg")
    if not in_window():
        print(f"Outside the SSO extraction window; next opens {next_window():%Y-%m-%d %H:%M} UTC. Nothing requested.")
        return 1
    converter = SgSsoConverter(acts=codes)
    for path in converter.fetch(scratch):
        page = path.read_text(encoding="utf-8", errors="replace")
        print(f"{path}: {len(page)} bytes, {len(sections(page))} sections, version {_version(page) or '?'}")
    print("\n".join(converter.messages))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
