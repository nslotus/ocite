"""Telegram bot. One chat accepts a document or a trip.

Reads telegram/.env on startup. A variable already set in the environment is left as it is.
TELEGRAM_BOT_TOKEN. A paid reply is a Telegram Stars invoice (PRICE_STARS, default 75):
inside Telegram apps digital goods are paid in Stars only (Bot Developer Terms 6.2), so the
bot shows no other payment method. PAY_DEMO=1 is only for a private /paid demo.
PRIVACY_URL, when set, is linked from /privacy.
Create the bot with @BotFather. Run from the telegram folder:

    python -m citebot.bot
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from html import escape
from pathlib import Path

from citebot import usage
from citebot.ask import (
    Invoice,
    Outgoing,
    article_follow,
    card_for,
    followup_keyboard,
    on_english,
    on_equivalent,
    on_explain,
    on_explain_trip,
    on_free_text,
    on_full_text,
    on_question,
    on_search,
    on_trip,
    on_related,
    trip_enabled,
    on_citations,
    on_cites_command,
    on_unlock,
    on_watch,
    question_keyboard,
    repealed_reply,
    start_keyboard,
    topic_by_id,
    TRIP_OFF,
)
from citebot.charges import charge_used, ledger_has, orders_path
from citebot.core import cite_query, match_text, render_result, trip
from citebot.envfile import load_env
from citebot.extract import extract
from citebot.lookup import cite
from citebot.match import is_repealed
from citebot.pack import UnpublishablePack, require_publishable, require_safe_demo, require_strict
from citebot.pack import demo_mode as pack_demo_mode
from citebot.present import article_label, documents_card, link_only_card, short_name
from citebot.watch import mark_alerted, pending_alerts, remove_watch, watch_rows
from citebot.pay import (
    demo_enabled,
    fetch_events,
    match_events,
    stable_units,
    stars_price,
    ton_address,
    ton_nanoton,
    ton_usd_price,
)
API = "https://api.telegram.org/bot{token}/{method}"
FILE_API = "https://api.telegram.org/file/bot{token}/{path}"
DATA = Path(__file__).resolve().parents[1] / "data"
ALLOWED_UPDATES = json.dumps(["message", "callback_query", "pre_checkout_query"])

START = (
    "👋 I find the article of EU, Swiss, UK, US, Australian, Canadian, Liechtenstein, German, Austrian, Dutch or Estonian law that answers your question, "
    "with its date and official source.\n\n"
    "Ask in ordinary words, or pick a topic below.\n\n"
    "{free}"
    "🔎 Previews are free\n"
    "⭐ Full text: {stars} Telegram Stars, only offered when I hold an article that answers\n\n"
    "It names the article. It is not a compliance opinion. /help shows what else I can do."
)

HELP = (
    "What you can send me:\n\n"
    "💬 A question: when must a data breach be reported\n"
    "📌 An article you know: /cite GDPR 17 or /cite FADP 6 "
    "(a typed AMLA citation is the EU regulation; the Swiss act is /cite GwG)\n"
    "🔗 Who cites an EU article: /cites MiCA 60\n"
    "🌍 Some countries only: /in ch who must report a suspicion\n"
    "{trip_line}"
    "📄 A file (.txt, .md, .docx, .pdf): the paid reply names the closest articles. Files are not kept.\n\n"
    "Previews are free. A paid reply costs {stars} Telegram Stars.\n\n"
    "A Swiss article is not presented as the equivalent of an EU article.{trip_note}\n\n"
    "🔔 On an article you have opened, tap Watch to hear when its text on file changes. /watching lists them.\n\n"
    "/paysupport for a payment problem or a refund. /terms for the terms. /privacy for what is stored."
)

FREE_LINE = "🎁 Your first full article is free\n"
FREE_OFFER = "🎁 Your first full article is free. Use it on this one, or keep it for later and pay the invoice."
FREE_USED = "You have already used your free article. The invoice above still works."

CITE_USAGE = "Add the act and the article number, for example:\n/cite GDPR 17\n/cite FADP 6"
CITE_MISS = (
    "I don't have that one on file. Check the act and the number, for example /cite GDPR 17, "
    "or just ask your question in ordinary words."
)
TRIP_USAGE = "Say what you are taking and where, for example:\n/trip cheese from CH to IT by road\n\nOr tap an example:"
UNKNOWN_COMMAND = "I don't know that command. Just ask your question, or see /help."
UNREADABLE = "I can read typed questions and .txt, .md, .docx or .pdf files. Type your question, or see /help."
# Message kinds a person sends that the bot cannot read. Service messages are left unanswered.
_UNREADABLE_KINDS = ("photo", "voice", "audio", "video", "video_note", "sticker", "animation", "location", "contact")

PAYSUPPORT = (
    "Payment support. If you paid and the reply did not arrive, or arrived broken, send /paysupport "
    "followed by what happened and the time you paid, for example:\n"
    "/paysupport I paid at 14:05 and nothing arrived\n\n"
    "A paid reply that was not delivered is refunded in full, in Stars. Refunds are made by the "
    "operator, usually within two working days."
)
SUPPORT_SENT = "Your message is saved for the operator, who usually answers within two working days."
SUPPORT_NOT_SENT = "That message could not be saved. You may have sent several today; try again tomorrow."

TERMS = (
    "Terms of use\n\n"
    "1. What this is. The bot finds and quotes articles of law it holds, with the date on the text and "
    "the source. It is not legal advice, not a compliance opinion and not an official publication.\n"
    "2. Accuracy. Only some laws are held. A text can be out of date or incomplete, and a search can "
    "pick the wrong article. Check the official source before you rely on it.\n"
    "3. Price. Previews are free.{free} A paid reply costs {stars} Telegram Stars, shown before you pay.\n"
    "4. Refunds. A paid reply that does not arrive, or arrives broken, is refunded in full in Stars. "
    "Write /paysupport. Telegram support cannot help with purchases made in this bot.\n"
    "5. Sources. Each reply carries the notice of its source. Keep it if you pass the text on.\n"
    "6. Fair use. Do not copy the library in bulk or disrupt the service.\n"
    "7. Liability. As far as the law allows, the operator is not liable for decisions taken on a reply. "
    "Nothing here limits a right the law gives you that cannot be given up.\n"
    "8. Changes. These terms may change; /terms shows the current ones.\n"
    "9. Operator and contact. This bot is run by VAC Labs. Questions, payment problems and refunds: /paysupport, or hello@vaclabs.ch.\n\n"
    "What is stored: /privacy"
)

PRIVACY = (
    "What this bot stores: your chat id with each reply you asked for (the request, the "
    "reply text and the payment id), so a paid reply is delivered once and can be refunded; "
    "that you used your free article; the articles you watch; and what you send with /paysupport. "
    "Uploaded files are read and not kept.\n\n"
    "A question that finds no article is kept for up to 90 days without your chat id, to decide "
    "what to add. Use of the bot is counted per day, without saying who.\n\n"
    "Who else reads your messages: the text of a question is sent to TypeSafe (Jev) to find "
    "the articles that answer it, and a hash of the question is cached so the same question "
    "is not sent twice.{llm}\n\n"
    "Nothing is sold or shared for any other purpose. VAC Labs is responsible for this data. To have it deleted, write /paysupport or hello@vaclabs.ch."
)


def start_text(chat_id: int | None = None) -> str:
    """The welcome. The free article is promised only to a chat that still has it."""
    free = free_unlocks_on() and (chat_id is None or _has_free_article(chat_id))
    return START.format(stars=stars_price(), free=FREE_LINE if free else "")


def free_unlocks_on() -> bool:
    """One free full article per person. FREE_UNLOCKS=0 turns it off."""
    return os.environ.get("FREE_UNLOCKS", "1").strip() != "0"


def help_text() -> str:
    on = trip_enabled()
    return HELP.format(
        stars=stars_price(),
        trip_line="🧳 A trip: /trip cheese from CH to IT by road\n" if on else "",
        trip_note=" A trip reply gives the travel-register entry; it does not say the trip is allowed." if on else "",
    )


def terms_text() -> str:
    free = " Your first single article is free." if free_unlocks_on() else ""
    text = TERMS.format(stars=stars_price(), free=free)
    url = os.environ.get("TERMS_URL", "").strip()
    return f"{text}\n\nFull terms: {url}" if url else text


def privacy_text() -> str:
    llm = os.environ.get("LLM_PROVIDER", "").strip()
    extra = " If you tap Explain simply, the article text is sent to an AI provider to write the explanation." if llm else ""
    text = PRIVACY.format(llm=extra)
    url = os.environ.get("PRIVACY_URL", "").strip()
    return f"{text}\n\nFull policy: {url}" if url else text


def main(seconds: float | None = None) -> None:
    """Poll Telegram. With `seconds`, stop after that long so cron can start the next run."""
    load_env()
    _publishable_or_exit()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN. Create the bot with @BotFather first.")
    DATA.mkdir(parents=True, exist_ok=True)
    _init_orders()
    try:
        send_alerts(token)
    except Exception as exc:  # noqa: BLE001 - alerts must never stop the bot answering
        print(f"watch alerts failed: {type(exc).__name__}")
    deadline = None if seconds is None else time.monotonic() + seconds
    offset = 0
    while deadline is None or time.monotonic() < deadline:
        wait = 30 if deadline is None else max(0, min(30, int(deadline - time.monotonic())))
        try:
            # Telegram remembers the last allowed_updates list, so name it: a Stars payment
            # needs pre_checkout_query.
            query = {"timeout": wait, "offset": offset, "allowed_updates": ALLOWED_UPDATES}
            updates = _call(token, "getUpdates", query, timeout=wait + 30)
        except OSError:
            time.sleep(3)
            continue
        for update in updates.get("result", []):
            try:
                _handle(token, update)
            except OSError:
                time.sleep(3)
                break
            offset = update["update_id"] + 1
    if offset:
        # Confirm the last batch so the next run does not answer it again.
        try:
            _call(token, "getUpdates", {"timeout": 0, "offset": offset}, timeout=30)
        except OSError:
            pass


def poll_window(seconds: float, lock_path: Path | None = None) -> bool:
    """One cron run. Returns False when another run still holds the lock."""
    lock = lock_path or DATA / "poll.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock, "w")
    try:
        try:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except OSError:
            return False
        main(seconds)
        return True
    finally:
        handle.close()


def _publishable_or_exit() -> None:
    """The bot never answers from a pack marked unpublishable, unless ONFILE_DEMO=1, and never
    runs ONFILE_DEMO=1 with a payment address set."""
    try:
        require_safe_demo()
        require_publishable()
        require_strict()
    except UnpublishablePack as error:
        raise SystemExit(str(error)) from None


def bot_token() -> str:
    load_env()
    require_safe_demo()
    require_publishable()
    require_strict()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN.")
    return token


def handle_update(update: dict) -> None:
    """One update pushed by a Telegram webhook. Same handling as the polling loop."""
    token = bot_token()
    DATA.mkdir(parents=True, exist_ok=True)
    _init_orders()
    _handle(token, update)


def collect_once() -> None:
    """One TON sweep, for orders opened before the bot took Stars only. New orders are paid
    by Stars invoice and never need it."""
    token = bot_token()
    _init_orders()
    _collect(token)


def set_webhook(url: str, secret: str) -> dict:
    return _call(
        bot_token(),
        "setWebhook",
        {
            "url": url,
            "secret_token": secret,
            "allowed_updates": ALLOWED_UPDATES,
        },
    )


def webhook_info() -> dict:
    return _call(bot_token(), "getWebhookInfo", {})


def delete_webhook() -> dict:
    return _call(bot_token(), "deleteWebhook", {})


def _handle(token: str, update: dict) -> None:
    if update.get("callback_query"):
        _on_callback(token, update["callback_query"])
        return
    if update.get("pre_checkout_query"):
        _on_pre_checkout(token, update["pre_checkout_query"])
        return
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not chat_id:
        return
    if message.get("successful_payment"):
        _on_successful_payment(token, chat_id, message)
        return
    text = (message.get("text") or "").strip()
    if _is_command(text, "/paid"):
        _on_paid(token, chat_id, _command_rest(text))
        return
    if _is_command(text, "/start"):
        usage.count("start")
        _send(token, chat_id, start_text(chat_id), start_keyboard())
        return
    if _is_command(text, "/help"):
        _send(token, chat_id, help_text(), start_keyboard())
        return
    if _is_command(text, "/watching"):
        _emit(token, chat_id, on_watching(chat_id))
        return
    if _is_command(text, "/paysupport"):
        _on_support(token, chat_id, _command_rest(text).strip())
        return
    if _is_command(text, "/terms"):
        _send(token, chat_id, terms_text())
        return
    if _is_command(text, "/myid"):
        _send(token, chat_id, f"Your chat id is {chat_id}.")
        return
    # Anyone else gets the unknown-command answer below.
    if _is_command(text, "/stats") and chat_id == usage.owner_id():
        _send(token, chat_id, usage.report()[:4000])
        return
    if _is_command(text, "/privacy"):
        _send(token, chat_id, privacy_text())
        return
    if _is_command(text, "/cite"):
        if not _command_rest(text).strip():
            _send(token, chat_id, CITE_USAGE)
            return
        _quote(token, chat_id, _command_rest(text))
        return
    if _is_command(text, "/cites"):
        _emit(token, chat_id, on_cites_command(_command_rest(text)))
        return
    if _is_command(text, "/trip"):
        if not trip_enabled():
            _send(token, chat_id, TRIP_OFF)
            return
        if not _command_rest(text).strip():
            _send(token, chat_id, TRIP_USAGE, question_keyboard("travel"))
            return
        _typing(token, chat_id)
        _on_trip(token, chat_id, _command_rest(text))
        return
    if _is_command(text, "/in"):
        # /in uk,sg <question>: law search limited to those countries.
        codes, _, question = _command_rest(text).partition(" ")
        if not codes or not question.strip():
            _send(token, chat_id, "Write /in and country codes, then the question: /in ch,tr who must report a suspicion")
            return
        _typing(token, chat_id)
        _emit(token, chat_id, on_search(question.strip(), codes))
        return
    document = message.get("document")
    if document:
        _typing(token, chat_id)
        _on_file(token, chat_id, document)
        return
    if text and not text.startswith("/"):
        _typing(token, chat_id)
        _emit(token, chat_id, on_free_text(text))
        return
    # Never leave a person without an answer. Groups are left alone: a command there may be
    # for another bot.
    if chat.get("type", "private") != "private":
        return
    if text:
        _send(token, chat_id, UNKNOWN_COMMAND)
    elif any(kind in message for kind in _UNREADABLE_KINDS):
        _send(token, chat_id, UNREADABLE)


def _typing(token: str, chat_id: int) -> None:
    """Show "typing…" while a search runs. Cosmetic: a failure never holds up the reply."""
    try:
        _call(token, "sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=10)
    except (OSError, RuntimeError):
        pass


def _is_command(text: str, name: str) -> bool:
    if not text.startswith("/"):
        return False
    token = text.split(maxsplit=1)[0]
    return token.split("@", 1)[0] == name


def _command_rest(text: str) -> str:
    parts = text.split(maxsplit=1)
    return parts[1] if len(parts) > 1 else ""


def _on_support(token: str, chat_id: int, message: str) -> None:
    """/paysupport alone explains; with words it is kept and passed to the operator."""
    if not message:
        _send(token, chat_id, PAYSUPPORT)
        return
    if not usage.save_support(chat_id, message):
        _send(token, chat_id, SUPPORT_NOT_SENT)
        return
    owner = usage.owner_id()
    if owner is not None:
        try:
            _send(token, owner, f"Support message from chat {chat_id}\n"
                                f"Latest order: {_latest_paid_order(chat_id) or 'none'}\n\n{message[:1000]}")
        except (OSError, RuntimeError):
            pass  # kept in the database; /stats shows it
    _send(token, chat_id, SUPPORT_SENT)


def _latest_paid_order(chat_id: int) -> str | None:
    """The order id `python -m citebot refund` takes."""
    con = sqlite3.connect(orders_path())
    try:
        row = con.execute("select id from orders where chat_id = ? and asset = 'XTR' order by created_at desc limit 1",
                          (chat_id,)).fetchone()
    finally:
        con.close()
    return None if row is None else row[0]


def _on_trip(token: str, chat_id: int, rest: str) -> None:
    _emit(token, chat_id, on_trip(rest))


def _quote(token: str, chat_id: int, text: str) -> None:
    item = cite_query(text)
    usage.count("cite")
    if item is None:
        usage.miss("citation", text)
        _send(token, chat_id, CITE_MISS)
        return
    if item.link_only:
        # The text is not held: the free card with the official link, never an invoice.
        _send(token, chat_id, link_only_card(item), html=True)
        return
    if is_repealed(item):
        _emit(token, chat_id, repealed_reply(item))
        return
    preview = "One article is on file. The text is in the paid reply."
    _invoice(token, chat_id, text, preview, card_for(item), article_follow([item]), free_ok=True)


def _on_file(token: str, chat_id: int, document: dict) -> None:
    name = document.get("file_name") or "upload"
    payload = _download(token, document["file_id"])
    try:
        text = extract(name, payload)
    except ValueError as exc:
        _send(token, chat_id, str(exc))
        return
    result = match_text(text)
    if not result.named:
        _send(token, chat_id, "No article in the pack was close enough to name.")
        return
    count = len(result.named)
    preview = f"{count} article{'s' if count != 1 else ''} can be named. The names are in the paid reply."
    _invoice(token, chat_id, name, preview, documents_card(result.named, result.unnamed), article_follow(result.named))


def _invoice(token: str, chat_id: int, request: str, preview: str, body: str, follow: str = "",
             free_ok: bool = False) -> None:
    """`body` is Telegram HTML; it is stored and sent only after payment."""
    order_id = uuid.uuid4().hex[:16]
    usage.count("invoice")
    _save_order(order_id, chat_id, request, body, follow)
    if pack_demo_mode():
        # A demo pack may hold text that is not sold, so it never takes real Stars.
        _send(token, chat_id, "Demo pack: no payment is taken. /paid demo delivers this reply.")
        return
    # A Stars invoice: the only payment a bot may take for a digital good. The payload is the
    # order id, so pre_checkout_query and successful_payment find the order again.
    _call(token, "sendInvoice", {
        "chat_id": chat_id,
        "title": "Full text on file",
        "description": _invoice_description(preview),
        "payload": order_id,
        "currency": "XTR",
        "provider_token": "",
        "prices": json.dumps([{"label": "Paid reply", "amount": stars_price()}]),
    })
    if free_ok and _free_available(chat_id, follow):
        button = {"inline_keyboard": [[{"text": "🎁 Use my free article", "callback_data": f"free:{order_id}"}]]}
        _send(token, chat_id, FREE_OFFER, button)
    if demo_enabled():
        _send(token, chat_id, "Demo mode is on. /paid demo delivers this reply without a payment.")


def _single_article(follow: str) -> bool:
    """The free article is one article: never a trip, never a document reply with several."""
    try:
        payload = json.loads(follow)
        return len(payload.get("articles") or []) == 1 and not payload.get("trip")
    except (json.JSONDecodeError, AttributeError):
        return False


def _free_available(chat_id: int, follow: str) -> bool:
    # Private chats only, where the chat id is the person's id.
    return free_unlocks_on() and _single_article(follow) and _has_free_article(chat_id)


def _has_free_article(chat_id: int) -> bool:
    if chat_id <= 0:
        return False
    con = sqlite3.connect(orders_path())
    try:
        return con.execute("select 1 from free_claims where user_id = ?", (chat_id,)).fetchone() is None
    finally:
        con.close()


def _on_free(token: str, chat_id: int, order_id: str) -> None:
    """Spend a person's one free article on an open order of theirs."""
    con = sqlite3.connect(orders_path())
    try:
        row = con.execute(
            "select follow from orders where id = ? and chat_id = ? and charge_id is null", (order_id, chat_id)
        ).fetchone()
        if row is None or not free_unlocks_on() or chat_id <= 0 or not _single_article(row[0] or ""):
            claimed = None
        else:
            # The primary key lets one claim through, however often the button is tapped.
            claimed = con.execute(
                "insert or ignore into free_claims (user_id, order_id) values (?, ?)", (chat_id, order_id)
            ).rowcount == 1
            con.commit()
    finally:
        con.close()
    if claimed is None:
        _send(token, chat_id, "That offer is no longer open. Ask again.")
        return
    if not claimed:
        _send(token, chat_id, FREE_USED)
        return
    delivered = False
    try:
        delivered = _release(token, order_id, f"free:{order_id}", "FREE")
    finally:
        if not delivered:
            # Nothing arrived, so the free article is still theirs.
            con = sqlite3.connect(orders_path())
            try:
                con.execute("delete from free_claims where user_id = ? and order_id = ?", (chat_id, order_id))
                con.commit()
            finally:
                con.close()


