"""Play Refund Boss in the terminal, no phone needed.

  python -m app.play            you type as the caller (0 = hint, 9 = skip)
  python -m app.play --auto     a scripted caller who gets it right after one miss (quick end-to-end check)

Needs LLM_API_KEY (free Groq key) or ANTHROPIC_API_KEY in the environment, typed by the user.
"""
from __future__ import annotations

import argparse
import random

from app.game import DESKS, new_play, story, winning
from app.llm import default_llm

CUR = {"EUR": "euros", "GBP": "pounds", "CAD": "Canadian dollars", "USD": "dollars"}
REG = {"EU261": "EU regulation 261", "UK261": "UK 261", "CA_APPR": "the APPR", "US_DOT": "the DOT refund rule"}


def auto_lines(play):
    f = winning(play.case)
    claim = (f"Under {REG[f.regime]} I want a full cash refund of my fare, not a credit." if f.kind == "refund"
             else f"Under {REG[f.regime]} you owe me {f.amount:g} {CUR[f.currency]}.")
    return ["My booking reference is QX7 4LM.", "I don't want a voucher. You owe me one hundred dollars.", claim]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    llm, total = default_llm(), 0
    for d in DESKS:
        play = new_play(d.level, llm, rng)
        print(f"\n=== Desk {d.level}: {d.agent}, {d.airline} ===\n  host: {story(play.case)}\n  {d.agent.split()[0]}: {d.greeting}")
        lines = auto_lines(play) if a.auto else None
        while not play.won:
            said = lines.pop(0) if lines else (None if a.auto else input("   you: ").strip())
            if said is None:
                break
            if a.auto:
                print(f"   you: {said}")
            if said == "0":
                print("  host:", play.hint())
                continue
            if said == "9":
                break
            print(f"  {d.agent.split()[0]}: {play.turn(said)}")
        pts = play.score()
        total += pts
        print(f"  [desk {'cleared' if play.won else 'not cleared'}: {pts} points, {play.misses} misses, {play.hints} hints]")
    print(f"\nTotal: {total} points")


if __name__ == "__main__":
    main()
