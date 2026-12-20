"""The local web UI's "Build a brain from a website" form: POST /api/snapshot runs the same code as
`cb brain snapshot --site`, behind the launch token, and refuses local and private hosts unless the test hook allows
the fixture site on 127.0.0.1. Offline."""
import http.client
import json

import pytest
from snapshot_site import SiteServer

from contextbridge.web_server import _public_host, start_server

TOKEN = "snapshot-web-token-0123456789"


def rq(port, body, token=TOKEN):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    data = json.dumps(body).encode()
    headers = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", "Content-Length": str(len(data))}
    if token:
        headers["X-CB-Token"] = token
    c.request("POST", "/api/snapshot", body=data, headers=headers)
    r = c.getresponse()
    out = (r.status, json.loads(r.read()))
    c.close()
    return out


def _server(tmp_path, allow_private):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><html><head></head><body>x</body></html>")
    return start_server(0, web_dir=web, runs_dir=tmp_path / "runs", state_dir=tmp_path / "state", token=TOKEN,
                        snapshot_delay=0, snapshot_allow_private=allow_private)


def test_form_builds_and_reports(tmp_path):
    httpd, _, _ = _server(tmp_path, True)
    port = httpd.server_address[1]
    try:
        with SiteServer() as s:
            assert rq(port, {"url": s.base, "max_pages": 10}, token=None)[0] == 403
            st, res = rq(port, {"url": s.base, "max_pages": 10})
    finally:
        httpd.shutdown()
    assert st == 200, res
    assert len(res["pages"]) == 6 and res["askable"] > 0 and res["private"] >= 1
    assert any(x["why"] == "robots.txt disallows it" for x in res["left_out"])
    assert len(res["dropped_sentences"]) == 1 and res["items"]
    assert all(i["from"].startswith(s.base) for i in res["items"])
    assert (tmp_path / "state" / "snapshots" / res["owner"] / "brain.json").is_file()


def test_form_refuses_local_hosts_and_bad_input(tmp_path):
    httpd, _, _ = _server(tmp_path, False)
    port = httpd.server_address[1]
    try:
        for body in ({"url": "http://127.0.0.1:9/"}, {"url": "http://localhost/"}, {"url": "http://10.0.0.1/"},
                     {"url": "ftp://example.org/"}, {"url": ""}, {"url": "https://example.org", "max_pages": 99}):
            st, res = rq(port, body)
            assert st == 400, (body, res)
    finally:
        httpd.shutdown()
    assert not (tmp_path / "state" / "snapshots").exists()


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://[::1]/", "http://192.168.1.10/", "http://169.254.169.254/"])
def test_public_host_check(url):
    assert not _public_host(url)