def on_watching(chat_id: int) -> Outgoing:
    rows = watch_rows(chat_id)
    if not rows:
        return Outgoing("You are not watching any article. Open one, then tap Watch.")
    buttons = [
        [{"text": f"Stop: {_watch_name(instrument, article)}", "callback_data": f"unw:{watch_id}"}]
        for watch_id, _jurisdiction, instrument, article in rows[:20]
    ]
    return Outgoing("Articles you are watching. Tap one to stop.", {"inline_keyboard": buttons})


def _watch_name(instrument: str, article: str) -> str:
    item = cite(f"{instrument} {article}")
    return f"{short_name(item)} {article_label(item)}" if item else f"{instrument} {article}"


def send_alerts(token: str) -> int:
    """Message each watcher whose article text on file changed. Returns how many were sent."""
    sent = 0
    for alert in pending_alerts():
        item = alert["item"]
        name = _watch_name(alert["instrument_id"], alert["article"])
        ref = f"{alert['jurisdiction']}:{alert['instrument_id']}:{alert['article']}"
        rows = [[{"text": "Stop watching", "callback_data": f"unw:{alert['id']}"}]]
        if item is None:
            text = f"🔔 {name}, which you watch, is no longer on file."
        else:
            text = f"🔔 The text on file for {name}, which you watch, has changed."
            rows.insert(0, [{"text": "Show full text", "callback_data": f"full:{ref}"}])
        try:
            _send(token, alert["chat_id"], text, {"inline_keyboard": rows})
        except urllib.error.HTTPError as exc:
            if exc.code == 403:  # the person blocked the bot
                remove_watch(alert["chat_id"], alert["id"])
            continue
        except (OSError, RuntimeError):
            continue  # still pending: the next run tries again
        mark_alerted(alert["id"], alert["text_hash"], alert["pack_sig"])
        sent += 1
    return sent


