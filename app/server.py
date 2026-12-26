"""Phone server for Refund Boss (Twilio ConversationRelay).

  POST /voice              a caller dials the game number: host intro, then desk 1
  POST /next/{gid}         <Connect action>: the desk ended (won / settled / skipped / timeout) -> next desk or results
  WS   /ws/{gid}/{level}   ConversationRelay messages (setup, prompt, dtmf, interrupt)
  GET  /                   live board (web), GET /state its data, GET /healthz
  GET  /ring, POST /ring   for the owner, behind a PIN: the game calls one fixed phone, or a robot caller plays it
  GET  /replay             what the board showed during the last rehearsal
  POST /robot, WS /robot   the robot caller: a second ConversationRelay on the other end of a real call

Keypad during a desk: 0 = hint (costs points), 9 = skip this desk.
Environment (typed by the owner, never committed): TWILIO_AUTH_TOKEN, PUBLIC_HOST, GAME_NUMBER,
LLM_API_KEY or ANTHROPIC_API_KEY, and for /ring TWILIO_ACCOUNT_SID, RING_PIN, RING_TO.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import html
import json
import os
import random
import statistics
import time
import uuid
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from fastapi import FastAPI, Form, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response

from app.game import DESKS, HINT, MISS, lesson, money, new_play, story, winning
from app.llm import default_llm, providers

app = FastAPI()
HOST = os.environ.get("PUBLIC_HOST", "localhost:8000").removeprefix("https://").strip("/")
HOST_VOICE = "Google.en-US-Chirp3-HD-Charon"
LLM_FACTORY = default_llm
print("actors, in order:", ", ".join(p["model"] for p in providers()) or "none, written lines only", flush=True)
GAMES: dict[str, dict] = {}
BOARD: list[dict] = []                      # finished games: {"name", "score", "desks", "at"}
CALLS: dict[str, list[float]] = {}
KNOWN: dict[str, dict] = {}                 # returning callers, by salted hash: {"calls", "best", "met"}
FIRST_WORDS: list[int] = []                 # ms from the caller's words to the agent's first sentence
SALT = os.urandom(16)
MAX_CALLS_PER_HOUR = int(os.environ.get("MAX_CALLS_PER_HOUR", "6"))
MAX_CALLS_PER_DAY = int(os.environ.get("MAX_CALLS_PER_DAY", "60"))      # all callers together: protects the balance
DESK_SECONDS = int(os.environ.get("DESK_SECONDS", "210"))
QUIET_SECONDS = float(os.environ.get("QUIET_SECONDS", "18"))
SEATS = [f"{r}{c}" for r in range(1, 40) for c in "ABCDEF"]
# Words speech-to-text would otherwise mangle.
# Flux decides from the sentence, not only from silence, whether the caller has finished: people pause before a number.
# If a session drops, the desk is reopened with the plainer model.
FLUX, NOVA = 'speechModel="flux" eotThreshold="0.7"', 'speechModel="nova-3-general"'
EARLY_QUIET = 0.45                              # seconds without a new word before a winning sentence counts as finished
SPEECH_LEAD, SPEECH_WORD = 3.0, 0.45            # longest wait for a last line: seconds, and seconds per word
STT_HINTS = ("EU 261,UK 261,regulation 261,two six one,APPR,Air Passenger Protection Regulations,DOT rule,"
             "Department of Transportation,refund,voucher,euros,pounds,Canadian dollars,overbooked,crew scheduling")

INTRO = ("Welcome to Refund Boss. Three airline agents owe you money, and they would rather give you a voucher. "
         "To beat one, name the right passenger rule and what it pays. "
         "Stuck? Press zero for a hint. Press nine to skip. ")
INTRO_AGAIN = "Welcome back to Refund Boss, Passenger {seat}. Your best is {best} points. They remember you. "


def _xml(body: str) -> Response:
    return Response(content=f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>', media_type="text/xml")


def _say(text: str, voice: str = HOST_VOICE) -> str:
    return f"<Say voice={quoteattr(voice)}>{escape(text)}</Say>"


def _signature_ok(url: str, form: dict, signature: str) -> bool:
    if os.environ.get("VALIDATE_SIGNATURE", "1") == "0":
        return True
    from twilio.request_validator import RequestValidator
    return RequestValidator(os.environ.get("TWILIO_AUTH_TOKEN", "")).validate(url, form, signature)


async def _valid(request: Request) -> bool:
    url = f"https://{HOST}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    return _signature_ok(url, dict(await request.form()), request.headers.get("X-Twilio-Signature", ""))


def _valid_ws(ws: WebSocket) -> bool:
    return _signature_ok(f"wss://{HOST}{ws.url.path}", {}, ws.headers.get("x-twilio-signature", ""))


def _caller_id(number: str) -> str:
    return hashlib.sha256(SALT + number.encode()).hexdigest()[:16] if number else ""


def _rate_ok(cid: str) -> bool:
    now = time.time()
    for k in [k for k, v in CALLS.items() if now - v[-1] > 86400]:
        del CALLS[k]
    if sum(1 for v in CALLS.values() for t in v if now - t < 86400) >= MAX_CALLS_PER_DAY:
        return False
    recent = [t for t in CALLS.get(cid, []) if now - t < 86400]
    if sum(1 for t in recent if now - t < 3600) >= MAX_CALLS_PER_HOUR:
        return False
    CALLS[cid] = recent + [now]
    return True


def _tidy() -> None:
    old = time.time() - 7200
    for gid in [k for k, g in GAMES.items() if g["at"] < old]:
        del GAMES[gid]
    del BOARD[:-500], FIRST_WORDS[:-200]


def _memory(g: dict, level: int) -> str:
    """What the next agent has heard: from the last desk, and from earlier calls."""
    bits = []
    if level in g["known"]["met"]:
        bits.append("You have spoken to this caller on an earlier call and you remember the voice." +
                    (" They beat you then, and it still stings." if g["known"]["met"][level] else " They left without their money."))
    last = g["plays"].get(level - 1)
    if last:
        who = last.desk.agent.split()[0]
        bits.append(f"{who} at {last.desk.airline} just messaged you about this caller: " +
                    ("'Careful, this one knows the rules.'" if last.won else "'Took my voucher, easy one.'" if last.settled
                     else "'Gave up on me. You will be fine.'"))
    return " ".join(bits)


def desk_twiml(gid: str, level: int, ears: str = FLUX) -> str:
    g, d = GAMES[gid], DESKS[level - 1]
    if level not in g["plays"]:
        # Everyone gets the same case on their first call of the day, so the board is fair.
        rng = random.Random(f"{dt.date.today()}-{level}-{g['known']['calls']}")
        g["plays"][level] = new_play(level, LLM_FACTORY(), rng, _memory(g, level))
    play = g["plays"][level]
    greeting = d.again if level in g["known"]["met"] else d.greeting
    url = f"wss://{HOST}/ws/{gid}/{level}"
    return (_say(f"Desk {level}. {d.airline}. {story(play.case)}")
            + f"<Connect action={quoteattr(f'https://{HOST}/next/{gid}')}>"
              f"<ConversationRelay url={quoteattr(url)} welcomeGreeting={quoteattr(greeting)} ttsProvider=\"Google\" "
              f"voice={quoteattr(d.voice)} transcriptionProvider=\"Deepgram\" {ears} "
              f"hints={quoteattr(STT_HINTS)} interruptible=\"any\" ignoreBackchannel=\"true\" dtmfDetection=\"true\" "
              f"reportInputDuringAgentSpeech=\"dtmf\" partialPrompts=\"true\" events=\"speaker-events tokens-played\" /></Connect>")


@app.api_route("/healthz", methods=["GET", "HEAD"])
async def healthz():
    return {"ok": True, "games": len(GAMES)}


@app.post("/voice")
async def voice(request: Request):
    if not await _valid(request):
        return Response(status_code=403)
    form = await request.form()
    outbound = str(form.get("Direction", "")).startswith("outbound")
    cid = _caller_id(str(form.get("To" if outbound else "From", "")))
    if not _rate_ok(cid):
        return _xml(_say("Refund Boss is off shift. The agents need a rest. Please try again later.") + "<Hangup/>")
    _tidy()
    known = KNOWN.setdefault(cid or uuid.uuid4().hex, {"calls": 0, "best": 0, "met": {}, "seat": random.choice(SEATS)})
    gid = uuid.uuid4().hex[:12]
    GAMES[gid] = {"plays": {}, "scores": {}, "seat": known["seat"], "level": 1, "at": time.time(), "over": False,
                  "cid": cid, "open": 0, "opened": 0.0, "robot": bool(cid) and time.time() < ROBOT["until"] and cid == ROBOT["cid"],
                  "known": {**known, "met": dict(known["met"])}, "ref": known}
    known["calls"] += 1
    intro = INTRO_AGAIN.format(seat=known["seat"], best=known["best"]) if known["best"] else INTRO
    return _xml(_say(intro) + desk_twiml(gid, 1))


@app.post("/next/{gid}")
async def next_desk(gid: str, request: Request):
    """The desk's ConversationRelay session ended. Score it, then go on or finish."""
    if not await _valid(request) or gid not in GAMES:
        return Response(status_code=403)
    form = await request.form()
    g = GAMES[gid]
    try:
        data = json.loads(form.get("HandoffData") or "{}")
    except ValueError:
        data = {}
    level = g["level"]
    play = g["plays"].get(level)
    if not play or g["over"]:
        return _xml("<Hangup/>")
    if not data and not (play.over and form.get("CallStatus") != "completed"):
        g["over"] = str(form.get("CallStatus", "")) == "completed"
        if g["over"] or g.get("retried") == level:  # the caller hung up, or the line failed twice
            g["over"] = True
            return _xml("<Hangup/>")
        g["retried"] = level                        # the session dropped: put the caller back at the same desk
        return _xml(_say("The line dropped. Typical. Let me put you back through.") + desk_twiml(gid, level, NOVA))
    g["ref"]["met"][level] = play.won
    pts = g["scores"][level] = play.score()
    if play.won:
        out = _say("Desk cleared.") + _say(f"{pts} points. {lesson(play.case)}")     # short first: it starts sooner
    elif play.settled:
        out = _say(f"You took the offer. You were owed {money(winning(play.case))}. {lesson(play.case)}")
    else:
        why = {"timeout": "Time is up at this desk.", "silent": "We lost you there."}.get(data.get("reason"), "Skipped.")
        out = _say(f"{why} You were owed {money(winning(play.case))}. {lesson(play.case)}")
    if level < len(DESKS):
        g["level"] = level + 1
        return _xml(out + desk_twiml(gid, level + 1))
    total, cleared = sum(g["scores"].values()), sum(1 for v in g["scores"].values() if v)
    g["over"] = True
    g["ref"]["best"] = max(g["ref"]["best"], total)
    if not g["robot"]:      # rehearsals do not take a place from real players
        BOARD.append({"name": f"Passenger {g['seat']}", "score": total, "desks": cleared, "at": time.time()})
    rank = 1 + sum(1 for b in _today() if b["score"] > total)
    out += _say(f"Game over. You cleared {cleared} of {len(DESKS)} desks for {total} points. "
                f"You are Passenger {g['seat']}, number {rank} on today's board. "
                "A real airline can argue bad weather or a strike, so always ask for the cause in writing. "
                "And never take the first voucher. Call again tomorrow for new cases.")
    return _xml(out + "<Hangup/>")


