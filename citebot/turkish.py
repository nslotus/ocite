"""Turkish acts (citebot/registry/tr.json): citations a person can type, the labels the
source prints ("Madde 35/A", "Geçici Madde 11"), and stems for search.

Turkish law is held in Turkish only. Nothing here translates it.
"""

from __future__ import annotations

import re
from functools import lru_cache

from citebot import jurisdictions

# Every Turkish reply starts with this line (bot card, plain text, API and MCP field). It is
# the generic language line plus tr.json's language_note.
TURKISH_TOP = jurisdictions.top_line("TR", "tr")

_FOLD = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u"})

# Article keys as the pack stores them (the eId after "art_"), by kind.
_PREFIXES = (
    ("ek_gecici_", "Ek Geçici Madde"),
    ("gecici_", "Geçici Madde"),
    ("mukerrer_", "Mükerrer Madde"),
    ("ek_", "Ek Madde"),
)
# Typed article, after the act name: "11", "35/A", "35a", "geçici 11", "ek madde 1", "md. 9",
# or a range the source prints as one article: "38-39", "146 ila 149".
_ARTICLE = re.compile(
    r"^(?:(?:madde|md\.?|m\.|art(?:icle)?\.?)\s*)?"
    r"(?:(?P<kind>ek\s+gecici|gecici|mukerrer|ek)\s*(?:madde|md\.?)?\s*)?"
    r"(?P<number>\d+)(?:\s*(?:[-–—]|ila)?\s*(?P<to>\d+))?\s*(?:/\s*|-\s*)?(?P<letter>[a-z])?$"
)
_KEY = re.compile(r"(?P<prefix>(?:ek_gecici_|gecici_|mukerrer_|ek_)?)(?P<number>\d+)(?:_(?P<to>\d+))?(?P<letter>[a-z]?)")


def fold(text: str) -> str:
    """Lower-case with Turkish letters folded to ASCII: 'Kişisel VERİLERİN' -> 'kisisel verilerin'."""
    lowered = text.replace("İ", "i").replace("I", "ı").lower() if _mostly_turkish(text) else text.lower()
    lowered = lowered.replace("i̇", "i")
    return " ".join(lowered.translate(_FOLD).split())


def _mostly_turkish(text: str) -> bool:
    # Dotless capital I is Turkish "ı" only when the text has other Turkish letters.
    return any(char in text for char in "çğışöüÇĞŞÖÜİ")


def acts() -> list[dict]:
    """The Turkish acts as the converter reads them: number, short, aliases, scope, title_en,
    and the optional amended_by / expect_articles / keywords."""
    return [
        {"number": inst.native_id, "short": inst.short_name, "aliases": list(inst.aliases), "scope": inst.scope,
         "title_en": inst.title_en, "keywords": inst.keywords, "official_url": inst.official_url, **inst.extra}
        for inst in jurisdictions.instruments("TR")
    ]


def act(number: str) -> dict | None:
    return next((item for item in acts() if item["number"] == number), None)


@lru_cache(maxsize=1)
def aliases() -> dict[str, str]:
    """Folded name -> law number, longest names first."""
    table: dict[str, str] = {}
    for item in acts():
        for name in (item["number"], item["short"], *item.get("aliases", ())):
            table[fold(name)] = item["number"]
    return dict(sorted(table.items(), key=lambda pair: -len(pair[0])))


def short_names() -> dict[str, str]:
    return {item["number"]: item["short"] for item in acts()}


# Common Turkish case, possessive and plural endings, longest first. Search only: the stem is
# compared with stems, never shown.
_SUFFIXES = tuple(sorted({
    "larının", "lerinin", "larını", "lerini", "ların", "lerin", "ları", "leri", "lar", "ler",
    # Possessive -sı/-si/-su/-sü with a case ending after the buffer n: aktarılmasına, silinmesini.
    "sının", "sinin", "sunun", "sünün", "sından", "sinden", "sundan", "sünden", "sında", "sinde",
    "sunda", "sünde", "sına", "sine", "suna", "süne", "sını", "sini", "sunu", "sünü",
    "ının", "inin", "unun", "ünün", "nın", "nin", "nun", "nün", "ın", "in", "un", "ün",
    "ına", "ine", "una", "üne", "ını", "ini", "unu", "ünü", "nı", "ni", "nu", "nü",
    "ndan", "nden", "dan", "den", "tan", "ten", "nda", "nde", "da", "de", "ta", "te",
    "yla", "yle", "sı", "si", "su", "sü", "ya", "ye", "na", "ne", "ı", "i", "u", "ü", "a", "e",
}, key=lambda suffix: -len(suffix)))
STEM = "tr:"


