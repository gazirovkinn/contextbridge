"""B3: gaps, recommendations with evidence, experiment registry. Synthetic measurement, fake fetch and model."""
import re
import tempfile
import unittest
from pathlib import Path

from geolab import evidence, schemas
from geolab.experiments import Registry, verdict_rule
from geolab.gaps import find_gaps
from geolab.recommend import ACTIONS, TRIGGERS, mapping_table, recommend, validate

OFFER = {"url": "https://naic.example/", "final_url": "https://naic.example/", "domain": "naic.example", "name": "NAIC",
         "aliases": ["NAIC", "naic"], "category": "student AI club", "category_key": "student_club",
         "market": {"city": "Vienna", "country": "AT"}, "languages": ["en", "de"],
         "claims": [{"id": "c1", "kind": "price", "text": "Membership costs €10 per semester.", "value": "€10",
                     "source_url": "https://naic.example/join"}],
         "pages": [{"url": "https://naic.example/"}]}
ENGINES = ("claude-cli", "gemini")
PROMPTS = [{"id": "p01", "family": "non_branded", "intent_id": "i1"}, {"id": "p02", "family": "non_branded", "intent_id": "i2"},
           {"id": "p03", "family": "comparison", "intent_id": "i2"}, {"id": "p04", "family": "brand_probe", "intent_id": "i3"}]
JOBS = {"intents": [{"id": "i1", "name": "Find a community"}, {"id": "i2", "name": "Find events"}, {"id": "i3", "name": "Join"}]}


def build():
    answers, parsed = [], []
    for e in ENGINES:
        for p in PROMPTS:
            for rep in (1, 2):
                aid = f"a-{e}-{p['id']}-r{rep}"
                named = (e == "gemini" and p["id"] == "p01") or p["family"] != "non_branded"
                cites = [{"url": "https://www.reddit.com/r/wien/comments/abc/ai_clubs/"},
                         {"url": "https://bestclubs.example/vienna-ai"}]
                answers.append({"answer_id": aid, "engine": e, "prompt_id": p["id"], "ok": True, "citations": cites,
                                "raw_text": "1. Vienna AI Society - free entry, many events. 2. TechHub" + (" 3. NAIC" if named else "")})
                brands = [{"name_raw": "Vienna AI Society", "entity_id": "e2", "position": 1, "is_offer": False,
                           "snippet": "Vienna AI Society: free entry, monthly events and hackathons, price 0 EUR"},
                          {"name_raw": "TechHub", "entity_id": "e3", "position": 2, "is_offer": False,
                           "snippet": "TechHub - events and workshops, central location"}]
                if named:
                    brands.append({"name_raw": "NAIC", "entity_id": "e1", "position": 3, "is_offer": True,
                                   "snippet": "NAIC is a student club"})
                facts = []
                if p["family"] == "brand_probe":
                    facts = [{"text": "membership costs €25", "kind": "price", "status": "contradicts", "claim_id": "c1"}]
                parsed.append({"answer_id": aid, "brands": brands, "offer_mentioned": named,
                               "cited_urls": [c["url"] for c in cites], "cited_domains": ["reddit.com", "bestclubs.example"],
                               "offer_facts": facts})
    nb = [a for a in answers if a["prompt_id"] in ("p01", "p02")]

    def metric(ids):
        num = [a for a in ids if next(p for p in parsed if p["answer_id"] == a)["offer_mentioned"]]
        return {"value": len(num) / len(ids), "n": len(ids), "k": len(num), "ci95": [0.0, 0.5], "ci_method": "wilson_prompts",
                "num_ids": num, "den_ids": ids}
    all_ids = [a["answer_id"] for a in nb]
    metrics = {"scope": "non_branded",
               "overall": {"mention_rate": metric(all_ids), "sentiment": {"value": 0.2, "n": 2, "den_ids": [], "num_ids": []}},
               "by_engine": {e: {"mention_rate": metric([a for a in all_ids if f"-{e}-" in a])} for e in ENGINES},
               "by_intent": {"i1": {"mention_rate": metric([a for a in all_ids if "-p01-" in a])},
                             "i2": {"mention_rate": metric([a for a in all_ids if "-p02-" in a])}},
               "competitors": [{"entity_id": "e2", "name": "Vienna AI Society", "type": "direct",
                                "mention_rate": {"value": 1.0, "n": 8}, "top3_rate": {"value": 1.0}},
                               {"entity_id": "e3", "name": "TechHub", "type": "indirect", "mention_rate": {"value": 1.0, "n": 8}}],
               "comparison": {"win_rate": {"value": 0.25, "n": 4, "den_ids": [a["answer_id"] for a in answers if "-p03-" in a["answer_id"]]},
                              "rows": [{"prompt_id": "p03", "competitor": "Vienna AI Society", "wins": 0, "ties": 2, "losses": 2,
                                        "answer_ids": [a["answer_id"] for a in answers if "-p03-" in a["answer_id"]]}]},
               "sources": [{"domain": "reddit.com", "count": 16, "share": 0.5, "mentions_offer": None, "urls": []},
                           {"domain": "bestclubs.example", "count": 16, "share": 0.5, "mentions_offer": None, "urls": []},
                           {"domain": "naic.example", "count": 3, "share": 0.1}]}
    readiness = {"url": "https://naic.example/", "score": 0.6, "checks": [
        {"id": "robots_ai_bots", "status": "fail", "detail": "search/user agents blocked from /: OAI-SearchBot",
         "evidence_url": "https://naic.example/robots.txt",
         "data": {"agents": [{"token": "OAI-SearchBot", "purpose": "search", "allowed_offer_path": False}]}},
        {"id": "structured_data", "status": "warn", "detail": "missing Organization", "evidence_url": "https://naic.example/",
         "data": {"missing_core": ["Organization"], "missing_useful": ["Event"]}},
        {"id": "llms_txt", "status": "info", "detail": "no llms.txt; no measurable effect per OtterlyAI experiment 1",
         "evidence_url": "https://naic.example/llms.txt"},
        {"id": "content_in_html", "status": "pass", "detail": "ok", "evidence_url": "https://naic.example/"}]}
    return answers, parsed, metrics, readiness


