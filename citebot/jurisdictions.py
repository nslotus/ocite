"""The jurisdiction registry: one citebot/registry/<code>.json per held jurisdiction.

Everything that used to branch on 'EU' or 'CH' reads its wording and its rules from
here: names a person can type, short names, article and id labels, which source
the text comes from, how its text and headings are laid out, the language line, which
other jurisdiction an article may be compared with, and how a question names it.
citebot/countries.json lists jurisdictions a question may name that are not held yet.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

REGISTRY = Path(__file__).resolve().parent / "registry"
COUNTRIES = Path(__file__).resolve().parent / "countries.json"
MODES = ("full", "link_only")
LINK_ONLY_NOTE = "Text not held (publisher's terms)"


@dataclass(frozen=True)
class Instrument:
    jurisdiction: str  # upper-case code, as the pack's articles view shows it
    native_id: str
    short_name: str
    aliases: tuple[str, ...]
    mode: str
    official_url: str
    required: bool
    max_age_days: int
    scope: str
    title_en: str = ""
    articles_kept: tuple[str, ...] | None = None
    keywords: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)

    @property
    def link_only(self) -> bool:
        return self.mode == "link_only"

    @property
    def act_name(self) -> str:
        """The act's English name for a reply: title_en, else the scope before its colon."""
        return self.title_en or self.scope.split(":")[0]


@dataclass(frozen=True)
class Jurisdiction:
    code: str  # upper-case: EU, CH, TR
    name: str
    adjective: str
    law_noun: str
    source_name: str
    licence: str  # licences.json id, used when a pack does not record one (a v1 pack)
    languages: dict
    official_languages: tuple[str, ...]
    language_note: str
    article_label: str
    id_label: str
    official_title: dict
    lead: str
    lead_fallback: str
    body_style: str
    heading_style: str
    anchor_urls: bool
    equivalent_with: str | None
    translations: dict
    explain: bool
    id_style: str
    cite_priority: int
    empty_text_is_repealed: bool
    search_stem: bool
    detect: dict
    instruments: tuple[Instrument, ...]
    suffix_upper: bool = False  # UK/US print 302B, 174A; the pack keeps keys lower-case
    hyphen_digits: bool = False  # US: the pack keeps 78o-4 as 78o4; print it back as 78O-4
    decimal_numbers: bool = False  # Canada: section 9.6 is kept as 9d6 and printed back as 9.6
    superscript_numbers: bool = False  # Estonia: § 63¹ is kept as 63s1, apart from § 631
    eu_member: bool = False  # a question naming this country searches EU law too

    def language_name(self, language: str) -> str:
        return self.languages.get(language, language or "the source language")


def _load_file(path: Path) -> Jurisdiction:
    raw = json.loads(path.read_text(encoding="utf-8"))
    code = raw["code"].upper()
    known = {"native_id", "short_name", "aliases", "mode", "official_url", "required", "max_age_days", "scope",
             "title_en", "articles_kept", "keywords"}  # anything else (unit ...) goes to Instrument.extra
    instruments = []
    for entry in raw["instruments"]:
        if entry["mode"] not in MODES:
            raise ValueError(f"{path.name}: {entry['native_id']} has mode {entry['mode']}; use one of {MODES}")
        kept = entry.get("articles_kept")
        instruments.append(Instrument(
            jurisdiction=code, native_id=str(entry["native_id"]), short_name=entry["short_name"],
            aliases=tuple(alias.lower() for alias in entry.get("aliases", ())), mode=entry["mode"],
            official_url=entry.get("official_url", ""), required=bool(entry.get("required", False)),
            max_age_days=int(entry.get("max_age_days", 0)), scope=entry.get("scope", ""),
            title_en=entry.get("title_en", ""), articles_kept=tuple(kept) if kept is not None else None,
            keywords=entry.get("keywords", {}), extra={k: v for k, v in entry.items() if k not in known},
        ))
    return Jurisdiction(
        code=code, name=raw["name"], adjective=raw["adjective"], law_noun=raw["law_noun"],
        source_name=raw["source_name"], licence=raw.get("licence", ""), languages=raw.get("languages", {}),
        official_languages=tuple(raw.get("official_languages", ())), language_note=raw.get("language_note", ""),
        article_label=raw["article_label"], id_label=raw["id_label"], official_title=raw.get("official_title", {}),
        lead=raw["lead"], lead_fallback=raw.get("lead_fallback", raw["lead"]), body_style=raw["body_style"],
        heading_style=raw["heading_style"], anchor_urls=bool(raw.get("anchor_urls")),
        equivalent_with=(raw.get("equivalent_with") or "").upper() or None, translations=raw.get("translations", {}),
        explain=bool(raw.get("explain", True)), id_style=raw["id_style"], cite_priority=int(raw.get("cite_priority", 9)),
        empty_text_is_repealed=bool(raw.get("empty_text_is_repealed")), search_stem=bool(raw.get("search_stem")),
        detect=raw.get("detect", {}), instruments=tuple(instruments), suffix_upper=bool(raw.get("suffix_upper")), hyphen_digits=bool(raw.get("hyphen_digits")), decimal_numbers=bool(raw.get("decimal_numbers")), superscript_numbers=bool(raw.get("superscript_numbers")), eu_member=bool(raw.get("eu_member")),
    )


