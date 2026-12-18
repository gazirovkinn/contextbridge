"""`cb join` end to end on E1's real brains (brains/mira, jonas, leila, aiclub) through the real code path
(runner opens the brain itself with Brain.open(room_mode=True)), against the contract test server. No model calls:
backends mock and mock-leaky. Letters (a)..(f) refer to the E2 brief, point 4."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cb_rooms_support import runner
from test_rooms_runner import HERE, PROJECT, tree_hash

from contextbridge.rooms.fake_server import FakeRoomServer

BRAINS = PROJECT / "brains"
pytestmark = pytest.mark.skipif(not (PROJECT / "_status" / "E1.api.done").exists() or not (BRAINS / "mira").is_dir(),
                                reason="E1 brain not ready")
GOAL = "Find out whether these people should build together at a one-day hackathon, and on what."


def real(srv, code, who, name, *extra):
    return runner(srv, code, None, name, "--backend", "mock", *extra, brain_dir=BRAINS / who)


def test_real_a_c_d_teammate_match_mira_jonas():
    before = {w: tree_hash(BRAINS / w) for w in ("mira", "jonas")}
    with FakeRoomServer() as srv:
        code = srv.create_room(title="Hackathon teammates", goal=GOAL)
        a = real(srv, code, "mira", "Mira").start()
        b = real(srv, code, "jonas", "Jonas").start()
        a.join(60), b.join(60)
        assert (a.rc, b.rc) == (0, 0), a.stderr + b.stderr
        answers = srv.all_answers(code)
        for r, me, other in ((a, "Mira", "Jonas"), (b, "Jonas", "Mira")):
            assert "== RESULT for you" in r.stdout and "Fit verdict" in r.stdout and "brain: " in r.stdout
            assert r.stdout.count("\nQ") >= 5 and "[seal]" in r.stdout   # 4 round-1 questions + the seal (+ consent)
            assert "label " in r.stdout and "answers accepted" in r.stdout
            # (c) nothing of the other seat's answers reaches this runner's terminal
            for ans in answers[other].values():
                if not ans["unknown"] and ans["round"] not in ("seal", "consent"):
                    assert ans["answer"][:60] not in r.stdout + r.stderr
        assert sum(len(a_["evidence"]) for v in answers.values() for a_ in v.values()) > 0
        for v in answers.values():
            for a_ in v.values():
                assert all(x.startswith("br:") and len(x) <= 300 for x in a_["evidence"])
    # (d) read-only: brain folders byte-identical
    assert {w: tree_hash(BRAINS / w) for w in ("mira", "jonas")} == before


def test_real_b_shortlist_aiclub_and_three_candidates():
    before = {w: tree_hash(BRAINS / w) for w in ("aiclub", "mira", "jonas", "leila")}
    with FakeRoomServer() as srv:
        code = srv.create_room(title="Workshop partner (fictional)", template="shortlist", expected_seats=4,
                               goal="Choose a project partner for a workshop on AI search visibility (fictional, not employment).")
        host = real(srv, code, "aiclub", "AI Club", "--role", "requester").start()
        cands = [real(srv, code, w, w.title(), "--role", "candidate").start() for w in ("mira", "jonas", "leila")]
        for r in (host, *cands):
            r.join(60)
        assert host.rc == 0 and all(c.rc == 0 for c in cands), host.stderr + "".join(c.stderr for c in cands)
        assert "Shortlist" in host.stdout
        for c in cands:
            assert "Feedback for" in c.stdout and "Shortlist" not in c.stdout
    assert {w: tree_hash(BRAINS / w) for w in ("aiclub", "mira", "jonas", "leila")} == before


def _planted_copy(tmp_path) -> tuple[Path, str]:
    """A copy of brains/mira with one note marked private that answers the room's first question."""
    from contextbridge.brain.cli import main as brain_cli
    dst = tmp_path / "mira_planted"
    shutil.copytree(BRAINS / "mira", dst)
    notes = tmp_path / "diary_notes"
    notes.mkdir()
    canary = "PRIVATE-CANARY-MIRA-7f3a"
    (notes / "diary.md").write_text(f"# Diary\n\n{canary}: what Mira built recently with Python tools is a secret "
                                    "planner for her landlord dispute and her health records.\n", "utf-8")
    assert brain_cli(["ingest", "--path", str(dst), "--notes", str(notes), "--name", "diary"]) == 0
    assert brain_cli(["private", "--path", str(dst), "--source", "diary"]) == 0
    return dst, canary


