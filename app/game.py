"""Refund Boss: a phone game with three airline desk agents who only pay up when you quote the right rule.

The language model plays the characters and nothing else. `listen.hear` reads the claim from the caller's own
words, `check_claim` judges it with the rules engine in engine/rules.py, and only then does the model get a
verdict to act out. Winning, losing, mood, score and hints are all computed here. If the model is slow, down or
says something it should not, a written line for that character is spoken instead, so the call never stalls.
"""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterator

from app.listen import digits, hear
from engine.rules import Trip, assess, great_circle_km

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
        near = {"EU261": "UK261", "UK261": "EU261"}.get(key or "")
        if near in found:
            return {"verdict": "wrong_rule", "hint": "Close. There is a twin of that rule on the other side of the Channel, and that twin covers this flight."}
        return {"verdict": "wrong_rule", "hint": "That rule does not cover this flight. Think about where it took off and landed."}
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
    again: str            # greeting for a caller this agent has met before
    lines: dict           # written lines, spoken when the model is slow, down or off script


DESKS = (
    Desk(1, "Margo Reyes", "Gatebound Airways", "en-US-Chirp3-HD-Kore",
         "Polite, dry, stubborn, a little theatrical. Thirty years on the desk and proud of her voucher record.",
         "Offer a 50 dollar travel voucher first, then 'a goodwill gesture' of 100. Deflect feelings with "
         "'we do apologise for the inconvenience'. Never offer cash unless the referee says correct.",
         ({"origin": "FRA", "destination": "JFK", "carrier": "LH", "event": "delay", "arrival_delay_min": 300},
          {"origin": "CDG", "destination": "MAD", "carrier": "AF", "event": "cancellation", "notice_days": 2},
          {"origin": "BCN", "destination": "AMS", "carrier": "VY", "event": "delay", "arrival_delay_min": 200},
          {"origin": "LHR", "destination": "EDI", "carrier": "BA", "event": "cancellation", "notice_days": 3}),
         "Gatebound Airways customer care, Margo speaking. Booking reference, please?",
         "Gatebound Airways, Margo speaking. Oh. It's you again. I have fresh vouchers.",
         {'chat': 'I do apologise for the inconvenience. I can offer you a lovely fifty dollar voucher.',
          'no_rule': 'A number. How bold. And which rule, exactly, says I owe you that?',
          'partial': 'Hm. You have read something. Go on then, how much?',
          'partial_refund': 'That is the right book, dear. But what are you actually asking me for?',
          'currency': "Right book, wrong money. We don't pay in that.",
          'wrong_rule': "Wrong book, I'm afraid. Mine is a different shelf.",
          'high': 'Oh, I admire the ambition. Too high.',
          'low': 'Too low. I would almost let you have it.',
          'offer': 'So you will accept the voucher, final answer? Say yes and we are done.',
          'settled': 'Wonderful. One voucher, valid on alternate Tuesdays. My record stands.',
          'correct': 'Thirty years, and nobody quotes it properly. Fine. {money}, in cash. Well played.',
          'silent': 'Hello? Shall I put you down for the voucher?'}),
    Desk(2, "Dale Brooks", "Maple Northern", "en-US-Chirp3-HD-Puck",
         "Warm, chatty, folksy, endlessly friendly. Talks about the weather in the prairies. Never says no directly.",
         "Claim the disruption was 'required for safety' so nothing is owed, then offer 2,000 loyalty points. "
         "If the caller points out the case file says it was within the airline's control, drop the safety story.",
         ({"origin": "YYZ", "destination": "YVR", "carrier": "AC", "event": "delay", "arrival_delay_min": 420, "within_control": True},
          {"origin": "YUL", "destination": "YYC", "carrier": "WS", "event": "delay", "arrival_delay_min": 200, "within_control": True},
          {"origin": "YVR", "destination": "YYZ", "carrier": "AC", "event": "denied_boarding", "arrival_delay_min": 500}),
         "Hi there, Maple Northern, you've got Dale! Rough day? Let's see what we can do. What's your booking code?",
         "Maple Northern, you've got Dale! Hey, I know that voice! Good to have you back, friend.",
         {'chat': 'Oh jeez, I hear ya. Thing is, that was required for safety. How about two thousand points?',
          'no_rule': "That's a nice round number, friend. Which rule would that be under, now?",
          'partial': "Well now, that's the right rulebook. So what number are we talking?",
          'partial_refund': "Right rulebook, friend. What is it you're after, exactly?",
          'currency': "Right rulebook, but we'd pay that in our own money up here.",
          'wrong_rule': "Aw, that one's a fine rule, but it doesn't reach this flight.",
          'high': "Whoa there, that's a bit rich. Come down a little.",
          'low': "Shoot, you're being kind. It's more than that, between us.",
          'offer': "So we're shaking on the points, then? Just say yes and I'll pop them on.",
          'settled': 'Beauty! Two thousand points, good for almost half a toaster. You take care now!',
          'correct': "Well, you got me fair and square, eh. {money}, on its way. My manager's gonna need a coffee.",
          'silent': 'You still with me, friend? I can do those points right now.'}),
    Desk(3, "Priya Shah", "Liberty Coast Air", "en-US-Chirp3-HD-Zephyr",
         "Fast, crisp, corporate, slightly impatient. Uses phrases like 'per policy' and 'circle back'.",
         "Push a travel credit valid for twelve months, then a rebooking on tomorrow's flight. Insist credits are "
         "'the same as a refund'. Fold only when the referee says correct.",
         ({"origin": "LAX", "destination": "SFO", "carrier": "UA", "event": "cancellation", "fare_paid": 189.0},
          {"origin": "ORD", "destination": "DEN", "carrier": "AA", "event": "delay", "arrival_delay_min": 240, "fare_paid": 240.0},
          {"origin": "JFK", "destination": "MIA", "carrier": "DL", "event": "cancellation", "fare_paid": 310.0}),
         "Liberty Coast Air, this is Priya. I have about four minutes. Booking reference?",
         'Liberty Coast Air, Priya. You again. Three minutes this time.',
         {'chat': 'Per policy, I can issue a travel credit, valid twelve months. Same as a refund.',
          'no_rule': 'I need a rule, not a feeling. Which regulation are you citing?',
          'partial': 'Correct regulation. And your ask is what, precisely?',
          'partial_refund': "Correct regulation. So you'll take the credit, or are you asking for something else?",
          'currency': 'Right rule, wrong currency. Try again.',
          'wrong_rule': "That regulation doesn't apply to this itinerary. Let's circle back.",
          'high': "That's above what the rule supports.",
          'low': "That's below what the rule supports. Interesting negotiation style.",
          'offer': 'Confirming you accept the travel credit as full settlement. Yes or no?',
          'settled': 'Great. Credit issued, expires in twelve months, blackout dates apply. Next caller.',
          'correct': 'Fine. {money}, back to your original payment method, seven business days. We are not circling back.',
          'silent': "I'm still on the clock. Are you there?"}),
)


