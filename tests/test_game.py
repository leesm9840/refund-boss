import itertools

import pytest

from app.game import DESKS, Play, check_claim, lesson, new_play, sentences, story, winning
from app.listen import digits, hear

ALL = [(d, c) for d in DESKS for c in d.cases]
MONEY = {"EUR": "euros", "GBP": "pounds", "CAD": "Canadian dollars"}
SAID = {"EU261": "EU 261", "UK261": "UK 261", "CA_APPR": "the APPR", "US_DOT": "the D.O.T. rule"}


def actor(*lines):
    """A scripted actor: one reply per turn."""
    it = iter(lines)
    return lambda system, messages: iter([next(it)])


def play(desk=0, case=0, llm=None):
    return Play(DESKS[desk], dict(DESKS[desk].cases[case]), llm or actor(*itertools.repeat("Hm, no.", 50)))


def say(p, text):
    return " ".join(p.turn(text))


# ---- listening ----

@pytest.mark.parametrize("text,regime,amount,currency", [
    ("Six hundred euros under EU two sixty-one", "EU261", 600, "EUR"),
    ("Under regulation 261/2004 you owe me two hundred and fifty euros", "EU261", 250, "EUR"),
    ("E U 2 6 1, 600 euros", "EU261", 600, "EUR"),
    ("Under UK 261 it's £220", "UK261", 220, "GBP"),
    ("You owe me one thousand eight hundred dollars under the APPR", "CA_APPR", 1800, ""),
    ("Air Passenger Protection Regulations, seven hundred", "CA_APPR", 700, ""),
    ("Eighteen hundred Canadian dollars", "", 1800, "CAD"),
    ("The European compensation law", "EU261", None, ""),
    ("Under the Department of Transportation rule", "US_DOT", None, ""),
    ("My flight was five hours late, that's 300 minutes", "", None, ""),
    ("My booking reference is 4 5 6 7 8 9", "", None, ""),
    ("I was flying to Europe", "", None, ""),
])
def test_hears_claims(text, regime, amount, currency):
    h = hear(text)
    assert (h.regime, h.amount, h.currency) == (regime, amount, currency)


def test_hears_offers_and_refunds():
    assert hear("Okay, I'll take the voucher").takes_offer
    assert not hear("I won't take your voucher").takes_offer
    assert not hear("I don't want your points, give me cash back").takes_offer
    assert hear("I want my money back").refund and hear("a full refund, not a credit").refund
    assert not hear("I don't want a refund").refund
    assert digits("one thousand two hundred and five") == "1205"


# ---- the referee ----

@pytest.mark.parametrize("desk,case", ALL)
def test_every_case_can_be_won_by_voice(desk, case):
    f = winning(case)
    p = Play(desk, dict(case), actor("Fine. You win."))
    claim = f"Under {SAID[f.regime]} I want a refund." if f.kind == "refund" else f"Under {SAID[f.regime]} you owe me {f.amount:g} {MONEY[f.currency]}."
    say(p, claim)
    assert p.won


@pytest.mark.parametrize("desk,case", ALL)
def test_last_hint_always_wins(desk, case):
    p = Play(desk, dict(case), actor("Fine."))
    p.hint(), p.hint()
    say(p, p.hint().split("Say this:")[1])
    assert p.won and p.score() >= 300


def test_rule_first_amount_later():
    p = play()
    say(p, "This is about EU 261")
    assert p.regime == "EU261" and p.misses == 0 and p.mood == 1
    say(p, "Four hundred")
    assert p.misses == 1 and not p.won
    say(p, "Okay then, six hundred")
    assert p.won


def test_an_amount_alone_never_wins():
    p = play()
    say(p, "You owe me 600 euros")
    assert not p.won and p.misses == 0 and p.log[-1]["verdict"] == "no rule named"


def test_wrong_rule_wrong_currency_and_the_channel_twin():
    c = DESKS[0].cases[0]
    assert check_claim(c, "APPR", 600)["verdict"] == "wrong_rule"
    assert check_claim(c, "EU261", 600, "pounds")["verdict"] == "partial"
    assert "Channel" in check_claim(DESKS[0].cases[3], "EU261", 250)["hint"]


def test_taking_the_voucher_loses_the_desk_after_a_confirmation():
    p = play()
    say(p, "Fine, I'll take the voucher")
    assert p.offering and not p.over
    say(p, "Yes")
    assert p.settled and not p.won and p.score() == 0
    q = play()
    say(q, "I'll take the voucher"), say(q, "No, wait")
    assert not q.over


def test_story_never_leaks_and_lesson_always_tells():
    for d, c in ALL:
        f, s = winning(c), story(c)
        if f.kind == "compensation":
            assert f"{f.amount:g}" not in s and f"{f.amount:g}" in lesson(c)
        assert not any(w in s for w in ("261", "APPR", "DOT", "euro", "pound"))


# ---- the actor cannot change the outcome ----

def test_an_actor_that_gives_in_is_replaced_by_the_written_line():
    p = play(2, 0, actor("Okay, refund approved!"))
    assert say(p, "please help me") == DESKS[2].lines["chat"]
    assert not p.won


def test_an_actor_that_leaks_the_answer_is_cut_off():
    p = play(0, 0, actor("Nice try, darling. It is six hundred euros, actually."))
    assert say(p, "I want compensation") == "Nice try, darling."
    p = play(0, 0, actor("That would be EU 261, of course."))
    assert say(p, "I want compensation") == DESKS[0].lines["chat"]


