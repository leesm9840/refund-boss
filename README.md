# Refund Boss

**A phone game where you beat three stubborn airline agents by quoting the right passenger rule.**
Twilio Voice AI Hackathon, Track 2 (Voice-First NPC).

Call the number. A game host reads you a case ("your flight from Frankfurt to New York arrived five hours late").
Then an airline agent picks up, and she would very much like to give you a voucher.

| Desk | Agent | Airline (fictional) | Personality | Her move | What wins |
|---|---|---|---|---|---|
| 1 | Margo Reyes | Gatebound Airways | dry, theatrical, proud of her voucher record | 50 dollar voucher, then a "goodwill gesture" | EU 261/2004 or UK 261, right amount and currency |
| 2 | Dale Brooks | Maple Northern | warm, folksy, never says no | "it was required for safety", then loyalty points | Canada's APPR, right amount |
| 3 | Priya Shah | Liberty Coast Air | fast, corporate, "per policy" | a 12-month travel credit | US DOT refund rule (14 CFR 260): cash refund, not credit |

Each desk has its own voice. Keypad: **0** hint (costs points), **9** skip the desk.
At the end the host reads your score and you land on the live scoreboard as "Passenger 14C".

## Why it is a game and not a chatbot

The characters are played by a language model, but **the model never decides who wins**.
Every time you name a rule or an amount, the agent must call `check_claim`, a deterministic referee
built on a rules engine (`engine/rules.py`) that encodes EU 261/2004 (with the CJEU Sturgeon 3-hour rule),
UK 261, Canada's APPR (SOR/2019-150) and the US DOT automatic refund rule (14 CFR 260).
The agent may only pay up on the verdict `correct`. A model that "agrees" without the referee scores nothing
(see `tests/test_game.py`). Scores, hints and level changes are computed by the server, not the model.

So the agents can be as stubborn, funny and in-character as they like, and the game stays fair.
And you leave knowing what an airline actually owes you.

## How Twilio powers it

![Architecture](docs/architecture.png)

```
caller ──▶ POST /voice ──▶ <Say> host intro + case ──▶ <Connect action=/next/{game}>
                                                         <ConversationRelay voice=desk voice url=wss://.../ws/{game}/1>
           WS /ws/{game}/{desk}  speech in (prompt), DTMF 0/9, interrupts
              ├─ model turn ─▶ check_claim (referee) ─▶ in-character reply ─▶ text token (Google TTS)
              └─ referee says correct ─▶ {"type":"end","handoffData":{won, concession}}
           POST /next/{game}  ◀── action: <Say> the concession in the agent's voice, score, next desk (new voice)
                                   ... desk 3 ─▶ results + scoreboard ─▶ <Hangup/>
```

- **ConversationRelay** handles speech-to-text and text-to-speech; each desk is a separate session with its own voice.
- **handoffData** ends a desk cleanly; the winning line is spoken with `<Say>` in the same voice so it is never cut off.
- **DTMF** for hints and skips, **interruptions** are passed to the model so the agent reacts when you talk over her.
- Webhooks and the WebSocket check the `X-Twilio-Signature`; calls are rate-limited per number.

## Run it

```bash
pip install -r requirements.txt
python -m pytest -q                 # referee, scoring and a whole scripted call (no keys, no network)
export LLM_API_KEY=...              # free Groq key (default model openai/gpt-oss-120b), or ANTHROPIC_API_KEY
python -m app.play                  # play in the terminal; --auto for a scripted run
```

Phone: set `PUBLIC_HOST`, `TWILIO_AUTH_TOKEN`, `GAME_NUMBER`, run `uvicorn app.server:app`, and point the
Twilio number's voice webhook to `https://PUBLIC_HOST/voice`.

## Honest limits

- Airlines and agents are fictional. The rules are real but simplified (no extraordinary-circumstance disputes,
  no care and assistance, no baggage). Not legal advice.
- The scoreboard lives in memory and resets when the server restarts. Phone numbers are never shown.

## Related

The rules engine is shared with [Hold the Line](https://github.com/leesm9840/hold-the-line) (Track 1),
an assistant that phones the airline for you. Refund Boss is a separate game built for this track:
three characters, a referee, scoring, hints and a scoreboard.

License: Apache-2.0
