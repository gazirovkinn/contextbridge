"""D3b (13.12): recommendations from the measurement's own data, outreach filter, competitor_instead vs identity,
institutions, OG/canonical triggers, dont_first, experiments (prompts power, feasibility, separability, ids),
the short-query slice. Synthetic data, no network, no model; one read-only smoke test on the stored SAII material."""
import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from geolab import evidence, schemas
from geolab.experiments import Registry, feasible_before, mark_separability
from geolab.gaps import (competitor_domains, dated_items, find_gaps, identity_gaps, is_institution,
                         stale_own_page_gaps)
from geolab.recommend import meta_subtype, recommend, validate
from tests.test_b3_gaps_recommend_lab import JOBS, OFFER, PROMPTS, build

ROOT = Path(__file__).resolve().parent.parent
SAII_MID = ROOT / "data" / "measurements" / "m-saii-at-20261212-200050"
DRAFTS = ROOT / "data" / "drafts" / "saii"

PAGE = ("NAIC\nLearn AI by doing.\nNAIC is the AI club at Uni X.\n3 DEC · THU Free · 70 seats\nNAIC Talks: AI in Practice\n"
        "18:00 doors · Festsaal 2\nSave my seat\nNext: 15 JAN · FRI Workshop\n")


def offer_with_page(**kw):
    o = copy.deepcopy(OFFER)
    o["pages"] = [{"url": "https://naic.example/", "text": PAGE}]
    o["fetched_at"] = "2026-12-12T18:47:53+00:00"
    o["aliases"] = ["NAIC", "naic", "Network for AI Collaboration"]
    o["lookalikes"] = ["Vienna AI Society", "vienna-ai-society.example"]
    o.update(kw)
    return o


def data():
    a, p, m, r = build()
    pb = {x["answer_id"]: x for x in p}
    ab = {x["answer_id"]: x for x in a}
    # claude names the offer as past in two answers, cites an events listing
    for aid in ("a-claude-cli-p01-r1", "a-claude-cli-p01-r2"):
        pb[aid]["offer_mentioned"] = True
        pb[aid]["engine"] = "claude-cli"
        pb[aid]["offer_facts"] = [{"text": "NAIC Talks on 3 Dec has already happened", "kind": "date", "status": "matches"}]
        pb[aid]["cited_urls"] = ["https://events-listing.example/e/naic-talks", "https://vienna-ai-society.example/"]
        ab[aid]["raw_text"] = ("1. Vienna AI Society\n- The [uni clubs page](https://uni.example/clubs) also lists "
                               "**Network for AI Collaboration**.\n2. NAIC Talks took place on 3 Dec.")
    for x in p:
        x.setdefault("engine", x["answer_id"].split("-")[1] if "-claude-cli-" not in x["answer_id"] else "claude-cli")
    # gemini fuses: the fused line links the look-alike's site
    for aid in ("a-gemini-p01-r1", "a-gemini-p01-r2"):
        pb[aid]["identity"] = "fused_with_lookalike"
        ab[aid]["raw_text"] = ("1. [Vienna AI Society](https://vienna-ai-society.example) (auch unter der Marke "
                               "[NAIC](https://naic.example)) ist ein Verein.")
        pb[aid]["cited_urls"] = ["https://vienna-ai-society.example", "https://naic.example"]
    gem = ["a-gemini-p01-r1", "a-gemini-p01-r2"]
    m["identity"] = {"overall": {"identity_fusion_rate": {"value": 1.0, "n": 2, "num_ids": gem, "den_ids": gem}},
                     "by_engine": {"gemini": {"identity_fusion_rate": {"value": 1.0, "n": 2, "num_ids": gem, "den_ids": gem}}}}
    cl = [x for x in m["overall"]["mention_rate"]["den_ids"] if "-claude-cli-" in x]
    m["competitor_instead"] = {"overall": {"value": 0.5, "n": 8, "num_ids": ["a-claude-cli-p02-r1", "a-gemini-p02-r1"]},
                               "by_engine": {"claude-cli": {"value": 0.25, "n": 4, "num_ids": ["a-claude-cli-p02-r1"], "den_ids": cl},
                                             "gemini": {"value": 0.25, "n": 4, "num_ids": ["a-gemini-p02-r1"]}},
                               "by_competitor": [{"name": "Vienna AI Society", "by_engine": {"claude-cli": 1, "gemini": 1}}]}
    m["competitors"] = [{"entity_id": "e9", "name": "WU", "type": "direct", "kind": "institution", "mention_rate": {"value": 1.0}},
                        {"entity_id": "e8", "name": "TU Wien", "type": "direct", "mention_rate": {"value": 0.99}}] + m["competitors"]
    ents = {"entities": [{"name": "Vienna AI Society", "type": "lookalike", "url": "https://vienna-ai-society.example"},
                         {"name": "TechHub", "type": "indirect", "url": "https://techhub.example/"},
                         {"name": "START Vienna", "type": "direct", "url": "https://www.meetup.com/start-vienna/"},
                         {"name": "TU Wien Robotics Club", "type": "direct", "url": "https://tuwrc.example"}]}
    return a, p, m, r, ents