@app.websocket("/ws/{gid}/{level}")
async def ws(websocket: WebSocket, gid: str, level: int):
    if gid not in GAMES or level not in GAMES[gid]["plays"] or not _valid_ws(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    play = GAMES[gid]["plays"][level]
    GAMES[gid].update(open=level, opened=time.time())
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, float]] = asyncio.Queue()
    began = last_heard = time.time()
    epoch = 0            # goes up when the caller talks over the agent: older sentences are dropped
    ended = busy = False
    nudges = 0
    ruled, partial, early = False, "", None     # the referee may rule before the caller's turn has formally ended
    agent = {"spoke": False, "on": False, "at": 0.0, "played": ""}

    async def send(obj: dict):
        if not ended:
            await websocket.send_text(json.dumps(obj))

    async def text(token: str, last: bool, final: bool = False):
        # Nobody talks over a concession: it is what the caller has been working for.
        await send({"type": "text", "token": token, "last": last, **({"interruptible": False} if final else {})})

    async def spoken_out(line: str):
        """Wait until the last line has been heard: Twilio reports what it has played and when the voice stops, whichever
        comes first. Without either, for as long as the words take to say."""
        letters = lambda t: "".join(ch for ch in t.lower() if ch.isalnum())
        start, why = time.time(), "clock"
        while time.time() < start + SPEECH_LEAD + len(line.split()) * SPEECH_WORD and not ended:
            await asyncio.sleep(0.05)
            if letters(line)[-12:] in letters(agent["played"]):
                why = "played"
                await asyncio.sleep(0.2)
                break
            if agent["spoke"] and not agent["on"] and time.time() - agent["at"] > 0.35:
                why = "voice stopped"
                break
        print(f"desk {level}: last line heard after {time.time() - start:.1f} s ({why})", flush=True)

    async def end(reason: str):
        nonlocal ended
        if not ended:
            await websocket.send_text(json.dumps(
                {"type": "end", "handoffData": json.dumps({"reason": reason, "level": level})}))
            ended = True

    async def respond(said: str, at: float):
        """Run the turn in a thread and speak each sentence the moment it is ready."""
        mine, out = epoch, asyncio.Queue()

        def work():
            try:
                for s in play.turn(said):
                    loop.call_soon_threadsafe(out.put_nowait, s)
                    if mine != epoch:
                        break
            finally:
                loop.call_soon_threadsafe(out.put_nowait, None)

        job = loop.run_in_executor(None, work)
        parts: list[str] = []
        while (s := await out.get()) is not None:
            if not parts:
                first = int((time.time() - at) * 1000)
            parts.append(s)
            if play.over and len(parts) == 1:
                agent.update(spoke=False, at=time.time(), played="")
            if play.over or mine == epoch:
                await text(s + " ", False, play.over)
        await job
        if play.improvised:     # written lines are instant: counting them would flatter the median
            FIRST_WORDS.append(first)
        print(f"desk {level}: {first} ms, {'improvised' if play.improvised else 'written line'}", flush=True)
        if play.over:
            await text("", True, True)
            await spoken_out(" ".join(parts))
            await end("won" if play.won else "settled")
        elif mine == epoch:
            await text("", True)

    async def worker():
        nonlocal busy, last_heard
        while True:
            said, at = await queue.get()
            while not queue.empty():        # the caller kept talking: answer everything at once
                more, at = queue.get_nowait()
                said += " " + more
            busy = True
            try:
                await respond(said, at)
            except (WebSocketDisconnect, RuntimeError):
                return
            except Exception as e:
                print("turn failed:", repr(e)[:200])
                await text("Sorry, my screen froze. Say that again?", True)
            finally:
                busy, last_heard = False, time.time()

    async def watch():
        """A quiet caller gets a nudge, then the next desk. A desk never runs for ever."""
        nonlocal nudges, last_heard
        while not ended:
            await asyncio.sleep(1)
            if time.time() - began > DESK_SECONDS and not busy:
                return await end("timeout")
            if not busy and time.time() - last_heard > QUIET_SECONDS:
                nudges += 1
                last_heard = time.time()
                if nudges > 2:
                    return await end("silent")
                await text(play.written("silent") if nudges == 1 else "Press zero if you want a hint, or nine to move on.", True)

    async def rule_early(said: str):
        """The winning sentence is complete and the caller has gone quiet: no need to wait for the end-of-turn model."""
        nonlocal ruled
        await asyncio.sleep(EARLY_QUIET)
        ruled = True
        await queue.put((said, time.time()))

    tasks = [asyncio.create_task(worker()), asyncio.create_task(watch())]
    try:
        while True:
            try:
                msg = json.loads(await websocket.receive_text())
            except ValueError:
                continue
            kind = msg.get("type")
            if kind in ("prompt", "dtmf", "interrupt"):
                last_heard = time.time()
            if kind == "info" and msg.get("name") == "agentSpeaking":
                on = str(msg.get("value")).lower() in ("on", "true")
                agent.update(on=on, spoke=agent["spoke"] or on, at=time.time())
            elif kind == "info" and "played" in str(msg.get("name", "")).lower():
                agent["played"] = (agent["played"] + " " + str(msg.get("value", "")))[-2000:]
            if kind == "info" and play.over:       # timing only, to tune the pauses: never what was said
                print(f"desk {level}: {msg.get('name')} {str(msg.get('value'))[:3] if 'Speaking' in str(msg.get('name')) else ''} at {time.time() - began:.1f}", flush=True)
            if ended or play.over or ruled:
                continue
            if kind == "prompt" and not msg.get("last", True):
                new = str(msg.get("voicePrompt", ""))[:600]
                new = new if new.lower().startswith(partial.lower()[:12]) else f"{partial} {new}".strip()
                if new != partial:
                    partial = new
                    if early:
                        early.cancel()
                    early = asyncio.create_task(rule_early(new)) if play.would_win(new) else None
            elif kind == "prompt" and str(msg.get("voicePrompt", "")).strip():
                nudges, partial = 0, ""
                if early:
                    early.cancel()
                await queue.put((str(msg["voicePrompt"])[:600], time.time()))
            elif kind == "dtmf":
                digit = str(msg.get("digit", ""))
                if digit == "0":
                    epoch += 1
                    play.notes.append("the caller pressed zero and got a hint from the game host, you noticed")
                    await text(play.hint(), True)
                elif digit == "9":
                    await end("skipped")
            elif kind == "interrupt":
                epoch += 1
                play.cut_off(str(msg.get("utteranceUntilInterrupt", ""))[:300])
            elif kind == "error":
                print("relay error:", str(msg.get("description", ""))[:200])
    except WebSocketDisconnect:
        pass
    finally:
        ended = True
        GAMES.get(gid, {})["open"] = 0
        for t in tasks + [early] * bool(early):
            t.cancel()


