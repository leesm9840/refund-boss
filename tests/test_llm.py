import json

import httpx
import pytest

from app import llm


def sse(*words):
    return "".join("data: " + json.dumps({"choices": [{"delta": {"content": w}}]}) + "\n\n" for w in words) + "data: [DONE]\n\n"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("LLM_API_KEY", "k1")
    monkeypatch.setenv("LLM_MODELS", "a,b")
    llm.RESTING.clear()
    yield monkeypatch
    llm.RESTING.clear()


def run(answers, asked):
    def handler(request):
        m = json.loads(request.content)["model"]
        asked.append((request.url.host, m, request.headers.get("authorization") or request.headers["x-api-key"]))
        return answers(m)
    return llm.chain_llm(transport=httpx.MockTransport(handler))


def test_a_model_at_its_limit_rests_and_the_next_one_speaks(env, capsys):
    asked = []
    busy = httpx.Response(429, headers={"retry-after": "60"}, text="Limit reached in organization org_x on requests per day (RPD)")
    call = run(lambda m: busy if m == "a" else httpx.Response(200, text=sse("Oh, ", "you.")), asked)
    assert "".join(call("s", [])) == "Oh, you."
    assert "".join(call("s", [])) == "Oh, you."
    assert [m for _, m, _ in asked] == ["a", "b", "b"]          # the second turn wastes no time on a


def test_when_all_rest_it_says_why_without_naming_the_account(env):
    call = run(lambda m: httpx.Response(429, text="organization org_x: tokens per day"), [])
    with pytest.raises(RuntimeError) as e:
        list(call("s", []))
    assert "tokens per day" in str(e.value) and "org_x" not in str(e.value)
    with pytest.raises(RuntimeError, match="resting"):
        list(call("s", []))


def test_a_second_service_takes_over_with_its_own_key(env):
    env.setenv("LLM2_API_KEY", "k2")
    env.setenv("LLM2_BASE_URL", "https://second.example/v1")
    env.setenv("LLM2_MODELS", "c")
    asked = []
    call = run(lambda m: httpx.Response(200, text=sse("Hi.")) if m == "c" else httpx.Response(500), asked)
    assert "".join(call("s", [])) == "Hi."
    assert asked[-1] == ("second.example", "c", "Bearer k2")
    assert asked[0][2] == "Bearer k1"


def test_claude_goes_first_and_the_free_models_take_over_when_its_credit_ends(env):
    env.setenv("ANTHROPIC_API_KEY", "kc")
    said = "".join("event: x\ndata: " + json.dumps(d) + "\n\n" for d in (
        {"type": "message_start"}, {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Oh. "}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "You."}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}, {"type": "message_stop"}))
    asked = []
    assert "".join(run(lambda m: httpx.Response(200, text=said), asked)("s", [{"role": "user", "content": "hi"}])) == "Oh. You."
    assert asked == [("api.anthropic.com", "claude-haiku-5-5", "kc")]
    broke = run(lambda m: httpx.Response(400, text="credit balance is too low") if "claude" in m else httpx.Response(200, text=sse("Hm.")), asked)
    assert "".join(broke("s", [])) == "Hm." and asked[-1][1] == "a"


def test_a_name_without_a_value_is_not_a_service(env):
    env.setenv("ANTHROPIC_API_KEY", " ")
    assert [p["model"] for p in llm.providers()] == ["a", "b"]


def test_a_service_without_credit_is_left_alone_for_the_rest_of_the_call(env):
    import time
    call = run(lambda m: httpx.Response(400, text="Your credit balance is too low") if m == "a" else httpx.Response(200, text=sse("Hm.")), [])
    assert "".join(call("s", [])) == "Hm."
    assert llm.RESTING[("https://api.groq.com/openai/v1", "a")] > time.time() + 1800
