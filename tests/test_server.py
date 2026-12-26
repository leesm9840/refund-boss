"""Whole calls over HTTP and WebSocket with a scripted actor."""
import json
import os
import time

os.environ.update(VALIDATE_SIGNATURE="0", PUBLIC_HOST="test.example", GAME_NUMBER="+15551230000")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.server as server  # noqa: E402
from app.game import winning  # noqa: E402

SAID = {"EU261": "EU 261", "UK261": "UK 261", "CA_APPR": "the APPR", "US_DOT": "the DOT rule"}
CUR = {"EUR": "euros", "GBP": "pounds", "CAD": "Canadian dollars"}


@pytest.fixture
def c(monkeypatch):
    for box in (server.GAMES, server.BOARD, server.CALLS, server.KNOWN, server.FIRST_WORDS, server.RING_TRIES):
        box.clear()
    monkeypatch.setattr(server, "LLM_FACTORY", lambda: lambda system, messages: iter(["Oh, please. ", "Take the voucher."]))
    monkeypatch.setattr(server, "SPEECH_LEAD", 0.05), monkeypatch.setattr(server, "SPEECH_WORD", 0)
    return TestClient(server.app)


def dial(c, number="+15551112222"):
    r = c.post("/voice", data={"From": number})
    return r, list(server.GAMES)[-1]


def right(gid):
    f = winning(server.GAMES[gid]["plays"][server.GAMES[gid]["level"]].case)
    return f"Under {SAID[f.regime]} I want a refund" if f.kind == "refund" else f"Under {SAID[f.regime]} you owe me {f.amount:g} {CUR[f.currency]}"


def prompt(ws, text):
    ws.send_text(json.dumps({"type": "prompt", "voicePrompt": text, "last": True}))


def reply(ws):
    """The agent's next line, or, once the desk is decided, the end message (with the last line in it)."""
    out = ""
    while True:
        m = json.loads(ws.receive_text())
        if m["type"] == "end":
            return {**m, "said": out.strip()}
        out += m["token"]
        if m["last"] and m.get("interruptible", True):
            return out.strip()


def test_full_game(c):
    r, gid = dial(c)
    assert "Welcome to Refund Boss" in r.text and "Desk 1" in r.text
    assert 'hints="EU 261' in r.text and 'ignoreBackchannel="true"' in r.text
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        ws.send_text(json.dumps({"type": "setup"}))
        prompt(ws, "Under the APPR you owe me 100 dollars")
        assert reply(ws) == "Oh, please. Take the voucher."
        ws.send_text(json.dumps({"type": "dtmf", "digit": "0"}))
        assert reply(ws).startswith("Hint.")
        live = c.get("/state").json()["live"][0]
        assert live["level"] == 1 and live["misses"] == 1 and live["calls"][0]["verdict"] == "wrong rule"
        prompt(ws, right(gid))
        end = reply(ws)
    r = c.post(f"/next/{gid}", data={"HandoffData": end["handoffData"]})
    assert "Desk cleared" in r.text and "Remember this one" in r.text and "Desk 2" in r.text
    with c.websocket_connect(f"/ws/{gid}/2") as ws:
        prompt(ws, "I'll take the points"), reply(ws)
        prompt(ws, "Yes")
        end = reply(ws)
    assert json.loads(end["handoffData"])["reason"] == "settled"
    r = c.post(f"/next/{gid}", data={"HandoffData": end["handoffData"]})
    assert "You took the offer. You were owed" in r.text and "Desk 3" in r.text
    assert "Took my voucher" in server.GAMES[gid]["plays"][3].system
    with c.websocket_connect(f"/ws/{gid}/3") as ws:
        ws.send_text(json.dumps({"type": "dtmf", "digit": "9"}))
        end = reply(ws)
    r = c.post(f"/next/{gid}", data={"HandoffData": end["handoffData"]})
    assert "You cleared 1 of 3 desks" in r.text and "<Hangup/>" in r.text
    s = c.get("/state").json()
    assert s["board"][0]["desks"] == 1 and s["live"] == [] and s["median_ms"] is not None
    assert "5551112222" not in json.dumps(s) and "+1 555 123 0000" in c.get("/").text

    r, gid2 = dial(c)   # the same caller comes back
    assert "Welcome back" in r.text and "you again" in r.text
    assert "beat you then" in server.GAMES[gid2]["plays"][1].system


