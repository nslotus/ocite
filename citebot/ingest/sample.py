"""A tiny converter over a fixture file, for tests. Not law.

fetch() copies citebot/fixtures/sample/ into the raw tree instead of downloading,
so the whole pipeline (fetch, convert, AKN, manifest, pack) runs offline.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from citebot.ingest.base import Converted, Converter
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sample"
_ARTICLE = re.compile(r"^Article\s+(\d+[a-z]?)\s+(.*)$")


@register
class SampleConverter(Converter):
    name = "sample"
    jurisdiction = "xx"
    licence_id = "sample-test"
    description = "Fixture act for tests (citebot/fixtures/sample). Not law."

    def fetch(self, raw_dir: Path) -> list[Path]:
        out = []
        for source in sorted(FIXTURES.glob("*.txt")):
            header = _header(source.read_text(encoding="utf-8"))
            dest = raw_dir / header["NATIVE"] / header["DATE"] / source.name
            # Same rule as a real fetch: an unchanged file is not rewritten.
            if not (dest.exists() and _sha(dest) == _sha(source)):
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
            out.append(dest)
        return out

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        return [_convert(path) for path in raw_paths if path.suffix == ".txt"]


def _convert(path: Path) -> Converted:
    text = path.read_text(encoding="utf-8")
    header = _header(text)
    uri = work_uri("xx", header["NATIVE"].lower())
    work = Work(uri, "xx", "act", header["NATIVE"], header["SHORT"], header["TITLE"], (header["LANG"],))
    expression = Expression(
        expr_uri=expr_uri(uri, header["LANG"], header["DATE"]),
        work_uri=uri,
        language=header["LANG"],
        version_date=header["DATE"],
        authoritative=True,
        consolidated=False,
        source_url=header.get("URL", ""),
        source_format="txt",
        licence_id=SampleConverter.licence_id,
        fetched_at=header.get("FETCHED", ""),
        note="Test fixture. Not law.",
    )
    provisions: list[Provision] = []
    current: list[str] | None = None
    number = heading = ""

    def flush() -> None:
        if current is not None:
            provisions.append(Provision(
                expr_uri=expression.expr_uri, eid=eid(number), num=f"Article {number}", heading=heading,
                text=" ".join(" ".join(current).split()), sort_key=sort_key(number), as_of=header["DATE"],
            ))

    for line in text.split("\n\n", 1)[1].splitlines():
        found = _ARTICLE.match(line.strip())
        if found:
            flush()
            number, heading = found.group(1), found.group(2).strip()
            current = []
        elif current is not None and line.strip():
            current.append(line.strip())
    flush()
    return work, expression, provisions


def _header(text: str) -> dict[str, str]:
    head = text.split("\n\n", 1)[0]
    return {key.strip(): value.strip() for key, value in (line.split(":", 1) for line in head.splitlines() if ":" in line)}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
