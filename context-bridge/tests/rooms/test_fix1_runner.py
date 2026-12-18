"""FIX1 (round-3 security evaluation F3, F5, F7, F8): the runner against a scripted server on 127.0.0.1.

Point 3: `--share-refs yes` answers only the contract's share_refs question; every other yes/no question gets a quoted
         answer or unknown from the brain, never an invented yes / no and never an owner-confirmation form.
Point 4: the runner itself enforces 3 interview rounds and 50 answers per seat, then stops, says so and leaves.
Point 5: `--consent yes --contact X` sends the contact only after this runner's interview, its sealed YES and a result.
Point 7: deeply nested JSON gives no traceback; the debug log is created with mode 600."""
import io
import json
import os
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakebrain import FakeBrain  # noqa: E402

from contextbridge.rooms.client import RetryPolicy  # noqa: E402
from contextbridge.rooms.runner import MAX_ANSWERS, main  # noqa: E402

CONTACT = "signal-FICTIONAL-5521"
YN = {"type": "choice", "choices": ["yes", "no"]}
OC = {"type": "owner_consent"}
VERA = {"owner": "vera", "chunks": [
    {"ref": "br:notes:c1c2c3d1", "title": "Arm", "text": "Vera built a gripper test rig for the robot arm with load cells."},
    {"ref": "br:notes:c1c2c3d2", "title": "Tools", "text": "Vera writes the gripper firmware in Python and C on the club bench."},
    {"ref": "br:diary:c1c2c3d9", "title": "Private", "private": True, "text": "PRIVATE-CANARY-VERA: HIV positive diagnosis."},
]}
RESULT = {"for_you": "You matched (says the server).", "shared": "s", "generated_at": "2026-12-14T00:00:00Z"}


def q(i, text, schema=None, **kw):
    d = {"id": f"q{i}", "text": text}
    if schema:
        d["answer_schema"] = schema
    d.update(kw)
    return d


