"""Refund Boss: a phone game with three airline desk agents who only pay up when you quote the right rule.

The language model plays the characters. It never decides who wins: every claim the caller makes goes
to `check_claim`, a deterministic referee built on the rules engine in engine/rules.py. Scores, hints
and level changes are computed here, not by the model.
"""
from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from typing import Callable

from engine.rules import Trip, assess

# ---------- the referee ----------

REGIME_ALIASES = {
    "EU261": "EU261", "EU 261": "EU261", "261/2004": "EU261", "EC 261": "EU261", "EU": "EU261",
    "UK261": "UK261", "UK 261": "UK261", "UK": "UK261",
    "DOT": "US_DOT", "US DOT": "US_DOT", "US_DOT": "US_DOT", "14 CFR 260": "US_DOT",
    "APPR": "CA_APPR", "CA_APPR": "CA_APPR", "AIR PASSENGER PROTECTION REGULATIONS": "CA_APPR",
}
REGIME_NAMES = {"EU261": "the European Union's regulation two six one", "UK261": "the UK's version of regulation two six one",
                "US_DOT": "the US Department of Transportation refund rule", "CA_APPR": "Canada's Air Passenger Protection Regulations"}


def winning(case: dict):
    """The one finding the referee accepts for this case: the strongest rule that pays something."""
    for f in assess(Trip(**case)):
        if f.kind == "refund" or (f.kind == "compensation" and f.amount):
            return f
    raise ValueError(f"case has no winning claim: {case}")


def _currency(said: str) -> str:
    s = said.strip().upper()
    for code, words in {"EUR": ("EUR", "EURO", "€"), "GBP": ("GBP", "POUND", "£", "STERLING"),
                        "CAD": ("CAD", "CANADIAN"), "USD": ("USD", "US DOLLAR", "AMERICAN", "$")}.items():
        if any(w in s for w in words):
            return code
    return ""  # bare "dollars" is ambiguous: let the amount decide


def check_claim(case: dict, regime: str, amount: float | None = None, currency: str = "",
                asks_refund: bool = False) -> dict:
    key = REGIME_ALIASES.get(regime.strip().upper().replace("REGULATION ", ""))
    found = {f.regime: f for f in assess(Trip(**case))}
    if key is None or key not in found:
        return {"verdict": "wrong_rule", "hint": "That rule does not cover this flight."}
    f = found[key]
    if f.kind == "refund":
        if not asks_refund:
            return {"verdict": "partial", "hint": "Right rule. Under it the remedy is a refund, not a credit."}
        return {"verdict": "correct", "amount": f.amount, "currency": f.currency, "source": f.sources[-1]}
    if f.kind != "compensation" or not f.amount:
        return {"verdict": "nothing_owed", "hint": f.reasons[-1] if f.reasons else "Nothing owed under that rule."}
    if amount is None:
        return {"verdict": "partial", "hint": "Right rule. Name the amount."}
    if currency and _currency(currency) not in ("", f.currency):
        return {"verdict": "partial", "hint": f"Right rule, wrong currency (it is paid in {f.currency})."}
    if abs(float(amount) - f.amount) < 0.01:
        return {"verdict": "correct", "amount": f.amount, "currency": f.currency, "source": f.sources[-1]}
    return {"verdict": "wrong_amount", "hint": "Right rule, wrong amount." + (" Too high." if float(amount) > f.amount else " Too low.")}


# ---------- the three desks ----------

CITY = {"FRA": "Frankfurt", "JFK": "New York JFK", "CDG": "Paris", "MAD": "Madrid", "BCN": "Barcelona",
        "AMS": "Amsterdam", "LHR": "London Heathrow", "EDI": "Edinburgh", "YYZ": "Toronto", "YVR": "Vancouver",
        "YUL": "Montreal", "YYC": "Calgary", "LAX": "Los Angeles", "SFO": "San Francisco", "ORD": "Chicago",
        "DEN": "Denver", "MIA": "Miami"}


@dataclass(frozen=True)
class Desk:
    level: int
    agent: str
    airline: str
    voice: str            # Google voice for ConversationRelay; <Say> uses "Google." + voice
    personality: str
    tactic: str
    cases: tuple          # each case has exactly one claim the referee accepts (see tests)
    greeting: str


