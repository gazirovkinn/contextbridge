"""F4: the page's "Second brain" endpoints on a real server. GET /api/brain/{id} and POST /api/brain/{id}/ask sit
behind the same gate as the other owner endpoints (403 without the launch token, 421 for a foreign Host), open the
four fictional brains read-only by id, answer on the offline mock only, and the room view never returns a private
fragment that the owner view returns for the same question. The brain files stay byte-identical."""
import hashlib
import http.client
import json

import pytest

from contextbridge.web_server import BRAIN_IDS, BRAINS_DIR, start_server

TOKEN = "f4-brain-token-0123456789abcdef"
# questions whose answer sits in a fictional persona's private/ notes (owner view answers, room view must not)
PRIVATE_QUESTIONS = [("mira", "Did Mira see a doctor about insomnia?"),
                     ("mira", "What is Mira's freelance income?")]


def rq(port, method, path, *, headers=None, body=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host if host is not None else f"127.0.0.1:{port}")
    data = None if body is None else json.dumps(body).encode()
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    if data is not None:
        c.putheader("Content-Length", str(len(data)))
    c.endheaders(data)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw.decode("utf-8", "replace")


def J(token=TOKEN):
    h = {"Content-Type": "application/json"}
    if token:
        h["X-CB-Token"] = token
    return h


def _hashes():
    return {str(p.relative_to(BRAINS_DIR)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(BRAINS_DIR.rglob("*")) if p.is_file()}


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("brainweb")
    web = tmp / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><html><head></head><body>x</body></html>")
    httpd, _, _ = start_server(0, web_dir=web, runs_dir=tmp / "runs", state_dir=tmp / "state", token=TOKEN)
    yield httpd.server_address[1]
    httpd.shutdown()


def test_gate_token_and_host(srv):
    assert rq(srv, "GET", "/api/brain/mira")[0] == 403
    assert rq(srv, "POST", "/api/brain/mira/ask", headers=J(token=None), body={"question": "x", "view": "room"})[0] == 403
    assert rq(srv, "GET", "/api/brain/mira", headers={"X-CB-Token": "wrong-token-wrong-token"})[0] == 403
    assert rq(srv, "GET", "/api/brain/mira", headers={"X-CB-Token": TOKEN}, host="evil.example:80")[0] == 421
    assert rq(srv, "POST", "/api/brain/mira/ask", headers=J(), body={"question": "x", "view": "room"},
              host="evil.example")[0] == 421
    assert rq(srv, "GET", "/api/brain/mira", headers={"X-CB-Token": TOKEN, "Origin": "http://evil.example"})[0] == 403


def test_only_the_four_fictional_brains_by_id(srv):
    for bad in ("tomas", "..", "%2e%2e%2fpersonas", "brains", "mira%2f..%2fjonas"):
        st, _ = rq(srv, "GET", f"/api/brain/{bad}", headers={"X-CB-Token": TOKEN})
        assert st in (400, 404), bad
    st, body = rq(srv, "POST", "/api/brain/mira/ask", headers=J(), body={"question": "q", "view": "owner",
                                                                       "path": "/etc", "backend": "claude-cli"})
    assert st == 200 and body["engine"] == "mock"


def test_status_summary(srv):
    for bid in BRAIN_IDS:
        st, s = rq(srv, "GET", f"/api/brain/{bid}", headers={"X-CB-Token": TOKEN})
        assert st == 200, s
        assert s["id"] == bid and s["privacy_mode"] in ("all", "careful") and s["sources"]
        c = s["counts"]
        assert c["askable"] + c["private"] == c["chunks"] == sum(x["chunks"] for x in s["sources"])
        assert all({"name", "documents", "chunks", "private_chunks", "first_date", "last_date"} <= set(x)
                   for x in s["sources"])


def test_question_validation(srv):
    ask = lambda body: rq(srv, "POST", "/api/brain/mira/ask", headers=J(), body=body)[0]
    assert ask({"question": "x" * 2001, "view": "room"}) == 400
    assert ask({"question": "   ", "view": "room"}) == 400
    assert ask({"question": 5, "view": "room"}) == 400
    assert ask({"question": "What did Mira build?", "view": "admin"}) == 400
    assert ask({"question": "x" * 2000, "view": "room"}) == 200


def test_room_view_never_returns_what_the_owner_view_returns_privately(srv):
    before = _hashes()
    for bid, q in PRIVATE_QUESTIONS:
        st, own = rq(srv, "POST", f"/api/brain/{bid}/ask", headers=J(), body={"question": q, "view": "owner"})
        assert st == 200 and own["unknown"] is False and own["evidence"], own
        assert own["private_included"] is True
        st, room = rq(srv, "POST", f"/api/brain/{bid}/ask", headers=J(), body={"question": q, "view": "room"})
        assert st == 200 and room["private_included"] is False
        blob = json.dumps(room)
        for e in own["evidence"]:
            assert e["ref"] not in blob and e["quote"] not in blob
        assert room["unknown"] is True and room["evidence"] == []
    # an ordinary question is answered in both views with evidence
    st, room = rq(srv, "POST", "/api/brain/mira/ask", headers=J(),
                  body={"question": "What has Mira measured about AI answer engines?", "view": "room"})
    assert st == 200 and room["unknown"] is False and room["evidence"]
    for bid in BRAIN_IDS:
        assert rq(srv, "GET", f"/api/brain/{bid}", headers={"X-CB-Token": TOKEN})[0] == 200
    assert _hashes() == before
