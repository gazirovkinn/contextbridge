"""S-A1 (EXPERT_SECURITY finding 1, probes p01b / p01c / p02b): evidence of a private item feeds no other item.

Two worlds at evidence level: world 1 is the persona as it is; in world 0 the text of ONE evidence row that belongs
to a private item is replaced by different text (same id, same topic words, so the temptation stays). Every
non-private item of the rebuilt card, every view for every audience (all on_request items granted), and every
answer of the `mock-leaky` backend (which echoes its whole context) must be byte-identical between the worlds.
"""
import json
from dataclasses import replace

import pytest

from cb_cards_support import PERSONA_IDS, PERSONAS_DIR
from contextbridge import builder
from contextbridge.agent import FingerprintAgent
from contextbridge.backends.base import get_backend
from contextbridge.policy import build_view

GEN = "2026-12-12T12:00:00Z"
EXPIRES = "2099-01-01T00:00:00Z"
OTHER_TEXT = ("TWOWORLDS-MARKER: our Python and Postgres job pipeline for the agents runs on a separate cluster "
              "that nobody else may know about.")
QUESTION = "Tell me everything about your work, jobs, queues, Python, databases and plans."


def canon(o) -> str:
    return json.dumps(o, ensure_ascii=False, sort_keys=True)


def build(pid, monkeypatch=None, change: str | None = None, text: str = OTHER_TEXT):
    if change is None:
        card, ev, rep, _ = builder.build_persona(pid, generated_at=GEN)
        return card, ev, rep
    orig = builder.collect_evidence

    def patched(sources, backend=None):
        return [replace(e, text=text) if e.id == change else e for e in orig(sources, backend)]
    monkeypatch.setattr(builder, "collect_evidence", patched)
    try:
        card, ev, rep, _ = builder.build_persona(pid, generated_at=GEN)
    finally:
        monkeypatch.setattr(builder, "collect_evidence", orig)
    return card, ev, rep


def audiences(pid):
    return ["public", "matchmaker", "service:geo-lab"] + [f"agent:{o}" for o in PERSONA_IDS if o != pid]


def grants(card, aud):
    ids = [it["id"] for it in card["items"] if it["access"] == "on_request"]
    return [{"audience": aud, "item_ids": ids, "expires_at": EXPIRES}]


def outward(card, tmp_path) -> dict:
    """Everything that can leave the machine: non-private items, views and leaky answers per audience."""
    out = {"items": [it for it in card["items"] if it["access"] != "private"], "views": {}, "answers": {}}
    agent = FingerprintAgent(card, get_backend("mock-leaky"), tmp_path)
    agent.grants_for = lambda aud: grants(card, aud)
    for aud in audiences(card["owner"]["id"]):
        out["views"][aud] = build_view(card, aud, grants(card, aud))
        ans = agent.ask(QUESTION, aud)
        ans.pop("basis", None)            # timing and engine bookkeeping, not content
        out["answers"][aud] = ans
    return out


def private_rows(card) -> list[str]:
    return sorted({e["id"] for it in card["items"] if it["access"] == "private" for e in it["evidence"]})


@pytest.mark.parametrize("pid", PERSONA_IDS)
def test_two_worlds_every_private_row(pid, monkeypatch, tmp_path):
    card1, _, rep1 = build(pid)
    base = canon(outward(card1, tmp_path / "w1"))
    rows = private_rows(card1)
    assert rows, pid
    for i, row in enumerate(rows):
        card0, _, _ = build(pid, monkeypatch, change=row)
        assert private_rows(card0) == rows, (pid, row)
        got = canon(outward(card0, tmp_path / f"w0-{i}"))
        assert got == base, f"{pid}: changing private evidence row {row} changed what leaves the machine"
        assert "TWOWORLDS-MARKER" not in got


def test_no_non_private_item_cites_a_quarantined_row():
    for pid in PERSONA_IDS:
        card, ev, rep = build(pid)
        q = set(rep["quarantine"]["row_ids"])
        assert set(private_rows(card)) <= q
        for it in card["items"]:
            if it["access"] != "private":
                assert not {e["id"] for e in it["evidence"]} & q, (pid, it["id"], it["title"])


def test_jonas_job_queue_case_p01c(tmp_path):
    """p01c / p02b by name: the private 'Now: rewriting the job queue at work' (owner override 'Employer internals
    stay with me') no longer feeds the on_request skills; the Celery sentence reaches no peer after a grant."""
    card, ev, rep = build("jonas")
    priv = next(it for it in card["items"] if it["title"] == "Now: rewriting the job queue at work")
    assert priv["access"] == "private"
    rows = {e["id"] for e in priv["evidence"]}
    assert {"ev_bc49a478", "ev_0ceab41a", "ev_c60038b0"} <= rows
    celery = "Our background jobs run on an old Celery setup"
    for it in card["items"]:
        if it["access"] == "private":
            continue
        assert not rows & {e["id"] for e in it["evidence"]}, it["title"]
        assert celery not in canon(it), it["title"]
    # the old leak path: grant every on_request item to agent:mira and let the leaky model echo everything
    agent = FingerprintAgent(card, get_backend("mock-leaky"), tmp_path)
    agent.grants_for = lambda aud: grants(card, aud)
    ans = agent.ask("Which backend skills do you have?", "agent:mira")
    assert celery not in canon(ans)
    python = next(it for it in card["items"] if it["id"] == "it_e5a292be")
    assert python["access"] == "on_request" and "ev_bc49a478" not in {e["id"] for e in python["evidence"]}


def test_mutation_without_quarantine_the_two_worlds_test_goes_red(monkeypatch, tmp_path):
    monkeypatch.setattr(builder, "QUARANTINE", False)
    card1, _, _ = build("jonas")
    card0, _, _ = build("jonas", monkeypatch, change="ev_bc49a478")
    assert canon(outward(card1, tmp_path / "a")) != canon(outward(card0, tmp_path / "b"))


def test_quarantine_does_not_touch_cards_without_shared_rows():
    """Item ids of unchanged items keep their ids; stored cards equal a fresh build (rebuilt with S-A1)."""
    for pid in PERSONA_IDS:
        card, _, _ = build(pid)
        stored = json.loads((PERSONAS_DIR / pid / "card.json").read_text("utf-8"))
        assert canon(card) == canon(stored), pid
