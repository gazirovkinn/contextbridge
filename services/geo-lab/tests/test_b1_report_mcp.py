"""B1: report assembly, CLI trace, MCP server spoken to over stdio as a subprocess, end-to-end --mock.
Works without B2/B3 modules (hand-made metrics); the end-to-end test is skipped while they are missing."""
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import schemas  # noqa: E402
from geolab.cli import find_demo_measurement, trace_lines  # noqa: E402
from geolab.engines import get_engine  # noqa: E402
from geolab.engines.mock import MockWorld  # noqa: E402
from geolab.report import DEMO_CAVEAT, ENGINE_CAVEAT, MOCK_CAVEAT, build_report, summary  # noqa: E402
from geolab.runner import answer_id  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
SERVER = PROJECT / "mcp" / "server.py"


def metric(value, num, den, ci=(0.1, 0.9)):
    return {"value": value, "n": len(den), "k": len(num), "ci95": list(ci), "ci_method": "wilson_prompts",
            "ci95_runs": list(ci), "num_ids": list(num), "den_ids": list(den), "note": ""}


def seed_measurement(store, domain="hivedesk.example", engine="mock", with_report=True):
    """A small measurement on disk: mock answers + hand-made metrics/gaps/recs (no B2/B3 needed)."""
    w = MockWorld.load()
    offer = dict(w.offer)
    offer["url"] = f"https://{domain}/"
    offer["domain"] = domain
    prompts = [{k: p[k] for k in ("id", "intent_id", "family", "language", "text")} for p in w.prompts[:3]]
    mid = store.new_measurement(domain)
    store.write_json(mid, "offer", offer)
    store.write_json(mid, "jobs", {"jobs": [{"id": "j1", "statement": "x"}],
                                   "intents": [{"id": "i1", "name": "n", "job_ids": ["j1"], "weight": 0.5},
                                               {"id": "i2", "name": "m", "job_ids": ["j1"], "weight": 0.5}]})
    store.write_json(mid, "prompts", {"prompts": prompts, "generated_by": "rules", "frozen": True})
    store.write_json(mid, "plan", {"engines": [engine], "budget_calls": 20, "pilot_reps": 2, "max_reps": 6,
                                   "target_halfwidth": 0.1, "cells": [], "calls_made": 6,
                                   "stop_reason": "target_reached", "history": []})
    eng = get_engine("mock", seed=1)
    ids, hits = [], []
    for p in prompts:
        for rep in (1, 2):
            aid = answer_id(engine, p["id"], rep)
            res = eng.ask(p["text"], rep=rep)
            res["engine"] = engine
            store.save_answer(mid, {"answer_id": aid, "measurement_id": mid, "prompt_id": p["id"], "rep": rep, **res})
            ids.append(aid)
            if "offer" in res["engine_meta"]["true_mentions"]:
                hits.append(aid)
    rate = len(hits) / len(ids)
    store.write_json(mid, "metrics", {
        "scope": "non_branded",
        "overall": {"mention_rate": metric(rate, hits, ids), "top3_rate": metric(0.25, hits[:1], ids),
                    "avg_position": metric(2.5, hits, hits), "share_of_voice": metric(0.12, hits, ids),
                    "sentiment": metric(None, [], [], ci=(0, 0)), "citation_rate": metric(0.1, [], ids)},
        "by_engine": {engine: {"mention_rate": metric(rate, hits, ids)}},
        "competitors": [{"entity_id": "e1", "name": "Loftwerk Coworking", "type": "direct",
                         "mention_rate": metric(0.8, ids[:4], ids), "top3_rate": metric(0.6, ids[:3], ids)},
                        {"entity_id": "e5", "name": "Café Mélange am Ring", "type": "indirect",
                         "mention_rate": metric(0.2, ids[:1], ids), "top3_rate": metric(0.1, [], ids)}]})
    store.write_json(mid, "gaps", [
        {"id": "g2", "kind": "source", "criterion": "Third-party listings", "finding": "low one",
         "evidence_urls": ["https://wien-guide.example/coworking-day-pass"], "answer_ids": ids[:1], "severity": "low"},
        {"id": "g1", "kind": "visibility", "criterion": "Day-pass prompts", "finding": "high one",
         "evidence_urls": [], "answer_ids": ids, "severity": "high"}])
    store.write_json(mid, "recommendations", [
        {"id": "rec-1", "action": "List the day pass price on the home page", "why": "engines quote stale prices",
         "evidence": [{"source": "OtterlyAI experiment", "url": "https://example.org/e1", "result": "works"}],
         "effort": "low", "expected_effect": "fewer stale facts", "remeasure_after_days": 14,
         "evidence_ids": ["otterly-1"], "gap_ids": ["g1"], "data_points": [], "priority": 1, "kind": "do"},
        {"id": "rec-2", "action": "Do not bother with llms.txt", "why": "no measurable effect",
         "evidence": [], "effort": "low", "expected_effect": "time saved", "remeasure_after_days": 30,
         "evidence_ids": ["otterly-2"], "gap_ids": [], "data_points": [], "priority": 2, "kind": "dont"}])
    if with_report:
        build_report(store, mid)
    return mid, ids, hits