# ---------- the game calls the owner (one fixed number, PIN) ----------

ROBOT = {"until": 0.0, "cid": ""}         # the call that the robot caller has just been told to make
RING_TRIES: list[float] = []


@app.get("/ring", response_class=HTMLResponse)
async def ring_page():
    return ("<!doctype html><meta name=viewport content='width=device-width'><title>Ring</title>"
            "<style>body{font:18px/1.6 system-ui;margin:40px auto;max-width:420px;padding:0 20px}button,input{font:inherit;padding:10px 14px;margin:6px 0}</style>"
            "<h1>Refund Boss, backstage</h1><form method=post><label>PIN<br><input name=pin type=password autocomplete=off></label><br>"
            "<button name=who value=robot>Let the robot caller play</button><br><button name=who value=me>Ring my phone</button></form>")


@app.post("/ring", response_class=HTMLResponse)
async def ring(pin: str = Form(""), who: str = Form("me")):
    want, owner = os.environ.get("RING_PIN", ""), os.environ.get("RING_TO", "")
    RING_TRIES[:] = [t for t in RING_TRIES if time.time() - t < 600]
    if len(want) < 6 or not owner or len(RING_TRIES) >= 5:
        return HTMLResponse("Not available.", status_code=403)
    RING_TRIES.append(time.time())
    if not hmac.compare_digest(pin.encode(), want.encode()):
        return HTMLResponse("Wrong PIN.", status_code=403)
    RING_TRIES.pop()        # only wrong PINs count
    from twilio.rest import Client
    client, game = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]), os.environ["GAME_NUMBER"]
    # The robot dials the public number like anyone else, showing the owner's verified phone as caller ID.
    call = dict(to=game, from_=owner, url=f"https://{HOST}/robot", record=True, recording_channels="dual", time_limit=600) \
        if who == "robot" else dict(to=owner, from_=game, url=f"https://{HOST}/voice", time_limit=900)
    if who == "robot":
        if time.time() < ROBOT["until"] or any(g["robot"] and not g["over"] and time.time() - g["at"] < 600 for g in GAMES.values()):
            return HTMLResponse("The robot is already on a call. <a href='/'>Watch the board</a>", status_code=409)
        ROBOT.update(until=time.time() + 60, cid=_caller_id(owner))
    try:
        await asyncio.to_thread(lambda: client.calls.create(**call))
    except Exception as e:
        ROBOT["until"] = 0.0
        return HTMLResponse("Twilio said no: " + html.escape(getattr(e, "msg", type(e).__name__))[:300], status_code=502)
    return HTMLResponse("The robot is dialing. <a href='/'>Watch the board</a>" if who == "robot" else "Your phone is about to ring.")