DESKS = (
    Desk(1, "Margo Reyes", "Gatebound Airways", "en-US-Journey-F",
         "Polite, dry, stubborn, a little theatrical. Thirty years on the desk and proud of her voucher record.",
         "Offer a 50 dollar travel voucher first, then 'a goodwill gesture' of 100. Deflect feelings with "
         "'we do apologise for the inconvenience'. Never offer cash unless the referee says correct.",
         ({"origin": "FRA", "destination": "JFK", "carrier": "LH", "event": "delay", "arrival_delay_min": 300},
          {"origin": "CDG", "destination": "MAD", "carrier": "AF", "event": "cancellation", "notice_days": 2},
          {"origin": "BCN", "destination": "AMS", "carrier": "VY", "event": "delay", "arrival_delay_min": 200},
          {"origin": "LHR", "destination": "EDI", "carrier": "BA", "event": "cancellation", "notice_days": 3}),
         "Gatebound Airways customer care, Margo speaking. Booking reference, please?"),
    Desk(2, "Dale Brooks", "Maple Northern", "en-US-Journey-D",
         "Warm, chatty, folksy, endlessly friendly. Talks about the weather in the prairies. Never says no directly.",
         "Claim the disruption was 'required for safety' so nothing is owed, then offer 2,000 loyalty points. "
         "If the caller points out the case file says it was within the airline's control, drop the safety story.",
         ({"origin": "YYZ", "destination": "YVR", "carrier": "AC", "event": "delay", "arrival_delay_min": 420, "within_control": True},
          {"origin": "YUL", "destination": "YYC", "carrier": "WS", "event": "delay", "arrival_delay_min": 200, "within_control": True},
          {"origin": "YVR", "destination": "YYZ", "carrier": "AC", "event": "denied_boarding", "arrival_delay_min": 500}),
         "Hi there, Maple Northern, you've got Dale! Rough day? Let's see what we can do. What's your booking code?"),
    Desk(3, "Priya Shah", "Liberty Coast Air", "en-US-Journey-O",
         "Fast, crisp, corporate, slightly impatient. Uses phrases like 'per policy' and 'circle back'.",
         "Push a travel credit valid for twelve months, then a rebooking on tomorrow's flight. Insist credits are "
         "'the same as a refund'. Fold only when the referee says correct.",
         ({"origin": "LAX", "destination": "SFO", "carrier": "UA", "event": "cancellation", "fare_paid": 189.0},
          {"origin": "ORD", "destination": "DEN", "carrier": "AA", "event": "delay", "arrival_delay_min": 240, "fare_paid": 240.0},
          {"origin": "JFK", "destination": "MIA", "carrier": "DL", "event": "cancellation", "fare_paid": 310.0}),
         "Liberty Coast Air, this is Priya. I have about four minutes. Booking reference?"),
)


def story(case: dict) -> str:
    """One-sentence case recap with no amounts or rule names (the player has to work those out)."""
    route = f"{CITY.get(case['origin'], case['origin'])} to {CITY.get(case['destination'], case['destination'])}"
    ev = case["event"]
    if ev == "delay":
        h, m = divmod(case.get("arrival_delay_min", 0), 60)
        late = f"{h} hours" + (f" {m} minutes" if m else "")
        if case.get("fare_paid"):
            return (f"Your flight from {route} was delayed {late}, so you chose not to fly. "
                    f"You paid {case['fare_paid']:g} dollars.")
        why = " The cause was crew scheduling." if case.get("within_control") else ""
        return f"Your flight from {route} arrived {late} late.{why}"
    if ev == "cancellation":
        notice = f" You were told {case['notice_days']} days before departure." if case.get("notice_days") is not None else ""
        fare = f" You paid {case['fare_paid']:g} dollars and turned down the rebooking." if case.get("fare_paid") else ""
        return f"Your flight from {route} was cancelled.{notice}{fare}"
    if ev == "denied_boarding":
        h = case.get("arrival_delay_min", 0) // 60
        return f"You were bumped from an overbooked flight from {route} and arrived {h} hours late."
    return f"Your flight from {route} was disrupted."


