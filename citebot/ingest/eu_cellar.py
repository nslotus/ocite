"""EU acts from the Publications Office's Cellar (the same documents as EUR-Lex).

For each act in aliases.EU, fetch() asks the Cellar SPARQL endpoint which consolidated versions
exist (CELEX 0yyyyXnnnn-YYYYMMDD) and downloads the latest one that applies today as XHTML
(CONVEX) by content negotiation. An act with no consolidated version, or only the initial one
for which Cellar has no English text, is read from its Official Journal XHTML instead. When a
later consolidation exists but has no English text, the act is left out, so a strict pack fails
rather than serve older wording. Versions dated later are listed for the update report.
convert() reads the pages offline. No local corpus is needed.

Licence eu-cellar (citebot/licences.json): Commission Decision 2011/833/EU and the CC BY 4.0
EUR-Lex policy, the same attribution footer as EUR-Lex.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
from datetime import date, datetime, timezone
from html import unescape
from pathlib import Path

from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register

ENDPOINT = "https://publications.europa.eu/webapi/rdf/sparql"
RESOURCE = "http://publications.europa.eu/resource/celex/{cons}"
SPARQL_JSON = "application/sparql-results+json"
_CONS = re.compile(r"^0(\d{4}[RLD]\d{4})-(\d{4})(\d{2})(\d{2})$")

_QUERY = """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
SELECT DISTINCT ?celex WHERE {{
  ?work cdm:resource_legal_id_celex ?celex .
  VALUES ?prefix {{ {prefixes} }}
  FILTER(STRSTARTS(STR(?celex), ?prefix))
}} ORDER BY ?celex"""


def consolidations(rows: list[str]) -> dict[str, list[tuple[str, str]]]:
    """CELEX 3... -> [(consolidated CELEX, YYYY-MM-DD)], oldest first, from the endpoint's rows."""
    out: dict[str, list[tuple[str, str]]] = {}
    for value in rows:
        found = _CONS.match(value.strip())
        if found:
            act, year, month, day = found.groups()
            out.setdefault("3" + act, []).append((value.strip(), f"{year}-{month}-{day}"))
    return {key: sorted(set(items), key=lambda item: item[1]) for key, items in out.items()}


# Cellar's first consolidation of an act is dated at its publication, days after adoption.
ORIGINAL_WINDOW_DAYS = 60
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december")
_ADOPTED = re.compile(r"\bof (\d{1,2}) (" + "|".join(_MONTHS) + r") (\d{4})\b", re.I)


def document_date(title: str) -> str:
    """The date the act's title gives it ('... of 14 December 2022 ...'), or ''."""
    found = _ADOPTED.search(title)
    if not found:
        return ""
    day, month, year = found.groups()
    return f"{year}-{_MONTHS.index(month.lower()) + 1:02d}-{int(day):02d}"