def run(offer=None, **kw):
    a, p, m, r, ents = data()
    offer = offer or offer_with_page()
    gaps = find_gaps(offer, a, p, ents, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS, **kw)
    recs = recommend(gaps, r, m, evidence.load_evidence(), offer=offer, max_items=12)
    return gaps, recs, (a, p, m, r, ents)


class DatedItems(unittest.TestCase):
    def test_weekday_picks_year_and_future_items_stay(self):
        items = {x["date"]: x for x in dated_items(PAGE, dt.date(2026, 12, 12))}
        self.assertIn("2026-12-03", items)
        self.assertTrue(items["2026-12-03"]["weekday_matches"])
        self.assertEqual(items["2026-12-03"]["cta"], "Save my seat")
        self.assertIn("2027-01-15", items)  # FRI 15 Jan 2027 is in the future, not stale

    def test_numeric_and_iso(self):
        ds = {x["date"] for x in dated_items("Event 03.12.2026\nnext 2027-02-01", dt.date(2026, 12, 12))}
        self.assertEqual(ds, {"2026-12-03", "2027-02-01"})


class OwnPageStale(unittest.TestCase):
    def test_gap_from_judge_statements(self):
        gaps, recs, _ = run()
        g = next(g for g in gaps if g.get("source_of_error") == "own_page")
        self.assertEqual(g["kind"], "stale_fact")
        self.assertEqual(g["own_page"]["date"], "2026-12-03")
        self.assertEqual(g["roles_source"], "judge_statements")
        self.assertEqual(g["answer_ids"], ["a-claude-cli-p01-r1", "a-claude-cli-p01-r2"])
        self.assertIn("Claude: в 2 из 2 ответов", g["finding"])
        self.assertEqual(schemas.validate("gaps", gaps), [])
        rec = recs[0]
        self.assertEqual(rec["tactic_key"], "event_update_own_page")
        self.assertEqual(rec["kind"], "do")
        self.assertIn("«3 DEC · THU Free · 70 seats»", rec["action"])
        self.assertIn("events-listing.example", rec["action"])  # where Claude finds the offer
        self.assertIn(g["id"], rec["gap_ids"])

    def test_facts_json_roles_take_precedence(self):
        a, p, m, r, ents = data()
        facts = {"per_answer": {"a-claude-cli-p01-r1": {"offer": {"role": "past_or_not_applicable", "fact_ids": ["f1"]}},
                                "a-claude-cli-p01-r2": {"offer": {"role": "listed", "fact_ids": []}}},
                 "facts": [{"fact_id": "f1", "kind": "mention", "phrase": "[NAIC Talks](https://x.example) was on 3 Dec"}]}
        gaps = find_gaps(offer_with_page(), a, p, ents, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS, facts=facts)
        g = next(g for g in gaps if g.get("source_of_error") == "own_page")
        self.assertEqual(g["roles_source"], "facts.json")
        self.assertEqual(g["answer_ids"], ["a-claude-cli-p01-r1"])
        self.assertIn("«NAIC Talks was on 3 Dec»", g["finding"])  # markdown stripped

    def test_no_page_or_no_date_no_gap(self):
        a, p, m, r, ents = data()
        o = offer_with_page()
        o.pop("fetched_at")
        self.assertEqual(stale_own_page_gaps(o, {x["answer_id"]: x for x in a}, {x["answer_id"]: x for x in p}), [])
        o = offer_with_page(pages=[{"url": "https://naic.example/", "text": "No dates here."}])
        self.assertEqual(stale_own_page_gaps(o, {x["answer_id"]: x for x in a}, {x["answer_id"]: x for x in p}), [])


