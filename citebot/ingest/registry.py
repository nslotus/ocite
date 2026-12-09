"""Converters by name, and the licences they run under (citebot/licences.json)."""

from __future__ import annotations

import json
from pathlib import Path

from citebot.ingest.base import Converter

LICENCES_PATH = Path(__file__).resolve().parents[1] / "licences.json"
LICENCE_FIELDS = (
    "id", "name", "url", "attribution", "commercial_ok", "raw_resale_ok", "notice", "terms_url", "terms_checked_on",
)

CONVERTERS: dict[str, type[Converter]] = {}


class LicenceError(RuntimeError):
    """A converter may not run: its licence is unknown or its terms were never checked."""


def register(cls: type[Converter]) -> type[Converter]:
    if not cls.name:
        raise ValueError(f"{cls.__name__} has no name")
    CONVERTERS[cls.name] = cls
    return cls


def converters() -> dict[str, type[Converter]]:
    # Importing the modules registers their converters.
    from citebot.ingest import at_ris, au_frl, ca_justice, de_gii, ee_rt, li_gesetze, nl_bwb, eu_cellar, eu_lcg, fedlex, fedlex_txt, sample, sg_sso, tr_lcg, uk_legislation, us_gov  # noqa: F401

    return dict(sorted(CONVERTERS.items()))


def load_licences(path: Path | None = None) -> dict[str, dict]:
    raw = json.loads((path or LICENCES_PATH).read_text(encoding="utf-8"))
    out = {}
    for licence in raw["licences"]:
        missing = [field for field in LICENCE_FIELDS if field not in licence]
        if missing:
            raise ValueError(f"Licence {licence.get('id')} is missing {', '.join(missing)}")
        out[licence["id"]] = licence
    return out


def terms_checked(licence: dict) -> bool:
    return bool(str(licence.get("terms_checked_on") or "").strip())


def check_licence(licence_id: str, licences: dict[str, dict] | None = None, allow_unchecked: bool = False) -> dict:
    """The licence row, or LicenceError when it is missing or its terms were never checked.

    allow_unchecked is for local testing only (--allow-unchecked-licence): the licence
    must still exist, and a pack built from it is marked unpublishable."""
    table = licences if licences is not None else load_licences()
    licence = table.get(licence_id)
    if licence is None:
        raise LicenceError(f"Licence '{licence_id}' is not in licences.json. Add it before ingesting.")
    if not terms_checked(licence) and not allow_unchecked:
        raise LicenceError(
            f"Licence '{licence_id}' has no terms_checked_on date. Read {licence.get('terms_url') or 'the terms'} "
            "and record the date before ingesting."
        )
    return licence


def is_test_licence(licence_id: str, licences: dict[str, dict] | None = None) -> bool:
    table = licences if licences is not None else load_licences()
    return bool((table.get(licence_id) or {}).get("test"))
