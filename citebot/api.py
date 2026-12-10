"""HTTP API. Misses are free. A hit is paid with free tier, credit, or x402."""

from __future__ import annotations

import hmac
import logging
import os
import sqlite3
from urllib.parse import urlparse

from citebot.billing import BillingError, Key, create_self_serve_key, credit_events, credit_usdc, log_request
from citebot.core import (
    DISCLAIMER,
    Compare,
    article_dict,
    cite_article,
    compare,
    match_text,
    preview_dict,
    not_held_text,
    price_kind_cite,
    price_kind_compare,
    scoped_search,
    search,
    search_answering,
    trip,
)
from citebot.envfile import load_env
from citebot.extract import extract
from citebot.gate import GateDenied, authenticate, charged_usd, collect, guard, topups_open
from citebot.pack import connect, pack_path, require_publishable, require_safe_demo, require_strict
from citebot.pay import fetch_events, fetch_receipt_from, ton_address, ton_usd_price, usdc_address
from citebot.pricing import quote_micro
from citebot.x402pay import mode, offered, settlement_enabled

try:
    from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse, PlainTextResponse
    from pydantic import BaseModel, Field
except ImportError as exc:  # pragma: no cover
    raise SystemExit("Install the API dependencies: pip install -r requirements.txt") from exc


_log = logging.getLogger("citebot.api")
_MAX_UPLOAD = 2_000_000
_MAINNET_HOSTS = {"mainnet.base.org", "base.org"}


class CiteIn(BaseModel):
    instrument: str = Field(examples=["GDPR"])
    article: str = Field(examples=["17"])


class TripIn(BaseModel):
    text: str = Field(examples=["cheese from CH to IT by road"])


class CompareIn(BaseModel):
    query: str = ""
    eu: str = ""
    ch: str = ""


class KeyIn(BaseModel):
    name: str = Field(default="agent", max_length=60, description="A label for your own records")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


class TopupIn(BaseModel):
    asset: str = Field(description="USDC, TON, or USDT")
    tx_hash: str = ""


