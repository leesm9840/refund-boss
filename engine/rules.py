"""Deterministic flight-disruption entitlement engine.

The LLM never computes amounts. It collects facts and calls `assess()`.
Every result line carries the legal source it rests on.

Scope of this version (v0, 2026-12-19):
- US DOT automatic refund (14 CFR 260.2 definitions)
- EU Regulation 261/2004 compensation (Art. 3 scope, Art. 5 cancellation notice,
  Art. 7 amounts and 50% reduction; 3-hour arrival delay rule from CJEU Sturgeon C-402/07)
- UK retained Regulation 261/2004 (UK261) with GBP amounts
- Canada Air Passenger Protection Regulations SOR/2019-150 (delay/cancellation, denied boarding)

Regulation (EU) 2026/2202 amends 261/2004 but applies only from 23 October 2027 and keeps the 250/400/600 euro
amounts and the 3-hour threshold, so flights before that date use the rules below.

Not modelled yet: care/assistance (meals, hotels), baggage, codeshare edge cases.
"""
from __future__ import annotations

import csv
import math
import os
from dataclasses import dataclass, field
from typing import Optional

_DATA = os.path.join(os.path.dirname(__file__), "..", "data", "airports_iata.csv")

# EU member states + EEA (IS, LI, NO) + Switzerland, which apply Regulation 261/2004 by agreement.
EU261_COUNTRIES = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV",
    "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE",
    "IS", "LI", "NO", "CH",
}

# Carrier home "region" for scope tests. Extend as needed; unknown carriers -> None.
CARRIER_REGION = {
    # EU/EEA/CH
    "LH": "EU", "AF": "EU", "KL": "EU", "IB": "EU", "AZ": "EU", "SK": "EU", "AY": "EU", "LX": "EU",
    "OS": "EU", "SN": "EU", "TP": "EU", "FR": "EU", "U2": "EU", "W6": "EU", "VY": "EU", "EI": "EU",
    "DY": "EU", "LO": "EU", "A3": "EU", "EW": "EU", "EC": "EU",
    # UK
    "BA": "UK", "VS": "UK", "LS": "UK", "BY": "UK", "LM": "UK",
    # Canada (large)
    "AC": "CA", "WS": "CA", "PD": "CA", "TS": "CA", "F8": "CA",
    # US
    "AA": "US", "DL": "US", "UA": "US", "WN": "US", "B6": "US", "AS": "US", "NK": "US", "F9": "US",
    # Korea
    "KE": "KR", "OZ": "KR", "7C": "KR", "LJ": "KR", "TW": "KR",
}

# APPR "large carrier": at least 2 million passengers worldwide in each of the two preceding years.
APPR_LARGE = {"AC", "WS", "PD", "TS", "F8", "AA", "DL", "UA", "WN", "B6", "AS", "LH", "AF", "KL",
              "BA", "VS", "KE", "OZ", "IB", "LX", "SK"}


@dataclass
class Airport:
    iata: str
    name: str
    lat: float
    lon: float
    country: str
    city: str


_AIRPORTS: dict[str, Airport] = {}


def airport(code: str) -> Airport:
    if not _AIRPORTS:
        with open(_DATA, encoding="utf8") as f:
            for r in csv.DictReader(f):
                _AIRPORTS.setdefault(r["iata"], Airport(r["iata"], r["name"], float(r["lat"]), float(r["lon"]), r["country"], r["city"]))
    a = _AIRPORTS.get(code.upper())
    if not a:
        raise KeyError(f"unknown airport code {code}")
    return a


def great_circle_km(a: str, b: str) -> float:
    """Great-circle distance (haversine, mean Earth radius 6371.0 km), the method used in practice for Art. 7."""
    p, q = airport(a), airport(b)
    la1, lo1, la2, lo2 = map(math.radians, (p.lat, p.lon, q.lat, q.lon))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


