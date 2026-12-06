"""Name articles by rare-word overlap. A name has to be in the pack."""

from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass

_TOKEN = re.compile(r"[a-z0-9äöüéèàêçğış]{3,}", re.IGNORECASE)
_STOP = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "shall", "such", "any", "not", "its", "has", "have", "been", "being", "into",
    "than", "then", "them", "they", "their", "there", "these", "those", "which",
    "when", "where", "what", "who", "whom", "whose", "will", "would", "could",
    "should", "may", "might", "must", "can", "also", "only", "other", "under",
    "over", "between", "within", "without", "about", "after", "before", "each",
    "all", "per", "via", "und", "der", "die", "das", "den", "dem", "des", "ein",
    "eine", "einer", "einem", "einen", "oder", "von", "vom", "für", "fur", "mit",
    "auf", "aus", "ist", "sind", "wird", "werden", "nicht", "auch", "sowie",
    "nach", "bei", "als", "durch", "über", "uber", "zur", "zum",
    # Turkish (none that is also an English or German word, so EU and Swiss search is unchanged)
    "veya", "ile", "için", "olan", "olarak", "gibi", "ilgili", "göre", "kadar", "ancak", "bir",
    "olup", "eden", "edilen", "ise", "dair", "halinde", "hâlinde", "madde", "maddesi", "sayılı", "kanun",
    "kanunu", "fıkra", "fıkrası", "bendi",
}


@dataclass(frozen=True)
class Named:
    jurisdiction: str
    instrument_id: str
    title: str
    article: str
    heading: str
    text: str
    text_date: str
    url: str
    score: int
    language: str = ""
    eli: str = ""
    # An instrument the registry marks link_only: title and official link, no text, never priced.
    link_only: bool = False


@dataclass(frozen=True)
class Result:
    named: list[Named]
    unnamed: list[str]


def token_list(text: str) -> list[str]:
    # Turkish dotted capital İ lower-cases to "i" plus a combining dot; fold it to "i" first.
    words = (tok.lower() for tok in _TOKEN.findall(text.replace("İ", "i")))
    return [word for word in words if word not in _STOP]


def tokens(text: str) -> set[str]:
    return set(token_list(text))


def paragraphs(text: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if parts:
        return parts
    line = text.strip()
    return [line] if line else []


def name_articles(con: sqlite3.Connection, document: str, limit: int = 5) -> Result:
    rows = _rows(con)
    counts: Counter[str] = Counter()
    prepared = []
    for row in rows:
        heading_tokens = tokens(row[4])
        text_tokens = tokens(row[5])
        both = heading_tokens | text_tokens
        if not both:
            continue
        counts.update(both)
        prepared.append((row, heading_tokens, text_tokens))
    total = len(prepared)
    rare_below = max(12, int(total * 0.03))

    def weight(token: str) -> float:
        return math.log((total + 1) / (counts[token] + 1)) + 1

    named_scores: dict[tuple[str, str, str], float] = {}
    named_row: dict[tuple[str, str, str], tuple] = {}
    unnamed: list[str] = []
    for paragraph in paragraphs(document):
        words = tokens(paragraph)
        distinctive = {word for word in words if counts.get(word, total) <= rare_below}
        if len(distinctive) < 2:
            if len(words) >= 4:
                unnamed.append(_clip(paragraph))
            continue
        hits: list[tuple[float, tuple, int]] = []
        for row, heading_tokens, text_tokens in prepared:
            in_heading = distinctive & heading_tokens
            in_text = distinctive & text_tokens
            overlap = len(in_heading | in_text)
            if overlap < 2:
                continue
            score = 3 * sum(weight(token) for token in in_heading) + sum(weight(token) for token in in_text)
            if score < 18:
                continue
            hits.append((score, row, overlap))
        if not hits:
            unnamed.append(_clip(paragraph))
            continue
        hits.sort(key=lambda item: item[0], reverse=True)
        best = hits[0][0]
        for score, row, _overlap in hits[:3]:
            if score < best * 0.82:
                break
            key = (row[0], row[1], row[3])
            named_scores[key] = named_scores.get(key, 0) + score
            named_row[key] = row
    ranked = sorted(named_scores.items(), key=lambda item: item[1], reverse=True)[:limit]
    if ranked:
        top = ranked[0][1]
        ranked = [item for item in ranked if item[1] >= top * 0.45]
    named = []
    for key, score in ranked:
        row = named_row[key]
        named.append(named_from_row(row, int(score)))
    return Result(named=named, unnamed=unnamed[:8])


def search_articles(con: sqlite3.Connection, query: str, limit: int = 5) -> list[Named]:
    from citebot.rank import rank_articles

    return rank_articles(con, query, limit)


def is_repealed(item: Named) -> bool:
    """A repealed article where the registry says an empty body means repealed (Fedlex
    prints only the number and an "Aufgehoben" footnote, so the pack holds no text)."""
    return not item.link_only and _empty_is_repealed(item.jurisdiction) and not item.text.strip()


def is_free(item: Named) -> bool:
    """Never priced: a repealed article, or a link-only card."""
    return item.link_only or is_repealed(item)


def _empty_is_repealed(code: str) -> bool:
    from citebot.jurisdictions import get

    found = get(code)
    return found is not None and found.empty_text_is_repealed


def _rows(con: sqlite3.Connection, include_repealed: bool = False) -> list[tuple]:
    """Every article the pack shows. Search leaves out repealed articles (no text to
    answer anything); they are reached by number only."""
    from citebot.pack import article_select

    rows = con.execute(article_select(con)).fetchall()
    if include_repealed:
        return rows
    return [row for row in rows if not (_empty_is_repealed(row[0]) and not (row[5] or "").strip())]


def named_from_row(row: tuple, score: int) -> Named:
    language = row[8] if len(row) > 8 else ""
    eli = row[9] if len(row) > 9 else ""
    return Named(
        jurisdiction=row[0],
        instrument_id=row[1],
        title=row[2],
        article=row[3],
        heading=row[4],
        text=row[5],
        text_date=row[6],
        url=row[7],
        score=score,
        language=language or "",
        eli=eli or "",
    )


def _clip(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= 180:
        return flat
    return flat[:177] + "..."