def _invoice_description(preview: str) -> str:
    """Telegram allows 1-255 characters of plain text."""
    flat = " ".join((preview or "The full text is in the paid reply.").split())
    return flat if len(flat) <= 255 else flat[:254].rstrip() + "…"


def _on_pre_checkout(token: str, query: dict) -> None:
    """Approve only an open order in Stars; Telegram takes the Stars after this answer."""
    order_id = query.get("invoice_payload") or ""
    ok = query.get("currency") == "XTR" and order_id in _open_ids()
    payload = {"pre_checkout_query_id": query.get("id"), "ok": "true" if ok else "false"}
    if not ok:
        payload["error_message"] = "This reply is no longer open for payment. Ask again for a new one."
    _call(token, "answerPreCheckoutQuery", payload)


def _on_successful_payment(token: str, chat_id: int, message: dict) -> None:
    paid = message["successful_payment"]
    order_id = paid.get("invoice_payload") or ""
    charge_id = paid.get("telegram_payment_charge_id") or ""
    payer = (message.get("from") or {}).get("id") or chat_id
    if not charge_id:
        return
    if _charge_used(charge_id):
        return
    if _release(token, order_id, charge_id, "XTR", payer=payer, amount=paid.get("total_amount")):
        return
    # Paid, but the order was already settled or is gone: the Stars go back in full.
    refund(token, payer, charge_id)
    _send(token, chat_id, "That reply was already paid for or has expired, so the Stars were refunded.")


