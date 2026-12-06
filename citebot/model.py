"""One model for every law, after Akoma Ntoso (AKN) FRBR.

Work        the law as such: /akn/eu/act/regulation/2016/679
Expression  one language version of it on one date: <work>/en@2016-05-04
Provision   one addressable unit inside an expression, by AKN eId: art_17, art_17__para_1

Jurisdictions are lower-case ISO 3166-1 alpha-2 codes, 'eu' for the Union, and a
suffix for a sub-jurisdiction with its own law ('ae-adgm', 'ae-difc', 'ae-du').
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

DOC_TYPES = ("act", "regulation", "directive", "decision", "ordinance", "decree", "rulebook")
SOURCE_FORMATS = ("akn", "clml", "uslm", "ecfr", "formex", "hklm", "html", "pdf", "lcg", "fedlex-txt", "txt")
TRANSLATIONS = ("", "official", "unofficial")

_JURISDICTION = re.compile(r"^(?:eu|[a-z]{2}(?:-[a-z0-9]+)?)$")
_LANGUAGE = re.compile(r"^[a-z]{2}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CELEX = re.compile(r"^3(\d{4})([RLD])(\d{4})$")
_CELEX_TYPE = {"R": "regulation", "L": "directive", "D": "decision"}
# AKN eId element prefixes for the units we hold.
EID_KINDS = {"art": "art", "article": "art", "para": "para", "paragraph": "para", "sec": "sec",
             "section": "sec", "reg": "reg", "regulation": "reg", "rule": "rule", "point": "point",
             # An authorial note (footnote), numbered as printed: art_12__note_116.
             "note": "note"}


@dataclass(frozen=True)
class Work:
    work_uri: str
    jurisdiction: str
    doc_type: str
    native_id: str
    short_name: str
    title: str
    official_languages: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        check_jurisdiction(self.jurisdiction)
        if self.doc_type not in DOC_TYPES:
            raise ValueError(f"Unknown doc_type: {self.doc_type}")
        if not self.work_uri.startswith(f"/akn/{self.jurisdiction}/"):
            raise ValueError(f"Work URI {self.work_uri} is not under /akn/{self.jurisdiction}/")


@dataclass(frozen=True)
class Expression:
    expr_uri: str
    work_uri: str
    language: str
    version_date: str
    authoritative: bool
    translation: str = ""
    in_force_from: str = ""
    in_force_to: str = ""
    consolidated: bool = False
    source_url: str = ""
    source_format: str = "html"
    licence_id: str = ""
    fetched_at: str = ""
    content_hash: str = ""
    note: str = ""
    eli: str = ""

    def __post_init__(self) -> None:
        if not _LANGUAGE.match(self.language):
            raise ValueError(f"Language must be ISO 639-1: {self.language}")
        if self.translation not in TRANSLATIONS:
            raise ValueError(f"Unknown translation kind: {self.translation}")
        if self.source_format not in SOURCE_FORMATS:
            raise ValueError(f"Unknown source_format: {self.source_format}")
        if self.expr_uri != expr_uri(self.work_uri, self.language, self.version_date):
            raise ValueError(f"Expression URI {self.expr_uri} does not match its work, language and date")


@dataclass(frozen=True)
class Provision:
    expr_uri: str
    eid: str
    num: str
    heading: str
    text: str
    parent_eid: str = ""
    sort_key: str = ""
    # The source's own date label for this provision, as printed ("2016-05-04",
    # "1. Oktober 2026"). Consolidated texts can date articles differently.
    as_of: str = ""
    text_hash: str = field(default="")

    def __post_init__(self) -> None:
        if not self.text_hash:
            object.__setattr__(self, "text_hash", sha256(self.text))


def check_jurisdiction(code: str) -> str:
    if not _JURISDICTION.match(code):
        raise ValueError(f"Jurisdiction must be lower-case ISO 3166-1 alpha-2, 'eu', or a sub-code: {code}")
    return code


def work_uri(jurisdiction: str, *parts: str) -> str:
    """/akn/<jurisdiction>/act/<parts...>

    work_uri('eu', 'regulation', '2016', '679') -> /akn/eu/act/regulation/2016/679
    work_uri('ch', '2018-06-15', '954.1')       -> /akn/ch/act/2018-06-15/954.1
    work_uri('gb', 'ukpga', '2000', '8')        -> /akn/gb/act/ukpga/2000/8
    """
    check_jurisdiction(jurisdiction)
    cleaned = [str(part).strip().strip("/") for part in parts if str(part).strip()]
    if not cleaned:
        raise ValueError("A work URI needs at least one component after /act/")
    for part in cleaned:
        if "/" in part or " " in part:
            raise ValueError(f"URI component may not contain '/' or spaces: {part}")
    return "/".join(["", "akn", jurisdiction, "act", *cleaned])


def expr_uri(work: str, language: str, version_date: str) -> str:
    """<work>/<lang>@<version_date>"""
    if not _LANGUAGE.match(language):
        raise ValueError(f"Language must be ISO 639-1: {language}")
    if not _DATE.match(version_date):
        raise ValueError(f"Version date must be YYYY-MM-DD: {version_date}")
    return f"{work}/{language}@{version_date}"


def eid(number: str, kind: str = "art", *children: tuple[str, str]) -> str:
    """AKN eId. eid('17') -> art_17; eid('17', 'art', ('para', '1')) -> art_17__para_1;
    eid('21', 'sec') -> sec_21; eid('5', 'reg') -> reg_5."""
    parts = [_eid_part(kind, number)]
    parts += [_eid_part(child_kind, child_number) for child_kind, child_number in children]
    return "__".join(parts)


def _eid_part(kind: str, number: str) -> str:
    prefix = EID_KINDS.get(kind.lower())
    if prefix is None:
        raise ValueError(f"Unknown eId kind: {kind}")
    label = re.sub(r"[^0-9a-z]", "", str(number).lower())
    if not label:
        raise ValueError(f"Empty eId number for {kind}")
    return f"{prefix}_{label}"


def eid_number(value: str) -> str:
    """The bare number of the last component: art_17 -> 17, art_17__para_1 -> 1."""
    last = value.split("__")[-1]
    return last.split("_", 1)[1] if "_" in last else last


def eu_work(celex: str) -> tuple[str, str, str]:
    """(work_uri, doc_type, native_id) for a CELEX number of an act (sector 3)."""
    found = _CELEX.match(celex.strip().upper())
    if not found:
        raise ValueError(f"Not a CELEX act number: {celex}")
    year, kind, number = found.groups()
    doc_type = _CELEX_TYPE[kind]
    return work_uri("eu", doc_type, year, str(int(number))), doc_type, celex.strip().upper()


def sort_key(number: str) -> str:
    """Natural order for article numbers: 2 < 2a < 10 < 126z."""
    found = re.match(r"^(\d+)(.*)$", str(number))
    if not found:
        return f"zz{number}"
    return f"{int(found.group(1)):06d}{found.group(2)}"


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