ROBOT_VOICE = "en-US-Chirp3-HD-Aoede"
RULE_SAID = {"EU261": "EU 261", "UK261": "UK 261", "CA_APPR": "the Air Passenger Protection Regulations", "US_DOT": "the Department of Transportation rule"}


def robot_line(play, turn: int) -> str:
    """What the robot says next: small talk, a mistake, the right rule, then the winning claim. """
    f = winning(play.case)
    rule = RULE_SAID[f.regime]
    win = f"Under {rule}, I want a full refund. Not a credit." if f.kind == "refund" else f"Under {rule}, you owe me {money(f)}."
    script = {1: ["Hi Margo. I don't have it with me, but you owe me money.", "A voucher? No. I want one hundred euros under E U 261.", win],
              2: ["Hi Dale. It was crew scheduling, not safety.", f"Hang on, Dale. I looked it up. It's {rule}.", win],
              3: ["I want my money back.", win]}[play.desk.level]
    return script[min(turn, len(script) - 1)]


@app.post("/robot")
async def robot(request: Request):
    if not await _valid(request):
        return Response(status_code=403)
    return _xml(f"<Connect><ConversationRelay url={quoteattr(f'wss://{HOST}/robot')} ttsProvider=\"Google\" voice=\"{ROBOT_VOICE}\" "
                f"transcriptionProvider=\"Deepgram\" speechModel=\"nova-3-general\" interruptible=\"none\" "
                f"reportInputDuringAgentSpeech=\"any\" events=\"speaker-events\" /></Connect>")


