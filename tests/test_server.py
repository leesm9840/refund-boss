"""Whole call with a scripted model: intro -> desk 1 (one miss, a hint, a win) -> desk 2 skipped -> desk 3 won -> results."""
import json
import os

os.environ["VALIDATE_SIGNATURE"] = "0"
os.environ["PUBLIC_HOST"] = "test.example"

from fastapi.testclient import TestClient  # noqa: E402

import app.server as server  # noqa: E402
from app.game import winning  # noqa: E402


def say(t):
    return {"content": [{"type": "text", "text": t}]}


def claim(**inp):
    return {"content": [{"type": "tool_use", "id": "c", "name": "check_claim", "input": inp}]}


class Model:
    """Answers each desk with the right claim on the second try, whatever case was drawn."""
    def __call__(self, system, messages, tools):
        last = messages[-1]["content"]
        if isinstance(last, list):  # tool result came back
            v = json.loads(last[0]["content"])["verdict"]
            return say("Fine. You win this one." if v == "correct" else "Nice try.")
        play = next(p for g in server.GAMES.values() for p in g["plays"].values() if p.messages and p.messages[-1]["content"] == last)
        f = winning(play.case)
        if "wrong" in last:
            return claim(regime=f.regime, amount=(f.amount or 0) + 1)
        return claim(regime=f.regime.replace("_", " "), amount=f.amount, currency=f.currency, asks_refund=True)


def test_full_game():
    server.LLM_FACTORY = lambda: Model()
    c = TestClient(server.app)
    r = c.post("/voice", data={"From": "+15551230000"})
    assert "Welcome to Refund Boss" in r.text and "ConversationRelay" in r.text and "Desk 1" in r.text
    gid = next(iter(server.GAMES))
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        ws.send_text(json.dumps({"type": "setup"}))
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "wrong claim", "last": True}))
        assert json.loads(ws.receive_text())["token"] == "Nice try."
        ws.send_text(json.dumps({"type": "dtmf", "digit": "0"}))
        assert json.loads(ws.receive_text())["token"].startswith("Hint.")
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "right claim", "last": True}))
        end = json.loads(ws.receive_text())
    assert end["type"] == "end" and json.loads(end["handoffData"])["reason"] == "won"
    r = c.post(f"/next/{gid}", data={"HandoffData": end["handoffData"]})
    assert "Desk cleared" in r.text and "Desk 2" in r.text and "en-US-Journey-D" in r.text
    with c.websocket_connect(f"/ws/{gid}/2") as ws:
        ws.send_text(json.dumps({"type": "dtmf", "digit": "9"}))
        end2 = json.loads(ws.receive_text())
    r = c.post(f"/next/{gid}", data={"HandoffData": end2["handoffData"]})
    assert "Skipped. For the record" in r.text and "Desk 3" in r.text
    with c.websocket_connect(f"/ws/{gid}/3") as ws:
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "right claim", "last": True}))
        end3 = json.loads(ws.receive_text())
    r = c.post(f"/next/{gid}", data={"HandoffData": end3["handoffData"]})
    assert "Game over. You cleared 2 of 3 desks" in r.text and "<Hangup/>" in r.text
    assert server.BOARD and server.BOARD[-1]["desks"] == 2
    page = c.get("/").text
    assert "Passenger" in page and "Refund Boss" in page and "+1555" not in page


def test_unknown_game_is_refused():
    c = TestClient(server.app)
    assert c.post("/next/nope", data={}).status_code == 403
