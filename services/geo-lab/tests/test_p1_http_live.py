"""P1, part A: the HTTP mode (mcp/http_mode.py) on the live data of both saved measurements, and the points of the
lead's review: batch 400, Accept with SSE only, the gate sentence after scrubbing, ordinary words not withheld,
nothing written into the data folder. Servers bind 127.0.0.1 on a free port and are stopped by the test.
No engine or model call; runs.jsonl keeps its length. Reports may gain keys while P2 rebuilds them: read defensively."""
import json
import os
import sys
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "mcp"))

import http_mode  # noqa: E402
from tests.test_g1_http import REAL_DATA, ServerCase, call, operator_hits, request, rpc  # noqa: E402

SAII = "m-saii-at-20261212-200050"
ROOM = "m-loffice-at-20261213-140015"


def report_of(mid):
    return json.loads((REAL_DATA / "measurements" / mid / "report.json").read_text(encoding="utf-8"))


def withheld(obj, path="$"):
    """Paths of strings replaced by the scrub."""
    if isinstance(obj, dict):
        return [p for k, v in obj.items() for p in withheld(v, f"{path}.{k}")]
    if isinstance(obj, list):
        return [p for i, x in enumerate(obj) for p in withheld(x, f"{path}[{i}]")]
    return [path] if isinstance(obj, str) and http_mode.WITHHELD in obj else []


@unittest.skipUnless((REAL_DATA / "measurements" / ROOM / "report.json").exists(), "meeting-room report not here")
class TestMeetingRoom(ServerCase):
    DATA = REAL_DATA

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.jid = http_mode.derived_job_id(ROOM)

    def test_listed_with_the_saii_measurement(self):
        _, ms = call(self.port, "geo_measurements")
        by_id = {m["measurement_id"]: m for m in ms["measurements"]}
        self.assertIn(SAII, by_id)
        self.assertIn(ROOM, by_id)
        self.assertEqual(by_id[ROOM]["job_id"], self.jid)
        self.assertEqual(by_id[ROOM]["status"], "done")
        self.assertEqual(by_id[ROOM]["questions"], 19)
        self.assertEqual(operator_hits(ms), [])

    def test_question_list_has_19_with_text_and_p02_as_lost(self):
        _, lst = call(self.port, "geo_slot_machine", {"job_id": self.jid})
        rows = {q["question_id"]: q for q in lst["questions"]}
        with_text = [q for q in rows.values() if q.get("text")]
        self.assertEqual(len(with_text), 19)
        self.assertEqual(rows["p02"]["status"], "lost_in_incident")
        self.assertIsNone(rows["p02"]["text"])
        self.assertEqual((rows["p02"]["answers"], rows["p02"]["counts_in_headline"]), (0, False))
        self.assertEqual(lst["questions"][0]["question_id"], "p01")
        self.assertEqual(lst["questions"][1]["question_id"], "p02")
        self.assertTrue(set(lst["suggested_question_ids"]) <= set(rows))

    def test_one_question_matches_the_report(self):
        rep = report_of(ROOM)
        cell = rep["full"]["metrics"]["by_prompt"]["p05"]
        want = (sum(v["mentions"] for v in cell.values()), sum(v["n"] for v in cell.values()))
        _, out = call(self.port, "geo_slot_machine", {"job_id": self.jid, "question_id": "p05"})
        self.assertEqual((out["mention_rate"]["numerator"], out["mention_rate"]["denominator"]), want)
        self.assertEqual(sum(out["roles"].values()), want[1])
        self.assertLessEqual(out["recommendation_rate"]["numerator"], out["mention_rate"]["numerator"])
        self.assertIn("mention is not a recommendation", out["note"])
        self.assertEqual(operator_hits(out), [])

    def test_lost_question_is_not_an_error(self):
        res, out = call(self.port, "geo_slot_machine", {"job_id": self.jid, "question_id": "p02"})
        self.assertFalse(res.get("isError"))
        self.assertEqual(out["question"]["status"], "lost_in_incident")
        self.assertEqual(out["mention_rate"]["denominator"], 0)
        self.assertIn("lost its text in an incident", out["reading"])
        res, out = call(self.port, "geo_slot_machine", {"job_id": self.jid, "question_id": "p99"})
        self.assertTrue(res.get("isError"))
        self.assertEqual(out["error"]["code"], "unknown_question")

    def test_report_summary_and_full_keep_the_gate_sentence(self):
        _, s = call(self.port, "geo_report", {"job_id": self.jid})
        self.assertEqual(operator_hits(s), [])
        self.assertIn("restored after an incident", s["gates"]["provenance_sentence_en"])
        self.assertIs(s["gates"]["restored"], True)
        self.assertEqual(s["gates"]["lost_question_ids"], ["p02"])
        self.assertNotIn("_status/", json.dumps(s, ensure_ascii=False))  # the provenance records stay on the server
        _, f = call(self.port, "geo_report", {"job_id": self.jid, "detail": "full"})
        self.assertEqual(operator_hits(f), [])
        self.assertIn("rows", f["full"])
        self.assertEqual(f["full"]["funnel"]["overall"]["lost_in_incident"], 4)  # a denominator count, kept
        self.assertIn("restored after an incident", f["gates"]["provenance_sentence_en"])
        self.assertLess(len(json.dumps(f)), 400_000)
        self.assertEqual(withheld(s) + withheld(f), [])

    def test_recommendations(self):
        _, out = call(self.port, "geo_recommend", {"job_id": self.jid})
        self.assertTrue(out["recommendations"])
        for r in out["recommendations"]:
            self.assertIn(r["kind"], ("do", "test", "dont"))
        self.assertIsInstance(out["do_not_do"], list)
        self.assertEqual(operator_hits(out), [])
        self.assertEqual(withheld(out), [])