REPLAY: list = []       # what the board showed during the last rehearsal: [seconds, state], changes only


async def film() -> None:
    REPLAY.clear()
    start = time.time()
    while len(REPLAY) < 3000:
        now = await state()
        if not REPLAY or REPLAY[-1][1] != now:
            REPLAY.append([round(time.time() - start, 2), now])
        await asyncio.sleep(0.25)


@app.get("/replay")
async def replay():
    return REPLAY


ROBOT_NAG = 8.0         # seconds without an answer before it speaks again
ROBOT_WAIT = 1.4        # seconds of quiet before the robot answers: an agent pauses between sentences


@app.websocket("/robot")
async def robot_ws(websocket: WebSocket):
    """Speaks only when the other side has finished. Speaker events tell it when a voice starts and stops; a transcript
    alone comes too late, because it arrives after the agent's next sentence has already begun."""
    if not _valid_ws(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    cid, turns, waiting = _caller_id(os.environ.get("RING_TO", "")), {}, None
    camera = asyncio.create_task(film())
    voiced, events = True, False                # has the agent's voice been heard since our last line ended?
    mine, last_sent = False, 0.0                # are we speaking ourselves?
    talking, heard, seen = False, 0, set()      # heard: the desk whose agent has said something since our last line

    def playing():
        g = next((x for x in reversed(list(GAMES.values())) if x["cid"] == cid and not x["over"]), None)
        play = g and g["open"] and g["plays"][g["open"]]        # nobody at the desk: the host is talking
        return play if play and not play.over and time.time() - g["opened"] > ROBOT_WAIT else None

    async def answer(level: int):
        nonlocal heard, voiced, last_sent
        # At desk 2 its second line cuts in on purpose, so every rehearsal also tests an interruption.
        cut_in = (level, turns.get(level, 0)) == (2, 1)
        await asyncio.sleep(0 if cut_in else ROBOT_WAIT)
        play = playing()
        if play and play.desk.level == level and heard == level:
            n, heard = turns.get(level, 0), 0
            turns[level] = n + 1
            last_sent = time.time()
            voiced = not events     # a late transcript of what the agent said before is not a reply to this line
            await websocket.send_text(json.dumps({"type": "text", "token": robot_line(play, n), "last": True}))

    async def nag(since: float):
        """No answer to our last line for a while: say the next one."""
        nonlocal heard
        await asyncio.sleep(ROBOT_NAG)
        play = playing()
        if play and since == last_sent and not talking and not mine and turns.get(play.desk.level):
            heard = play.desk.level
            await answer(heard)

    try:
        while True:
            msg = json.loads(await websocket.receive_text())
            kind, play = msg.get("type"), playing()
            if kind == "info":
                name, on = str(msg.get("name")), str(msg.get("value")).lower() in ("on", "true", "start", "started")
                if (name, on) not in seen:
                    seen.add((name, on))
                    print("robot hears:", name, str(msg.get("value"))[:20], flush=True)
                if name == "agentSpeaking":     # our own voice: whatever they said over it is no reply to it
                    if mine and not on:
                        heard, voiced = 0, talking
                        asyncio.create_task(nag(last_sent))
                    mine = on
                    continue
                if name != "clientSpeaking":
                    continue
                talking, events, voiced = on, True, voiced or on
            elif kind == "prompt":
                if play and msg.get("last", True):
                    heard = play.desk.level
            else:
                continue
            if waiting and not waiting.done():
                waiting.cancel()
            if play and voiced and not mine and heard == play.desk.level and (not talking or (heard, turns.get(heard, 0)) == (2, 1)):
                waiting = asyncio.create_task(answer(heard))
    except WebSocketDisconnect:
        pass
    finally:
        camera.cancel()
        if waiting:
            waiting.cancel()


# ---------- the live board ----------

def _today() -> list[dict]:
    return [b for b in BOARD if time.time() - b["at"] < 86400]


@app.get("/state")
async def state():
    """What the board shows. Referee decisions only: never a phone number, never the caller's words."""
    live = []
    for g in GAMES.values():
        play = g["plays"].get(g["level"])
        if g["over"] or not play or time.time() - play.started > DESK_SECONDS + 60:
            continue
        live.append({"seat": g["seat"], "level": g["level"], "agent": play.desk.agent, "airline": play.desk.airline,
                     "story": story(play.case), "mood": play.mood, "won": play.won, "settled": play.settled,
                     "hints": play.hints, "misses": play.misses, "seconds": int(time.time() - play.started),
                     "points": sum(g["scores"].values()),
                     "calls": [{"verdict": x["verdict"], "claim": x["claim"]} for x in play.log[-5:]]})
    board = [{k: b[k] for k in ("name", "desks", "score")} for b in sorted(_today(), key=lambda b: -b["score"])[:10]]
    speed = int(statistics.median(FIRST_WORDS)) if FIRST_WORDS else None
    return {"live": live[-3:], "board": board, "median_ms": speed, "turns": len(FIRST_WORDS)}


@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def page():
    t = (Path(__file__).parent / "board.html").read_text(encoding="utf8")
    n = os.environ.get("GAME_NUMBER", "")
    shown = f"+1 {n[2:5]} {n[5:8]} {n[8:]}" if n.startswith("+1") and len(n) == 12 else n or "Number coming soon"
    return t.replace("{{tel}}", html.escape(n)).replace("{{number}}", html.escape(shown)) \
        .replace("{{miss}}", str(MISS)).replace("{{hint}}", str(HINT))