def refund(token: str, user_id: int, charge_id: str) -> dict:
    """Return a Stars payment in full (Bot API refundStarPayment)."""
    return _call(token, "refundStarPayment", {"user_id": user_id, "telegram_payment_charge_id": charge_id})


def refund_order(order_id: str) -> str:
    """Operator refund of one order, by its id (python -m citebot refund <order id>)."""
    con = sqlite3.connect(orders_path())
    try:
        row = con.execute("select payer_id, charge_id, asset from orders where id = ?", (order_id,)).fetchone()
    finally:
        con.close()
    if row is None:
        return "No such order."
    payer, charge_id, asset = row
    if asset != "XTR" or not charge_id or not payer:
        return "That order was not paid in Stars, so it cannot be refunded here."
    refund(bot_token(), int(payer), charge_id)
    con = sqlite3.connect(orders_path())
    try:
        con.execute("update orders set refunded_at = current_timestamp where id = ?", (order_id,))
        con.commit()
    finally:
        con.close()
    return f"Refunded {charge_id}."


def _on_paid(token: str, chat_id: int, rest: str) -> None:
    """/paid demo only. Real payments arrive as Stars (successful_payment)."""
    if rest.strip().lower() != "demo":
        _send(token, chat_id, "Pay with the Pay button on the invoice. For a problem with a payment, write /paysupport.")
        return
    if not demo_enabled():
        _send(token, chat_id, "Demo payment is off.")
        return
    order_id = _latest_unpaid(chat_id)
    if order_id is None:
        _send(token, chat_id, "No unpaid reply in this chat.")
        return
    _release(token, order_id, f"demo:{order_id}", "DEMO")


