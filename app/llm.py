"""The actor: streams text for one character. `llm(system, messages)` yields pieces of text.
Keys come from the environment (typed by the user, never committed)."""
from __future__ import annotations

import json
import os
from typing import Callable, Iterator


def anthropic_llm(model: str | None = None) -> Callable:
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=4, max_retries=0)
    model = model or os.environ.get("LLM_MODEL", "claude-haiku-5-5")

    def call(system, messages) -> Iterator[str]:
        with client.messages.stream(model=model, max_tokens=120, system=system, messages=messages) as s:
            yield from s.text_stream
    return call


def openai_compat_llm(model: str | None = None) -> Callable:
    """Any OpenAI-compatible chat API (e.g. Groq's free tier): LLM_API_KEY, optional LLM_BASE_URL and LLM_MODEL."""
    import httpx
    base = os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
    key = os.environ["LLM_API_KEY"]
    model = model or os.environ.get("LLM_MODEL", "openai/gpt-oss-120b")
    fallback = os.environ.get("LLM_FALLBACK_MODEL", "openai/gpt-oss-20b")
    client = httpx.Client(timeout=httpx.Timeout(3.5, connect=2.5), headers={"Authorization": "Bearer " + key})

    def call(system, messages) -> Iterator[str]:
        # Free tiers cap requests per model. On an error switch to the second model at once: a live caller must
        # not hear a pause. If that fails too, the game speaks the character's written line.
        models = [model] + ([fallback] if fallback and fallback != model else [])
        for i, m in enumerate(models):
            body = {"model": m, "stream": True, "max_tokens": 400, "temperature": 0.7,
                    "messages": [{"role": "system", "content": system}, *messages]}
            if "gpt-oss" in m:  # reasoning model: keep thinking short so the voice answers fast
                body["reasoning_effort"] = "low"
            with client.stream("POST", base + "/chat/completions", json=body) as r:
                if r.status_code >= 400:
                    r.read()
                    if i < len(models) - 1:
                        continue
                    raise RuntimeError(f"model API {r.status_code}")
                for line in r.iter_lines():
                    if not line.startswith("data:") or line.strip() == "data: [DONE]":
                        continue
                    d = json.loads(line[5:])
                    text = ((d.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if text:
                        yield text
                return
    return call


def written_only() -> Callable:
    """No model at all: every character speaks written lines. The game still works."""
    def call(system, messages) -> Iterator[str]:
        return iter(())
    return call


def default_llm(model: str | None = None) -> Callable:
    if os.environ.get("LLM_API_KEY"):
        return openai_compat_llm(model)
    return anthropic_llm(model) if os.environ.get("ANTHROPIC_API_KEY") else written_only()