@dataclass
class Trip:
    origin: str                      # first departure airport of the booking (IATA)
    destination: str                 # final destination (IATA)
    carrier: str                     # operating carrier IATA code of the disrupted flight
    event: str                       # "delay" | "cancellation" | "denied_boarding" | "schedule_change"
    arrival_delay_min: int = 0       # delay at final destination, minutes
    departure_shift_min: int = 0     # how much earlier (+) the new departure is, for schedule changes
    notice_days: Optional[int] = None  # days of notice before departure (cancellation / schedule change)
    rerouted: bool = False           # passenger accepted re-routing offered by the airline
    reroute_depart_early_min: int = 0  # for cancellations: re-route leaves this many minutes before original
    accepted_alternative: bool = False  # DOT: passenger accepted rebooking/voucher instead of refund
    extraordinary: Optional[bool] = None  # airline claims extraordinary circumstances (EU/UK)
    within_control: Optional[bool] = None  # APPR category: within carrier control and not required for safety
    voluntary: bool = False          # denied boarding: passenger volunteered
    fare_paid: Optional[float] = None
    currency: str = ""


@dataclass
class Finding:
    regime: str
    applies: bool = False
    kind: str = ""          # "compensation" | "refund" | "none"
    amount: Optional[float] = None
    currency: str = ""
    reasons: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)


def _region(country: str) -> str:
    if country in EU261_COUNTRIES:
        return "EU"
    if country == "GB":
        return "UK"
    return country


# ---------------------------------------------------------------- EU261 / UK261

def _eu_band(km: float, intra: bool) -> int:
    if km <= 1500:
        return 1
    if intra or km <= 3500:
        return 2
    return 3


def _refund_right(trip: Trip) -> bool:
    """Art. 8(1)(a) refund: cancellation (or denied boarding) the passenger did not replace with re-routing,
    or a delay of 5 h or more (Art. 6(1)(iii))."""
    if trip.event in ("cancellation", "denied_boarding"):
        return not trip.rerouted
    return trip.event == "delay" and trip.arrival_delay_min >= 300


def _eu_refund(f: Finding, trip: Trip, cur: str) -> Finding:
    f.kind, f.currency = "refund", trip.currency or cur
    f.amount = trip.fare_paid
    f.reasons.append("you can still choose a full refund of the ticket instead of travelling")
    f.sources.append("Art. 8(1)(a)" + (" with Art. 6(1)(iii)" if trip.event == "delay" else ""))
    return f