def test_same_first_case_for_everyone_today(c):
    a, b = dial(c, "+1555000001")[1], dial(c, "+1555000002")[1]
    assert server.GAMES[a]["plays"][1].case == server.GAMES[b]["plays"][1].case


def test_dropped_line_goes_back_to_the_same_desk_once(c):
    _, gid = dial(c)
    assert "Desk 1" in c.post(f"/next/{gid}", data={"CallStatus": "in-progress"}).text
    assert "Desk" not in c.post(f"/next/{gid}", data={"CallStatus": "in-progress"}).text


def test_hang_up_ends_the_game(c):
    _, gid = dial(c)
    assert "Desk" not in c.post(f"/next/{gid}", data={"CallStatus": "completed"}).text
    assert c.get("/state").json()["live"] == []


def test_interruption_keeps_only_what_was_heard(c):
    _, gid = dial(c)
    p = server.GAMES[gid]["plays"][1]
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        prompt(ws, "Hello"), reply(ws)
        ws.send_text(json.dumps({"type": "interrupt", "utteranceUntilInterrupt": "Oh, ple"}))
        prompt(ws, "Stop"), reply(ws)
    assert p.messages[1]["content"] == "Oh, ple ..." and "interrupted you" in p.messages[2]["content"]


def test_quiet_caller_is_nudged_then_moved_on(c, monkeypatch):
    monkeypatch.setattr(server, "QUIET_SECONDS", 0.2)
    _, gid = dial(c)
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        assert reply(ws) == server.DESKS[0].lines["silent"]
        assert "Press zero" in reply(ws)
        assert json.loads(reply(ws)["handoffData"])["reason"] == "silent"


def test_limits(c, monkeypatch):
    for _ in range(server.MAX_CALLS_PER_HOUR):
        dial(c)
    assert "off shift" in c.post("/voice", data={"From": "+15551112222"}).text
    monkeypatch.setattr(server, "MAX_CALLS_PER_DAY", 6)
    assert "off shift" in c.post("/voice", data={"From": "+15559999999"}).text


def test_unknown_game_and_bad_signature_are_refused(c, monkeypatch):
    assert c.post("/next/nope", data={}).status_code == 403
    monkeypatch.setenv("VALIDATE_SIGNATURE", "1")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-token")
    assert c.post("/voice", data={"From": "+1"}).status_code == 403
    from twilio.request_validator import RequestValidator
    sig = RequestValidator("test-token").compute_signature("https://test.example/voice", {"From": "+1"})
    assert c.post("/voice", data={"From": "+1"}, headers={"X-Twilio-Signature": sig}).status_code == 200


def test_ring_needs_the_pin(c, monkeypatch):
    assert c.post("/ring", data={"pin": "1"}).status_code == 403
    monkeypatch.setenv("RING_PIN", "123456"), monkeypatch.setenv("RING_TO", "+15550001111")
    assert "Wrong" in c.post("/ring", data={"pin": "000000"}).text
    for _ in range(5):
        r = c.post("/ring", data={"pin": "000000"})
    assert "Not available" in r.text


