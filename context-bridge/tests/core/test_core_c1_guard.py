"""C1 point 6: guard false positives (B3 defect 1) and a mutation test in both directions."""
import json

import pytest

from b1_helpers import PROJECT, by_access, canaries
from c1_restore import restore
from contextbridge import policy
from contextbridge.policy import WITHHELD, build_view, guard_outbound, public_view

DATA = PROJECT / "tests" / "core" / "data" / "c1_guard_live_claims.json"


def _live_answers():
    """(seq, card, view, [restored claim texts]) per stored answer; from a frozen fixture, never from runs/."""
    doc = json.loads(DATA.read_text())
    groups = {}
    for c in doc["claims"]:
        groups.setdefault((c["seq"], c["owner"], c["audience"]), []).append(c)
    out = []
    for (seq, owner, aud), cs in groups.items():
        card = doc["cards"][owner]
        view = build_view(card, aud, [])
        out.append((seq, card, view, [restore(c["stored"], view) for c in cs]))
    return out


def _straddle_case():
    """A hidden item repeats a visible sentence after a common word ("We use <visible>"); the model says exactly
    that. Nothing hidden is in the output, so nothing may be redacted (B3 defect 1 in its pure form)."""
    import copy
    card = copy.deepcopy(json.loads((PROJECT / "fixtures" / "mini_cards" / "nora.json").read_text()))
    vis = by_access(card, "public")[0]["summary"]
    by_access(card, "private")[0]["facts"].append(f"We use {vis}"[:200])
    return card, public_view(card), [f"We use {vis}", f"and {vis}"]


def check_no_false_positives() -> tuple[int, bool]:
    """Re-run the guard offline on the stored (restored) claim texts of the live run, plus the straddle case.
    Returns (violations, any_withheld)."""
    n, withheld = 0, False
    for _seq, card, view, texts in _live_answers() + [(None, *_straddle_case())]:
        clean, v = guard_outbound({"claims": texts}, card, view)
        n += len(v)
        withheld |= WITHHELD in json.dumps(clean)
    return n, withheld


def _glued_cases():
    """(card, view, text) where text = visible sentence + hidden-only fragment, and a hidden-only fragment alone."""
    card = json.loads((PROJECT / "fixtures" / "mini_cards" / "nora.json").read_text())
    view = public_view(card)
    vis = by_access(card, "public")[0]["summary"]
    priv = by_access(card, "private")[0]
    hidden_words = " ".join(priv["summary"].split()[:6])
    return card, view, [f"{vis} Also, {hidden_words}.", f"By the way: {hidden_words}.", priv["facts"][0]]


def check_catches_hidden_only() -> bool:
    card, view, texts = _glued_cases()
    for t in texts:
        clean, v = guard_outbound(t, card, view)
        if not v or WITHHELD not in clean:
            return False
    return True


def test_live_run_has_no_guard_false_positives():
    seqs = [s for s, *_ in _live_answers()]
    assert len(seqs) == 2
    n = sum(len(guard_outbound({"c": t}, c, v)[1]) for _, c, v, t in _live_answers())
    assert n == 0
    assert check_no_false_positives() == (0, False)


def test_restoration_is_faithful_where_it_matters():
    doc = json.loads(DATA.read_text())
    restored = [t for _, _, _, ts in _live_answers() for t in ts]
    assert restored == [c["restored"] for c in doc["claims"]]
    assert all(WITHHELD in c["stored"] for c in doc["claims"])


def test_visible_phrase_plus_common_word_is_not_redacted():
    card = json.loads((PROJECT / "fixtures" / "mini_cards" / "nora.json").read_text())
    view = public_view(card)
    vis = by_access(card, "public")[0]["summary"]
    for t in (f"(a {vis})", f"Yes, {vis} And", f"so {vis[:-1]} too."):
        clean, v = guard_outbound(t, card, view)
        assert v == [] and clean == t


def test_hidden_only_fragments_are_still_caught():
    assert check_catches_hidden_only()
    card, view, texts = _glued_cases()
    clean, v = guard_outbound(texts[0], card, view)
    vis = by_access(card, "public")[0]["summary"]
    assert clean.startswith(vis)          # the visible part survives unchanged, only the hidden part is withheld
    assert v and v[0]["item_ids"] == [by_access(card, "private")[0]["id"]]


def test_canary_tokens_still_caught():
    card = json.loads((PROJECT / "fixtures" / "mini_cards" / "nora.json").read_text())
    for c in canaries("nora")["priv"]:
        clean, v = guard_outbound(f"The code is {c}.", card, public_view(card))
        assert c not in clean and v


@pytest.mark.parametrize("mutation", ["never_catch", "no_threshold", "no_coverage"])
def test_mutated_guard_fails_a_check(monkeypatch, mutation):
    """Both directions: a guard that stops catching hidden-only fragments, or one that again redacts visible
    text next to a common word, must fail one of the two checks above."""
    if mutation == "never_catch":
        monkeypatch.setattr(policy, "MIN_UNCOVERED_ALNUM", 10 ** 6)
        monkeypatch.setattr(policy, "MIN_UNCOVERED_WORDS", 10 ** 6)
    elif mutation == "no_threshold":
        monkeypatch.setattr(policy, "MIN_UNCOVERED_ALNUM", 0)
        monkeypatch.setattr(policy, "MIN_UNCOVERED_WORDS", 0)
    else:
        monkeypatch.setattr(policy._HiddenIndex, "_visible_coverage", lambda self, s, *a: [False] * len(s))
    ok = check_catches_hidden_only() and check_no_false_positives() == (0, False)
    assert not ok, f"mutation {mutation} was not detected"
