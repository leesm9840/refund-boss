from app.game import DESKS, Play, check_claim, story, winning


def test_every_case_has_exactly_one_winning_claim():
    for d in DESKS:
        for c in d.cases:
            f = winning(c)
            if f.kind == "refund":
                assert check_claim(c, f.regime.replace("_", " "), asks_refund=True)["verdict"] == "correct"
                assert check_claim(c, f.regime.replace("_", " "))["verdict"] == "partial"
            else:
                assert check_claim(c, f.regime, f.amount, f.currency)["verdict"] == "correct"
                assert check_claim(c, f.regime, f.amount + 50)["verdict"] == "wrong_amount"
                assert check_claim(c, f.regime)["verdict"] == "partial"


def test_wrong_rule_and_currency_words():
    c = DESKS[0].cases[0]  # FRA-JFK delay: EU261 600 EUR
    assert check_claim(c, "APPR", 600)["verdict"] == "wrong_rule"
    assert check_claim(c, "EU 261", 600, "euros")["verdict"] == "correct"
    assert check_claim(c, "EU261", 600, "pounds")["verdict"] == "partial"


def test_story_never_leaks_amounts_or_rules():
    for d in DESKS:
        for c in d.cases:
            s = story(c)
            f = winning(c)
            if f.kind == "compensation":
                assert f"{f.amount:g}" not in s
            for word in ("261", "APPR", "DOT", "euro", "pound"):
                assert word not in s


def _say(t):
    return {"content": [{"type": "text", "text": t}]}


def _claim(**inp):
    return {"content": [{"type": "tool_use", "id": "c1", "name": "check_claim", "input": inp}]}


class Script:
    def __init__(self, steps):
        self.steps = list(steps)

    def __call__(self, system, messages, tools):
        assert "check_claim" in str(tools) and "fictional" in system
        return self.steps.pop(0)


def test_only_the_referee_decides_and_scores():
    c = DESKS[0].cases[0]
    p = Play(DESKS[0], c, Script([_claim(regime="EU261", amount=400), _say("No, that's not right."),
                                  _claim(regime="EU261", amount=600, currency="EUR"), _say("Fine. Six hundred euros.")]))
    assert p.turn("You owe me 400 euros under EU261") == "No, that's not right."
    assert not p.won and p.misses == 1
    assert p.hint().startswith("Hint. The rulebook")
    p.turn("Six hundred euros under EU261")
    assert p.won
    assert 300 <= p.score(now=p.started + 10) == 1000 - 100 - 150 + 170


def test_model_saying_yes_without_referee_is_not_a_win():
    p = Play(DESKS[2], DESKS[2].cases[0], Script([_say("Sure, refund approved!")]))
    p.turn("give me my money")
    assert not p.won and p.score() == 0
