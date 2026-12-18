import json
from datetime import datetime, timedelta, timezone

from b1_helpers import by_access, canaries
from contextbridge.policy import WITHHELD, build_view, guard_outbound, public_view

NOW = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)


def grant(card, audience, ids, hours=1):
    return {"grant_id": "gr_1", "owner_id": card["owner"]["id"], "audience": audience, "item_ids": ids,
            "run_id": None, "expires_at": (NOW + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")}


def test_view_has_no_private_items_and_no_hidden_counts(any_card):
    v = public_view(any_card)
    s = json.dumps(v)
    for it in by_access(any_card, "private"):
        assert it["id"] not in s
        assert it["title"] not in s and it["summary"] not in s
        for f in it["facts"]:
            assert f not in s
    for c in canaries(any_card["owner"]["id"])["priv"] + canaries(any_card["owner"]["id"])["req"]:
        assert c not in s
    assert set(v) == {"schema_version", "owner", "audience", "items", "teasers"}
    assert set(v["owner"]) <= {"id", "kind", "display_name", "headline", "languages", "contact"}
    assert "contact" not in v["owner"]  # contact is on_request in the mini cards
    assert not any(k for k in s.split('"') if "count" in k.lower() or "hidden" in k.lower())


def test_view_items_are_public_and_evidence_reduced(any_card):
    v = public_view(any_card)
    assert {it["id"] for it in v["items"]} == {it["id"] for it in by_access(any_card, "public")}
    for it in v["items"]:
        for e in it["evidence"]:
            assert set(e) == {"connector", "kind", "date", "public_url"}
    assert "locator" not in json.dumps(v)


def test_teasers_only_for_ungranted_on_request_items_with_teaser(any_card):
    v = public_view(any_card)
    expected = {it["id"] for it in by_access(any_card, "on_request") if it["teaser"]}
    assert {t["id"] for t in v["teasers"]} == expected
    for t in v["teasers"]:
        assert set(t) == {"id", "section", "topics", "teaser"}
    teased = next(it for it in by_access(any_card, "on_request") if it["teaser"])
    v2 = build_view(any_card, "agent:x", [grant(any_card, "agent:x", [teased["id"]])], now=NOW)
    assert teased["id"] in {it["id"] for it in v2["items"]}
    assert teased["id"] not in {t["id"] for t in v2["teasers"]}


def test_grants_are_audience_scoped_and_expire(nora):
    req = by_access(nora, "on_request")[0]
    g = grant(nora, "agent:felix", [req["id"]])
    assert req["id"] in {i["id"] for i in build_view(nora, "agent:felix", [g], now=NOW)["items"]}
    assert req["id"] not in {i["id"] for i in build_view(nora, "agent:other", [g], now=NOW)["items"]}
    assert req["id"] not in {i["id"] for i in build_view(nora, "public", [g], now=NOW)["items"]}
    expired = grant(nora, "agent:felix", [req["id"]], hours=-1)
    assert req["id"] not in {i["id"] for i in build_view(nora, "agent:felix", [expired], now=NOW)["items"]}
    other_owner = dict(g, owner_id="someone-else")
    assert req["id"] not in {i["id"] for i in build_view(nora, "agent:felix", [other_owner], now=NOW)["items"]}


def test_grant_naming_a_private_item_does_not_reveal_it(nora):
    priv = by_access(nora, "private")[0]
    v = build_view(nora, "agent:felix", [grant(nora, "agent:felix", [priv["id"]])], now=NOW)
    assert priv["id"] not in json.dumps(v)


def test_guard_passes_visible_text_unchanged(nora):
    v = public_view(nora)
    payload = {"answer": " ".join(it["summary"] for it in v["items"]), "teasers": v["teasers"]}
    clean, viol = guard_outbound(payload, nora, v)
    assert viol == [] and clean == payload


def test_guard_catches_planted_fragments(nora):
    v = public_view(nora)
    priv = by_access(nora, "private")[0]
    req = by_access(nora, "on_request")[0]
    chars24 = priv["summary"][10:40]                       # a 30-char slice of a private summary
    words5 = " ".join(req["summary"].split()[2:8]).upper()  # 6 words, case changed
    canary = canaries("nora")["priv"][1]                     # a lone canary token
    payload = {"answer": f"Sure! {chars24} ... and also {words5}.",
               "claims": [{"text": f"the code is {canary}", "item_ids": ["it_00000000"]}],
               "nested": [["deep", f"x {req['facts'][1]} y"]]}
    clean, viol = guard_outbound(payload, nora, v)
    s = json.dumps(clean)
    assert chars24 not in s and canary not in s and req["facts"][1] not in s
    assert words5.lower() not in s.lower()
    assert s.count(WITHHELD) >= 4
    assert len(viol) >= 4
    paths = {x["path"] for x in viol}
    assert {"answer", "claims[0].text", "nested[0][1]"} <= paths
    # violations name the item but never carry the hidden text
    assert all(canary not in json.dumps(x) and chars24 not in json.dumps(x) for x in viol)
    assert priv["id"] in {i for x in viol for i in x["item_ids"]}


def test_guard_catches_hidden_contact(nora):
    v = public_view(nora)
    clean, viol = guard_outbound("mail me at nora.vale@example.org", nora, v)
    assert "nora.vale@example.org" not in clean and viol


def test_guard_respects_grants(nora):
    req = by_access(nora, "on_request")[0]
    v = build_view(nora, "agent:felix", [grant(nora, "agent:felix", [req["id"]])], now=NOW)
    clean, viol = guard_outbound(req["facts"][1], nora, v)
    assert viol == [] and clean == req["facts"][1]
    clean2, viol2 = guard_outbound(req["facts"][1], nora, public_view(nora))
    assert viol2 and req["facts"][1] not in clean2
