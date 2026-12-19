"""Phone server for Refund Boss (Twilio ConversationRelay).

  POST /voice                 caller dials the game number: intro, then desk 1
  POST /desk/{gid}/{level}    TwiML for one desk (ConversationRelay, the desk's own voice)
  POST /next/{gid}            <Connect action>: the desk ended (won / skipped / hung up) -> next desk or results
  WS   /ws/{gid}/{level}      ConversationRelay messages (setup, prompt, dtmf, interrupt)
  GET  /                      scoreboard (web), GET /healthz

Keypad during a desk: 0 = hint (costs points), 9 = skip this desk.
Environment (set by the user, never committed): LLM_API_KEY or ANTHROPIC_API_KEY, TWILIO_AUTH_TOKEN,
PUBLIC_HOST, VALIDATE_SIGNATURE (default 1), MAX_CALLS_PER_HOUR.
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import random
import time
import uuid
from xml.sax.saxutils import escape, quoteattr

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response

from app.game import DESKS, new_play, story, winning
from app.llm import default_llm

app = FastAPI()
HOST = os.environ.get("PUBLIC_HOST", "localhost:8000")
HOST_VOICE = "Google.en-US-Journey-O"
LLM_FACTORY = default_llm
GAMES: dict[str, dict] = {}            # gid -> {"from", "plays": {level: Play}, "scores": {level: int}}
BOARD: list[dict] = []                 # finished games: {"name", "score", "desks", "at"}
CALLS: dict[str, list[float]] = {}
MAX_CALLS_PER_HOUR = int(os.environ.get("MAX_CALLS_PER_HOUR", "6"))
SEATS = [f"{r}{c}" for r in range(1, 40) for c in "ABCDEF"]

INTRO = ("Welcome to Refund Boss. Three airline agents stand between you and your money. "
         "Each one owes you something, but only pays if you name the right passenger rule and the right amount. "
         "Press zero for a hint, it costs points. Press nine to skip a desk. Here is your first case.")


def _xml(body: str) -> Response:
    return Response(content=f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>', media_type="text/xml")


def _say(text: str, voice: str = HOST_VOICE) -> str:
    return f"<Say voice={quoteattr(voice)}>{escape(text)}</Say>"


async def _valid(request: Request) -> bool:
    if os.environ.get("VALIDATE_SIGNATURE", "1") == "0":
        return True
    from twilio.request_validator import RequestValidator
    form = dict(await request.form())
    url = f"https://{HOST}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    return RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(url, form, request.headers.get("X-Twilio-Signature", ""))


def _valid_ws(ws: WebSocket) -> bool:
    if os.environ.get("VALIDATE_SIGNATURE", "1") == "0":
        return True
    from twilio.request_validator import RequestValidator
    url = f"wss://{HOST}{ws.url.path}" + (f"?{ws.url.query}" if ws.url.query else "")
    return RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(url, {}, ws.headers.get("x-twilio-signature", ""))


def _rate_ok(number: str) -> bool:
    now = time.time()
    recent = [t for t in CALLS.get(number, []) if now - t < 3600]
    CALLS[number] = recent + [now]
    return len(recent) < MAX_CALLS_PER_HOUR


def desk_twiml(gid: str, level: int) -> str:
    d = DESKS[level - 1]
    play = GAMES[gid]["plays"].get(level) or new_play(level, LLM_FACTORY())
    GAMES[gid]["plays"][level] = play
    url = f"wss://{HOST}/ws/{gid}/{level}"
    return (_say(f"Desk {level}. {d.airline}. {story(play.case)}")
            + f"<Connect action={quoteattr(f'https://{HOST}/next/{gid}')}>"
              f"<ConversationRelay url={quoteattr(url)} welcomeGreeting={quoteattr(d.greeting)} ttsProvider=\"Google\" "
              f"voice=\"{d.voice}\" interruptible=\"true\" dtmfDetection=\"true\" /></Connect>")


@app.get("/healthz")
async def healthz():
    return {"ok": True, "games": len(GAMES)}


@app.post("/voice")
async def voice(request: Request):
    if not await _valid(request):
        return Response(status_code=403)
    form = await request.form()
    caller = str(form.get("From", ""))
    if caller and not _rate_ok(caller):
        return _xml(_say("Refund Boss is resting. Please try again in an hour.") + "<Hangup/>")
    gid = uuid.uuid4().hex[:10]
    GAMES[gid] = {"from": caller, "plays": {}, "scores": {}, "seat": random.choice(SEATS), "level": 1}
    return _xml(_say(INTRO) + desk_twiml(gid, 1))


@app.post("/desk/{gid}/{level}")
async def desk(gid: str, level: int, request: Request):
    if not await _valid(request) or gid not in GAMES or not 1 <= level <= len(DESKS):
        return Response(status_code=403)
    return _xml(desk_twiml(gid, level))


@app.post("/next/{gid}")
async def next_desk(gid: str, request: Request):
    """The desk's ConversationRelay session ended. Score it, then go on or finish."""
    if not await _valid(request) or gid not in GAMES:
        return Response(status_code=403)
    form = await request.form()
    data = json.loads(form.get("HandoffData") or "{}")
    g = GAMES[gid]
    level = int(data.get("level", g["level"]))
    play = g["plays"].get(level)
    if not data:  # caller hung up or the session failed: nothing more to play
        return _xml("<Hangup/>")
    out = ""
    if data.get("reason") == "won" and play:
        g["scores"][level] = play.score()
        out += _say(data.get("say", "Fine. You win."), "Google." + play.desk.voice)
        out += _say(f"Desk cleared. {g['scores'][level]} points.")
    else:
        g["scores"][level] = 0
        f = winning(play.case) if play else None
        if f:
            what = "a full refund" if f.kind == "refund" else f"{f.amount:g} {dict(EUR='euros', GBP='pounds', CAD='Canadian dollars').get(f.currency, f.currency)}"
            out += _say(f"Skipped. For the record, that passenger was owed {what}.")
    if level < len(DESKS):
        g["level"] = level + 1
        return _xml(out + desk_twiml(gid, level + 1))
    total = sum(g["scores"].values())
    cleared = sum(1 for v in g["scores"].values() if v)
    BOARD.append({"name": f"Passenger {g['seat']}", "score": total, "desks": cleared, "at": time.time()})
    rank = 1 + sum(1 for b in BOARD if b["score"] > total)
    out += _say(f"Game over. You cleared {cleared} of {len(DESKS)} desks for {total} points. "
                f"You are Passenger {g['seat']}, number {rank} on today's board. "
                "Remember: airlines owe you more than a voucher. Thanks for playing Refund Boss.")
    return _xml(out + "<Hangup/>")


