"""Find the held articles that answer a plain-language question.

Word-overlap search always returns something, even for a question the pack does
not cover, so Jev decides. Code owns the candidates and the order at each step:

1. keywords: BM25 per jurisdiction (registry keywords add German and Turkish words to an
             English question); at most JEV_MAX_CANDIDATES (default 8) go to Jev, which
             reads each against the question. One request.
2. fallback, only when step 1 gives Jev nothing that answers:
   acts:     one Noul per held act (several may apply), from English descriptions
   articles: one Choice over the headings of the chosen acts; the likeliest go on
   answers:  one Noul per article (at most JEV_MAX_CANDIDATES), against the passage that matters

Every request is cached (jev.ask_cached), so a repeated question makes no call. Any Jev
failure, including the daily cap, returns None and the caller fails closed. An empty list
means Jev looked and nothing held answers.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3

from citebot import jev, jurisdictions
from citebot.match import Named, _rows, named_from_row

ACT_FLOOR = 0.5
MAX_ACTS = 3
ARTICLE_POOL = 254
SHORTLIST = 8
FLOOR = 0.5
_CLIP = 3000
_NONE = "none"
DEFAULT_MAX_CANDIDATES = 8


def max_candidates() -> int:
    """JEV_MAX_CANDIDATES: the most articles whose text goes to Jev for one question."""
    try:
        return max(1, int(os.environ.get("JEV_MAX_CANDIDATES", "").strip() or DEFAULT_MAX_CANDIDATES))
    except ValueError:
        return DEFAULT_MAX_CANDIDATES


# English names and scope for every act in the registry (citebot/registry/*.json). Swiss
# acts are held in German and Turkish acts in Turkish, so this is what lets an English
# question find them.
ACTS = jurisdictions.scopes()


def _scope(native_id: str, fallback: str = "") -> str:
    """An act's English scope, read from the registry now (it can be reloaded)."""
    return jurisdictions.scopes().get(native_id, fallback)

_ANSWERS = {
    "type": "noul",
    "criteria": {
        "true": (
            "The article itself states a rule, duty, right, definition or condition that "
            "answers what the question asks."
        ),
        "false": (
            "The article is about something else, or only shares words or a broad topic "
            "with the question without answering it."
        ),
    },
}


def find(
    con: sqlite3.Connection, question: str, limit: int = 3, jurisdiction: str | None = None,
    exclude: tuple[str, str] | None = None, jurisdictions: list[str] | None = None,
) -> list[Named] | None:
    """Up to `limit` held articles that answer `question`, best first, limited to the given
    jurisdictions (upper-case codes) when any are named.

    None means Jev was not available (down, no key, timed out, or over the daily cap); []
    means nothing held answers. Callers that price or charge must treat None like [] (fail
    closed). A link-only instrument Jev picks is returned as a free card (Named.link_only).
    """
    if not question.strip() or not jev.enabled():
        return None
    allowed = {jurisdiction} if jurisdiction else ({code.upper() for code in jurisdictions} if jurisdictions else None)
    rows = [
        row for row in _rows(con)
        if (allowed is None or row[0] in allowed) and (exclude is None or (row[1], row[3]) != exclude)
    ]
    cap = max_candidates()
    candidates = keyword_candidates(question, rows, cap)
    if candidates:
        kept = answering(question, candidates)
        if kept is None:
            return None
        if kept:
            return [item for item, _p in kept[:limit]]
    return _fallback(question, rows, allowed, limit, cap)


def keyword_candidates(question: str, rows: list[tuple], cap: int) -> list[Named]:
    """BM25 per jurisdiction, then taken in turn from each jurisdiction's best until `cap`."""
    from citebot.rank import rank_rows

    by_jurisdiction: dict[str, list[tuple]] = {}
    for row in rows:
        by_jurisdiction.setdefault(row[0], []).append(row)
    ranked = [rank_rows(subset, question, cap) for _code, subset in sorted(by_jurisdiction.items())]
    out: list[Named] = []
    for position in range(cap):
        for hits in ranked:
            if position < len(hits) and len(out) < cap:
                out.append(hits[position])
    return out