@register
class EuCellarConverter(Converter):
    name = "eu-cellar"
    jurisdiction = "eu"
    licence_id = "eu-cellar"
    # Cellar publishes no rate limit; one request every two seconds.
    min_interval = 2.0
    description = "EU acts in aliases.EU from Cellar: the consolidated version in force, else the OJ text."

    def __init__(self, today: date | None = None, fetcher: Fetcher | None = None,
                 celexes: list[str] | None = None) -> None:
        super().__init__()
        self.today = today
        self.fetcher = fetcher
        self.celexes = celexes

    def _targets(self) -> list[str]:
        from citebot.aliases import EU

        return list(self.celexes) if self.celexes is not None else sorted(set(EU.values()))

    def fetch(self, raw_dir: Path) -> list[Path]:
        from citebot.ingest.fedlex import bindings

        # The listing query scans every CELEX number and can take a minute or two.
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval, timeout=240, retries=2)
        today = (self.today or date.today()).isoformat()
        targets = self._targets()
        prefixes = " ".join(f'"0{celex[1:]}"' for celex in targets)
        listing = raw_dir / "consolidations.json"
        url = ENDPOINT + "?" + urllib.parse.urlencode({"query": _QUERY.format(prefixes=prefixes)})
        fetcher.get(url, listing, headers={"Accept": SPARQL_JSON})
        found = consolidations([row.get("celex", "") for row in bindings(listing)])
        out: list[Path] = []
        for celex in targets:
            versions = found.get(celex, [])
            current = [item for item in versions if item[1] <= today]
            for cons, when in versions:
                if when > today:
                    self.future.append({"jurisdiction": "eu", "native_id": celex, "date": when,
                                        "source": f"EUR-Lex consolidated version {cons}"})
            folder = raw_dir / celex
            source = folder / "source.json"
            info = None
            if current:
                cons, when = current[-1]
                page = folder / f"{cons}.xhtml"
                if self._page(fetcher, cons, page):
                    info = {"celex": celex, "consolidation": cons, "date": when, "page": page.name}
                elif len(current) > 1:
                    self.messages.append(f"{celex}: Cellar has no English XHTML for {cons}, which is later than "
                                         "the original; left out, so older wording is not served.")
                else:
                    info = self._original(fetcher, celex, folder, first=when)
            else:
                info = self._original(fetcher, celex, folder)
            if info is None:
                # A source.json from an earlier run must not stand in for what could not be read now.
                source.unlink(missing_ok=True)
                continue
            source.write_text(json.dumps(info, indent=1, sort_keys=True), encoding="utf-8")
            out += [folder / info["page"], source]
        return out

    def _page(self, fetcher: Fetcher, celex: str, dest: Path) -> bool:
        try:
            fetcher.get(RESOURCE.format(cons=celex), dest,
                        headers={"Accept": "application/xhtml+xml", "Accept-Language": "eng"})
        except urllib.error.HTTPError as error:
            self.messages.append(f"{celex}: Cellar has no English XHTML (HTTP {error.code}).")
            return False
        return True

    def _original(self, fetcher: Fetcher, celex: str, folder: Path, first: str = "") -> dict | None:
        """The Official Journal text, dated as its title dates the act. `first` is the date of the
        only consolidation listed, when Cellar holds no English text of it."""
        page = folder / f"{celex}.oj.xhtml"
        if not self._page(fetcher, celex, page):
            self.messages.append(f"{celex}: left out.")
            return None
        when = document_date(page_title(page.read_text(encoding="utf-8", errors="replace")))
        if not when:
            self.messages.append(f"{celex}: the OJ page's title gives no date; left out.")
            return None
        if first and (date.fromisoformat(first) - date.fromisoformat(when)).days > ORIGINAL_WINDOW_DAYS:
            self.messages.append(f"{celex}: the only consolidated version ({first}) is well after the act "
                                 f"({when}) and has no English text; left out, so older wording is not served.")
            return None
        self.messages.append(f"{celex}: no English consolidated text; the Official Journal text is used.")
        return {"celex": celex, "consolidation": celex, "date": when, "page": page.name, "original": True}

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        out: list[Converted] = []
        for source in sorted(path for path in raw_paths if path.name == "source.json"):
            info = json.loads(source.read_text(encoding="utf-8"))
            page = source.parent / info["page"]
            if not page.exists():
                self.messages.append(f"{info['celex']}: {page.name} missing; skipped.")
                continue
            converted = convert_page(page, info, self.licence_id)
            if converted is None:
                self.messages.append(f"{info['celex']}: {page.name} has no articles (not a CONVEX page?); skipped.")
                continue
            out.append(converted)
        return out


def _mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_ARTICLE = re.compile(r'<div class="eli-subdivision" id="art_([0-9]+[a-z]*)">')
# A self-closing <div/> (empty table cells in CRR) opens nothing: counted, an article never ends.
_DIV = re.compile(r"<div\b(?![^<>]*/>)|</div>")
# Formulas are published as pictures. Say so, rather than leave a gap that reads as complete.
_PICTURE = re.compile(r"<img\b[^>]*>")
PICTURE_NOTE = " [formula or figure not shown: see the official text] "
# Amendment markers (▼B, ▼M1, ►C1 ... ◄): where an amendment starts and ends, not text.
_MARKER_BLOCK = re.compile(r'<p class="(?:modref|arrow|footnote|oj-note)"[^>]*>.*?</p>', re.S)
# An opening arrow carries a code (B, M1, C2, A3); the closing arrow ◄ never does, so the
# capital letter after it is text.
_MARKER = re.compile(r"[▼►]\s*(?:[ABCM]\d*(?![A-Za-z]))?")
_CLOSER = re.compile(r"\s*◄")
_SPACE = r"(?:\s|&nbsp;|&#160;|\xa0)*"
# Footnote references, "( 1 )" with the link to the note: consolidated pages, then OJ pages.
_NOTE_REF = re.compile(
    _SPACE + r'\(' + _SPACE + r'<a\b[^>]*href="#E\d+"[^>]*>\s*<span class="superscript">[^<]*</span>\s*</a>'
    + _SPACE + r"\)"
    + "|" + _SPACE + r'<a\b[^>]*href="#ntr[^"]*"[^>]*>\s*\(\s*<span class="oj-super oj-note-tag">[^<]*</span>\s*\)\s*</a>')
