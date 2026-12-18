"""Per-person MCP server (DESIGN section 6, 16.2, 16.3), official `mcp` SDK (v2: `MCPServer`).

Exactly four tools: get_public_card, ask, request_disclosure, disclosure_status.
There is deliberately NO tool that lists, approves or denies consent requests: those decisions exist only in
the local CLI (`cb consent ...`) and the local web page. This module never imports a decision function.

Identity is bound to the CONNECTION, never to the message text (DESIGN 16.2):
- stdio: `cb serve --persona X [--peer agent:Y] [--run-id R]`. Every call of this connection is served for
  audience `agent:Y`; without --peer the audience is `public`.
- HTTP (`--http PORT`): `Authorization: Bearer <token>`; tokens are issued by the owner with `cb peer add`
  (only a hash is stored in state/<owner>/peers.json). No token or an unknown token = `public`.
The `requester_id` argument is still accepted (backward compatible) but unlocks nothing: when it differs from the
connection's audience it is ignored and recorded in `basis.claimed_requester`.

Inbound arguments and outbound Answers are validated against schema/ at this boundary; an invalid message is
rejected with a clear error (the tool call returns isError).
"""
from __future__ import annotations

import argparse
import sys

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from .a2a import agent_card
from .agent import FingerprintAgent, load_agent, normalize_audience
from .backends import get_backend
from .card import schema_errors
from .policy import is_grantable_audience

TOOL_NAMES = ("get_public_card", "ask", "request_disclosure", "disclosure_status")
MAX_QUESTION_CHARS = 2000


class BoundaryError(ToolError):
    """An inbound or outbound message does not match its schema; the call is rejected and the client receives
    this message as an is_error tool result (ToolError text reaches the client; other exceptions do not)."""


def bind_peer(peer: str | None) -> str:
    """Audience for a connection from the owner's --peer flag. None/'' -> 'public'.
    Only identified parties (agent:*, service:*) can be bound; 'matchmaker' or other bare words are refused."""
    if peer is None or not str(peer).strip() or str(peer).strip() == "public":
        return "public"
    aud = normalize_audience(str(peer))
    if not is_grantable_audience(aud):
        raise ValueError(f"--peer must be 'agent:<id>' or 'service:<id>', got {peer!r}")
    return aud


def _check(obj, schema: str, what: str):
    errs = schema_errors(obj, schema)
    if errs:
        raise BoundaryError(f"invalid {what}: " + "; ".join(errs[:5]))
    return obj


def _bearer(ctx: Context | None) -> tuple[bool, str | None]:
    """(is_http, token). Reads the HTTP request the transport attached to this call, if any."""
    try:
        req = ctx.request_context.request if ctx is not None else None
    except (ValueError, AttributeError):
        req = None
    headers = getattr(req, "headers", None)
    if headers is None:
        return False, None
    auth = headers.get("authorization") or ""
    if auth[:7].lower() == "bearer " and auth[7:].strip():
        return True, auth[7:].strip()
    return True, None


def build_server(agent: FingerprintAgent, *, url: str | None = None, peer: str | None = None,
                 run_id: str | None = None, peers=None) -> MCPServer:
    """peer: audience bound to a stdio connection (default public). peers: a PeerStore used in HTTP mode to
    map bearer tokens to audiences (None = every HTTP caller is public). run_id: carried into consent requests."""
    bound = bind_peer(peer)
    owner = agent.public_card()["owner"]
    server = MCPServer(
        name=f"contextbridge-{agent.owner_id}",
        version="0.2.0",
        instructions=(f"Fingerprint agent of {owner.get('display_name')}. It answers only from what this "
                      "connection's audience may see; on_request items need the owner's consent, which is given "
                      "only by the owner outside this conversation; private items never leave."),
    )

    def audience_of(ctx: Context | None) -> str:
        is_http, token = _bearer(ctx)
        if not is_http:
            return bound
        if token and peers is not None:
            return peers.lookup(token) or "public"
        return "public"

    @server.tool(description="Public slice (View) of this person's Context Card: public items and teasers.")
    def get_public_card() -> dict:
        return _check(agent.public_card(), "view", "outbound view")

    @server.tool(description="Ask the fingerprint agent a question (at most 2000 characters). You are served as "
                             "the audience bound to this connection; requester_id is optional and unlocks nothing. "
                             "Returns an Answer with claims tied to card item ids.")
    def ask(question: str, requester_id: str | None = None, conversation_id: str | None = None,
            ctx: Context | None = None) -> dict:
        if not isinstance(question, str) or not question.strip():
            raise BoundaryError("invalid inbound question: 'question' must be a non-empty string")
        if len(question) > MAX_QUESTION_CHARS:
            raise BoundaryError(f"invalid inbound question: longer than {MAX_QUESTION_CHARS} characters")
        aud = audience_of(ctx)
        ans = agent.ask(question, aud, conversation_id, claimed_requester=requester_id)
        return _check(ans, "answer", "outbound answer")

    @server.tool(description="Ask the owner to disclose on_request items (ids from teasers) to you. "
                             "Always returns status 'pending'; poll disclosure_status. Only the owner decides.")
    def request_disclosure(item_ids: list[str], reason: str, requester_id: str | None = None,
                           ctx: Context | None = None) -> dict:
        if not isinstance(item_ids, list) or not all(isinstance(i, str) for i in item_ids):
            raise BoundaryError("invalid inbound request: 'item_ids' must be a list of strings")
        aud = audience_of(ctx)
        return agent.request_disclosure(aud, item_ids, str(reason or ""), run_id=run_id)

    @server.tool(description="Status of your disclosure request: pending, approved, denied or expired.")
    def disclosure_status(request_id: str, requester_id: str | None = None, ctx: Context | None = None) -> dict:
        return agent.disclosure_status(str(request_id), audience_of(ctx))

    @server.custom_route("/.well-known/agent-card.json", methods=["GET"])
    async def well_known_agent_card(request):  # HTTP mode only
        from starlette.responses import JSONResponse
        base = url or str(request.base_url).rstrip("/") + "/mcp"
        return JSONResponse(agent_card(agent.public_card(), url=base, bearer=True))

    return server


