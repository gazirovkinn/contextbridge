"""C3 round 2, web side: Cache-Control on every response, run order, /api/settings with the server block,
/api/room, and the allowed live path (claude-cli) with a fake runner (no model call)."""
import http.client
import json
import time

import pytest

TOKEN = "test-launch-token-0123456789"  # Config test hook (DESIGN 18.2)

from contextbridge.negotiation.orchestrator import run_negotiation
from contextbridge.web_server import FIRST_RUN, sort_runs, start_server


def _raw(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"X-CB-Token": TOKEN}
    if data:
        hdrs["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=hdrs)
    r = c.getresponse()
    raw = r.read()
    headers = dict(r.getheaders())
    c.close()
    try:
        return r.status, json.loads(raw), headers
    except ValueError:
        return r.status, raw.decode("utf-8", "replace"), headers


@pytest.fixture
def web(tmp_path):
    w = tmp_path / "web"
    w.mkdir()
    (w / "index.html").write_text("<!doctype html>x")
    (w / "app.js").write_text("1;")
    (w / "style.css").write_text("a{}")
    return w


def _start(tmp_path, web, **kw):
    httpd, _, cfg = start_server(0, web_dir=web, runs_dir=tmp_path / "runs", state_dir=tmp_path / "state",
                                 token=TOKEN, **kw)
    return httpd, httpd.server_address[1], cfg


def test_no_store_on_every_response(tmp_path, web):
    httpd, port, _ = _start(tmp_path, web)
    try:
        for path in ("/", "/app.js", "/style.css", "/api/personas", "/api/settings", "/api/runs",
                     "/api/room/mira", "/api/nothing", "/missing.js"):
            st, _, h = _raw(port, "GET", path)
            assert "no-store" in h.get("Cache-Control", ""), (path, st, h)
        assert "Clear-Site-Data" in _raw(port, "GET", "/")[2]
        assert "Clear-Site-Data" not in _raw(port, "GET", "/app.js")[2]
    finally:
        httpd.shutdown()


def test_runs_order_mock_first_then_mock_then_live():
    runs = [{"run_id": r, "created_at": c} for r, c in [
        ("demo-live-aiclub-geo", "2026-12-12T22:00:00Z"), ("run-x", "2026-12-12T23:00:00Z"),
        ("demo-mock-jonas-tomas", "1"), ("demo-live-mira-jonas", "2"), ("demo-mock-aiclub-geo", "1"),
        ("demo-mock-mira-leila", "1"), (FIRST_RUN, "0"), ("run-a", "2026-12-12T21:00:00Z")]]
    ids = [r["run_id"] for r in sort_runs(runs)]
    assert ids[0] == "demo-mock-mira-jonas"
    kinds = ["mock" if i.startswith("demo-mock") else "live" if i.startswith("demo-live") else "other" for i in ids]
    assert kinds == sorted(kinds, key=["mock", "live", "other"].index)
    assert ids.index("demo-mock-mira-leila") < ids.index("demo-mock-jonas-tomas") < ids.index("demo-mock-aiclub-geo")
    assert ids[-2:] == ["run-x", "run-a"]  # other runs newest first


@pytest.mark.parametrize("allow", [False, True])
def test_settings_server_block(tmp_path, web, allow):
    httpd, port, _ = _start(tmp_path, web, allow_live=allow)
    try:
        st, s, _ = _raw(port, "GET", "/api/settings")
        assert st == 200
        assert s["asked"]["match_weight"] == 1.0 and s["model_adjustment"]["enabled"] is False
        assert s["matchmaker"]["hide_names"] is True and s["rounds_max"] == 3
        assert s["server"]["live_backends_allowed"] is allow and s["server"]["default_backend"] == "mock"
        assert ("claude-cli" in s["server"]["backends"]) is allow
        assert s["server"]["auto_policy"] is False
    finally:
        httpd.shutdown()


def test_room_endpoint(tmp_path, web):
    httpd, port, _ = _start(tmp_path, web)
    try:
        st, r, _ = _raw(port, "GET", "/api/room/mira?top=2&seed=3")
        assert st == 200 and r["me"] == "mira" and r["seed"] == 3 and len(r["candidates"]) == 2
        assert r["method"].startswith("all candidates collected, shuffled")
        c = r["candidates"][0]
        assert set(c) >= {"id", "display_name", "kind", "score", "verdict", "score_parts", "overlap_topics",
                          "covers_my_needs", "i_cover_their_needs"}
        assert _raw(port, "GET", "/api/room/nobody")[0] == 404
        assert _raw(port, "GET", "/api/room/mira?top=x")[0] == 400
    finally:
        httpd.shutdown()


def test_live_backend_allowed_path_runs_and_is_pollable(tmp_path, web):
    """The page's flow with backend claude-cli on a server started with --allow-live. A fake runner stands in for
    the model (it runs the real orchestrator on mock but records which backend the server asked for)."""
    seen = {}

    def fake_runner(a, b, **kw):
        seen.update(kw, a=a, b=b)
        time.sleep(0.3)  # the page polls while the run is going
        return run_negotiation(a, b, **dict(kw, backend="mock"))

    httpd, port, cfg = _start(tmp_path, web, allow_live=True, runner=fake_runner, consent_timeout=1)
    try:
        st, body, _ = _raw(port, "POST", "/api/negotiate", {"a": "mira", "b": "jonas", "backend": "claude-cli",
                                                            "rounds": 1})
        assert st == 200 and body["run_id"].startswith("run-")
        rid, after, events, done = body["run_id"], -1, [], False
        for _ in range(200):
            st, ev, _ = _raw(port, "GET", f"/api/runs/{rid}/events?after={after}")
            if st == 200:
                events += ev["events"]
                after = events[-1]["seq"] if events else after
                if ev["done"]:
                    done = True
                    break
            time.sleep(0.05)
        assert done and seen["backend"] == "claude-cli" and seen["a"] == "mira" and seen["rounds"] == 1
        assert [e["seq"] for e in events] == list(range(len(events)))
        assert any(e["type"] == "result" for e in events)
    finally:
        httpd.shutdown()


def test_live_backend_refused_without_flag(tmp_path, web):
    httpd, port, _ = _start(tmp_path, web)
    try:
        st, body, _ = _raw(port, "POST", "/api/negotiate", {"a": "mira", "b": "jonas", "backend": "claude-cli"})
        assert st == 403 and "allow-live" in body["error"] and "mock" in body["error"]
        assert _raw(port, "POST", "/api/negotiate", {"a": "mira", "b": "jonas", "backend": "xai-api"})[0] == 400
    finally:
        httpd.shutdown()
