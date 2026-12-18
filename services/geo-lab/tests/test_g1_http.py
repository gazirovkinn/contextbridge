"""G1: the MCP server over HTTP (mcp/http_mode.py): guards, the read-only tool set, the slot machine and the
walk for operator details. Every server here binds 127.0.0.1 on a free port and is stopped by the test.
No model, engine, tunnel or outside call: runs.jsonl keeps its length."""
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "mcp"))

import http_mode  # noqa: E402
import server as stdio_server  # noqa: E402
from geolab.stats import wilson  # noqa: E402

FIXTURE_DATA = PROJECT / "tests" / "fixtures" / "g1" / "data"
REAL_DATA = PROJECT / "data"
SAII = "m-saii-at-20261212-200050"
FIX = "m-g1fix-example-20261201-000000"
TOKEN = "test-token-" + "0123456789abcdef" * 2
PUBLIC = "https://geo-demo.example.test"
TOOLS = {"geo_measurements", "geo_status", "geo_report", "geo_recommend", "geo_slot_machine"}

# written for the test, not imported from the server: home-directory path forms and engine error phrases
HOME_PATHS = re.compile(r"(?<![\w.:/-])/(?:Users|home|root|private|var/folders|tmp)/|(?<![\w/])~/|[A-Za-z]:\\+Users|file://")
ERROR_PHRASES = re.compile(
    r"hit your|5-hour|usage limit|usage credits|rate.?limit|resets \d|\brc=-?\d|Traceback|PERMISSION_DENIED"
    r"|permission denied|agy-doctor|--yolo|stderr|GEOLAB_[A-Z]|API_KEY|--plugin-dir|secret-plugin"
    r"|лимит подписки|лимит использования|упёрся в лимит|квот|quota|отказал в инструменте|не ответил вовремя"
    r"|timed out|\w+Error: ", re.I)
OPERATOR_KEYS = {"cmd", "cwd", "plugins", "mcp_servers", "stderr_tail", "engine_meta", "error_raw", "slash_commands",
                 "settings_path", "log_path"}


