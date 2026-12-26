"""The actor: streams text for one character. `llm(system, messages)` yields pieces of text.
Keys come from the environment (typed by the user, never committed)."""
from __future__ import annotations

import json
import os
import re
import time
from functools import lru_cache
from typing import Callable, Iterator


RESTING: dict[tuple, float] = {}        # (service, model): do not ask before this time


def providers() -> list[dict]:
    """The models to try, best first. Free tiers cap requests per model per day, so several models share the work.
    ANTHROPIC_API_KEY puts Claude first (CLAUDE_MODEL, default claude-haiku-5-5). LLM_API_KEY, LLM_BASE_URL and LLM_MODELS
    describe an OpenAI-compatible service (default Groq); LLM2_* an optional further one."""
    groq = "qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b"      # Qwen keeps the characters alive best
    out = []
    if claude := os.environ.get("ANTHROPIC_API_KEY", "").strip():
        out.append({"key": claude, "base": "https://api.anthropic.com/v1",
                    "model": os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5"), "claude": True})
    for p, base, models in (("LLM_", "https://api.groq.com/openai/v1", groq), ("LLM2_", "", "")):
        key, base = os.environ.get(p + "API_KEY", "").strip(), os.environ.get(p + "BASE_URL", base).rstrip("/")
        for m in (os.environ.get(p + "MODELS", models)).split(","):
            if key and base and m.strip():
                out.append({"key": key, "base": base, "model": m.strip()})
    return out


def chain_llm(model: str | None = None, transport=None) -> Callable:
    """Streams from the first model that answers. A model that says "too many requests" rests for as long as it asks,
    so the next turns do not waste time on it: a live caller must not hear a pause. If every model is resting, the game
    speaks the character's written line."""
    import httpx
    chain = [p for p in providers() if model in (None, p["model"])]
    client = httpx.Client(timeout=httpx.Timeout(3.5, connect=2.5), transport=transport,
                          limits=httpx.Limits(keepalive_expiry=120))

    def call(system, messages) -> Iterator[str]:
        why = []
        for p in chain:
            who, name = (p["base"], p["model"]), p["model"].split("/")[-1]
            if RESTING.get(who, 0) > time.time():
                why.append(f"{name} resting")
                continue
            url, headers, body = _request(p, system, messages)
            spoke = False
            try:
                with client.stream("POST", url, json=body, headers=headers) as r:
                    if r.status_code >= 400:
                        r.read()
                        why.append(f"{name} {r.status_code}{_limit(r.text)}")
                        try:
                            pause = float(r.headers.get("retry-after", 30))
                        except ValueError:
                            pause = 30
                        # no credit left or a dead key does not mend itself within a call: stop knocking on that door
                        gone = r.status_code in (401, 402, 403) or "credit balance" in r.text
                        RESTING[who] = time.time() + (min(pause, 3600) if r.status_code == 429 else 3600 if gone else 60)
                        continue
                    for line in r.iter_lines():
                        if not line.startswith("data:") or line.strip() == "data: [DONE]":
                            continue
                        d = json.loads(line[5:])
                        if p.get("claude"):
                            text = (d.get("delta") or {}).get("text")
                        else:
                            text = ((d.get("choices") or [{}])[0].get("delta") or {}).get("content")
                        if text:
                            spoke = True
                            yield text
                if spoke:
                    print("actor:", name, flush=True)
                    return
                why.append(f"{name} said nothing")
            except httpx.HTTPError as e:
                if spoke:       # half a line is out already: do not start another model's line on top of it
                    return
                why.append(f"{name} {type(e).__name__}")
                RESTING[who] = time.time() + 20
        raise RuntimeError("; ".join(why) or "no model")

    def on_free_model() -> bool:
        """Would the next line come from a model with a small daily allowance?"""
        up = [p for p in chain if RESTING.get((p["base"], p["model"]), 0) <= time.time()]
        return not (up and up[0].get("claude"))
    call.on_free_model = on_free_model
    return call


def _request(p: dict, system: str, messages: list) -> tuple[str, dict, dict]:
    """Address, headers and body. Little or no thinking everywhere, so the voice answers fast."""
    body = {"model": p["model"], "stream": True, "max_tokens": 400}
    if p.get("claude"):
        return (p["base"] + "/messages", {"x-api-key": p["key"], "anthropic-version": "2023-06-01"},
                {**body, "system": system, "messages": messages, "thinking": {"type": "disabled"}})
    body |= {"temperature": 0.7, "messages": [{"role": "system", "content": system}, *messages]}
    if "gpt-oss" in p["model"]:
        body["reasoning_effort"] = "low"
    elif "qwen3" in p["model"]:
        body["reasoning_effort"] = "none"
    return p["base"] + "/chat/completions", {"Authorization": "Bearer " + p["key"]}, body


def _limit(text: str) -> str:
    """Which limit was hit, e.g. " (requests per day)". Never the rest of the message: it can name the account."""
    m = re.search(r"\b(requests|tokens) per (minute|day|hour)\b", text)
    return f" ({m[0]})" if m else ""


def written_only() -> Callable:
    """No model at all: every character speaks written lines. The game still works."""
    def call(system, messages) -> Iterator[str]:
        return iter(())
    return call


@lru_cache
def default_llm(model: str | None = None) -> Callable:
    return chain_llm(model) if providers() else written_only()