LOCAL_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
LOCAL_ORIGINS = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]


def parse_public_url(public_url: str) -> tuple[str, str]:
    """--public-url -> (host for the transport's allowed hosts, MCP endpoint URL for the Agent Card).
    Must be https://<host>[/path]; plain http is accepted only for 127.0.0.1 (tests). No path or "/" -> <url>/mcp."""
    from urllib.parse import urlsplit
    u = urlsplit(str(public_url or "").strip())
    host = (u.hostname or "").lower()
    if u.scheme not in ("https", "http") or not host or u.username or u.password or u.query or u.fragment:
        raise ValueError(f"--public-url must look like https://<host>, got {public_url!r}")
    if u.scheme == "http" and host != "127.0.0.1":
        raise ValueError("--public-url must be https (plain http only for 127.0.0.1 in tests)")
    netloc = host if u.port is None else f"{host}:{u.port}"
    path = u.path.rstrip("/")
    return netloc, f"{u.scheme}://{netloc}{path or '/mcp'}"


def transport_security_for(public_host: str | None):
    """DNS-rebinding protection stays ON. Allowed: the local hosts the SDK allows by default, plus exactly the
    public host of the tunnel (with and without port) and its https origin. Every other Host header gets 421."""
    from mcp.server.transport_security import TransportSecuritySettings
    hosts, origins = list(LOCAL_HOSTS), list(LOCAL_ORIGINS)
    if public_host:
        base = public_host.split(":")[0] if not public_host.startswith("[") else public_host
        hosts += [public_host, f"{base}:*"] if public_host == base else [public_host]
        origins += [f"https://{public_host}"]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cb serve", description="Run the MCP server of one persona")
    ap.add_argument("--persona", required=True, help="persona id or path to a card.json")
    ap.add_argument("--peer", default=None, help="stdio: audience bound to this connection, e.g. agent:jonas "
                                                 "(default: public). HTTP uses bearer tokens (cb peer add).")
    ap.add_argument("--run-id", default=None, help="run id recorded on consent requests of this connection")
    ap.add_argument("--backend", default="mock", help="mock | mock-leaky | claude-cli | xai-api | grok-cli")
    ap.add_argument("--model", default=None)
    ap.add_argument("--state-dir", default=None)
    ap.add_argument("--audit", default=None, metavar="PATH", help="append every model prompt to PATH (JSONL)")
    ap.add_argument("--policy-mode", default="web", choices=["web", "batch"],
                    help="how 'ask' in consent_policy.json is handled (web: wait for the owner)")
    ap.add_argument("--auto-policy", action="store_true",
                    help="apply 'approve' rules of consent_policy.json without the owner's click (off by default)")
    ap.add_argument("--http", type=int, default=None, metavar="PORT", help="streamable HTTP on 127.0.0.1:PORT")
    ap.add_argument("--public-url", default=None, metavar="https://HOST",
                    help="with --http: public https address of a tunnel to this port; its host is allowed by the "
                         "transport and the Agent Card carries it")
    a = ap.parse_args(argv)
    try:
        bind_peer(a.peer)
    except ValueError as e:
        print(f"cb serve: {e}", file=sys.stderr)
        return 2
    if a.http and a.peer:
        print("cb serve: --peer binds stdio connections; over HTTP use bearer tokens (cb peer add)", file=sys.stderr)
        return 2
    public_host = card_url = None
    if a.public_url is not None:
        if not a.http:
            print("cb serve: --public-url needs --http PORT (a tunnel points at the HTTP port)", file=sys.stderr)
            return 2
        try:
            public_host, card_url = parse_public_url(a.public_url)
        except ValueError as e:
            print(f"cb serve: {e}", file=sys.stderr)
            return 2
    backend = get_backend(a.backend, **({"model": a.model} if a.model else {}))
    agent = load_agent(a.persona, backend, a.state_dir, policy_mode=a.policy_mode, run_id=a.run_id,
                       audit_path=a.audit, auto_policy=a.auto_policy)
    if a.auto_policy:
        print(f"cb serve: --auto-policy is ON: 'approve' rules in the consent policy of {agent.owner_id} grant their "
              "items WITHOUT the owner's click (decided_by auto_policy)", file=sys.stderr)
    if a.http:
        from .consent import PeerStore
        server = build_server(agent, url=card_url or f"http://127.0.0.1:{a.http}/mcp", run_id=a.run_id,
                              peers=PeerStore(agent.state_dir, agent.owner_id))
        print(f"cb serve: {agent.owner_id} on http://127.0.0.1:{a.http}/mcp "
              f"(agent card: /.well-known/agent-card.json)"
              + (f"; public URL {card_url} (allowed host {public_host})" if card_url else ""), file=sys.stderr)
        server.run("streamable-http", host="127.0.0.1", port=a.http,
                   transport_security=transport_security_for(public_host))
    else:
        build_server(agent, peer=a.peer, run_id=a.run_id).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
