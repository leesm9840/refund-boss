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
Press 0 for a hint (costs points), 9 to skip. Say yes to the voucher and you lose the desk. After each desk the host tells you the one sentence to remember for a real flight.
The agents talk about you to each other, and if you call again they remember you.

## How we built it

- **The model acts, code decides.** Plain code reads the claim from the caller's own words, a rules engine judges it
  (EU 261/2004 with the CJEU 3-hour rule, UK 261, Canada's APPR, US DOT 14 CFR 260), and only then does the language
  model get a stage direction to improvise on. It never knows how to hand out a win.
- **Twilio ConversationRelay**, one session per desk, so each character has their own voice. Replies are streamed sentence
  by sentence. Speech hints help it catch "EU 261" and "APPR". Interruptions stop the agent, who then reacts to being cut
  off. Interim transcripts go to the referee, which can rule the moment
  the winning sentence is complete. **handoffData** and the `<Connect action>` webhook carry the caller from desk to desk. **DTMF** gives hints and skips.
- FastAPI and WebSockets, Claude Haiku 5.5 with open models on Groq as backup, signature-checked webhooks, limits per caller and per day.

## Challenges we ran into

- **A stubborn character that is still fair.** Our first version let the model report the claim to the referee through a
  tool. A caller could say only "600 euros" and the model would fill in the missing rule and lose the desk for itself.
  Now the referee listens to the caller directly. It also removed a model round trip from every turn.
- **An actor that goes off script.** Each sentence is checked before it is spoken. If the agent gives in without the
  referee or leaks the answer, the character's own written line is spoken instead.
- **The best moment was the slowest.** Say the winning sentence and nothing happened for five seconds: the turn had to end,
  the session had to close, and only then was the concession read out. Now the referee, being plain code, rules on the words
  as they arrive, and the agent gives in inside the same session, in one uninterruptible line: 2.4, 0.4 and 0.1 seconds after the caller's last word in the call you hear in the video.
- **Testing by phone.** We built a caller. `/ring` sends a robot, a second ConversationRelay session, to dial the public number
  and play all three desks. It cuts in on purpose once per game. It found the pauses, the clipped sentences and an agent who said "smirks" aloud.
- **Dead air.** Rate limits, silence, dropped sessions and a sleeping server each have a spoken answer. The last one puts you on hold, which suits an airline.

## Accomplishments that we're proud of

You can lose by being polite. Accept the voucher and Margo thanks you for keeping her record intact.
104 tests cover every case, including an actor that tries to give the money away.

## What we learned

Personas are for feel; rules belong in code. Once the model no longer had to be careful, the characters could be funnier.

## What's next for Refund Boss

More desks (missed connections, baggage), callers in other languages, and a teacher mode for consumer-rights classes.

**Built during the hackathon:** the game, the three characters, the referee, scoring, hints, scoreboard and phone flow
are new. The rules engine is shared with our Track 1 entry, Hold the Line, which is a different product
(an assistant that phones the airline for you).