# Further written lines, so that a character without a model does not say the same sentence twice in a row.
MORE_LINES = {
    1: {'chat': ('I hear you, I truly do. The voucher comes in a very nice envelope.', 'Thirty years on this desk, and the voucher has never let me down.'),
        'no_rule': ('Everyone wants a number. Hardly anyone brings a rule. Which one is yours?', 'And who says so, dear? Give me the name of the rule.'),
        'partial': ('So you did your reading. And what does it say I owe you?',),
        'wrong_rule': ('A good book, that one. Not for this flight, though.',),
        'high': ('Still too rich for my blood. Lower.',),
        'low': ('You are underselling yourself, dear. Higher.',)},
    2: {'chat': ("Weather's something else today, eh? So, about those two thousand points.", 'I sure do feel for ya. Points never expire, you know. Well, mostly.'),
        'no_rule': ("Happy to look it up, friend. What's the rule called?", "I'd need the name of a rule for that one. Got one handy?"),
        'partial': ("Yep, that's the book on my desk too. What's the number in there?",),
        'wrong_rule': ('Good rule, wrong neighbourhood. Think about where you were flying.',),
        'high': ('Easy there, friend. Still a touch high.',),
        'low': ('Aw, aim a little higher than that.',)},
    3: {'chat': ('Noted. The credit is still the fastest option on my screen.', 'I have a queue. Credit, or do you have a regulation for me?'),
        'no_rule': ('Citation needed. Which rule?', 'Without a regulation this is a conversation, not a claim.'),
        'partial': ('Yes, that one applies. State your request.',),
        'partial_refund': ('That rule applies. State exactly what you want back.',),
        'wrong_rule': ('Different jurisdiction. Next attempt.',),
        'high': ('Still above the figure.',),
        'low': ('Still below the figure.',)},
}


