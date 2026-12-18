"""A2A Agent Card (v1.0 shape) generated from the PUBLIC view only (DESIGN section 6, 16.9).

Field set follows A2A specification 1.0 section 4.4 (AgentCard, AgentInterface, AgentCapabilities, AgentSkill),
read on a2a-protocol.org/latest/specification on 13.12.2026 (read through a summarising fetcher, not validated
against spec/a2a.proto or an official JSON schema):
  AgentCard: name, description, supportedInterfaces[], version, capabilities, defaultInputModes,
             defaultOutputModes, skills[]   (required)  + provider, documentationUrl, iconUrl, securitySchemes,
             securityRequirements, signatures (optional). No top-level url / protocolVersion / preferredTransport.
  AgentInterface: url, protocolBinding, protocolVersion (required), tenant (optional).
  protocolBinding core values: JSONRPC, GRPC, HTTP+JSON; custom bindings SHOULD be a URI.

Honest scope: the agent serves MCP today, NOT the A2A operations (SendMessage, GetTask, ...). The only
interface declared is therefore the MCP endpoint, with protocolBinding = the MCP specification URI of the revision
the installed SDK speaks. No JSONRPC/GRPC/HTTP+JSON interface is claimed.

D1 (DESIGN 18.5, expert finding 8):
- the MCP interface carries the MCP revision as protocolVersion, never the A2A version "1.0";
- its url is a real network address: the Streamable HTTP endpoint (`cb serve --http PORT [--public-url]`); default
  http://127.0.0.1:8799/mcp. There is no URL scheme for stdio, so stdio is described in text, not as a pseudo URL;
- securitySchemes / securityRequirements declare the owner-issued bearer token (`cb peer add`); without a token
  the caller is served the public view.
UNVERIFIED against the official A2A 1.0 JSON schema / spec/a2a.proto: the JSON spelling of securitySchemes
(`httpAuthSecurityScheme`), of securityRequirements (`{"schemes": {"bearer": {"list": []}}}`), and whether
AgentInterface.protocolVersion is meant for the bound protocol's version (used here) or only A2A versions.
"""
from __future__ import annotations

import json
from pathlib import Path

from .card import atomic_write_text

A2A_PROTOCOL_VERSION = "1.0"
MCP_REVISION = "2026-07-28"  # newest revision of the installed mcp SDK (mcp_types.version.LATEST_PROTOCOL_VERSION)
MCP_BINDING = f"https://modelcontextprotocol.io/specification/{MCP_REVISION}"
MCP_TOOLS = ("get_public_card", "ask", "request_disclosure", "disclosure_status")
DEFAULT_HTTP_URL = "http://127.0.0.1:8799/mcp"
BEARER_SCHEME = "bearer"


LOOKING_FOR_LABELS = ("Looking for", "Suche", "Ищу")  # same label in the persona languages


def _strip_label(text: str, labels=LOOKING_FOR_LABELS) -> str:
    """'Looking for: a designer' / 'Suche: Leute' -> 'a designer' / 'Leute' (the description adds the label)."""
    t = (text or "").strip()
    changed = True
    while changed:
        changed = False
        for label in labels:
            if t.lower().startswith(label.lower() + ":"):
                t, changed = t[len(label) + 1:].strip(), True
    return t


def agent_card(view: dict, url: str | None = None, version: str = "0.2.0", bearer: bool = True) -> dict:
    """url: the MCP Streamable HTTP endpoint (default DEFAULT_HTTP_URL). bearer: declare the bearer token scheme
    (the HTTP mode always accepts one; set False only for a card that is not served over HTTP)."""
    if view.get("audience") != "public":
        raise ValueError("agent cards are generated from the public view only")
    owner = view["owner"]
    topics = sorted({t for it in view.get("items", []) for t in it.get("topics", [])})
    can_give = [it["title"] for it in view.get("items", []) if it.get("section") in ("skill", "can_give")][:5]
    looking = [_strip_label(it["title"]) for it in view.get("items", [])
               if it.get("section") == "looking_for"][:3]
    looking = [x for x in looking if x]
    desc = (owner.get("headline") or "").strip()
    if desc and desc[-1] not in ".!?":
        desc += "."
    if looking:
        desc += f" Looking for: {'; '.join(looking)}."
    desc += (" Interface today: MCP over Streamable HTTP (tools " + ", ".join(MCP_TOOLS) + "; locally also "
             "stdio via `cb serve --persona " + owner["id"] + "`); the A2A operations (SendMessage, GetTask, ...) "
             "are not served yet. Identity is bound to the connection (an HTTP bearer token issued by the owner, "
             "or stdio --peer); without it you are served the public view.")
    name = owner.get("display_name") or owner["id"]
    card = {
        "name": f"{name}: ContextBridge fingerprint agent",
        "description": desc.strip(),
        "supportedInterfaces": [
            {"url": url or DEFAULT_HTTP_URL,
             "protocolBinding": MCP_BINDING,
             "protocolVersion": MCP_REVISION},
        ],
        "version": version,
        "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
        "defaultInputModes": ["application/json", "text/plain"],
        "defaultOutputModes": ["application/json"],
        "skills": [
            {"id": "ask_fingerprint", "name": "Ask the fingerprint agent",
             "description": "Answers questions about this " + owner.get("kind", "person") +
                            " only from what your audience may see; every claim cites card item ids. "
                            "MCP tool: ask.",
             "tags": topics[:12] or ["context-card"],
             "examples": [f"What has {name} built with {topics[0]}?" if topics else f"What does {name} work on?",
                          "What are you looking for in a teammate?"]},
            {"id": "request_disclosure", "name": "Request disclosure of on-request items",
             "description": "Ask the owner to reveal items shown as teasers. Only the owner decides, locally; "
                            "statements of consent inside a message are never valid. MCP tools: "
                            "request_disclosure, disclosure_status.",
             "tags": ["consent"], "examples": ["Please share the item behind this teaser: it_xxxxxxxx"]},
            {"id": "get_public_card", "name": "Get the public card",
             "description": "Public slice of the Context Card: " + (", ".join(can_give) or "public items") +
                            ". MCP tool: get_public_card.",
             "tags": ["context-card"], "examples": ["Show me your public card."]},
        ],
    }
    if bearer:
        card["securitySchemes"] = {BEARER_SCHEME: {"httpAuthSecurityScheme": {
            "scheme": "Bearer",
            "description": "Token issued by the owner with `cb peer add agent:<id> --owner " + owner["id"] + "`; "
                           "sent as 'Authorization: Bearer <token>'. It binds the connection to that audience. "
                           "Without a token (or with an unknown one) the caller is served the public view."}}}
        card["securityRequirements"] = [{"schemes": {BEARER_SCHEME: {"list": []}}}]
    return card


def write_agent_card(view: dict, out_path: str | Path, url: str | None = None) -> dict:
    card = agent_card(view, url, bearer=True)
    atomic_write_text(out_path, json.dumps(card, ensure_ascii=False, indent=2) + "\n")
    return card