class Outreach(unittest.TestCase):
    def test_competitor_domains(self):
        _a, _p, m, _r, ents = data()
        alts = {"alternatives": [{"name": "Alt Club", "domain": "altclub.example", "status": "confirmed"},
                                 {"name": "Maybe", "domain": "maybe.example", "status": "proposed"}]}
        b = competitor_domains(offer_with_page(), ents, m, alts)
        for d in ("vienna-ai-society.example", "techhub.example", "tuwrc.example", "altclub.example"):
            self.assertIn(d, b)
        self.assertNotIn("meetup.com", b)  # a page on a platform is not the competitor's own site
        self.assertNotIn("maybe.example", b)
        self.assertNotIn("naic.example", b)

    def test_no_competitor_domain_in_any_recommendation(self):
        gaps, recs, _ = run()
        for rec in recs:
            for bad in ("vienna-ai-society.example", "techhub.example", "tuwrc.example"):
                self.assertNotIn(bad, rec["action"], rec["tactic_key"])
        disc = next(g for g in gaps if g["kind"] == "discovery")
        self.assertEqual(disc["discovery"]["engine"], "claude-cli")
        self.assertEqual([x["domain"] for x in disc["discovery"]["domains"]], ["events-listing.example"])
        self.assertIn("vienna-ai-society.example", [x["domain"] for x in disc["discovery"]["excluded"]])
        lc = next(r for r in recs if r["tactic_key"] == "listings_current")
        self.assertEqual(lc["engines"], ["claude-cli"])
        self.assertIn("events-listing.example (2 из 2)", lc["action"])


class Alias(unittest.TestCase):
    def test_long_name_absent_from_page(self):
        gaps, recs, _ = run()
        g = next(g for g in gaps if g["kind"] == "name")
        self.assertEqual(g["alias"]["long_name"], "Network for AI Collaboration")
        self.assertEqual(g["alias"]["third_party_pages"][0]["url"], "https://uni.example/clubs")
        rec = next(r for r in recs if r["tactic_key"] == "name_both")
        self.assertIn("«NAIC (Network for AI Collaboration)»", rec["action"])
        self.assertIn("uni.example/clubs", rec["action"])

    def test_long_name_on_page_no_gap(self):
        o = offer_with_page(pages=[{"url": "https://naic.example/", "text": PAGE + "Network for AI Collaboration"}])
        gaps, _r, _ = run(o)
        self.assertFalse([g for g in gaps if g["kind"] == "name"])