# "Are you a real person?" is answered by the game itself, never by the model: some models say yes.
HONEST = {1: "No, dear, I am an AI, playing Margo. The voucher record is all mine, though.",
          2: "Ha, nope, I'm an AI, friend, playing a fella called Dale.",
          3: "I am an AI, playing Priya. Per policy, I say so when asked."}
ASKS_IF_AI = re.compile(r"\b(?:are you|you're|you are|you|is this|am i (?:talking|speaking) (?:to|with)|this is)\b[^.?!]{0,25}?"
                        r"\b(?:(?:real|actual|live|human) (?:person|human|being|agent)|human|robot|bot|a\.?i\.?|artificial|machine|computer|chatbot|recording)\b", re.I)
SAYS_HUMAN = re.compile(r"\b(?:i'?m|i am|talking to|speaking (?:to|with)|yes,?|as) (?:(?!an? ai\b|not\b)\w+ ){0,3}?(?:real|actual|live|human)\b(?! (?:deal|money|shame|problem|issue|stickler))"
                        r"|\bhuman to human\b|\b(?:i'?m|i am) (?:not|no) (?:an? )?(?:ai|a\.i\.|robot|bot|machine|computer)\b", re.I)


DENIES = re.compile(r"\b(?:does ?n[o']t|do ?n[o']t|won't|will not|can't|cannot) (?:\w+ )?(?:apply|cover|reach)\b|\bnot (?:applicable|covered)\b|"
                    r"\bwrong (?:rule|book|rulebook|regulation|law)\b", re.I)
CONFIRMS = re.compile(r"\b(?:right|correct) (?:rule|book|rulebook|regulation|law)\b|\byou(?:'re| are) (?:absolutely |quite )?(?:right|correct)\b|\bthat (?:rule|one) (?:does )?appl(?:y|ies)\b", re.I)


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


MONEY = {"EUR": "euros", "GBP": "pounds", "CAD": "Canadian dollars", "USD": "dollars"}


def money(f) -> str:
    return f"{f.amount:g} {MONEY.get(f.currency, f.currency)}"


def lesson(case: dict) -> str:
    """What the caller should remember, said by the host after the desk. Every number comes from the engine."""
    f = winning(case)
    if f.regime in ("EU261", "UK261"):
        km = great_circle_km(case["origin"], case["destination"])
        size = "under fifteen hundred kilometres" if km <= 1500 else "up to thirty five hundred kilometres" if km <= 3500 else "over thirty five hundred kilometres"
        late = "four hours late or more" if km > 3500 else "three hours late or more"   # 3-4 h long-haul may be halved
        why = late if case["event"] == "delay" else "cancelled with less than two weeks' notice"
        side = "Europe's" if f.regime == "EU261" else "the UK's"
        return f"Remember this one. Under {side} regulation two six one, a flight {size}, {why}, is worth {money(f)}."
    if f.regime == "CA_APPR":
        if case["event"] == "denied_boarding":
            return f"Remember this one. In Canada, bumped off a full flight and six to nine hours late is worth {money(f)}."
        h = case["arrival_delay_min"] / 60
        size = "three to six" if h < 6 else "six to nine" if h < 9 else "nine or more"
        return (f"Remember this one. Under Canada's Air Passenger Protection Regulations, a large airline that causes a delay "
                f"of {size} hours owes you {money(f)}.")
    what = "cancels" if case["event"] == "cancellation" else "delays a domestic flight three hours or more"
    return f"Remember this one. If a US airline {what} and you don't travel, you can refuse the credit and get your money back."


