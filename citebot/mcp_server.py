"""MCP server for Ocite. Stdio, or one JSON-RPC request at POST /mcp.

Tools call the same core and the same key, credit, or x402 gate as the HTTP API.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys

from citebot.billing import log_request
from citebot.core import (
    DISCLAIMER,
    article_dict,
    cite_article,
    compare,
    match_text,
    not_held_text,
    preview_dict,
    price_kind_cite,
    price_kind_compare,
    scoped_search,
    search_answering,
)
from citebot.envfile import load_env
from citebot.extract import extract
from citebot.gate import GateDenied, authenticate, collect, guard

PROTOCOL = "2025-06-18"
_SUPPORTED = {PROTOCOL, "2024-11-05"}

_PAYMENT = {
    "type": "string",
    "description": "Base64 x402 PAYMENT-SIGNATURE. Omit while the key has free calls or credit.",
}

TOOLS = [
    {
        "name": "cite",
        "description": "Name one held EU, Swiss, UK, US, Australian, Canadian, Liechtenstein, German, Austrian, Dutch or Estonian article. A miss is free. Not a compliance opinion.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "instrument": {"type": "string", "description": "Alias or id, such as GDPR or FADP or SR 235.1."},
                "article": {"type": "string", "description": "Article number, such as 17 or 126z."},
                "payment_signature": _PAYMENT,
            },
            "required": ["instrument", "article"],
        },
    },
    {
        "name": "search",
        "description": "Search held articles. A preview is free. The full text is a separate cite. An empty result is free.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                "jurisdictions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Search only these, such as [\"ch\", \"tr\"] or [\"uk\"]. A code not held yet is listed "
                    "in not_held_yet and costs nothing. Without it, countries named in the query are used.",
                },
                "payment_signature": _PAYMENT,
            },
            "required": ["query"],
        },
    },
    {
        "name": "match_document",
        "description": "Name the closest held articles in a document. Pass text, or a base64 txt, docx, or pdf.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "filename": {"type": "string"},
                "content_base64": {"type": "string"},
                "payment_signature": _PAYMENT,
            },
        },
    },
    {
        "name": "compare",
        "description": (
            "Show an EU article and a Swiss article when both are held. "
            "They are not equivalents. No crosswalk is applied."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "eu": {"type": "string", "description": "Citation such as GDPR 17."},
                "ch": {"type": "string", "description": "Citation such as FADP 6."},
                "payment_signature": _PAYMENT,
            },
        },
    },
]


def handle_message(
    message: dict,
    *,
    token: str | None,
    payment_header: str | None = None,
    resource_url: str = "mcp://on-file",
) -> dict | None:
    if not isinstance(message, dict):
        return _error(None, -32700, "Parse error")
    method = message.get("method")
    msg_id = message.get("id")
    if msg_id is None and isinstance(method, str) and method.startswith("notifications/"):
        return None
    if method == "initialize":
        params = message.get("params") or {}
        requested = str(params.get("protocolVersion") or PROTOCOL)
        version = requested if requested in _SUPPORTED else PROTOCOL
        return _result(
            msg_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "Ocite", "version": "1.0.0"},
                "instructions": DISCLAIMER,
            },
        )
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": TOOLS})
    if method in {"resources/list", "prompts/list"}:
        key = "resources" if method.startswith("resources") else "prompts"
        return _result(msg_id, {key: []})
    if method == "tools/call":
        return _call(msg_id, message.get("params") or {}, token, payment_header, resource_url)
    return _error(msg_id, -32601, "Method not found")


def _call(msg_id, params: dict, token: str | None, payment_header: str | None, resource_url: str) -> dict:
    name = str(params.get("name") or "")
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        return _error(msg_id, -32602, "Tool arguments must be an object.")
    try:
        key = authenticate(token)
    except GateDenied as denied:
        log_request("", "mcp", denied.status, 0, "unauthorized" if denied.status == 401 else "rate_limited")
        return _error(msg_id, -32001 if denied.status == 401 else -32029, denied.detail)
    try:
        guard(key, "mcp/" + name)
    except GateDenied as denied:
        log_request(key.prefix, "mcp/" + name, denied.status, 0, "rate_limited")
        return _error(msg_id, -32029, denied.detail)
    signature = str(arguments.get("payment_signature") or payment_header or "")
    try:
        if name == "cite":
            result = cite_article(str(arguments.get("instrument") or ""), str(arguments.get("article") or ""))
            # A miss, a repealed article and a link-only card are free.
            kind = price_kind_cite(result)
            public = {"held": result is not None, "article": article_dict(result) if result else None}
            description = "Name one held article"
        elif name == "search":
            found, scope = scoped_search(str(arguments.get("query") or ""), int(arguments.get("limit") or 5),
                                         arguments.get("jurisdictions") or None)
            kind = "search" if any(not item.link_only for item in found) else None
            public = {"held": bool(found), "articles": [preview_dict(item) for item in found],
                      "not_held_yet": [country.code for country in scope.not_held],
                      "note": not_held_text(scope.not_held) or None}
            description = "Search held articles"
        elif name == "match_document":
            text = _document_text(arguments)
            matched = match_text(text)
            kind = "match" if matched.named else None
            public = {
                "held": bool(matched.named),
                "articles": [article_dict(item) for item in matched.named],
                "not_named": matched.unnamed,
            }
            description = "Match a document to held articles"
        elif name == "compare":
            found = compare(
                str(arguments.get("query") or ""),
                str(arguments.get("eu") or ""),
                str(arguments.get("ch") or ""),
            )
            kind = price_kind_compare(found)
            public = {
                "held": found.eu is not None or found.ch is not None,
                "both": found.both,
                "crosswalk": False,
                "note": found.note,
                "eu": article_dict(found.eu) if found.eu else None,
                "ch": article_dict(found.ch) if found.ch else None,
            }
            description = "Show an EU article and a Swiss article where both are held"
        else:
            return _error(msg_id, -32602, "Unknown tool.")
    except sqlite3.OperationalError:
        return _error(msg_id, -32003, "The citation pack is not available.")
    except ValueError as exc:
        return _error(msg_id, -32602, str(exc))
    try:
        collected = collect(key, kind, signature, resource_url, description)
    except GateDenied as denied:
        log_request(key.prefix, "mcp/" + name, denied.status, 0, "payment_required" if denied.status == 402 else "rejected")
        if denied.payment is None:
            return _error(msg_id, -32002, denied.detail)
        return _result(
            msg_id,
            {
                "content": [{"type": "text", "text": denied.detail}],
                "isError": True,
                "structuredContent": {
                    "held": True,
                    "charged": False,
                    "payment_required": denied.payment,
                    "disclaimer": DISCLAIMER,
                },
            },
        )
    public["charged"] = collected.charged_micro > 0
    public["charged_usd"] = f"{collected.charged_micro / 1_000_000:.2f}"
    public["payment"] = collected.outcome
    public["disclaimer"] = DISCLAIMER
    if collected.settlement is not None:
        public["payment_response"] = collected.settlement
    log_request(key.prefix, "mcp/" + name, 200, collected.charged_micro, collected.outcome)
    text = json.dumps(public, ensure_ascii=False)
    return _result(
        msg_id,
        {
            "content": [{"type": "text", "text": text}],
            "structuredContent": public,
            "isError": False,
        },
    )


def _document_text(arguments: dict) -> str:
    encoded = arguments.get("content_base64")
    if encoded:
        import base64

        try:
            payload = base64.b64decode(str(encoded))
        except ValueError as exc:
            raise ValueError("content_base64 is not valid base64.") from exc
        return extract(str(arguments.get("filename") or "upload.txt"), payload)
    return str(arguments.get("text") or "")


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def forward(message: dict, url: str, token: str, post=None) -> dict | None:
    """Send one JSON-RPC message to a hosted Ocite /mcp and return its answer (None for a notification)."""
    if post is None:
        import httpx

        post = httpx.post
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        reply = post(url, json=message, headers=headers, timeout=60)
    except Exception as exc:  # noqa: BLE001
        return _error(message.get("id"), -32000, f"Could not reach {url}: {type(exc).__name__}")
    if reply.status_code == 202 or not reply.content or message.get("id") is None:
        return None
    try:
        return reply.json()
    except ValueError:
        return _error(message.get("id"), -32000, f"The server answered HTTP {reply.status_code} that is not JSON.")


def _serve_remote(url: str, token: str) -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps(_error(None, -32700, "Parse error")) + "\n")
            sys.stdout.flush()
            continue
        answered = forward(message, url, token) if isinstance(message, dict) else _error(None, -32700, "Parse error")
        if answered is None:
            continue
        sys.stdout.write(json.dumps(answered, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def main() -> None:
    load_env()
    remote = os.environ.get("CITE_REMOTE_URL", "").strip()
    if remote:
        # Hosted mode: no local pack. The hosted server checks the key, the balance and the pack.
        _serve_remote(remote, os.environ.get("CITE_API_KEY", ""))
        return
    from citebot.pack import UnpublishablePack, require_publishable, require_safe_demo, require_strict

    try:
        require_safe_demo()
        require_publishable()
        require_strict()
    except UnpublishablePack as error:
        raise SystemExit(str(error)) from None
    token = os.environ.get("CITE_API_KEY", "")
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps(_error(None, -32700, "Parse error")) + "\n")
            sys.stdout.flush()
            continue
        answered = handle_message(message, token=token, resource_url="mcp://on-file")
        if answered is None:
            continue
        sys.stdout.write(json.dumps(answered, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
