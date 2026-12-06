"""The pipeline: licence check, fetch (optional), convert offline, write AKN and the manifest."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from citebot.ingest.akn import read_akn, write_akn
from citebot.ingest.base import Converted, no_network
from citebot.ingest.registry import check_licence, converters, terms_checked
from citebot.model import sha256

DATA = Path(__file__).resolve().parents[2] / "data"
RAW_ROOT = DATA / "raw"
AKN_ROOT = DATA / "akn"
# Where --allow-unchecked-licence writes by default. Gitignored, so text under a licence
# nobody has checked never lands in the tracked manifest.
UNCHECKED_AKN_ROOT = DATA / "akn-unchecked"
MANIFEST = "manifest.jsonl"
EDGES = "edges.jsonl"


def akn_path(akn_root: Path, jurisdiction: str, native_id: str, language: str, version_date: str) -> Path:
    safe = native_id.replace("/", "_").replace(" ", "_")
    return akn_root / jurisdiction / safe / f"{language}@{version_date}.xml"


class OfflineOnly(RuntimeError):
    """A local-file fallback converter was run without --offline."""


def ingest(name: str, fetch: bool = False, only: str | None = None,
           raw_root: Path = RAW_ROOT, akn_root: Path = AKN_ROOT, offline: bool = False,
           converter=None, allow_unchecked_licence: bool = False) -> list[dict]:
    """Run one converter. Returns the manifest entries it wrote.

    allow_unchecked_licence is for local testing only. It never writes into the tracked
    data/akn; entries it writes carry "unchecked_licence": true."""
    table = converters()
    if converter is None:
        if name not in table:
            raise KeyError(f"No converter named '{name}'. See: python -m citebot ingest --list")
        converter = table[name]()
    if converter.offline_only and not offline:
        raise OfflineOnly(f"'{converter.name}' is an offline fallback; run it with --offline.")
    licence = check_licence(converter.licence_id, allow_unchecked=allow_unchecked_licence)
    unchecked = not terms_checked(licence)
    if unchecked and Path(akn_root).resolve() == AKN_ROOT.resolve():
        raise UncheckedIntoTracked(
            f"'{converter.licence_id}' has unchecked terms; write it under {UNCHECKED_AKN_ROOT} (or another --akn), "
            f"never the tracked {AKN_ROOT}."
        )
    raw_dir = raw_root / converter.jurisdiction
    paths = converter.fetch(raw_dir) if fetch else converter.raw_files(raw_dir)
    with no_network():
        converted = converter.convert(paths)
    entries = []
    for work, expression, provisions in converted:
        if only and work.native_id != only:
            continue
        if expression.licence_id != converter.licence_id:
            raise ValueError(f"{name} produced {expression.expr_uri} under licence {expression.licence_id}")
        entry = write_one(work, expression, provisions, akn_root)
        if unchecked:
            entry["unchecked_licence"] = True
        entries.append(entry)
    _update_manifest(akn_root, entries)
    if converter.edges:
        _write_edges(akn_root, converter.jurisdiction, converter.edges)
    ingest.messages = list(converter.messages)  # type: ignore[attr-defined]
    return entries


class UncheckedIntoTracked(RuntimeError):
    """--allow-unchecked-licence pointed at the tracked data/akn."""


def _write_edges(akn_root: Path, jurisdiction: str, edges: list[dict]) -> None:
    path = akn_root / jurisdiction / EDGES
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(edge, sort_keys=True, ensure_ascii=False) for edge in edges]
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def load_edges(akn_root: Path = AKN_ROOT) -> list[dict]:
    """Every edges.jsonl a converter wrote under akn_root, one folder per jurisdiction."""
    out: list[dict] = []
    for path in sorted(Path(akn_root).glob(f"*/{EDGES}")):
        out.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    return out


def write_one(work, expression, provisions, akn_root: Path) -> dict:
    content_hash = sha256("".join(provision.text_hash for provision in provisions))
    expression = replace(expression, content_hash=content_hash)
    path = akn_path(akn_root, work.jurisdiction, work.native_id, expression.language, expression.version_date)
    write_akn(work, expression, provisions, path)
    return {
        "expr_uri": expression.expr_uri,
        "path": path.relative_to(akn_root).as_posix(),
        "content_hash": content_hash,
        "licence_id": expression.licence_id,
        "fetched_at": expression.fetched_at,
    }


def manifest(akn_root: Path = AKN_ROOT) -> list[dict]:
    path = akn_root / MANIFEST
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_all(akn_root: Path = AKN_ROOT) -> list[Converted]:
    """Every expression the manifest lists, read back from its AKN file."""
    return [read_akn(akn_root / entry["path"]) for entry in manifest(akn_root)]


def _update_manifest(akn_root: Path, entries: list[dict]) -> None:
    current = {entry["expr_uri"]: entry for entry in manifest(akn_root)}
    for entry in entries:
        current[entry["expr_uri"]] = entry
    akn_root.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(current[key], sort_keys=True, ensure_ascii=False) for key in sorted(current)]
    (akn_root / MANIFEST).write_text("".join(line + "\n" for line in lines), encoding="utf-8")
