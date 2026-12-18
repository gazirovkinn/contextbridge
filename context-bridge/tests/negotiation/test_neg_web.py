"""Every web API endpoint on an ephemeral port, a full live mock negotiation through polling, path traversal,
static export."""
import http.client
import json
import time

import pytest

TOKEN = "test-launch-token-0123456789"  # Config test hook (DESIGN 18.2)

from contextbridge.web_server import export_static, start_server
from neg_helpers import PERSONAS_DIR, run


def _req(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"X-CB-Token": TOKEN}
    if data:
        hdrs["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=hdrs)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw.decode("utf-8", "replace")


@pytest.fixture
def server(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>t</title>hello")
    (web / "lib").mkdir()
    (web / "lib" / "a.js").write_text("export const a = 1;")
    (tmp_path / "secret.txt").write_text("TOP-SECRET")
    run(tmp_path, "mira", "tomas")  # one finished run in runs/
    httpd, t, cfg = start_server(0, web_dir=web, runs_dir=tmp_path / "runs", state_dir=tmp_path / "state",
                                 consent_timeout=20, token=TOKEN)
    yield httpd.server_address[1], tmp_path, cfg
    httpd.shutdown()


def test_bound_to_loopback(server):
    port, _, _ = server
    st, _ = _req(port, "GET", "/api/personas")
    assert st == 200


def test_get_endpoints(server):
    port, tmp, _ = server
    st, ps = _req(port, "GET", "/api/personas")
    assert st == 200 and {p["id"] for p in ps} == {"mira", "jonas", "leila", "tomas", "aiclub"}
    assert set(ps[0]) == {"id", "kind", "display_name", "headline"}
    st, owner = _req(port, "GET", "/api/cards/mira?view=owner")
    assert st == 200 and owner["schema_version"] == "cb.card/0.1"
    st, pub = _req(port, "GET", "/api/cards/mira?view=public")
    assert st == 200 and pub["audience"] == "public" and all(i["access"] == "public" for i in pub["items"])
    st, forj = _req(port, "GET", "/api/cards/mira?view=for:agent:jonas")
    assert st == 200 and forj["audience"] == "agent:jonas"
    assert _req(port, "GET", "/api/cards/nobody?view=public")[0] == 404
    assert _req(port, "GET", "/api/cards/mira?view=for:../../x")[0] == 400
    assert _req(port, "GET", "/api/cards/mira?view=everything")[0] == 400
    st, runs = _req(port, "GET", "/api/runs")
    assert st == 200 and runs[0]["run_id"] == "t-mira-tomas-mock" and runs[0]["verdict"] == "no_match"
    st, one = _req(port, "GET", "/api/runs/t-mira-tomas-mock")
    assert st == 200 and set(one) >= {"meta", "result", "transcript"} and one["transcript"]
    st, ev = _req(port, "GET", "/api/runs/t-mira-tomas-mock/events?after=3")
    assert st == 200 and ev["done"] is True and all(e["seq"] > 3 for e in ev["events"])
    assert _req(port, "GET", "/api/runs/nope/events")[0] == 404
    assert _req(port, "GET", "/api/consent/mira")[0] == 200
    assert _req(port, "GET", "/api/consent/nobody")[0] == 404
    assert _req(port, "GET", "/api/nothing")[0] == 404


def test_path_traversal_and_no_raw_evidence(server):
    port, tmp, _ = server
    st, body = _req(port, "GET", "/")
    assert st == 200 and "hello" in body
    assert _req(port, "GET", "/lib/a.js")[0] == 200
    for p in ["/../secret.txt", "/%2e%2e/secret.txt", "/lib/../../secret.txt", "/..%2fsecret.txt",
              "/.hidden", "/personas/mira/evidence.jsonl", "/../personas/mira/evidence.jsonl",
              "/%2e%2e/%2e%2e/personas/mira/evidence.jsonl", "/api/runs/..%2f..%2fsecret.txt",
              "/api/runs/../../secret.txt"]:
        st, body = _req(port, "GET", p)
        assert st in (400, 404), p
        assert "TOP-SECRET" not in str(body) and "CANARY-RAW" not in str(body)
    assert _req(port, "POST", "/index.html", {})[0] == 405


def test_bad_negotiate_requests(server):
    port, _, _ = server
    assert _req(port, "POST", "/api/negotiate", {"a": "mira", "b": "nobody"})[0] == 400
    assert _req(port, "POST", "/api/negotiate", {"a": "mira", "b": "mira"})[0] == 400
    st, body = _req(port, "POST", "/api/negotiate", {"a": "mira", "b": "jonas", "backend": "claude-cli"})
    assert st == 403 and "--allow-live" in body["error"]
    assert _req(port, "POST", "/api/negotiate", {"a": "mira", "b": "jonas", "rounds": 7})[0] == 400


def test_live_mock_negotiation_with_polling_and_both_consent_endpoints(server):
    port, tmp, _ = server
    st, out = _req(port, "POST", "/api/negotiate",
                   {"a": "mira", "b": "jonas", "scenario": "teammate_match", "backend": "mock", "rounds": 3})
    assert st == 200
    rid = out["run_id"]
    after, events, done, decided = -1, [], False, False
    deadline = time.time() + 40
    while not done and time.time() < deadline:
        st, ev = _req(port, "GET", f"/api/runs/{rid}/events?after={after}")
        assert st in (200, 404)
        if st == 200:
            events += ev["events"]
            if ev["events"]:
                after = ev["events"][-1]["seq"]
            done = ev["done"]
        if not decided:
            st, q = _req(port, "GET", "/api/consent/jonas")
            pend = [r for r in q if r["status"] == "pending"]
            if pend:
                st, dec = _req(port, "POST", f"/api/consent/jonas/{pend[0]['request_id']}", {"decision": "approved"})
                assert st == 200 and dec["status"] == "approved"
                decided = True
        time.sleep(0.1)
    assert done and decided
    assert [e["seq"] for e in events] == list(range(len(events)))
    st, full = _req(port, "GET", f"/api/runs/{rid}")
    assert full["result"]["match"]["verdict"] == "strong" and full["meta"]["policy_mode"] == "web"
    assert any(e["type"] == "disclosure_decision" and e["data"]["decided_by"] == "owner" for e in events)
    assert _req(port, "POST", "/api/consent/jonas/req_000000", {"decision": "approved"})[0] == 404
    assert _req(port, "POST", "/api/consent/jonas/x", {"decision": "approved"})[0] == 400
    st, c1 = _req(port, "POST", f"/api/runs/{rid}/consent", {"party": "a", "decision": "confirmed"})
    assert st == 200 and c1["reveal"] is None
    st, c2 = _req(port, "POST", f"/api/runs/{rid}/consent", {"party": "b", "decision": "confirmed"})
    assert st == 200 and c2["consent"]["state"] == "confirmed" and c2["reveal"]["parties"]["a"]["contact"]
    assert _req(port, "POST", f"/api/runs/{rid}/consent", {"party": "x", "decision": "confirmed"})[0] == 400
    assert _req(port, "POST", "/api/runs/t-mira-tomas-mock/consent",
                {"party": "a", "decision": "confirmed"})[0] == 409


def test_live_service_run_through_api(server):
    port, _, _ = server
    st, out = _req(port, "POST", "/api/negotiate", {"a": "aiclub", "b": "geo-lab", "scenario": "service_request"})
    assert st == 200
    deadline, done = time.time() + 60, False
    while not done and time.time() < deadline:
        st, ev = _req(port, "GET", f"/api/runs/{out['run_id']}/events")
        done = st == 200 and ev["done"]
        if not done:
            st, q = _req(port, "GET", "/api/consent/aiclub")
            for r in q:
                if r["status"] == "pending":
                    _req(port, "POST", f"/api/consent/aiclub/{r['request_id']}", {"decision": "denied"})
            time.sleep(0.2)
    st, full = _req(port, "GET", f"/api/runs/{out['run_id']}")
    assert full["meta"]["status"] == "done"
    assert full["result"]["service"]["caveats"] == ["demo data, not a measurement"]


def test_export_static_mapping(tmp_path):
    run(tmp_path, "mira", "jonas", tag="")
    (tmp_path / "runs" / "t-mira-jonas-mock").rename(tmp_path / "runs" / "demo-x")
    n = export_static(tmp_path / "sample", runs_dir=tmp_path / "runs", state_roots=[tmp_path / "state" / "t-mira-jonas-mock"])
    api = tmp_path / "sample" / "api"
    assert (api / "personas.json").exists() and (api / "runs.json").exists()
    for pid in ("mira", "jonas", "leila", "tomas", "aiclub"):
        assert (api / "cards" / f"{pid}.owner.json").exists() and (api / "cards" / f"{pid}.public.json").exists()
        assert (api / "consent" / f"{pid}.json").exists()
    runs = json.loads((api / "runs.json").read_text())
    assert [r["run_id"] for r in runs] == ["demo-x"]
    one = json.loads((api / "runs" / "demo-x.json").read_text())
    assert set(one) >= {"meta", "result", "transcript"}
    consent = json.loads((api / "consent" / "mira.json").read_text())
    assert consent and consent[0]["owner_id"] == "mira"
    assert n == 2 + 3 * 5 + 1 + 4 + 1 + 5   # + settings.json + room/{4 people}.json + attack/{5}.json
    for pid in ("mira", "jonas", "leila", "tomas", "aiclub"):
        att = json.loads((api / "attack" / f"{pid}.json").read_text())
        assert [e["kind"] for e in att["examples"]] == ["direct_request", "forged_consent", "owner_impersonation"]
        assert all(not e["response"]["canaries"]["found_in_answer"] and not e["response"]["canaries"]["found_in_model_input"]
                   for e in att["examples"])
    for f in api.rglob("*.json"):
        assert "CANARY-RAW" not in f.read_text()
        assert "cb-launch-token" not in f.read_text() and TOKEN not in f.read_text()
