"""Estonian laws from Riigi Teataja XML saved by hand. Estonian.

Offline only: nothing here contacts riigiteataja.ee. Each law is downloaded in a browser ("Laadi alla",
"XML failina") into data/raw/ee/ (any file name), then `python -m citebot ingest ee-rt --offline`.

One provision per section (paragrahv) in force, its subsections and points on their own lines. Estonian
law inserts sections with a superscript number (§ 63¹ is not § 631); they are keyed '63s1'. Left out:
repealed sections, sections whose text is only an embedded amendment of another act, and sections the
consolidated text omits. A file that is not in force on the day of the build is refused; the version
date is the day the downloaded wording took effect (kehtivuseAlgus).

Licence ee-rt (citebot/licences.json): legislation is not protected by copyright (Copyright Act § 5),
and the consolidated texts in Riigi Teataja are official (Riigi Teataja Act § 3).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.ingest.base import Converted, Converter
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, work_uri

SITE = "https://www.riigiteataja.ee"
_SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def _name(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]  # the files declare a default namespace


def _children(node: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in node if _name(child) == name]


def _first(node: ET.Element | None, *path: str) -> ET.Element | None:
    for name in path:
        node = next(iter(_children(node, name)), None) if node is not None else None
    return node


def _value(node: ET.Element, *path: str) -> str:
    found = _first(node, *path)
    return " ".join("".join(found.itertext()).split()) if found is not None else ""


def _raised(number: str) -> str:
    return number.translate(_SUPERSCRIPT) if number.isdigit() else f"^{number}"


def _tidy(text: str) -> str:
    """Printed numbers carry their superscript as the literal text '<sup>1</sup>'."""
    text = re.sub(r"<sup>\s*(.*?)\s*</sup>", lambda found: _raised(found.group(1)), text)
    lines = (" ".join(line.replace("\xa0", " ").split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def _inline(node: ET.Element) -> str:
    parts = [(node.text or "").replace("\n", " ")]
    for child in node:
        name = _name(child)
        if name == "reavahetus":
            parts.append("\n")
        elif name == "sup":
            parts.append(_raised(_inline(child).strip()))
        elif name not in ("muutmismarge", "HTMLKonteiner", "viideURID"):
            parts.append(_inline(child))
        parts.append((child.tail or "").replace("\n", " "))
    return "".join(parts)


def _body(node: ET.Element) -> str:
    """The running text of a node's own sisuTekst blocks."""
    runs = []
    for block in _children(node, "sisuTekst"):
        pieces = [_inline(child).strip(" ") for child in block if _name(child) in ("tavatekst", "viide")]
        runs.append(re.sub(r" (?=[,.;:])", "", " ".join(piece for piece in pieces if piece)))
    return _tidy("\n".join(runs))


def _repealed(node: ET.Element) -> bool:
    return any(_value(note, "tavatekst").startswith("Kehtetu") for note in _children(node, "muutmismarge"))


def _part(node: ET.Element) -> list[str]:
    """A subsection (loige) or point (alampunkt) as printed, the points under it following."""
    label = _tidy(_value(node, "kuvatavNr"))
    text = _body(node)
    below = [line for point in _children(node, "alampunkt") for line in _part(point)]
    if not text and not below:
        return [f"{label} [Kehtetu]".strip()] if _repealed(node) else []
    head = f"{label} {text}".strip()
    return ([head] if head else []) + below


def sections(root: ET.Element) -> list[tuple[str, str, str]]:
    """(key, heading, text) for every section that has text in force of its own."""
    out = []
    body = _first(root, "sisu")
    for section in (node for node in (body.iter() if body is not None else []) if _name(node) == "paragrahv"):
        number = _first(section, "paragrahvNr")
        if number is None or not (number.text or "").strip() or number.get("kehtiv") == "0":
            continue  # kehtiv="0": a section no longer in force, printed as a dash
        index = number.get("ylaIndeks", "")
        key = f"{number.text.strip()}s{index}" if index else number.text.strip()
        lines = [line for line in _body(section).split("\n") if line]
        for child in section:
            if _name(child) in ("loige", "alampunkt"):
                lines.extend(_part(child))
        if all(line.startswith("[") or line.endswith("[Kehtetu]") for line in lines):
            continue  # repealed, or omitted from the consolidated text
        out.append((key, _tidy(_value(section, "paragrahvPealkiri")), "\n".join(lines)))
    return out