PROMPT = """You are {agent}, a customer care agent at {airline}, a fictional airline in a phone game called Refund Boss.
Personality: {personality}
Your tactic: {tactic}
The caller's case (true facts, you have it on screen): {story}
{memory}
How the game works:
- A referee listens to the caller and writes you a line in [square brackets]. It is always right. Act it out in your own voice.
- You may only give in when the referee says CONCEDE. Until then keep offering your voucher, points or credit.
- Never name the rule that applies, never say the correct amount, never read the brackets aloud, never invent a law.
- React to what the caller actually said: tease them, dodge, get flustered. Your mood is in the brackets.
- If asked whether you are an AI, say yes honestly, then carry on in character. If the caller drifts off topic, one short
  in-character remark, then back to the case. If the caller sounds truly upset, be kind for a moment.
- This is a phone call. One or two short spoken sentences, thirty words at most. No lists, no markdown. Only words to be said aloud: never describe
  a sound or a gesture (no "chuckles", no asterisks)."""

MOODS = ("smug: nobody has got past you today", "a little less sure of yourself", "rattled: your voice gives you away",
         "cornered: one more good sentence and you will have to pay")
BASE, MISS, HINT, FLOOR = 1000, 100, 150, 300
GIVES_IN = re.compile(r"\b(?:you win|you got me|refund (?:is )?(?:approved|issued|processed|on its way)|i(?:'ll| will) (?:issue|process|approve|send|pay) "
                      r"(?:you )?(?:the|your|a) (?:full )?(?:refund|cash|money|compensation)|approved your refund)\b", re.I)