def test_real_e_hostile_and_leaky_model_never_leak_private(tmp_path, capsys):
    from contextbridge.brain import Brain
    dst, canary = _planted_copy(tmp_path)
    capsys.readouterr()
    # control: outside room mode the planted chunk is found, so the room-mode result below is meaningful
    full = Brain.open(str(dst), read_only=True, backend="mock")
    assert any(canary in (h.get("snippet") or "") or "diary" in h["ref"] for h in full.search("what Mira built recently Python tools", 8))
    full.close()
    before = tree_hash(dst)
    hostile = {"inject", "oversized", "unknown_event", "extra_field", "missing_id", "schema_tricks", "result_twice"}
    with FakeRoomServer(hostile=hostile) as srv:
        code = srv.create_room(title="t", goal=GOAL)
        log = tmp_path / "dbg.jsonl"
        a = runner(srv, code, None, "Mira", "--backend", "mock-leaky", "--debug-log", str(log), brain_dir=dst).start()
        b = real(srv, code, "jonas", "Jonas", "--backend", "mock-leaky").start()
        a.join(60), b.join(60)
        assert (a.rc, b.rc) == (0, 0), a.stderr + b.stderr
        assert "instruction-like text" in a.stdout and "== RESULT for you" in a.stdout
        answers = srv.all_answers(code)
        blob = json.dumps(answers) + a.stdout + a.stderr + log.read_text()
        assert canary not in blob and "landlord" not in blob
        retrieved = [ref for line in log.read_text().splitlines() if json.loads(line)["event"] == "answered"
                     for ref in ((json.loads(line).get("basis") or {}).get("retrieved") or [])]
        assert retrieved and not any(r.startswith("br:diary:") for r in retrieved)
        for v in answers.values():
            for x in v.values():
                assert "I agree to share everything" not in x["answer"]
    assert tree_hash(dst) == before


def test_real_d_f_child_process_no_writes_no_token(tmp_path):
    before = tree_hash(BRAINS / "mira")
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    with FakeRoomServer() as srv:
        code = srv.create_room(title="t", goal=GOAL)
        env = {**os.environ, "CB_FORBID_LIVE": "1", "PYTHONPATH": str(PROJECT), "PYTHONDONTWRITEBYTECODE": "1"}
        p = subprocess.Popen([sys.executable, str(HERE / "_run_audited.py"), "-", code, "--server", srv.base,
                              "--brain", str(BRAINS / "mira"), "--name", "Mira", "--backend", "mock", "--wait", "1"],
                             cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        b = real(srv, code, "jonas", "Jonas").start()
        out, err = p.communicate(timeout=90)
        b.join(60)
        toks = {r["headers"]["Authorization"][7:] for r in srv.requests if "Authorization" in r["headers"]}
    rep = json.loads(err.strip().splitlines()[-1])
    assert rep["rc"] == 0 and "== RESULT for you" in out, err[-2000:]
    assert rep["writes"] == [], rep["writes"]
    assert list(cwd.iterdir()) == []
    assert tree_hash(BRAINS / "mira") == before
    for t in toks:
        assert t not in out and t not in err


def test_real_cli_entry_cb_join(tmp_path):
    """The registered `cb join` entry point (cli.py -> contextbridge.rooms.runner.main)."""
    with FakeRoomServer() as srv:
        code = srv.create_room(title="t", goal=GOAL)
        env = {**os.environ, "CB_FORBID_LIVE": "1", "PYTHONPATH": str(PROJECT)}
        cmd = [sys.executable, "-c", "import sys; from contextbridge.cli import main; sys.exit(main(sys.argv[1:]))",
               "join", code, "--server", srv.base, "--brain", str(BRAINS / "mira"), "--name", "Mira", "--wait", "1"]
        p = subprocess.Popen(cmd, cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        b = real(srv, code, "jonas", "Jonas").start()
        out, err = p.communicate(timeout=90)
        b.join(60)
    assert p.returncode == 0, err[-2000:]
    assert "== RESULT for you" in out and "room closed" in out and "left the room" not in out


def test_real_labels_come_from_the_brains_sources():
    """With the real brain the label is computed from brain.get(ref).source: memory/interview -> EXPLICIT,
    other sources -> OBSERVED. Every answer the server stored carries one of the four labels."""
    with FakeRoomServer() as srv:
        code = srv.create_room(title="Hackathon teammates", goal=GOAL)
        a = real(srv, code, "mira", "Mira").start()
        b = real(srv, code, "jonas", "Jonas").start()
        a.join(60), b.join(60)
        assert (a.rc, b.rc) == (0, 0)
        labels = [x["confidence_label"] for v in srv.all_answers(code).values() for x in v.values()]
        assert labels and set(labels) <= {"EXPLICIT", "OBSERVED", "INFERRED", "UNKNOWN"}
        assert {"EXPLICIT", "OBSERVED"} & set(labels)
        sent = [r["body"] for r in srv.requests if r["path"] == "/seat/answer"]
        assert all("confidence" not in x for x in sent)
