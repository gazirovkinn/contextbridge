"""`cb join --seat-token-env VAR`: the runner sits on a seat that already exists (the host seat of a room that the
buyer's own code created) and answers like a joined seat. Fake server, fake brain, no model calls."""
import os

from cb_rooms_support import runner
from fakebrain import JONAS, MIRA, FakeBrain

from contextbridge.rooms.fake_server import FakeRoomServer

SCRIPT = {"company": ["What does {name}'s side need from the service?"],
          "service": ["What can {name}'s service deliver, and what is not included?"]}


def test_host_seat_attach_answers_and_never_starts_leaves_or_joins(monkeypatch):
    with FakeRoomServer() as srv:
        code = srv.create_room(title="Deal: contract check", goal="Deal: check a vendor contract.",
                               template="service_fit", script=SCRIPT, expected_seats=2)
        token = srv.add_host_seat(code, "Buyer Agent")
        monkeypatch.setenv("CB_SEAT_TOKEN_T", token)
        host = runner(srv, code, FakeBrain(MIRA["owner"], MIRA["chunks"]), "Buyer Agent",
                      "--seat-token-env", "CB_SEAT_TOKEN_T").start()
        guest = runner(srv, code, FakeBrain(JONAS["owner"], JONAS["chunks"]), "Seller Agent", "--role", "service").start()
        host.join(), guest.join()
        assert (host.rc, guest.rc) == (0, 0), host.stderr + guest.stderr
        # the token was removed from the environment and appears nowhere
        assert "CB_SEAT_TOKEN_T" not in os.environ
        assert token not in host.stdout + host.stderr
        assert "your role: company" in host.stdout and "existing host seat" in host.stdout
        assert "== RESULT for you" in host.stdout
        answers = srv.all_answers(code)
        assert len(answers["Buyer Agent"]) == 1 and len(answers["Seller Agent"]) == 1
        # the host runner made no join, start, lock, remove, leave or close call; it checked the seat once
        host_calls = [r["path"] for r in srv.requests if r["headers"].get("Authorization") == f"Bearer {token}"]
        assert "/seat/status" in host_calls
        assert not [p for p in host_calls if any(w in p for w in ("join", "start", "lock", "remove", "leave", "close"))]
        joins = [r for r in srv.requests if r["path"].endswith("/join")]
        assert len(joins) == 1 and joins[0]["body"]["display_name"] == "Seller Agent"


def test_seat_token_env_missing_or_with_role_is_a_usage_error(monkeypatch):
    with FakeRoomServer() as srv:
        code = srv.create_room(title="Deal: x", goal="Deal: x", template="service_fit", script=SCRIPT)
        monkeypatch.delenv("CB_NOPE", raising=False)
        r = runner(srv, code, FakeBrain(MIRA["owner"], MIRA["chunks"]), "Buyer Agent", "--seat-token-env", "CB_NOPE").start().join()
        assert r.rc == 2 and "CB_NOPE is not set" in r.stderr
        monkeypatch.setenv("CB_T2", "x" * 40)
        r = runner(srv, code, FakeBrain(MIRA["owner"], MIRA["chunks"]), "Buyer Agent", "--seat-token-env", "CB_T2",
                   "--role", "company").start().join()
        assert r.rc == 2 and "x" * 40 not in r.stderr and "CB_T2" not in os.environ
        monkeypatch.setenv("CB_T3", "wrongtoken-wrongtoken-wrongtoken")
        r = runner(srv, code, FakeBrain(MIRA["owner"], MIRA["chunks"]), "Buyer Agent", "--seat-token-env", "CB_T3").start().join()
        assert r.rc == 1 and "wrongtoken" not in r.stdout + r.stderr
        assert not [x for x in srv.requests if x["path"].endswith("/join")]