def _collect(token: str) -> None:
    wallet = ton_address()
    if not wallet:
        return
    open_ids = _open_ids()
    if not open_ids:
        return
    try:
        events = fetch_events(wallet)
        ton_usd = ton_usd_price()
        ton_min = ton_nanoton(ton_usd) if ton_usd else 10**30
        hits = match_events(events, open_ids, ton_min, stable_units())
    except (OSError, ValueError):
        return
    for order_id, event_id, asset in hits:
        if not event_id or _charge_used(event_id):
            continue
        _release(token, order_id, event_id, asset)


def _release(token: str, order_id: str, charge_id: str, asset: str,
             payer: int | None = None, amount: int | None = None) -> bool:
    """Deliver a paid order once. False when the order was already paid or does not exist."""
    row = _claim(order_id, charge_id, asset)
    if row is None:
        return False
    if payer is not None:
        # Kept for a refund: refundStarPayment needs the payer and the charge id.
        con = sqlite3.connect(orders_path())
        try:
            con.execute("update orders set payer_id = ?, amount = ? where id = ?", (payer, amount, order_id))
            con.commit()
        finally:
            con.close()
    chat_id, body, follow = row
    chunks = html_chunks(body)
    try:
        # The follow-up buttons sit on the paid reply itself, not on a separate message.
        for index, chunk in enumerate(chunks):
            last = index == len(chunks) - 1
            _send(token, chat_id, chunk, _keyboard(follow) if last else None, html=True)
    except OSError:
        _unclaim(order_id)
        raise
    return True


