## Inspiration

Every year millions of passengers are owed cash after a long delay or a cancellation, and most of them walk away
with a voucher. Not because they are wrong, but because on the phone they don't know the one sentence that works:
the rule's name and the exact amount. We wanted a phone call you would *want* to make that teaches you that sentence.

## What it does

Refund Boss is a phone game. You call, a game host reads you a case, and an airline agent picks up.
They owe you money. They would rather give you a voucher.

- **Desk 1, Margo Reyes (Gatebound Airways):** dry, theatrical, proud of her voucher record. Beat her with EU 261/2004 or UK 261.
- **Desk 2, Dale Brooks (Maple Northern):** warm and folksy, claims everything was "required for safety". Beat him with Canada's APPR.
- **Desk 3, Priya Shah (Liberty Coast Air):** fast and corporate, pushes a 12-month travel credit. Beat her with the US DOT refund rule.

Each agent has their own voice and tactic. Name the right rule and the right amount and they pay up, in character.
Press 0 for a hint (costs points), 9 to skip. At the end you get a score and a spot on the live scoreboard.

## How we built it

- **Twilio ConversationRelay** for the live call (speech in, Google voices out), one session per desk so each
  character has their own voice. **handoffData** ends a desk; the `<Connect action>` webhook scores it and starts the
  next desk. **DTMF** for hints and skips, **interruptions** are passed to the character so they react.
- **A deterministic referee.** The characters are an LLM, but the model never decides who wins. Every claim goes to
  `check_claim`, built on a rules engine that encodes EU 261/2004 (with the CJEU Sturgeon 3-hour rule), UK 261,
  Canada's APPR (SOR/2019-150) and US DOT 14 CFR 260. The character may only concede on `correct`.
  Scores, hints and level changes are computed by the server.
- FastAPI + WebSockets, a free OpenAI-compatible model (gpt-oss-120b on Groq, with automatic fallback when rate limited)
  or Claude, Docker, signature-checked webhooks, per-number rate limits.

## Challenges we ran into

- Making a stubborn character *fair*: an LLM left alone either caves to any confident caller or never gives in.
  The referee fixed both. Tests prove a model that "agrees" without the referee scores zero.
- Never cutting off the best line: the winning concession is spoken with `<Say>` in the agent's own voice after the
  session ends, instead of racing the session close.
- Keeping cases honest: every case is checked by tests to have exactly one winning claim, and the case the host reads
  never leaks the rule or the amount.

## Accomplishments that we're proud of

A game that is funny on the phone and still correct about the law. You hang up knowing what you would say to a real airline.

## What we learned

Personas are for feel; rules belong in code. Splitting "who talks" from "who decides" made the characters better,
because they no longer have to be careful.

## What's next for Refund Boss

More desks (denied boarding, missed connections, baggage), a daily case, and a teacher mode for consumer-rights classes.

**Built during the hackathon:** the game, the three characters, the referee, scoring, hints, scoreboard and phone flow
are new. The rules engine is shared with our Track 1 entry, Hold the Line, which is a different product
(an assistant that phones the airline for you).
