"""Listening: turn what the caller said into a claim, with plain code.

The referee works on the caller's own words. The language model never reports what was claimed, so it cannot
name a rule the caller did not name, and it needs one round trip per turn instead of two.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


def digits(text: str) -> str:
    """'Six hundred euros' -> '600 euros', 'one thousand eight hundred' -> '1800', 'two six one' -> '2 6 1'."""
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.lower().replace("’", "'"))
    s = re.sub(r"\ba (?=hundred|thousand)", "one ", s)
    s = re.sub(r"\b(\w+)-(\w+)\b", lambda m: f"{m[1]} {m[2]}" if m[1] in TENS and m[2] in UNITS else m[0], s)
    out: list[str] = []
    cur = total = None          # number being built

    def flush():
        nonlocal cur, total
        if cur is not None or total is not None:
            out.append(str((total or 0) + (cur or 0)))
        cur = total = None

    words = re.findall(r"\d+(?:\.\d+)?|[a-z']+|[^\sa-z0-9]", s)
    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if w in UNITS:
            n = UNITS[w]
            if cur is not None and not (cur % 100 == 0 and cur) and not (cur % 10 == 0 and cur % 100 >= 20 and n < 10):
                flush()
            cur = (cur or 0) + n
        elif w in TENS:
            if cur is not None and cur % 100 != 0:
                flush()
            cur = (cur or 0) + TENS[w]
        elif w == "hundred" and (cur is not None or (out and out[-1].isdigit())):
            if cur is None:
                cur = int(out.pop())
            cur *= 100
        elif w == "thousand" and (cur is not None or (out and out[-1].isdigit())):
            if cur is None:
                cur = int(out.pop())
            total, cur = cur * 1000, None
        elif w == "and" and (cur or total) and (nxt in UNITS or nxt in TENS):
            continue
        else:
            flush()
            out.append(w)
    flush()
    return " ".join(out)


@dataclass
class Heard:
    regime: str = ""        # EU261, UK261, CA_APPR, US_DOT
    amount: float | None = None
    currency: str = ""
    refund: bool = False    # asked for the money back
    takes_offer: bool = False   # says yes to the voucher, points or credit
    yes: bool = False
    no: bool = False

    @property
    def claim(self) -> bool:
        return bool(self.regime or self.amount or self.refund)


R261 = r"\b2\s*6\s*1\b|\b260\s?1\b|\b2\s*61\b"
RULE = r"(?:rule|rules|law|laws|regulation|regulations|directive|passenger rights|compensation|protection)"
OFFER = r"(?:voucher|credit|points|goodwill|gesture|coupon|offer|deal)"
NEG = r"(?:don't|do not|won't|will not|not|never|no|can't|cannot|refuse|instead of|rather than|keep your|without)"


def _regime(s: str) -> str:
    uk = re.search(r"\bu\s?\.?\s?k\b|\bbritish\b|\bunited kingdom\b|\bbritain\b", s)
    if re.search(R261, s):
        return "UK261" if uk else "EU261"
    if uk and re.search(RULE, s):
        return "UK261"
    if re.search(r"\ba\s?\.?\s?p\s?\.?\s?p\s?\.?\s?r\b|\ba double p r\b|air passenger protection|passenger protection", s) or \
            (re.search(r"\bcanad\w+\b", s) and re.search(RULE, s)):
        return "CA_APPR"
    if re.search(r"\bd\s?\.?\s?o\s?\.?\s?t\b|department of transport\w*|transportation department|\b14 c\s?f\s?r\b|\bautomatic refund\b", s):
        return "US_DOT"
    if re.search(r"\be\s?\.?\s?u\b|\beurope\w*\b", s) and re.search(RULE, s):
        return "EU261"
    return ""


def _currency(s: str) -> str:
    if re.search(r"€|\beuros?\b|\beur\b", s):
        return "EUR"
    if re.search(r"£|\bpounds?\b|\bgbp\b|\bsterling\b|\bquid\b", s):
        return "GBP"
    if re.search(r"canadian dollars?|\bcad\b", s):
        return "CAD"
    return "USD" if re.search(r"\bu\s?\.?\s?s\s?\.? dollars?|american dollars?|\busd\b", s) else ""


def _amount(s: str, expecting: bool) -> float | None:
    """The amount demanded. Rule numbers, hours, kilometres and booking codes are not amounts."""
    s = re.sub(R261 + r"|\b2004\b|\b2019\b|\b14 c\s?f\s?r( part)?( 260)?|\b260\b", " ", s)
    s = re.sub(r"\d+(?:\.\d+)?\s*(?:hours?|hrs?|minutes?|mins?|days?|months?|years?|km|kilomet\w+|miles?|percent|%|points?)\b", " ", s)
    s = re.sub(r"[$€£]\s*", " $", s)
    s = re.sub(r"\b([1-9]) ([2-9]\d)(?= (?:euros?|eur|pounds?|gbp|quid|canadian|cad|dollars?|bucks|usd)\b)", r"\1\2", s)     # "five twenty pounds"
    money = re.findall(r"\$(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:euros?|eur|pounds?|gbp|quid|sterling|canadian|cad|dollars?|bucks|usd|us dollars?)\b", s)
    if money:
        return float(next(x for x in money[-1] if x))
    if expecting or re.search(r"\b(?:owe|owes|owed|pay|want|give|demand|compensation|claim|make it|how about|is it)\b", s):
        plain = [float(x) for x in re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w])", s) if 100 <= float(x) <= 5000]
        if plain and not re.search(r"\b(?:booking|reference|confirmation|flight number)\b", s):
            return plain[-1]
    return None


def hear(text: str, expecting_amount: bool = False) -> Heard:
    s = digits(text)
    h = Heard(regime=_regime(s), currency=_currency(s))
    h.amount = _amount(s, expecting_amount or bool(h.regime))
    m = re.search(r"\brefund\w*|\bmoney back\b|\bcash back\b|\breimburs\w+|\b(?:full|my|the|get|the full) fare\b|\bback to my card\b", s)
    if m and not re.search(r"\b(?:don't|do not) (?:want|need) (?:a |my |the |any )?" + re.escape(m[0]), s):
        h.refund = True
    accept = re.search(r"\b(?:take|accept|have|give me|gimme|love|settle for|go with|happy with)\b[^.?!]{0,25}?\b" + OFFER, s) or \
        re.search(OFFER + r"[^.?!]{0,20}\b(?:sounds good|is fine|works|is great|will do)\b", s)
    h.takes_offer = bool(accept) and not re.search(r"\b" + NEG + r"\b", s) and not h.regime
    h.yes = bool(re.search(r"^\W*(?:yes|yeah|yep|yup|sure|okay|ok|fine|deal|correct|i do|absolutely|please do)\b", s))
    h.no = bool(re.search(r"\b(?:no|nope|nah|never|wait|absolutely not|not)\b", re.sub(r"\bwhy not\b|\bno problem\b", " ", s)))
    return h
