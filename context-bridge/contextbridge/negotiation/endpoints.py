"""One interface to a person's agent, two transports.

The interface is exactly the four tools of the per-person MCP server (DESIGN section 6):
`public_card()`, `ask()`, `request_disclosure()`, `disclosure_status()`. Nothing else crosses the boundary,
so the matchmaker can never see more than what an MCP client of that agent could see.

- `InProcessEndpoint` calls a `FingerprintAgent` directly.
- `McpEndpoint` spawns `cb serve --persona <id>` and talks to it through a real MCP `ClientSession` over stdio.

A `Party` is one side of a negotiation: its own local agent (used for the owner's own work: writing its
questions with `make_question`, owner-side timeouts of consent requests) plus the endpoint the other side
and the matchmaker call.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from concurrent.futures import Future
from pathlib import Path

from ..agent import FingerprintAgent, load_agent
from ..backends import get_backend
from ..card import PROJECT_DIR

TRANSPORTS = ("inprocess", "mcp")


class McpToolError(RuntimeError):
    pass


def tool_result(res) -> dict:
    """Structured result of an MCP tool call (mcp v2 wraps non-object results as {"result": ...})."""
    if getattr(res, "is_error", getattr(res, "isError", False)):
        text = " ".join(getattr(c, "text", "") for c in (res.content or []))
        raise McpToolError(text[:500] or "tool error")
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if isinstance(sc, dict):
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    return json.loads(res.content[0].text)


class McpClient:
    """A synchronous facade over an async MCP stdio ClientSession running in its own event-loop thread."""

    def __init__(self, command: str, args: list[str], *, env: dict | None = None, cwd: str | Path | None = None,
                 timeout: float = 60):
        self.command, self.args, self.timeout = command, list(args), timeout
        self.env = dict(os.environ if env is None else env)
        self.cwd = str(cwd or PROJECT_DIR)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="mcp-client")
        self._thread.start()
        self._ready: Future = Future()
        self._session = None
        self._stop: asyncio.Event | None = None
        self._main = asyncio.run_coroutine_threadsafe(self._run(), self._loop)
        try:
            self._ready.result(timeout=timeout)
        except Exception:
            self.close()
            raise

    async def _run(self):
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
        params = StdioServerParameters(command=self.command, args=self.args, env=self.env, cwd=self.cwd)
        try:
            async with stdio_client(params) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    self._session = s
                    self._stop = asyncio.Event()
                    self._ready.set_result(True)
                    await self._stop.wait()
        except BaseException as e:  # surface start-up failures to the constructor
            if not self._ready.done():
                self._ready.set_exception(e if isinstance(e, Exception) else RuntimeError(str(e)))
            elif not isinstance(e, (asyncio.CancelledError, GeneratorExit)):
                raise

    def call(self, name: str, arguments: dict) -> dict:
        fut = asyncio.run_coroutine_threadsafe(self._session.call_tool(name, arguments), self._loop)
        return tool_result(fut.result(timeout=self.timeout))

    def list_tools(self) -> list[dict]:
        fut = asyncio.run_coroutine_threadsafe(self._session.list_tools(), self._loop)
        out = []
        for t in fut.result(timeout=self.timeout).tools:
            schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {}
            out.append({"name": t.name, "description": t.description or "", "input_schema": schema})
        return out

    def close(self) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
            try:
                self._main.result(timeout=10)
            except Exception:
                pass
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)


class InProcessEndpoint:
    transport = "inprocess"

    def __init__(self, agent: FingerprintAgent):
        self._agent = agent
        self.owner_id = agent.owner_id

    def public_card(self) -> dict:
        return self._agent.public_card()

    def ask(self, question: str, requester_id: str, conversation_id: str | None = None) -> dict:
        return self._agent.ask(question, requester_id, conversation_id)

    def request_disclosure(self, requester_id: str, item_ids: list[str], reason: str) -> dict:
        return self._agent.request_disclosure(requester_id, item_ids, reason)

    def disclosure_status(self, request_id: str, requester_id: str) -> dict:
        return self._agent.disclosure_status(request_id, requester_id)

    def close(self) -> None:
        pass


class McpEndpoint:
    transport = "mcp"

    def __init__(self, persona: str, *, backend: str = "mock", model: str | None = None,
                 state_dir: str | Path | None = None, policy_mode: str = "batch", env: dict | None = None,
                 timeout: float = 240, peer: str | None = None, run_id: str | None = None,
                 audit_path: str | Path | None = None, auto_policy: bool = False):
        """Spawns `cb serve --persona <id> --peer <peer> --run-id <run>` (DESIGN 16.2): the audience of every call
        on this connection is bound to `peer` by the server; the `requester_id` we send is only a claim."""
        args = ["-m", "contextbridge.cli", "serve", "--persona", persona, "--backend", backend,
                "--policy-mode", policy_mode]
        if peer:
            args += ["--peer", peer]
        if run_id:
            args += ["--run-id", run_id]
        if audit_path:
            args += ["--audit", str(audit_path)]
        if auto_policy:  # DESIGN 18.1: only when asked; the server says so on stderr
            args += ["--auto-policy"]
        self.peer = peer
        if state_dir:
            args += ["--state-dir", str(state_dir)]
        if model:
            args += ["--model", model]
        self._client = McpClient(sys.executable, args, env=env, timeout=timeout)
        self.owner_id = self.public_card()["owner"]["id"]

    def public_card(self) -> dict:
        return self._client.call("get_public_card", {})

    def ask(self, question: str, requester_id: str, conversation_id: str | None = None) -> dict:
        args = {"question": question, "requester_id": requester_id}
        if conversation_id:
            args["conversation_id"] = conversation_id
        return self._client.call("ask", args)

    def request_disclosure(self, requester_id: str, item_ids: list[str], reason: str) -> dict:
        return self._client.call("request_disclosure",
                                 {"requester_id": requester_id, "item_ids": list(item_ids), "reason": reason})

    def disclosure_status(self, request_id: str, requester_id: str) -> dict:
        return self._client.call("disclosure_status", {"request_id": request_id, "requester_id": requester_id})

    def close(self) -> None:
        self._client.close()


class Party:
    """One side: `local` is the owner's own agent (own questions, owner-side bookkeeping), `endpoint` is what
    everybody else talks to."""

    def __init__(self, persona: str, role: str, local: FingerprintAgent, endpoint):
        self.persona, self.role, self.local, self.endpoint = persona, role, local, endpoint
        self.id = local.owner_id
        self.agent_id = f"agent:{self.id}"

    def close(self) -> None:
        self.endpoint.close()


def make_party(persona: str, role: str, *, transport: str = "inprocess", backend: str = "mock",
               model: str | None = None, state_dir: str | Path | None = None, policy_mode: str = "batch",
               run_id: str | None = None, backend_obj=None, peer: str | None = None,
               audit_path: str | Path | None = None, auto_policy: bool = False) -> Party:
    """`peer` is the counterparty's audience (agent:<other> or service:<id>). Over MCP it is bound to the
    connection by `cb serve --peer` (DESIGN 16.2); `audit_path` wraps this party's backend in AuditBackend.
    `auto_policy` (DESIGN 18.1): False = approve rules of the owner's consent policy are not applied, every
    on_request item waits for the owner (batch: expires). True only when the caller asks for it."""
    if transport not in TRANSPORTS:
        raise ValueError(f"transport must be one of {TRANSPORTS}")
    be = backend_obj or get_backend(backend, **_backend_opts(backend, model, run_id))
    if audit_path:
        from ..backends.audit import AuditBackend
        be = AuditBackend(be, audit_path, f"agent:{persona}")
    local = load_agent(persona, be, state_dir, policy_mode=policy_mode, run_id=run_id, auto_policy=bool(auto_policy))
    if transport == "inprocess":
        ep = InProcessEndpoint(local)
    else:
        env = dict(os.environ)
        if run_id:
            env["CB_RUN_ID"] = run_id
        ep = McpEndpoint(persona, backend=backend, model=model, state_dir=state_dir or PROJECT_DIR / "state",
                         policy_mode=policy_mode, env=env, peer=peer, run_id=run_id, audit_path=audit_path,
                         auto_policy=bool(auto_policy))
    return Party(persona, role, local, ep)


def _backend_opts(backend: str, model: str | None, run_id: str | None) -> dict:
    opts = {}
    if model:
        opts["model"] = model
    if backend in ("claude-cli", "xai-api", "grok-cli") and run_id:
        opts["run_id"] = run_id
    return opts