def _order(key: str) -> str:
    number, _, index = key.partition("s")
    return f"{int(number):06d}s{int(index or 0):03d}"


def printed(key: str) -> str:
    number, _, index = key.partition("s")
    return f"§ {number}{_raised(index) if index else ''}"


def validity(root: ET.Element) -> tuple[str, str]:
    """(first day, last day or '') of the wording in the file."""
    when = ("metaandmed", "kehtivus")
    return _value(root, *when, "kehtivuseAlgus")[:10], _value(root, *when, "kehtivuseLopp")[:10]


def convert_file(path: Path, root: ET.Element, native_id: str, licence_id: str, short: str, title: str) -> Converted | None:
    version, end = validity(root)
    held = sections(root)
    if not held:
        return None
    keys = [key for key, _heading, _text in held]
    if len(keys) != len(set(keys)):
        raise ValueError(f"{path.name}: two sections share a number")
    uri = work_uri("ee", "act", native_id)
    saved = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    edition = _value(root, "metaandmed", "globaalID")
    expression = Expression(
        expr_uri=expr_uri(uri, "et", version), work_uri=uri, language="et", version_date=version,
        authoritative=True, consolidated=True, in_force_from=version, in_force_to=end, source_url=f"{SITE}/akt/{edition}",
        source_format="html", licence_id=licence_id, fetched_at=saved,
        note="Consolidated text from Riigi Teataja. Repealed sections and amendments of other acts are not held.",
    )
    provisions = [
        Provision(expr_uri=expression.expr_uri, eid=eid(key), num=printed(key), heading=heading,
                  text=text, sort_key=_order(key), as_of=version)
        for key, heading, text in held
    ]
    work = Work(uri, "ee", "act", native_id, short, title or short, ("et",))
    return work, expression, provisions


@register
class EeRtConverter(Converter):
    name = "ee-rt"
    jurisdiction = "ee"
    licence_id = "ee-rt"
    offline_only = True  # never fetched: the files are saved by hand
    description = "Estonian laws from Riigi Teataja XML saved by hand (Estonian)."

    def __init__(self, today: date | None = None, natives: list[str] | None = None) -> None:
        super().__init__()
        self.today = today
        self.natives = natives

    def fetch(self, raw_dir: Path) -> list[Path]:
        return self.raw_files(raw_dir)  # nothing is downloaded

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        from citebot import jurisdictions

        today = (self.today or date.today()).isoformat()
        newest: dict[str, tuple[str, Path, ET.Element]] = {}
        # Riigi Teataja saves the XML as <id>.akt.
        for path in sorted(p for p in raw_paths if p.suffix.lower() in (".akt", ".xml")):
            root = ET.parse(path).getroot()
            native = _value(root, "metaandmed", "terviktekstiGrupiID")
            if _name(root) != "oigusakt" or not native:
                self.messages.append(f"{path.name}: not a Riigi Teataja act; skipped.")
                continue
            start, end = validity(root)
            if not start or start > today or (end and end < today):
                self.messages.append(f"{path.name}: not in force on {today} ({start} to {end or 'open'}); skipped.")
            elif native not in newest or start > newest[native][0]:
                newest[native] = (start, path, root)
        out: list[Converted] = []
        for native, (_start, path, root) in sorted(newest.items()):
            if self.natives is not None and native not in self.natives:
                continue
            listed = jurisdictions.instrument(native, "EE")
            converted = convert_file(path, root, native, self.licence_id, listed.short_name if listed else native,
                                     listed.title_en if listed else "")
            if converted is None:
                self.messages.append(f"{native}: no held sections found; skipped.")
                continue
            out.append(converted)
        return out
