"""Model backends. Any function (system, messages, tools) -> {"content": [anthropic-style blocks]} works.
Keys come from the environment (typed by the user, never committed)."""
from __future__ import annotations

import json
import os
from typing import Callable


def anthropic_llm(model: str | None = None) -> Callable:
    """Real model. Needs ANTHROPIC_API_KEY in the environment (entered by the user, never stored in code)."""
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    model = model or os.environ.get("LLM_MODEL", "claude-haiku-5-5")

    def call(system, messages, tools):
        r = client.messages.create(model=model, max_tokens=300, system=system, messages=messages,
                                   **({"tools": tools} if tools else {}))
        return {"content": [b.model_dump() for b in r.content]}
    return call


def openai_compat_llm(model: str | None = None) -> Callable:
    """Any OpenAI-compatible chat API (e.g. Groq's free tier). Needs LLM_API_KEY and LLM_BASE_URL in the
    environment, entered by the user. Translates to and from the anthropic-style dicts Conversation uses."""
    import httpx
    base = os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
    key = os.environ["LLM_API_KEY"]
    model = model or os.environ.get("LLM_MODEL", "openai/gpt-oss-120b")

    def to_openai(system, messages):
        out = [{"role": "system", "content": system}]
        for m in messages:
            c = m["content"]
            if isinstance(c, str):
                out.append({"role": m["role"], "content": c})
            elif m["role"] == "assistant":
                text = "".join(b.get("text", "") for b in c if b.get("type") == "text")
                calls = [{"id": b["id"], "type": "function",
                          "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}))}}
                         for b in c if b.get("type") == "tool_use"]
                msg = {"role": "assistant", "content": text or None}
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
            else:
                for b in c:
                    if b.get("type") == "tool_result":
                        out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": str(b["content"])})
                    elif b.get("type") == "text":
                        out.append({"role": "user", "content": b["text"]})
        return out

    def call(system, messages, tools):
        body = {"model": model, "max_tokens": 1024, "temperature": 0.2, "messages": to_openai(system, messages)}
        if "gpt-oss" in model:  # reasoning model: keep thinking short so voice replies stay fast
            body["reasoning_effort"] = "low"
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                               "parameters": t.get("input_schema", {"type": "object"})}}
                             for t in tools]
        # Free tiers cap requests per minute per model. On 429, switch to a second model at once
        # (a live caller should not hear a pause); only if both are capped, wait the hinted seconds.
        fallback = os.environ.get("LLM_FALLBACK_MODEL", "openai/gpt-oss-20b")
        tries = [model] + ([fallback] if fallback and fallback != model else []) + [model]
        for i, m in enumerate(tries):
            body["model"] = m
            r = httpx.post(base + "/chat/completions", json=body, timeout=20,
                           headers={"Authorization": "Bearer " + key})
            retry = r.status_code == 429 or (r.status_code == 400 and "tool_use_failed" in r.text)
            if not retry or i == len(tries) - 1:
                break
            if i == len(tries) - 2:
                import re, time
                hint = re.search(r"try again in ([0-9.]+)s", r.text)
                time.sleep(min(float(hint.group(1)) if hint else 3.0, 8.0))
        if r.status_code >= 400:
            raise RuntimeError(f"LLM API {r.status_code} for model {body['model']}: {r.text[:300]}")
        msg = r.json()["choices"][0]["message"]
        content = []
        if msg.get("content"):
            content.append({"type": "text", "text": msg["content"]})
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            content.append({"type": "tool_use", "id": tc["id"], "name": tc["function"]["name"], "input": args})
        return {"content": content or [{"type": "text", "text": ""}]}
    return call


def default_llm(model: str | None = None) -> Callable:
    """Free path first: an OpenAI-compatible key (LLM_API_KEY) if set, otherwise Anthropic."""
    return openai_compat_llm(model) if os.environ.get("LLM_API_KEY") else anthropic_llm(model)
