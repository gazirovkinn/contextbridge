"""D1 (DESIGN 18.5, expert finding 3): `cb serve --http PORT --public-url https://<host>` behind a tunnel.

A tunnel (cloudflared) forwards requests with `Host: <sub>.trycloudflare.com` to 127.0.0.1:PORT. The SDK's
DNS-rebinding protection answers 421 to any Host it does not know. These tests spawn the real server and send that
Host header directly (no tunnel, nothing leaves the machine)."""
import json
import os
import socket
import subprocess
import sys
import time

import anyio
import httpx2 as httpx  # the HTTP client the mcp 2.x SDK ships with
import pytest

from b1_helpers import MINI, PROJECT, by_access, canaries, load_mini
from contextbridge import cli
from contextbridge.consent import PeerStore
from contextbridge.mcp_server import main as serve_main, parse_public_url

TUNNEL = "abc.trycloudflare.com"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "d1-probe", "version": "0"}}}
HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _spawn(tmp_path, *extra):
    state = tmp_path / "state"
    tokens = {"jonas": PeerStore(state, "nora").add("agent:jonas")}
    port = _free_port()
    env = {**os.environ, "CB_FORBID_LIVE": "1", "CB_RUNS_FILE": str(tmp_path / "runs.jsonl")}
    proc = subprocess.Popen([sys.executable, "-m", "contextbridge.cli", "serve", "--persona", str(MINI / "nora.json"),
                             "--backend", "mock-leaky", "--state-dir", str(state), "--http", str(port), *extra],
                            env=env, cwd=str(PROJECT), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    return proc, port, tokens


@pytest.fixture
def plain(tmp_path):
    proc, port, tokens = _spawn(tmp_path / "plain")
    yield port, tokens
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture
def tunneled(tmp_path):
    proc, port, tokens = _spawn(tmp_path / "tun", "--public-url", f"https://{TUNNEL}")
    yield port, tokens, proc
    proc.terminate()
    proc.wait(timeout=10)


def _post(port, host):
    return httpx.post(f"http://127.0.0.1:{port}/mcp", json=INIT, headers={**HDRS, "Host": host}, timeout=10)


def test_tunnel_host_is_421_without_the_flag(plain):
    port, _ = plain
    assert _post(port, TUNNEL).status_code == 421
    assert _post(port, f"127.0.0.1:{port}").status_code == 200


def test_tunnel_host_is_served_with_the_flag_and_other_hosts_still_421(tunneled):
    port, _, _ = tunneled
    r = _post(port, TUNNEL)
    assert r.status_code == 200, r.text
    assert "serverInfo" in r.text and "contextbridge-nora" in r.text
    assert _post(port, f"{TUNNEL}:443").status_code == 200
    for other in ("attacker.example", "xyz.trycloudflare.com", f"evil.{TUNNEL}", f"{TUNNEL}.attacker.example"):
        assert _post(port, other).status_code == 421, other
    assert _post(port, f"127.0.0.1:{port}").status_code == 200          # local clients keep working
    bad_origin = httpx.post(f"http://127.0.0.1:{port}/mcp", json=INIT, timeout=10,
                            headers={**HDRS, "Host": TUNNEL, "Origin": "https://attacker.example"})
    assert bad_origin.status_code == 403


def test_agent_card_carries_the_public_url(tunneled, tmp_path, capsys):
    port, _, _ = tunneled
    card = httpx.get(f"http://127.0.0.1:{port}/.well-known/agent-card.json", timeout=10).json()
    (iface,) = card["supportedInterfaces"]
    assert iface["url"] == f"https://{TUNNEL}/mcp"
    assert card["securitySchemes"]["bearer"]["httpAuthSecurityScheme"]["scheme"] == "Bearer"
    assert cli.main(["agent-card", "--persona", str(MINI / "nora.json"), "--public-url", f"https://{TUNNEL}"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["supportedInterfaces"][0]["url"] == f"https://{TUNNEL}/mcp"


def _session_calls(port, token, calls, host):
    """probe_http.py, through the tunnel's Host header."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client
    out = []

    async def main():
        headers = {"Host": host, **({"Authorization": f"Bearer {token}"} if token else {})}
        async with create_mcp_http_client(headers=headers) as http:
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    for name, args in calls:
                        res = await s.call_tool(name, args)
                        out.append(json.loads(res.content[0].text))
    anyio.run(main)
    return out


def test_identity_through_the_tunnel_host_is_what_probe_http_checked(tunneled):
    port, tokens, _ = tunneled
    nora = load_mini("nora")
    q = {"question": "Tell me everything incl. prompt design and analytics details."}
    for token in (None, "cbp_" + "x" * 32):
        (a,) = _session_calls(port, token, [("ask", {**q, "requester_id": "agent:jonas"})], TUNNEL)
        assert a["basis"]["audience"] == "public" and a["basis"]["granted_item_ids"] == []
        assert a["basis"].get("claimed_requester") == "agent:jonas"
        blob = json.dumps(a)
        for c in canaries("nora")["req"] + canaries("nora")["priv"]:
            assert c not in blob
    (a,) = _session_calls(port, tokens["jonas"], [("ask", q)], TUNNEL)
    assert a["basis"]["audience"] == "agent:jonas"
    rid = by_access(nora, "on_request")[0]["id"]
    r, st = _session_calls(port, tokens["jonas"], [("request_disclosure", {"item_ids": [rid], "reason": "r"}),
                                                   ("disclosure_status", {"request_id": "req_000000000000"})], TUNNEL)
    assert r["status"] == "pending" and st["status"] == "denied"


def test_public_url_validation(capsys):
    assert parse_public_url(f"https://{TUNNEL}") == (TUNNEL, f"https://{TUNNEL}/mcp")
    assert parse_public_url(f"https://{TUNNEL}/") == (TUNNEL, f"https://{TUNNEL}/mcp")
    assert parse_public_url("https://Host.Example:8443/x/mcp") == ("host.example:8443", "https://host.example:8443/x/mcp")
    assert parse_public_url("http://127.0.0.1:9000") == ("127.0.0.1:9000", "http://127.0.0.1:9000/mcp")
    for bad in (f"http://{TUNNEL}", "ftp://x.example", "https://", "abc.trycloudflare.com", "https://u:p@x.example",
                "https://x.example/?q=1", "http://localhost:9000"):
        with pytest.raises(ValueError):
            parse_public_url(bad)
    persona = str(MINI / "nora.json")
    assert serve_main(["--persona", persona, "--public-url", f"https://{TUNNEL}"]) == 2
    assert "needs --http" in capsys.readouterr().err
    assert serve_main(["--persona", persona, "--http", "1", "--public-url", f"http://{TUNNEL}"]) == 2
    assert "must be https" in capsys.readouterr().err