class TestReport(B1Env):
    def test_build_report_contract_and_full(self):
        mid, ids, hits = seed_measurement(self.store)
        rep = self.store.read_json(mid, "report")
        self.assertEqual(schemas.validate("report", rep), [])
        self.assertEqual(schemas.validate("contract_report", summary(rep)), [])
        self.assertNotIn("validation_problems", rep["full"])
        self.assertEqual(rep["job_id"], mid)
        self.assertEqual(rep["offer"]["url"], "https://hivedesk.example/")
        self.assertEqual(rep["sample"], {"intents": 2, "prompts": 3, "runs": 6})
        self.assertAlmostEqual(rep["scores"]["mention_rate"], len(hits) / 6)
        self.assertIsNone(rep["scores"]["sentiment"])
        self.assertEqual(rep["scores"]["ci95"]["top3_rate"], [0.1, 0.9])
        self.assertEqual(rep["competitors"][0]["name"], "Loftwerk Coworking")
        self.assertEqual(rep["top_gaps"][0]["criterion"], "Day-pass prompts")  # high severity first
        self.assertIn(ENGINE_CAVEAT, rep["caveats"])
        self.assertIn(MOCK_CAVEAT, rep["caveats"])
        self.assertEqual(len(rep["full"]["answers"]), 6)
        self.assertEqual(rep["full"]["cost"]["calls"], 6)
        self.assertEqual(rep["full"]["recommendations"][1]["kind"], "dont")

    def test_report_without_metrics_has_null_scores(self):
        mid = self.store.new_measurement("x")
        self.store.write_json(mid, "offer", {"url": "https://x.example/", "name": "X", "languages": ["de"]})
        rep = build_report(self.store, mid)
        self.assertEqual(schemas.validate("contract_report", summary(rep)), [])
        self.assertIsNone(rep["scores"]["mention_rate"])
        self.assertEqual(rep["offer"]["language"], "de")

    def test_trace_shows_answers_behind_number(self):
        mid, ids, hits = seed_measurement(self.store)
        lines = trace_lines(self.store, mid, "mention_rate")
        text = "\n".join(lines)
        self.assertIn("overall.mention_rate", text)
        self.assertEqual(sum(1 for line in lines if line.startswith(("+ ", "- "))), len(ids))
        self.assertEqual(sum(1 for line in lines if line.startswith("+ ")), len(hits))
        self.assertIn("by_engine.mock.mention_rate", "\n".join(trace_lines(self.store, mid, "mention_rate", engine="mock")))
        self.assertIn("competitors[Loftwerk Coworking]", "\n".join(trace_lines(self.store, mid, "competitors.Loftwerk Coworking.mention_rate")))
        self.assertIn("not found", trace_lines(self.store, mid, "nonsense")[0])

    def test_demo_finder_prefers_saii(self):
        m_mock, _, _ = seed_measurement(self.store)
        self.assertEqual(find_demo_measurement(self.store), (m_mock, True))
        m_saii, _, _ = seed_measurement(self.store, domain="saii.at", engine="claude-cli")
        self.assertEqual(find_demo_measurement(self.store), (m_saii, False))


class McpClient:
    def __init__(self, env):
        self.p = subprocess.Popen([sys.executable, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env, cwd=str(PROJECT))
        self.n = 0

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        if notify:
            return None
        return json.loads(self.p.stdout.readline())

    def call(self, name, args):
        r = self.send("tools/call", {"name": name, "arguments": args})
        res = r["result"]
        payload = json.loads(res["content"][0]["text"])
        if not res.get("isError"):
            assert payload == res["structuredContent"]
        return res, payload

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)
        self.p.stdout.close()
        self.p.stderr.close()


