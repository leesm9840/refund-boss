# Refund Boss

**A phone game where you beat three stubborn airline agents by quoting the right passenger rule.**
Twilio Voice AI Hackathon, Track 2 (Voice-First NPC).

**Play: +1 878 284 8833** (press 0 for a hint). **Watch:** [the demo on YouTube](https://www.youtube.com/watch?v=XHTVZyE_lKE).

Call the number. A game host reads you a case ("your flight from Frankfurt to New York arrived five hours late").
Then an airline agent picks up, and she would very much like to give you a voucher.

| Desk | Agent | Airline (fictional) | Personality | Her move | What wins |
|---|---|---|---|---|---|
| 1 | Margo Reyes | Gatebound Airways | dry, theatrical, proud of her voucher record | 50 dollar voucher, then a "goodwill gesture" | EU 261/2004 or UK 261, right amount and currency |
| 2 | Dale Brooks | Maple Northern | warm, folksy, never says no | "it was required for safety", then loyalty points | Canada's APPR, right amount |
| 3 | Priya Shah | Liberty Coast Air | fast, corporate, "per policy" | a 12-month travel credit | US DOT refund rule (14 CFR 260): cash refund, not credit |

Each desk has its own voice. Keypad: **0** hint (costs points), **9** skip the desk.
At the end the host reads your score and you land on the live scoreboard as "Passenger 14C".

Take the voucher and you lose the desk. Win it and the host tells you what to remember for a real flight.
Each agent hears about you from the last one, and if you call again they know your voice: "Oh. It's you again."
Everyone gets the same cases on their first call of the day, so the board is fair.

## The model acts, code decides

A language model left alone either caves in to any confident caller or never gives in. Here it only acts.

1. `app/listen.py` reads the claim (rule, amount, currency, refund) from the caller's own words, with plain code.
2. `check_claim` in `app/game.py` judges it with the rules engine in `engine/rules.py`: EU 261/2004 with the CJEU
   3-hour rule, UK 261, Canada's APPR (SOR/2019-150) and the US DOT refund rule (14 CFR 260).
3. Only then does the model get a stage direction ("right rule, amount too low, you are rattled") and improvise the line.

Three things follow from that order:

- **Fair.** An amount without a rule never wins, and nothing the model says can win or lose a desk.
- **Fast.** One model call per turn instead of two (no tool round trip), and speech starts at the first full sentence.
  The live board shows the median time from the caller's words to that sentence, for improvised lines only.
- **Never stuck.** Each sentence is checked before it is spoken. If the actor gives in without the referee, leaks the
  answer, or the model is slow or rate limited, the character's own written line is spoken instead. With no model key
  at all the whole game still plays. Before that, a chain of models takes over from one another: one that says
  "too many requests" rests for as long as it asks, and the next one speaks.

## How Twilio powers it

![Architecture](docs/architecture.png)

- **ConversationRelay**, one session per desk, so each character has their own voice. Tokens are streamed.
- **Turn detection** with Deepgram Flux: it judges from the sentence whether you have finished, so a pause before
  "250 euros" does not hand the turn to the agent. If a session drops, the desk reopens on Nova-3.
- **Speech hints** for the words that matter ("EU 261", "APPR", "crew scheduling"); backchannels like "uh-huh" do not cut the agent off.
- **Interruptions:** talk over an agent and they stop, remember only what you actually heard, and react to being cut off.
- **handoffData** ends a desk; the `<Connect action>` webhook scores it and starts the next one. Speaker events tell the
  server when the agent's voice has stopped, so her last line is never clipped.
- **The referee can rule early.** Interim transcripts (`partialPrompts`) go to the referee, not to the model. Once your words
  hold the right rule and the right amount and you have gone quiet for half a second, the desk is decided, before the
  turn has formally ended. Her concession is sent as not interruptible: you earned it. In the recorded call below the
  agents gave in 2.4, 0.4 and 0.1 seconds after the caller's last word; before this change it took about five.
- **DTMF** for hints (0) and skips (9). The third hint always gives a sentence that wins, so nobody hangs up stuck.
- **When things go wrong:** a silent caller gets two nudges, a dropped session returns to the same desk, a desk ends after
  three and a half minutes, and a sleeping server is covered by a fallback TwiML Bin that puts you on hold (`docs/twiml_fallback.xml`).
- Webhooks and the WebSocket check `X-Twilio-Signature`; calls are limited per caller and per day.

**Privacy:** the board shows a seat number and the referee's decisions, never a phone number or the caller's words.
Returning callers are matched by a salted hash that is lost when the server restarts. Calls are not recorded; only the owner's own robot rehearsals are.

## Run it

```bash
pip install -r requirements.txt
python -m pytest -q                 # 104 tests: listening, referee, a misbehaving actor, whole calls
python -m app.play                  # play in the terminal (works without any key); --auto for a scripted run
export ANTHROPIC_API_KEY=...        # Claude Haiku 5.5 plays the agents; LLM_API_KEY (Groq) takes over if it cannot
```

On the phone: set `PUBLIC_HOST`, `TWILIO_AUTH_TOKEN` and `GAME_NUMBER`, run `uvicorn app.server:app`, point the number's
voice webhook to `https://PUBLIC_HOST/voice`, and set the TwiML Bin as the fallback. `render.yaml` deploys it on Render.
`/ring` is the owner's backstage door (PIN): it rings one fixed phone, or sends a robot caller, itself a second
ConversationRelay session, to dial the public number and play all three desks over a real call.

## Hear it

[`docs/full_call.mp3`](docs/full_call.mp3) is one whole call of 26 December 2026, uncut, straight from Twilio's recorder.
The caller is our robot; the agents are Claude Haiku 5.5. [`docs/demo.mp4`](docs/demo.mp4), the demo video, is made from this call.

## Honest limits

- Airlines and agents are fictional. The rules are real but simplified (no extraordinary-circumstance disputes,
  no care and assistance, no baggage). Not legal advice.
- The scoreboard and the agents' memory of you live in memory and reset when the server restarts.
- The game understands claims in English only.
- Regulation (EU) 2026/2202 changes parts of EU 261 from 23 October 2027; the amounts used here stay the same.

## Related

The rules engine is shared with [Hold the Line](https://github.com/leesm9840/hold-the-line),
another project of mine, not entered in the hackathon: an assistant that phones the airline for you. Refund Boss is a separate game:
three characters, a referee, scoring, hints and a scoreboard.

License: Apache-2.0
