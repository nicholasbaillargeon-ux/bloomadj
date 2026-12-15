"""A small client for any OpenAI-compatible chat endpoint. Configured by BA_LLM_*; absent, callers say so."""
from __future__ import annotations

import httpx

from .cache import FeedError
from .config import settings

SETUP = "ASK needs a language model. Set BA_LLM_BASE_URL, BA_LLM_API_KEY and BA_LLM_MODELS in .env on the server, then restart bloomadj."


def ready() -> bool:
    return bool(settings.llm_base and settings.llm_key and settings.llm_models)


def chat(messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 6000) -> dict:
    """First configured model that answers. Returns the assistant message plus the model's name."""
    if not ready():
        raise FeedError(SETUP)
    why = []
    for model in settings.llm_models:
        body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.1}
        if tools:
            body |= {"tools": tools, "tool_choice": "auto"}
        try:
            r = httpx.post(settings.llm_base + "/chat/completions", headers={"Authorization": f"Bearer {settings.llm_key}"}, json=body, timeout=90)
            r.raise_for_status()
            m = r.json()["choices"][0]["message"]
            if not (m.get("content") or m.get("tool_calls")):
                raise ValueError("empty reply")       # a reasoning model that spent its budget thinking
            return {**m, "model": model}
        except Exception as ex:
            code = getattr(getattr(ex, "response", None), "status_code", "")
            why.append(f"{model}: {type(ex).__name__} {code}".strip())
    raise FeedError("no language model answered (" + "; ".join(why) + ")")