@lru_cache(maxsize=1)
def _all() -> dict[str, Jurisdiction]:
    found = {}
    for path in sorted(REGISTRY.glob("*.json")):
        item = _load_file(path)
        found[item.code] = item
    return found


def reload() -> None:
    """Forget the loaded registry (tests point REGISTRY at fixtures)."""
    _all.cache_clear()
    _countries.cache_clear()


def all_jurisdictions() -> list[Jurisdiction]:
    return sorted(_all().values(), key=lambda item: (item.cite_priority, item.code))


def get(code: str) -> Jurisdiction | None:
    return _all().get((code or "").upper())


def instruments(code: str | None = None) -> list[Instrument]:
    return [inst for item in all_jurisdictions() if code is None or item.code == code.upper()
            for inst in item.instruments]


def instrument(native_id: str, code: str | None = None) -> Instrument | None:
    return next((inst for inst in instruments(code) if inst.native_id == native_id), None)


def aliases(code: str) -> dict[str, str]:
    """Typed name -> native id for one jurisdiction."""
    return {alias: inst.native_id for inst in instruments(code) for alias in inst.aliases}


def short_names() -> dict[str, str]:
    return {inst.native_id: inst.short_name for inst in instruments()}


def scopes() -> dict[str, str]:
    """English scope per native id, for Jev's act filter (relevance.ACTS)."""
    return {inst.native_id: inst.scope for inst in instruments() if inst.scope}


def keywords() -> dict[str, tuple[str, ...]]:
    """English query word -> words in held texts to search as well, over every instrument."""
    merged: dict[str, list[str]] = {}
    for inst in instruments():
        for word, terms in inst.keywords.items():
            bucket = merged.setdefault(word.lower(), [])
            bucket.extend(term.lower() for term in terms if term.lower() not in bucket)
    return {word: tuple(terms) for word, terms in merged.items()}


# --- Wording -----------------------------------------------------------------------------


def top_line(code: str, language: str) -> str:
    """'Swiss text in German (official language version)', 'Swiss text in English (unofficial
    translation)', 'Turkish text in Turkish (official language version). No English translation held.'"""
    item = get(code)
    if item is None:
        return ""
    kind = "official language version" if language in item.official_languages else "unofficial translation"
    line = f"{item.adjective} text in {item.language_name(language)} ({kind})"
    return f"{line}. {item.language_note}" if item.language_note else line


def default_language(code: str) -> str:
    """The language a text without one is taken to be in: English where English is official
    (EU), else the first official language (German for CH, Turkish for TR)."""
    item = get(code)
    if item is None or not item.official_languages:
        return "en"
    return "en" if "en" in item.official_languages else item.official_languages[0]


_SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def article_label(code: str, article: str, instrument_id: str = "") -> str:
    """'Article 17', 'Art. 6', 'Section 19'. An instrument may name its own unit (UK GDPR: Article,
    MLR 2017: Regulation) in the registry; otherwise the jurisdiction's label is used."""
    item = get(code)
    style = item.article_label if item else "Article {n}"
    listed = instrument(instrument_id, code) if instrument_id else None
    if listed is not None and listed.extra.get("unit"):
        style = listed.extra["unit"] + " {n}"
    if listed is not None and listed.extra.get("label"):
        style = listed.extra["label"]  # US: '§ 800.{n}' for a CFR part
    if style == "madde":
        from citebot.turkish import label

        return label(article)
    shown = article
    if item is not None and item.hyphen_digits:
        shown = re.sub(r"^(\d+[a-z]+)(\d+)$", r"\1-\2", shown)
    if item is not None and item.suffix_upper:
        shown = shown.upper()
    if item is not None and item.decimal_numbers:
        shown = shown.replace("d", ".")
    if item is not None and item.superscript_numbers:
        shown = re.sub(r"s(\d+)$", lambda found: found.group(1).translate(_SUPERSCRIPT), shown)
    return style.format(n=shown)


def id_label(code: str, native_id: str) -> str:
    item = get(code)
    listed = instrument(native_id, code)
    if listed is not None and listed.extra.get("cite_id"):
        return listed.extra["cite_id"]  # UK: '2000 c. 8', 'SI 2017/692'
    return (item.id_label if item else "{id}").format(id=native_id)


def official_title(code: str, title: str, native_id: str) -> str:
    flat = " ".join(title.split())
    rule = (get(code).official_title if get(code) else {}) or {}
    if "cut" in rule:
        found = re.match(rule["cut"], flat)
        return found.group(1) if found else flat[: int(rule.get("max", 90))]
    return rule.get("template", "{title}").format(title=flat, id=native_id)


def source_name(code: str) -> str:
    item = get(code)
    return item.source_name if item else "source"


# --- Countries a question can name ---------------------------------------------------------


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    held: bool
    names: tuple[str, ...]
    codes: tuple[str, ...]
    regulators: tuple[str, ...]


@lru_cache(maxsize=1)
def _countries() -> tuple[Country, ...]:
    out = [
        Country(item.code, item.name, True, tuple(n.lower() for n in item.detect.get("names", ())),
                tuple(item.detect.get("codes", (item.code,))), tuple(item.detect.get("regulators", ())))
        for item in all_jurisdictions()
    ]
    held = {country.code for country in out}
    raw = json.loads(COUNTRIES.read_text(encoding="utf-8")) if COUNTRIES.exists() else {"countries": []}
    for entry in raw["countries"]:
        if entry["code"].upper() in held:
            continue
        out.append(Country(entry["code"].upper(), entry["name"], False, tuple(n.lower() for n in entry["names"]),
                           tuple(entry.get("codes", ())), tuple(entry.get("regulators", ()))))
    return tuple(out)


def country(code: str) -> Country | None:
    wanted = (code or "").strip().upper()
    return next((item for item in _countries() if item.code == wanted or wanted in item.codes), None)


def parse_codes(raw: str | list | tuple | None) -> list[Country]:
    """'uk,sg' or ['ch', 'TR'] -> known countries, in order. Unknown codes are dropped."""
    if raw is None:
        return []
    parts = raw if isinstance(raw, (list, tuple)) else re.split(r"[\s,;]+", str(raw))
    out: list[Country] = []
    for part in parts:
        found = country(str(part)) if str(part).strip() else None
        if found and found not in out:
            out.append(found)
    return out


def detect(question: str) -> list[Country]:
    """Countries a question names: 'in Singapore', 'UK', 'FCA', 'Swiss'. Names match in any case;
    codes and regulators only in capitals, so 'us' and 'mas' in a sentence do not count."""
    lowered = question.lower()
    found: list[Country] = []
    for item in _countries():
        hit = any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", lowered) for name in item.names)
        hit = hit or any(re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", question)
                         for token in (*item.codes, *item.regulators))
        if hit and item not in found:
            found.append(item)
    return found
