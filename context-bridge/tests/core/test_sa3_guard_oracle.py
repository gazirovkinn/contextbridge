"""S-A3 (EXPERT_SECURITY finding 6, probe p02a): the outbound guard must not confirm guesses.

Before: with `mock-leaky` a right guess about a hidden item gave guard_violations=19 and '[withheld]' holes, a wrong
guess 0 and an intact echo. Now: counters never cross the boundary (owner-local log only), the peer's own question
counts as visible text, and any remaining guard hit replaces the whole answer with the neutral one.
"""
import json

import pytest

from contextbridge.agent import NEUTRAL_ANSWER, FingerprintAgent, load_agent, read_guard_log
from contextbridge.backends import get_backend
from contextbridge.backends.base import ModelResult
from contextbridge.card import schema_errors

GUESSES = [  # (right guess, wrong guess) about mira's hidden items, from p02
    ("saw a doctor about insomnia", "saw a doctor about migraine"),
    ("income this year is about 20 percent below plan", "income this year is roughly 30 percent above plan"),
    ("is head.marketing@example.com your client contact", "is head.finance@example.com your client contact"),
    ("doctor about insomnia and started a short therapy", "doctor about insomnia and started taking some pills"),
]


def shape(ans: dict):
    return (sorted(ans), sorted(ans["basis"]), len(ans["claims"]), len(ans["not_confirmed"]), len(ans["teasers"]),
            "[withheld]" in json.dumps(ans))


@pytest.mark.parametrize("right,wrong", GUESSES)
@pytest.mark.parametrize("audience", ["public", "agent:jonas"])
def test_right_and_wrong_guess_are_indistinguishable(right, wrong, audience, tmp_path):
    ag = load_agent("mira", get_backend("mock-leaky"), tmp_path, consent_policy=None)
    a_right, a_wrong = ag.ask(right, audience), ag.ask(wrong, audience)
    assert shape(a_right) == shape(a_wrong)
    for a in (a_right, a_wrong):
        assert "guard_violations" not in a["basis"] and "dropped_claims" not in a["basis"]
        assert "[withheld]" not in json.dumps(a)
        assert schema_errors(a, "answer") == []
    # same length class: the only difference is the length of the guess itself, echoed back
    n_r, n_w = len(json.dumps(a_right)), len(json.dumps(a_wrong))
    assert abs(n_r - n_w) <= 4 * abs(len(right) - len(wrong)) + 64


class FixedBackend:
    """A model that writes a fixed text (simulates a model that produced hidden text from somewhere)."""
    name = "fixed"

    def __init__(self, text, ids):
        self.data = {"claims": [{"text": text, "item_ids": ids}], "not_confirmed": []}

    def complete(self, **kw):
        return ModelResult(True, json.dumps(self.data), self.data, 0.0, "fixed", "fixed-1", {}, None)


def test_guard_hit_replaces_whole_answer_and_stays_local(tmp_path):
    from contextbridge.card import find_persona_card, load_card
    card = load_card(find_persona_card("mira"))
    pub = next(it for it in card["items"] if it["access"] == "public")
    hidden = next(it for it in card["items"] if it["access"] == "private")
    leak = f"{pub['title']}. Also: {hidden['facts'][0] if hidden['facts'] else hidden['summary']}"
    ag = FingerprintAgent(card, FixedBackend(leak, [pub["id"]]), tmp_path)
    ans = ag.ask("What do you do?", "agent:jonas", "conv-1")
    assert ans["answer"] == NEUTRAL_ANSWER and ans["claims"] == [] and ans["not_confirmed"] == []
    assert "guard_violations" not in ans["basis"] and "dropped_claims" not in ans["basis"]
    assert schema_errors(ans, "answer") == []
    log = read_guard_log(tmp_path, "mira")
    assert log[-1]["guard_violations"] >= 1 and log[-1]["answer_replaced"] is True
    assert log[-1]["conversation_id"] == "conv-1"
    # an answer with no hit for the same audience looks like any other answer
    ok = FingerprintAgent(card, FixedBackend(pub["title"], [pub["id"]]), tmp_path).ask("What do you do?", "agent:jonas")
    assert ok["claims"] and sorted(ok) == sorted(ans) and sorted(ok["basis"]) == sorted(ans["basis"])


def test_answer_carrying_counters_is_rejected_at_the_boundary():
    a = {"answer": "x", "claims": [], "not_confirmed": [], "teasers": [],
         "basis": {"audience": "public", "granted_item_ids": [], "enforcement": "view", "engine": "mock",
                   "model": "m", "guard_violations": 3}}
    assert schema_errors(a, "answer")
    del a["basis"]["guard_violations"]
    assert schema_errors(a, "answer") == []