def stem(word: str) -> str:
    """'verilerin' -> 'ver', 'veri' -> 'ver', 'kişisel' -> 'kişisel'. Up to three endings come
    off, and at least three letters stay."""
    word = word.lower()
    for _round in range(3):
        for suffix in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[: -len(suffix)]
                break
        else:
            break
    return word


def parse_cite(text: str) -> tuple[str, str] | None:
    """(law number, article key) for 'KVKK 11', 'SPKn 35/A', 'MASAK Law geçici 1',
    '6698 sayılı Kanun Madde 11'. None when the name is not a held Turkish act."""
    folded = fold(text)
    for name, number in aliases().items():
        if folded == name or not folded.startswith(name + " "):
            continue
        rest = folded[len(name):].strip()
        rest = re.sub(r"^sayili\s+kanun(?:un)?\s*", "", rest)
        key = article_key(rest)
        if key:
            return number, key
    found = re.match(r"^(\d{4})\s+sayili\s+kanun(?:un)?\s+(.*)$", folded)
    if found and found.group(1) in short_names():
        key = article_key(found.group(2))
        if key:
            return found.group(1), key
    return None


def article_key(typed: str) -> str | None:
    """'11' -> '11', '35/A' -> '35a', 'gecici 11' -> 'gecici_11', 'ek madde 1' -> 'ek_1'.
    The stored key itself ('gecici_11', from a bot button) reads back to the same key."""
    found = _ARTICLE.match(fold(typed.replace("_", " ")).strip())
    if not found:
        return None
    number = str(int(found.group("number")))
    if found.group("to"):
        number += f"_{int(found.group('to'))}"
    number += found.group("letter") or ""
    kind = re.sub(r"\s+", "_", found.group("kind") or "")
    return f"{kind}_{number}" if kind else number


def eid_suffix(oid_tail: str) -> str | None:
    """The pack's article key from the source oid's last part:
    md-11 -> 11, md-35-b -> 35b, ek-1 -> ek_1, gec-11 -> gecici_11, mkr-8 -> mukerrer_8,
    ekgec-1 -> ek_gecici_1. None for anything that is not an article."""
    found = re.fullmatch(r"(md|ek|gec|mkr|ekgec)-(\d+)(?:-([a-z]))?", oid_tail)
    if not found:
        return None
    kind, number, letter = found.groups()
    base = str(int(number)) + (letter or "")
    prefix = {"md": "", "ek": "ek_", "gec": "gecici_", "mkr": "mukerrer_", "ekgec": "ek_gecici_"}[kind]
    return prefix + base


def label(article: str) -> str:
    """The label the source prints: '11' -> 'Madde 11', '35b' -> 'Madde 35/B',
    'gecici_11' -> 'Geçici Madde 11', '146_149' -> 'Madde 146–149'."""
    shown = "Madde"
    rest = article
    for prefix, name in _PREFIXES:
        if article.startswith(prefix):
            shown, rest = name, article[len(prefix):]
            break
    found = re.fullmatch(r"(\d+)(?:_(\d+))?([a-z]?)", rest)
    if found:
        number, to, letter = found.groups()
        rest = number + (f"–{to}" if to else "") + (f"/{letter.upper()}" if letter else "")
    return f"{shown} {rest}"


def covers(key: str, wanted: str) -> bool:
    """True when the stored key is a range ('146_149') that includes the typed one ('147')."""
    stored, typed = _KEY.fullmatch(key), _KEY.fullmatch(wanted)
    if not stored or not typed or not stored.group("to") or typed.group("to") or typed.group("letter"):
        return False
    if stored.group("prefix") != typed.group("prefix") or stored.group("letter"):
        return False
    return int(stored.group("number")) <= int(typed.group("number")) <= int(stored.group("to"))