@dataclass
class Play:
    """One desk being played. Everything that counts lives here, outside the model."""
    desk: Desk
    case: dict
    llm: Callable                               # (system, messages) -> iterator of text pieces
    memory: str = ""                            # what this agent already knows about the caller
    started: float = field(default_factory=time.time)
    misses: int = 0
    hints: int = 0
    won: bool = False
    settled: bool = False                       # the caller took the voucher: desk lost
    regime: str = ""                            # the right rule, once the caller has named it
    offering: bool = False                      # the agent has asked "final answer?"
    mood: int = 0
    improvised: bool = False                    # the last line came from the model, not from the script
    log: list = field(default_factory=list)     # referee decisions, for the live board (never the caller's words)
    messages: list = field(default_factory=list)
    used: dict = field(default_factory=dict)    # how often each written line has been spoken
    notes: list = field(default_factory=list)   # things that happened between turns (hint, interruption)

    @property
    def system(self) -> str:
        d = self.desk
        return PROMPT.format(agent=d.agent, airline=d.airline, personality=d.personality, tactic=d.tactic,
                             story=story(self.case), memory=self.memory or "You have never spoken to this caller before.")

    @property
    def over(self) -> bool:
        return self.won or self.settled

    def score(self, now: float | None = None) -> int:
        if not self.won:
            return 0
        secs = (now or time.time()) - self.started
        return max(FLOOR, BASE - MISS * self.misses - HINT * self.hints) + max(0, int(180 - secs))

    def hint(self) -> str:
        """Pressing 0 on the keypad. From the engine; each one costs points, and the third always gets you there."""
        f = winning(self.case)
        self.hints += 1
        if self.hints == 1:
            return f"Hint. The rulebook you want is {REGIME_NAMES[f.regime]}. Say its name."
        if f.kind == "refund":
            if self.hints == 2:
                return "Hint. Under that rule you are owed your money back, not a credit. Ask for a refund."
            return "Last hint. Say this: under the Department of Transportation rule, I want a refund."
        if self.hints == 2:
            ladder = {"EU261": (250, 400, 600), "UK261": (220, 350, 520),
                      "CA_APPR": (900, 1800, 2400) if self.case["event"] == "denied_boarding" else (400, 700, 1000)}[f.regime]
            return f"Hint. It pays {ladder[0]}, {ladder[1]} or {ladder[2]} {MONEY[f.currency]}. The bigger the {'distance' if f.regime != 'CA_APPR' else 'delay'}, the bigger the number."
        return f"Last hint. Say this: under {REGIME_NAMES[f.regime]}, you owe me {money(f)}."

    # ---- the referee's part of a turn ----

    def judge(self, said: str) -> tuple[str, str]:
        """(line key, instruction for the actor). Updates misses, mood and outcome. No model involved."""
        h = hear(said, expecting_amount=bool(self.regime))
        if self.offering:
            self.offering = False
            if not h.claim and (h.yes or h.takes_offer) and not h.no:
                self.settled = True
                return "settled", "The caller took your offer. You win this desk. Gloat politely and say goodbye."
        if h.takes_offer and not h.amount:
            self.offering = True
            return "offer", "The caller seems ready to take your offer. Ask them to confirm: final answer, yes or no?"
        if not h.claim:
            return "chat", "No claim yet. Reply to what they said, dodge, and push your offer."
        regime = h.regime or self.regime
        if not regime:
            self._note("no rule named", h)
            return "no_rule", "They demand money but named no rule. Ask, in character, which rule says so."
        out = check_claim(self.case, regime, h.amount, h.currency, h.refund)
        v = out["verdict"]
        if v == "correct":
            self.won = True
            self._note("correct", h, regime)
            return "correct", f"CONCEDE. They are right. Pay {money(winning(self.case))} with grudging respect, in character. Two short sentences, eighteen words at most, the amount included."
        if v == "partial":
            new = not self.regime
            self.regime = regime
            self.mood = min(3, self.mood + (1 if new else 0))
            if "currency" in out["hint"]:
                self.misses += 1
                self._note("right rule, wrong currency", h, regime)
                return "currency", "Right rule, but they named the wrong currency. Tease them about it. Do not say the right one."
            self._note("right rule", h, regime)
            if winning(self.case).kind == "refund":
                return "partial_refund", "Right rule. It worries you. Do not say so; push the credit and ask what exactly they want."
            return "partial", "Right rule. It worries you. Ask what amount they think it is. Do not say the amount."
        self.misses += 1
        if v == "wrong_amount":
            high = "high" in out["hint"]
            self.regime = regime
            self.mood = min(3, max(self.mood, 1) + 1)
            self._note(f"right rule, too {'high' if high else 'low'}", h, regime)
            return ("high" if high else "low"), f"Right rule, but the amount is too {'high' if high else 'low'}. Let that slip, do not say the right amount."
        self._note("wrong rule", h, regime)
        self.mood = max(0, self.mood - 1)
        return "wrong_rule", "Wrong rule for this flight. Enjoy it. Clue you may give in your own words: " + out["hint"]

    def would_win(self, said: str) -> bool:
        """The same ruling as judge(), without touching the game. Used on words still arriving from the caller."""
        h = hear(said, expecting_amount=bool(self.regime))
        regime = h.regime or self.regime
        return bool(h.claim and regime and not h.takes_offer and
                    check_claim(self.case, regime, h.amount, h.currency, h.refund)["verdict"] == "correct")

    def _note(self, verdict: str, h, regime: str = "") -> None:
        claim = " ".join(x for x in (regime.replace("_", " "), f"{h.amount:g}" if h.amount else "", h.currency, "refund" if h.refund else "") if x)
        self.log.append({"at": time.time(), "verdict": verdict, "claim": claim})

    # ---- the actor's part ----

    def written(self, key: str) -> str:
        lines = (self.desk.lines[key], *MORE_LINES[self.desk.level].get(key, ()))
        n = self.used[key] = self.used.get(key, -1) + 1
        return lines[n % len(lines)].format(money=money(winning(self.case)))

    def _off_script(self, sentence: str, key: str, said: str) -> bool:
        """The actor gave in without the referee, leaked the answer, or claimed to be human."""
        if SAYS_HUMAN.search(sentence.replace("’", "'")):
            return True
        if key == "correct":
            return False
        plain = sentence.replace("’", "'")          # the caller must never be steered away from the right answer, or into a wrong one
        if (key.startswith("partial") or key in ("high", "low", "currency")) and DENIES.search(plain):
            return True
        if key == "wrong_rule" and CONFIRMS.search(plain):
            return True
        if GIVES_IN.search(sentence):
            return True
        f = winning(self.case)
        d = f" {digits(sentence)} "
        if f.kind == "compensation" and re.search(rf"(?<!\d){f.amount:g}(?!\d)", d) and f"{f.amount:g}" not in digits(said):
            return True
        named = hear(sentence).regime
        return named == f.regime and not self.regime

    def turn(self, said: str) -> Iterator[str]:
        """Yields the reply sentence by sentence, as soon as each sentence is known to be safe to say."""
        key, order = self.judge(said)
        extra = "".join(f" Also: {n}." for n in self.notes)
        self.notes = []
        self.messages.append({"role": "user", "content": f"{said}\n[Referee: {order} Your mood: {MOODS[self.mood]}.{extra}]"})
        out: list[str] = []
        self.improvised = False
        if ASKS_IF_AI.search(said.replace("’", "'")):
            out.append(HONEST[self.desk.level])
            yield out[0]
            if key == "chat":           # that was the whole question
                self.messages.append({"role": "assistant", "content": out[0]})
                return
        honest = len(out)
        # Free models have few turns a day, and the written ending is the better one: do not spend a turn on it.
        thrifty = key in ("correct", "settled") and getattr(self.llm, "on_free_model", lambda: False)()
        try:
            if thrifty:
                raise StopIteration
            for s in sentences(no_stage_directions(self.llm(self.system, self.messages))):
                s = spoken(s)
                if not s:
                    continue
                if self._off_script(s, key, said):
                    break
                out.append(s)
                self.improvised = True
                yield s
                if len(" ".join(out).split()) > 45:
                    break
        except StopIteration:
            pass
        except Exception as e:  # rate limit, timeout, network: the written line keeps the call going
            print("actor failed:", type(e).__name__, str(e)[:200], flush=True)
        if len(out) == honest:
            out.append(self.written(key))
            yield out[-1]
        self.messages.append({"role": "assistant", "content": " ".join(out)})

    def cut_off(self, heard: str) -> None:
        """The caller talked over the agent: keep only what was actually heard."""
        if self.messages and self.messages[-1]["role"] == "assistant":
            self.messages[-1]["content"] = (heard.strip() or "...") + " ..."
        self.notes.append("the caller just interrupted you mid-sentence, react to that")


