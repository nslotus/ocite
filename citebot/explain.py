"""Plain-language explanation. Off unless an LLM provider is configured."""

from __future__ import annotations

import json
import os
import urllib.request

from citebot.lookup import DISCLAIMER

_SYSTEM = (
    "Explain this article in plain language in under 120 words. "
    "Name the article. Do not say that anyone complies, is allowed, or is in breach. "
    "Do not give a compliance opinion."
)


def llm_configured() -> bool:
    provider = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if provider in {"", "none", "off"}:
        return False
    if provider == "openai":
        return bool(_key())
    return False


def explain_text(title: str, article: str, text: str) -> str:
    if not llm_configured():
        raise RuntimeError("LLM is not configured.")
    model = os.environ.get("LLM_MODEL", "").strip() or "gpt-4o-mini"
    url = os.environ.get("LLM_URL", "").strip() or "https://api.openai.com/v1/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": f"{title}\nArticle {article}\n\n{text[:6000]}"},
        ],
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"content-type": "application/json", "authorization": f"Bearer {_key()}"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.loads(response.read().decode())
    reply = str(body["choices"][0]["message"]["content"]).strip()
    return reply + "\n\n" + DISCLAIMER


def _key() -> str:
    return os.environ.get("LLM_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