def _eu_like(trip: Trip, regime: str) -> Finding:
    o, d = airport(trip.origin), airport(trip.destination)
    ro, rd = _region(o.country), _region(d.country)
    carrier = CARRIER_REGION.get(trip.carrier.upper())
    if regime == "EU261":
        amounts, cur = {1: 250, 2: 400, 3: 600}, "EUR"
        src_scope = "Regulation (EC) 261/2004 Art. 3(1)"
        in_scope = ro == "EU" or (rd == "EU" and carrier == "EU")
        intra = ro == "EU" and rd == "EU"
        src_amt = "Regulation (EC) 261/2004 Art. 7(1)"
    else:
        amounts, cur = {1: 220, 2: 350, 3: 520}, "GBP"
        src_scope = "UK Regulation 261/2004 (retained) Art. 3(1)"
        in_scope = ro == "UK" or (rd == "UK" and carrier in ("UK", "EU")) or (rd == "EU" and carrier == "UK")
        intra = False
        src_amt = "UK Regulation 261/2004 (retained) Art. 7(1)"
    f = Finding(regime=regime, applies=in_scope)
    if not in_scope:
        f.reasons.append(f"{trip.origin}->{trip.destination} on {trip.carrier} is outside {regime} scope")
        f.sources.append(src_scope)
        return f
    km = great_circle_km(trip.origin, trip.destination)
    band = _eu_band(km, intra)
    full = amounts[band]
    f.sources += [src_scope, src_amt]
    f.reasons.append(f"distance {km:.0f} km -> band {band} ({'intra-EU ' if intra else ''}{full} {cur})")
    if trip.extraordinary:
        f.reasons.append("airline cites extraordinary circumstances: no compensation if it can prove them")
        f.sources.append("Art. 5(3)")
        f.caveats.append("The burden of proof is on the airline; ask for the specific cause in writing.")
        if _refund_right(trip):
            return _eu_refund(f, trip, cur)
        f.kind, f.amount, f.currency = "none", 0, cur
        return f
    reduce_limit = {1: 120, 2: 180, 3: 240}[band]  # Art. 7(2): 2h / 3h / 4h
    if trip.event == "delay":
        if trip.arrival_delay_min < 180:
            f.kind, f.amount, f.currency = "none", 0, cur
            f.reasons.append(f"arrival delay {trip.arrival_delay_min} min < 3 h: no compensation")
            f.sources.append("CJEU C-402/07 Sturgeon (3-hour rule)")
            return f
        amt = full
        if band == 3 and trip.arrival_delay_min < 240:
            amt = full / 2
            f.reasons.append("long-haul delay of 3-4 h: compensation may be halved")
            f.sources.append("Art. 7(2)(c) as applied in Sturgeon")
        else:
            f.sources.append("CJEU C-402/07 Sturgeon (3-hour rule)")
        f.kind, f.amount, f.currency = "compensation", amt, cur
        f.reasons.append(f"arrival delay {trip.arrival_delay_min} min >= 3 h")
        return f
    if trip.event == "cancellation":
        n = trip.notice_days
        if n is not None and n >= 14:
            f.reasons.append(f"informed {n} days before departure (>= 14): no compensation")
            f.sources.append("Art. 5(1)(c)(i)")
            if _refund_right(trip):
                return _eu_refund(f, trip, cur)
            f.kind, f.amount, f.currency = "none", 0, cur
            return f
        if n is not None and trip.rerouted:
            early, late = trip.reroute_depart_early_min, trip.arrival_delay_min
            if 7 <= n <= 13 and early <= 120 and late < 240:
                f.kind, f.amount, f.currency = "none", 0, cur
                f.reasons.append("informed 7-13 days ahead and re-routed within 2 h earlier / under 4 h later")
                f.sources.append("Art. 5(1)(c)(ii)")
                return f
            if n < 7 and early <= 60 and late < 120:
                f.kind, f.amount, f.currency = "none", 0, cur
                f.reasons.append("informed under 7 days ahead and re-routed within 1 h earlier / under 2 h later")
                f.sources.append("Art. 5(1)(c)(iii)")
                return f
        amt = full
        if trip.rerouted and trip.arrival_delay_min <= reduce_limit:
            amt = full / 2
            f.reasons.append(f"re-routed and arrived within {reduce_limit // 60} h of schedule: airline may halve")
            f.sources.append("Art. 7(2)")
        f.kind, f.amount, f.currency = "compensation", amt, cur
        f.sources.append("Art. 5(1)(c)")
        if n is None:
            f.caveats.append("Assumed notice under 14 days; confirm when the airline told you.")
        return f
    if trip.event == "denied_boarding":
        if trip.voluntary:
            f.kind, f.amount, f.currency = "none", 0, cur
            f.reasons.append("volunteers get the benefits they agree with the airline, not fixed compensation")
            f.sources.append("Art. 4(1)")
            return f
        amt = full
        if trip.rerouted and trip.arrival_delay_min <= reduce_limit:
            amt = full / 2
            f.sources.append("Art. 7(2)")
        f.kind, f.amount, f.currency = "compensation", amt, cur
        f.sources.append("Art. 4(3)")
        return f
    f.kind, f.amount, f.currency = "none", 0, cur
    f.reasons.append(f"event '{trip.event}' not covered by {regime} compensation in this version")
    return f


# ---------------------------------------------------------------- US DOT refund

def _dot(trip: Trip) -> Finding:
    o, d = airport(trip.origin), airport(trip.destination)
    f = Finding(regime="US_DOT")
    f.applies = o.country == "US" or d.country == "US"
    src = "14 CFR 260.2 'significantly delayed or changed flight'"
    if not f.applies:
        f.reasons.append("no US airport in the itinerary")
        return f
    domestic = o.country == "US" and d.country == "US"
    limit = 180 if domestic else 360
    sig = False
    if trip.event == "cancellation":
        sig = True
        f.reasons.append("flight cancelled by the carrier")
        f.sources.append("14 CFR 260.2 'cancelled flight'")
    elif trip.arrival_delay_min >= limit:
        sig = True
        f.reasons.append(f"arrival {trip.arrival_delay_min} min late >= {limit // 60} h ({'domestic' if domestic else 'international'})")
        f.sources.append(src)
    elif trip.departure_shift_min >= limit:
        sig = True
        f.reasons.append(f"departure moved {trip.departure_shift_min} min earlier >= {limit // 60} h")
        f.sources.append(src)
    if not sig:
        f.kind = "none"
        f.reasons.append(f"change below the {limit // 60} h threshold: no automatic refund")
        f.sources.append(src)
        return f
    if trip.accepted_alternative or (trip.event == "cancellation" and trip.rerouted):
        f.kind = "none"
        f.reasons.append("you accepted the alternative flight or credit, so no automatic refund")
        f.sources.append("14 CFR 260.2 'automatic refund'")
        return f
    f.kind = "refund"
    f.amount, f.currency = trip.fare_paid, trip.currency or "USD"
    f.reasons.append("decline the alternative and you are owed a full refund of the fare and fees, automatically")
    f.sources.append("14 CFR 260.2 'automatic refund', 'prompt refund' (7 business days card / 20 days other)")
    f.caveats.append("The US gives refunds, not fixed cash compensation, for delays.")
    return f


