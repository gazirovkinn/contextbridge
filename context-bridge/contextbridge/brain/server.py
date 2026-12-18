"""Local MCP server `contextbridge-brain` over stdio (official SDK v2, `MCPServer`).

- room mode (`cb brain serve --path DIR --read-only`): exactly brain_search, brain_ask, brain_get,
  brain_card_for_task. The brain is opened with room_mode=True: SQLite `mode=ro` + `query_only`, private chunks
  excluded. No build tool exists in this mode, so no code path of this server can write.
- build mode (`cb brain serve --path DIR`): the same four (owner's view, private included) plus brain_status,
  brain_ingest (paths on this machine only), brain_interview_next, brain_interview_answer.
- owner view (`cb brain serve --path DIR --owner-view`): the four read tools over the owner's own view (private
  included), database opened read-only (`mode=ro` + `query_only`). Server name `contextbridge-brain-owner-view`;
  every description says "OWNER VIEW, never connect this for a room".
No mode has a tool that releases a private mark: releases are the owner's own commands (`cb brain review`).
"""
from __future__ import annotations

import sys
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import Brain, BrainError
from . import interview as iv

ROOM_TOOLS = ("brain_search", "brain_ask", "brain_get", "brain_card_for_task")
BUILD_TOOLS = ROOM_TOOLS + ("brain_status", "brain_ingest", "brain_interview_next", "brain_interview_answer")
INGEST_KINDS = ("claude_export", "memory_export", "notes", "drive")


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except (ValueError, BrainError, FileNotFoundError) as e:
        raise ToolError(str(e)) from None


OWNER_VIEW_NAME = "contextbridge-brain-owner-view"
OWNER_VIEW_TAG = "OWNER VIEW, never connect this for a room: private material included. "


def build_server(brain: Brain, owner_view: bool = False) -> MCPServer:
    owner = brain.owner
    room = brain.room_mode
    if owner_view and (room or not brain.read_only):
        raise BrainError("owner view needs a brain opened read_only=True, room_mode=False")
    tag = OWNER_VIEW_TAG if owner_view else ""
    server = MCPServer(
        name=OWNER_VIEW_NAME if owner_view else "contextbridge-brain", version="0.1.0",
        instructions=(f"Second brain of {owner.get('display_name')} ({owner.get('kind')}). "
                      + ("Room mode: read-only; answer room questions only from these tools; private material is "
                         "not reachable. " if room else
                         (tag + "Read-only. " if owner_view else
                          "Build mode: the owner's own view, including private. "))
                      + "Every answer carries evidence refs (br:<source>:<id>) with verbatim quotes; unknown=true "
                        "means the brain has nothing on it: do not guess."))

    @server.tool(description=tag + "Full-text search of the owner's brain; call it to find which notes, chats or documents "
                             "mention a topic. Returns [{ref, title, snippet, kind, source, date, score}].")
    def brain_search(query: str, k: int = 8) -> list[dict]:
        return _guard(brain.search, str(query)[:2000], int(k))

    @server.tool(description=tag + "Ask one question about the owner (max 2000 characters); call it to answer a room "
                             "question. Returns {answer, evidence: [{ref, quote}], confidence, unknown}; quotes are "
                             "verified verbatim by code, unknown=true means no evidence.")
    def brain_ask(question: str) -> dict:
        return _guard(brain.ask, question)

    @server.tool(description=tag + "Read one chunk of the brain by its ref (br:<source>:<8 hex>); call it to check the "
                             "exact text behind an evidence ref. Returns null when the ref is unknown or not visible.")
    def brain_get(ref: str) -> dict | None:
        return _guard(brain.get, str(ref))

    @server.tool(description=tag + "Build a short task card about the owner for a room goal; call it once when you join a "
                             "room. template: teammate_match | shortlist | service_fit | open. Returns items with "
                             "evidence refs and an unknown list.")
    def brain_card_for_task(goal: str, template: str = "open") -> dict:
        return _guard(brain.card_for_task, goal, template)

    if room or owner_view:
        return server

    @server.tool(description="Show the brain's manifest (owner, sources with counts and dates, private counts); "
                             "call it to see what the brain already contains.")
    def brain_status() -> dict:
        return brain.manifest

    @server.tool(description="Add a local source to the brain: kind claude_export (zip or folder), memory_export "
                             "(file), notes (folder, e.g. Obsidian) or drive (local Drive copy); path must be a "
                             "path on this machine. Call it when the owner points you at their data.")
    def brain_ingest(kind: str, path: str, name: str | None = None) -> list[dict]:
        from .cli import ingest_into
        if kind not in INGEST_KINDS:
            raise ToolError(f"kind must be one of {INGEST_KINDS}")
        if "://" in path or path.startswith("\\\\"):
            raise ToolError("only paths on this machine are accepted (no URLs, no network shares)")
        p = Path(path).expanduser()
        if not p.exists():
            raise ToolError(f"no such path on this machine: {path}")
        if p.resolve().is_relative_to(brain.path.resolve()):
            raise ToolError("refusing to ingest the brain folder itself")
        key = {"claude_export": "claude_export", "memory_export": "memory_export", "notes": "notes",
               "drive": "drive"}[kind]
        from . import privacy as pv
        _guard(pv.ensure_mode, brain)     # FIX1 point 2: a mode (default careful) before the first chunk is written
        res = _guard(ingest_into, brain, **{key: str(p)}, name=name)
        _guard(pv.refresh, brain)
        return res

    @server.tool(description="Get the next unanswered interview question for the owner; call it, ask the owner "
                             "the question in their words, then save the reply with brain_interview_answer.")
    def brain_interview_next() -> dict:
        q = iv.next_question(brain)
        return q if q else {"done": True}

    @server.tool(description="Save the owner's own answer to one interview question; call it right after the owner "
                             "replied to a brain_interview_next question. Stored as self-reported; never invent one.")
    def brain_interview_answer(question_id: str, answer: str) -> dict:
        from . import privacy as pv
        _guard(pv.ensure_mode, brain)
        res = _guard(iv.save_answers, brain, {str(question_id): str(answer)})
        _guard(pv.refresh, brain)
        return res

    return server


def main(a) -> int:
    from ..backends import get_backend
    backend = get_backend(a.backend, **({"model": a.model} if a.model else {}))
    path = Path(a.path).expanduser() if a.path else None
    if path is None:
        print("cb brain serve: --path DIR is required", file=sys.stderr)
        return 2
    owner_view = bool(getattr(a, "owner_view", False))
    if owner_view and a.read_only:
        print("cb brain serve: choose --read-only (room) or --owner-view (you), not both", file=sys.stderr)
        return 2
    brain = Brain.open(path, read_only=a.read_only or owner_view, room_mode=a.read_only, backend=backend)
    label = ("room mode, read-only" if a.read_only else
             "OWNER VIEW, read-only, private included: never connect this for a room" if owner_view else "build mode")
    print(f"cb brain serve: {path} ({label}) on stdio", file=sys.stderr)
    build_server(brain, owner_view=owner_view).run("stdio")
    return 0