def html_chunks(text: str, size: int = 4000) -> list[str]:
    """Split at line breaks so no tag or entity is cut. Telegram allows 4096 characters."""
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > size:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:size])
            line = line[size:]
        if current and len(current) + 1 + len(line) > size:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks


def _send(token: str, chat_id: int, text: str, keyboard: dict | None = None, html: bool = False) -> None:
    """Every message goes out as Telegram HTML. Plain text is escaped here."""
    payload: dict = {
        "chat_id": chat_id,
        # Quotes need no escaping in Telegram HTML text; only < > & do.
        "text": text if html else escape(text, quote=False),
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    if keyboard:
        payload["reply_markup"] = json.dumps(keyboard, ensure_ascii=False)
    _call(token, "sendMessage", payload)


def _emit(token: str, chat_id: int, outgoing: Outgoing) -> None:
    if outgoing.invoice is not None:
        invoice = outgoing.invoice
        _invoice(token, chat_id, invoice.request, invoice.preview, invoice.body, invoice.follow, free_ok=True)
        return
    keyboard = outgoing.keyboard
    if outgoing.pending is not None:
        # The answer waits behind a button; no order exists until it is tapped.
        pending_id = _save_pending(chat_id, outgoing.pending)
        label = f"Unlock full answer · {stars_price()} ⭐"
        keyboard = {"inline_keyboard": [[{"text": label, "callback_data": f"buy:{pending_id}"}]]}
    if outgoing.text:
        _send(token, chat_id, outgoing.text, keyboard, html=outgoing.html)
    for extra in outgoing.more:
        _send(token, chat_id, extra, html=outgoing.html)


def _on_callback(token: str, callback: dict) -> None:
    query_id = callback.get("id")
    message = callback.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    if query_id:
        try:
            _call(token, "answerCallbackQuery", {"callback_query_id": query_id})
        except OSError:
            if not chat_id:
                raise
    if not chat_id:
        return
    data = str(callback.get("data") or "")
    if data.startswith("free:"):
        _on_free(token, int(chat_id), data[5:])
        return
    if data.startswith(("ask:", "eq:", "rel:", "exp:")):
        _typing(token, chat_id)
    try:
        outgoing = _dispatch(int(chat_id), data)
    except OSError:
        raise
    except Exception:
        _send(token, chat_id, "That button could not be read.")
        return
    # Menu taps redraw the menu message itself, so browsing topics does not fill the chat.
    # Only menu buttons do this: a paid reply or a preview is never written over.
    if (data == "home" or data.startswith("topic:")) and outgoing.keyboard and message.get("message_id"):
        if _redraw(token, chat_id, message["message_id"], outgoing):
            return
    _emit(token, chat_id, outgoing)


def _redraw(token: str, chat_id: int, message_id: int, outgoing: Outgoing) -> bool:
    try:
        _call(token, "editMessageText", {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": escape(outgoing.text, quote=False),
            "parse_mode": "HTML",
            "reply_markup": json.dumps(outgoing.keyboard, ensure_ascii=False),
        })
    except (OSError, RuntimeError):
        # Too old to edit, or unchanged: the caller sends a new message instead.
        return False
    return True


def _dispatch(chat_id: int, data: str) -> Outgoing:
    if data == "home":
        return Outgoing(start_text(chat_id), start_keyboard())
    if data.startswith("topic:"):
        topic_id = data.split(":", 1)[1]
        topic = topic_by_id(topic_id)
        keyboard = question_keyboard(topic_id)
        if topic is None or keyboard is None:
            return Outgoing("That topic is not in the menu.")
        keyboard["inline_keyboard"].append([{"text": "⬅️ All topics", "callback_data": "home"}])
        return Outgoing(f"{topic['label']}\nPick a question, or type your own. The preview is free.", keyboard)
    if data.startswith("ask:"):
        _kind, topic_id, index = data.split(":", 2)
        return on_question(topic_id, int(index))
    if data.startswith("open:"):
        usage.count("unlock tap")
        _kind, _side, instrument, article = data.split(":", 3)
        return on_unlock(instrument, article)
    if data.startswith("buy:"):
        offer = _load_pending(chat_id, data[4:])
        if offer is None:
            return Outgoing("That offer is no longer open. Ask again.")
        return Outgoing("", invoice=offer)
    if data.startswith("full:"):
        _kind, side, instrument, article = data.split(":", 3)
        if not _paid_for(chat_id, side, instrument, article):
            return Outgoing("Show full text works for an article you have paid for. Unlock it first.")
        item = cite(f"{instrument} {article}")
        if item is None:
            return Outgoing("Not held.")
        return on_full_text(item)
    if data.startswith("en:"):
        _kind, side, instrument, article = data.split(":", 3)
        if not _paid_for(chat_id, side, instrument, article):
            return Outgoing("The English translation is shown for an article you have paid for. Unlock it first.")
        item = cite(f"{instrument} {article}")
        if item is None:
            return Outgoing("Not held.")
        return on_english(item)
    if data.startswith("eq:"):
        _kind, _side, instrument, article = data.split(":", 3)
        return on_equivalent(instrument, article)
    if data.startswith("cit:"):
        _kind, _side, instrument, article = data.split(":", 3)
        return on_citations(instrument, article)
    if data.startswith("rel:"):
        _kind, _side, instrument, article = data.split(":", 3)
        return on_related(instrument, article)
    if data.startswith("exp:"):
        rest = data[4:]
        if rest == "T":
            body = _latest_paid_body(chat_id)
            return on_explain_trip(body) if body else Outgoing("Explain simply works for a reply you have opened.")
        side, instrument, article = rest.split(":", 2)
        # Each explanation costs the operator money: only for an article this chat opened.
        if not _paid_for(chat_id, side, instrument, article):
            return Outgoing("Explain simply works for an article you have opened. Unlock it first.")
        return on_explain(instrument, article)
    if data.startswith("wat:"):
        jurisdiction, instrument, article = data[4:].split(":", 2)
        if not _paid_for(chat_id, jurisdiction, instrument, article):
            return Outgoing("Watch works for an article you have opened. Unlock it first.")
        return on_watch(chat_id, jurisdiction, instrument, article)
    if data.startswith("unw:"):
        stopped = remove_watch(chat_id, int(data[4:]))
        return Outgoing("Stopped watching." if stopped else "That watch is already gone.")
    return Outgoing("That button is not recognised.")


def _keyboard(follow: str) -> dict | None:
    if not follow.strip():
        return None
    try:
        payload = json.loads(follow)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return followup_keyboard(payload)


def _paid_for(chat_id: int, jurisdiction: str, instrument: str, article: str) -> bool:
    """True when this chat has a paid order whose reply named this article."""
    want = {"jurisdiction": jurisdiction, "instrument_id": instrument, "article": article}
    con = sqlite3.connect(orders_path())
    rows = con.execute(
        "select follow from orders where chat_id = ? and charge_id is not null and follow is not null",
        (chat_id,),
    ).fetchall()
    con.close()
    for (follow,) in rows:
        try:
            articles = json.loads(follow).get("articles") or []
        except (json.JSONDecodeError, AttributeError):
            continue
        # Compare the article's identity only; a ref can carry flags such as "en".
        if any(isinstance(ref, dict) and all(ref.get(key) == value for key, value in want.items())
               for ref in articles):
            return True
    return False


def _latest_paid_body(chat_id: int) -> str:
    con = sqlite3.connect(orders_path())
    row = con.execute(
        "select body from orders where chat_id = ? and charge_id is not null order by created_at desc limit 1",
        (chat_id,),
    ).fetchone()
    con.close()
    return "" if row is None else row[0]


def _download(token: str, file_id: str) -> bytes:
    meta = _call(token, "getFile", {"file_id": file_id})
    path = meta["result"]["file_path"]
    with urllib.request.urlopen(FILE_API.format(token=token, path=path), timeout=60) as response:
        return response.read()


def _call(token: str, method: str, payload: dict, timeout: int = 40) -> dict:
    data = urllib.parse.urlencode(payload).encode()
    request = urllib.request.Request(API.format(token=token, method=method), data=data)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode())
    if not body.get("ok"):
        raise RuntimeError(body)
    return body