# ---------------------------------------------------------------- Canada APPR

def _appr(trip: Trip) -> Finding:
    o, d = airport(trip.origin), airport(trip.destination)
    f = Finding(regime="CA_APPR", currency="CAD")
    f.applies = "CA" in (o.country, d.country)
    if not f.applies:
        f.reasons.append("no Canadian airport in the itinerary")
        return f
    large = trip.carrier.upper() in APPR_LARGE
    f.sources.append("SOR/2019-150 (Air Passenger Protection Regulations)")
    h = trip.arrival_delay_min / 60
    if trip.event == "denied_boarding" and not trip.voluntary and trip.within_control is not False:
        amt = 900 if h < 6 else 1800 if h < 9 else 2400
        f.kind, f.amount = "compensation", amt
        f.reasons.append(f"involuntary denied boarding, arrival {h:.1f} h late")
        return f
    if trip.event in ("delay", "cancellation"):
        if trip.within_control is not True:
            f.kind, f.amount = "none", 0
            f.reasons.append("compensation only for disruptions within the carrier's control and not required for safety")
            f.caveats.append("Ask the airline which APPR category it assigned and why.")
            return f
        if trip.notice_days is not None and trip.notice_days > 14:
            f.kind, f.amount = "none", 0
            f.reasons.append("notified more than 14 days before departure")
            return f
        if h < 3:
            f.kind, f.amount = "none", 0
            f.reasons.append(f"arrival delay {h:.1f} h < 3 h")
            return f
        table = (400, 700, 1000) if large else (125, 250, 500)
        amt = table[0] if h < 6 else table[1] if h < 9 else table[2]
        f.kind, f.amount = "compensation", amt
        f.reasons.append(f"{'large' if large else 'small'} carrier, arrival {h:.1f} h late")
        return f
    f.kind, f.amount = "none", 0
    return f


# Approximate EUR value of one unit, used ONLY to order findings in different currencies.
# Not used for any amount the passenger is told. Rates are rough and dated (set 2026-12-19).
APPROX_EUR = {"EUR": 1.0, "GBP": 1.17, "USD": 0.92, "CAD": 0.66}


def _value_eur(x: Finding) -> float:
    return (x.amount or 0) * APPROX_EUR.get(x.currency or "EUR", 1.0)


def assess(trip: Trip) -> list[Finding]:
    """All regimes that apply, strongest first. Passengers cannot always stack them; see caveats."""
    out = [_eu_like(trip, "EU261"), _eu_like(trip, "UK261"), _dot(trip), _appr(trip)]
    out = [x for x in out if x.applies]
    # Rank by value; a refund always outranks "nothing owed" even when its amount is unknown.
    out.sort(key=lambda x: (x.kind == "none", -_value_eur(x), {"compensation": 0, "refund": 1}.get(x.kind, 2)))
    return out


def speakable(findings: list[Finding]) -> str:
    """Short, phone-friendly summary for the voice layer. Numbers come only from the engine."""
    if not findings:
        return "None of the passenger-rights rules I know covers this route."
    parts = []
    for x in findings:
        if x.kind == "compensation" and x.amount:
            amt = f"{x.amount:g} {x.currency}"
            parts.append(f"Under {x.regime.replace('_', ' ')}, you are owed {amt} in compensation ({x.sources[-1]}).")
        elif x.kind == "refund":
            amt = f" of {x.amount:g} {x.currency}" if x.amount else ""
            parts.append(f"Under US DOT rules, you are owed a full refund{amt} if you decline the rebooking.")
        else:
            parts.append(f"Under {x.regime.replace('_', ' ')}, nothing is owed: {x.reasons[-1]}.")
    return " ".join(parts)