def _fallback(question: str, rows: list[tuple], allowed: set[str] | None, limit: int, cap: int) -> list[Named] | None:
    """The three-step search, for a question the keyword candidates did not answer."""
    scopes = jurisdictions.scopes()
    held = sorted({row[1] for row in rows if row[1] in scopes})
    links = [inst.native_id for inst in jurisdictions.instruments()
             if inst.link_only and inst.native_id in scopes and (allowed is None or inst.jurisdiction in allowed)]
    options = held + [native for native in links if native not in held]
    if not options:
        return []
    acts = _acts(question, options)
    if acts is None:
        return None
    if not acts:
        return []
    cards = [_link_card(native) for native in acts if native in links]
    pool = [named_from_row(row, 0) for row in rows if row[1] in acts]
    if not pool:
        return cards[:limit]
    shortlist = _articles(question, pool)
    if shortlist is None:
        return None
    if not shortlist:
        return cards[:limit]
    kept = answering(question, shortlist[:cap])
    if kept is None:
        return None
    return ([item for item, _p in kept] + cards)[:limit]


def _link_card(native_id: str) -> Named:
    from citebot.lookup import link_only_item

    return link_only_item(jurisdictions.instrument(native_id))


def _languages_note(codes: set[str]) -> str:
    """'Headings of Swiss acts are in German; of Turkish acts in Turkish.' for the acts shown."""
    parts = []
    for code in sorted(codes):
        found = jurisdictions.get(code)
        language = jurisdictions.default_language(code)
        if found is not None and language != "en":
            parts.append(f"{found.adjective} acts are in {found.language_name(language)}")
    return ("Headings of " + "; of ".join(parts) + ".") if parts else ""


def _acts(question: str, held: list[str]) -> list[str] | None:
    # Each question names its act in full. Pointing at acts[N] in a 37-item list
    # let Jev mix up neighbouring entries.
    questions = {
        f"act{index}": {
            "type": "noul",
            "instructions": (
                f"Act: {_scope(act)}. Would this act contain the legal rule or definition that "
                "answers `question`? Answer yes only if this act governs the subject asked about."
            ),
            "criteria": {
                "true": "This act governs the subject of the question.",
                "false": "This act is about something else, or the question is not about law held here.",
            },
        }
        for index, act in enumerate(held)
    }
    content = jev.content_hash("acts", *(f"{act}={_scope(act)}" for act in held))
    answers = jev.ask_cached(question, content, {"question": question}, questions)
    if answers is None:
        return None
    scored = [(held[i], float((answers.get(f"act{i}") or {}).get("noul") or 0.0)) for i in range(len(held))]
    scored = [pair for pair in scored if pair[1] >= ACT_FLOOR]
    scored.sort(key=lambda pair: -pair[1])
    return [act for act, _p in scored[:MAX_ACTS]]


def _articles(question: str, pool: list[Named]) -> list[Named] | None:
    """The likeliest articles by heading, as a Choice over the pool."""
    if len(pool) > ARTICLE_POOL:
        pool = _word_rank(question, pool)[:ARTICLE_POOL]
    options = {f"p{index}": f"{_scope(item.instrument_id, item.title).split(':')[0]}, {_label(item)}" for index, item in enumerate(pool)}
    options[_NONE] = "none of these articles is likely to answer the question"
    hint = _languages_note({item.jurisdiction for item in pool})
    content = jev.content_hash("headings", *(f"{key}={value}" for key, value in options.items()))
    answers = jev.ask_cached(
        question,
        content,
        {"question": question},
        {
            "article": {
                "type": "choice",
                "instructions": (
                    "Which article, judging from its act and heading, most likely states the rule "
                    "or definition that answers `question`?" + (f" {hint}" if hint else "")
                ),
                "criteria": options,
            }
        },
    )
    if answers is None or "article" not in answers:
        return None
    probabilities = answers["article"].get("probabilities") or {}
    ranked = sorted(
        ((key, p) for key, p in probabilities.items() if key != _NONE),
        key=lambda pair: -pair[1],
    )
    return [pool[int(key[1:])] for key, _p in ranked[:SHORTLIST]]


def answering(question: str, candidates: list[Named]) -> list[tuple[Named, float]] | None:
    """Candidates that answer `question`, best first. None when Jev did not answer.

    Each article is cached on its own under (question, its text hash, model): only the
    articles not asked about before go to Jev, in one request."""
    if not candidates or not jev.enabled():
        return None
    candidates = candidates[: max_candidates()]
    keys = [jev.cache_key(question, text_hash(item)) for item in candidates]
    scores: dict[int, float] = {}
    for index, key in enumerate(keys):
        cached = jev.cached_score(key)
        if cached is not None:
            scores[index] = cached
    missing = [index for index in range(len(candidates)) if index not in scores]
    if missing:
        asked = [candidates[index] for index in missing]
        languages = sorted({_language_of(item) for item in asked} | {"English"})
        state = {
            "question": question,
            "articles": [
                {"act": _scope(item.instrument_id, item.title), "article": item.article, "heading": item.heading,
                 "text": passage(item.text, question)}
                for item in asked
            ],
        }
        questions = {
            f"a{position}": {
                **_ANSWERS,
                "instructions": (
                    f"Does `articles[{position}]` answer `question`? The article may be in "
                    f"{' or '.join(languages)}; judge what it says, not the language."
                ),
            }
            for position in range(len(asked))
        }
        answers = jev.ask(state, questions)
        if answers is None or any(f"a{position}" not in answers for position in range(len(asked))):
            return None
        for position, index in enumerate(missing):
            scores[index] = float(answers[f"a{position}"].get("noul") or 0.0)
            jev.remember_score(keys[index], scores[index])
    scored = [(item, scores[index]) for index, item in enumerate(candidates)]
    kept = [pair for pair in scored if pair[1] >= FLOOR]
    kept.sort(key=lambda pair: -pair[1])
    return kept


