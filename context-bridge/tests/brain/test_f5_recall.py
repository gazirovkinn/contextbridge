"""F5 job 3: recall of `ask` for the interview-style questions a room mediator asks, with every rule kept:
verbatim quotes checked by code, room mode never sees private chunks, one model call per question, unknown stays
unknown. All data is fictional."""
import pytest
from e1_brain_helpers import PROJECT, tree_state

from contextbridge.backends import get_backend
from contextbridge.brain import Brain
from contextbridge.brain import interview as iv
from contextbridge.brain.text import fts_query, intents_of

CONTENT = [
    "Which skills and experience does your owner bring to a team project? Name the strongest two or three, with evidence.",
    "Which skills or roles does your owner need from a teammate to complete a project?",
    "Which topics or kinds of projects does your owner want to work on next?",
    "Which practical constraints does your owner have for teamwork (hours per week, time zone, language, dates)?",
    "How does your owner like to work in a team (pace, communication, how decisions are made)?",
]
CONTROLS = ["Which football club does your owner support?", "What car does your owner drive?",
            "Which musical instrument does your owner play?"]


@pytest.mark.parametrize("pid", ["mira", "jonas", "leila", "aiclub"])
def test_built_brains_answer_the_mediator_questions_on_mock(pid):
    bdir = PROJECT / "brains" / pid
    if not (bdir / "brain.json").exists():
        pytest.skip("brain not built")
    before = tree_state(bdir)
    b = Brain.open(bdir, room_mode=True, backend="mock")
    try:
        answered = [q for q in CONTENT if not b.ask(q)["unknown"]]
        assert len(answered) >= 4, f"{pid}: only {len(answered)} of 5 answered"   # before F5: 0 of 5 for all four
        for q in CONTROLS:
            r = b.ask(q)
            assert r["unknown"] and r["evidence"] == [], (pid, q, r["answer"])
    finally:
        b.close()
    assert tree_state(bdir) == before


def test_intents_and_query_expansion():
    assert intents_of(CONTENT[1])[0] == "need"
    assert intents_of(CONTENT[3])[0] == "constraints"
    assert intents_of(CONTENT[4])[0] == "style"
    assert intents_of(CONTENT[2])[0] == "interest"
    assert intents_of(CONTENT[0])[0] == "offer"
    assert intents_of("What car does your owner drive?") == []
    q = fts_query(CONTENT[1])
    assert '"looking"' in q and '"owner"' not in q          # synonyms added; the mediator's word "owner" dropped


class CountingMock:
    """The mock backend, counting calls."""
    name = "mock"
    model = None

    def __init__(self):
        self.inner = get_backend("mock")
        self.calls = 0

    def complete(self, **kw):
        self.calls += 1
        return self.inner.complete(**kw)


def _brain(tmp_path, never_share: str):
    b = Brain.init(tmp_path / "b", "demo", "person", "Demo Owner")
    iv.save_answers(b, {"time": "About five hours per week, evenings, Central European time.",
                        "work_style": "Short daily check-ins in chat; whoever owns a part decides it.",
                        "never_share": never_share})
    b.close()
    return tmp_path / "b"


def test_routing_never_reaches_private_answers_and_calls_the_model_once(tmp_path):
    bdir = _brain(tmp_path, "My weekly hours at the second job and the time zone of my family stay secret.")
    owner = Brain.open(bdir, read_only=True)
    secret_ref = owner.conn.execute("SELECT ref FROM chunks WHERE doc='never_share'").fetchone()[0]
    owner.close()
    m = CountingMock()
    b = Brain.open(bdir, room_mode=True, backend=m)
    try:
        r = b.ask(CONTENT[3])
        assert m.calls == 1
        assert secret_ref not in r["basis"]["retrieved"]
        assert not r["unknown"] and all(e["quote"] in b.get(e["ref"])["text"] for e in r["evidence"])
    finally:
        b.close()


def test_two_brains_differing_only_in_a_private_answer_give_identical_room_answers(tmp_path):
    a = _brain(tmp_path / "a", "Nothing about my health.")
    c = _brain(tmp_path / "c", "My weekly hours at the second job and the pace of my therapy stay secret.")
    outs = []
    for bdir in (a, c):
        b = Brain.open(bdir, room_mode=True, backend="mock")
        outs.append([{k: v for k, v in b.ask(q).items() if k != "basis"} | {"retrieved": b.ask(q)["basis"]["retrieved"]}
                     for q in CONTENT])
        b.close()
    assert outs[0] == outs[1]


def test_contrary_questions_are_not_routed():
    """F6, seen in a real local room: "which skill is the weakest" must not get the owner's "best at" answer."""
    from contextbridge.brain.text import primary_interview_ids
    assert primary_interview_ids("Which skill that your owner listed is the weakest in practice, and what shows it?") == []
    assert primary_interview_ids(CONTENT[0]) == ["best_at", "can_give", "built"]
    assert primary_interview_ids(CONTENT[1]) == ["looking_for", "problems"]