def test_the_robot_caller_wins_all_three_desks(c, monkeypatch):
    monkeypatch.setenv("RING_TO", "+15551112222")
    monkeypatch.setattr(server, "ROBOT_WAIT", 0.05)
    _, gid = dial(c)
    g = server.GAMES[gid]
    with c.websocket_connect("/robot") as bot:
        heard = lambda t: bot.send_text(json.dumps({"type": "prompt", "voicePrompt": t, "last": True}))
        heard("Welcome to Refund Boss")                       # the host: the robot stays quiet
        for level in (1, 2, 3):
            with c.websocket_connect(f"/ws/{gid}/{level}") as ws:
                time.sleep(0.1)
                heard("Booking reference, please?")
                while True:
                    prompt(ws, json.loads(bot.receive_text())["token"])
                    out = reply(ws)
                    if isinstance(out, dict):
                        break
                    heard(out)
            assert g["plays"][level].won
            r = c.post(f"/next/{gid}", data={"HandoffData": out["handoffData"]})
    assert "You cleared 3 of 3 desks" in r.text
    film = c.get("/replay").json()
    assert film and film[-1][1]["live"][0]["level"] >= 1 and "+1555" not in str(film)


def test_only_one_robot_at_a_time(c, monkeypatch):
    monkeypatch.setenv("RING_PIN", "482915")
    monkeypatch.setenv("RING_TO", "+15551112222")
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "GAME_NUMBER"):
        monkeypatch.setenv(k, "x")
    made = []
    import twilio.rest
    monkeypatch.setattr(twilio.rest, "Client", lambda *a: type("C", (), {"calls": type("K", (), {"create": staticmethod(lambda **k: made.append(k))})}))
    monkeypatch.setattr(server, "ROBOT", {"until": 0.0, "cid": ""})
    assert c.post("/ring", data={"pin": "482915", "who": "robot"}).status_code == 200
    assert c.post("/ring", data={"pin": "482915", "who": "robot"}).status_code == 409
    assert len(made) == 1


def test_the_robot_lets_the_agent_finish(c, monkeypatch):
    monkeypatch.setenv("RING_TO", "+15551112222")
    monkeypatch.setattr(server, "ROBOT_WAIT", 0.1)
    _, gid = dial(c)
    said = []
    monkeypatch.setattr(server, "robot_line", lambda play, n: said.append(n) or f"line {n}")
    with c.websocket_connect("/robot") as bot, c.websocket_connect(f"/ws/{gid}/1"):
        voice = lambda v: bot.send_text(json.dumps({"type": "info", "name": "clientSpeaking", "value": v}))
        words = lambda s: bot.send_text(json.dumps({"type": "prompt", "voicePrompt": s, "last": True}))
        words("Your flight was cancelled.")     # the host's last words, transcribed late
        time.sleep(0.2)
        for part in ("Well.", "Look."):
            voice("on"), words(part)
            time.sleep(0.2)                     # longer than the wait, but the agent is still talking
        assert said == []
        voice("off")
        assert json.loads(bot.receive_text())["token"] == "line 0"
        voice("on"), voice("off")               # a breath without words is not an answer
        time.sleep(0.2)
    assert said == [0]


def test_a_dropped_line_comes_back_with_the_plainer_ears(c):
    r, gid = dial(c)
    assert 'speechModel="flux"' in r.text
    again = c.post(f"/next/{gid}", data={"CallStatus": "in-progress"}).text
    assert "put you back through" in again and 'speechModel="nova-3-general"' in again and "eotThreshold" not in again


def test_the_referee_rules_before_the_turn_formally_ends(c):
    _, gid = dial(c)
    part = lambda ws, t: ws.send_text(json.dumps({"type": "prompt", "voicePrompt": t, "last": False}))
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        words = right(gid).split()
        for n in range(1, len(words) + 1):      # words still arriving, as interim transcripts
            part(ws, " ".join(words[:n]))
        end = reply(ws)                         # no final transcript was ever sent
        assert end["said"] == "Oh, please. Take the voucher." and json.loads(end["handoffData"])["reason"] == "won"
    assert len(server.GAMES[gid]["plays"][1].log) == 1


def test_a_sentence_that_goes_on_is_not_cut(c, monkeypatch):
    monkeypatch.setattr(server, "EARLY_QUIET", 0.2)
    _, gid = dial(c)
    play = server.GAMES[gid]["plays"][1]
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        for extra in ("", " and", " and I am", " and I am waiting"):
            ws.send_text(json.dumps({"type": "prompt", "voicePrompt": right(gid) + extra, "last": False}))
            time.sleep(0.1)
            assert not play.won
        assert reply(ws)["type"] == "end" and play.won