def _language_of(item: Named) -> str:
    found = jurisdictions.get(item.jurisdiction)
    language = item.language or jurisdictions.default_language(item.jurisdiction)
    return found.language_name(language) if found else "English"


def text_hash(item: Named) -> str:
    """The provision's text_hash: sha256 of its text, as the pack stores it (model.Provision)."""
    return hashlib.sha256(item.text.encode("utf-8")).hexdigest()


def passage(text: str, question: str, size: int = _CLIP) -> str:
    """The stretch of a long article where the question's words cluster."""
    flat = " ".join(text.split())
    if len(flat) <= size:
        return flat
    words = [w for w in re.findall(r"[a-zäöü]{4,}", question.lower())]
    lowered = flat.lower()
    best, best_hits = 0, -1
    for start in range(0, len(flat) - size + 1, 250):
        window = lowered[start:start + size]
        hits = sum(window.count(word[:6]) for word in words)
        if hits > best_hits:
            best, best_hits = start, hits
    return ("... " if best else "") + flat[best:best + size] + " ..."


def _label(item: Named) -> str:
    heading = " ".join((item.heading or "").split())
    if not heading:
        heading = " ".join(item.text.split())[:110]
    return f"Art. {item.article} {heading}"[:160]


def _word_rank(question: str, pool: list[Named]) -> list[Named]:
    words = set(re.findall(r"[a-zäöü]{4,}", question.lower()))
    def hits(item: Named) -> int:
        text = (item.heading + " " + item.text[:600]).lower()
        return sum(1 for word in words if word[:6] in text)
    return sorted(pool, key=hits, reverse=True)


_SAME_SUBJECT = {
    "type": "noul",
    "criteria": {
        "true": "The article deals with the same legal subject as `source`, not just shared words.",
        "false": "The article is about a different subject, or only shares words or a broad area with `source`.",
    },
}


def same_subject(source: Named, candidates: list[Named]) -> list[Named] | None:
    """Candidates that deal with the same legal subject as `source`. None when Jev did not answer."""
    if not candidates or not jev.enabled():
        return None
    state = {
        "source": {"act": _scope(source.instrument_id, source.title), "article": source.article,
                   "heading": source.heading, "text": passage(source.text, source.heading or source.title, 1500)},
        "articles": [
            {"act": _scope(item.instrument_id, item.title), "article": item.article, "heading": item.heading,
             "text": passage(item.text, source.heading or source.title, 1500)}
            for item in candidates
        ],
    }
    languages = sorted({_language_of(item) for item in [source, *candidates]} | {"English"})
    questions = {
        f"a{index}": {**_SAME_SUBJECT, "instructions": (
            f"Does `articles[{index}]` deal with the same legal subject as `source`? "
            f"Either may be in {' or '.join(languages)}."
        )}
        for index in range(len(candidates))
    }
    # Cached under the source article and the candidates' text hashes.
    content = jev.content_hash("same", *(text_hash(item) for item in candidates))
    answers = jev.ask_cached(f"same subject as {text_hash(source)}", content, state, questions)
    if answers is None or any(f"a{index}" not in answers for index in range(len(candidates))):
        return None
    scored = [(item, float(answers[f"a{index}"].get("noul") or 0.0)) for index, item in enumerate(candidates)]
    kept = [pair for pair in scored if pair[1] >= FLOOR]
    kept.sort(key=lambda pair: -pair[1])
    return [item for item, _p in kept]


def subject_question(item: Named) -> str:
    """A plain question for "what else covers this article's subject", used for equivalents."""
    act = _scope(item.instrument_id, item.title).split(":")[0]
    heading = item.heading or " ".join(item.text.split())[:120]
    return f"Which rule covers the same subject as {act}, Article {item.article}: {heading}?"
