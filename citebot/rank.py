"""Rank held articles for a plain-language question.

BM25 is always on. A local hashing embedding is mixed in unless
EMBEDDING_PROVIDER=none. EMBEDDING_PROVIDER=openai is optional and is
skipped when no key is set, or when the request fails. Nothing is sent
to a paid API by default.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import urllib.request
from collections import Counter
from pathlib import Path

from citebot import jurisdictions
from citebot.match import Named, _rows, named_from_row, token_list
from citebot.turkish import STEM
from citebot.turkish import stem as turkish_stem

_DIM = 128
# BM25 cannot tell a junk question from a real one (both score about 7-11 on this
# pack), so these only trim the tail. Whether an article answers is Jev's call.
MIN_LEXICAL = 3.0
RELATIVE_FLOOR = 0.35
# Query-side only. Documents keep their own words.
_SYNONYMS = {
    "deleted": ("erasure", "deletion", "delete", "forgotten", "gelöscht", "geloescht", "löschung", "vernichtet", "anonymisiert"),
    "delete": ("erasure", "deletion", "deleted", "forgotten", "gelöscht", "vernichtet"),
    "deletion": ("erasure", "deleted", "gelöscht", "vernichtet", "löschung"),
    "erasure": ("deleted", "deletion", "forgotten", "gelöscht", "vernichtet"),
    "forgotten": ("erasure", "deleted", "gelöscht"),
    "customer": ("subject", "betroffene"),
    "client": ("customer", "kunde", "kundin"),
    "data": ("personendaten", "daten", "personal"),
    "privacy": ("datenschutz", "personen", "personendaten"),
    "access": ("auskunft", "access"),
    "abroad": ("transfer", "übermittlung", "drittland"),
    "kept": ("retention", "aufbewahrung", "vernichtet", "anonymisiert"),
    "keep": ("retention", "aufbewahrung", "stored"),
    "suspicion": ("verdacht", "suspicious", "meldepflicht", "meldung"),
    "suspicious": ("verdacht", "suspicion", "meldepflicht"),
    "laundering": ("geldwäscherei", "geldwaescherei", "money"),
    "report": ("meldung", "melden", "meldepflicht"),
    "reported": ("meldung", "meldepflicht", "verdacht"),
    "crypto": ("cryptoasset", "mica", "token"),
    "stablecoin": ("emoney", "token", "assetreferenced"),
    "payment": ("zahlung", "payer", "payee"),
    "authentication": ("sca", "authentifizierung"),
    "prospectus": ("prospekt", "offer"),
    "retail": ("privatkunde", "retail"),
    "fund": ("kollektivanlage", "ucits", "aif"),
}


def _with_registry(base: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    """Add each instrument's keywords from citebot/registry/<jurisdiction>.json: an English
    word in a question also searches the German or Turkish words listed for it. Query-side
    only, like the rest."""
    merged = dict(base)
    for word, terms in jurisdictions.keywords().items():
        merged[word] = tuple(dict.fromkeys((*merged.get(word, ()), *terms)))
    return merged


_SYNONYMS = _with_registry(_SYNONYMS)


def _stemmed(code: str) -> bool:
    found = jurisdictions.get(code)
    return bool(found and found.search_stem)


def embedding_provider() -> str:
    raw = os.environ.get("EMBEDDING_PROVIDER", "").strip().lower()
    if raw in {"none", "off"}:
        return "none"
    if raw == "openai":
        return "openai"
    return "local"


def expand(words: list[str]) -> list[str]:
    seen: list[str] = []
    have: set[str] = set()
    for word in words:
        for item in (word, *_SYNONYMS.get(word, ())):
            if item not in have:
                have.add(item)
                seen.append(item)
    return seen


def rank_articles(con: sqlite3.Connection, query: str, limit: int = 5) -> list[Named]:
    return rank_rows(_rows(con), query, limit)


def rank_rows(rows: list[tuple], query: str, limit: int = 5) -> list[Named]:
    """BM25 (with the local embedding unless EMBEDDING_PROVIDER=none) over these rows only."""
    words = expand(token_list(query))
    if not words or limit < 1:
        return []
    rows = [row for row in rows if token_list(row[4]) or token_list(row[5])]
    if not rows:
        return []
    if any(_stemmed(row[0]) for row in rows):
        # Articles of a jurisdiction with search_stem are indexed by stem (tr:ver for
        # "verilerin" and "veri"), so every query word also searches its stem. Only those
        # documents hold tr: tokens, so no other result moves.
        words = words + [stem for stem in dict.fromkeys(STEM + turkish_stem(word) for word in words)]
    documents = [_document_tokens(row) for row in rows]
    lexical = _bm25(words, documents)
    vectors = _vectors(query, rows)
    best = max(lexical) if lexical else 0.0
    scored: list[tuple[float, tuple]] = []
    for index, row in enumerate(rows):
        lexical_score = lexical[index]
        if best > 0:
            mixed = lexical_score / best
        else:
            mixed = 0.0
        if vectors is not None:
            mixed = 0.75 * mixed + 0.25 * max(vectors[index], 0.0)
        if mixed <= 0 and lexical_score <= 0:
            continue
        # Weak matches are dropped, not ranked: too few shared words, or far behind the best.
        if lexical_score < MIN_LEXICAL or (best > 0 and lexical_score < RELATIVE_FLOOR * best):
            continue
        scored.append((mixed, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [named_from_row(row, int(round(score * 1000))) for score, row in scored[:limit]]


def related_articles(con: sqlite3.Connection, item: Named, limit: int = 4) -> list[Named]:
    rows = [
        row for row in _rows(con)
        if row[0] == item.jurisdiction and row[1] == item.instrument_id and row[3] != item.article
    ]
    rows.sort(key=lambda row: _article_sort(row[3]))
    ordered = [named_from_row(row, 0) for row in rows]
    target = _article_sort(item.article)
    neighbours: list[Named] = []
    for candidate in ordered:
        if abs(_article_sort(candidate.article)[0] - target[0]) <= 1 and _article_sort(candidate.article)[0] != 10**9:
            neighbours.append(candidate)
    found = rank_articles(con, item.heading or item.title, limit=limit + 3)
    seen = {(item.jurisdiction, item.instrument_id, item.article)}
    out: list[Named] = []
    for candidate in neighbours + found:
        key = (candidate.jurisdiction, candidate.instrument_id, candidate.article)
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
        if len(out) >= limit:
            break
    return out


def _document_tokens(row: tuple) -> list[str]:
    heading = token_list(row[4])
    body = token_list(row[5])
    tokens = heading * 3 + body
    if _stemmed(row[0]):
        # Same length as the plain tokens, so the average document length does not move.
        return [STEM + turkish_stem(token) for token in tokens]
    return tokens


def _bm25(query: list[str], documents: list[list[str]], k1: float = 1.2, b: float = 0.75) -> list[float]:
    total = len(documents)
    frequencies = []
    lengths = []
    document_frequency: Counter[str] = Counter()
    for tokens in documents:
        counts = Counter(tokens)
        frequencies.append(counts)
        lengths.append(sum(counts.values()) or 1)
        document_frequency.update(counts.keys())
    average = sum(lengths) / total
    scores = []
    for index, counts in enumerate(frequencies):
        score = 0.0
        for term in query:
            freq = counts.get(term, 0)
            if not freq:
                continue
            seen = document_frequency[term]
            idf = math.log(1 + (total - seen + 0.5) / (seen + 0.5))
            denom = freq + k1 * (1 - b + b * lengths[index] / average)
            score += idf * (freq * (k1 + 1)) / denom
        scores.append(score)
    return scores


def _vectors(query: str, rows: list[tuple]) -> list[float] | None:
    provider = embedding_provider()
    if provider == "none":
        return None
    texts = [query] + [f"{row[4]}\n{row[5][:2000]}" for row in rows]
    if provider == "openai":
        vectors = _openai_many(texts)
    else:
        vectors = None
    if vectors is None:
        vectors = [_hash_embed(token_list(text)) for text in texts]
    query_vec = vectors[0]
    return [_cosine(query_vec, vector) for vector in vectors[1:]]


def _openai_many(texts: list[str]) -> list[list[float]] | None:
    key = os.environ.get("EMBEDDING_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        return None
    model = os.environ.get("EMBEDDING_MODEL", "").strip() or "text-embedding-3-small"
    url = os.environ.get("EMBEDDING_URL", "").strip() or "https://api.openai.com/v1/embeddings"
    found: list[list[float] | None] = [None] * len(texts)
    missing: list[int] = []
    for index, text in enumerate(texts):
        cached = _cache_get(model, text)
        if cached is None:
            missing.append(index)
        else:
            found[index] = cached
    for start in range(0, len(missing), 64):
        batch = missing[start : start + 64]
        payload = json.dumps({"model": model, "input": [texts[index][:8000] for index in batch]}).encode()
        request = urllib.request.Request(
            url,
            data=payload,
            headers={"content-type": "application/json", "authorization": f"Bearer {key}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = json.loads(response.read().decode())
            rows = body["data"]
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None
        for item, index in zip(rows, batch):
            vector = [float(value) for value in item["embedding"]]
            found[index] = vector
            _cache_put(model, texts[index], vector)
    if any(vector is None for vector in found):
        return None
    return found  # type: ignore[return-value]


def _cache_path() -> Path:
    raw = os.environ.get("EMBEDDING_CACHE", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[1] / "data" / "embeddings.db"


def _cache_get(model: str, text: str) -> list[float] | None:
    path = _cache_path()
    if not path.is_file():
        return None
    digest = hashlib.sha256(text.encode()).hexdigest()
    con = sqlite3.connect(path)
    try:
        row = con.execute("select vector from embeddings where model = ? and digest = ?", (model, digest)).fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        con.close()
    if row is None:
        return None
    return [float(value) for value in json.loads(row[0])]


def _cache_put(model: str, text: str, vector: list[float]) -> None:
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(text.encode()).hexdigest()
    con = sqlite3.connect(path)
    try:
        con.execute("create table if not exists embeddings (model text, digest text, vector text, primary key (model, digest))")
        con.execute(
            "insert or replace into embeddings (model, digest, vector) values (?, ?, ?)",
            (model, digest, json.dumps(vector)),
        )
        con.commit()
    finally:
        con.close()


def _hash_embed(words: list[str]) -> list[float]:
    vector = [0.0] * _DIM
    for word in words:
        digest = hashlib.blake2s(word.encode(), digest_size=8).digest()
        slot = int.from_bytes(digest[:4], "little") % _DIM
        sign = 1.0 if digest[4] & 1 == 0 else -1.0
        vector[slot] += sign
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


def _article_sort(article: str) -> tuple[int, str]:
    digits = ""
    for char in article:
        if char.isdigit():
            digits += char
        else:
            break
    if not digits:
        return (10**9, article)
    return (int(digits), article)