def create_app() -> FastAPI:
    # An unpublishable pack (unchecked licence) is never served outside demo mode, and demo
    # mode never runs where real money can be taken.
    require_safe_demo()
    require_publishable()
    require_strict()
    app = FastAPI(
        title="Ocite",
        version="1.0.0",
        description=(
            "Names a held EU, Swiss, UK, US, Australian, Canadian, Liechtenstein, German, Austrian, Dutch or Estonian article. "
            + DISCLAIMER
            + " A miss is free. A hit costs the configured price, taken from the key's free calls. "
            + (f"Paid calls are open: x402, {_chains()}." if _paid_open() else "Paid calls are not open yet.")
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key", "PAYMENT-SIGNATURE", "X-PAYMENT"],
        expose_headers=["PAYMENT-REQUIRED", "PAYMENT-RESPONSE"],
    )

    @app.exception_handler(GateDenied)
    async def _denied(_request: Request, exc: GateDenied) -> JSONResponse:
        payload: dict = {"detail": exc.detail, "disclaimer": DISCLAIMER}
        if exc.payment is not None:
            payload["held"] = True
            payload["charged"] = False
            payload["payment_required"] = exc.payment
        return JSONResponse(status_code=exc.status, content=payload, headers=exc.headers)

    @app.get("/health", tags=["service"])
    def health() -> dict:
        articles = _article_count()
        return {
            "status": "ok" if articles is not None else "degraded",
            "pack": articles is not None,
            "articles": articles or 0,
            "x402_mode": mode(),
            "network": "eip155:8453" if mode() == "mainnet" else "eip155:84532",
            "settlement": settlement_enabled(),
            "disclaimer": DISCLAIMER,
        }

    @app.get("/", tags=["service"])
    def root() -> dict:
        return {
            "service": "Ocite",
            "docs": "/docs",
            "openapi": "/openapi.json",
            "health": "/health",
            "mcp": "/mcp",
            "disclaimer": DISCLAIMER,
        }

    @app.get("/v1/instruments", tags=["service"])
    def held_instruments() -> dict:
        """What is held, so an agent can check before asking. Free, no key."""
        from citebot import jurisdictions as _j

        return {
            "instruments": [
                {
                    "jurisdiction": inst.jurisdiction,
                    "id": inst.native_id,
                    "name": inst.short_name,
                    "title": inst.title_en,
                    "official_url": inst.official_url,
                }
                for inst in _j.instruments()
            ],
            "disclaimer": DISCLAIMER,
        }

    @app.get("/v1/citations", tags=["cite"])
    def citations_get(instrument: str, article: str) -> dict:
        """For an EU article, the national articles that cite it; for a national one, the EU articles it
        cites. Names and headings only, free, no key. A citation is not a finding of equivalence."""
        from citebot import citations, jurisdictions as _j
        from citebot.sources import source_notice

        item = cite_article(instrument, article)
        if item is None or item.link_only:
            return {"held": False, "direction": None, "links": [], "disclaimer": DISCLAIMER}
        return {
            "held": True,
            "direction": "cited_by" if item.jurisdiction == "EU" else "cites",
            "links": [
                {"jurisdiction": hit.jurisdiction, "id": hit.instrument_id, "article": hit.article,
                 "label": _j.article_label(hit.jurisdiction, hit.article, hit.instrument_id), "heading": hit.heading,
                 "url": hit.url, "version_date": hit.text_date,
                 "source_notice": source_notice(hit.jurisdiction, hit.instrument_id)}
                for hit in citations.linked(item)
            ],
            "disclaimer": DISCLAIMER,
        }

    @app.get("/llms.txt", tags=["service"], response_class=PlainTextResponse)
    def llms_txt() -> str:
        return _llms_text()

    @app.post("/v1/keys", tags=["account"])
    def new_key(body: KeyIn) -> dict:
        """Get an API key with a few free calls. See /llms.txt for whether paid calls are open."""
        if mode() == "demo":
            # Demo mode accepts unsigned payments, so no key is issued on a demo server.
            raise GateDenied(503, "Key issuing is closed on a server in demo mode.")
        try:
            key, token = create_self_serve_key(
                body.name, free_calls=_env_int("SELF_SERVE_FREE_CALLS", 0), daily_cap=_env_int("SELF_SERVE_KEYS_PER_DAY", 0)
            )
        except BillingError as exc:
            raise GateDenied(403, exc.reason) from exc
        log_request(key.prefix, "/v1/keys", 201, 0, "key_created")
        return JSONResponse(  # type: ignore[return-value]
            status_code=201,
            content={
                "api_key": token,
                "note": "Shown once. Send it as 'Authorization: Bearer <key>' or 'X-API-Key'. It has a small number of free calls. " + (
                    f"After them, pay per call with x402 ({_chains()}). Do not send funds to any address directly; top-ups are closed."
                    if _paid_open() else "Paid calls and top-ups are not open yet, so do not send funds."
                ),
                "account": _account(key),
                "disclaimer": DISCLAIMER,
            },
        )

    @app.get("/v1/account", tags=["account"])
    def account(authorization: str | None = Header(default=None), x_api_key: str | None = Header(default=None)) -> dict:
        key = _key(authorization, x_api_key)
        fresh = _reload(key)
        return _account(fresh)

    @app.post("/v1/credits/topup", tags=["account"])
    def topup(
        body: TopupIn,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> dict:
        key = _key(authorization, x_api_key)
        if not topups_open():
            log_request(key.prefix, "/v1/credits/topup", 403, 0, "topup_closed")
            raise GateDenied(403, "Top-ups are not open yet. Do not send funds.")
        asset = body.asset.strip().upper()
        try:
            if asset == "USDC":
                balance = _topup_usdc(key, body.tx_hash)
            elif asset in {"TON", "USDT"}:
                balance = _topup_ton(key)
            else:
                raise GateDenied(400, "Asset must be USDC, TON, or USDT.")
        except BillingError as exc:
            log_request(key.prefix, "/v1/credits/topup", 400, 0, "topup_rejected")
            raise GateDenied(400, exc.reason) from exc
        except GateDenied:
            log_request(key.prefix, "/v1/credits/topup", 400, 0, "topup_rejected")
            raise
        log_request(key.prefix, "/v1/credits/topup", 200, 0, "topup")
        fresh = _reload(key)
        return {"balance_usd": charged_usd(balance), "balance_micro": balance, "account": _account(fresh)}

    @app.get("/v1/cite", tags=["cite"])
    def cite_get(
        request: Request,
        instrument: str,
        article: str,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
        payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> dict:
        return _paid(
            "/v1/cite",
            request,
            authorization,
            x_api_key,
            payment_signature or x_payment,
            "Name one held article",
            lambda: cite_article(instrument, article),
            # A miss, a repealed article and a link-only card are free.
            price_kind_cite,
            lambda item: {"held": item is not None, "article": article_dict(item) if item else None},
        )

    @app.post("/v1/cite", tags=["cite"])
    def cite_post(
        body: CiteIn,
        request: Request,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
        payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> dict:
        return _paid(
            "/v1/cite",
            request,
            authorization,
            x_api_key,
            payment_signature or x_payment,
            "Name one held article",
            lambda: cite_article(body.instrument, body.article),
            # A miss, a repealed article and a link-only card are free.
            price_kind_cite,
            lambda item: {"held": item is not None, "article": article_dict(item) if item else None},
        )

    @app.get("/v1/search", tags=["search"])
    def search_get(
        request: Request,
        q: str,
        limit: int = 5,
        jurisdictions: str | None = Query(
            default=None,
            description="Comma-separated codes to search only those, such as ch,tr or uk,sg. A code not held yet is "
            "listed in not_held_yet and costs nothing. Without it, countries named in q are used.",
        ),
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
        payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> dict:
        bounded = max(1, min(limit, 20))
        return _paid(
            "/v1/search",
            request,
            authorization,
            x_api_key,
            payment_signature or x_payment,
            "Search held articles",
            lambda: scoped_search(q, bounded, jurisdictions),
            lambda found: "search" if any(not item.link_only for item in found[0]) else None,
            lambda found: {
                "held": bool(found[0]),
                "articles": [preview_dict(item) for item in found[0]],
                "not_held_yet": [country.code for country in found[1].not_held],
                "note": not_held_text(found[1].not_held) or None,
            },
        )

    @app.post("/v1/match", tags=["match"])
    async def match(
        request: Request,
        file: UploadFile = File(...),
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
        payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> dict:
        payload = await file.read(_MAX_UPLOAD + 1)
        if len(payload) > _MAX_UPLOAD:
            raise HTTPException(status_code=413, detail="The file is larger than 2 MB.")
        try:
            text = extract(file.filename or "upload.txt", payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        def present(result) -> dict:
            return {
                "held": bool(result.named),
                "articles": [article_dict(item) for item in result.named],
                "not_named": result.unnamed,
            }

        return _paid(
            "/v1/match",
            request,
            authorization,
            x_api_key,
            payment_signature or x_payment,
            "Match a document to held articles",
            lambda: match_text(text),
            lambda result: "match" if result.named else None,
            present,
        )

    @app.post("/v1/trip", tags=["trip"])
    def trip_post(
        body: TripIn,
        request: Request,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
        payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> dict:
        def present(reply) -> dict:
            return {
                "held": reply.charge,
                "text": reply.body,
                "preview": reply.preview,
                "disclaimer": DISCLAIMER,
            }

        return _paid(
            "/v1/trip",
            request,
            authorization,
            x_api_key,
            payment_signature or x_payment,
            "Name one travel-register entry",
            lambda: trip(body.text),
            lambda reply: "trip" if reply.charge else None,
            present,
        )

    @app.post("/v1/compare", tags=["compare"])
    def compare_post(
        body: CompareIn,
        request: Request,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
        payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> dict:
        if not body.query and not body.eu and not body.ch:
            raise HTTPException(status_code=400, detail="Provide a query or an eu and ch citation.")

        def present(found: Compare) -> dict:
            return {
                "held": found.eu is not None or found.ch is not None,
                "both": found.both,
                "crosswalk": False,
                "note": found.note,
                "eu": article_dict(found.eu) if found.eu else None,
                "ch": article_dict(found.ch) if found.ch else None,
                "disclaimer": DISCLAIMER,
            }

        return _paid(
            "/v1/compare",
            request,
            authorization,
            x_api_key,
            payment_signature or x_payment,
            "Show an EU article and a Swiss article where both are held",
            lambda: compare(body.query, body.eu, body.ch),
            price_kind_compare,
            present,
        )

    @app.post("/telegram/{secret}", include_in_schema=False)
    async def telegram(
        secret: str,
        request: Request,
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> dict:
        expected = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
        if not _secret_ok(expected, secret, x_telegram_bot_api_secret_token):
            raise HTTPException(status_code=404, detail="Not Found")
        update = await request.json()
        from starlette.concurrency import run_in_threadpool

        from citebot.bot import handle_update

        try:
            await run_in_threadpool(handle_update, update)
        except Exception:  # noqa: BLE001
            # A 5xx makes Telegram resend the update, which could send a reply twice.
            _log.exception("Telegram update failed")
        return {"ok": True}

    @app.post("/mcp", tags=["mcp"])
    async def mcp(
        request: Request,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
        payment_signature: str | None = Header(default=None, alias="PAYMENT-SIGNATURE"),
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> JSONResponse:
        from citebot.mcp_server import handle_message

        message = await request.json()
        token = _token(authorization, x_api_key)
        answered = handle_message(
            message,
            token=token,
            payment_header=payment_signature or x_payment,
            resource_url=str(request.url),
        )
        if answered is None:
            return JSONResponse(status_code=202, content=None)
        return JSONResponse(content=answered)

    return app


def _paid(route, request, authorization, x_api_key, payment_header, description, work, kind_of, present) -> dict:
    try:
        key = _key(authorization, x_api_key)
    except GateDenied as denied:
        outcome = "rate_limited" if denied.status == 429 else "unauthorized"
        log_request("", route, denied.status, 0, outcome)
        raise
    try:
        guard(key, route)
    except GateDenied as denied:
        log_request(key.prefix, route, denied.status, 0, "rate_limited")
        raise
    try:
        result = work()
    except sqlite3.OperationalError as exc:
        log_request(key.prefix, route, 503, 0, "pack_missing")
        raise GateDenied(503, "The citation pack is not available.") from exc
    kind = kind_of(result)
    try:
        collected = collect(key, kind, payment_header, str(request.url), description)
    except GateDenied as denied:
        log_request(key.prefix, route, denied.status, 0, "payment_required" if denied.status == 402 else "rejected")
        raise
    body = present(result)
    body["charged"] = collected.charged_micro > 0
    body["charged_usd"] = charged_usd(collected.charged_micro)
    body["payment"] = collected.outcome
    if collected.settlement is not None:
        body["payment_response"] = collected.settlement
    body["disclaimer"] = DISCLAIMER
    log_request(key.prefix, route, 200, collected.charged_micro, collected.outcome)
    return JSONResponse(status_code=200, content=body, headers=collected.headers)


def _llms_text() -> str:
    prices = {kind: charged_usd(quote_micro(kind)) for kind in ("cite", "match", "compare")}
    return (
        "# Ocite\n"
        "\n"
        "> Names the held EU, Swiss, UK, US, Australian, Canadian, Liechtenstein, German, Austrian, Dutch or Estonian article for a citation or a plain question, with the text, its version date, the official source link and the licence notice. A citation lookup, not legal advice. A miss is free.\n"
        "\n"
        "## Use\n"
        "\n"
        "- Known citation: GET /v1/cite?instrument=GDPR&article=17 (also '26 USC 1202', '31 CFR 800.241', 'FSMA 2000 19').\n"
        "- Only a topic: GET /v1/search?q=... (free preview), then cite the one you want.\n"
        "- Two regimes: POST /v1/compare. Quote both sides with their dates. Do not claim equivalence.\n"
        "- A contract or policy: POST /v1/match.\n"
        "- What is held: GET /v1/instruments (free, no key).\n"
        "- Who cites an EU article: GET /v1/citations?instrument=MiCA&article=60 (free, no key). For a German, Austrian, Liechtenstein or Estonian article it lists the EU articles cited. Say 'cites', never 'implements'.\n"
        "- Always quote the date, source URL and notice returned, and say it is not legal advice.\n"
        "\n"
        "## Get a key\n"
        "\n"
        "- POST /v1/keys returns a key with a small number of free calls (when the operator has opened it). Send the key as 'Authorization: Bearer <key>' or 'X-API-Key'.\n"
        + (
            "- Paid calls are open: when the free calls are used up, a call that costs money answers 402 with an x402 quote. "
            f"Sign it ({_chains()}) and send it as the PAYMENT-SIGNATURE header. Do not send funds to any address directly; top-ups are closed.\n"
            if _paid_open() else
            "- Paid calls are not open yet: when the free calls are used up, calls that cost money are refused. Do not send funds to any address; top-ups are closed.\n"
        )
        +
        "- Free keys also have a small daily allowance for search and document matching.\n"
        "\n"
        f"## Prices (USD per successful call{'' if _paid_open() else ', once paid calls open'})\n\n- cite {prices['cite']}\n- match {prices['match']}\n- compare {prices['compare']}\n- search preview free; misses free\n\n"
        "## Links\n\n- /docs\n- /openapi.json\n- /mcp (MCP over HTTP)\n- /v1/instruments\n\n"
        "## Limits\n\n" + DISCLAIMER + "\n"
    )


def _paid_open() -> bool:
    """What the text served to agents says. The real state only, never the local test override."""
    return mode() == "mainnet" and settlement_enabled()


def _chains() -> str:
    return "USDC on " + " or ".join({"eip155:8453": "Base", "eip155:137": "Polygon"}.get(chain, chain) for chain in offered())


def _key(authorization: str | None, x_api_key: str | None) -> Key:
    return authenticate(_token(authorization, x_api_key))


def _token(authorization: str | None, x_api_key: str | None) -> str:
    if x_api_key:
        return x_api_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def _account(key: Key) -> dict:
    return {
        "name": key.name,
        "key_prefix": key.prefix,
        "balance_usd": charged_usd(key.balance_micro),
        "balance_micro": key.balance_micro,
        "free_remaining": key.free_remaining,
        "prices_usd": {kind: charged_usd(quote_micro(kind)) for kind in ("cite", "search", "match", "trip", "compare")},
        "x402_mode": mode(),
    }


def _reload(key: Key) -> Key:
    from citebot.billing import list_keys

    for item in list_keys():
        if item.id == key.id:
            return item
    return key


def _article_count() -> int | None:
    path = pack_path()
    if not path.is_file():
        return None
    try:
        con = connect(path)
    except sqlite3.OperationalError:
        return None
    try:
        row = con.execute("select count(*) from articles").fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        con.close()
    return int(row[0]) if row else 0


def _topup_usdc(key: Key, tx_hash: str) -> int:
    if not tx_hash:
        raise BillingError("Send the Base transaction hash.")
    address = usdc_address()
    if not address:
        raise BillingError("The USDC address is not set.")
    rpc = _rpc()
    body = fetch_receipt_from(rpc, tx_hash)
    receipt = body.get("result") if isinstance(body, dict) else None
    if not isinstance(receipt, dict):
        raise BillingError("The Base receipt could not be read.")
    return credit_usdc(key, tx_hash, receipt, address)


def _topup_ton(key: Key) -> int:
    if mode() == "demo":
        raise BillingError("Demo mode does not fetch TON events. Use a USDC receipt in testnet mode, or credit the key locally.")
    wallet = ton_address()
    if not wallet:
        raise BillingError("The TON address is not set.")
    events = fetch_events(wallet)
    rate = _ton_rate()
    return credit_events(key, events, rate)


def _ton_rate() -> float | None:
    raw = os.environ.get("TON_USD", "").strip()
    if raw:
        return float(raw)
    if mode() != "mainnet":
        return None
    return ton_usd_price()


def _rpc() -> str:
    current = mode()
    configured = os.environ.get("PAY_BASE_RPC", "").strip()
    if current == "demo":
        raise BillingError(
            "Demo mode does not fetch chain receipts. Set X402_MODE=testnet to read Base Sepolia, or credit the key locally."
        )
    if current == "testnet":
        url = configured or "https://sepolia.base.org"
        if _is_mainnet(url):
            raise BillingError("Testnet mode refuses a mainnet RPC.")
        return url
    return configured or "https://mainnet.base.org"


def _secret_ok(expected: str, path_secret: str, header_secret: str | None) -> bool:
    """The webhook is off until TELEGRAM_WEBHOOK_SECRET is set. Path and header must both match."""
    if len(expected) < 16:
        return False
    return hmac.compare_digest(path_secret, expected) and hmac.compare_digest(header_secret or "", expected)


def _is_mainnet(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return host.lower() in _MAINNET_HOSTS


def main() -> None:
    load_env()
    import uvicorn

    host = os.environ.get("CITE_HTTP_HOST", "127.0.0.1")
    port = int(os.environ.get("CITE_HTTP_PORT", "8080"))
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()
