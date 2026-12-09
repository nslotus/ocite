"""Topic menu, previews, and the buttons that follow a paid answer.

The bot sends what these functions return. Tests call them without Telegram.
Previews and paid cards are Telegram HTML (``Outgoing.html``); plain text is
escaped by the bot before sending.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from html import escape
from pathlib import Path

from citebot import citations, concepts, jurisdictions, usage
from citebot.core import not_held_text, search_scope, trip
from citebot.crosswalk import equivalent_for
from citebot.explain import explain_text, llm_configured
from citebot.lookup import cite, notes_for, translation_of
from citebot.match import Named, is_repealed
from citebot.pack import connect
from citebot.pay import stars_price
from citebot.present import (
    ENGLISH_TOP,
    FOOTER,
    SNIPPET_MAX_HITS,
    article_label,
    footer_notice,
    link_only_card,
    paid_card,
    preview_block,
    repealed_card,
    short_name,
    snippet,
    trip_card,
    trip_preview,
)
from citebot.rank import related_articles
from citebot.relevance import find, same_subject, subject_question
from citebot.travel_door import trip_probability
from citebot.watch import add_watch

# Below this, a plain message stays with law search, which is the answer it got before routing.
TRIP_ROUTE_FLOOR = 0.7

_TOPICS = Path(__file__).resolve().parent / "topics.json"
_NOTHING_HELD = (
    "No article held answers this, so nothing is offered for sale. The pack holds law on data "
    "protection, anti-money laundering, payments, crypto-assets and financial services from the "
    "EU, Switzerland, the UK, the US and other countries.\n\n"
    "Try other words, name an article (/cite GDPR 17), or open /start to browse topics."
)
_PREVIEW = "Here is what answers this. Previews are free; tap to unlock the full text."


@dataclass(frozen=True)
class Invoice:
    request: str
    preview: str
    body: str
    follow: str


@dataclass(frozen=True)
class Outgoing:
    text: str
    keyboard: dict | None = None
    invoice: Invoice | None = None
    # True when `text` is already Telegram HTML; plain text is escaped by the bot.
    html: bool = False
    # Further messages sent after `text`, for a full text longer than one message.
    more: tuple[str, ...] = ()
    # A paid answer offered behind an "Unlock full answer" button. The bot stores it and
    # creates the order (and shows payment instructions) only when the button is tapped.
    pending: Invoice | None = None


TRIP_OFF = "Trip lookups are switched off for now. Ask about a law, or open /start to browse topics."


def trip_enabled() -> bool:
    """/trip is off unless TRIP_ENABLED=1: its paid reply has not been tested end to end."""
    return os.environ.get("TRIP_ENABLED", "").strip() == "1"


def topics() -> list[dict]:
    found = json.loads(_TOPICS.read_text(encoding="utf-8"))["topics"]
    return found if trip_enabled() else [topic for topic in found if topic["id"] != "travel"]


def topic_by_id(topic_id: str) -> dict | None:
    for topic in topics():
        if topic["id"] == topic_id:
            return topic
    return None


def start_keyboard() -> dict:
    rows = []
    current: list[dict] = []
    for topic in topics():
        current.append({"text": topic["label"], "callback_data": f"topic:{topic['id']}"})
        if len(current) == 2:
            rows.append(current)
            current = []
    if current:
        rows.append(current)
    return {"inline_keyboard": rows}


def question_keyboard(topic_id: str) -> dict | None:
    topic = topic_by_id(topic_id)
    if topic is None:
        return None
    rows = []
    for index, question in enumerate(topic["questions"]):
        label = question["text"]
        if len(label) > 60:
            label = label[:57] + "..."
        rows.append([{"text": label, "callback_data": f"ask:{topic_id}:{index}"}])
    return {"inline_keyboard": rows}


def on_question(topic_id: str, index: int) -> Outgoing:
    topic = topic_by_id(topic_id)
    if topic is None or index < 0 or index >= len(topic["questions"]):
        return Outgoing("That question is not in the menu.")
    question = topic["questions"][index]
    if question.get("kind") == "trip":
        return _trip(question["text"])
    return _search(question["text"])


def on_free_text(text: str) -> Outgoing:
    """A plain message goes to law search unless Jev is fairly sure it is a trip question."""
    if bare_article(text) is not None or cite(text) is not None:
        return _search(text)
    probability = trip_probability(text) if trip_enabled() else None  # off: no Jev call, plain law search
    if probability is not None and probability >= TRIP_ROUTE_FLOOR:
        return _trip(text)
    return _search(text)


def on_unlock(instrument: str, article: str) -> Outgoing:
    item = cite(f"{instrument} {article}")
    if item is None:
        return Outgoing("Not held.")
    if item.link_only:
        # The text is not held: the free card with the official link, never an invoice.
        return Outgoing(link_only_card(item), html=True)
    if is_repealed(item):
        return repealed_reply(item)
    return Outgoing("", invoice=_article_invoice(item))


def repealed_reply(item: Named) -> Outgoing:
    """A repealed article is free: the card with its footnote, no invoice."""
    return Outgoing(repealed_card(item, notes_for(item)), html=True)


def on_equivalent(instrument: str, article: str) -> Outgoing:
    item = cite(f"{instrument} {article}")
    if item is None:
        return Outgoing("Not held.")
    if not concepts.shown(item.jurisdiction):
        return Outgoing("Same-topic lookups are not offered for this text: it is not sold.")
    other = _equivalent_with(item.jurisdiction)
    con = connect()
    try:
        found = equivalent_for(con, item)
        # An article filed under no topic only gets suggestions Jev reads as covering the same
        # subject, from the jurisdiction the registry names (equivalent_with).
        suggested = [] if found.mapped or other is None else (
            find(con, subject_question(item), jurisdiction=other) or []
        )
    finally:
        con.close()
    hits = found.hits if found.mapped else suggested
    lines = [escape(found.text)]
    if not found.mapped and not suggested:
        lines.append("")
        lines.append(escape("No article on file in the other jurisdiction covers this subject closely enough to name."))
    if hits:
        lines.append("")
        lines.append(_preview_lines(hits))
    return Outgoing("\n".join(lines), _unlock_keyboard(hits), html=True)


def on_related(instrument: str, article: str) -> Outgoing:
    item = cite(f"{instrument} {article}")
    if item is None:
        return Outgoing("Not held.")
    con = connect()
    try:
        candidates = related_articles(con, item, limit=8)
    finally:
        con.close()
    # Fails closed: without Jev's same-subject check nothing is offered.
    hits = (same_subject(item, candidates) or [])[:4]
    if not hits:
        return Outgoing("No related article on file deals with the same subject.")
    text = escape("Related articles on file. The preview is free; the full text is paid.") + "\n\n"
    text += _preview_lines(hits)
    return Outgoing(text, _unlock_keyboard(hits), html=True)


_LINKS_SHOWN = 20
_LINKS_BUTTONS = 6


def on_citations(instrument: str, article: str) -> Outgoing:
    item = cite(f"{instrument} {article}")
    return Outgoing("Not held.") if item is None else _citations(item)


def on_cites_command(text: str) -> Outgoing:
    """/cites MiCA 60: the national sections that cite it. /cites KMAG 50: what it cites."""
    if not text.strip():
        return Outgoing("Add an act and an article, for example:\n/cites MiCA 60\n/cites GwG DE 12")
    usage.count("cites")
    item = cite(text)
    if item is None or item.link_only:
        usage.miss("citation", text)
        return Outgoing("I don't have that one on file. Check the act and the number, for example /cites MiCA 60.")
    return _citations(item)


def _citations(item: Named) -> Outgoing:
    """Names and headings only, free; each text is unlocked like any other."""
    name = f"{short_name(item)} {article_label(item)}"
    hits = citations.linked(item)
    eu = item.jurisdiction == "EU"
    if not eu and not citations.read_from(item.jurisdiction):
        return Outgoing("Citations of EU law are only read from German, Austrian, Liechtenstein and Estonian law, "
                        f"so I cannot say what {name} cites.")
    if not hits:
        none = (f"I found no German, Austrian, Liechtenstein or Estonian section on file that cites {name} by number."
                if eu else f"I found no EU article on file that {name} cites by number.")
        return Outgoing(f"{none}\nA law can also refer to it by a defined name, which is not read.")
    head = f"Sections on file that cite {name}:" if eu else f"EU articles on file that {name} cites:"
    lines = [escape(head), ""]
    for hit in hits[:_LINKS_SHOWN]:
        flag = "" if hit.jurisdiction == "EU" else f"{hit.jurisdiction} · "
        lines.append(escape(f"• {flag}{short_name(hit)} {article_label(hit)} {hit.heading}".rstrip()))
    if len(hits) > _LINKS_SHOWN:
        lines.append(escape(f"… and {len(hits) - _LINKS_SHOWN} more."))
    lines += ["", escape("A citation is not a finding that one law implements or equals the other.")]
    return Outgoing("\n".join(lines), _unlock_keyboard(hits[:_LINKS_BUTTONS]), html=True)


def _links_label(article: dict) -> str | None:
    item = cite(f"{article['instrument_id']} {article['article']}")
    count = 0 if item is None else citations.link_count(item)
    if not count:
        return None
    return f"Cited by national law ({count})" if item.jurisdiction == "EU" else f"EU articles it cites ({count})"


def on_full_text(item: Named) -> Outgoing:
    """The whole article. The bot calls this only for an article this chat has paid for."""
    from citebot.present import full_text_chunks

    chunks = full_text_chunks(item, notes=notes_for(item))
    return Outgoing(chunks[0], html=True, more=tuple(chunks[1:]))


def on_explain(instrument: str, article: str) -> Outgoing:
    if not llm_configured():
        return Outgoing("Plain-language explanation is off until LLM_PROVIDER is set.")
    item = cite(f"{instrument} {article}")
    if item is None:
        return Outgoing("Not held.")
    if not _explainable(item.jurisdiction):
        # An English explanation of such text would be a machine translation shown as the law.
        found = jurisdictions.get(item.jurisdiction)
        language = found.language_name(jurisdictions.default_language(item.jurisdiction)) if found else "the source language"
        return Outgoing(f"These articles are shown in {language} only. No explanation or translation is given.")
    return _explained(item.title, item.article, item.text)


def on_explain_trip(body: str) -> Outgoing:
    if not llm_configured():
        return Outgoing("Plain-language explanation is off until LLM_PROVIDER is set.")
    return _explained("Travel register entry", "", body)


def _explained(title: str, article: str, text: str) -> Outgoing:
    try:
        return Outgoing(explain_text(title, article, text))
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        # Said once, not raised: a raised error would make polling fetch the same tap again.
        return Outgoing("The explanation service did not answer. Please try again later.")


def on_watch(chat_id: int, jurisdiction: str, instrument: str, article: str) -> Outgoing:
    return Outgoing(add_watch(chat_id, jurisdiction, instrument, article))


def followup_keyboard(follow: dict) -> dict | None:
    """One row per paid article: Show full text, Same topic elsewhere, Related.
    The concepts decide which other jurisdictions the second button names (citebot/concepts.py);
    the registry decides whether it may be explained in English (explain: no for text held only in its own
    language, where an explanation would be a machine translation)."""
    articles = follow.get("articles") or []
    rows: list[list[dict]] = []
    single = len(articles) == 1
    for article in articles:
        ref = f"{article['jurisdiction']}:{article['instrument_id']}:{article['article']}"
        prefix = "" if single else f"{_short(article)} · "
        row = [{"text": prefix + "Show full text", "callback_data": f"full:{ref}"}]
        elsewhere = _elsewhere_label(article)
        if elsewhere:
            row.append({"text": elsewhere, "callback_data": f"eq:{ref}"})
        row.append({"text": "Related", "callback_data": f"rel:{ref}"})
        rows.append(row)
        rows.append([{"text": prefix + "🔔 Watch changes", "callback_data": f"wat:{ref}"}])
        links = _links_label(article)
        if links:
            rows.append([{"text": prefix + links, "callback_data": f"cit:{ref}"}])
        if article.get("en"):
            rows.append([{"text": prefix + ENGLISH_TOP, "callback_data": f"en:{ref}"}])
        if llm_configured() and _explainable(article["jurisdiction"]):
            rows.append([{"text": prefix + "Explain simply", "callback_data": f"exp:{ref}"}])
    trip_text = str(follow.get("trip") or "")
    if trip_text and llm_configured():
        rows.append([{"text": "Explain simply", "callback_data": "exp:T"}])
    if not rows:
        return None
    return {"inline_keyboard": rows}


def article_follow(items: list[Named], trip_text: str = "") -> str:
    return json.dumps(
        {
            "articles": [_ref(item) for item in items[:3]],
            "trip": trip_text,
        },
        ensure_ascii=False,
    )


def on_search(text: str, codes: str | None = None) -> Outgoing:
    """Law search, limited to the countries `/in uk,sg` names, or the ones the question names
    ("in Singapore", "UK", "FCA"). A country not held yet is said so, free."""
    return _search(text, codes)


def _eu_hint(held: list[str]) -> str:
    """'/in de' leaves EU law out, which applies there: say so rather than let it pass unseen."""
    members = [found for found in map(jurisdictions.get, held) if found is not None and found.eu_member]
    if not members or "EU" in held:
        return ""
    listed = ",".join([*(code.lower() for code in held), "eu"])
    return f"EU law such as the GDPR also applies in {members[0].name}. To include it, send /in {listed} and your question."


def _search(text: str, codes: str | None = None) -> Outgoing:
    scope = search_scope(text, codes)
    missing = not_held_text(scope.not_held)
    if codes:
        hint = _eu_hint(scope.held or [])
        missing = "\n\n".join(part for part in (missing, hint) if part)
    usage.count("search")
    if scope.not_held:
        usage.miss("country " + ",".join(item.code for item in scope.not_held), text)
    if scope.held == []:
        # Only countries not held yet: say so, free, no button.
        return Outgoing(missing)
    article = bare_article(text)
    if article is not None:
        return _bare_article_reply(article, scope.held, missing)
    cited = cite(text)
    if cited is not None and (scope.held is None or cited.jurisdiction in scope.held):
        return _cited_reply(cited, missing)
    con = connect()
    try:
        found = find(con, text) if scope.held is None else find(con, text, jurisdictions=scope.held)
    finally:
        con.close()
    # Fails closed: no key, Jev down, timed out or over the daily cap (None) is treated like
    # nothing held. Nothing is priced unless Jev has read the article against the question.
    if not found:
        usage.miss("unavailable" if found is None else "nothing", text)
        return Outgoing(f"{missing}\n\n{_NOTHING_HELD}" if missing else _NOTHING_HELD)
    usage.count("preview")
    lines = ([escape(missing), ""] if missing else []) + [escape(_PREVIEW), "", _preview_lines(found), "", escape(FOOTER)]
    return Outgoing("\n".join(lines), _unlock_keyboard(found), html=True)


_BARE_ARTICLE = re.compile(
    r"^\s*(?:articles?|artikel|articolo|art\.?|§|madde)\s*(?P<article>\d+[a-z]{0,3})"
    r"(?:\s*(?:para(?:graph)?\.?|abs\.?|al\.?)?\s*\d+)?\s*[?.!]*\s*$",
    re.IGNORECASE,
)
# More acts than this have the number: name them, free, rather than pick some to sell.
BARE_ARTICLE_MAX = 8


def bare_article(text: str) -> str | None:
    """The article key of a message that is only an article number ("Art. 4a", "Article 4?"),
    with no act named; None otherwise."""
    found = _BARE_ARTICLE.match(text or "")
    if found is None:
        return None
    return found.group("article").lower().lstrip("0") or "0"


def _bare_article_reply(article: str, held: list[str] | None, missing: str) -> Outgoing:
    """Every held act with exactly this article, never a different article that reads alike."""
    hits = _articles_numbered(article, held)
    label = f"Article {article}"
    if not hits:
        text = (f"No act on file has an {label}, so nothing is offered for sale. "
                "Name the act with the number, for example \"GDPR Article 17\".")
        return Outgoing(f"{missing}\n\n{text}" if missing else text)
    if len(hits) > BARE_ARTICLE_MAX:
        names = ", ".join(short_name(item) for item in hits)
        text = (f"{label} is in {len(hits)} acts on file: {names}. Name the act with the number, "
                f"for example \"{short_name(hits[0])} {label}\".")
        return Outgoing(f"{missing}\n\n{text}" if missing else text)
    acts = "this act" if len(hits) == 1 else "these acts"
    head = f"{label} is on file in {acts}. Tap one to unlock the full text."
    lead = [escape(missing), ""] if missing else []
    lines = lead + [escape(head), "", _preview_lines(hits), "", escape(FOOTER)]
    return Outgoing("\n".join(lines), _unlock_keyboard(hits), html=True)


def _cited_reply(item: Named, missing: str) -> Outgoing:
    """A message that is a citation ("AI Act Article 4a") answers with that article, no Jev:
    the free preview and its unlock button, the link-only card, or the free repealed card."""
    if item.link_only:
        return Outgoing(link_only_card(item), html=True)
    if is_repealed(item):
        return repealed_reply(item)
    head = f"{short_name(item)} {article_label(item)} is on file. Tap to unlock the full text."
    lead = [escape(missing), ""] if missing else []
    lines = lead + [escape(head), "", _preview_lines([item]), "", escape(FOOTER)]
    return Outgoing("\n".join(lines), _unlock_keyboard([item]), html=True)


def _articles_numbered(article: str, held: list[str] | None) -> list[Named]:
    """One row per act (the row cite() would pick), in the registry's cite order; repealed
    articles left out."""
    from citebot.match import named_from_row
    from citebot.pack import article_select

    con = connect()
    try:
        rows = con.execute(article_select(con) + " where article = ?", (article,)).fetchall()
    finally:
        con.close()
    order = {item.code: index for index, item in enumerate(jurisdictions.all_jurisdictions())}
    seen: dict[tuple[str, str], Named] = {}
    for row in rows:
        if held is not None and row[0] not in held:
            continue
        item = named_from_row(row, 0)
        if (item.jurisdiction, item.instrument_id) not in seen and not is_repealed(item):
            seen[(item.jurisdiction, item.instrument_id)] = item
    return sorted(seen.values(), key=lambda item: (order.get(item.jurisdiction, len(order)), short_name(item).lower()))


def on_trip(text: str) -> Outgoing:
    """A /trip command or a plain message routed as a trip."""
    return _trip(text) if trip_enabled() else Outgoing(TRIP_OFF)


def _trip(text: str) -> Outgoing:
    reply = trip(text)
    # No matching rule: the register's free reply ("nothing held", "where are you
    # going?"), never an invoice.
    if not reply.charge or not reply.entries:
        return Outgoing(reply.body if not reply.charge else _NOTHING_HELD)
    follow = article_follow([], text)
    return Outgoing(
        trip_preview(reply.entries, reply.route),
        html=True,
        pending=Invoice(request=text, preview=reply.preview, body=trip_card(reply), follow=follow),
    )


def card_for(item: Named) -> str:
    """The paid card for one article, its footnotes under it."""
    return paid_card(item, notes_for(item))


def on_english(item: Named) -> Outgoing:
    """A held unofficial English translation of a paid article (Fedlex's, for Swiss acts),
    labelled as such."""
    english = translation_of(item, "en") if _has_translation(item.jurisdiction, "en") else None
    if english is None:
        return Outgoing("No English translation of this article is on file.")
    return on_full_text(english)


def _article_invoice(item: Named) -> Invoice:
    return Invoice(
        request=f"unlock {item.jurisdiction} {item.instrument_id} {item.article}",
        preview=f"{short_name(item)} {article_label(item)} is on file. The text is in the paid reply.",
        body=card_for(item),
        follow=article_follow([item]),
    )


def _preview_lines(hits: list[Named]) -> str:
    """Numbered preview entries, Telegram HTML."""
    # A long list stays heading-only, to fit one message.
    quoted = len(hits) <= SNIPPET_MAX_HITS
    blocks = [preview_block(index, item, quoted) for index, item in enumerate(hits, start=1)]
    # Law text shown carries the notice its licence requires.
    notices = dict.fromkeys(footer_notice(item) for item in hits if quoted and snippet(item))
    blocks += [f"<i>{escape(notice, quote=False)}</i>" for notice in notices if notice]
    return "\n\n".join(blocks)


def _unlock_keyboard(hits: list[Named]) -> dict | None:
    if not hits:
        return None
    rows = []
    for item in hits:
        if item.link_only:
            # A link-only card is free and already shows its link; there is nothing to unlock.
            continue
        data = f"open:{item.jurisdiction}:{item.instrument_id}:{item.article}"
        label = f"Unlock {short_name(item)} {article_label(item)} · {stars_price()} ⭐"
        rows.append([{"text": label, "callback_data": data}])
    return {"inline_keyboard": rows} if rows else None


def _ref(item: Named) -> dict:
    ref = {
        "jurisdiction": item.jurisdiction,
        "instrument_id": item.instrument_id,
        "article": item.article,
    }
    if _has_translation(item.jurisdiction, "en") and translation_of(item, "en") is not None:
        ref["en"] = True
    return ref


def _short(article: dict) -> str:
    return jurisdictions.article_label(article["jurisdiction"], article["article"], article.get("instrument_id", ""))


def _elsewhere_label(article: dict) -> str | None:
    """'Same topic elsewhere: CH · UK', those with a verified match first. An article filed under
    no topic keeps a bare button when the registry names a jurisdiction to look in; text that is
    not sold gets none."""
    code = article["jurisdiction"]
    if not concepts.shown(code):
        return None
    try:
        con = connect()
    except sqlite3.Error:
        con = None
    try:
        codes = concepts.elsewhere(code, article["instrument_id"], article["article"], con)
    finally:
        if con is not None:
            con.close()
    if codes:
        return "Same topic elsewhere: " + " · ".join(codes)
    return "Same topic elsewhere" if _equivalent_with(code) else None


def _equivalent_with(code: str) -> str | None:
    found = jurisdictions.get(code)
    other = found.equivalent_with if found else None
    return other if other and jurisdictions.get(other) else None


def _explainable(code: str) -> bool:
    found = jurisdictions.get(code)
    return bool(found and found.explain)


def _has_translation(code: str, language: str) -> bool:
    found = jurisdictions.get(code)
    return bool(found and language in found.translations)
