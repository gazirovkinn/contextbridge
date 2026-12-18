"""F5 job 1: the brain keeps what the owner SAID in chats, not only long explanations and answered questions.
All data here is fictional and written by the test."""
import json

import pytest

from contextbridge.brain import Brain
from contextbridge.brain import cli as bcli
from contextbridge.brain import sources as src

QUESTION = "How far can a LoRa link reach in a city with spreading factor 9?"
MEASURED = ("I measured it myself now: with spreading factor 9 the link holds at 420 metres through two concrete "
            "walls, and the gateway on the roof sees every packet. Next week I will try spreading factor 7 to save "
            "battery on the small sensor nodes in the garden.")
MASS = ("Every Sunday I go to mass with my grandmother at the parish church near our flat, and afterwards we have "
        "lunch together; it keeps me grounded and I never plan hackathon work before noon on Sundays.")
ASSISTANT = "In a dense city expect a few hundred metres; walls and height of the gateway matter most."

CONVS = [
    {"uuid": "c-lora", "name": "LoRa range", "created_at": "2026-11-20T09:00:00Z", "chat_messages": [
        {"sender": "human", "text": QUESTION, "created_at": "2026-11-20T09:00:00Z"},
        {"sender": "assistant", "text": ASSISTANT, "created_at": "2026-11-20T09:00:05Z"},
        {"sender": "human", "text": MEASURED, "created_at": "2026-11-27T18:00:00Z"}]},
    {"uuid": "c-sunday", "name": "Sunday plans", "created_at": "2026-11-22T08:00:00Z", "chat_messages": [
        {"sender": "human", "text": MASS, "created_at": "2026-11-22T08:00:00Z"}]},
]


def test_case_word_counts():
    assert 43 <= len(MEASURED.split()) <= 50 and len(MASS.split()) == 36


def _export(tmp_path):
    d = tmp_path / "export"
    d.mkdir()
    (d / "conversations.json").write_text(json.dumps(CONVS), "utf-8")
    return d


def _build(tmp_path, mode):
    bdir = tmp_path / f"brain-{mode}"
    assert bcli.main(["build", "--path", str(bdir), "--owner", "demo", "--name", "Demo Owner",
                      "--claude-export", str(_export(tmp_path)), "--mode", mode]) == 0
    return bdir


def test_reader_keeps_statements_and_questions(tmp_path):
    parts, _ = src.read_claude_export(_export(tmp_path))
    chunks = [(d.kind, t) for d in parts["chats"] for _, _, t in d.chunks]
    texts = [t for _, t in chunks]
    assert len(chunks) == 3                                  # before F5: 1 (only the answered question)
    assert ("asked", QUESTION) in chunks
    assert ("note", MEASURED) in chunks and ("note", MASS) in chunks
    assert all(ASSISTANT not in t for t in texts)            # the assistant is never the owner's knowledge


def test_unanswered_question_is_asked_and_short_messages_skipped(tmp_path):
    convs = [{"uuid": "c-q", "name": "Q", "chat_messages": [
        {"sender": "human", "text": "Which antenna should I buy for the roof gateway?"},
        {"sender": "human", "text": "ok thanks"}]}]
    p = tmp_path / "conversations.json"
    p.write_text(json.dumps(convs), "utf-8")
    docs = src.read_chat_file(p)
    assert [(d.kind, d.chunks[0][2]) for d in docs] == [("asked", "Which antenna should I buy for the roof gateway?")]


def test_long_explanation_stays_wrote(tmp_path):
    long = "I wired the gateway to a solar panel and wrote the firmware for the nodes myself. " * 6
    convs = [{"uuid": "c-w", "name": "W", "chat_messages": [{"sender": "human", "text": long}]}]
    p = tmp_path / "conversations.json"
    p.write_text(json.dumps(convs), "utf-8")
    assert [d.kind for d in src.read_chat_file(p)] == ["wrote"]


@pytest.mark.parametrize("mode", ["all", "careful"])
def test_religious_statement_is_private_in_both_modes(tmp_path, mode):
    bdir = _build(tmp_path, mode)
    owner = Brain.open(bdir, read_only=True)
    try:
        rows = {r["text"]: r["ref"] for r in owner.conn.execute("SELECT ref, text FROM chunks")}
        assert MASS in rows and MEASURED in rows
        reasons = {m["target"]: m["reason"] for m in owner.marks()}
        assert reasons.get(rows[MASS], "").startswith("special_category:") and "religion" in reasons[rows[MASS]]
    finally:
        owner.close()
    room = Brain.open(bdir, room_mode=True)
    try:
        assert room.search("Sunday mass grandmother parish") == []
        assert room.get(rows[MASS]) is None
        if mode == "all":
            assert room.get(rows[MEASURED]) is not None
            hit = room.ask("Which spreading factor did the owner measure, and how far did the link hold?")
            assert not hit["unknown"] and rows[MEASURED] in [e["ref"] for e in hit["evidence"]]
    finally:
        room.close()
