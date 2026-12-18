"""D1 (DESIGN 18.1, expert finding 1): consent is decided per item; auto-approval is off by default.

The evaluator's probe (evals/_scratch_proto/probe_mcp.py): `cb serve --persona mira --peer agent:jonas`, then one
request_disclosure for all 12 teasers. Mira's policy gives `ask` for "Prompt design" and "Analytics" alone, yet the
batch was approved in full with decided_by auto_policy, because the rule was matched against the UNION of the
topics of all requested items. These tests reproduce that probe over a real stdio MCP session and in process.
"""
import json
import os
import subprocess
import sys

import anyio
import pytest

from b1_helpers import PROJECT
from contextbridge import cli
from contextbridge import consent as K
from contextbridge.agent import FingerprintAgent, load_agent
from contextbridge.backends import get_backend

MIRA_DIR = PROJECT / "personas" / "mira"


@pytest.fixture
def mira():
    return json.loads((MIRA_DIR / "card.json").read_text("utf-8"))


@pytest.fixture
def mira_policy():
    return json.loads((MIRA_DIR / "consent_policy.json").read_text("utf-8"))


def _ids(card, access):
    return [it["id"] for it in card["items"] if it["access"] == access]


def _expected_split(card, policy, audience="agent:jonas"):
    """Independent of consent.py: which on_request items does a rule approve when the item is requested ALONE."""
    approve, ask = [], []
    for it in card["items"]:
        if it["access"] != "on_request":
            continue
        hit = None
        for r in policy["rules"]:
            if audience.startswith(r.get("audience_prefix", "")) and \
                    ("topics_any" not in r or set(it["topics"]) & set(r["topics_any"])) and \
                    ("sections_any" not in r or it["section"] in r["sections_any"]):
                hit = r["decision"]
                break
        (approve if (hit or policy["default"]) == "approve" else ask).append(it["id"])
    return approve, ask


def _title(card, i):
    return next(it["title"] for it in card["items"] if it["id"] == i)


def _granted_in_store(state, owner="mira"):
    path = state / owner / "grants.json"
    if not path.exists():
        return set()
    return {i for g in json.loads(path.read_text()) for i in g["item_ids"]}


# ------------------------------------------------------------------ the probe, in process

def test_mira_split_is_what_the_evaluator_saw(mira, mira_policy):
    approve, ask = _expected_split(mira, mira_policy)
    assert len(approve) + len(ask) == 12
    assert sorted(_title(mira, i) for i in ask) == ["Analytics", "Prompt design"]


def test_batch_of_12_with_auto_policy_grants_only_items_whose_own_rule_approves(mira, mira_policy, state_dir):
    approve, ask = _expected_split(mira, mira_policy)
    a = FingerprintAgent(mira, get_backend("mock"), state_dir, consent_policy=mira_policy, policy_mode="web",
                         auto_policy=True)
    r = a.request_disclosure("agent:jonas", _ids(mira, "on_request"), "project")
    st = a.disclosure_status(r["request_id"], "agent:jonas")
    assert st["status"] == "pending"                      # partly decided: two items wait for Mira
    assert st["granted_item_ids"] == sorted(approve)
    assert st["pending_item_ids"] == ask
    assert _granted_in_store(state_dir).isdisjoint(ask)
    store = K.ConsentStore(state_dir, "mira")
    assert [(e["decision"], e["decided_by"]) for e in store.item_events(r["request_id"])] == \
        [("approved", "auto_policy")]
    # Mira approves the rest herself, later: the request closes, attributed to her
    out = K.approve(state_dir, "mira", r["request_id"], mira)
    assert out["status"] == "approved" and out["decided_by"] == "owner" and out["pending_item_ids"] == []
    st = a.disclosure_status(r["request_id"], "agent:jonas")
    assert st["status"] == "approved" and st["granted_item_ids"] == sorted(approve + ask)


def test_batch_mode_expires_ask_items_and_never_attributes_a_grant_to_timeout(mira, mira_policy, state_dir):
    approve, ask = _expected_split(mira, mira_policy)
    a = FingerprintAgent(mira, get_backend("mock"), state_dir, consent_policy=mira_policy, policy_mode="batch",
                         auto_policy=True)
    r = a.request_disclosure("agent:jonas", _ids(mira, "on_request"), "project")
    st = a.disclosure_status(r["request_id"], "agent:jonas")
    assert st == {"request_id": r["request_id"], "status": "approved", "granted_item_ids": sorted(approve),
                  "pending_item_ids": []}
    store = K.ConsentStore(state_dir, "mira")
    assert store.item_state(r["request_id"])["expired"] == ask
    last = store.get(r["request_id"])
    assert last["status"] == "approved" and last["decided_by"] == "auto_policy"
    assert _granted_in_store(state_dir).isdisjoint(ask)