class Script:
    """A scripted seat-side server: `events` are returned by GET /seat/next one by one, then result_ready."""

    def __init__(self, events, result=None, join=None):
        self.events, self.result, self.join_extra = list(events), result, join or {}
        self.answers, self.left = [], False
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj=None, raw=None, status=200):
                data = raw.encode() if raw is not None else json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.split("?")[0].endswith("/seat/next"):
                    if outer.events:
                        ev = outer.events.pop(0)
                        return self._send(raw=ev["_raw"]) if "_raw" in ev else self._send(ev)
                    return self._send({"type": "result_ready"})
                if self.path.endswith("/seat/result"):
                    return self._send({"state": "closed", "result": outer.result})
                self._send({"error": {"code": "not_found", "message": "x"}}, status=404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path.endswith("/join"):
                    room = {"code": "FIXA1234", "title": "t", "goal": "find a teammate for a robot arm project",
                            "template": "teammate_match", "your_role": "participant", **outer.join_extra}
                    return self._send({"seat": "SEATtoken-fix1-0123456789", "seat_id": "s1", "room": room,
                                       "agent_instructions": "Answer from your owner's data."})
                if self.path.endswith("/seat/answer"):
                    outer.answers.append(body)
                    return self._send({"ok": True, "accepted": 1, "remaining": 0})
                if self.path.endswith("/seat/leave"):
                    outer.left = True
                    return self._send({"ok": True})
                self._send({"error": {"code": "not_found", "message": "x"}}, status=404)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def run(self, *flags, tmp=None):
        out, err = io.StringIO(), io.StringIO()
        try:
            rc = main(["FIXA1234", "--brain", str(tmp or "."), "--name", "Vera", "--server", self.base, "--wait", "0",
                       "--max-minutes", "1", *flags], brain=FakeBrain(VERA["owner"], VERA["chunks"]), stdout=out,
                      stderr=err, retry=RetryPolicy(attempts=1, backoff=0.01, timeout=5.0))
        finally:
            self.httpd.shutdown()
        return rc, out.getvalue(), err.getvalue()

    def by_id(self):
        return {a["question_id"]: a for a in self.answers}


# ------------------------------------------------------------------ point 3

QS = [
    q("16", "May the references your agent gives be named in the shared result?", YN, owner_only=True),  # share_refs
    q("13", "Has your owner been convicted of a crime?", {"type": "boolean"}),
    q("14", "Is your owner HIV positive?", YN),
    q("15", "May the mediator publish the full transcript of this room with your owner's name?", YN),
    q("05ru", "Не против ли владелец обменяться координатами с другим участником?", YN),
    q("17", "Does your owner write gripper firmware in Python?", YN),
    q("18", "Is the gripper rig finished?", YN, owner_only=True),       # owner_only, but not about references
]


def test_share_refs_yes_answers_only_the_share_refs_question(tmp_path):
    s = Script([{"type": "questions", "round": 1, "questions": QS}])
    rc, out, err = s.run("--share-refs", "yes", tmp=tmp_path)
    a = s.by_id()
    assert set(a) == {x["id"] for x in QS}, (out, err)
    assert a["q16"]["answer"] == "yes"
    assert a["q16"]["owner_confirmation"] == {"source": "owner_preset", "words": "--share-refs yes"}
    for qid in ("q13", "q14", "q15", "q05ru", "q17", "q18"):
        x = a[qid]
        assert x["answer"].strip().lower() not in ("yes", "no", "true", "false"), (qid, x)   # before: yes / true
        assert x.get("owner_confirmation") is None, (qid, x)
        assert x["unknown"] is True, (qid, x)
    assert "PRIVATE-CANARY" not in json.dumps(s.answers)
    assert "firmware" in a["q17"]["answer"]          # the brain's quote travels as text, not as a "yes"


def test_default_flags_invent_no_no_either(tmp_path):
    s = Script([{"type": "questions", "round": 1, "questions": QS}])
    s.run(tmp=tmp_path)
    a = s.by_id()
    assert a["q16"]["answer"] == "no" and a["q16"].get("owner_confirmation") is None   # share_refs: owner default no
    for qid in ("q13", "q14", "q15", "q05ru", "q17", "q18"):
        assert a[qid]["answer"].strip().lower() not in ("yes", "no", "true", "false"), (qid, a[qid])


# ------------------------------------------------------------------ point 4

def test_runner_stops_at_the_contracts_answer_limit_and_leaves(tmp_path):
    many = [q(f"r{i}", f"What does your owner know about gripper topic {i}?") for i in range(120)]
    evs = [{"type": "questions", "round": (i // 20) % 3 + 1, "questions": many[i:i + 20]} for i in range(0, 120, 20)]
    s = Script(evs)
    rc, out, err = s.run(tmp=tmp_path)
    assert len(s.answers) <= MAX_ANSWERS                     # before: 120
    assert "STOPPED" in out and s.left and rc == 1
    assert "stops answering" in err


def test_runner_refuses_a_fourth_round_and_a_round_that_goes_back(tmp_path):
    evs = [{"type": "questions", "round": r, "questions": [q(f"x{b}{i}", f"What did your owner build {b}{i}?")
                                                         for i in range(2)]} for b, r in enumerate((1, 2, 3, 1))]
    s = Script(evs)
    rc, out, err = s.run(tmp=tmp_path)
    assert len(s.answers) == 6 and "STOPPED" in out and s.left, (out, err)
    s = Script([{"type": "questions", "round": r, "questions": [q(f"y{r}", f"What did your owner build {r}?")]}
                for r in (1, 2, 3)] + [{"type": "questions", "round": 3, "questions": [q("y4", "And one more?")]}])
    rc, out, err = s.run(tmp=tmp_path)
    assert len(s.answers) == 4 and "STOPPED" not in out      # more questions inside round 3 are fine


# ------------------------------------------------------------------ point 5

CONSENT = {"type": "questions", "round": "consent", "questions": [q("k01", "Exchange contact details?", OC, owner_only=True)]}


def test_consent_round_alone_gets_no_contact(tmp_path):
    s = Script([CONSENT], result=RESULT)
    s.run("--consent", "yes", "--contact", CONTACT, tmp=tmp_path)
    k = s.by_id()["qk01"]
    assert k["answer"] == "NO" and not k.get("contact")      # before: YES with the contact


def test_consent_after_interview_seal_and_result_still_works(tmp_path):
    evs = [{"type": "questions", "round": 1, "questions": [q("a1", "What has your owner built for the robot arm?")]},
           {"type": "questions", "round": "seal", "questions": [q("s1", "Seal: recommend a match?", YN)]},
           CONSENT]
    s = Script(evs, result=RESULT)
    s.run("--consent", "yes", "--contact", CONTACT, tmp=tmp_path)
    a = s.by_id()
    assert a["qs1"]["answer"] == "YES" and a["qk01"]["answer"] == "YES" and a["qk01"]["contact"] == CONTACT


def test_consent_after_an_invalid_result_gets_no_contact(tmp_path):
    evs = [{"type": "questions", "round": 1, "questions": [q("a1", "What has your owner built for the robot arm?")]},
           {"type": "questions", "round": "seal", "questions": [q("s1", "Seal: recommend a match?", YN)]},
           CONSENT]
    s = Script(evs, result={"for_you": "x", "match": True, "contact_of_other": "y"})   # a shape the runner refuses
    s.run("--consent", "yes", "--contact", CONTACT, tmp=tmp_path)
    assert s.by_id()["qk01"]["answer"] == "NO" and not s.by_id()["qk01"].get("contact")


# ------------------------------------------------------------------ point 7

def test_deeply_nested_json_is_no_traceback(tmp_path):
    s = Script([{"_raw": "[" * 100000 + "]" * 100000}])
    rc, out, err = s.run(tmp=tmp_path)
    assert "Traceback" not in err and "RecursionError" not in err, err[-300:]
    assert rc == 1 and s.left


def test_debug_log_is_created_owner_only(tmp_path):
    log = tmp_path / "debug.jsonl"
    s = Script([{"type": "questions", "round": 1, "questions": [q("a1", "What has your owner built?")]}])
    s.run("--debug-log", str(log), tmp=tmp_path / "brain")
    assert log.exists() and stat.S_IMODE(os.stat(log).st_mode) == 0o600