_TITLE = re.compile(r'<p[^>]*class="(?:title-doc-first|title-doc-last|oj-doc-ti)"[^>]*>(.*?)</p>', re.S)
_HEADING = re.compile(r'<p[^>]*class="(?:stitle-article-norm|oj-sti-art)"[^>]*>(.*?)</p>', re.S)
# The title box under an article number. Some consolidations give its paragraph a plain class.
_HEADING_BOX = re.compile(r'<div class="eli-title"[^>]*>\s*<p[^>]*>(.*?)</p>', re.S)
_MAIN_TITLE = re.compile(r'<div class="eli-main-title"[^>]*>')
# A power, as in 10 to the 25th: kept apart from its base, not run into it.
_POWER = re.compile(r'\s*<span class="(?:oj-super|superscript)">\s*(\d+)\s*</span>')


def _element(html: str, start: int) -> str:
    """The <div> that opens at `start`, up to its own closing tag."""
    depth = 0
    for found in _DIV.finditer(html, start):
        depth += 1 if found.group(0) == "<div" else -1
        if depth == 0:
            return html[start:found.end()]
    return html[start:]

# Data tables only: a ruled border, or oj-table. Unruled tables lay out the OJ's numbered lists.
_DATA_TABLE = re.compile(r'<table\b[^>]*(?:border="1"|class="oj-table")[^>]*>.*?</table>', re.S)


def _ruled(table: re.Match) -> str:
    """Keep cells and rows apart: run together, a table of risk weights cannot be read."""
    marked = re.sub(r"</t[dh]>(\s*<t[dh]\b)", r" | \1", table.group(0))
    return re.sub(r"</tr>((?:\s|</?tbody>|</?thead>)*<tr\b)", r" ‖ \1", marked)


def _text(fragment: str) -> str:
    fragment = _DATA_TABLE.sub(_ruled, fragment)
    cleaned = _POWER.sub(r"^\1", _NOTE_REF.sub("", _MARKER_BLOCK.sub(" ", _PICTURE.sub(PICTURE_NOTE, fragment))))
    plain = unescape(re.sub(r"<[^>]+>", " ", cleaned)).replace("\xa0", " ")
    return " ".join(_MARKER.sub(" ", _CLOSER.sub("", plain)).split())


def page_title(html: str) -> str:
    """The act's title from the page's title block, with the all-capitals first line in sentence case."""
    block = _MAIN_TITLE.search(html)
    scope = _element(html, block.start()) if block else html
    parts = [part for part in (_text(found) for found in _TITLE.findall(scope)) if part]
    if parts and parts[0].replace(" No ", " NO ") == parts[0].replace(" No ", " NO ").upper():
        first = parts[0].capitalize()
        for lower, proper in (("(eu) no ", "(EU) No "), ("(eu)", "(EU)"), ("(ec)", "(EC)"), ("(eec)", "(EEC)"), ("/eu", "/EU"), ("/ec", "/EC"),
                              ("european parliament", "European Parliament"), ("council", "Council"),
                              ("commission", "Commission")):
            first = first.replace(lower, proper)
        parts[0] = first
    return " ".join(parts)


def convert_page(page: Path, info: dict, licence_id: str) -> Converted | None:
    """One consolidated act: (Work, Expression, [article Provisions]), or None without articles.
    Text is laid out as the corpus lays out the OJ text: 'Article N Heading body ...'."""
    from citebot.aliases import SHORT
    from citebot.ingest.eu_lcg import EU_LANGUAGES
    from citebot.model import Expression, Provision, Work, eid, eu_work, expr_uri, sort_key
    from citebot.sources import eli_from_celex, eurlex_url

    html = page.read_text(encoding="utf-8", errors="replace")
    celex, version = info["celex"], info["date"]
    uri, doc_type, native = eu_work(celex)
    title = page_title(html) or SHORT.get(celex, celex)
    original = bool(info.get("original"))
    kind = ("Official Journal text (Cellar); later corrigenda are not applied" if original
            else f"Consolidated version {info['consolidation']} (Cellar)")
    expression = Expression(
        expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version,
        authoritative=True, consolidated=not original, in_force_from="" if original else version,
        source_url=eurlex_url(info["consolidation"], False), source_format="html", licence_id=licence_id,
        fetched_at=_mtime(page), eli=eli_from_celex(celex) or "",
        note=f"{kind}. EU legislation is equally authentic in all official languages; "
             "only the Official Journal text is authentic.",
    )
    provisions = []
    seen = set()
    for found in _ARTICLE.finditer(html):
        number = found.group(1)
        if number in seen:
            continue
        seen.add(number)
        block = _element(html, found.start())
        heading_match = _HEADING_BOX.search(block) or _HEADING.search(block)
        heading = _text(heading_match.group(1)) if heading_match else ""
        text = _text(block)
        provisions.append(Provision(
            expr_uri=expression.expr_uri, eid=eid(number), num=f"Article {number}",
            heading=heading, text=text, sort_key=sort_key(number), as_of=version,
        ))
    if not provisions:
        return None
    work = Work(uri, "eu", doc_type, native, SHORT.get(celex, celex), title, EU_LANGUAGES)
    return work, expression, provisions
