"""Offline fallback: Swiss law from the Fedlex plain-text files (FEDLEX_DIR), parsed by
ch_source.py. Used only when asked for with --offline; the 'fedlex' converter reads
Fedlex's official AKN XML and is the normal path."""

from __future__ import annotations

from datetime import date

from citebot.ingest.eu_lcg import _mtime
from pathlib import Path

from citebot.aliases import CH_ARTICLES, SHORT
from citebot.ch_source import enacted, fedlex_root, latest_files, parse
from citebot.ingest.base import Converted, Converter
from citebot.ingest.registry import register
from citebot.model import Expression, Provision, Work, eid, expr_uri, sort_key, work_uri
from citebot.sources import fedlex_links


@register
class FedlexTxtConverter(Converter):
    name = "fedlex-txt"
    jurisdiction = "ch"
    licence_id = "fedlex-publv"
    offline_only = True
    description = "Offline fallback: Fedlex plain-text files in FEDLEX_DIR (German only). Needs --offline."

    def __init__(self, today: date | None = None) -> None:
        super().__init__()
        self.today = today

    def fetch(self, raw_dir: Path) -> list[Path]:
        return self.raw_files(raw_dir)

    def raw_files(self, raw_dir: Path) -> list[Path]:
        return [path for _sr, _version, path in latest_files(fedlex_root(), today=self.today or date.today())]

    def convert(self, raw_paths: list[Path]) -> list[Converted]:
        wanted = {str(path) for path in raw_paths}
        out: list[Converted] = []
        for sr, version_date, path in latest_files(fedlex_root(), today=self.today or date.today()):
            if str(path) not in wanted:
                continue
            title, _short, stand, rows = parse(path)
            made = enacted(path)
            uri = work_uri("ch", made, sr) if made else work_uri("ch", sr)
            base_url, eli = fedlex_links(sr, version_date, "")
            work = Work(uri, "ch", "ordinance" if title.lower().startswith("verordnung") else "act", sr,
                        SHORT.get(sr, sr), title, ("de", "fr", "it"))
            expression = Expression(
                expr_uri=expr_uri(uri, "de", version_date), work_uri=uri, language="de", version_date=version_date,
                authoritative=True, in_force_from=version_date, consolidated=True, source_url=base_url,
                source_format="fedlex-txt", licence_id=self.licence_id, eli=eli, fetched_at=_mtime(path),
                note="Swiss federal law is official in German, French and Italian.",
            )
            keep = CH_ARTICLES.get(sr)
            provisions = [
                Provision(expr_uri=expression.expr_uri, eid=eid(number), num=f"Art. {number}", heading=heading,
                          text=text, sort_key=sort_key(number), as_of=stand or version_date)
                for number, heading, text in rows
                if text and (keep is None or number in keep)
            ]
            out.append((work, expression, provisions))
        return out