def page_fetch(url, timeout=15):
    if "reddit" in url:
        return {"status": 200, "final_url": url, "text": "<p>Thread about AI clubs in Vienna: Vienna AI Society, TechHub.</p>"}
    if "bestclubs" in url:
        return {"status": 200, "final_url": url, "text": "<p>Best AI clubs: Vienna AI Society, NAIC, TechHub.</p>"}
    return {"status": 404, "final_url": url, "text": ""}


class Gaps(unittest.TestCase):
    def setUp(self):
        self.answers, self.parsed, self.metrics, self.readiness = build()
        self.fetched = []

        def fetch(url, timeout=15):
            self.fetched.append(url)
            return page_fetch(url)
        self.gaps = find_gaps(OFFER, self.answers, self.parsed, {"entities": []}, self.metrics, self.readiness,
                              fetch=fetch, jobs=JOBS, prompts=PROMPTS)
        self.by_kind = {}
        for g in self.gaps:
            self.by_kind.setdefault(g["kind"], []).append(g)

    def test_schema_and_ids(self):
        self.assertEqual(schemas.validate("gaps", self.gaps), [])
        self.assertEqual([g["id"] for g in self.gaps], [f"g{i}" for i in range(1, len(self.gaps) + 1)])
        for g in self.gaps:
            self.assertTrue(g["evidence_urls"], g)
            self.assertTrue(g["data_points"], g)
            if g["kind"] != "technical":
                self.assertTrue(g["answer_ids"], g)

    def test_visibility_cells(self):
        vis = self.by_kind["visibility"]
        overall = vis[0]
        self.assertIn("«NAIC» назван в 2 из 8 ответов", overall["finding"])
        cells = {(g["scope"].get("intent_id"), g["scope"].get("engine")) for g in vis}
        self.assertIn(("i1", "claude-cli"), cells)
        self.assertIn(("i2", "gemini"), cells)
        self.assertNotIn(("i1", "gemini"), cells)  # offer named in 2 of 2 there, but leader also -> lead not ahead
        g = next(g for g in vis if g["scope"].get("intent_id") == "i2" and g["scope"].get("engine") == "gemini")
        self.assertEqual(g["severity"], "high")
        self.assertIn("Vienna AI Society", [c["name"] for c in g["competitor_values"]])

    def test_source_gaps_fetch_at_most_five_and_check_mention(self):
        self.assertLessEqual(len(self.fetched), 5)
        src = self.by_kind["source"]
        self.assertEqual([g["source"]["domain"] for g in src], ["reddit.com"])  # bestclubs names NAIC -> no gap
        self.assertIn("не называет «NAIC»", src[0]["finding"])

    def test_fact_positioning_technical(self):
        fact = self.by_kind["stale_fact"][0]
        self.assertEqual(fact["severity"], "high")
        self.assertIn("https://naic.example/join", fact["evidence_urls"])
        self.assertIn("в 4 ответах", fact["finding"])
        pos = self.by_kind["positioning"][0]
        self.assertIn("0.25", pos["finding"])
        tech = {g["criterion"] for g in self.by_kind["technical"]}
        self.assertEqual(tech, {"robots_ai_bots", "structured_data"})

    def test_rule_criteria(self):
        crit = {g["criterion"] for g in self.by_kind.get("criterion", [])}
        self.assertIn("мероприятия", crit)
        self.assertIn("цена", crit)
        price = next(g for g in self.by_kind["criterion"] if g["criterion"] == "цена")
        self.assertTrue(price["page_states_it"])

    def test_llm_criteria_validated(self):
        def llm(purpose, prompt, schema_hint=""):
            self.assertEqual(purpose, "gaps")
            return [{"criterion": "цена", "offer_value": "не упомянуто", "competitor_values": [{"name": "Vienna AI Society", "value": "бесплатно"}],
                     "answer_ids": ["a-gemini-p02-r1", "a-fake-1"], "evidence_urls": ["https://invented.example/x"], "severity": "high"},
                    {"criterion": "призрак", "answer_ids": ["nope"]}]
        gaps = find_gaps(OFFER, self.answers, self.parsed, {}, self.metrics, self.readiness, llm=llm, fetch=False,
                         jobs=JOBS, prompts=PROMPTS)
        crit = [g for g in gaps if g["kind"] == "criterion"]
        self.assertEqual(len(crit), 1)
        self.assertEqual(crit[0]["answer_ids"], ["a-gemini-p02-r1"])
        self.assertNotIn("https://invented.example/x", crit[0]["evidence_urls"])


