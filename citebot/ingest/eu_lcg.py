"""EU law from the local lcg corpus (lcg_eu.db, opened read-only).

One expression per CELEX in aliases.EU: English, consolidated when the corpus holds
eu.consol.<CELEX>, otherwise the original Official Journal text (eu.act.<CELEX>).
Acts held only as the OJ text are reported, so consolidated versions can be swapped in.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from pathlib import Path

from citebot.aliases import EU, SHORT
from citebot.eu_source import DEFAULT_DB
from citebot.eu_source import articles as eu_articles
from citebot.eu_source import connect as connect_eu
from citebot.eu_source import root as eu_root
from citebot.ingest.base import Converted, Converter
from citebot.ingest.registry import register
from citebot.lookup import repair_eu_heading
from citebot.model import Expression, Provision, Work, eid, eu_work, expr_uri, sort_key
from citebot.sources import eli_from_celex, eurlex_url

EU_LANGUAGES = (
    "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "ga", "hr", "hu", "it",
    "lt", "lv", "mt", "nl", "pl", "pt", "ro", "sk", "sl", "sv",
)


def corpus_path() -> Path:
    return Path(os.environ.get("EU_DB", DEFAULT_DB))


@register
class EuLcgConverter(Converter):
    name = "eu-lcg"
    jurisdiction = "eu"
    licence_id = "eurlex-2011-833"
    # Not run by update: the corpus keeps articles the official consolidated text no longer has.
    offline_only = True
    description = "EU acts in aliases.EU from the local lcg corpus (EU_DB, read-only)."

    def fetch(self, raw_dir: Path) -> list[Path]:
        # The corpus is already on disk; nothing to download.
        return self.raw_files(raw_dir)

    def raw_files(self, raw_dir: Path) -> list[Path]:
        path = corpus_path()
        return [path] if path.exists() else []

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        if not raw_paths:
            self.messages.append(f"EU corpus not found at {corpus_path()}.")
            return []
        source = connect_eu(str(raw_paths[0]))
        fetched = _mtime(raw_paths[0])
        out: list[Converted] = []
        original_only: list[str] = []
        try:
            for celex in sorted(set(EU.values())):
                found = eu_root(source, celex)
                if found is None:
                    self.messages.append(f"{celex}: not in the corpus; skipped.")
                    continue
                _root, title, consolidated = found
                if not consolidated:
                    original_only.append(f"{SHORT.get(celex, celex)} ({celex})")
                uri, doc_type, native = eu_work(celex)
                rows = eu_articles(source, celex)
                dates = sorted({version for *_rest, version in rows if version})
                version = dates[-1] if dates else date.today().isoformat()
                work = Work(uri, "eu", doc_type, native, SHORT.get(celex, celex), title, EU_LANGUAGES)
                expression = Expression(
                    expr_uri=expr_uri(uri, "en", version), work_uri=uri, language="en", version_date=version,
                    authoritative=True, consolidated=bool(consolidated),
                    source_url=eurlex_url(celex, consolidated), source_format="lcg", licence_id=self.licence_id,
                    fetched_at=fetched, eli=eli_from_celex(celex) or "",
                    note="EU legislation is equally authentic in all official languages.",
                )
                provisions = [
                    Provision(
                        expr_uri=expression.expr_uri, eid=eid(number), num=f"Article {number}",
                        heading=repair_eu_heading(heading, text), text=text, sort_key=sort_key(number),
                        as_of=row_date,
                    )
                    for number, heading, text, row_date in rows
                ]
                out.append((work, expression, provisions))
        finally:
            source.close()
        if original_only:
            self.messages.append(
                "The corpus holds only the original Official Journal text of these (eu-cellar adds a "
                "consolidated version where Cellar has one): "
                + ", ".join(original_only)
            )
        return out


def _mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return ""