def test_the_last_line_is_heard_before_the_desk_closes(c, monkeypatch):
    monkeypatch.setattr(server, "SPEECH_LEAD", 5)
    _, gid = dial(c)
    speak = lambda ws, v: ws.send_text(json.dumps({"type": "info", "name": "agentSpeaking", "value": v}))
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        prompt(ws, right(gid))
        while not json.loads(ws.receive_text())["last"]:
            pass
        speak(ws, "on")
        time.sleep(0.5)
        spoke_until = time.time()
        speak(ws, "off")
        assert json.loads(ws.receive_text())["type"] == "end" and 0.3 < time.time() - spoke_until < 1


def test_the_robot_does_not_answer_a_late_transcript(c, monkeypatch):
    monkeypatch.setenv("RING_TO", "+15551112222")
    monkeypatch.setattr(server, "ROBOT_WAIT", 0.1)
    _, gid = dial(c)
    said = []
    monkeypatch.setattr(server, "robot_line", lambda play, n: said.append(n) or f"line {n}")
    with c.websocket_connect("/robot") as bot, c.websocket_connect(f"/ws/{gid}/1"):
        voice = lambda v: bot.send_text(json.dumps({"type": "info", "name": "clientSpeaking", "value": v}))
        words = lambda s: bot.send_text(json.dumps({"type": "prompt", "voicePrompt": s, "last": True}))
        time.sleep(0.15)
        voice("on"), words("Booking reference?"), voice("off")
        assert json.loads(bot.receive_text())["token"] == "line 0"
        words("Please.")
        time.sleep(0.3)
        assert said == [0]
        voice("on"), words("Too low."), voice("off")
        assert json.loads(bot.receive_text())["token"] == "line 1"


def test_what_was_played_also_closes_the_desk(c, monkeypatch):
    monkeypatch.setattr(server, "SPEECH_LEAD", 5)
    _, gid = dial(c)
    with c.websocket_connect(f"/ws/{gid}/1") as ws:
        prompt(ws, right(gid))
        while not json.loads(ws.receive_text())["last"]:
            pass
        start = time.time()
        for piece in ("Oh, please.", "Take the voucher."):
            ws.send_text(json.dumps({"type": "info", "name": "tokensPlayed", "value": piece}))
        assert json.loads(ws.receive_text())["type"] == "end" and time.time() - start < 1


def test_the_robot_ignores_words_spoken_over_its_own(c, monkeypatch):
    monkeypatch.setenv("RING_TO", "+15551112222")
    monkeypatch.setattr(server, "ROBOT_WAIT", 0.1), monkeypatch.setattr(server, "ROBOT_NAG", 0.8)
    _, gid = dial(c)
    said = []
    monkeypatch.setattr(server, "robot_line", lambda play, n: said.append(n) or f"line {n}")
    with c.websocket_connect("/robot") as bot, c.websocket_connect(f"/ws/{gid}/1"):
        event = lambda who, v: bot.send_text(json.dumps({"type": "info", "name": who, "value": v}))
        words = lambda s: bot.send_text(json.dumps({"type": "prompt", "voicePrompt": s, "last": True}))
        time.sleep(0.15)
        event("clientSpeaking", "on"), words("Booking reference?"), event("clientSpeaking", "off")
        assert json.loads(bot.receive_text())["token"] == "line 0"
        event("agentSpeaking", "on")
        event("clientSpeaking", "on"), words("One moment."), event("clientSpeaking", "off")
        time.sleep(0.3)
        assert said == [0]
        event("agentSpeaking", "off")
        time.sleep(0.3)
        assert said == [0]
        assert json.loads(bot.receive_text())["token"] == "line 1"      # nobody answered: it goes on
