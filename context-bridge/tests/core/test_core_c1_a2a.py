"""C1 point 8: A2A v1.0 Agent Card shape. The schema below is written by hand from the field tables of A2A 1.0
section 4.4 (AgentCard, AgentInterface, AgentCapabilities, AgentSkill); NOT the official JSON schema (not fetched)."""
import json

import pytest

from b1_helpers import PROJECT
from contextbridge.a2a import MCP_BINDING, agent_card
from contextbridge.policy import public_view

V1_AGENT_CARD = {
    "type": "object",
    "required": ["name", "description", "supportedInterfaces", "version", "capabilities",
                 "defaultInputModes", "defaultOutputModes", "skills"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string"}, "description": {"type": "string"}, "version": {"type": "string"},
        "supportedInterfaces": {"type": "array", "minItems": 1, "items": {
            "type": "object", "required": ["url", "protocolBinding", "protocolVersion"], "additionalProperties": False,
            "properties": {"url": {"type": "string"}, "protocolBinding": {"type": "string"},
                           "protocolVersion": {"type": "string"}, "tenant": {"type": "string"}}}},
        "provider": {"type": "object", "required": ["url", "organization"]},
        "documentationUrl": {"type": "string"}, "iconUrl": {"type": "string"},
        "capabilities": {"type": "object", "additionalProperties": False, "properties": {
            "streaming": {"type": "boolean"}, "pushNotifications": {"type": "boolean"},
            "extensions": {"type": "array"}, "extendedAgentCard": {"type": "boolean"}}},
        "securitySchemes": {"type": "object"}, "securityRequirements": {"type": "array"},
        "defaultInputModes": {"type": "array", "items": {"type": "string"}},
        "defaultOutputModes": {"type": "array", "items": {"type": "string"}},
        "skills": {"type": "array", "items": {
            "type": "object", "required": ["id", "name", "description", "tags"], "additionalProperties": False,
            "properties": {"id": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"},
                           "tags": {"type": "array", "items": {"type": "string"}},
                           "examples": {"type": "array", "items": {"type": "string"}},
                           "inputModes": {"type": "array"}, "outputModes": {"type": "array"},
                           "securityRequirements": {"type": "array"}}}},
        "signatures": {"type": "array"},
    },
}


def _errors(obj):
    import jsonschema
    return [e.message for e in jsonschema.Draft202012Validator(V1_AGENT_CARD).iter_errors(obj)]


def test_generated_card_has_v1_shape_and_is_honest(any_card):
    ac = agent_card(public_view(any_card), url="http://127.0.0.1:9000/mcp")
    assert _errors(ac) == []
    for gone in ("url", "protocolVersion", "preferredTransport", "additionalInterfaces"):
        assert gone not in ac
    (iface,) = ac["supportedInterfaces"]
    assert iface["protocolBinding"] == MCP_BINDING and iface["protocolBinding"] not in ("JSONRPC", "GRPC", "HTTP+JSON")
    # D1: the MCP interface carries the MCP revision, not the A2A version, and a real URL (no mcp+stdio://)
    from contextbridge.a2a import MCP_REVISION
    assert iface["protocolVersion"] == MCP_REVISION and iface["protocolVersion"] != "1.0"
    assert iface["url"] == "http://127.0.0.1:9000/mcp"
    assert "not served" in ac["description"] and "MCP" in ac["description"]
    # bearer mode is declared
    assert ac["securitySchemes"]["bearer"]["httpAuthSecurityScheme"]["scheme"] == "Bearer"
    assert ac["securityRequirements"] == [{"schemes": {"bearer": {"list": []}}}]
    default = agent_card(public_view(any_card))
    assert default["supportedInterfaces"][0]["url"].startswith("http://127.0.0.1:")
    assert "mcp+stdio" not in json.dumps(default)


def _repeated_labels(text):
    import re
    return re.findall(r"\b([A-Z][A-Za-z ]{2,40}):\s*\1:", text or "")


def test_no_description_repeats_a_label(any_card):
    import copy
    card = copy.deepcopy(any_card)
    # the persona data that produced "Looking for: Looking for:" (titles that already carry the label)
    for it in card["items"]:
        if it.get("section") == "looking_for" and not it["title"].startswith("Looking for:"):
            it["title"] = "Looking for: " + it["title"]
    for c in (agent_card(public_view(any_card)), agent_card(public_view(card))):
        texts = [c["description"]] + [s["description"] for s in c["skills"]]
        assert [t for t in texts if _repeated_labels(t)] == []
    assert _repeated_labels("Looking for: Looking for: x") == ["Looking for"]


def test_persona_cards_on_disk_have_no_repeated_label_and_no_pseudo_url():
    for p in sorted((PROJECT / "personas").glob("*/agent-card.json")):
        c = json.loads(p.read_text())
        texts = [c["description"]] + [s["description"] for s in c["skills"]]
        assert [t for t in texts if _repeated_labels(t)] == [], p
        assert "mcp+stdio" not in p.read_text(), p
        assert all(i["protocolVersion"] != "1.0" for i in c["supportedInterfaces"]), p
        assert "securitySchemes" in c, p


def test_persona_agent_cards_on_disk_are_v1():
    cards = sorted((PROJECT / "personas").glob("*/agent-card.json"))
    assert cards
    for p in cards:
        assert _errors(json.loads(p.read_text())) == [], p


def test_mcp_sdk_revision_matches_card():
    from mcp_types.version import LATEST_PROTOCOL_VERSION
    assert MCP_BINDING.endswith(LATEST_PROTOCOL_VERSION)