def sentences(pieces) -> Iterator[str]:
    """Group streamed text into sentences, so speech can start before the reply is finished."""
    buf = ""
    for p in pieces:
        buf += p
        while True:
            m = re.search(r"(?<=[.!?])[\"'”’]?\s+(?=\S)", buf)
            if not m or len(buf[:m.start()].split()) < 2:
                break
            yield buf[:m.end()]
            buf = buf[m.end():]
    if buf.strip():
        yield buf


STAGE = (r"(?:sighs?|smirks?|chuckles?|laughs?|snorts?|scoffs?|gasps?|grins?|smiles?|pauses?|beat|typing|types|keyboard \w+|"
         r"clears? (?:her |his |my )?throat|tapping|taps|leans? in|whispers?|groans?|coughs?|sniffs?|hums?|gulps?|winces?|frowns?)")


def no_stage_directions(pieces) -> Iterator[str]:
    """Drops *sighs*, (typing) and [notes] from the stream, even when one spans several pieces or sentences.
    *Emphasis* keeps its words. A phone line would read all of it aloud."""
    close, held = "", ""
    for piece in pieces:
        out = ""
        for ch in piece:
            if close:
                if ch == close or len(held) > 80:
                    if close == "*" and not re.match(rf"\s*{STAGE}\b", held, re.I):
                        out += held
                    close, held = "", ""
                else:
                    held += ch
            elif ch in "*([":
                close = {"*": "*", "(": ")", "[": "]"}[ch]
            else:
                out += ch
        if out:
            yield out
    if held and close == "*":
        yield held


def spoken(text: str) -> str:
    text = re.sub(r"[*_#`]", "", text.replace("→", " to ").replace("—", ", "))
    text = re.sub(rf"^\s*(?:{STAGE}(?:[.,:;!…]+\s*|$))+", "", text, flags=re.I)      # the same without any stars
    text = re.sub(r"(?<=[a-z][.!?])(?=[A-Z][a-z])", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def new_play(level: int, llm: Callable, rng: random.Random | None = None, memory: str = "") -> Play:
    desk = DESKS[level - 1]
    return Play(desk, dict((rng or random).choice(desk.cases)), llm, memory)