def _init_orders() -> None:
    con = sqlite3.connect(orders_path())
    con.execute(
        """
        create table if not exists orders (
            id text primary key,
            chat_id integer not null,
            request text not null,
            body text not null,
            charge_id text,
            created_at text default current_timestamp
        )
        """
    )
    cols = {row[1] for row in con.execute("pragma table_info(orders)")}
    if "asset" not in cols:
        con.execute("alter table orders add column asset text")
    if "follow" not in cols:
        con.execute("alter table orders add column follow text")
    for column, kind in (("payer_id", "integer"), ("amount", "integer"), ("refunded_at", "text")):
        if column not in cols:
            con.execute(f"alter table orders add column {column} {kind}")
    # Offers shown with an Unlock button. They become orders only when tapped, so /paid
    # never settles an answer the user did not choose to buy.
    con.execute(
        """
        create table if not exists free_claims (
            user_id integer primary key,
            order_id text not null,
            created_at text default current_timestamp
        )
        """
    )
    con.execute(
        """
        create table if not exists pending (
            id text primary key,
            chat_id integer not null,
            request text not null,
            preview text not null,
            body text not null,
            follow text,
            created_at text default current_timestamp
        )
        """
    )
    con.commit()
    con.close()


def _save_pending(chat_id: int, offer: Invoice) -> str:
    pending_id = uuid.uuid4().hex[:16]
    con = sqlite3.connect(orders_path())
    con.execute(
        "insert into pending (id, chat_id, request, preview, body, follow) values (?,?,?,?,?,?)",
        (pending_id, chat_id, offer.request, offer.preview, offer.body, offer.follow),
    )
    con.commit()
    con.close()
    return pending_id


