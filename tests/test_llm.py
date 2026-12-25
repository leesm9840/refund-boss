import json

import httpx
import pytest

from app import llm


def sse(*words):
    return "".join("data: " + json.dumps({"choices": [{"delta": {"content": w}}]}) + "\n\n" for w in words) + "data: [DONE]\n\n"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k1")
    monkeypatch.setenv("LLM_MODELS", "a,b")
    llm.RESTING.clear()
    yield monkeypatch
    llm.RESTING.clear()


def run(answers, asked):
    def handler(request):
        m = json.loads(request.content)["model"]
        asked.append((request.url.host, m, request.headers["authorization"]))
        return answers(m)
    return llm.openai_compat_llm(transport=httpx.MockTransport(handler))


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