@app.websocket("/ws/{gid}/{level}")
async def ws(websocket: WebSocket, gid: str, level: int):
    if gid not in GAMES or level not in GAMES[gid]["plays"] or not _valid_ws(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    play = GAMES[gid]["plays"][level]
    queue: asyncio.Queue[str] = asyncio.Queue()

    async def send(obj: dict):
        await websocket.send_text(json.dumps(obj))

    async def end(reason: str, say: str = ""):
        await send({"type": "end", "handoffData": json.dumps({"reason": reason, "level": level, "say": say})})

    async def respond(text: str):
        reply = await asyncio.to_thread(play.turn, text)
        if play.won:  # the concession is spoken by <Say> after the session ends, so it is never cut off
            await end("won", reply)
        elif reply:
            await send({"type": "text", "token": reply, "last": True})

    async def worker():
        while True:
            text = await queue.get()
            try:
                await respond(text)
            except Exception as e:  # keep the call alive
                print("turn failed:", repr(e))
                await send({"type": "text", "token": "Sorry, my screen froze. Say that again?", "last": True})

    runner = asyncio.create_task(worker())
    try:
        while True:
            msg = json.loads(await websocket.receive_text())
            kind = msg.get("type")
            if kind == "prompt" and msg.get("last", True):
                await queue.put(msg["voicePrompt"])
            elif kind == "dtmf":
                digit = str(msg.get("digit", ""))
                if digit == "0":
                    hint = play.hint()
                    play.notes.append("the caller pressed zero and heard a hint from the game host")
                    await send({"type": "text", "token": hint, "last": True})
                elif digit == "9":
                    await end("skipped")
            elif kind == "interrupt":
                play.notes.append(f"the caller interrupted you after: {msg.get('utteranceUntilInterrupt', '')[:120]}")
    except WebSocketDisconnect:
        pass
    finally:
        runner.cancel()


@app.get("/", response_class=HTMLResponse)
async def scoreboard():
    today = [b for b in BOARD if time.time() - b["at"] < 86400]
    rows = "".join(f"<tr><td>{i}</td><td>{html.escape(b['name'])}</td><td>{b['desks']}/3</td><td>{b['score']}</td></tr>"
                   for i, b in enumerate(sorted(today, key=lambda b: -b["score"])[:20], 1)) or \
        "<tr><td colspan=4>No players yet today. Be the first.</td></tr>"
    desks = "".join(f"<li><b>Desk {d.level}: {html.escape(d.agent)}</b>, {html.escape(d.airline)} &middot; "
                    f"{html.escape(d.personality.split('.')[0])}.</li>" for d in DESKS)
    number = html.escape(os.environ.get("GAME_NUMBER", "(number on the project page)"))
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Refund Boss</title><meta http-equiv="refresh" content="20">
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:720px;margin:40px auto;padding:0 20px;background:#0f1115;color:#eef}}
h1{{font-size:40px;margin:0}}.n{{font-size:28px;color:#ffcf4a}}table{{width:100%;border-collapse:collapse;margin-top:16px}}
td{{padding:8px;border-bottom:1px solid #2a2f3a}}small{{color:#9aa}}</style>
<h1>Refund Boss</h1><p>A phone game. Three airline agents. Name the right rule and the right amount, or go home with a voucher.</p>
<p class="n">Call {number}</p><ul>{desks}</ul><p><small>Keypad: 0 hint (costs points) &middot; 9 skip desk. Airlines and agents are fictional;
the rules (EU 261/2004, UK 261, Canada APPR, US DOT 14 CFR 260) are real. Not legal advice.</small></p>
<h2>Today's board</h2><table>{rows}</table></html>"""