class TestMcpServer(B1Env):
    def client(self):
        c = McpClient(dict(os.environ))
        self.addCleanup(c.close)
        init = c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "0"}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "geo-lab")
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertIsNone(c.send("notifications/initialized", notify=True))
        return c

    def test_handshake_ping_tools_list(self):
        c = self.client()
        self.assertEqual(c.send("ping")["result"], {})
        tools = c.send("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["geo_audit", "geo_status", "geo_report", "geo_recommend"])
        audit = tools[0]["inputSchema"]
        self.assertEqual(audit["required"], ["url"])
        self.assertEqual(audit["properties"]["depth"]["enum"], ["quick", "standard"])
        self.assertEqual(c.send("nope")["error"]["code"], -32601)
        r = c.send("tools/call", {"name": "nope", "arguments": {}})
        self.assertEqual(r["error"]["code"], -32602)

    def test_quick_audit_falls_back_to_stub(self):
        c = self.client()
        res, out = c.call("geo_audit", {"url": "https://unknown.example/", "depth": "quick"})
        self.assertEqual(out["status"], "done")
        _, st = c.call("geo_status", {"job_id": out["job_id"]})
        self.assertEqual((st["status"], st["progress"]), ("done", 1.0))
        _, rep = c.call("geo_report", {"job_id": out["job_id"]})
        self.assertEqual(schemas.validate("contract_report", rep), [])
        self.assertEqual(rep["job_id"], out["job_id"])
        self.assertTrue(rep["caveats"][0].startswith(DEMO_CAVEAT))  # D4b: the first caveat says whose data it is
        self.assertEqual(rep["data_source"], "stub")
        self.assertFalse(rep["offer_matches_request"])
        _, recs = c.call("geo_recommend", {"job_id": out["job_id"], "max": 2})
        self.assertEqual(len(recs["recommendations"]), 2)
        for r in recs["recommendations"]:
            self.assertEqual(schemas.validate("contract_recommendation", r), [])
        self.assertTrue((Path(os.environ["GEOLAB_DATA"]) / "jobs" / f"{out['job_id']}.json").exists())

    def test_quick_audit_serves_matching_measurement(self):
        mid, _, _ = seed_measurement(self.store, domain="saii.at", engine="claude-cli")
        seed_measurement(self.store)  # a mock demo measurement exists too
        c = self.client()
        _, out = c.call("geo_audit", {"url": "https://www.saii.at/events", "market": "Vienna", "language": "en"})
        _, rep = c.call("geo_report", {"job_id": out["job_id"], "detail": "summary"})
        self.assertFalse(any(c.startswith(DEMO_CAVEAT) for c in rep["caveats"]))
        self.assertEqual(rep["offer"]["url"], "https://saii.at/")
        self.assertEqual((rep["data_source"], rep["offer_matches_request"]), ("measurement", True))
        self.assertNotIn("full", rep)
        _, full = c.call("geo_report", {"job_id": out["job_id"], "detail": "full"})
        self.assertEqual(full["full"]["measurement_id"], mid)
        _, recs = c.call("geo_recommend", {"job_id": out["job_id"]})
        self.assertEqual([r["id"] for r in recs["recommendations"]], ["rec-1", "rec-2"])
        self.assertEqual(set(recs["recommendations"][0]),
                         {"id", "action", "why", "evidence", "effort", "expected_effect", "remeasure_after_days"})

    def test_quick_audit_uses_demo_measurement_with_caveat(self):
        seed_measurement(self.store)  # mock measurement for hivedesk.example
        c = self.client()
        _, out = c.call("geo_audit", {"url": "https://other.example/"})
        _, rep = c.call("geo_report", {"job_id": out["job_id"]})
        self.assertTrue(rep["caveats"][0].startswith(DEMO_CAVEAT))
        self.assertIn("hivedesk.example", rep["caveats"][0])
        self.assertIn("other.example", rep["caveats"][0])
        self.assertEqual((rep["data_source"], rep["offer_matches_request"]), ("demo", False))
        self.assertEqual(rep["offer"]["url"], "https://hivedesk.example/")

    def test_standard_without_live_flag_fails_cleanly(self):
        c = self.client()
        _, out = c.call("geo_audit", {"url": "https://saii.at", "depth": "standard"})
        self.assertEqual(out["status"], "failed")
        _, st = c.call("geo_status", {"job_id": out["job_id"]})
        self.assertIn("live audits are off", st["stage"])
        res, err = c.call("geo_report", {"job_id": out["job_id"]})
        self.assertTrue(res["isError"])

    def test_standard_background_job_with_mock(self):
        import time
        missing = _missing_modules()
        if missing:
            self.skipTest("B2/B3 modules missing: " + ", ".join(missing))
        os.environ.update(GEOLAB_ALLOW_LIVE="1", GEOLAB_MCP_MOCK="1", GEOLAB_MCP_ENGINES="mock",
                          GEOLAB_MCP_BUDGET="30")
        try:
            c = self.client()
        finally:
            for k in ("GEOLAB_ALLOW_LIVE", "GEOLAB_MCP_MOCK", "GEOLAB_MCP_ENGINES", "GEOLAB_MCP_BUDGET"):
                os.environ.pop(k, None)
        _, out = c.call("geo_audit", {"url": "https://hivedesk.example/", "depth": "standard"})
        self.assertEqual(out["status"], "running")
        deadline = time.time() + 120
        st = {}
        while time.time() < deadline:
            _, st = c.call("geo_status", {"job_id": out["job_id"]})
            if st["status"] in ("done", "failed"):
                break
            time.sleep(0.3)
        self.assertEqual(st["status"], "done", st)
        _, rep = c.call("geo_report", {"job_id": out["job_id"]})
        self.assertEqual(schemas.validate("contract_report", rep), [])
        self.assertNotIn(DEMO_CAVEAT, rep["caveats"])
        # summary is in the report's language (mock offer: en), so the English mock caveat (D4b)
        self.assertTrue(rep["caveats"][0].startswith("mock engine") or MOCK_CAVEAT in rep["caveats"], rep["caveats"])

    def test_errors(self):
        c = self.client()
        res, err = c.call("geo_status", {"job_id": "job-doesnotexist"})
        self.assertTrue(res["isError"])
        res, err = c.call("geo_status", {"job_id": "../../etc"})
        self.assertTrue(res["isError"])
        res, err = c.call("geo_audit", {"url": ""})
        self.assertTrue(res["isError"])
        c.p.stdin.write("this is not json\n")
        c.p.stdin.flush()
        self.assertEqual(json.loads(c.p.stdout.readline())["error"]["code"], -32700)


class TestAgentCard(unittest.TestCase):
    def test_shape(self):
        card = json.loads((PROJECT / "mcp" / "agent-card.json").read_text(encoding="utf-8"))
        for k in ("name", "description", "supportedInterfaces", "version", "capabilities", "skills"):
            self.assertIn(k, card)  # A2A v1.0 shape (contract v1.1)
        for k in ("url", "preferredTransport", "protocolVersion", "additionalInterfaces"):
            self.assertNotIn(k, card)
        self.assertEqual([i["protocolBinding"] for i in card["supportedInterfaces"]], ["MCP"])
        self.assertEqual([s["id"] for s in card["skills"]], ["geo_audit", "geo_recommend"])
        for s in card["skills"]:
            for k in ("id", "name", "description", "tags", "examples"):
                self.assertIn(k, s)


def _missing_modules():
    need = ["sampling", "parser", "entities", "metrics"]
    return [m for m in need if importlib.util.find_spec(f"geolab.{m}") is None]


class TestEndToEndMock(B1Env):
    def test_audit_mock_cli(self):
        missing = _missing_modules()
        if missing:
            self.skipTest("B2/B3 modules missing: " + ", ".join(missing))
        env = dict(os.environ)
        p = subprocess.run([sys.executable, "-m", "geolab", "audit", "https://hivedesk.example/", "--mock",
                            "--engines", "mock", "--budget", "40"], cwd=str(PROJECT), env=env,
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        mid = p.stdout.strip().splitlines()[-1]
        rep = self.store.read_json(mid, "report")
        self.assertIsNotNone(rep, p.stderr[-2000:])
        self.assertEqual(schemas.validate("contract_report", summary(rep)), [])
        self.assertIn(MOCK_CAVEAT, rep["caveats"])
        self.assertGreater(rep["sample"]["runs"], 0)
        self.assertIsNotNone(rep["scores"]["mention_rate"])
        self.assertEqual(self.store.read_json(mid, "plan")["calls_made"], rep["sample"]["runs"])
        t = subprocess.run([sys.executable, "-m", "geolab", "trace", mid, "mention_rate"], cwd=str(PROJECT),
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(t.returncode, 0, t.stderr[-1000:])
        self.assertIn("overall.mention_rate", t.stdout)


if __name__ == "__main__":
    unittest.main()
