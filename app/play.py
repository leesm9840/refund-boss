"""Play Refund Boss in the terminal, no phone needed.

  python -m app.play            you type as the caller (0 = hint, 9 = skip)
  python -m app.play --auto     a scripted caller: small talk, a wrong claim, then the right one

With LLM_API_KEY or ANTHROPIC_API_KEY in the environment the characters improvise; without a key they use their
written lines. Prints the time to the first sentence, which is what a caller feels.
"""
from __future__ import annotations

import argparse
import random
import time

from app.game import DESKS, MONEY, lesson, new_play, story, winning
from app.llm import default_llm

RULE = {"EU261": "EU 261", "UK261": "UK 261", "CA_APPR": "the APPR", "US_DOT": "the Department of Transportation rule"}


def auto_lines(play):
    f = winning(play.case)
    claim = (f"Under {RULE[f.regime]} I want a full refund, not a credit." if f.kind == "refund"
             else f"Under {RULE[f.regime]} you owe me {f.amount:g} {MONEY[f.currency]}.")
    return ["My booking reference is QX7 4LM.", "I don't want a voucher. You owe me three hundred dollars.",
            f"It's under {RULE[f.regime]}.", claim]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()
    rng, llm, total, waits = random.Random(a.seed), default_llm(), 0, []
    for d in DESKS:
        play = new_play(d.level, llm, rng)
        name = d.agent.split()[0]
        print(f"\n=== Desk {d.level}: {d.agent}, {d.airline} ===\n  host: {story(play.case)}\n  {name}: {d.greeting}")
        lines = auto_lines(play) if a.auto else None
        while not play.over:
            said = (lines.pop(0) if lines else "9") if a.auto else input("   you: ").strip()
            if a.auto:
                print(f"   you: {said}")
            if said == "0":
                print("  host:", play.hint())
                continue
            if said == "9":
                break
            t, first = time.time(), None
            for s in play.turn(said):
                if first is None:
                    first = time.time() - t
                    waits.append(first)
                    print(f"  {name} ({first:.2f}s): ", end="", flush=True)
                print(s, end=" ", flush=True)
            print()
        total += play.score()
        state = "cleared" if play.won else "lost to a voucher" if play.settled else "skipped"
        print(f"  [{state}: {play.score()} points, {play.misses} misses, {play.hints} hints]\n  host: {lesson(play.case)}")
    waits.sort()
    print(f"\nTotal: {total} points" + (f"; median time to first sentence {waits[len(waits) // 2]:.2f}s" if waits else ""))


if __name__ == "__main__":
    main()
