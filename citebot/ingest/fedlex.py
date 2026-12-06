"""Swiss federal law from Fedlex's official Akoma Ntoso XML (Classified Compilation).

fetch(): for each SR in aliases.CH_ACTS, ask the Fedlex SPARQL endpoint for the
consolidation in force today (not the newest one: a consolidation that applies from
a later date is skipped until that date), then for that consolidation's XML files,
read from jolux:isExemplifiedBy (file URLs are never guessed). The endpoint can
answer HTTP 200 with an HTML error page, so every reply must parse as SPARQL JSON.
German, French and Italian are authoritative; English, when present, is an
unofficial translation.

convert(): articles by their AKN eId. Footnotes (authorialNote) stay where they are
printed as their running number ("für:117") and their text is kept as a note under
the article (eId art_12__note_116), so the shown text is Fedlex's, unmodified.
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.aliases import CH_ACTS, CH_ARTICLES, SHORT
from citebot.ingest.base import Converted, Converter, Fetcher
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

ENDPOINT = "https://fedlex.data.admin.ch/sparqlendpoint"
AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"
LANGUAGES = ("de", "fr", "it", "en")
OFFICIAL = ("de", "fr", "it")
SPARQL_JSON = "application/sparql-results+json"

_INLINE = {"b", "i", "u", "sup", "sub", "ref", "inline", "span", "term", "date", "abbr", "def", "mref", "rref"}
_STAND = re.compile(r"\((?:Stand am|état le|stato|Status as of|Stato al)\s+([^)]+)\)")
# art_12, art_2_a (Art. 2a), art_3_bis (Art. 3bis), art_37_g_bis (Art. 37gbis). A range
# of repealed articles is art_3_6 or art_29_a_29_f (Art. 3–6, Art. 29a–29f): not one
# citable article, so it does not match.
_ARTICLE_EID = re.compile(r"^art_[0-9]+(?:_[a-z]+){0,2}$")
_LATIN = re.compile(
    r"bis|ter|quater|quinquies|sexies|septies|octies|novies|decies|undecies|duodecies|"
    r"tredecies|quaterdecies|quindecies|sedecies|septiesdecies|duodevicies|undevicies|vicies"
)

_CURRENT = """PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT DISTINCT ?cons ?date WHERE {{
  ?cc a jolux:ConsolidationAbstract ; jolux:classifiedByTaxonomyEntry ?entry .
  ?entry skos:notation ?notation . FILTER(str(?notation) = "{sr}")
  ?cons jolux:isMemberOf ?cc ; jolux:dateApplicability ?date .
  FILTER(?date <= "{today}"^^<http://www.w3.org/2001/XMLSchema#date>)
}} ORDER BY DESC(?date) LIMIT 1"""

# Consolidations that apply from a later date, for the update report.
_LATER = """PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT DISTINCT ?cons ?date WHERE {{
  ?cc a jolux:ConsolidationAbstract ; jolux:classifiedByTaxonomyEntry ?entry .
  ?entry skos:notation ?notation . FILTER(str(?notation) = "{sr}")
  ?cons jolux:isMemberOf ?cc ; jolux:dateApplicability ?date .
  FILTER(?date > "{today}"^^<http://www.w3.org/2001/XMLSchema#date>)
}} ORDER BY ?date"""

_FILES = """PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
SELECT DISTINCT ?url WHERE {{
  <{cons}> jolux:isRealizedBy ?expression .
  ?expression jolux:isEmbodiedBy ?manifestation .
  ?manifestation jolux:isExemplifiedBy ?url .
  FILTER(CONTAINS(STR(?url), "/xml/"))
}}"""


class SparqlError(RuntimeError):
    """The endpoint answered, but not with SPARQL JSON (often an HTML error page)."""


def bindings(path: Path) -> list[dict[str, str]]:
    """The rows of a saved SPARQL JSON reply, or SparqlError."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        body = json.loads(raw)
        rows = body["results"]["bindings"]
        if not isinstance(body["head"]["vars"], list) or not isinstance(rows, list):
            raise TypeError
    except (ValueError, KeyError, TypeError) as error:
        start = " ".join(raw[:120].split())
        raise SparqlError(f"Fedlex SPARQL reply is not SPARQL JSON ({path.name}): {start!r}") from error
    return [{key: value.get("value", "") for key, value in row.items()} for row in rows]


@register
class FedlexConverter(Converter):
    name = "fedlex"
    jurisdiction = "ch"
    licence_id = "fedlex-publv"
    description = "Swiss federal law, official AKN XML from Fedlex (de, fr, it; en unofficial)."

    def __init__(self, today: date | None = None, fetcher: Fetcher | None = None) -> None:
        super().__init__()
        self.today = today
        self.fetcher = fetcher

    def fetch(self, raw_dir: Path) -> list[Path]:
        fetcher = self.fetcher or Fetcher(min_interval=self.min_interval)
        today = (self.today or date.today()).isoformat()
        out: list[Path] = []
        for sr in CH_ACTS:
            base = raw_dir / sr
            current = self._query(fetcher, _CURRENT.format(sr=sr, today=today), base / "current.json")
            if not current:
                self.messages.append(f"SR {sr}: no consolidation in force on {today}; skipped.")
                continue
            self._later(fetcher, sr, today, base / "later.json")
            consolidation, version = current[0]["cons"], current[0]["date"]
            folder = base / version
            files = self._query(fetcher, _FILES.format(cons=consolidation), folder / "files.json")
            urls = {}
            for row in files:
                found = re.search(r"/([a-z]{2})/xml/", row["url"])
                if found and found.group(1) in LANGUAGES:
                    urls[found.group(1)] = row["url"]
            if "de" not in urls:
                self.messages.append(f"SR {sr} {version}: no German XML listed; skipped.")
                continue
            for language in LANGUAGES:
                if language in urls:
                    out.append(fetcher.get(urls[language], folder / f"{language}.xml").path)
            source = folder / "source.json"
            source.write_text(json.dumps(
                {"sr": sr, "consolidation": consolidation, "date": version, "files": urls}, indent=1, sort_keys=True,
            ), encoding="utf-8")
            out.append(source)
        return out

    def _later(self, fetcher: Fetcher, sr: str, today: str, dest: Path) -> None:
        """Consolidations of this act that apply after today. A failure only costs the listing."""
        try:
            rows = self._query(fetcher, _LATER.format(sr=sr, today=today), dest)
        except (SparqlError, OSError, ValueError, KeyError) as error:
            self.messages.append(f"SR {sr}: later consolidations not listed ({error.__class__.__name__}).")
            return
        for row in rows:
            if row.get("date"):
                self.future.append({"jurisdiction": "ch", "native_id": sr, "date": row["date"],
                                    "source": "Fedlex consolidation " + row.get("cons", "")})

    def _query(self, fetcher: Fetcher, query: str, dest: Path) -> list[dict[str, str]]:
        url = ENDPOINT + "?" + urllib.parse.urlencode({"query": query})
        fetcher.get(url, dest, headers={"Accept": SPARQL_JSON})
        return bindings(dest)

    def raw_files(self, raw_dir: Path) -> list[Path]:
        return sorted(raw_dir.rglob("source.json")) if raw_dir.exists() else []

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        out: list[Converted] = []
        for source in sorted(path for path in raw_paths if path.name == "source.json"):
            info = json.loads(source.read_text(encoding="utf-8"))
            for language in LANGUAGES:
                path = source.parent / f"{language}.xml"
                if language in info["files"] and path.exists():
                    out.append(convert_file(path, info, language))
        return out


def convert_file(path: Path, info: dict, language: str) -> Converted:
    root = ET.parse(path).getroot()
    act = root.find(f"{AKN}act")
    if act is None:
        raise ValueError(f"{path}: no <act>")
    sr = info["sr"]
    version = info["date"]
    numbers = {id(note): index for index, note in enumerate(act.iter(f"{AKN}authorialNote"), start=1)}

    ident = act.find(f"{AKN}meta/{AKN}identification/{AKN}FRBRWork")
    enacted = next(
        (d.get("date") for d in ident.findall(f"{AKN}FRBRdate") if d.get("name") == "jolux:dateDocument"), ""
    )
    title, stand = _preface(act.find(f"{AKN}preface"), numbers)
    uri = work_uri("ch", enacted, sr) if enacted else work_uri("ch", sr)
    path_part = info["consolidation"].split("/eli/", 1)[1].rsplit("/", 1)[0]
    work = Work(
        work_uri=uri, jurisdiction="ch", doc_type="ordinance" if title.lower().startswith("verordnung") else "act",
        native_id=sr, short_name=SHORT.get(sr, sr), title=title, official_languages=OFFICIAL,
    )
    official = language in OFFICIAL
    expression = Expression(
        expr_uri=expr_uri(uri, language, version), work_uri=uri, language=language, version_date=version,
        authoritative=official, translation="" if official else "unofficial", in_force_from=version,
        consolidated=True, source_url=f"https://www.fedlex.admin.ch/eli/{path_part}/{language}",
        source_format="akn", licence_id="fedlex-publv", fetched_at=_mtime(path), eli=info["consolidation"],
        note="Swiss federal law is official in German, French and Italian." if official
        else "Unofficial English translation published on Fedlex. Only the German, French and Italian texts are official.",
    )
    keep = CH_ARTICLES.get(sr)
    provisions: list[Provision] = []
    seen: set[str] = set()
    body = act.find(f"{AKN}body")
    # Footnotes can quote an article (with the same eId); only the act's own articles count.
    quoted = {id(inner) for note in body.iter(f"{AKN}authorialNote") for inner in note.iter(f"{AKN}article")}
    for article in body.iter(f"{AKN}article"):
        akn_eid = article.get("eId", "")
        if id(article) in quoted or not _ARTICLE_EID.match(akn_eid):
            continue
        number = akn_eid[len("art_"):].replace("_", "")
        heading = article.find(f"{AKN}heading")
        heading_text = _flat(_text(heading, numbers, notes=False)) if heading is not None else ""
        # Fedlex sometimes puts the Latin suffix of the number at the start of the heading
        # (Art. 126ztredecies has eId art_126_z and <heading><sup>tredecies</sup>…). It is
        # printed as part of the number, so it goes back there; no word changes.
        lead = heading.find(f"{AKN}sup") if heading is not None else None
        if (lead is not None and heading.text in (None, "") and list(heading).index(lead) == 0
                and _LATIN.fullmatch((lead.text or "").strip())):
            number += lead.text.strip()
            heading_text = _flat(heading_text[len(lead.text.strip()):])
        if number in seen or (keep is not None and number not in keep):
            continue
        parts = [child for child in article if child.tag not in (f"{AKN}num", f"{AKN}heading")]
        # A repealed article is printed as its number and a footnote ("Aufgehoben durch ..."):
        # it is kept with an empty body, and the footnote is shown under it.
        text = _flat(" ".join(_text(child, numbers) for child in parts))
        seen.add(number)
        own = eid(number)
        provisions.append(Provision(
            expr_uri=expression.expr_uri, eid=own, num=f"Art. {number}", heading=heading_text,
            text=text, sort_key=sort_key(number), as_of=stand,
        ))
        provisions.extend(_notes(article, own, sort_key(number), numbers, expression.expr_uri, stand))
    # Transitional and final provisions of amendments ("Übergangsbestimmung zur Änderung
    # vom …", "Schlussbestimmungen der Änderung vom …") are printed after the last article
    # without an article number. They are kept as their own provisions (trans_1, …),
    # outside the articles view, so their text is not lost.
    if keep is None:
        index = 0
        blocks = [el for el in body.iter() if el.tag in (f"{AKN}transitional", f"{AKN}proviso")]
        for block in blocks:
            if id(block) in quoted or block.find(f".//{AKN}article") is not None:
                continue  # numbered articles inside are read above
            index += 1
            own, order = f"trans_{index}", f"~trans/{index:04d}"
            heading = block.find(f"{AKN}heading")
            parts = [child for child in block if child.tag != f"{AKN}heading"]
            provisions.append(Provision(
                expr_uri=expression.expr_uri, eid=own, num="",
                heading=_flat(_text(heading, numbers, notes=False)) if heading is not None else "",
                text=_flat(" ".join(_text(child, numbers) for child in parts)), sort_key=order, as_of=stand,
            ))
            provisions.extend(_notes(block, own, order, numbers, expression.expr_uri, stand))
    return work, expression, provisions


def _notes(element, own: str, order: str, numbers, expr: str, stand: str) -> list[Provision]:
    """The footnotes printed with a provision, as notes under it (own__note_116)."""
    out = []
    for note in element.iter(f"{AKN}authorialNote"):
        marker = numbers[id(note)]
        out.append(Provision(
            expr_uri=expr, eid=f"{own}__note_{marker}", num=str(marker), heading="",
            text=_flat("".join(_text(child, numbers) for child in note)), parent_eid=own,
            sort_key=f"{order}/{marker:06d}", as_of=stand,
        ))
    return out


def _preface(preface, numbers) -> tuple[str, str]:
    """(title as printed, the 'Stand am' date as printed)."""
    if preface is None:
        return "", ""
    title = stand = ""
    lines = [_flat(_text(p, numbers, notes=False)) for p in preface.findall(f"{AKN}p")]
    doc_title = preface.find(f".//{AKN}docTitle")
    if doc_title is not None:
        title = _flat(_text(doc_title, numbers, notes=False))
    for line in lines:
        if line.startswith("(") and title and not _STAND.search(line):
            title = f"{title} {line}"
        found = _STAND.search(line)
        if found:
            stand = found.group(1).strip()
    return title, stand


def _text(element, numbers, notes: bool = True) -> str:
    """Text as printed: inline markup joined, blocks separated by a space, each footnote
    replaced by its running number (or dropped with notes=False)."""
    if element is None:
        return ""
    local = element.tag.rsplit("}", 1)[-1]
    if local == "authorialNote":
        return str(numbers.get(id(element), "")) if notes else ""
    if local == "br":
        return " " + (element.tail or "")
    pieces = [element.text or ""]
    for child in element:
        child_local = child.tag.rsplit("}", 1)[-1]
        inner = _text(child, numbers, notes)
        if child_local in _INLINE or child_local == "authorialNote":
            pieces.append(inner if child_local != "br" else inner)
        elif child_local == "br":
            pieces.append(inner)
            continue
        else:
            pieces.append(" " + inner + " ")
        if child_local != "br":
            pieces.append(child.tail or "")
    return "".join(pieces)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _mtime(path: Path) -> str:
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return ""
    return datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