def operator_hits(obj, path="$"):
    """Every place in a tool answer that looks like an operator detail."""
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in OPERATOR_KEYS or HOME_PATHS.search(str(k)) or ERROR_PHRASES.search(str(k)):
                hits.append((f"{path}.{k}", "key"))
            hits += operator_hits(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, x in enumerate(obj):
            hits += operator_hits(x, f"{path}[{i}]")
    elif isinstance(obj, str):
        m = HOME_PATHS.search(obj) or ERROR_PHRASES.search(obj)
        if m:
            hits.append((path, obj[max(0, m.start() - 40):m.end() + 40]))
    return hits


def request(port, method="POST", path="/mcp", body=None, token=TOKEN, host=None, headers=None,
            ctype="application/json", declared_length=None):
    """One raw HTTP request; returns (status, lower-cased headers, body bytes)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", f"127.0.0.1:{port}" if host is None else host)
        if token is not None:
            conn.putheader("Authorization", "Bearer " + token)
        data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))
        if method == "POST":
            if ctype:
                conn.putheader("Content-Type", ctype)
            conn.putheader("Content-Length", str(len(data) if declared_length is None else declared_length))
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders()
        if data and declared_length is None:
            conn.send(data)
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    finally:
        conn.close()


def rpc(port, method, params=None, rid=1, **kw):
    msg = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        msg["params"] = params
    status, headers, raw = request(port, body=msg, **kw)
    return status, headers, (json.loads(raw.decode("utf-8")) if raw else None)


def call(port, name, args=None):
    status, _, resp = rpc(port, "tools/call", {"name": name, "arguments": args or {}})
    assert status == 200, (status, resp)
    res = resp["result"]
    assert json.loads(res["content"][0]["text"]) == res["structuredContent"]
    return res, res["structuredContent"]


class ServerCase(unittest.TestCase):
    """An in-process HTTP server on a free port over one data folder; stopped in tearDownClass."""
    DATA = FIXTURE_DATA

    @classmethod
    def setUpClass(cls):
        cls._old_data = os.environ.get("GEOLAB_DATA")
        os.environ["GEOLAB_DATA"] = str(cls.DATA)
        cls.srv = http_mode.make_server(0, TOKEN, PUBLIC, quiet=True)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.thread.join(timeout=10)
        if cls._old_data is None:
            os.environ.pop("GEOLAB_DATA", None)
        else:
            os.environ["GEOLAB_DATA"] = cls._old_data

    def setUp(self):  # other test classes change GEOLAB_DATA in their own setUp; keep ours for each test
        os.environ["GEOLAB_DATA"] = str(self.DATA)


class TestGuards(ServerCase):
    def test_binds_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        for bad in ("0.0.0.0:8766", "192.168.1.5:8766", "localhost:8766", "[::1]:8766", ":8766", "8766",
                    "127.0.0.1:x", "127.0.0.1:70000"):
            with self.assertRaises(ValueError, msg=bad):
                http_mode.parse_bind(bad)
        self.assertEqual(http_mode.parse_bind("127.0.0.1:8766"), ("127.0.0.1", 8766))
        with self.assertRaises(ValueError):
            http_mode.make_server(0, TOKEN, host="0.0.0.0")
        with self.assertRaises(ValueError):
            http_mode.make_server(0, "short")

    def test_no_token_is_401(self):
        status, headers, raw = request(self.port, body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=None)
        self.assertEqual(status, 401)
        self.assertTrue(headers["www-authenticate"].startswith("Bearer"))
        self.assertNotIn(b"tools", raw)
        status, headers, _ = request(self.port, method="GET", token=None)  # auth comes before the method check
        self.assertEqual(status, 401)
        self.assertTrue(headers["www-authenticate"].startswith("Bearer"))

    def test_wrong_token_is_401(self):
        for bad in (TOKEN[:-1] + "X", TOKEN + "x", "x", TOKEN.upper()):
            status, headers, raw = rpc(self.port, "tools/list", token=bad)
            self.assertEqual(status, 401, bad)
            self.assertTrue(headers["www-authenticate"].startswith("Bearer"))
            self.assertNotIn(TOKEN, json.dumps(raw))
        status, headers, _ = request(self.port, body={}, token=None, headers={"Authorization": "Basic " + TOKEN})
        self.assertEqual(status, 401)

    def test_host_allow_list_is_421(self):
        for bad in ("evil.example", f"evil.example:{self.port}", "127.0.0.1", f"127.0.0.1:{self.port + 1}",
                    "geo-demo.example.test.evil.example", ""):
            status, _, _ = rpc(self.port, "tools/list", host=bad)
            self.assertEqual(status, 421, bad)
        for good in (f"127.0.0.1:{self.port}", f"localhost:{self.port}", "geo-demo.example.test",
                     "GEO-demo.example.test:443"):
            status, _, resp = rpc(self.port, "tools/list", host=good)
            self.assertEqual(status, 200, good)
            self.assertIn("tools", resp["result"])

    def test_origin_allow_list_is_403(self):
        for bad in ("https://evil.example", "null", f"http://127.0.0.1:{self.port + 1}",
                    "https://geo-demo.example.test.evil.example", "geo-demo.example.test"):
            status, _, _ = rpc(self.port, "tools/list", headers={"Origin": bad})
            self.assertEqual(status, 403, bad)
        for good in (PUBLIC, f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            status, _, _ = rpc(self.port, "tools/list", headers={"Origin": good})
            self.assertEqual(status, 200, good)

    def test_content_type_is_415(self):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for bad in ("text/plain", "application/x-www-form-urlencoded", "application/json-seq", None):
            status, _, _ = request(self.port, body=body, ctype=bad)
            self.assertEqual(status, 415, bad)
        status, _, _ = request(self.port, body=body, ctype="application/json; charset=utf-8")
        self.assertEqual(status, 200)

    def test_oversized_body_is_413(self):
        status, _, _ = request(self.port, body=b"{}", declared_length=http_mode.MAX_BODY + 1)
        self.assertEqual(status, 413)
        pad = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"pad": "x" * 2000}}
        status, _, resp = request(self.port, body=pad)  # an ordinary body under the limit still works
        self.assertEqual(status, 200)

    def test_get_and_other_methods_are_405(self):
        for method in ("GET", "DELETE", "PUT"):
            status, headers, _ = request(self.port, method=method)
            self.assertEqual(status, 405, method)
            self.assertEqual(headers["allow"], "POST")
        status, headers, _ = request(self.port, method="GET", headers={"Accept": "text/event-stream"})
        self.assertEqual(status, 405)
        self.assertNotIn("text/event-stream", headers.get("content-type", ""))

    def test_other_paths_are_404(self):
        for path in ("/", "/mcp/", "/mcp/x", "/.well-known/agent-card.json", "/sse"):
            status, _, _ = request(self.port, body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, path=path)
            self.assertEqual(status, 404, path)

    def test_malformed_json_is_a_parse_error(self):
        for bad in (b"{not json", b"", b"\xff\xfe\x00"):
            status, headers, raw = request(self.port, body=bad if bad else None)
            self.assertEqual(status, 400)
            self.assertEqual(headers["content-type"], "application/json")
            err = json.loads(raw)
            self.assertEqual((err["jsonrpc"], err["id"], err["error"]["code"]), ("2.0", None, -32700))

    def test_protocol_header_accept_and_batches(self):
        status, _, _ = rpc(self.port, "tools/list", headers={"MCP-Protocol-Version": "1999-01-01"})
        self.assertEqual(status, 400)
        status, _, _ = rpc(self.port, "tools/list", headers={"MCP-Protocol-Version": "2025-06-18",
                                                             "Accept": "application/json, text/event-stream"})
        self.assertEqual(status, 200)
        status, headers, _ = rpc(self.port, "tools/list", headers={"Accept": "text/event-stream"})
        self.assertEqual((status, headers["content-type"]), (200, "application/json"))  # P1: JSON, not 406
        status, _, _ = rpc(self.port, "tools/list", headers={"Accept": "text/html"})
        self.assertEqual(status, 406)
        status, _, raw = request(self.port, body=[{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}])
        self.assertEqual(status, 400)  # P1: a batch is HTTP 400, as G1-O did
        self.assertEqual(json.loads(raw)["error"]["code"], -32600)


class TestProtocol(ServerCase):
    def test_initialize_and_initialized(self):
        status, headers, resp = rpc(self.port, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                               "clientInfo": {"name": "t", "version": "0"}})
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertNotIn("mcp-session-id", headers)  # no sessions in this server
        res = resp["result"]
        self.assertEqual(res["protocolVersion"], "2025-06-18")
        self.assertEqual(res["serverInfo"]["name"], "geo-lab")
        self.assertIn("tools", res["capabilities"])
        self.assertIn("geo_measurements", res["instructions"])
        self.assertNotIn("geo_audit", res["instructions"])
        status, _, raw = request(self.port, body={"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((status, raw), (202, b""))
        status, _, resp = rpc(self.port, "resources/list")
        self.assertEqual(resp["error"]["code"], -32601)

    def test_tools_list_is_read_only(self):
        status, _, resp = rpc(self.port, "tools/list")
        tools = {t["name"]: t for t in resp["result"]["tools"]}
        self.assertEqual(set(tools), TOOLS)
        self.assertNotIn("geo_audit", tools)
        for t in tools.values():
            self.assertFalse(t["inputSchema"]["additionalProperties"], t["name"])
            self.assertNotRegex(t["description"].lower(), r"boost|first in gemini")
        slot = tools["geo_slot_machine"]["description"]
        for word in ("recommended", "listed", "past_or_not_applicable", "negative", "not_labelled",
                     "a mention is not a recommendation", "numerator", "denominator", "95%"):
            self.assertIn(word, slot)
        self.assertIn("mention is not a recommendation", tools["geo_report"]["description"])

    def test_geo_audit_and_unknown_tools_are_not_callable(self):
        for name in ("geo_audit", "geo_delete", "", None, 5):
            status, _, resp = rpc(self.port, "tools/call", {"name": name, "arguments": {"url": "https://saii.at",
                                                                                         "depth": "standard"}})
            self.assertEqual(status, 200)
            self.assertEqual(resp["error"]["code"], -32602, name)
        jobs_before = sorted(p.name for p in (FIXTURE_DATA / "jobs").iterdir())
        rpc(self.port, "tools/call", {"name": "geo_audit", "arguments": {"url": "https://example-club.test"}})
        self.assertEqual(sorted(p.name for p in (FIXTURE_DATA / "jobs").iterdir()), jobs_before)  # nothing written

    def test_stdio_tool_set_is_unchanged(self):
        resp = stdio_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual([t["name"] for t in resp["result"]["tools"]],
                         ["geo_audit", "geo_status", "geo_report", "geo_recommend"])
        init = stdio_server.handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}})
        self.assertIn("geo_audit", init["result"]["instructions"])
        self.assertEqual(set(stdio_server.HANDLERS), {"geo_audit", "geo_status", "geo_report", "geo_recommend"})


class TestToolsOnFixture(ServerCase):
    def job(self):
        _, out = call(self.port, "geo_measurements")
        by_mid = {m["measurement_id"]: m for m in out["measurements"]}
        return by_mid[FIX]["job_id"], by_mid

    def test_measurements(self):
        jid, by_mid = self.job()
        self.assertRegex(jid, r"^job-[0-9a-f]{12}$")
        self.assertEqual(jid, http_mode.derived_job_id(FIX))
        m = by_mid[FIX]
        self.assertEqual((m["offer"]["name"], m["questions"], m["has_report"]), ("Example Club", 3, True))
        self.assertEqual(m["saved_job_ids"], ["job-ba9876543210"])
        self.assertFalse(by_mid["m-g1fix-noreport-20261202-000000"]["has_report"])
        self.assertFalse((FIXTURE_DATA / "jobs" / f"{jid}.json").exists())  # the id is derived, no file is written

    def test_status(self):
        jid, by_mid = self.job()
        _, st = call(self.port, "geo_status", {"job_id": jid})
        self.assertEqual((st["status"], st["progress"]), ("done", 1.0))
        _, st = call(self.port, "geo_status", {"job_id": by_mid["m-g1fix-noreport-20261202-000000"]["job_id"]})
        self.assertEqual(st["status"], "failed")
        self.assertIn("no finished report", st["stage"])
        _, st = call(self.port, "geo_status", {"job_id": "job-0123456789ab"})  # saved by the stdio server, raw stage
        self.assertEqual(st["stage"], http_mode.WITHHELD)
        res, err = call(self.port, "geo_status", {"job_id": "job-ffffffffffff"})
        self.assertTrue(res["isError"])
        self.assertEqual(err["error"]["code"], "unknown_job")
        res, err = call(self.port, "geo_status", {"job_id": "../../etc/passwd"})
        self.assertEqual(err["error"]["code"], "invalid_input")

    def test_report(self):
        jid, by_mid = self.job()
        _, s = call(self.port, "geo_report", {"job_id": jid})
        self.assertEqual(s["offer"]["name"], "Example Club")
        self.assertEqual((s["data_source"], s["offer_matches_request"]), ("measurement", True))
        self.assertNotIn("full", s)
        self.assertEqual(s["caveats"][0],
                         "2 answers were not received (gemini: 2); they are excluded from every denominator.")
        self.assertNotIn("/Users/", s["caveats"][1])  # already cut by the report's own client filter
        self.assertIn("[path withheld]", s["top_gaps"][0]["finding"])
        self.assertEqual(s["top_gaps"][0]["evidence_urls"], ["https://example.org/home/page"])  # a URL is not a path
        _, f = call(self.port, "geo_report", {"job_id": jid, "detail": "full"})
        self.assertEqual(f["full"]["rows"][0]["row_id"], "mention_rate.claude-cli")
        for hidden in ("answers", "plan", "failed_answers", "method_notes", "entities", "metrics"):
            self.assertNotIn(hidden, f["full"])
        _, same = call(self.port, "geo_report", {"job_id": "job-ba9876543210"})  # a saved job of the same data
        self.assertEqual(same["offer"], s["offer"])
        res, err = call(self.port, "geo_report", {"job_id": by_mid["m-g1fix-noreport-20261202-000000"]["job_id"]})
        self.assertEqual(err["error"]["code"], "job_not_done")
        res, err = call(self.port, "geo_report", {"job_id": "job-0123456789ab"})
        self.assertEqual(err["error"]["code"], "job_not_done")
        self.assertEqual(operator_hits(err), [])
        res, err = call(self.port, "geo_report", {"job_id": jid, "detail": "everything"})
        self.assertEqual(err["error"]["code"], "invalid_input")

    def test_recommend_and_do_not_do(self):
        jid, _ = self.job()
        _, out = call(self.port, "geo_recommend", {"job_id": jid})
        self.assertEqual([(r["id"], r["kind"]) for r in out["recommendations"]], [("rec-1", "do"), ("rec-2", "dont")])
        self.assertEqual([d["action"] for d in out["do_not_do"]],
                         ["Do not spend time on llms.txt", "Do not make separate .md copies of pages for AI"])
        self.assertEqual(out["do_not_do"][0]["evidence"][0]["url"], "https://example.org/b")
        _, one = call(self.port, "geo_recommend", {"job_id": jid, "max": 1})
        self.assertEqual(len(one["recommendations"]), 1)

    def test_slot_machine_without_question_id_lists_questions(self):
        jid, _ = self.job()
        _, out = call(self.port, "geo_slot_machine", {"job_id": jid})
        rows = {q["question_id"]: q for q in out["questions"]}
        self.assertEqual(list(rows), ["p01", "p02", "p03"])
        self.assertEqual((rows["p01"]["named_in"], rows["p01"]["answers"], rows["p01"]["answers_vary"]), (3, 4, True))
        self.assertEqual((rows["p02"]["named_in"], rows["p02"]["answers"]), (0, 1))
        self.assertEqual([rows[q]["counts_in_headline"] for q in rows], [True, True, False])
        self.assertEqual(rows["p01"]["answers_by_engine"], {"claude-cli": 2, "gemini": 2})
        self.assertEqual(out["suggested_question_ids"], ["p01"])
        self.assertIn("Graz", rows["p01"]["text"])

    def test_slot_machine_one_question(self):
        jid, _ = self.job()
        _, out = call(self.port, "geo_slot_machine", {"job_id": jid, "question_id": "p01"})
        eng = {e["engine"]: e for e in out["engines"]}
        self.assertEqual(list(eng), ["claude-cli", "gemini"])
        self.assertEqual(eng["gemini"]["engine_label"], "Gemini")
        self.assertEqual((eng["gemini"]["answers_received"], eng["gemini"]["attempts_without_answer"]), (2, 1))
        c1, c2 = eng["claude-cli"]["answers"]
        g1, g2 = eng["gemini"]["answers"]
        self.assertEqual(c1["offers_named"], ["Schachklub Graz", "Uni Chess Society"])  # entity names, in order
        self.assertEqual((c1["names_measured_offer"], c1["role"], c1["measured_offer_position"]),
                         (False, "not_named", None))
        self.assertEqual(c2["offers_named"], ["Uni Chess Society", "Example Club"])
        self.assertEqual((c2["names_measured_offer"], c2["role"], c2["measured_offer_position"]), (True, "listed", 2))
        self.assertEqual(g1["offers_named"], ["Example Club", "Schachklub Graz"])
        self.assertEqual((g1["role"], g1["fused_with_lookalike"], g1["run"]), ("recommended", True, 1))
        self.assertEqual((g2["names_measured_offer"], g2["role"]), (True, "not_labelled"))  # disputed label
        lo, hi = wilson(3, 4)
        self.assertEqual(out["mention_rate"], {"numerator": 3, "denominator": 4, "value": 0.75,
                                               "ci95": [round(lo, 4), round(hi, 4)],
                                               "ci_method": "wilson, over the answers of this one question"})
        rec = out["recommendation_rate"]  # a separate count with its own denominator
        self.assertEqual((rec["numerator"], rec["denominator"]), (1, 3))
        self.assertNotEqual(rec["numerator"], out["mention_rate"]["numerator"])
        self.assertEqual(out["roles"], {"recommended": 1, "listed": 1, "past_or_not_applicable": 0, "negative": 0,
                                        "not_labelled": 1, "not_named": 1})
        self.assertEqual(out["variation"], {"answers": 4, "different_name_lists": 4, "different_first_names": 4})
        self.assertIn("named in 3 of 4", out["reading"])
        self.assertIn("recommended in 1 of 3", out["reading"])
        self.assertIn("mention is not a recommendation", out["note"])
        _, two = call(self.port, "geo_slot_machine", {"job_id": jid, "question_id": "p01", "max_names": 1})
        self.assertEqual(two["engines"][1]["answers"][1]["offers_named"], ["Chess Cafe Lend"])
        self.assertEqual(two["engines"][1]["answers"][1]["offers_named_total"], 3)

    def test_slot_machine_fallback_and_errors(self):
        jid, by_mid = self.job()
        _, out = call(self.port, "geo_slot_machine", {"job_id": jid, "question_id": "p02"})  # no by_prompt entry
        self.assertEqual((out["mention_rate"]["numerator"], out["mention_rate"]["denominator"]), (0, 1))
        self.assertEqual({e["engine"]: (e["answers_received"], e["attempts_without_answer"]) for e in out["engines"]},
                         {"claude-cli": (1, 0), "gemini": (0, 1)})
        res, err = call(self.port, "geo_slot_machine", {"job_id": jid, "question_id": "p99"})
        self.assertTrue(res["isError"])
        self.assertEqual(err["error"]["code"], "unknown_question")
        for bad in ({"job_id": jid, "question_id": "../x"}, {"job_id": jid, "extra": 1}, {},
                    {"job_id": jid, "max_names": 0}):
            res, err = call(self.port, "geo_slot_machine", bad)
            self.assertEqual(err["error"]["code"], "invalid_input", bad)
        res, err = call(self.port, "geo_slot_machine",
                        {"job_id": by_mid["m-g1fix-noreport-20261202-000000"]["job_id"]})
        self.assertEqual(err["error"]["code"], "job_not_done")
        status, _, resp = rpc(self.port, "tools/call", {"name": "geo_slot_machine", "arguments": "p01"})
        self.assertEqual(resp["result"]["structuredContent"]["error"]["code"], "invalid_input")

    def test_fixture_holds_operator_details_and_no_answer_carries_them(self):
        raw = json.loads((FIXTURE_DATA / "measurements" / FIX / "report.json").read_text(encoding="utf-8"))
        self.assertGreater(len(operator_hits(raw)), 20)  # the fixture is dirty on purpose
        self.assertEqual(operator_hits({"x": "see https://example.org/home/a and http://x.test/Users/b"}), [])
        self.assertTrue(operator_hits({"x": "log in /Users/alice/x"}) and operator_hits({"cmd": "ls"}))
        jid, by_mid = self.job()
        answers = [call(self.port, "geo_measurements")[1]]
        for j in [jid, "job-ba9876543210", "job-0123456789ab", "job-ffffffffffff"] + [m["job_id"] for m in by_mid.values()]:
            answers.append(call(self.port, "geo_status", {"job_id": j})[1])
            for detail in ("summary", "full"):
                answers.append(call(self.port, "geo_report", {"job_id": j, "detail": detail})[1])
            answers.append(call(self.port, "geo_recommend", {"job_id": j})[1])
            answers.append(call(self.port, "geo_slot_machine", {"job_id": j})[1])
            for q in ("p01", "p02", "p03", "p99"):
                answers.append(call(self.port, "geo_slot_machine", {"job_id": j, "question_id": q})[1])
        self.assertGreater(len(answers), 40)
        for a in answers:
            self.assertEqual(operator_hits(a), [])


class TestScrub(unittest.TestCase):
    def test_paths_errors_and_keys(self):
        s = http_mode.scrub_text
        self.assertEqual(s("see /Users/alice/geo-lab/x.log now"), "see [path withheld] now")
        self.assertEqual(s("cwd=/home/bob/p"), "cwd=[path withheld]")
        self.assertEqual(s("~/.claude/settings.json"), "[path withheld]")
        self.assertEqual(s(r"C:\Users\carol\x"), "[path withheld]")
        self.assertEqual(s("https://example.org/home/page and https://x.test/tmp/a"),
                         "https://example.org/home/page and https://x.test/tmp/a")
        self.assertEqual(s("You've hit your 5-hour limit · resets 12:20am"), http_mode.WITHHELD)
        self.assertEqual(s("5 answers lost; kept. Причина: лимит использования движка (5)."), "5 answers lost; kept.")
        self.assertEqual(s("Named in 3 of 5 answers."), "Named in 3 of 5 answers.")
        out = http_mode.scrub({"a": [{"engine_meta": {"cmd": "x"}, "error": "rc=1", "name": "ok"}], "cwd": "/x"})
        self.assertEqual(out, {"a": [{"name": "ok"}]})

    def test_allowed_hosts(self):
        self.assertEqual(http_mode.allowed_hosts(8766), {"127.0.0.1:8766", "localhost:8766"})
        self.assertEqual(http_mode.allowed_hosts(8766, "https://Demo.Example.test/mcp"),
                         {"127.0.0.1:8766", "localhost:8766", "demo.example.test", "demo.example.test:443"})
        self.assertIn("demo.example.test:8443", http_mode.allowed_hosts(1, "https://demo.example.test:8443"))
        self.assertNotIn("demo.example.test", http_mode.allowed_hosts(1, "https://demo.example.test:8443"))
        for bad in ("http://demo.example.test", "demo.example.test", "https://", "https://user:pw@demo.example.test"):
            with self.assertRaises(ValueError, msg=bad):
                http_mode.allowed_hosts(8766, bad)


@unittest.skipUnless((REAL_DATA / "measurements" / SAII / "report.json").exists(), "saved SAII measurement missing")
class TestSaiiWalk(ServerCase):
    """Point 7: walk every tool's full answer for the saved SAII measurement; fail on operator details."""
    DATA = REAL_DATA

    def test_no_operator_details_and_counts_match_the_report(self):
        report = json.loads((REAL_DATA / "measurements" / SAII / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(operator_hits(report["full"]["answers"]))  # the saved file does hold such strings
        _, ms = call(self.port, "geo_measurements")
        self.assertEqual(operator_hits(ms), [])
        jid = next(m["job_id"] for m in ms["measurements"] if m["measurement_id"] == SAII)
        walked = 1
        for j in [m["job_id"] for m in ms["measurements"]] + [s for m in ms["measurements"] for s in m["saved_job_ids"]]:
            for name, args in (("geo_status", {}), ("geo_report", {}), ("geo_report", {"detail": "full"}),
                               ("geo_recommend", {}), ("geo_slot_machine", {})):
                _, out = call(self.port, name, {"job_id": j, **args})
                self.assertEqual(operator_hits(out), [], (name, args, j))
                walked += 1
        _, full = call(self.port, "geo_report", {"job_id": jid, "detail": "full"})
        self.assertNotIn(http_mode.WITHHELD, json.dumps(full, ensure_ascii=False))  # nothing useful was blanked
        self.assertIn("rows", full["full"])
        _, lst = call(self.port, "geo_slot_machine", {"job_id": jid})
        by_prompt = report["full"]["metrics"]["by_prompt"]
        self.assertEqual(len(lst["questions"]), len(report["full"]["prompts"]))
        named = fused = 0
        for q in lst["questions"]:
            _, out = call(self.port, "geo_slot_machine", {"job_id": jid, "question_id": q["question_id"]})
            self.assertEqual(operator_hits(out), [], q["question_id"])
            walked += 1
            cell = by_prompt[q["question_id"]]
            want = (sum(v["mentions"] for v in cell.values()), sum(v["n"] for v in cell.values()))
            self.assertEqual((out["mention_rate"]["numerator"], out["mention_rate"]["denominator"]), want)
            self.assertEqual((q["named_in"], q["answers"]), want)
            self.assertEqual(sum(out["roles"].values()), want[1])
            self.assertLessEqual(out["recommendation_rate"]["numerator"], out["mention_rate"]["numerator"])
            if out["question"]["counts_in_headline"]:
                for e in out["engines"]:
                    if e["engine"] == "gemini":
                        named += e["named_in"]
                        fused += sum(1 for a in e["answers"] if a["fused_with_lookalike"])
        self.assertGreater(walked, 50)
        fusion = report["headline_v2"]["identity_fusion"]["gemini"]
        self.assertEqual((fused, named), (fusion["k"], fusion["n"]))
        self.assertEqual((fused, named), (11, 14))  # the pitch number: 11 of the 14 Gemini answers that name SAII


class TestServerProcess(unittest.TestCase):
    """`python3 mcp/server.py --http ...` as the operator starts it: start line, token handling, refusals."""

    def start(self, env_extra, *args):
        env = {k: v for k, v in os.environ.items() if k != http_mode.TOKEN_ENV}
        env.update({"GEOLAB_DATA": str(FIXTURE_DATA), "GEOLAB_ALLOW_LIVE": "1", "GEOLAB_ALLOW_XAI": "1",
                    "GEOLAB_NO_LIVE": "0", **env_extra})
        proc = subprocess.Popen([sys.executable, str(PROJECT / "mcp" / "server.py"), *args], env=env,
                                cwd=str(PROJECT), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        guard = threading.Timer(30, proc.kill)
        guard.start()

        def stop():
            guard.cancel()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
            proc.stdout.close()
            proc.stderr.close()
        self.addCleanup(stop)
        return proc

    def started(self, proc):
        lines = []
        for line in proc.stderr:
            lines.append(line.rstrip("\n"))
            if line.strip().startswith("stop:"):
                break
        text = "\n".join(lines)
        m = re.search(r"http://127\.0\.0\.1:(\d+)/mcp", text)
        self.assertTrue(m, text)
        return int(m.group(1)), text

    def test_env_token_is_never_printed_and_live_stays_off(self):
        runs = PROJECT / "runs.jsonl"
        before = runs.read_bytes().count(b"\n") if runs.exists() else 0
        proc = self.start({http_mode.TOKEN_ENV: TOKEN}, "--http", "127.0.0.1:0", "--public-url", PUBLIC)
        port, text = self.started(proc)
        self.assertNotIn(TOKEN, text)
        self.assertIn("bind 127.0.0.1 only", text)
        self.assertIn(f"{PUBLIC}/mcp", text)
        self.assertNotRegex(text, r"/Users/|/home/")
        status, _, resp = rpc(port, "tools/list")
        self.assertEqual(status, 200)
        self.assertEqual({t["name"] for t in resp["result"]["tools"]}, TOOLS)
        status, _, resp = rpc(port, "tools/call", {"name": "geo_audit", "arguments": {
            "url": "https://example-club.test", "depth": "standard"}})  # GEOLAB_ALLOW_LIVE=1 changes nothing
        self.assertEqual(resp["error"]["code"], -32602)
        _, out = call(port, "geo_slot_machine", {"job_id": http_mode.derived_job_id(FIX), "question_id": "p01"})
        self.assertEqual(out["mention_rate"]["numerator"], 3)
        self.assertEqual(rpc(port, "tools/list", token="wrong-" + TOKEN)[0], 401)
        proc.terminate()
        proc.wait(timeout=10)
        rest = proc.stderr.read()
        self.assertNotIn(TOKEN, rest)  # the request log does not carry it either
        self.assertEqual(proc.stdout.read(), "")
        self.assertEqual(runs.read_bytes().count(b"\n") if runs.exists() else 0, before)

    def test_generated_token_is_printed_once_and_works(self):
        proc = self.start({}, "--http", "127.0.0.1:0")
        port, text = self.started(proc)
        found = re.findall(r"bearer token \(shown once[^)]*\): (\S+)", text)
        self.assertEqual(len(found), 1, text)
        self.assertGreaterEqual(len(found[0]), 32)
        self.assertEqual(text.count(found[0]), 1)
        self.assertEqual(rpc(port, "tools/list", token=found[0])[0], 200)
        self.assertEqual(rpc(port, "tools/list", token=TOKEN)[0], 401)
        self.assertEqual(rpc(port, "tools/list", token=found[0], host="geo-demo.example.test")[0], 421)

    def test_refused_starts(self):
        for args, word in ((("--http", "0.0.0.0:8766"), "refusing to bind"),
                           (("--http", "192.168.0.10:8766"), "refusing to bind"),
                           (("--http", "localhost:8766"), "refusing to bind"),
                           (("--http", "127.0.0.1:0", "--public-url", "http://plain.example.test"), "https"),
                           (("--http", "127.0.0.1:0"), "at least")):
            env = {http_mode.TOKEN_ENV: "short"} if word == "at least" else {http_mode.TOKEN_ENV: TOKEN}
            proc = self.start(env, *args)
            self.assertEqual(proc.wait(timeout=20), 2, args)
            err = proc.stderr.read()
            self.assertIn(word, err, args)
            self.assertNotIn(TOKEN, err)
            self.assertNotIn("Traceback", err)

    def test_stdio_still_answers_without_arguments(self):
        env = dict(os.environ, GEOLAB_DATA=str(FIXTURE_DATA))
        out = subprocess.run([sys.executable, str(PROJECT / "mcp" / "server.py")], env=env, cwd=str(PROJECT),
                             input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', capture_output=True,
                             text=True, timeout=30)
        tools = [t["name"] for t in json.loads(out.stdout.splitlines()[0])["result"]["tools"]]
        self.assertEqual(tools, ["geo_audit", "geo_status", "geo_report", "geo_recommend"])


class TestAgentCardAndDocs(unittest.TestCase):
    def test_card_has_an_http_template_and_claims_no_running_endpoint(self):
        card = json.loads((PROJECT / "mcp" / "agent-card.json").read_text(encoding="utf-8"))
        self.assertEqual([i["url"] for i in card["supportedInterfaces"]], ["stdio"])  # only what always runs
        self.assertNotIn("securitySchemes", card)  # stdio needs none; the scheme lives in the template
        tpl = card["httpInterfaceTemplate"]
        self.assertFalse(tpl["served"])
        iface = tpl["supportedInterface"]
        self.assertEqual(iface["url"], "https://<PUBLIC-HOST>/mcp")
        self.assertEqual((iface["protocolBinding"], iface["protocolVersion"]), ("MCP", "2025-06-18"))
        scheme = tpl["securitySchemes"]["bearer"]["httpAuthSecurityScheme"]
        self.assertEqual(scheme["scheme"], "Bearer")
        self.assertEqual(tpl["security"], [{"schemes": {"bearer": {"list": []}}}])
        self.assertEqual(set(tpl["tools"]), TOOLS)
        self.assertNotRegex(json.dumps(card).lower(), r"boost|first in gemini")

    def test_grok_day_page_follows_the_wording_rules(self):
        text = (PROJECT / "docs" / "GROK_DAY.md").read_text(encoding="utf-8")
        low = text.lower()
        for word in ("boost", "буст", "first in gemini", "первый в gemini", "первое место в gemini",
                     "первым в gemini"):
            self.assertNotIn(word, low)
        for need in ("11 из 14", "проверить по документации xAI в день хакатона", "--http 127.0.0.1:",
                     "--public-url", "GEOLAB_MCP_TOKEN", "geo_slot_machine", "add-engine", "упоминание",
                     "цена не проверена", "mock", "xai-api", "405", "401", "421", "403", "415", "413"):
            self.assertIn(need, text)
        self.assertIsNone(HOME_PATHS.search(text))  # an operator page may name env variables, not local paths
        marks = text.count("проверить по документации xAI в день хакатона")
        self.assertGreaterEqual(marks, 10)  # every xAI field, limit and price the project files do not hold
        self.assertNotRegex(text, r"\bxai-[A-Za-z0-9]{20,}")  # no key-looking string


if __name__ == "__main__":
    unittest.main()