class Recommend(unittest.TestCase):
    def setUp(self):
        a, p, self.metrics, self.readiness = build()
        self.gaps = find_gaps(OFFER, a, p, {}, self.metrics, self.readiness, fetch=page_fetch, jobs=JOBS, prompts=PROMPTS)
        self.local = evidence.load_evidence(evidence.LOCAL_PATH)

    def check(self, ev):
        recs = recommend(self.gaps, self.readiness, self.metrics, ev, max_items=8, offer=OFFER)
        self.assertEqual(validate(recs, ev), [])
        self.assertEqual(schemas.validate("recommendations", recs), [])
        self.assertLessEqual(len(recs), 8)
        self.assertEqual([r["priority"] for r in recs], list(range(1, len(recs) + 1)))
        gap_ids = {g["id"] for g in self.gaps}
        for r in recs:
            self.assertTrue(set(r["gap_ids"]) <= gap_ids)
            self.assertTrue(r["evidence"] and all(e["url"] for e in r["evidence"]))
            self.assertIn("Основание: OtterlyAI", r["why"])
            self.assertNotIn("{", r["action"])
        return recs

    def test_local_base(self):
        recs = self.check(self.local)
        keys = [r["tactic_key"] for r in recs]
        self.assertIn("llms_dont", keys)
        dont = next(r for r in recs if r["tactic_key"] == "llms_dont")
        self.assertEqual(dont["kind"], "dont")
        self.assertIn("listicles", keys)
        # round-3 rule 2a: a positive OtterlyAI result is a direction to test, never a flat "do"
        self.assertEqual(next(r for r in recs if r["tactic_key"] == "listicles")["kind"], "test")
        self.assertIn("robots_allow", keys)
        self.assertEqual(recs[-1]["kind"], "dont")
        self.assertTrue(any("«NAIC» назван в 2 из 8" in r["why"] for r in recs))

    def test_r3_base_if_present(self):
        if not evidence.R3_PATH.exists():
            self.skipTest("R3 evidence base not present")
        r3 = evidence.load_evidence(evidence.R3_PATH)
        if not r3:
            self.skipTest("R3 evidence base does not validate")
        recs = self.check(r3)
        self.assertTrue(all(i.startswith("otterly-exp-") for r in recs for i in r["evidence_ids"]))

    def test_validate_catches_problems(self):
        recs = recommend(self.gaps, self.readiness, self.metrics, self.local, offer=OFFER)
        bad = [dict(recs[0], id="x1", evidence_ids=["otterly-999"]),
               dict(recs[0], id="x2", evidence=[{"source": "s", "url": "", "result": "r"}]),
               dict(recs[0], id="x3", evidence=[{"source": "s", "url": "https://elsewhere.example", "result": "r"}])]
        probs = validate(bad, self.local)
        self.assertTrue(any(p.startswith("x1:") and "not in the loaded base" in p for p in probs))
        self.assertTrue(any(p.startswith("x2:") and "empty url" in p for p in probs))
        self.assertTrue(any(p.startswith("x3:") and "does not belong" in p for p in probs))

    def test_mapping_resolves_to_urls_in_local_base(self):
        # OtterlyAI numbers resolve in the local base; "paper:<slug>" ids in the R4 papers (second source,
        # added by load_evidence() without an explicit path; skipped when R4's data.json is absent)
        papers = evidence.load_papers()
        num, ids = evidence.by_number(self.local), evidence.by_id(papers)
        for key, spec in ACTIONS.items():
            if not papers:
                spec = dict(spec, evidence=[n for n in spec["evidence"] if not str(n).startswith("paper:")])
            for n in spec["evidence"]:
                it = ids.get("paper-" + n[6:]) if isinstance(n, str) and n.startswith("paper:") else num.get(n)
                self.assertIsNotNone(it, f"{key}: {n} not in the loaded base")
                self.assertTrue(it["url"], f"{key}: {n} has no url")
        self.assertTrue(all(k in ACTIONS for _g, _s, ks in TRIGGERS for k in ks))
        self.assertGreater(len(mapping_table()), 20)

    def test_no_evidence_no_recommendation(self):
        self.assertEqual(recommend(self.gaps, self.readiness, self.metrics, [], offer=OFFER), [])