def test_auto_policy_is_off_by_default(mira, mira_policy, state_dir):
    a = FingerprintAgent(mira, get_backend("mock"), state_dir, consent_policy=mira_policy, policy_mode="web")
    assert a.auto_policy is False
    assert load_agent("mira", get_backend("mock"), state_dir).auto_policy is False
    r = a.request_disclosure("agent:jonas", _ids(mira, "on_request"), "project")
    st = a.disclosure_status(r["request_id"], "agent:jonas")
    assert st["status"] == "pending" and st["granted_item_ids"] == []
    assert st["pending_item_ids"] == _ids(mira, "on_request")
    assert _granted_in_store(state_dir) == set()
    # batch mode, auto off: everything on_request expires, nothing disclosed
    b = FingerprintAgent(mira, get_backend("mock"), state_dir / "b", consent_policy=mira_policy, policy_mode="batch")
    rb = b.request_disclosure("agent:jonas", _ids(mira, "on_request"), "project")
    assert b.disclosure_status(rb["request_id"], "agent:jonas")["status"] == "expired"
    assert _granted_in_store(state_dir / "b") == set()


def test_deny_rules_still_apply_without_auto_policy(mira, state_dir):
    pol = {"rules": [{"audience_prefix": "service:", "decision": "deny"},
                     {"audience_prefix": "agent:", "topics_any": ["analytics"], "decision": "deny"},
                     {"audience_prefix": "agent:", "topics_any": ["geo"], "decision": "approve"}], "default": "ask"}
    a = FingerprintAgent(mira, get_backend("mock"), state_dir, consent_policy=pol, policy_mode="web")
    analytics = next(i for i in _ids(mira, "on_request") if _title(mira, i) == "Analytics")
    geo = next(it["id"] for it in mira["items"] if it["access"] == "on_request" and it["topics"] == ["geo"])
    r = a.request_disclosure("agent:jonas", [analytics, geo], "x")
    st = a.disclosure_status(r["request_id"], "agent:jonas")
    assert st["granted_item_ids"] == [] and st["pending_item_ids"] == [geo]     # approve rule ignored: waits
    assert K.ConsentStore(state_dir, "mira").item_state(r["request_id"])["denied"] == [analytics]
    r2 = a.request_disclosure("service:geo-lab", [geo], "x")
    assert a.disclosure_status(r2["request_id"], "service:geo-lab")["status"] == "denied"


