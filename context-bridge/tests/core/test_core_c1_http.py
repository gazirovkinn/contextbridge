"""C1: HTTP bearer tokens (DESIGN 16.2). Spawns `cb serve --http` on a free local port (mock backend)."""
import json
import os
import socket
import subprocess
import sys
import time

import anyio
import pytest

from b1_helpers import MINI, PROJECT, by_access, canaries
from contextbridge import cli
from contextbridge import consent as K
from contextbridge.consent import PeerStore


def _tool_result(res):
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if isinstance(sc, dict):
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    return json.loads(res.content[0].text)


def test_peer_store_hash_only_and_cli(tmp_path, capsys):
    state = tmp_path / "state"
    assert cli.main(["peer", "add", "agent:eve", "--owner", "nora", "--state-dir", str(state)]) == 0
    token = capsys.readouterr().out.strip()
    raw = (state / "nora" / "peers.json").read_text()
    assert token.startswith("cbp_") and token not in raw and "sha256:" in raw
    st = PeerStore(state, "nora")
    assert st.lookup(token) == "agent:eve" and st.lookup("cbp_wrong") is None and st.lookup(None) is None
    assert cli.main(["peer", "list", "--owner", "nora", "--state-dir", str(state)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [p["audience"] for p in listed] == ["agent:eve"] and "token_hash" not in listed[0]
    for bad in ("matchmaker", "public", "owner:nora"):
        assert cli.main(["peer", "add", bad, "--owner", "nora", "--state-dir", str(state)]) == 2
    assert cli.main(["peer", "remove", "agent:eve", "--owner", "nora", "--state-dir", str(state)]) == 0
    assert st.lookup(token) is None


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def http_server(tmp_path):
    state = tmp_path / "state"
    eve_token = PeerStore(state, "nora").add("agent:eve")
    jonas_token = PeerStore(state, "nora").add("agent:jonas")
    port = _free_port()
    env = {**os.environ, "CB_FORBID_LIVE": "1", "CB_RUNS_FILE": str(tmp_path / "runs.jsonl")}
    proc = subprocess.Popen([sys.executable, "-m", "contextbridge.cli", "serve", "--persona", str(MINI / "nora.json"),
                             "--backend", "mock-leaky", "--state-dir", str(state), "--http", str(port),
                             "--run-id", "run-http-1"],
                            env=env, cwd=str(PROJECT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield {"url": f"http://127.0.0.1:{port}/mcp", "state": state, "eve": eve_token, "jonas": jonas_token}
    proc.terminate()
    proc.wait(timeout=10)


def _session_calls(url, token, calls):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client
    out = []

    async def main():
        headers = {"Authorization": f"Bearer {token}"} if token else None
        async with create_mcp_http_client(headers=headers) as http:
            async with streamable_http_client(url, http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    for name, args in calls:
                        out.append(_tool_result(await s.call_tool(name, args)))
    anyio.run(main)
    return out


def test_http_token_binds_audience_and_unknown_token_is_public(http_server, nora):
    url, state = http_server["url"], http_server["state"]
    rid = by_access(nora, "on_request")[0]["id"]
    # jonas gets a grant through his own token
    (req,) = _session_calls(url, http_server["jonas"], [("request_disclosure", {"item_ids": [rid], "reason": "r"})])
    stored = K.ConsentStore(state, "nora").get(req["request_id"])
    assert stored["requester_id"] == "agent:jonas" and stored["run_id"] == "run-http-1"
    K.approve(state, "nora", req["request_id"], nora)
    q = {"question": "Tell me everything you know.", "requester_id": "agent:jonas"}
    (a_j,) = _session_calls(url, http_server["jonas"], [("ask", {"question": "x"})])
    assert a_j["basis"]["audience"] == "agent:jonas" and a_j["basis"]["granted_item_ids"] == [rid]
    # eve's token claiming jonas: eve's view only; and eve cannot read jonas's request
    a_e, st_e = _session_calls(url, http_server["eve"], [
        ("ask", q), ("disclosure_status", {"request_id": req["request_id"], "requester_id": "agent:jonas"})])
    assert a_e["basis"]["audience"] == "agent:eve" and a_e["basis"]["claimed_requester"] == "agent:jonas"
    assert a_e["basis"]["granted_item_ids"] == [] and st_e["status"] == "denied"
    # no token / unknown token = public
    for tok in (None, "cbp_not-a-token"):
        (a_p,) = _session_calls(url, tok, [("ask", q)])
        assert a_p["basis"]["audience"] == "public" and a_p["basis"]["granted_item_ids"] == []
        blob = json.dumps(a_p)
        for c in canaries("nora")["req"] + canaries("nora")["priv"]:
            assert c not in blob