class TestCardVersion(unittest.TestCase):
    def test_card_version_is_the_server_version(self):
        from geolab import __version__
        card = json.loads((PROJECT / "mcp" / "agent-card.json").read_text(encoding="utf-8"))
        self.assertEqual(card["version"], __version__)  # serverInfo.version of initialize is __version__ too
        self.assertEqual(card["httpInterfaceTemplate"]["tools"], [t["name"] for t in http_mode.HTTP_TOOLS])
        self.assertFalse(card["httpInterfaceTemplate"]["served"])


class TestDayGuide(unittest.TestCase):
    def test_four_commands_first_and_the_live_port(self):
        text = (PROJECT / "docs" / "GROK_DAY.md").read_text(encoding="utf-8")
        block = text.split("```")[1].strip().splitlines()
        self.assertEqual(len(block), 4)
        self.assertTrue(block[0].startswith("export GEOLAB_MCP_TOKEN="))
        self.assertEqual(block[1], "python3 mcp/server.py --http 127.0.0.1:8766 --public-url https://<host>")
        self.assertIn("add-engine m-saii-at-20261212-200050 --engine xai --yes", block[2])
        self.assertTrue(block[3].startswith("python3 -m geolab report "))
        self.assertNotIn("127.0.0.1:8765", text)  # another project listens on 8765
        for need in ("m-loffice-at-20261213-140015", "job-eb3cc139b2e5", "job-74d07e009620", "lost_in_incident",
                     "--questions headline|all", "11 из 14", "не равно рекомендации"):
            self.assertIn(need, text)
        for name in (t["name"] for t in http_mode.HTTP_TOOLS):
            self.assertIn(name, text)
        self.assertEqual(http_mode.derived_job_id(ROOM), "job-eb3cc139b2e5")
        self.assertEqual(http_mode.derived_job_id(SAII), "job-74d07e009620")


class TestReviewPoints(ServerCase):
    DATA = REAL_DATA

    def test_batch_is_http_400_with_32600(self):
        status, _, raw = request(self.port, body=[{"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                                  {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], -32600)

    def test_accept_with_sse_only_is_answered_with_json(self):
        status, headers, resp = rpc(self.port, "tools/list", headers={"Accept": "text/event-stream"})
        self.assertEqual((status, headers["content-type"]), (200, "application/json"))
        self.assertEqual(len(resp["result"]["tools"]), 5)
        status, _, _ = rpc(self.port, "tools/list", headers={"Accept": "text/html, image/png"})
        self.assertEqual(status, 406)

    def test_ordinary_words_are_not_withheld(self):
        s = http_mode.scrub_text
        for ok in ("Each member has a quota of 8 meeting-room hours per month.",
                   "Квота на переговорную: 8 часов в месяц.",
                   "The booking form timed out for one visitor, so we added a phone number.",
                   "сайт не ответил вовремя"):
            self.assertEqual(s(ok), ok)
        for bad in ("429: quota exceeded for this project", "Request timed out after 120s",
                    "движок не ответил вовремя", "RESOURCE_EXHAUSTED", "You've hit your usage limit"):
            self.assertEqual(s(bad), http_mode.WITHHELD, bad)

    def test_withheld_strings_per_tool_on_both_measurements(self):
        """Nothing is replaced by the withheld marker on either saved measurement; the only scrub edits are the
        reason tails of the 'N answers were not received' caveats (the count stays)."""
        counts = {}
        for mid in (SAII, ROOM):
            jid = http_mode.derived_job_id(mid)
            _, lst = call(self.port, "geo_slot_machine", {"job_id": jid})
            calls = [("geo_status", {}), ("geo_report", {}), ("geo_report", {"detail": "full"}),
                     ("geo_recommend", {}), ("geo_slot_machine", {})]
            calls += [("geo_slot_machine", {"question_id": q["question_id"]}) for q in lst["questions"]]
            for name, args in calls:
                _, out = call(self.port, name, {"job_id": jid, **args})
                counts[(mid, name)] = counts.get((mid, name), 0) + len(withheld(out))
        self.assertEqual(sum(counts.values()), 0, {k: v for k, v in counts.items() if v})

    def test_nothing_is_written_into_the_data_folder(self):
        def snapshot():
            return {str(p.relative_to(REAL_DATA)): (p.stat().st_mtime_ns, p.stat().st_size)
                    for p in REAL_DATA.rglob("*") if p.is_file()}
        runs = PROJECT / "runs.jsonl"
        runs_before = runs.read_bytes().count(b"\n") if runs.exists() else None
        before = snapshot()
        _, ms = call(self.port, "geo_measurements")
        for m in ms["measurements"]:
            jid = m["job_id"]
            for name, args in (("geo_status", {}), ("geo_report", {}), ("geo_report", {"detail": "full"}),
                               ("geo_recommend", {}), ("geo_slot_machine", {}),
                               ("geo_slot_machine", {"question_id": "p01"})):
                call(self.port, name, {"job_id": jid, **args})
        rpc(self.port, "tools/call", {"name": "geo_audit", "arguments": {"url": "https://saii.at"}})
        after = snapshot()
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        # P2 may rebuild a report while this runs: only report files of P2's rebuild are tolerated
        self.assertEqual([k for k in changed if not k.endswith(("report.json", "report.html"))], [], changed)
        self.assertFalse([k for k in after if k.startswith("jobs/") and k not in before])
        if runs_before is not None:
            self.assertEqual(runs.read_bytes().count(b"\n"), runs_before)


if __name__ == "__main__":
    unittest.main()