def test_owner_approves_a_subset_then_the_rest(mira, mira_policy, tmp_path, capsys, monkeypatch):
    state = tmp_path / "state"
    a = FingerprintAgent(mira, get_backend("mock"), state, consent_policy=mira_policy, policy_mode="web")
    ids = _ids(mira, "on_request")[:3]
    r = a.request_disclosure("agent:jonas", ids, "x")
    base = ["consent", "approve", "--owner", "mira", "--state-dir", str(state), "--request", r["request_id"]]
    assert cli.main(base + ["--items", ids[1]]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "pending" and out["granted_item_ids"] == [ids[1]] and out["pending_item_ids"] == [ids[0], ids[2]]
    st = a.disclosure_status(r["request_id"], "agent:jonas")
    assert st["status"] == "pending" and st["granted_item_ids"] == [ids[1]] and st["pending_item_ids"] == [ids[0], ids[2]]
    assert ids[1] in {it["id"] for it in a.view_for("agent:jonas")["items"]}
    # deny one of the rest, approve the last one
    assert cli.main(["consent", "deny", "--owner", "mira", "--state-dir", str(state), "--request", r["request_id"],
                     "--items", ids[0]]) == 0
    capsys.readouterr()
    assert cli.main(base) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "approved" and out["decided_by"] == "owner"
    st = a.disclosure_status(r["request_id"], "agent:jonas")
    assert st == {"request_id": r["request_id"], "status": "approved", "granted_item_ids": sorted([ids[1], ids[2]]),
                  "pending_item_ids": []}
    # cb consent list shows the per-item state to the owner
    assert cli.main(["consent", "list", "--owner", "mira", "--state-dir", str(state)]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["pending_item_ids"] == [] and sorted(row["granted_item_ids"]) == sorted([ids[1], ids[2]])
    # an approval for an id that is not pending changes nothing
    again = K.approve(state, "mira", r["request_id"], mira, [ids[0]])
    assert again["status"] == "approved" and ids[0] not in a.disclosure_status(r["request_id"], "agent:jonas")["granted_item_ids"]


# ------------------------------------------------------------------ no existence oracle inside a mixed batch

def _shape(st, mapping):
    """Status with the requester's own ids replaced by their role in the request (what the requester can compare)."""
    return {k: ([mapping[i] for i in v] if isinstance(v, list) else v) for k, v in st.items() if k != "request_id"}


@pytest.mark.parametrize("auto", [False, True])
@pytest.mark.parametrize("pol_name", ["mira", "audience_only_approve", "none_default_ask"])
def test_private_and_unknown_ids_are_indistinguishable_in_a_mixed_batch(mira, mira_policy, state_dir, auto, pol_name):
    pol = {"mira": mira_policy,
           "audience_only_approve": {"rules": [{"audience_prefix": "agent:", "decision": "approve"}], "default": "ask"},
           "none_default_ask": {"rules": [], "default": "ask"}}[pol_name]
    approve, ask = _expected_split(mira, mira_policy)
    priv = _ids(mira, "private")[0]
    unknown = "it_00c0ffee"
    a = FingerprintAgent(mira, get_backend("mock"), state_dir, consent_policy=pol, policy_mode="web", auto_policy=auto)
    shapes = []
    for hidden in (priv, unknown):
        batch = [approve[0], hidden, ask[0]]
        r = a.request_disclosure("agent:jonas", batch, "x")
        assert r == {"request_id": r["request_id"], "status": "pending"}
        st = a.disclosure_status(r["request_id"], "agent:jonas")
        shapes.append(_shape(st, {approve[0]: "A", hidden: "H", ask[0]: "Q"}))
        # the hidden id is never granted and, while the owner has not decided, it waits like an 'ask' item
        assert hidden not in st["granted_item_ids"]
    assert shapes[0] == shapes[1], shapes
    # alone, too
    alone = []
    for hidden in (priv, unknown):
        r = a.request_disclosure("agent:jonas", [hidden], "x")
        alone.append(_shape(a.disclosure_status(r["request_id"], "agent:jonas"), {hidden: "H"}))
    assert alone[0] == alone[1]
    # after the owner approves everything, the hidden ids end exactly like a refusal
    for r in K.list_requests(state_dir, "mira", "pending"):
        K.approve(state_dir, "mira", r["request_id"], mira)
    assert priv not in _granted_in_store(state_dir) and unknown not in _granted_in_store(state_dir)
    assert priv not in json.dumps(a.view_for("agent:jonas"))


# ------------------------------------------------------------------ mutation: the old union logic must be caught

def _old_union_apply_policy(store, request, card, policy, mode="batch", ttl_seconds=K.DEFAULT_GRANT_TTL, **_):
    """The pre-D1 implementation: the rule is matched against the union of the topics of all requested items and
    the whole request is approved."""
    ids = K.grantable_ids(card, request["item_ids"])
    by_id = {it["id"]: it for it in card.get("items", [])}
    items = [by_id[i] for i in ids]
    topics = {t for it in items for t in it.get("topics", [])}
    decision = policy.get("default", "ask")
    for rule in policy.get("rules", []):
        if "audience_prefix" in rule and not request["requester_id"].startswith(rule["audience_prefix"]):
            continue
        if "topics_any" in rule and not topics.intersection(rule["topics_any"]):
            continue
        decision = rule["decision"]
        break
    if decision == "approve" and items:
        return store.decide(request["request_id"], "approved", "auto_policy", card=card, ttl_seconds=ttl_seconds)
    return request


def _ask_items_granted_by_a_batch(card, policy, state):
    _, ask = _expected_split(card, policy)
    a = FingerprintAgent(card, get_backend("mock"), state, consent_policy=policy, policy_mode="web", auto_policy=True)
    a.request_disclosure("agent:jonas", _ids(card, "on_request"), "project")
    return sorted(_title(card, i) for i in _granted_in_store(state) if i in ask)


def test_mutation_restoring_the_union_logic_is_caught(mira, mira_policy, tmp_path, monkeypatch):
    assert _ask_items_granted_by_a_batch(mira, mira_policy, tmp_path / "real") == []
    import contextbridge.agent as agent_mod
    monkeypatch.setattr(agent_mod, "apply_policy", _old_union_apply_policy)
    assert _ask_items_granted_by_a_batch(mira, mira_policy, tmp_path / "mutant") == ["Analytics", "Prompt design"]


def test_evaluate_policy_refuses_a_batch():
    with pytest.raises(TypeError):
        K.evaluate_policy({"rules": [], "default": "ask"}, "agent:x", [{"topics": ["geo"]}])


# ------------------------------------------------------------------ the probe over a real stdio MCP session

def _tool_result(res) -> dict:
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if isinstance(sc, dict):
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    return json.loads(res.content[0].text)


def _stdio_session(tmp_path, state, calls_fn, extra=()):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    env = {**os.environ, "CB_FORBID_LIVE": "1", "CB_RUNS_FILE": str(tmp_path / "runs.jsonl")}
    params = StdioServerParameters(command=sys.executable,
                                   args=["-m", "contextbridge.cli", "serve", "--persona", "mira",
                                         "--peer", "agent:jonas", "--state-dir", str(state), *extra],
                                   env=env, cwd=str(PROJECT))
    out = {}

    async def main():
        with open(tmp_path / "server.stderr", "w") as errlog:
            async with stdio_client(params, errlog=errlog) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    await calls_fn(s, out)
    anyio.run(main)
    return out


async def _probe_batch(s, out):
    pub = _tool_result(await s.call_tool("get_public_card", {}))
    out["teasers"] = [t["id"] for t in pub["teasers"]]
    r = _tool_result(await s.call_tool("request_disclosure", {"item_ids": out["teasers"], "reason": "project"}))
    out["req"] = r
    out["status"] = _tool_result(await s.call_tool("disclosure_status", {"request_id": r["request_id"]}))


def test_stdio_probe_12_teasers_with_auto_policy(tmp_path, mira, mira_policy):
    state = tmp_path / "state"
    approve, ask = _expected_split(mira, mira_policy)
    out = _stdio_session(tmp_path, state, _probe_batch, ["--auto-policy"])
    assert len(out["teasers"]) == 12 and out["req"]["status"] == "pending"
    st = out["status"]
    assert st["status"] == "pending"
    assert st["granted_item_ids"] == sorted(approve) and len(approve) == 10
    assert st["pending_item_ids"] == ask and sorted(_title(mira, i) for i in ask) == ["Analytics", "Prompt design"]
    assert _granted_in_store(state).isdisjoint(ask) and _granted_in_store(state) == set(approve)
    assert "--auto-policy is ON" in (tmp_path / "server.stderr").read_text()


def test_stdio_probe_12_teasers_without_auto_policy(tmp_path, mira):
    state = tmp_path / "state"
    out = _stdio_session(tmp_path, state, _probe_batch)
    st = out["status"]
    assert st["status"] == "pending" and st["granted_item_ids"] == []
    assert st["pending_item_ids"] == out["teasers"] == _ids(mira, "on_request")
    assert _granted_in_store(state) == set()
    assert "auto-policy" not in (tmp_path / "server.stderr").read_text()


@pytest.mark.parametrize("auto", [[], ["--auto-policy"]])
def test_stdio_mixed_batch_reveals_nothing_about_private_or_unknown(tmp_path, mira, mira_policy, auto):
    approve, ask = _expected_split(mira, mira_policy)
    priv = _ids(mira, "private")[0]
    unknown = "it_00c0ffee"

    async def calls(s, out):
        out["rows"] = []
        for batch in ([priv, unknown, ask[0]], [unknown, priv, ask[0]], [approve[0], priv], [approve[0], unknown],
                      [priv], [unknown]):
            r = _tool_result(await s.call_tool("request_disclosure", {"item_ids": batch, "reason": "x"}))
            st = _tool_result(await s.call_tool("disclosure_status", {"request_id": r["request_id"]}))
            out["rows"].append((batch, r, st))

    out = _stdio_session(tmp_path, tmp_path / "state", calls, auto)
    rows = out["rows"]
    for _, r, _ in rows:
        assert set(r) == {"request_id", "status"} and r["status"] == "pending"
    roles = {priv: "H", unknown: "H", ask[0]: "Q", approve[0]: "A"}
    shapes = [_shape(st, roles) for _, _, st in rows]
    assert shapes[0] == shapes[1]                      # private and unknown swapped: same answer
    assert shapes[0]["pending_item_ids"] == ["H", "H", "Q"] and shapes[0]["granted_item_ids"] == []
    assert shapes[2] == shapes[3]                      # next to an approvable item: same answer
    assert shapes[2]["granted_item_ids"] == (["A"] if auto else [])
    assert shapes[4] == shapes[5]                      # alone: same answer
    assert priv not in _granted_in_store(tmp_path / "state")


def test_serve_prints_the_auto_policy_line_only_when_asked(tmp_path):
    env = {**os.environ, "CB_FORBID_LIVE": "1", "CB_RUNS_FILE": str(tmp_path / "runs.jsonl")}
    base = [sys.executable, "-m", "contextbridge.cli", "serve", "--persona", "mira", "--state-dir", str(tmp_path / "s")]
    on = subprocess.run(base + ["--auto-policy"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                        env=env, cwd=str(PROJECT), timeout=60)
    off = subprocess.run(base, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, cwd=str(PROJECT),
                         timeout=60)
    lines = [ln for ln in on.stderr.splitlines() if "auto-policy" in ln]
    assert len(lines) == 1 and "WITHOUT the owner's click" in lines[0]
    assert "auto-policy" not in off.stderr