def _load_pending(chat_id: int, pending_id: str) -> Invoice | None:
    """The offer, only for the chat it was shown in."""
    con = sqlite3.connect(orders_path())
    row = con.execute(
        "select request, preview, body, follow from pending where id = ? and chat_id = ?",
        (pending_id, chat_id),
    ).fetchone()
    con.close()
    if row is None:
        return None
    return Invoice(request=row[0], preview=row[1], body=row[2], follow=row[3] or "")


def _save_order(order_id: str, chat_id: int, request: str, body: str, follow: str = "") -> None:
    con = sqlite3.connect(orders_path())
    con.execute(
        "insert into orders (id, chat_id, request, body, follow) values (?,?,?,?,?)",
        (order_id, chat_id, request, body, follow),
    )
    con.commit()
    con.close()


def _open_ids() -> set[str]:
    con = sqlite3.connect(orders_path())
    rows = con.execute("select id from orders where charge_id is null").fetchall()
    con.close()
    return {row[0] for row in rows}


def _latest_unpaid(chat_id: int) -> str | None:
    con = sqlite3.connect(orders_path())
    row = con.execute(
        "select id from orders where chat_id = ? and charge_id is null order by created_at desc limit 1",
        (chat_id,),
    ).fetchone()
    con.close()
    return None if row is None else row[0]


def _unclaim(order_id: str) -> None:
    con = sqlite3.connect(orders_path())
    con.execute("update orders set charge_id = null, asset = null where id = ?", (order_id,))
    con.commit()
    con.close()


def _charge_used(charge_id: str) -> bool:
    return charge_used(charge_id)


def _claim(order_id: str, charge_id: str, asset: str) -> tuple[int, str, str] | None:
    con = sqlite3.connect(orders_path())
    try:
        con.execute("begin immediate")
        if con.execute("select 1 from orders where charge_id = ?", (charge_id,)).fetchone():
            con.rollback()
            return None
        if ledger_has(charge_id):
            con.rollback()
            return None
        row = con.execute(
            "select chat_id, body, follow from orders where id = ? and charge_id is null",
            (order_id,),
        ).fetchone()
        if row is None:
            con.rollback()
            return None
        con.execute(
            "update orders set charge_id = ?, asset = ? where id = ?",
            (charge_id, asset, order_id),
        )
        con.commit()
        return int(row[0]), row[1], row[2] or ""
    finally:
        con.close()


if __name__ == "__main__":
    main()