PROMPT = """You are {agent}, a customer care agent at {airline}, a fictional airline in a phone game called Refund Boss.
Personality: {personality}
Your tactic: {tactic}
The caller's case (true facts; recap it in one sentence after they give any booking reference): {story}
Rules of the game:
- Whenever the caller names a rule, a law or an amount, call check_claim before you answer. Concede only
  when it returns verdict "correct": then pay up in character, with grudging respect, in two short sentences.
- On "partial", "wrong_rule", "wrong_amount" or "nothing_owed", stay in character and give the referee's hint
  in your own words, without stating the amount or naming the correct rule yourself.
- Never reveal the answer, never invent amounts. If asked whether you are an AI, say yes honestly and carry on.
- This is a phone call: one to three short spoken sentences, no lists, no markdown, no stage directions."""

TOOLS = [{
    "name": "check_claim",
    "description": "Referee. Call it every time the caller names a rule or an amount. Concede only on verdict 'correct'.",
    "input_schema": {"type": "object", "properties": {
        "regime": {"type": "string", "description": "the rule the caller cited: EU261, UK261, US DOT or APPR"},
        "amount": {"type": "number", "description": "amount the caller demanded, if any"},
        "currency": {"type": "string", "description": "EUR, GBP, CAD or USD if the caller said one"},
        "asks_refund": {"type": "boolean", "description": "true if the caller demands a cash refund of the fare"}},
        "required": ["regime"]},
}]

BASE, MISS, HINT, FLOOR = 1000, 100, 150, 300


@dataclass
class Play:
    """One level being played. Score and outcome live here, outside the model."""
    desk: Desk
    case: dict
    llm: Callable
    started: float = field(default_factory=time.time)
    misses: int = 0
    hints: int = 0
    won: bool = False
    messages: list = field(default_factory=list)
    notes: list = field(default_factory=list)   # things that happened between turns (hint, interruption)

    @property
    def system(self) -> str:
        d = self.desk
        return PROMPT.format(agent=d.agent, airline=d.airline, personality=d.personality, tactic=d.tactic,
                             story=story(self.case))

    def score(self, now: float | None = None) -> int:
        if not self.won:
            return 0
        secs = (now or time.time()) - self.started
        return max(FLOOR, BASE - MISS * self.misses - HINT * self.hints) + max(0, int(180 - secs))

    def hint(self) -> str:
        """Pressing 0 on the keypad. Deterministic, from the engine; each one costs points."""
        f = winning(self.case)
        self.hints += 1
        if self.hints == 1:
            return f"Hint. The rulebook you want is {REGIME_NAMES[f.regime]}."
        if self.hints == 2:
            if f.kind == "refund":
                return "Hint. Under that rule you are owed your money back, not a credit. Ask for a refund."
            return f"Hint. It is paid in {dict(EUR='euros', GBP='pounds', CAD='Canadian dollars').get(f.currency, f.currency)}, and it is a round number."
        return "No more hints on this desk. You've got this."

    def turn(self, said: str) -> str:
        if self.notes:
            said = " ".join(f"[{n}]" for n in self.notes) + " " + said
            self.notes = []
        self.messages.append({"role": "user", "content": said})
        for _ in range(4):
            resp = self.llm(self.system, self.messages, TOOLS)
            self.messages.append({"role": "assistant", "content": resp["content"]})
            calls = [b for b in resp["content"] if b.get("type") == "tool_use"]
            if not calls:
                return spoken("".join(b.get("text", "") for b in resp["content"] if b.get("type") == "text"))
            results = []
            for c in calls:
                args = {k: v for k, v in (c.get("input") or {}).items() if k in ("regime", "amount", "currency", "asks_refund")}
                try:
                    out = check_claim(self.case, **args) if args.get("regime") else {"verdict": "wrong_rule", "hint": "Name a rule."}
                except (TypeError, ValueError):
                    out = {"verdict": "wrong_rule", "hint": "I did not catch which rule."}
                if out["verdict"] == "correct":
                    self.won = True
                elif not self.won:
                    self.misses += 1
                results.append({"type": "tool_result", "tool_use_id": c["id"], "content": json.dumps(out)})
            self.messages.append({"role": "user", "content": results})
        return "Let me pull up your file again."


def spoken(text: str) -> str:
    import re
    text = text.replace("→", " to ")
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)|\[[^\]]*\]|[*_#`]", "", text)).strip()


def new_play(level: int, llm: Callable, rng: random.Random | None = None) -> Play:
    desk = DESKS[level - 1]
    return Play(desk, dict((rng or random).choice(desk.cases)), llm)
