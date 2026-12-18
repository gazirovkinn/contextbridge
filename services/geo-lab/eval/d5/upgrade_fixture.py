"""D5: add the improvement-round blocks (DESIGN 12.4-12.7) to tests/fixtures/report_full_fixture.json.

Idempotent: re-running replaces the D5 keys. Spans are computed from the fixture's raw texts, never typed by hand.
    python3 eval/d5/upgrade_fixture.py
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "..", "..", "tests", "fixtures", "report_full_fixture.json")


def metric(num, den, value=None, ci=(0.1, 0.6), verdict="wide"):
    v = value if value is not None else (len(num) / len(den) if den else None)
    return {"value": v, "k": len(num), "n": len(den), "ci95": list(ci), "ci_method": "wilson_t_prompts",
            "num_ids": list(num), "den_ids": list(den), "verdict": verdict,
            "verdict_reason": "интервал слишком широкий (порог max(0.05, p/2)); только ориентир" if verdict == "wide" else "ok"}


def main():
    fx = json.load(open(FX, encoding="utf-8"))
    full = fx["full"]
    ans = {a["answer_id"]: a for a in full["answers"]}
    nb = [a["answer_id"] for a in full["answers"] if a["prompt_id"] in ("p01", "p02", "p03", "p04")]
    eng = lambda e: [x for x in nb if ans[x]["engine"] == e]  # noqa: E731
    c, g = eng("claude-cli"), eng("gemini")

    def fact(aid, kind, phrase, role=None, disputed=False, place=None, urls=()):
        t = ans[aid]["raw_text"]
        i = t.find(phrase)
        f = {"fact_id": f"{aid}:offer:{kind}:0", "answer_id": aid, "engine": ans[aid]["engine"], "prompt_id": ans[aid]["prompt_id"],
             "kind": kind, "offer_id": "offer", "phrase": phrase, "span": [i, i + len(phrase)] if i >= 0 else None,
             "cited_urls": list(urls), "source": "model",
             "validation": {"status": "disputed" if disputed else "valid",
                            "checks": {"phrase_verbatim": i >= 0, "offer_confirmed": True, "urls_in_citations": True},
                            "reasons": ["фраза не найдена дословно в ответе"] if disputed else []}}
        if role:
            f["role"] = role
        if place is not None:
            f["place"] = place
        return f

    t1 = ans["a-claude-cli-p01-r1"]["raw_text"]
    p1 = t1[t1.index("Kestrel Space"):t1.index("\n", t1.index("Kestrel Space"))]
    t2 = ans["a-claude-cli-p04-r1"]["raw_text"]
    p2 = t2[t2.index("Kestrel Space"):t2.index("\n", t2.index("Kestrel Space"))]
    full["facts"] = [
        fact("a-claude-cli-p01-r1", "mention", p1, role="recommended", urls=["https://kestrelspace.example/pricing"]),
        fact("a-claude-cli-p01-r1", "place", "Kestrel Space", place=1),
        fact("a-claude-cli-p04-r1", "mention", p2, role="past_or_not_applicable"),
        fact("a-claude-cli-p03-r1", "mention", "Kestrel Space is closed on weekends", role="negative", disputed=True),
    ]
    full["review_queue"] = [{"fact_id": "a-claude-cli-p03-r1:offer:mention:0", "answer_id": "a-claude-cli-p03-r1",
                             "reasons": ["фраза не найдена дословно в ответе"], "status": "open",
                             "phrase": "Kestrel Space is closed on weekends"}]
    full["facts_summary"] = {"facts": 4, "valid": 3, "disputed": 1, "answers_labelled": 3}
    m = full["metrics"]
    rec = ["a-claude-cli-p01-r1"]
    m["roles"] = {"source": "facts.json", "overall": {"recommendation_rate": metric(rec, nb)},
                  "by_engine": {"claude-cli": {"recommendation_rate": metric(rec, c), "first_place_rate_judged": metric(rec, c)},
                                "gemini": {"recommendation_rate": metric([], g, value=0.0), "first_place_rate_judged": metric([], g, value=0.0)}}}
    cells = {}
    for e, ids in (("claude-cli", c), ("gemini", g)):
        cells[e] = {}
        for intent, pids in (("i1", ("p01", "p02")), ("i2", ("p03",)), ("i3", ("p04",))):
            den = [x for x in ids if ans[x]["prompt_id"] in pids]
            if not den:
                continue
            num = [x for x in den if ans[x]["parsed"].get("offer_mentioned")]
            cells[e][intent] = {"mention_rate": metric(num, den), "recommendation_rate": metric([x for x in num if x in rec], den)}
    m["engine_by_intent"] = {
        "cells": cells,
        "differences": [
            {"intent_id": "i1", "engines": ["claude-cli", "gemini"], "metric": "mention_rate", "diff": -0.25, "ci95": [-0.9, 0.4],
             "mde": 0.62, "verdict": "not_distinguishable"},
            {"intent_id": "i3", "engines": ["claude-cli", "gemini"], "metric": "mention_rate", "diff": -0.5, "ci95": [-0.9, -0.1],
             "mde": 0.4, "verdict": "distinguishable", "text": "различимо: gemini минус claude-cli -50 п.п. [-90; -10]"},
        ],
        "summary": ["mention_rate, все намерения: не различимо, наименьшая различимая разница 45 п.п."],
    }
    ci_num = [x for x in nb if not ans[x]["parsed"].get("offer_mentioned")]
    m["competitor_instead"] = {
        "overall": metric(ci_num, nb), "by_engine": {"claude-cli": metric([x for x in ci_num if x in c], c),
                                                     "gemini": metric([x for x in ci_num if x in g], g)},
        "by_competitor": [{"entity_id": "e2", "name": "NordicDesk", "type": "direct", "rate": metric(ci_num, nb)},
                          {"entity_id": "e9", "name": "Kestrel Spaces Riga", "type": "lookalike", "declared_lookalike": True,
                           "rate": metric(ci_num[:1], nb)}],
        "note": "ответ называет конкурента и не называет оффер"}
    m["institutions"] = [{"entity_id": "e20", "name": "Tallinn University", "kind": "institution",
                          "mention_rate": metric(nb[:2], nb)}]
    m["competitors"] = [x for x in m["competitors"] if x.get("kind") != "institution"] + [
        {"name": "Tallinn University", "type": "direct", "kind": "institution", "mention_rate": metric(nb[:2], nb)}]
    m["funnel"] = {"overall": {"planned": 18, "received": 16, "no_ai_block": 0, "collection_error": 2, "links_not_extracted": 0,
                               "not_finished": 0, "labelled": 3, "labelled_coverage": 0.3333, "disputed_facts": 1},
                   "by_engine": {"claude-cli": {"planned": 10, "received": 9, "collection_error": 1, "labelled": 3,
                                                "labelled_coverage": 0.5, "disputed_facts": 1},
                                 "gemini": {"planned": 8, "received": 7, "collection_error": 1, "labelled": 0,
                                            "labelled_coverage": 0.0, "disputed_facts": 0}},
                   "note": "планы и исходы фикстуры"}
    m["stability"] = {"source": "none", "n_cells": 6, "flip_rate": 0.3333, "first_place_agreement": 0.5, "proxy": "base_repeats",
                      "note": "у фикстуры нет набора на устойчивость: по базовым повторам"}
    m["reliability"] = {"flag": "unreliable", "by_metric": {
        "mention_rate": {"flag": "ok", "agreement": 1.0, "n": 30},
        "first_place_rate": {"flag": "unreliable", "agreement": 0.43, "n": 30},
        "avg_position": {"flag": "unreliable", "agreement": 0.46, "n": 13}}}
    m["identity"]["fusion_sources"] = [{"url": "https://kestrelspaces-riga.example/about", "domain": "kestrelspaces-riga.example",
                                        "count": 1, "answer_ids": ["a-gemini-p01-r1"]}]
    full["geohealth"]["excluded_parts"] = [{"id": "comparison", "label": "Сравнения", "reason": "not_enough_data: 2 ответа"}]
    full["rows"] = [
        {"row_id": "r-mention-claude-cli", "label": "Назван · claude-cli", "engine": "claude-cli", "collector": "claude-cli",
         "numerator_ids": [x for x in c if ans[x]["parsed"].get("offer_mentioned")], "denominator_ids": c, "value": 0.75,
         "ci95": [0.3, 0.95], "verdict": "wide", "calc": "среднее по ячейкам промпт × движок", "fact_ids": [full["facts"][0]["fact_id"]]},
        {"row_id": "r-rec-claude-cli", "label": "Рекомендован · claude-cli", "engine": "claude-cli", "collector": "claude-cli",
         "numerator_ids": rec, "denominator_ids": c, "value": 0.25, "ci95": [0.05, 0.7], "verdict": "wide",
         "calc": "role == recommended по таблице фактов"},
    ]
    full["alternatives"] = {"version": 1, "offer_id": "offer", "search": {"adapter": "manual"}, "alternatives": [
        {"offer_id": "alt-01", "name": "NordicDesk", "url": "https://nordicdesk.example/day-pass", "basis": "Day pass 26 EUR",
         "basis_url": "https://nordicdesk.example/day-pass", "status": "confirmed", "decided_by": "lead", "decision_note": "same market"},
        {"offer_id": "alt-02", "name": "Tallinn University", "url": "https://tlu.example/", "basis": "Library seats",
         "status": "rejected", "decided_by": "lead", "decision_note": "institution, not a coworking"}]}
    full["confirmation"] = {"confirmed_by": "test-runner", "confirmed_at": "2026-12-13T05:00:00", "mode": "auto:test",
                            "items": {"market": True, "offer": True, "page_phrases": True, "alternatives": True}}
    full["plan_version"] = {"plan_id": "plan-kestrel", "version": 2, "preset": "width_first", "engines": ["claude-cli", "gemini"],
                            "prompt_ids": ["p01", "p02", "p03", "p04"], "base_reps": 2,
                            "stability": {"prompt_ids": ["p01"], "extra_reps": 3},
                            "expected": {"calls_total": 22}, "content_hash": "ab12cd34ef56ab12cd34ef56ab12cd34ef56ab12cd34ef56ab12cd34ef56ab12"}
    full["approval"] = [{"content_hash": full["plan_version"]["content_hash"], "approved_by": "lead", "approved_at": "2026-12-13T05:05:00",
                         "mode": "lead-demo"}]
    recs = [r for r in full["recommendations"] if r.get("id") != "rec-d5-dont"]
    recs.append({"id": "rec-d5-dont", "kind": "dont", "dont_first": True, "priority": 9, "action": "Не тратить время на llms.txt",
                 "why": "эксперимент не нашёл эффекта", "expected_effect": "Измеримого эффекта не ждём",
                 "evidence": [{"source": "OtterlyAI GEO experiment #1", "url": "https://otterly.example/llms-txt", "result": "no effect",
                               "evidence_level": "low"}], "evidence_ids": ["otterly-exp-001"], "gap_ids": [], "effort": "low"})
    full["recommendations"] = recs
    gaps = [x for x in full["gaps"] if x.get("id") != "g-d5-own"]
    gaps.append({"id": "g-d5-own", "kind": "stale_fact", "criterion": "устаревшее событие на своей странице",
                 "finding": "На странице стоит прошедшее событие «1 DEC open day»", "offer_value": "1 DEC open day",
                 "source_of_error": "own_page", "own_page": {"url": "https://kestrelspace.example/", "phrase": "1 DEC · open day · Save my seat",
                                                             "date": "2026-12-01"},
                 "answer_ids": ["a-claude-cli-p04-r1"], "evidence_urls": ["https://kestrelspace.example/"], "severity": "high",
                 "data_points": ["событие 1 DEC прошло"]})
    full["gaps"] = gaps
    for i, e in enumerate(full["experiments"]):
        e["feasible_before"] = ({"deadline": "2026-12-18", "feasible": True, "earliest_readout": "2026-12-13",
                                 "sentence": "повтор A/A реален до хакатона"} if i == 0 else
                                {"deadline": "2026-12-18", "feasible": False, "earliest_readout": "2027-01-03"} if i == 1 else None)
    json.dump(fx, open(FX, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("fixture upgraded:", FX)


if __name__ == "__main__":
    main()
