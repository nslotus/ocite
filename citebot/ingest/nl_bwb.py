"""Dutch laws from the Basiswettenbestand (BWB) XML saved by hand. Dutch.

Offline only: nothing here contacts a Dutch government host. The search service that locates a law's
XML disallows all robots and wetten.overheid.nl blocks AI crawlers, so each law is downloaded in a
browser into data/raw/nl/ (any file name), then `python -m citebot ingest nl-bwb --offline`.

One provision per 'artikel' in force, its paragraphs (leden) and list items on their own lines. Left
out: repealed and not-yet-in-force articles, articles that only amend another text, and annexes. The
version date is the day the downloaded state took effect (toestand/@inwerkingtreding).

Licence nl-bwb-cc0 (citebot/licences.json): CC0 1.0. The consolidated text is not the official
publication; the Staatsblad is.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

SITE = "https://wetten.overheid.nl"
_SKIP = {"meta-data", "kop", "lidnr", "li.nr"}


def _squash(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _inline(node: ET.Element) -> str:
    """The running text of a node; an editors' note is put in brackets, metadata is dropped."""
    parts = [node.text or ""]
    for child in node:
        if child.tag != "meta-data":
            inner = _inline(child)
            parts.append(f"[{inner}]" if child.tag == "redactie" else inner)
        parts.append(child.tail or "")
    return "".join(parts)


def _lines(node: ET.Element) -> list[str]:
    if node.tag in _SKIP:
        return []
    if node.tag == "al":
        text = _squash(_inline(node))
        return [text] if text else []
    if node.tag == "row":
        cells = [_squash(" ".join(_lines(cell))) for cell in node.findall("entry")]
        return [" | ".join(cell for cell in cells if cell)] if any(cells) else []
    out = [line for child in node for line in _lines(child)]
    label = _squash(node.findtext("lidnr") or node.findtext("li.nr") or "")
    if label and out:
        out[0] = f"{label} {out[0]}"
    return out


def articles(root: ET.Element) -> list[tuple[str, str, str]]:
    """(number, heading, text) for every article in force that has text of its own."""
    body = root.find("wetgeving/wet-besluit/wettekst")
    out, seen = [], set()
    for article in body.iter("artikel") if body is not None else []:
        if article.get("status") != "goed":
            continue
        number = _squash(article.findtext("kop/nr") or "").lower()
        lines = _lines(article)
        if not number or number in seen or not lines or all(line.startswith("[") for line in lines):
            continue
        seen.add(number)
        title = article.find("kop/titel")
        out.append((number, _squash(_inline(title)) if title is not None else "", "\n".join(lines)))
    return out


def convert_file(path: Path, root: ET.Element, licence_id: str, short: str, title: str) -> Converted | None:
    native_id, version = root.get("bwb-id") or "", root.get("inwerkingtreding") or ""
    held = articles(root)
    if not native_id or not version or not held:
        return None
    uri = work_uri("nl", "act", native_id.lower())
    saved = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expression = Expression(
        expr_uri=expr_uri(uri, "nl", version), work_uri=uri, language="nl", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, source_url=f"{SITE}/{native_id}",
        source_format="html", licence_id=licence_id, fetched_at=saved,
        note="Consolidated text from the Basiswettenbestand, not the official publication (Staatsblad). Repealed "
             "and not-yet-in-force articles and annexes are not held.",
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(number), num=f"Art. {number}", heading=heading,
                  text=text, sort_key=sort_key(number), as_of=version)
        for number, heading, text in held
    ]
    work = Work(uri, "nl", "act", native_id, short, title or short, ("nl",))
    return work, expression, provisions


@register
class NlBwbConverter(Converter):
    name = "nl-bwb"
    jurisdiction = "nl"
    licence_id = "nl-bwb-cc0"
    offline_only = True  # never fetched, so the weekly update leaves the Dutch hosts alone
    description = "Dutch laws from Basiswettenbestand XML saved by hand (Dutch)."

    def __init__(self, today: date | None = None, natives: list[str] | None = None) -> None:
        super().__init__()
        self.today = today
        self.natives = natives

    def fetch(self, raw_dir: Path) -> list[Path]:
        return self.raw_files(raw_dir)  # nothing is downloaded

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        newest: dict[str, tuple[str, Path, ET.Element]] = {}
        for path in sorted(p for p in raw_paths if p.suffix.lower() == ".xml"):
            root = ET.parse(path).getroot()
            native, version = root.get("bwb-id") or "", root.get("inwerkingtreding") or ""
            if root.tag != "toestand" or not native:
                self.messages.append(f"{path.name}: not a BWB state file; skipped.")
            elif native not in newest or version > newest[native][0]:
                newest[native] = (version, path, root)
        out: list[Converted] = []
        for native, (_version, path, root) in sorted(newest.items()):
            if self.natives is not None and native not in self.natives:
                continue
            listed = jurisdictions.instrument(native, "NL")
            converted = convert_file(path, root, self.licence_id, listed.short_name if listed else native,
                                     listed.title_en if listed else "")
            if converted is None:
                self.messages.append(f"{native}: no held articles found; skipped.")
                continue
            out.append(converted)
        return out
