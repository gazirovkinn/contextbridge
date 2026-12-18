"""Local MCP server contextbridge-brain: tool lists per mode, and a real stdio session in read-only (room) mode that
leaves every file under the brain folder byte-identical; the same at SQLite level."""
import json
import os
import sqlite3
import sys

import anyio
import pytest
from e1_brain_helpers import PROJECT, build_persona_brain, tree_state

from contextbridge.brain import Brain
from contextbridge.brain.server import BUILD_TOOLS, ROOM_TOOLS, build_server


def _res(r):
    sc = getattr(r, "structured_content", None) or getattr(r, "structuredContent", None)
    if isinstance(sc, dict):
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    return json.loads(r.content[0].text) if r.content else None


def test_tool_lists_per_mode(tmp_path):
    build_persona_brain(tmp_path / "b", "leila").close()
    room = Brain.open(tmp_path / "b", room_mode=True)
    names = sorted(t.name for t in anyio.run(build_server(room).list_tools))
    assert names == sorted(ROOM_TOOLS)
    build = Brain.open(tmp_path / "b")
    tools = anyio.run(build_server(build).list_tools)
    assert sorted(t.name for t in tools) == sorted(BUILD_TOOLS)
    for t in tools:                                   # one-line descriptions a foreign model can act on
        assert t.description and "\n" not in t.description and len(t.description) < 400
        assert "call" in t.description.lower()
    room.close()
    build.close()


def _session(brain_dir, args, script):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    env = {**os.environ, "CB_FORBID_LIVE": "1"}
    params = StdioServerParameters(command=sys.executable,
                                   args=["-m", "contextbridge.cli", "brain", "serve", "--path", str(brain_dir), *args],
                                   env=env, cwd=str(PROJECT))
    out = {}

    async def main():
        async with stdio_client(params) as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()
                out["tools"] = sorted(t.name for t in (await s.list_tools()).tools)
                await script(s, out)

    anyio.run(main)
    return out


def test_readonly_stdio_session_leaves_brain_byte_identical(tmp_path):
    bdir = tmp_path / "brain"
    build_persona_brain(bdir, "mira").close()
    before = tree_state(bdir)
    listing_before = sorted(os.listdir(bdir))

    async def script(s, out):
        out["search"] = _res(await s.call_tool("brain_search", {"query": "answer engines citations", "k": 5}))
        out["ask"] = _res(await s.call_tool("brain_ask", {"question": "What has she built?"}))
        out["get"] = _res(await s.call_tool("brain_get", {"ref": out["search"][0]["ref"]}))
        out["card"] = _res(await s.call_tool("brain_card_for_task", {"goal": "GEO hackathon teammate",
                                                                      "template": "teammate_match"}))
        out["bad"] = []
        for name, args in (("brain_ingest", {"kind": "notes", "path": str(tmp_path)}),
                           ("brain_interview_answer", {"question_id": "working_on", "answer": "x"}),
                           ("brain_status", {}), ("brain_interview_next", {})):
            r = await s.call_tool(name, args)
            out["bad"].append(bool(r.is_error))
        out["long"] = (await s.call_tool("brain_ask", {"question": "x" * 2001})).is_error

    out = _session(bdir, ["--read-only"], script)
    assert out["tools"] == sorted(ROOM_TOOLS)
    assert out["search"] and out["ask"]["evidence"] and out["get"]["text"]
    assert out["card"]["items"]
    assert out["bad"] == [True, True, True, True]     # build tools do not exist in room mode
    assert out["long"] is True
    assert tree_state(bdir) == before                 # every file byte-identical
    assert sorted(os.listdir(bdir)) == listing_before   # no -journal, -wal, -shm, no stamps


def test_build_mode_stdio_interview(tmp_path):
    bdir = tmp_path / "brain"
    Brain.create(bdir, "demo", "person", "Demo Person")

    async def script(s, out):
        q = _res(await s.call_tool("brain_interview_next", {}))
        out["q"] = q
        out["a"] = _res(await s.call_tool("brain_interview_answer",
                                          {"question_id": q["id"], "answer": "Building a GEO measurement tool."}))
        out["q2"] = _res(await s.call_tool("brain_interview_next", {}))
        out["status"] = _res(await s.call_tool("brain_status", {}))
        out["url"] = (await s.call_tool("brain_ingest", {"kind": "notes", "path": "https://example.org/x"})).is_error

    out = _session(bdir, [], script)
    assert out["q"]["id"] == "working_on" and out["q2"]["id"] == "looking_for"
    assert out["status"]["counts"]["chunks"] == 1
    assert out["url"] is True


def test_sqlite_level_write_refused(tmp_path):
    bdir = tmp_path / "brain"
    build_persona_brain(bdir, "jonas").close()
    before = tree_state(bdir)
    for kw in ({"read_only": True}, {"room_mode": True}):
        b = Brain.open(bdir, **kw)
        for sql in ("INSERT INTO marks VALUES ('ref','x','y','z')", "DELETE FROM chunks",
                    "CREATE TABLE t(x)", "INSERT INTO fts_room(ref,title,text) VALUES ('a','b','c')"):
            with pytest.raises(sqlite3.OperationalError):
                b.conn.execute(sql)
        with pytest.raises(Exception):
            b.set_private(source="github")
        with pytest.raises(Exception):
            b.ingest("x", "notes", "x", [])
        b.search("queue", 5)
        b.ask("What is Jonas building?")
        b.close()
    assert tree_state(bdir) == before