class InsteadVsIdentity(unittest.TestCase):
    def test_two_kinds(self):
        gaps, recs, (a, p, m, r, ents) = run()
        ci = next(g for g in gaps if g["kind"] == "competitor_instead")
        idg = next(g for g in gaps if g["kind"] == "identity")
        self.assertEqual(ci["competitor_instead"]["source"], "metrics.competitor_instead")
        self.assertIn("«Vienna AI Society» (1)", ci["finding"])
        self.assertNotIn("одной организацией", ci["finding"])
        self.assertIn("одной организацией в 2 из 2", idg["finding"])
        self.assertNotIn("называет только", idg["finding"])
        self.assertEqual(idg["identity"]["quote"]["answer_id"], "a-gemini-p01-r1")
        self.assertIn("auch unter der Marke NAIC", idg["identity"]["quote"]["text"])
        src = idg["identity"]["fusion_sources"]
        self.assertTrue(src[0]["linked_in_fused_line"])
        self.assertEqual(src[0]["state"], "not_checked")
        ci_recs = [x for x in recs if x["tactic_key"] == "competitor_instead_sources"]
        self.assertEqual(sorted(x["engines"][0] for x in ci_recs), ["claude-cli", "gemini"])

    def test_fusion_sources_fetched_at_most_6(self):
        a, p, m, r, ents = data()
        calls = []

        def fetch(u, timeout=15):
            calls.append(u)
            return {"status": 200, "final_url": u, "text": "<p>Vienna AI Society, also NAIC</p>"}
        g = identity_gaps(offer_with_page(), m, {x["answer_id"]: x for x in a}, {x["answer_id"]: x for x in p},
                          fetch=fetch, max_fetch=1)[0]
        self.assertEqual(len(calls), 1)
        self.assertEqual(g["identity"]["fusion_sources"][0]["state"], "both_names")
        self.assertIn("страницы, где оба имени стоят вместе", g["finding"])

    def test_d2_fusion_sources_used(self):
        a, p, m, r, ents = data()
        m["identity"]["fusion_sources"] = [{"url": "https://clubs.example/x", "answer_ids": ["a-gemini-p01-r1"], "state": "both_names"}]
        g = identity_gaps(offer_with_page(), m, {x["answer_id"]: x for x in a}, {x["answer_id"]: x for x in p})[0]
        self.assertEqual(g["identity"]["fusion_sources"][0]["source"], "metrics.identity.fusion_sources")

    def test_old_shape_fallback(self):
        a, p, m, r, ents = data()
        m.pop("competitor_instead")
        m["by_engine"]["gemini"]["lookalike_only_rate"] = {"value": 0.5, "n": 4, "num_ids": ["a-gemini-p02-r1", "a-gemini-p02-r2"]}
        gaps = find_gaps(offer_with_page(), a, p, ents, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        ci = next(g for g in gaps if g["kind"] == "competitor_instead")
        self.assertEqual(ci["competitor_instead"]["source"], "lookalike_only_rate (old shape)")


class Institutions(unittest.TestCase):
    def test_rule_and_kind(self):
        self.assertTrue(is_institution({"name": "WU"}))
        self.assertTrue(is_institution({"name": "TU Wien"}))
        self.assertTrue(is_institution({"name": "FH Technikum Wien"}))
        self.assertFalse(is_institution({"name": "TU Wien Robotics Club"}))
        self.assertFalse(is_institution({"name": "Vienna AI Society"}))
        self.assertFalse(is_institution({"name": "WU", "kind": "club"}))  # D2's kind wins
        self.assertTrue(is_institution({"name": "Some Body", "kind": "institution"}))

    def test_university_never_the_leader(self):
        gaps, _r, _ = run()
        for g in gaps:
            if g["kind"] in ("visibility", "reason", "criterion"):
                self.assertNotIn("лидер WU", g["finding"])
                self.assertNotIn("лидер TU Wien:", g["finding"])
                self.assertNotIn("WU", [c["name"] for c in g.get("competitor_values") or []])


class TriggersAndBlocks(unittest.TestCase):
    def test_own_listicle_demoted(self):
        _g, recs, _ = run()
        self.assertNotIn("own_listicle", [r["tactic_key"] for r in recs])
        note = next(n for n in recs.notes if n["key"] == "own_listicle")
        self.assertIn("риск для репутации", note["text"])

    def test_canonical_only_is_a_note_not_og(self):
        a, p, m, r, ents = data()
        r["checks"].append({"id": "meta_basics", "status": "warn", "evidence_url": "https://naic.example/",
                            "data": {"title": "NAIC", "description": "NAIC is a club", "lang": "en", "canonical": "",
                                     "og_title": "NAIC"}})
        self.assertEqual(meta_subtype(r["checks"][-1]), "canonical_only")
        gaps = find_gaps(offer_with_page(), a, p, ents, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        recs = recommend(gaps, r, m, evidence.load_evidence(), offer=offer_with_page(), max_items=20)
        keys = [x["tactic_key"] for x in recs] + [x["tactic_key"] for x in recs.dont_first]
        self.assertNotIn("og_dont", keys)
        self.assertNotIn("meta_fix", keys)
        n = next(x for x in recs.notes if x["key"] == "canonical")
        self.assertEqual(n["evidence"], [])
        self.assertEqual(n["priority"], "low")

    def test_og_only_fires_og_dont(self):
        a, p, m, r, ents = data()
        r["checks"].append({"id": "meta_basics", "status": "warn", "evidence_url": "https://naic.example/",
                            "data": {"title": "NAIC", "description": "", "lang": "en", "canonical": "https://naic.example/",
                                     "og_description": "NAIC: free AI club, 0 EUR"}})
        gaps = find_gaps(offer_with_page(), a, p, ents, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        recs = recommend(gaps, r, m, evidence.load_evidence(), offer=offer_with_page(), max_items=20)
        self.assertIn("og_dont", [x["tactic_key"] for x in recs.dont_first])

    def test_engines_filled_dont_first_valid(self):
        _g, recs, _ = run()
        self.assertEqual(validate(recs, evidence.load_evidence()), [])
        self.assertEqual(schemas.validate("recommendations", list(recs)), [])
        for x in recs:
            self.assertTrue(x["engines"], x["tactic_key"])
        df = recs.dont_first
        self.assertTrue(df)
        self.assertEqual([d["rank"] for d in df], list(range(1, len(df) + 1)))
        self.assertEqual(df[0]["tactic_key"], "llms_dont")
        for d in df:
            self.assertTrue(d["experiments"] and all(e["url"] for e in d["experiments"]))
        json.dumps(recs)  # still a plain JSON list


class ExperimentsD3b(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _mi(self, a, p, m):
        return {"answers": a, "parsed_list": p, "prompts": [dict(x) for x in PROMPTS], "metrics": m,
                "jobs": {"intents": [{"id": "i1", "name": "Find a club or community"}, {"id": "i2", "name": "Learn AI hands-on"}]}}

    def test_ids_feasibility_power_separability(self):
        gaps, recs, (a, p, m, r, ents) = run()
        seen = []

        def pp(p0, p1, icc, reps, alpha=0.05, power=0.8):
            seen.append((p0, p1))
            return {"prompts_per_side": 99, "answers_per_side": 198}
        path = Path(self.tmp.name) / "reg.json"
        path.write_text(json.dumps({"experiments": [{"id": "exp-naic-03", "metric": "mention_rate", "status": "measured",
                                                     "baseline_measurement_id": "old"}]}), encoding="utf-8")
        reg = Registry(path, mde=lambda c: 0.3, power_prompts=pp, today=dt.date(2026, 12, 13))
        exps = reg.propose(OFFER, gaps, recs, self._mi(a, p, m), "m-x", evidence=evidence.load_evidence(), defects={})
        self.assertEqual(schemas.validate("registry", {"experiments": exps}), [])
        ids = [e["id"] for e in exps]
        self.assertEqual(ids[:3], ["exp-naic-01", "exp-naic-02", "exp-naic-04"])  # lowest free numbers
        aa = next(e for e in exps if "A/A" in e["title"])
        self.assertTrue(aa["feasible_before"]["feasible"])
        self.assertTrue(aa["separable"])
        others = [e for e in exps if e is not aa]
        for e in others:
            self.assertFalse(e["feasible_before"]["feasible"], e["title"])
            self.assertIn("14–28 дней", e["feasible_before"]["sentence"])
            self.assertEqual(e["power"]["prompts_needed_per_side"], 99)
        self.assertTrue(any(not e["separable"] and e["confounded_with"] for e in others))
        ident = next(e for e in exps if e["metric"] == "identity_fusion_rate")
        self.assertEqual(ident["power"]["direction"], "decrease")
        self.assertLess(ident["power"]["p1"], ident["power"]["p0"])
        past = next(e for e in exps if e["metric"] == "past_or_na_rate")
        self.assertEqual(past["scope"]["engines"], ["claude-cli"])
        site = [e for e in exps if not e["has_control_prompts"] and e is not aa]
        for e in site:
            self.assertIn("контрольных промптов нет", e["control_note"])
            self.assertIn("доля упоминаний конкурентов", e["control_note"])

    def test_feasible_dates(self):
        f = feasible_before({"title": "x", "remeasure_after_days": 14}, dt.date(2026, 12, 1))
        self.assertTrue(f["feasible"])
        self.assertEqual(f["earliest_readout"], "2026-12-15")
        f = feasible_before({"title": "x", "remeasure_after_days": 7}, dt.date(2026, 12, 13))
        self.assertFalse(f["feasible"])  # at least 14 days for a site change
        exps = mark_separability([{"id": "a", "title": "x", "treated_prompt_ids": ["p1"]},
                                  {"id": "b", "title": "y", "treated_prompt_ids": ["p2"]}])
        self.assertTrue(exps[0]["separable"] and exps[1]["separable"])

    def test_agent_readiness_hypothesis_does_not_presume_a_block(self):
        d = json.loads((DRAFTS / "defects.json").read_text(encoding="utf-8"))
        h = next(x for x in d["defects"] if x["key"] == "agent_readiness_403_530")["hypothesis"]
        self.assertNotIn("которых сейчас отсекает файрвол", h)
        self.assertIn("никто не проверял", h)
        self.assertIn("Если блокировки нет", h)


class Drafts(unittest.TestCase):
    def test_short_wu_slice(self):
        d = json.loads((DRAFTS / "prompts_slice_short_wu.json").read_text(encoding="utf-8"))
        ps = d["prompts"]
        self.assertTrue(6 <= len(ps) <= 8)
        self.assertEqual(ps[0]["id"], "p37")
        self.assertEqual({p["language"] for p in ps}, {"en", "de"})
        for p in ps:
            self.assertEqual(p["slice"], "short_wu")
            self.assertEqual(p["family"], "non_branded")
            self.assertNotIn("saii", p["text"].lower())
            self.assertNotIn("solutions for ai", p["text"].lower())
        self.assertTrue(any("AI club at WU" == p["text"] for p in ps))

    def test_leading_flags(self):
        d = json.loads((DRAFTS / "prompts_flags.json").read_text(encoding="utf-8"))
        fl = {x["prompt_id"]: x for x in d["flags"]}
        self.assertEqual(set(fl), {"p04", "p34"})
        self.assertTrue(all(x["leading"] is True and x["reason"] for x in fl.values()))


@unittest.skipUnless((SAII_MID / "metrics.json").exists(), "stored SAII measurement not present")
class SaiiSmoke(unittest.TestCase):
    """Read-only: the stored SAII material, rules only, no fetch; nothing is written."""

    @classmethod
    def setUpClass(cls):
        rd = lambda n: json.loads((SAII_MID / n).read_text(encoding="utf-8"))
        answers = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((SAII_MID / "answers").glob("*.json"))]
        answers = [x for x in answers if x.get("ok")]
        parsed = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((SAII_MID / "parsed").glob("*.json"))]
        cls.offer = rd("offer.json")
        cls.gaps = find_gaps(cls.offer, answers, parsed, rd("entities.json"), rd("metrics.json"),
                             rd("readiness.json"), fetch=False, jobs=rd("jobs.json"), prompts=rd("prompts.json")["prompts"],
                             check_urls=False, mdir=SAII_MID)
        cls.recs = recommend(cls.gaps, rd("readiness.json"), rd("metrics.json"), evidence.load_evidence(), max_items=8,
                             offer=cls.offer)

    def test_stale_event_first(self):
        r = self.recs[0]
        self.assertEqual(r["tactic_key"], "event_update_own_page")
        self.assertIn("3 DEC", r["action"])
        self.assertIn("allai.events", r["action"])
        g = next(g for g in self.gaps if g.get("source_of_error") == "own_page")
        self.assertIn("Claude: в 11 из 13 ответов", g["finding"])

    def test_no_competitor_domain_and_engines(self):
        for r in self.recs:
            self.assertTrue(r["engines"])
            for bad in ("aisocietyvienna.tech", "viennadatasciencegroup.at", "tuwrc.at"):
                self.assertNotIn(bad, r["action"])
        keys = [r["tactic_key"] for r in self.recs]
        self.assertNotIn("own_listicle", keys)
        self.assertNotIn("og_dont", keys)
        self.assertIn("name_both", keys)
        self.assertIn("listings_current", keys)

    def test_identity_quote_and_instead(self):
        idg = next(g for g in self.gaps if g["kind"] == "identity")
        self.assertEqual(idg["identity"]["quote"]["answer_id"], "a-gemini-p13-r2")
        ci = next(g for g in self.gaps if g["kind"] == "competitor_instead")
        self.assertIn("AI Society Vienna", ci["finding"])
        vis = next(g for g in self.gaps if g["kind"] == "visibility")
        self.assertNotIn("лидер WU", vis["finding"])


if __name__ == "__main__":
    unittest.main()