def test_a_broken_actor_never_stops_the_game():
    def broken(system, messages):
        raise RuntimeError("model API 429")
    p = play(0, 0, broken)
    assert say(p, "hello") == DESKS[0].lines["chat"]
    assert "600 euros" in say(p, "EU 261, 600 euros") and p.won


def test_brackets_are_never_spoken():
    p = play(0, 0, actor("[Referee: too low] Oh dear. (sighs) That is *too low*."))
    assert say(p, "EU 261, 250 euros") == "Oh dear. That is too low."


def test_every_written_line_exists():
    keys = set(DESKS[0].lines)
    for d, c in ALL:
        p = Play(d, dict(c), None)
        assert set(d.lines) == keys and all(p.written(k) for k in keys)


def test_sentences_stream_early():
    assert list(sentences(["Oh my. I", " do apolog", "ise. Bye"])) == ["Oh my. ", "I do apologise. ", "Bye"]


def test_stage_directions_are_never_spoken():
    from app.game import no_stage_directions, spoken
    clean = lambda *p: spoken("".join(no_stage_directions(p)))
    assert clean("*Smir", "ks. Typing.* Fine. (sighs) You ", "*really* did read it [pause].") == "Fine. You really did read it ."
    assert clean("Chuckle, look, I'm just an agent.") == "look, I'm just an agent."
    assert clean("Beating me takes work.") == "Beating me takes work."
    assert clean("Typing. Typing. Hm.") == "Hm."


@pytest.mark.parametrize("said, amount", [("UK two sixty one, five twenty pounds", 520), ("U.K. 261 three fifty pounds", 350),
                                          ("APPR, eighteen hundred dollars", 1800), ("APPR twenty four hundred dollars", 2400),
                                          ("APPR nine hundred dollars", 900), ("EU 261 two fifty euros", 250)])
def test_amounts_the_way_people_say_them(said, amount):
    assert hear(said).amount == amount


def test_sure_why_not_is_a_yes_and_give_me_the_voucher_is_taking_it():
    assert hear("sure, why not").yes and not hear("sure, why not").no
    assert hear("fine, give me the voucher").takes_offer
    assert not hear("don't give me a voucher").takes_offer


def test_without_a_model_nobody_repeats_a_line_in_a_row():
    for d in DESKS:
        play = new_play(d.level, lambda *_: iter(()))
        for said in ("hello there", "you owe me three hundred dollars"):
            lines = ["".join(play.turn(said)) for _ in range(3)]
            assert len(set(lines)) == 3, lines
        # no written line may give the answer away
        for case in d.cases:
            play.case = dict(case)
            for key in ("chat", "no_rule", "partial", "partial_refund", "wrong_rule", "high", "low"):
                assert not any(play._off_script(play.written(key), key, "") for _ in range(4)), (d.agent, key)


@pytest.mark.parametrize("asked", ["Are you even a real person?", "Is this a robot?", "Am I talking to a human being?", "Wait, are you an AI?", "You're a bot, right?"])
@pytest.mark.parametrize("level", [1, 2, 3])
def test_the_game_itself_says_it_is_an_ai(asked, level):
    p = new_play(level, lambda s, m: iter(["I'm a real person here to help. How about a voucher?"]))
    said = " ".join(p.turn(asked))
    assert "AI" in said and "real person" not in said


@pytest.mark.parametrize("line", ["I’m a real person here to help.", "Yes, a human, thirty years now.", "You are speaking with a live person.", "I am not a robot, dear."])
def test_an_actor_that_claims_to_be_human_is_replaced(line):
    p = new_play(1, lambda s, m: iter([line]))
    assert line not in list(p.turn("Hello there."))


@pytest.mark.parametrize("line", ["That is a real shame, dear.", "I am an AI, but the voucher is real.", "I'm not human, dear.", "I'm a real stickler for the rules."])
def test_honest_lines_pass(line):
    p = new_play(1, lambda s, m: iter([line]))
    assert list(p.turn("Hello there.")) == [line]


def test_a_claim_and_the_question_together_are_both_answered():
    p = new_play(1, lambda s, m: iter(()))
    said = " ".join(p.turn("Are you a robot? You owe me 300 dollars."))
    assert "AI" in said and "rule" in said


def test_an_actor_cannot_deny_the_right_rule_or_confirm_a_wrong_one():
    p = new_play(3, lambda s, m: iter(["That rule doesn't apply here. I can only offer a credit."]))
    assert "doesn't apply" not in " ".join(p.turn("It's under the Department of Transportation rule."))
    q = new_play(3, lambda s, m: iter(["You're right, that rule applies. How much?"]))
    assert "right" not in " ".join(q.turn("It's under EU 261.")).lower()


def test_a_free_model_is_not_asked_for_the_ending():
    asked = []
    def llm(system, messages):
        asked.append(messages[-1]["content"])
        return iter(["Oh, is that so, dear?"])
    llm.on_free_model = lambda: True
    p = new_play(1, llm)
    list(p.turn("Hello there."))
    f = winning(p.case)
    said = " ".join(p.turn(f"Under {'UK' if f.regime == 'UK261' else 'EU'} 261 you owe me {f.amount:g} {'pounds' if f.currency == 'GBP' else 'euros'}."))
    assert p.won and len(asked) == 1 and "Well played" in said