class Experiments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        a, p, self.metrics, self.readiness = build()
        self.gaps = find_gaps(OFFER, a, p, {}, self.metrics, self.readiness, fetch=False, jobs=JOBS, prompts=PROMPTS)
        self.ev = evidence.load_evidence(evidence.LOCAL_PATH)
        self.recs = recommend(self.gaps, self.readiness, self.metrics, self.ev, offer=OFFER)
        self.mde_calls = []

        def fake_mde(cells):
            self.mde_calls.append(len(cells))
            return 0.3
        self.reg = Registry(Path(self.tmp.name) / "experiments" / "registry.json", mde=fake_mde,
                            compare=lambda a, b, metric="mention_rate", scope=None: {"diff": 0.2, "ci95": [0.05, 0.35]})
        cells = [{"prompt_id": pid, "engine": e, "outcomes": [0, 1]} for pid in ("p01", "p02") for e in ENGINES]
        self.exps = self.reg.propose(OFFER, self.gaps, self.recs, {"metrics": self.metrics, "cells": cells,
                                                                    "intent_of": {"p01": "i1", "p02": "i2"}},
                                     "m-naic-20261212-120000", evidence=self.ev)

    def tearDown(self):
        self.tmp.cleanup()

    def test_propose_at_least_five(self):
        self.assertGreaterEqual(len(self.exps), 5)
        self.assertEqual(schemas.validate("registry", {"experiments": self.exps}), [])
        for e in self.exps:
            for k in ("hypothesis", "change", "metric", "scope", "baseline_measurement_id", "baseline", "mde", "control"):
                self.assertIn(k, e)
            self.assertEqual(e["status"], "planned")
            self.assertEqual(e["baseline_measurement_id"], "m-naic-20261212-120000")
            self.assertEqual(e["control"]["metric"], "competitors_mean_mention_rate")
            self.assertEqual(e["control"]["baseline"], 1.0)
        self.assertTrue(any("A/A" in e["title"] for e in self.exps))
        mr = [e for e in self.exps if e["metric"] == "mention_rate"]
        self.assertTrue(all(e["mde"] == 0.3 for e in mr))
        self.assertEqual(len({e["id"] for e in self.exps}), len(self.exps))
        self.assertTrue(all(e["id"].startswith("exp-naic-") for e in self.exps))

    def test_propose_fills_to_five_without_recs(self):
        reg = Registry(Path(self.tmp.name) / "r2.json", mde=lambda c: 0.25)
        exps = reg.propose(OFFER, [], [], self.metrics, "m-x", evidence=self.ev)
        self.assertEqual(len(exps), 5)
        self.assertEqual(exps[0]["baseline"]["value"], 0.25)  # bare metrics.json accepted

    def test_lifecycle_and_save(self):
        e = self.exps[0]
        self.reg.start(e["id"], "change went live")
        with self.assertRaises(ValueError):
            self.reg.close(e["id"])
        cmp = self.reg.compare({}, {})
        self.reg.record_followup(e["id"], "m-naic-20261226-120000", {**cmp, "b": {"value": 0.45, "ci95": [0.3, 0.6], "n": 8},
                                                                     "control": {"followup": 1.0}})
        self.assertEqual(self.reg.get(e["id"])["status"], "measured")
        self.assertEqual(self.reg.get(e["id"])["verdict_legacy"], "improved")
        self.assertEqual(self.reg.get(e["id"])["verdict"], "signal")  # round-3 vocabulary
        self.assertIn("контроль", self.reg.get(e["id"])["verdict_text"])
        self.reg.close(e["id"])
        path = self.reg.save()
        again = Registry(path)
        self.assertEqual(again.get(e["id"])["status"], "closed")
        self.assertEqual(len(again.all()), len(self.exps))
        with self.assertRaises(ValueError):
            self.reg.add(dict(e))

    def test_b2_inputs_shape_and_compare_output(self):
        answers, parsed, metrics, _r = build()
        prompts = [dict(p, id=p["id"]) for p in PROMPTS]
        mi = {"answers": answers, "parsed_list": parsed, "prompts": prompts, "jobs": JOBS, "offer": OFFER,
              "entities": {}, "metrics": metrics}
        seen = []
        reg = Registry(Path(self.tmp.name) / "r3.json", mde=lambda cells: seen.append(cells) or 0.2)
        exps = reg.propose(OFFER, self.gaps, self.recs, mi, "m-b2", evidence=self.ev)
        self.assertGreaterEqual(len(exps), 5)
        allcells = max(seen, key=len)
        self.assertEqual(sorted((c["prompt_id"], c["engine"]) for c in allcells),
                         [("p01", "claude-cli"), ("p01", "gemini"), ("p02", "claude-cli"), ("p02", "gemini")])
        # output shape of geolab.metrics.compare
        cmp = {"metric": "mention_rate", "a": {"value": 0.25, "n": 8}, "b": {"value": 0.6, "n": 8}, "diff": 0.35,
               "ci95": [0.1, 0.6], "verdict": "improved", "mde": 0.3,
               "control": {"metric": "competitors_mean_mention_rate", "baseline": 0.9, "followup": 0.92, "diff": 0.02}}
        e = reg.record_followup(exps[0]["id"], "m-b2-follow", cmp)
        self.assertEqual(e["verdict_legacy"], "improved")
        self.assertEqual(e["verdict"], "signal")
        self.assertEqual(e["followup"]["value"], 0.6)
        cmp["control"]["diff"] = 0.33
        e2 = reg.record_followup(exps[1]["id"], "m-b2-follow", cmp)
        self.assertEqual(e2["verdict_legacy"], "drift")
        self.assertIn(e2["verdict"], ("signal", "noise", "underpowered"))

    def test_verdict_rule(self):
        self.assertEqual(verdict_rule(0.2, [0.05, 0.35], 0.0), "improved")
        self.assertEqual(verdict_rule(-0.2, [-0.35, -0.05], 0.0), "worsened")
        self.assertEqual(verdict_rule(0.1, [-0.05, 0.25], 0.0), "no_detectable_effect")
        self.assertEqual(verdict_rule(0.2, [0.05, 0.35], 0.18), "drift")
        self.assertEqual(verdict_rule(None, None, None), "no_detectable_effect")

    def test_due(self):
        import datetime as dt
        e = self.exps[0]
        self.reg.start(e["id"])
        self.assertEqual(self.reg.due(), [])
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=60)
        self.assertEqual([x["id"] for x in self.reg.due(later)], [e["id"]])


