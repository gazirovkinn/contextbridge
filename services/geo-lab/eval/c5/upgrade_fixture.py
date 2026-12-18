"""C5: add the post-research keys (DECISIONS.md section B) to tests/fixtures/report_full_fixture.json.

Idempotent: starts from eval/agy_delivery/report_full_fixture.json-compatible base keys and recomputes
every added number from the fixture's own parsed answers (first place, identity, verdicts via
geolab.metrics.add_verdict, GeoHealth per engine via geolab.score.geohealth_by_engine).
Run from geo-lab/: python3 eval/c5/upgrade_fixture.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from geolab import metrics as M  # noqa: E402
from geolab import score as S  # noqa: E402
from geolab import stats as ST  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "report_full_fixture.json"
LOOK = "Kestrel Spaces Riga"


def rate(num, den, prompt_of):
    k, n = len(num), len(den)
    lo, hi = ST.wilson(k, n) if n else (None, None)
    return {"value": round(k / n, 4) if n else None, "n": n, "k": k,
            "ci95": [round(lo, 4), round(hi, 4)] if n else None, "ci_method": "wilson_answers_degenerate",
            "ci95_runs": [round(lo, 4), round(hi, 4)] if n else None, "num_ids": num, "den_ids": den,
            "note": "fixture: k/n over answers", "n_prompts": len({prompt_of[a] for a in den})}


def main():
    rep = json.loads(FIX.read_text(encoding="utf-8"))
    full = rep["full"]
    m = full["metrics"]
    ans = {a["answer_id"]: a for a in full["answers"]}
    prompt_of = {a: x["prompt_id"] for a, x in ans.items()}
    # identity labels on the parsed answers (fixture world: gemini confuses the offer with a look-alike)
    fused, look_only = {"a-gemini-p01-r1", "a-gemini-p04-r1"}, {"a-gemini-p02-r1"}
    for aid, a in ans.items():
        p = a["parsed"]
        p["identity"] = ("fused_with_lookalike" if aid in fused else "lookalike_only" if aid in look_only
                         else "clean" if p.get("offer_mentioned") else "none")
        p["lookalike_mentioned"] = aid in fused or aid in look_only
        if aid in fused:
            p["identity_evidence"] = f"{full['offer']['name']} (also known as {LOOK}) runs two sites"
    full["offer"]["lookalikes"] = [LOOK]
    first = {aid for aid, a in ans.items() if a["parsed"].get("offer_position") == 1}
    groups = {"overall": {"": m["overall"]}, "by_engine": m["by_engine"], "by_intent": m["by_intent"],
              "by_language": m["by_language"]}
    for g, slices in groups.items():
        for key, ms in slices.items():
            den = ms["mention_rate"]["den_ids"]
            ms["first_place_rate"] = rate([a for a in den if a in first], den, prompt_of)
            for name, metric in ms.items():
                if isinstance(metric, dict) and "den_ids" in metric:
                    metric.setdefault("n_prompts", len({prompt_of[a] for a in metric["den_ids"] if a in prompt_of}))
                    M.add_verdict(metric, name)
    m["verdict_rule"] = M.VERDICT_RULE
    m["headline"] = M._headline(m)
    m["engine_difference"] = [{"engine_a": "claude-cli", "engine_b": "gemini", "metric": "mention_rate", "diff": -0.3333,
                               "ci95": [-0.75, 0.0833], "ci_method": "paired_prompt_bootstrap", "n_prompts": 4,
                               "verdict": "underpowered", "verdict_reason": "мало общих промптов: 4 (нужно не меньше 6)",
                               "direction": "b - a"}]
    m["measurement_labels"] = M.measurement_labels(full["answers"])

    def ident(den):
        named = [a for a in den if ans[a]["parsed"].get("offer_mentioned")]
        fus = rate([a for a in named if a in fused], named, prompt_of)
        lo = rate([a for a in den if a in fused | look_only and not ans[a]["parsed"].get("offer_mentioned")
                   or a in look_only], den, prompt_of)
        for name, x in (("identity_fusion_rate", fus), ("lookalike_only_rate", lo)):
            M.add_verdict(x, name)
        return {"identity_fusion_rate": fus, "lookalike_only_rate": lo}
    m["identity"] = {"declared_lookalikes": [LOOK], "lookalike_entities": [{"entity_id": "e9", "name": LOOK}],
                     "counts": {}, "overall": ident(m["overall"]["mention_rate"]["den_ids"]),
                     "by_engine": {e: ident(ms["mention_rate"]["den_ids"]) for e, ms in m["by_engine"].items()},
                     "evidence": [{"answer_id": a, "engine": ans[a]["engine"], "identity": "fused_with_lookalike",
                                   "snippet": ans[a]["parsed"]["identity_evidence"]} for a in sorted(fused)],
                     "note": "fixture: двойник никогда не считается упоминанием предложения"}
    for a in m["overall"]["mention_rate"]["den_ids"]:
        k = ans[a]["parsed"]["identity"]
        m["identity"]["counts"][k] = m["identity"]["counts"].get(k, 0) + 1
    gi = m["identity"]["by_engine"]["gemini"]
    if not any(c.get("type") == "lookalike" for c in m["competitors"]):
        den = m["overall"]["mention_rate"]["den_ids"]
        m["competitors"].append({"entity_id": "e9", "name": LOOK, "type": "lookalike", "type_source": "offer",
                                 "url": None, "mention_rate": rate(sorted(fused | look_only), den, prompt_of),
                                 "top3_rate": rate([], den, prompt_of), "avg_position": None,
                                 "lookalike_of_offer": True, "declared_lookalike": True})
    gaps = [g for g in full["gaps"] if g.get("id") in ("g1", "g2", "g3")]
    gaps.append({"id": "g4", "kind": "identity", "criterion": "идентичность",
                 "what_compared": f"называют ли движки Kestrel Space отдельно от «{LOOK}»",
                 "finding": f"gemini называет Kestrel Space и «{LOOK}» одной организацией в "
                            f"{gi['identity_fusion_rate']['k']} из {gi['identity_fusion_rate']['n']} ответов",
                 "offer_value": "gemini: 2 из 2", "competitor_values": [], "evidence_urls": ["https://kestrelspace.example/pricing"],
                 "answer_ids": sorted(fused | look_only), "severity": "high", "data_points": ["fixture"],
                 "identity": {"by_engine": [], "cited_urls": [{"url": "https://kestrelspace.example/pricing", "answers": 1}]}})
    gaps.append({"id": "g5", "kind": "reason", "criterion": "цена", "what_compared": "доводы в пользу лидера",
                 "finding": "в пользу «NordicDesk» движки говорят о цене", "offer_value": "доводов нет",
                 "competitor_values": [{"name": "NordicDesk", "value": "доводов: 1"}],
                 "evidence_urls": ["https://tallinnguide.example/remote-work-tallinn"],
                 "answer_ids": ["a-claude-cli-p01-r1"], "severity": "medium", "data_points": ["fixture"],
                 "reasons": {"NordicDesk": [{"quote": "26 EUR/day near Rotermann", "answer_id": "a-claude-cli-p01-r1",
                                             "engine": "claude-cli"}]}, "leader": "NordicDesk"})
    gaps.append({"id": "g6", "kind": "source", "criterion": "битые и уводящие ссылки в ответах",
                 "what_compared": "открываются ли ссылки", "finding": "из 3 проверенных не открывается 1",
                 "offer_value": "1 из 3", "competitor_values": [], "evidence_urls": ["https://tallinnguide.example/remote-work-tallinn"],
                 "answer_ids": ["a-claude-cli-p01-r1"], "severity": "low", "data_points": ["fixture"],
                 "cited_url_check": {"summary": {"checked": 3, "ok": 2, "dead": 1, "redirected_away": 0, "not_checked": 0},
                                     "bad": [{"url": "https://tallinnguide.example/remote-work-tallinn", "state": "dead",
                                              "status": 404, "final_url": None, "count": 1, "near_offer": True,
                                              "reason_ru": "страница не найдена (404)"}]}})
    full["gaps"] = gaps
    for i, r in enumerate(full["recommendations"]):
        r["applies_to_engines"] = ["claude-cli", "gemini"] if i else ["gemini"]
        r["not_for_engines"] = [] if i else [{"engine": "claude-cli", "reason": "в источнике эффект наблюдался только у gemini"}]
        r["engine_scope_note"] = "fixture"
        r["expected_effect"] = {  # wording of geolab/recommend.py: no promised effect size (DECISIONS R4)
            "do": "Это условие, а не тактика. Размер эффекта неизвестен до повторного замера через 14 дней.",
            "test": "Направление для проверки: размер эффекта неизвестен до повторного замера с контрольными промптами.",
            "dont": "Измеримого эффекта не ждём: источник не нашёл эффекта в своих условиях.",
        }.get(r.get("kind"), "Размер эффекта неизвестен до повторного замера.")
        for ev in r.get("evidence") or []:
            ev.setdefault("evidence_level", "low")
            ev.setdefault("evidence_setting", "один сайт, без контроля (fixture)")
            ev.setdefault("source_type", "vendor_experiment")
    for e in full["experiments"]:
        e["treated_prompt_ids"] = ["p01", "p03"]
        e["control_prompt_ids"] = ["p02", "p04"]
        e["baseline_measurement_id"] = full["measurement_id"]
        e["power"] = {"runs_needed_per_side": 354, "runs_available": 12, "mde": 0.42, "effect": 0.1, "verdict": "underpowered",
                      "text": "underpowered: needs 354 runs per side, has 12"}
    full["prompts"][0]["axis"] = "paraphrase"
    full["prompts"][0]["wave"] = "pilot"
    full["geohealth"]["by_engine"] = S.geohealth_by_engine(m, full["readiness"], B=200, seed=0)
    full["sample_statement"] = full.get("sample_statement") or ["fixture: 4 non_branded промпта, 2 движка"]
    FIX.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("fixture upgraded:", FIX)


if __name__ == "__main__":
    main()