if __name__ == "__main__":
    unittest.main()


class RussianTexts(unittest.TestCase):
    """Every template renders as correct Russian with and without an offer: no empty brackets, no bare intent ids."""
    BAD = ("()", "( ", "(, ", ", )", "{", "}", "  ")

    def check_text(self, t, intent_ids=("i1", "i2", "i3")):
        for b in self.BAD:
            self.assertNotIn(b, t, t)
        for iid in intent_ids:
            self.assertIsNone(re.search(rf"(?<![\w-]){iid}(?![\w])", t), t)
        for wrong in ("упоминания предложение", "Внести предложение в", "что такое предложение", "предложение назван ",
                      "(городе)", "(предложений", ") (", "; Ваш бренд", "на странице на странице"):
            self.assertNotIn(wrong, t, t)

    def render_all(self, offer, gaps, readiness):
        from geolab.recommend import _ctx, _fill
        ctx = _ctx(offer, gaps, readiness)
        out = []
        for key, spec in ACTIONS.items():
            out.append(_fill(spec["action"], ctx))
            out.append(_fill(spec.get("kind_reason", ""), ctx))
        return out

    def test_every_template_with_and_without_offer(self):
        a, p, metrics, readiness = build()
        bare = {"url": "https://x.example/", "domain": "x.example"}
        for offer in (OFFER, bare, {}):
            for jobs in (JOBS, None):
                gaps = find_gaps(offer or OFFER, a, p, {}, metrics, readiness, fetch=page_fetch, jobs=jobs, prompts=PROMPTS)
                for t in self.render_all(offer, gaps, readiness):
                    self.check_text(t, () if jobs is None else ("i1", "i2", "i3"))
                for t in self.render_all(offer, [], {}):  # no gap data at all
                    self.check_text(t)

    def test_recommendations_and_gaps_read_correctly(self):
        a, p, metrics, readiness = build()
        ev = evidence.load_evidence(evidence.LOCAL_PATH)
        for offer in (OFFER, {"url": "https://x.example/", "domain": "x.example", "market": {}}):
            gaps = find_gaps(offer, a, p, {}, metrics, readiness, fetch=page_fetch, jobs=JOBS, prompts=PROMPTS)
            for g in gaps:
                self.check_text(g["finding"])
                for dp in g["data_points"]:
                    self.check_text(dp)
            for r in recommend(gaps, readiness, metrics, ev, max_items=20, offer=offer):
                self.check_text(r["action"])
                self.check_text(r["why"].split("Основание:")[0])
        anon_gaps = find_gaps({"domain": "x.example"}, a, p, {}, metrics, readiness, fetch=False, jobs=JOBS, prompts=PROMPTS)
        self.assertTrue(any(g["finding"].startswith("Ваш бренд назван") for g in anon_gaps))

    def test_intent_names_replace_ids(self):
        a, p, metrics, readiness = build()
        gaps = find_gaps(OFFER, a, p, {}, metrics, readiness, fetch=False, jobs=JOBS, prompts=PROMPTS)
        cells = [g for g in gaps if (g.get("scope") or {}).get("intent_id")]
        self.assertTrue(cells)
        for g in cells:
            self.assertIn("«Find", g["finding"])
            self.assertEqual(g["scope"]["intent_name"], {"i1": "Find a community", "i2": "Find events"}[g["scope"]["intent_id"]])
        recs = recommend(gaps, readiness, metrics, evidence.load_evidence(evidence.LOCAL_PATH), max_items=20, offer=OFFER)
        fp = [r for r in recs if r["tactic_key"] == "feature_pages"]
        for r in fp:
            self.assertIn("«Find", r["action"])

    def test_fetch_errors_become_plain_russian(self):
        from geolab.gaps import why_not_checked, tech_finding

        def broken(url, timeout=15):
            return {"status": 0, "final_url": url, "text": "",
                    "error": "robots_disallowed: robots.txt unreachable (URLError: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED]>)"}
        a, p, metrics, readiness = build()
        gaps = find_gaps(OFFER, a, p, {}, metrics, readiness, fetch=broken, jobs=JOBS, prompts=PROMPTS)
        src = [g for g in gaps if g["kind"] == "source"]
        self.assertTrue(src)
        for g in src:
            self.assertNotIn("URLError", g["finding"])
            self.assertNotIn("robots_disallowed", g["finding"])
            self.assertIn("страница не проверена: robots.txt сайта недоступен", g["finding"])
        self.assertEqual(why_not_checked({"status": 0, "error": "URLError: [SSL: TLS_ALERT_HANDSHAKE_FAILURE]"}),
                         "ошибка сертификата или TLS на сайте")
        self.assertEqual(why_not_checked({"status": 404, "error": None}), "сайт ответил ошибкой HTTP 404")
        f = tech_finding({"id": "http_status", "status": "fail", "data": {"status": 0, "error": "URLError: timed out"}})
        self.assertEqual(f, "страница не открылась: сайт не ответил вовремя")
        for c in readiness["checks"]:
            if c["status"] in ("fail", "warn"):
                t = tech_finding(c)
                self.assertNotIn("blocked from", t)
                self.check_text(t)
