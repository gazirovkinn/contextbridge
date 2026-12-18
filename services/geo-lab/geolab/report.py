"""report.json assembly (DESIGN.md section 5, "report.json"; integration/CONTRACT.md report object).

Top level: exactly the contract report object (job_id, offer, measured_at, engines, sample, scores,
competitors, top_gaps, caveats) plus schema_version and `full` (everything behind the numbers).
build_report reads the measurement folder only; it never calls a model.
"""
from __future__ import annotations

from . import budget, schemas

SCHEMA_VERSION = "geo-lab-report/0.1"
ENGINE_CAVEAT = ("Ответы получены от моделей через CLI/API с веб-поиском, а не из потребительских приложений "
                 "(ChatGPT, приложение Gemini, Google AI Overviews) с их персонализацией и геолокацией.")
ISOLATION_CAVEATS = {
    "claude-cli": ("Изоляция claude-cli неполная: инструменты (кроме веб-поиска), MCP, skills, CLAUDE.md и память "
                   "отключены, но в контексте модели остаются сведения о вошедшем аккаунте и блок окружения "
                   "(рабочая папка, платформа)."),
    "gemini": ("Ответы gemini получены через кодинг-агента Antigravity с его собственным системным промптом и "
               "правилами аккаунта; это не ответы приложения Gemini."),
}
MOCK_CAVEAT = "mock-движок: смоделированные ответы вымышленного мира, это не замер"
TYPE_UNKNOWN = "type not determined"
MIN_PROMPTS_PER_INTENT = 4
DEMO_CAVEAT = "demo data, not a measurement of this URL"
CONTRACT_REC_KEYS = ("id", "action", "why", "evidence", "effort", "expected_effect", "remeasure_after_days")
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
MAX_CLIENT_CAVEATS = 5
MAX_CLIENT_COMPETITORS = 10


def _value(metric):
    if isinstance(metric, dict):
        return metric.get("value")
    if isinstance(metric, (int, float)) and not isinstance(metric, bool):
        return metric
    return None


def _ci(metric):
    if isinstance(metric, dict) and isinstance(metric.get("ci95"), list) and len(metric["ci95"]) == 2:
        return list(metric["ci95"])
    return None


def contract_recommendation(rec: dict) -> dict:
    """Project an internal recommendation onto the contract Recommendation shape."""
    out = {k: rec.get(k) for k in CONTRACT_REC_KEYS}
    out["id"] = str(out["id"] or "")
    out["action"] = str(out["action"] or "")
    out["why"] = str(out["why"] or "")
    out["evidence"] = [{"source": str(e.get("source") or ""), "url": str(e.get("url") or ""),
                        "result": str(e.get("result") or "")} for e in (rec.get("evidence") or [])
                       if isinstance(e, dict)]
    out["effort"] = out["effort"] if out["effort"] in ("low", "medium", "high") else "medium"
    out["expected_effect"] = str(out["expected_effect"] or "")
    try:
        out["remeasure_after_days"] = int(out["remeasure_after_days"] or 14)
    except (TypeError, ValueError):
        out["remeasure_after_days"] = 14
    return out


def _market_label(offer: dict) -> str:
    if offer.get("market_label"):
        return offer["market_label"]
    m = offer.get("market") or {}
    return ", ".join(x for x in (m.get("city"), m.get("country"), m.get("segment")) if x)


def _measured_at(answers, offer, plan) -> str:
    """Last answer time of the measurement itself. FIX1: answers of an engine added later (`add-engine`, recorded
    in plan.added_engines) do not move the date of the measurement; the wave keeps its own date in the plan."""
    added = {w.get("engine") for w in ((plan or {}).get("added_engines") or []) if isinstance(w, dict)}
    base = [a for a in answers if a.get("engine") not in added] or answers
    ts = sorted(a.get("ts") for a in base if a.get("ts"))
    return ts[-1] if ts else (offer.get("fetched_at") or "")


def _cost(store, mid, answers) -> dict:
    s = budget.summarise(mid)
    if s["calls"] == 0:  # no logged live calls (mock): sum what the answers carry
        ins = [a.get("usage", {}).get("input_tokens") for a in answers]
        outs = [a.get("usage", {}).get("output_tokens") for a in answers]
        costs = [a.get("usage", {}).get("cost_usd") for a in answers]
        s = {"calls": len(answers), "seconds": round(sum(float(a.get("seconds") or 0) for a in answers), 3),
             "input_tokens": sum(x for x in ins if isinstance(x, int)) if any(isinstance(x, int) for x in ins) else None,
             "output_tokens": sum(x for x in outs if isinstance(x, int)) if any(isinstance(x, int) for x in outs) else None,
             "cost_usd": round(sum(x for x in costs if isinstance(x, (int, float))), 6)
             if any(isinstance(x, (int, float)) for x in costs) else None}
    s["source"] = "runs.jsonl" if budget.read_runs(mid) else "answers"
    return s


def _hw(ci):
    if isinstance(ci, list) and len(ci) == 2 and all(isinstance(x, (int, float)) for x in ci):
        return round((ci[1] - ci[0]) / 2, 3)
    return None


def _pct(x):
    return "н/д" if x is None else f"±{x * 100:.0f} п.п."


def _engine_cells(answers, parsed, nb_ids):
    by = {}
    pmap = {p["answer_id"]: p for p in parsed if p.get("answer_id")}
    for a in sorted(answers, key=lambda a: (a.get("prompt_id"), a.get("rep", 0))):
        p = pmap.get(a.get("answer_id"))
        if p is None or a.get("prompt_id") not in nb_ids:
            continue
        by.setdefault(a["engine"], {}).setdefault(a["prompt_id"], []).append(1 if p.get("offer_mentioned") else 0)
    return {e: [{"prompt_id": pid, "engine": e, "outcomes": o} for pid, o in sorted(c.items())] for e, c in by.items()}


def sample_statement(metrics, prompts, answers, parsed, jobs) -> list:
    """'What this sample supports', computed from the data (Russian lines)."""
    nb = [p for p in prompts if p.get("family", "non_branded") == "non_branded"]
    nb_ids = {p["id"] for p in nb}
    ok_nb = [a for a in answers if a.get("ok") and a.get("prompt_id") in nb_ids]
    engines = sorted({a.get("engine") for a in ok_nb if a.get("engine")})
    mr = ((metrics or {}).get("overall") or {}).get("mention_rate") or {}
    hw_p, hw_r = _hw(mr.get("ci95")), _hw(mr.get("ci95_runs"))
    lines = [f"Что поддерживает выборка: {len(nb)} небрендовых промптов, {len(ok_nb)} ответов"
             f" ({len(engines)} движк{'а' if 1 < len(engines) < 5 else 'ов' if len(engines) != 1 else ''}: {', '.join(engines) or '—'}).",
             f"Доля упоминаний известна с точностью {_pct(hw_p)} для вопросов такого рода вообще "
             f"(интервал по промптам) и {_pct(hw_r)} для повторения тех же промптов (интервал по повторам)."]
    if len(engines) >= 2:
        cells = _engine_cells(answers, parsed, nb_ids)
        diff_hw = None
        try:
            from .stats import diff_ci  # B2
            d = diff_ci(cells[engines[0]], cells[engines[1]])
            diff_hw = _hw(d.get("ci95"))
        except Exception:
            diff_hw = None
        if diff_hw is None:
            be = (metrics or {}).get("by_engine") or {}
            h = [_hw(((be.get(e) or {}).get("mention_rate") or {}).get("ci95")) for e in engines[:2]]
            if all(x is not None for x in h):
                diff_hw = round((h[0] ** 2 + h[1] ** 2) ** 0.5, 3)
        pooled = next((d for d in (((metrics or {}).get("engine_by_intent") or {}).get("differences") or [])
                       if isinstance(d, dict) and d.get("intent_id") == "all" and d.get("metric") == "mention_rate"),
                      None)
        if pooled:  # the verdict of metrics, never 'не различимо' by default (P2)
            txt = difference_texts(pooled)[0].replace("для этого интента", "по всем интентам вместе")
            lines.append(f"Движки {engines[0]} и {engines[1]} в целом: {txt}; по интентам профили движков могут "
                         f"расходиться, см. таблицу движок × интент.")
        elif diff_hw is not None and diff_hw < MDE_SHOWN_MAX / 2:
            lines.append(f"Движки {engines[0]} и {engines[1]} в целом: полуширина 95% интервала разности "
                         f"{_pct(diff_hw).lstrip('±')} по тем же промптам; по интентам профили движков могут "
                         f"расходиться, см. таблицу движок × интент.")
    names = {i["id"]: i.get("name", i["id"]) for i in (jobs or {}).get("intents", [])}
    per_intent = {}
    for p in nb:
        per_intent[p.get("intent_id")] = per_intent.get(p.get("intent_id"), 0) + 1
    small = [f"«{names.get(i, i)}» ({n})" for i, n in sorted(per_intent.items(), key=lambda x: str(x[0]))
             if n < MIN_PROMPTS_PER_INTENT]
    if small:
        lines.append("Не поддерживает: выводы по отдельным интентам, где меньше "
                     f"{MIN_PROMPTS_PER_INTENT} промптов: " + ", ".join(small) + "; по ним только описательные числа.")
    else:
        lines.append("Не поддерживает: выводы о потребительских приложениях и о других городах или языках, "
                     "чем в промптах.")
    return lines


OLD_RULE_LABEL_EN = ("against an indirect alternative ({kind}), comparator chosen by a rule that has since been fixed")
OLD_RULE_LABEL_RU = ("Сравнение сделано против косвенной альтернативы ({kind_ru}): {to}; компаратор выбран правилом "
                     "(самый частый «прямой» по правилам без модели), которое с тех пор исправлено.")
PROMPT_SET_KEYS = ("id", "family", "intent_id", "language", "axis", "wave", "text", "competitor")
HEADLINE_KEYS = ("mention_rate", "first_place_rate")
METRIC_KEEP = ("value", "ci95", "ci95_runs", "n", "k", "n_prompts", "ci_method", "verdict", "verdict_reason")


def _slim(metric):
    if not isinstance(metric, dict):
        return None
    return {k: metric.get(k) for k in METRIC_KEEP if k in metric}


def headline_block(metrics: dict) -> dict:
    """Additive report field: per-engine (and per-intent) mention and first-place rates with intervals and
    verdicts, the engine difference and the identity numbers; no cross-engine number without this split."""
    m = metrics or {}
    ident = m.get("identity") or {}
    by_engine = {}
    for e, ms in (m.get("by_engine") or {}).items():
        row = {k: _slim(ms.get(k)) for k in HEADLINE_KEYS + ("top3_rate",) if ms.get(k) is not None}
        for k, v in ((ident.get("by_engine") or {}).get(e) or {}).items():
            row[k] = _slim(v)
        by_engine[e] = row
    by_intent = {i: {k: _slim(ms.get(k)) for k in HEADLINE_KEYS if ms.get(k) is not None}
                 for i, ms in (m.get("by_intent") or {}).items()}
    verdicts = {f"{e}.{k}": (v or {}).get("verdict") for e, row in by_engine.items() for k, v in row.items()}
    return {"by_engine": by_engine, "by_intent": by_intent,
            "engine_difference": [{k: d.get(k) for k in ("engine_a", "engine_b", "metric", "diff", "ci95", "verdict",
                                                          "verdict_reason", "direction", "n_prompts")}
                                  for d in (m.get("engine_difference") or [])],
            "identity_overall": {k: _slim(v) for k, v in (ident.get("overall") or {}).items()} if ident else None,
            "verdicts": verdicts, "verdict_rule": m.get("verdict_rule")}


def frozen_prompt_set(prompts) -> list:
    return [{k: p.get(k) for k in PROMPT_SET_KEYS} | {"wave": p.get("wave", 1)} for p in prompts]


UNIVERSITY_WORDS = ("universit", "tu wien", "tu graz", "hochschule", "fachhochschule", "fh ", "wu wien", "college")


def _kind_from_name(name) -> str | None:
    n = f" {str(name or '').lower()} "
    return "a university" if any(w in n for w in UNIVERSITY_WORDS) else None


def comparison_label(plan: dict, entities: dict) -> dict | None:
    rt = (plan or {}).get("retarget") or {}
    if not rt.get("applied"):
        return None
    old = rt.get("rule_version", 1) < 2
    ent = next((e for e in (entities or {}).get("entities", []) or []
                if str(e.get("name", "")).lower() == str(rt.get("to", "")).lower()), {})
    kind = rt.get("comparator_kind") or ent.get("kind") or _kind_from_name(rt.get("to"))
    if old:
        kind = kind or "kind not typed"
        return {"to": rt.get("to"), "rule": rt.get("method"), "rule_fixed": True,
                "label": OLD_RULE_LABEL_EN.format(kind=kind),
                "label_ru": OLD_RULE_LABEL_RU.format(kind_ru="университет" if kind == "a university" else kind,
                                                     to=rt.get("to"))}
    return {"to": rt.get("to"), "rule": rt.get("method"), "rule_fixed": False,
            "label": f"against {rt.get('to')} ({kind or 'kind not typed'}), comparator rule: {rt.get('method')}",
            "label_ru": f"Сравнение против {rt.get('to')} ({kind or 'тип не определён'}); правило выбора: {rt.get('method')}."}


def _geohealth(metrics, readiness):
    try:
        from .score import geohealth  # B2
    except ImportError:
        return None
    try:
        return geohealth(metrics, readiness)
    except Exception as e:  # never lose a report over the score
        return {"score": None, "ci95": None, "parts": [], "version": "v0", "error": f"{type(e).__name__}: {e}"}


RESTORED_PUBLIC = ("записи этого шага восстановлены после сбоя 13.12; кто и из какого файла их восстановил, "
                   "хранится у оператора")


def _public_gate_record(rec):
    """FIX1 (EXPERT_GEO_R2 E): a gate record as the page may embed it. A `restored` provenance record (who restored
    it, from which operator file or log line) becomes {"restored": true, "note": <one public sentence>}; the files
    on disk keep the full record."""
    if not isinstance(rec, dict) or not isinstance(rec.get("restored"), dict):
        return rec
    out = dict(rec)
    out["restored"] = {"restored": True, "note": RESTORED_PUBLIC}
    return out


def build_report(store, mid, job_id: str | None = None, extra_caveats=None, write: bool = True) -> dict:
    offer = store.read_json(mid, "offer", {}) or {}
    jobs = store.read_json(mid, "jobs", {}) or {}
    prompts = (store.read_json(mid, "prompts", {}) or {}).get("prompts", [])
    plan = store.read_json(mid, "plan", {}) or {}
    metrics = store.read_json(mid, "metrics", {}) or {}
    readiness = store.read_json(mid, "readiness", None)
    gaps = store.read_json(mid, "gaps", []) or []
    recs = store.read_json(mid, "recommendations", []) or []
    experiments = store.read_json(mid, "experiments", []) or []
    entities = store.read_json(mid, "entities", {}) or {}
    answers = list(store.iter_answers(mid))
    parsed = {p["answer_id"]: p for p in store.iter_parsed(mid)}
    ok_answers = [a for a in answers if a.get("ok")]

    overall = metrics.get("overall") or {}
    engines = plan.get("engines") or sorted({a.get("engine") for a in answers if a.get("engine")})
    intents = jobs.get("intents") or []
    nb_ids = {p["id"] for p in prompts if p.get("family", "non_branded") == "non_branded"}

    caveats = []
    if (plan.get("role") or "primary") != "primary":
        caveats.append(f"Контрольный повтор (hold-out re-run) замера {plan.get('rerun_of')}: те же промпты и движки, "
                       f"другой день; служит только проверке интервала, не заголовку и не demo.")
    caveats.append(ENGINE_CAVEAT)
    for e in engines:
        if e in ISOLATION_CAVEATS:
            caveats.append(ISOLATION_CAVEATS[e])
    if any(str(e).startswith("mock") for e in engines):
        caveats.append(MOCK_CAVEAT)
    statement = sample_statement(metrics, prompts, answers, list(parsed.values()), jobs) if prompts else []
    caveats += statement
    queue = store.read_json(mid, "queue", None)
    funnel = ((metrics.get("verifiable") or {}).get("funnel")) if isinstance(metrics.get("verifiable"), dict) else None
    hb = headline_base(metrics, prompts, answers, plan, queue)
    if prompts:
        caveats.append(sample_sentence(hb))
    if plan.get("stop_reason"):
        caveats.append(f"Остановка выборки: {plan['stop_reason']}.")
    if plan.get("engines_stopped"):
        for e, why in plan["engines_stopped"].items():
            caveats.append(sanitize_client_text(f"Движок {e} остановлен во время замера: {why}."))
    failed_all = [a for a in answers if not a.get("ok")]
    slice_of = _slice_of_answer(prompts)
    failed = [a for a in failed_all if slice_of(a) == MAIN_SLICE]   # the main funnel counts these (R1, SEC)
    failed_slices = {}
    for a in failed_all:
        if slice_of(a) != MAIN_SLICE:
            failed_slices.setdefault(slice_of(a), []).append(a)
    main_requested = sum(1 for a in answers if slice_of(a) == MAIN_SLICE)
    fc = _failed_caveat(failed, requested=main_requested, funnel=funnel)  # neutral: raw categories stay in
    if fc:                                                                # operator_log.jsonl (SEC, P2)
        caveats.append(fc)
    for sl, fs in sorted(failed_slices.items()):
        caveats.append(f"Срез {sl}: " + _failed_caveat(fs, requested=sum(1 for a in answers if slice_of(a) == sl)))
    for w in plan.get("waves") or []:
        caveats.append(f"Волна {w.get('wave')}: {len(w.get('prompt_ids') or [])} промптов, движки "
                       f"{', '.join(w.get('engines') or [])}, повторов {w.get('reps')}"
                       f"{' (с адаптивным добором до ' + str(w.get('max_reps')) + ')' if w.get('adaptive') else ''}, "
                       f"вызовов {w.get('calls')}; зачем: {w.get('why') or '—'}.")
    rt = plan.get("retarget") or {}
    cmp_label = comparison_label(plan, entities)
    if rt.get("applied"):
        caveats.append(f"Сравнительные промпты перенацелены на {rt.get('to')} (упомянут в {rt.get('answers_mentioning')} "
                       f"из {rt.get('pilot_answers')} ответов пилота).")
    if cmp_label:
        caveats.append(cmp_label["label_ru"])
    if not metrics:
        caveats.append("метрики ещё не посчитаны: значения пустые")
    for c in extra_caveats or []:
        if c not in caveats:
            caveats.append(c)
    caveats = [sanitize_client_text(c) for c in caveats]

    ent_by_id = {e.get("id"): e for e in entities.get("entities") or []}
    ent_by_name = {str(e.get("name", "")).lower(): e for e in entities.get("entities") or []}
    comps = []
    for c in metrics.get("competitors") or []:
        e = ent_by_id.get(c.get("entity_id")) or ent_by_name.get(str(c.get("name", "")).lower()) or {}
        typed = e.get("type_source") in ("llm", "hint") and e.get("type") in ("direct", "indirect", "source", "other")
        comps.append({"name": str(c.get("name") or ""), "mention_rate": _value(c.get("mention_rate")),
                      "top3_rate": _value(c.get("top3_rate")), "type": e.get("type") if typed else TYPE_UNKNOWN,
                      "type_source": e.get("type_source") or "none"})
    comps.sort(key=lambda c: -(c["mention_rate"] or 0))

    top_gaps = []
    for g in sorted(gaps, key=lambda g: SEVERITY_ORDER.get(g.get("severity"), 3))[:5]:
        top_gaps.append({"criterion": str(g.get("criterion") or g.get("kind") or ""),
                         "finding": str(g.get("finding") or ""),
                         "evidence_urls": [u for u in (g.get("evidence_urls") or []) if isinstance(u, str)]})

    report = {
        "job_id": job_id or mid,
        "offer": {"url": offer.get("url", ""), "name": offer.get("name", ""), "market": _market_label(offer),
                  "language": (offer.get("languages") or ["en"])[0]},
        "measured_at": _measured_at(answers, offer, plan),
        "engines": list(engines),
        "sample": {"intents": len(intents), "prompts": len(prompts), "runs": len(ok_answers)},
        "scores": {
            "mention_rate": _value(overall.get("mention_rate")),
            "top3_rate": _value(overall.get("top3_rate")),
            "avg_position": _value(overall.get("avg_position")),
            "share_of_voice": _value(overall.get("share_of_voice")),
            "sentiment": _value(overall.get("sentiment")),
            "ci95": {"mention_rate": _ci(overall.get("mention_rate")), "top3_rate": _ci(overall.get("top3_rate"))},
        },
        "competitors": comps,
        "top_gaps": top_gaps,
        "caveats": caveats,
        "schema_version": SCHEMA_VERSION,
        "headline": headline_block(metrics),
        "labels": metrics.get("measurement_labels") or _labels_from_answers(ok_answers, offer),
        "comparison": ({**{k: _slim(v) for k, v in (metrics.get("comparison") or {}).items() if isinstance(v, dict)
                           and "value" in v}, **(cmp_label or {})} if (metrics.get("comparison") or cmp_label) else None),
        "full": {
            "measurement_id": mid,
            "offer": offer,
            "jobs": jobs.get("jobs") or [],
            "intents": intents,
            "prompts": prompts,
            "frozen_prompt_set": frozen_prompt_set(prompts),
            "waves": plan.get("waves") or [],
            "failed_answers": [failed_entry(a) for a in failed],
            "failed_answers_by_slice": {sl: [failed_entry(a) for a in fs] for sl, fs in sorted(failed_slices.items())},
            "comparison_label": cmp_label,
            "holdout": store.read_json(mid, "holdout", None),
            "role": plan.get("role") or "primary",
            "reconcile": store.read_json(mid, "reconcile", None),
            "plan": plan,
            "geohealth": _geohealth(metrics, readiness) if metrics else None,
            "metrics": metrics,
            "readiness": readiness,
            "entities": entities.get("entities") or [],
            "gaps": gaps,
            # FIX1: the page keeps each evidence item's level, source type and setting (the contract copy has only
            # source, url and result, and the page printed "не измерено" three times next to a stated level)
            "recommendations": [{**r, **contract_recommendation(r), "evidence": [e for e in r.get("evidence") or []
                                                                                if isinstance(e, dict)]} for r in recs],
            "experiments": experiments,
            "sample_statement": statement,
            "cost": _cost(store, mid, answers),
            "answers": [{**client_answer(a), "parsed": parsed.get(a.get("answer_id"))} for a in answers],
        },
    }
    try:
        d4b_extend(report, store, mid, metrics, prompts, offer, jobs, answers, plan, caveats, cmp_label,
                   extra_parts={"headline_base": hb, "funnel": funnel, "main_requested": main_requested,
                                "failed_main": failed})
    except Exception as e:  # never lose a report over the additions
        report["full"]["d4b_errors"] = [f"{type(e).__name__}"]
    report = _ordered(report)
    problems = schemas.validate("report", report)
    if problems:
        report["full"]["validation_problems"] = problems
    if write:
        store.write_json(mid, "report", report)
    return report


REPORT_ORDER = ("job_id", "offer", "measured_at", "engines", "data_source", "offer_matches_request", "data_note",
                "headline_v2", "scores", "competitors", "top_gaps", "sample", "headline", "comparison", "labels",
                "client_caveats", "caveats", "schema_version", "full")


def _ordered(report: dict) -> dict:
    """Results first (headline_v2, scores, competitors, gaps), then method (sample, labels), then caveats."""
    out = {k: report[k] for k in REPORT_ORDER if k in report}
    out.update({k: v for k, v in report.items() if k not in out})
    return out


def _labels_from_answers(answers, offer) -> dict:
    from .engines.base import answer_labels
    out = {}
    for a in answers:
        for k, v in answer_labels(a, offer).items():
            out.setdefault(k, {})
            out[k][str(v)] = out[k].get(str(v), 0) + 1
    return out


SUMMARY_KEYS = ("job_id", "offer", "measured_at", "engines", "sample", "scores", "competitors", "top_gaps", "caveats",
                "schema_version", "headline", "labels", "comparison")


def _client_headline(hv, lang):
    if not isinstance(hv, dict):
        return None
    tab = ((hv.get("engine_by_intent") or {}).get("table")) or []
    return {"sentences": list(hv.get("sentences_en") if lang == "en" else hv.get("sentences") or []),
            "by_engine": {e: {k: {x: v.get(x) for x in ("k", "n", "rate", "ci95", "verdict")}
                              for k, v in d.items() if isinstance(v, dict)} for e, d in (hv.get("by_engine") or {}).items()},
            "engine_by_intent": [{"engine": r.get("engine"), "intent": r.get("intent"),
                                  "mention": {x: (r.get("mention") or {}).get(x) for x in ("k", "n", "rate", "ci95")},
                                  "recommendation": ({x: r["recommendation"].get(x) for x in ("k", "n", "rate", "ci95")}
                                                     if r.get("recommendation") else None)} for r in tab],
            "differences": [{**{k: d.get(k) for k in ("intent", "engines", "metric", "diff", "ci95", "mde", "verdict")},
                             "text": d.get("text_en") if lang == "en" else d.get("text")}
                            for d in ((hv.get("engine_by_intent") or {}).get("differences") or [])]}


def summary(report: dict, language: str | None = None, max_competitors: int = MAX_CLIENT_COMPETITORS,
            max_caveats: int = MAX_CLIENT_CAVEATS) -> dict:
    """Client-level object (what geo_report returns for detail=summary): the contract keys, at most 10
    competitors, at most 5 client caveats in the report's language (en: English), no operator internals, plus
    the additive headline, labels, comparison and the v1.1 fields when present."""
    lang = (language or (report.get("offer") or {}).get("language") or "ru").split("-")[0].lower()
    out = {k: report.get(k) for k in SUMMARY_KEYS if k in report}
    out["competitors"] = [{k: c.get(k) for k in ("name", "mention_rate", "top3_rate", "type") if k in c}
                          for c in (report.get("competitors") or [])][:max_competitors]
    full = report.get("full") or {}
    if lang == "en" and full.get("client_caveats_en"):
        cav = list(full["client_caveats_en"])
    elif report.get("client_caveats"):
        cav = list(report["client_caveats"])
    else:
        cav = [sanitize_client_text(c) for c in (report.get("caveats") or [])]
    out["caveats"] = [sanitize_client_text(c) for c in cav][:max_caveats]
    if isinstance(out.get("headline"), dict):  # old block slimmed for the client (ids and reasons stay in full)
        h = out["headline"]
        out["headline"] = {"by_engine": {e: {k: {x: (v or {}).get(x) for x in ("value", "ci95", "verdict")}
                                             for k, v in (row or {}).items() if k in ("mention_rate", "first_place_rate")}
                                         for e, row in (h.get("by_engine") or {}).items()},
                           "verdicts": {k: v for k, v in (h.get("verdicts") or {}).items()
                                        if k.endswith((".mention_rate", ".first_place_rate"))}}
    if isinstance(out.get("comparison"), dict):
        out["comparison"] = {k: v for k, v in out["comparison"].items() if k in ("to", "label", "win_rate")}
    out["language"] = lang
    for k in ("data_source", "offer_matches_request", "data_note", "context_used", "claim_checks"):
        if k in report:
            out[k] = report[k]
    hv = _client_headline(report.get("headline_v2"), lang)
    if hv:
        out["headline_v2"] = hv
    # FIX1 (EXPERT_GEO_R2 B6): what a host model reads aloud comes first. `lead` = per engine "named in k of n" and
    # "recommended in k of n" with intervals, then the look-alike finding. Position numbers (top3_rate,
    # avg_position, first place) leave the lead: `scores` stays only because the geo_report contract requires it.
    if isinstance(out.get("headline"), dict):
        for row in (out["headline"].get("by_engine") or {}).values():
            row.pop("first_place_rate", None)
        out["headline"]["verdicts"] = {k: v for k, v in (out["headline"].get("verdicts") or {}).items()
                                       if not k.endswith(".first_place_rate")}
    lead = client_lead(report, lang)
    if lead:
        out["scores_note"] = (SCORES_NOTE_EN if lang == "en" else SCORES_NOTE_RU)
        out = {"lead": lead, **out}
    return out


SCORES_NOTE_EN = ("scores is the contract block kept for compatibility. top3_rate, avg_position and first place rest "
                  "on single-digit counts and are unstable: not for a headline; say the lead sentences instead.")
SCORES_NOTE_RU = ("scores оставлен ради контракта. top3_rate, avg_position и первое место стоят на однозначных "
                  "счётах и неустойчивы: не для заголовка; говорить фразы из lead.")


def client_lead(report: dict, lang: str = "ru") -> dict | None:
    """The opening a host model reads aloud: per engine named k of n and recommended k of n with 95% intervals,
    then the look-alike (identity fusion) sentence of headline_v2. None without headline_v2."""
    hv = report.get("headline_v2")
    if not isinstance(hv, dict) or not hv.get("by_engine"):
        return None
    name = (report.get("offer") or {}).get("name") or "offer"
    en = lang == "en"
    out = []
    for e in sorted(hv["by_engine"]):
        d = hv["by_engine"][e] or {}
        disp = ENGINE_DISPLAY.get(e, e)
        m = _kn(d.get("mention"), "en" if en else "ru", "answers" if en else "ответов")
        if m:
            out.append(f"{disp} names “{name}” in {m}." if en else f"{disp} называет «{name}» в {m}.")
        r = _kn(d.get("recommendation"), "en" if en else "ru", "answers" if en else "ответов")
        if r:
            out.append(f"{disp} recommends “{name}” in {r}." if en else f"{disp} рекомендует «{name}» в {r}.")
        elif m:
            out.append(f"{disp}: recommendation not labelled yet; only the mention count is measured." if en
                       else f"{disp}: роль (рекомендует или только называет) ещё не размечена; измерено только упоминание.")
    sents = hv.get("sentences_en" if en else "sentences") or []
    fusion = next((x for x in sents if x.startswith(("Identity fusion", "No fusion", "Слияние", "Слияния"))), None)
    if fusion:
        out.append(fusion)
    note = ("Say every number with its denominator. Named is not recommended. Non-branded questions only."
            if en else "Каждое число со знаменателем. Назван не значит рекомендован. Только вопросы без бренда.")
    return {"sentences": out, "how_to_say": note}


def recommendations_for_contract(report_or_recs, max_items: int | None = None) -> list:
    recs = report_or_recs
    if isinstance(report_or_recs, dict):
        recs = (report_or_recs.get("full") or {}).get("recommendations") or report_or_recs.get("recommendations") or []
    out = [contract_recommendation(r) for r in recs]
    return out[:max_items] if max_items else out


# ====================================================================== D4b (13.12): DESIGN 12.7
# headline_v2, full.rows (Fedor's report rows), funnel, facts, gates, sanitised client text.
# Everything here reads defensively: a missing file or metrics block means that part is absent.

ENGINE_DISPLAY = {"claude-cli": "Claude", "claude": "Claude", "gemini": "Gemini", "xai": "Grok", "grok": "Grok",
                  "openai": "ChatGPT (API)", "chatgpt-search": "ChatGPT Search", "google-aio": "Google AI Overviews"}
ENGINE_COLLECTOR = {"claude-cli": "claude-cli", "gemini": "agy", "xai": "xai-api", "grok": "xai-api",
                    "openai": "openai-api", "chatgpt-search": "apify:zen-studio",
                    "google-aio": "apify:kaleidoscopelabs"}
AUTO_APPROVAL_RU = "подтверждено автоматически (тест)"
AUTO_APPROVAL_EN = "approved automatically (test)"

# Raw engine/operator strings that must never reach client-facing text (EXPERT_PROTOCOL finding 6).
_INTERNAL_PATTERNS = [
    r"hit your [^.;]*limit", r"usage credits", r"usage limit", r"rate.?limit", r"resets \d", r"\brc=\d+",
    r"agy-doctor", r"AGY_SIGNAL", r"PERMISSION_DENIED", r"--yolo", r"permissions\.allow", r"permissioned tool",
    r"headless", r"e-mail вошедшего", r"logged-in account", r"account e-?mail", r"[\w.+-]+@[\w-]+\.[\w.]+",
    r"Traceback", r"\w+Error:", r"GEOLAB_[A-Z_]+", r"OPENAI_API_KEY|XAI_API_KEY|APIFY_TOKEN",
    r"~/\.(grok|claude)", r"/Users/", r"Europe/Vienna\)",
]
import re  # noqa: E402

_INTERNAL_RE = re.compile("|".join(_INTERNAL_PATTERNS), re.I)


def error_category(err) -> str:
    """Client-safe category of a raw engine error string (the raw string stays in full.failed_answers)."""
    s = str(err or "").lower()
    if any(w in s for w in ("limit", "usage credits", "quota", "429")):
        return "usage_limit"
    if any(w in s for w in ("permission", "denied", "agy-doctor", "--yolo")):
        return "tool_refused"
    if "timeout" in s or "timed out" in s:
        return "timeout"
    if "empty answer" in s:
        return "empty_answer"
    return "collection_error"


ERROR_CATEGORY_RU = {"usage_limit": "лимит использования движка", "tool_refused": "движок отказал в инструменте",
                     "timeout": "превышено время ожидания", "empty_answer": "пустой ответ",
                     "collection_error": "ошибка сбора"}
ERROR_CATEGORY_EN = {"usage_limit": "engine quota reached", "tool_refused": "engine refused a tool",
                     "timeout": "timeout", "empty_answer": "empty answer", "collection_error": "collection error"}


def is_client_safe(text) -> bool:
    return not _INTERNAL_RE.search(str(text or ""))


def sanitize_client_text(text) -> str:
    """Replace operator internals in a client-facing sentence. Sentences built around a raw error string are
    reduced to what is safe: the raw part is cut at the first internal marker and an ellipsis noted."""
    s = str(text or "")
    if is_client_safe(s):
        return s
    m = _INTERNAL_RE.search(s)
    head = s[:m.start()].rstrip(" :;,(«\"'·-—")
    if len(head) < 12:
        return "Служебная подробность движка скрыта (полный текст в full.failed_answers)."
    return head + " (служебная подробность скрыта)."


MAIN_SLICE = "main"   # same value as metrics.MAIN_SLICE (not imported: metrics belongs to another builder)


def _slice_of_answer(prompts):
    by_pid = {p.get("id"): (p.get("slice") or MAIN_SLICE) for p in prompts or [] if isinstance(p, dict)}
    return lambda a: by_pid.get(a.get("prompt_id"), MAIN_SLICE)


# P2 13.12: one neutral category and one neutral sentence for every failed answer in client files (report.json,
# report.html). The raw category (permission, tool refused, quota) stays in the answer files and operator_log.jsonl.
NEUTRAL_FAIL_CATEGORY = "not_received"
NEUTRAL_FAIL_RU = "ответ не получен (ошибка сбора)"
NEUTRAL_FAIL_EN = "answer not received (collection error)"
_ANSWER_FAIL_KEYS = ("error", "error_text", "error_category", "error_kind", "category", "error_raw")
_ENGINE_META_DROP = ("no_retry", "signal", "error", "stderr_tail", "reason")


def client_answer(a: dict) -> dict:
    """An answer record as it goes into report.json: a failed answer carries the neutral category and sentence
    only (no raw category in error, error_kind, engine_meta.no_retry...)."""
    if not isinstance(a, dict) or a.get("ok"):
        return a
    b = dict(a)
    for k in _ANSWER_FAIL_KEYS:
        if b.get(k) is not None:
            b[k] = NEUTRAL_FAIL_CATEGORY if k in ("error_category", "error_kind", "category") else NEUTRAL_FAIL_RU
    b["error_category"] = NEUTRAL_FAIL_CATEGORY
    if b.get("error") is not None or b.get("status") not in ("not_finished",):
        b["error"] = NEUTRAL_FAIL_RU
    if isinstance(b.get("engine_meta"), dict):
        b["engine_meta"] = {k: v for k, v in b["engine_meta"].items() if k not in _ENGINE_META_DROP}
    return b


def failed_entry(a: dict) -> dict:
    """Client-facing record of a failed attempt, built from an allow-list: ids, measurement labels (engine,
    surface, collector), the neutral category and the neutral sentence. The raw category and engine text live only
    in the answer files and operator_log.jsonl (P2: before, category was quota / tool_refused / ...)."""
    out = {"answer_id": a.get("answer_id"), "engine": a.get("engine"), "prompt_id": a.get("prompt_id"),
           "category": NEUTRAL_FAIL_CATEGORY, "error": NEUTRAL_FAIL_RU}
    for k in ("surface", "collector", "wave"):
        if a.get(k) is not None:
            out[k] = a.get(k)
    return out


def _failed_caveat(failed, lang="ru", requested: int | None = None, funnel: dict | None = None) -> str | None:
    """One neutral sentence about answers that were not received, with its denominator.
    With a plan funnel (metrics.verifiable.funnel): planned minus answered (answers lost in an incident included),
    'из N запланированных'. Without: the failed answer files against the requested ones ('из N запрошенных')."""
    if isinstance(funnel, dict) and (funnel.get("overall") or {}).get("planned"):
        o, by = funnel["overall"], funnel.get("by_engine") or {}
        parts = []
        for e, d in sorted(by.items()):
            miss = (d.get("planned") or 0) - (d.get("answered") or 0)
            if miss:
                parts.append(f"{ENGINE_DISPLAY.get(e, e)}: {miss}")
        n_miss = (o.get("planned") or 0) - (o.get("answered") or 0)
        if n_miss <= 0:
            return None
        if lang == "en":
            return (f"{n_miss} of {o['planned']} planned answers were not received ({', '.join(parts)}): "
                    f"{o.get('collection_error') or 0} collection errors, {o.get('not_finished') or 0} unfinished "
                    f"attempts, {o.get('lost_in_incident') or 0} lost in an incident and not asked again; they enter "
                    f"no denominator.")
        return (f"Не получено {n_miss} из {o['planned']} запланированных ответов ({', '.join(parts)}): "
                f"{o.get('collection_error') or 0} ошибок сбора, {o.get('not_finished') or 0} незавершённых попыток, "
                f"{o.get('lost_in_incident') or 0} потеряны при сбое и заново не запрашивались; они не входят ни в "
                f"один знаменатель.")
    if not failed:
        return None
    by_e = {}
    for a in failed:
        by_e[a.get("engine")] = by_e.get(a.get("engine"), 0) + 1
    per = ", ".join(f"{ENGINE_DISPLAY.get(e, e)}: {n}" for e, n in sorted(by_e.items(), key=lambda x: str(x[0])))
    if lang == "en":
        of = f" of {requested} requested" if requested else ""
        return (f"{len(failed)}{of} answers were not received ({per}): {NEUTRAL_FAIL_EN}; they enter no "
                f"denominator.")
    of = f" из {requested} запрошенных" if requested else ""
    return f"Не получено {len(failed)}{of} ответов ({per}): {NEUTRAL_FAIL_RU}; они не входят ни в один знаменатель."


def headline_base(metrics, prompts, answers, plan, queue) -> dict:
    """Denominator of the sample sentence: questions behind the headline (non-branded, main slice), answers in
    the headline denominators (metrics.by_engine.*.mention_rate.n) and the planned (queue, base set) or, without a
    queue, requested (answer files) attempts for those questions."""
    from .metrics import is_branded
    by_id = {p.get("id"): p for p in prompts or [] if isinstance(p, dict)}
    fam = {c.get("prompt_id"): c.get("family") for c in (plan or {}).get("cells") or [] if isinstance(c, dict)}

    def in_headline(pid):
        p = by_id.get(pid) or ({"family": fam[pid]} if pid in fam else None)
        return bool(p) and not is_branded(p) and not p.get("slice")
    q_ids = {pid for pid in list(by_id) + list(fam) if in_headline(pid)}
    answered = sum(int((((d or {}).get("mention_rate") or {}).get("n")) or 0)
                   for d in ((metrics or {}).get("by_engine") or {}).values())
    items = (queue or {}).get("items") if isinstance(queue, dict) else None
    if items:
        planned = sum(1 for it in items if it.get("set", "base") == "base" and it.get("prompt_id") in q_ids)
        kind = "planned"
    else:
        planned = sum(1 for a in answers or [] if a.get("prompt_id") in q_ids and a.get("set", "base") == "base")
        kind = "requested"
    return {"questions": len(q_ids), "answered": answered, "planned": planned, "planned_kind": kind}


def sample_sentence(hb: dict, lang: str = "ru") -> str:
    """'Заголовочные числа ... (16 вопросов; 53 ответа из 64 запланированных)': answered against planned."""
    if lang == "en":
        word = "planned" if hb["planned_kind"] == "planned" else "requested"
        return (f"Headline numbers use non-branded questions only ({hb['questions']} questions; {hb['answered']} "
                f"answers of {hb['planned']} {word}); 95% intervals account for the spread between questions.")
    word = "запланированных" if hb["planned_kind"] == "planned" else "запрошенных"
    return (f"Заголовочные числа считаются только по небрендовым вопросам ({hb['questions']} вопросов; "
            f"{hb['answered']} ответов из {hb['planned']} {word}); интервалы 95% учитывают разброс между вопросами.")


MDE_SHOWN_MAX = 1.0   # a smallest detectable difference of 100 pp or more is not shown as a number (P2)


def difference_texts(d: dict, n_a=None, n_b=None) -> tuple:
    """(ru, en, extra) for one engine difference of metrics.engine_by_intent.differences.
    - not_enough_data never reads as distinguishable; its interval is named and 'содержит 0' when it does;
    - distinguishable only when the verdict says so AND the interval excludes 0;
    - not_distinguishable with mde >= 100 pp: 'this sample cannot distinguish any difference', with the two
      denominators; the number stays in extra['mde_method_note'] for the method section."""
    engs = list(d.get("engines") or []) + ["a", "b"]
    ea, eb = engs[0], engs[1]
    A, B = ENGINE_DISPLAY.get(ea, ea), ENGINE_DISPLAY.get(eb, eb)
    n_a = d.get("n_a") if d.get("n_a") is not None else n_a
    n_b = d.get("n_b") if d.get("n_b") is not None else n_b
    diff, ci, mde, v = d.get("diff"), d.get("ci95"), d.get("mde"), d.get("verdict")
    has_ci = isinstance(ci, list) and len(ci) == 2 and all(isinstance(x, (int, float)) for x in ci)
    zero_in = has_ci and ci[0] <= 0 <= ci[1]
    sub = f"{B} минус {A}" if d.get("direction", "b - a") == "b - a" else f"{A} минус {B}"
    extra = {"mde_shown": False}
    if isinstance(mde, (int, float)):
        extra["mde_method_note"] = f"наименьшая различимая разница {abs(mde) * 100:.0f} п.п. (мощность 80%)"
    if v == "distinguishable" and has_ci and not zero_in and isinstance(diff, (int, float)):
        ru = f"различимо: {sub} {diff * 100:+.0f} п.п., 95% ДИ от {ci[0] * 100:+.0f} до {ci[1] * 100:+.0f} п.п."
        en = (f"distinguishable: difference {diff * 100:+.0f} pp ({d.get('direction') or 'b - a'}), 95% CI "
              f"{ci[0] * 100:+.0f} to {ci[1] * 100:+.0f} pp")
        return ru, en, extra
    if v == "not_enough_data" or (v == "distinguishable" and not (has_ci and not zero_in)):
        why = str(d.get("text") or "").strip().rstrip(".")
        why = "" if why.startswith("различимо") else why
        ru = "недостаточно данных" + (f" ({why})" if why else "")
        en = "not enough data"
        if isinstance(diff, (int, float)) and has_ci:
            ru += (f": разница {diff * 100:+.0f} п.п., 95% ДИ от {ci[0] * 100:+.0f} до {ci[1] * 100:+.0f} п.п."
                   + (" содержит 0" if zero_in else ""))
            en += (f": difference {diff * 100:+.0f} pp, 95% CI {ci[0] * 100:+.0f} to {ci[1] * 100:+.0f} pp"
                   + (" contains 0" if zero_in else ""))
        return ru, en, extra
    # not_distinguishable (or unknown verdict without a usable interval)
    if isinstance(mde, (int, float)) and abs(mde) >= MDE_SHOWN_MAX:
        dens = (f" ({A}: {n_a} ответов, {B}: {n_b} ответов)" if n_a is not None and n_b is not None else "")
        dens_en = (f" ({A}: {n_a} answers, {B}: {n_b} answers)" if n_a is not None and n_b is not None else "")
        return ("эта выборка не может различить никакую разницу между движками для этого интента" + dens,
                "this sample cannot distinguish any difference between the engines for this intent" + dens_en, extra)
    if isinstance(mde, (int, float)):
        extra["mde_shown"] = True
        return (f"не различимо, наименьшая различимая разница {abs(mde) * 100:.0f} п.п.",
                f"not distinguishable, smallest detectable difference {abs(mde) * 100:.0f} pp", extra)
    return "не различимо", "not distinguishable", extra


def _metric_view(m):
    if not isinstance(m, dict):
        return None
    k, n = m.get("k"), m.get("n")
    v = m.get("value")
    if v is None and isinstance(k, int) and isinstance(n, int) and n:
        v = k / n
    return {"k": k, "n": n, "rate": v, "ci95": _ci(m), "verdict": m.get("verdict"),
            "ci_method": m.get("ci_method")}


def _p(x):
    return "н/д" if x is None else f"{x * 100:.0f}%"


def _iv(ci):
    if isinstance(ci, list) and len(ci) == 2 and all(isinstance(x, (int, float)) for x in ci):
        return f"95% ДИ {ci[0] * 100:.0f}-{ci[1] * 100:.0f}%"
    return "интервал не посчитан"


def _iv_en(ci):
    if isinstance(ci, list) and len(ci) == 2 and all(isinstance(x, (int, float)) for x in ci):
        return f"95% CI {ci[0] * 100:.0f}-{ci[1] * 100:.0f}%"
    return "no interval"


def _kn(v, lang="ru", noun=""):
    """'13 из 65 ответов ... (20%, 95% ДИ 10-36%)': counts first, then the rate and its interval."""
    if not v or v.get("k") is None or not v.get("n"):
        return None
    n = f" {noun}" if noun else ""
    if lang == "en":
        return f"{v['k']} of {v['n']}{n} ({_p(v['rate'])}, {_iv_en(v['ci95'])})"
    return f"{v['k']} из {v['n']}{n} ({_p(v['rate'])}, {_iv(v['ci95'])})"


def _facts_doc(store, mid):
    return store.read_json(mid, "facts", None)


def _fact_counts_by_engine(facts_doc, den_by_engine):
    """Fallback when metrics.roles is absent: counts from facts.json per_answer over the mention denominator
    (no interval: the cluster interval is D2's job)."""
    pa = (facts_doc or {}).get("per_answer") or {}
    out = {}
    for e, den in den_by_engine.items():
        rec = [a for a in den if ((pa.get(a) or {}).get("offer") or {}).get("recommended")]
        first = [a for a in den if ((pa.get(a) or {}).get("offer") or {}).get("place") == 1
                 and ((pa.get(a) or {}).get("offer") or {}).get("mentioned")]
        n = len(den)
        out[e] = {"recommendation": {"k": len(rec), "n": n, "rate": len(rec) / n if n else None, "ci95": None,
                                     "verdict": None, "num_ids": rec, "den_ids": list(den),
                                     "source": "facts.json (counts, no interval)"},
                  "first_place_judged": {"k": len(first), "n": n, "rate": len(first) / n if n else None,
                                         "ci95": None, "verdict": None, "num_ids": first, "den_ids": list(den),
                                         "source": "facts.json (counts, no interval)"}}
    return out


def _engine_intent_fallback(metrics, prompts):
    """engine x intent mention counts from metrics.by_prompt when D2's engine_by_intent is absent (no
    interval)."""
    intent_of = {p.get("id"): p.get("intent_id") for p in prompts or []}
    fam = {p.get("id"): p.get("family", "non_branded") for p in prompts or []}
    cells = {}
    bp = (metrics or {}).get("by_prompt") or {}
    if not isinstance(bp, dict):
        return None
    for pid, per in bp.items():
        if fam.get(pid, "non_branded") != "non_branded" or not isinstance(per, dict):
            continue
        for e, c in per.items():
            if not isinstance(c, dict):
                continue
            cell = cells.setdefault(e, {}).setdefault(intent_of.get(pid) or "?", {"k": 0, "n": 0})
            cell["k"] += int(c.get("mentions") or 0)
            cell["n"] += int(c.get("n") or 0)
    return cells or None


def headline_v2(metrics, prompts, offer, jobs, facts_doc=None) -> dict:
    """Sentences built by code from counts (DESIGN 12.7). Per engine first, the pooled number after the
    breakdown; no GeoHealth here. Parts without input are absent, not guessed."""
    m = metrics or {}
    name = offer.get("name") or offer.get("url") or "оффер"
    roles = m.get("roles") if isinstance(m.get("roles"), dict) else None
    roles_src = (roles or {}).get("source")
    by_engine = {}
    den_by_engine = {}
    for e, ms in (m.get("by_engine") or {}).items():
        mv = _metric_view((ms or {}).get("mention_rate"))
        if not mv:
            continue
        by_engine[e] = {"mention": mv}
        den_by_engine[e] = list(((ms or {}).get("mention_rate") or {}).get("den_ids") or [])
        r = ((roles or {}).get("by_engine") or {}).get(e) if roles and roles_src != "none" else None
        if isinstance(r, dict):
            if r.get("recommendation_rate"):
                by_engine[e]["recommendation"] = _metric_view(r["recommendation_rate"])
            if r.get("first_place_rate_judged"):
                by_engine[e]["first_place_judged"] = _metric_view(r["first_place_rate_judged"])
    roles_from = "metrics.roles" if roles and roles_src != "none" else None
    if not roles_from and facts_doc and (facts_doc.get("per_answer")):
        fb = _fact_counts_by_engine(facts_doc, den_by_engine)
        for e, d in fb.items():
            by_engine[e].update(d)
        roles_from = "facts.json"
    sentences, sentences_en = [], []
    for e in sorted(by_engine):
        d = by_engine[e]
        en = ENGINE_DISPLAY.get(e, e)
        s = f"{en} называет «{name}» в {_kn(d['mention'], noun='ответов на вопросы без бренда')}"
        s_en = f"{en} names “{name}” in {_kn(d['mention'], 'en', 'answers to non-branded questions')}"
        if d.get("recommendation") and d["recommendation"].get("n"):
            s += f", рекомендует в {_kn(d['recommendation'])}"
            s_en += f", recommends it in {_kn(d['recommendation'], 'en')}"
        if d.get("first_place_judged") and d["first_place_judged"].get("n"):
            s += f"; первое место по разметке: {_kn(d['first_place_judged'])}"
            s_en += f"; first place by labelling: {_kn(d['first_place_judged'], 'en')}"
        sentences.append(s + ".")
        sentences_en.append(s_en + ".")
    if not roles_from and by_engine:
        sentences.append("Роли упоминаний (рекомендует или только называет) ещё не размечены: здесь только доля "
                         "упоминаний.")
        sentences_en.append("Mention roles (recommended or only listed) are not labelled yet: mention rates only.")
    # competitor named instead of the offer
    ci = m.get("competitor_instead") if isinstance(m.get("competitor_instead"), dict) else None
    comp_instead = None
    if ci:
        ov = _metric_view(ci.get("overall"))
        top = [c for c in (ci.get("by_competitor") or []) if isinstance(c, dict)][:3]
        gated = ci.get("basis_code") == "confirmed_alternatives"
        also = [c for c in (ci.get("also_named_unconfirmed") or []) if isinstance(c, dict)][:5]
        if ov and ov.get("n"):
            names = ", ".join(str(c.get("name")) for c in top if c.get("name"))
            if gated:  # P2: confirmed alternatives only, named; other names in a separate labelled list
                s = (f"Подтверждённая альтернатива названа вместо «{name}» в {_kn(ov, noun='ответов')}"
                     + (f": {names}" if names else ""))
                s_en = (f"A confirmed alternative is named instead of “{name}” in {_kn(ov, 'en', 'answers')}"
                        + (f": {names}" if names else ""))
            else:
                s = f"Конкурент назван вместо «{name}» в {_kn(ov, noun='ответов')}" + (f"; чаще всего: {names}" if names else "")
                s_en = (f"A competitor is named instead of “{name}” in {_kn(ov, 'en', 'answers')}"
                        + (f"; most often: {names}" if names else ""))
            sentences.append(s + ".")
            sentences_en.append(s_en + ".")
            if gated and also:
                lab = ci.get("also_named_label") or "также названы, не подтверждены как альтернативы"
                lab_en = ci.get("also_named_label_en") or "also named, not confirmed as alternatives"
                sentences.append(lab[0].upper() + lab[1:] + " (в ответах без «" + name + "»): "
                                 + ", ".join(f"{c['name']} ({c['k']} из {c['n']})" for c in also) + ".")
                sentences_en.append(lab_en[0].upper() + lab_en[1:] + f" (answers without “{name}”): "
                                    + ", ".join(f"{c['name']} ({c['k']} of {c['n']})" for c in also) + ".")
            comp_instead = {"overall": ov, "basis": ci.get("basis_code") or "confirmed_types",
                            "top": [{"name": c.get("name"), **(_metric_view(c.get("rate") or c.get("mention_rate")) or {})}
                                    for c in top],
                            "also_named_unconfirmed": [{k: c.get(k) for k in ("name", "type", "k", "n")}
                                                       for c in (ci.get("also_named_unconfirmed") or [])],
                            "also_named_label": ci.get("also_named_label")}
    # identity fusion (separate thing)
    ident = m.get("identity") if isinstance(m.get("identity"), dict) else {}
    fusion = {}
    for e, d in (ident.get("by_engine") or {}).items():
        v = _metric_view((d or {}).get("identity_fusion_rate"))
        if v and v.get("n"):
            fusion[e] = v
    look = ", ".join(ident.get("declared_lookalikes") or []) or "двойником"
    fused = {e: v for e, v in fusion.items() if v.get("k")}
    if fusion:
        if fused:
            parts = "; ".join(f"{ENGINE_DISPLAY.get(e, e)}: {_kn(v)}" for e, v in sorted(fused.items()))
            parts_en = "; ".join(f"{ENGINE_DISPLAY.get(e, e)}: {_kn(v, 'en')}" for e, v in sorted(fused.items()))
            sentences.append(f"Слияние с {look}: в ответах, где назван «{name}», его смешивают с {look} ({parts}).")
            sentences_en.append(f"Identity fusion with {look}: answers that name “{name}” mix it up with {look} ({parts_en}).")
        else:
            sentences.append(f"Слияния «{name}» с {look} в ответах с упоминанием не найдено.")
            sentences_en.append(f"No fusion of “{name}” with {look} in the answers that mention it.")
    # engine x intent
    ebi = m.get("engine_by_intent") if isinstance(m.get("engine_by_intent"), dict) else None
    intent_names = {i.get("id"): i.get("name") for i in (jobs or {}).get("intents") or []}
    table = []
    if ebi and isinstance(ebi.get("cells"), dict):
        for e, per in sorted(ebi["cells"].items()):
            for i, cell in sorted((per or {}).items(), key=lambda x: str(x[0])):
                row = {"engine": e, "intent_id": i, "intent": intent_names.get(i, i),
                       "mention": _metric_view((cell or {}).get("mention_rate")),
                       "recommendation": _metric_view((cell or {}).get("recommendation_rate"))}
                table.append(row)
        table_src = "metrics.engine_by_intent"
    else:
        fb = _engine_intent_fallback(m, prompts)
        for e, per in sorted((fb or {}).items()):
            for i, c in sorted(per.items(), key=lambda x: str(x[0])):
                table.append({"engine": e, "intent_id": i, "intent": intent_names.get(i, i),
                              "mention": {"k": c["k"], "n": c["n"], "rate": c["k"] / c["n"] if c["n"] else None,
                                          "ci95": None, "verdict": None, "ci_method": None},
                              "recommendation": None})
        table_src = "metrics.by_prompt (counts, no interval)" if table else None
    differences = []
    for d in ((ebi or {}).get("differences") or []):
        if not isinstance(d, dict):
            continue
        mde = d.get("mde")
        diff = d.get("diff")
        engs = d.get("engines") or []
        n_ab = []
        for e in engs[:2]:
            c = (((ebi or {}).get("cells") or {}).get(e) or {}).get(d.get("intent_id")) or {}
            n_ab.append(((c.get(d.get("metric") or "mention_rate") or {}).get("n")))
        txt, txt_en, extra = difference_texts(d, *(n_ab + [None, None])[:2])
        txt = txt.rstrip(".")
        differences.append({"intent_id": d.get("intent_id"), "intent": intent_names.get(d.get("intent_id"), d.get("intent_id")),
                            "engines": engs, "metric": d.get("metric"), "diff": diff, "ci95": d.get("ci95"),
                            "mde": mde, "verdict": d.get("verdict"), "text": txt, "text_en": txt_en,
                            "n_a": d.get("n_a", n_ab[0] if n_ab else None),
                            "n_b": d.get("n_b", n_ab[1] if len(n_ab) > 1 else None), **extra})
    if table:
        sentences.append("По интентам (движок × интент): " + "; ".join(
            f"{ENGINE_DISPLAY.get(r['engine'], r['engine'])} / {r['intent']}: {r['mention']['k']} из {r['mention']['n']}"
            for r in table if r.get("mention") and r["mention"].get("n")) + ".")
        sentences_en.append("By intent (engine × intent): " + "; ".join(
            f"{ENGINE_DISPLAY.get(r['engine'], r['engine'])} / {r['intent']}: {r['mention']['k']} of {r['mention']['n']}"
            for r in table if r.get("mention") and r["mention"].get("n")) + ".")
    metric_ru = {"mention_rate": "доля упоминаний", "recommendation_rate": "доля рекомендаций"}
    for d in differences:
        if d.get("text_en"):
            sentences_en.append(f"{'all intents' if d['intent'] in ('all', None) else d['intent']}, "
                                f"{(d.get('metric') or '').replace('_', ' ')}, "
                                f"{' vs '.join(ENGINE_DISPLAY.get(e, e) for e in d['engines'])}: {d['text_en']}.")
        intent = "все интенты" if d["intent"] in ("all", None) else d["intent"]
        sentences.append(f"{intent}, {metric_ru.get(d.get('metric'), d.get('metric') or '')}, "
                         f"{' против '.join(ENGINE_DISPLAY.get(e, e) for e in d['engines'])}: {d['text']}.")
    # pooled after the breakdown
    pooled = _metric_view(((m.get("overall") or {}).get("mention_rate")))
    if pooled and pooled.get("n"):
        sentences.append(f"Все движки вместе (после разбивки, общая доля скрывает разные профили движков): «{name}» "
                         f"назван в {_kn(pooled, noun='ответов')}.")
        sentences_en.append(f"All engines pooled: “{name}” is named in {_kn(pooled, 'en', 'answers')}.")
    if not by_engine:
        sentences = ["Метрики видимости ещё не посчитаны."]
        sentences_en = ["Visibility metrics are not computed yet."]
    return {"sentences": sentences, "sentences_en": sentences_en, "by_engine": by_engine,
            "engine_by_intent": {"table": table, "differences": differences, "source": table_src},
            "competitor_instead": comp_instead, "identity_fusion": fusion or None,
            "inputs": {"roles": roles_from, "engine_by_intent": table_src,
                       "competitor_instead": "metrics.competitor_instead" if ci else None,
                       "identity": "metrics.identity" if fusion else None}}


def render_headline_text(report: dict) -> str:
    """Console text of headline_v2 (results first). Never raises."""
    try:
        hv = (report or {}).get("headline_v2") or {}
        lines = []
        note = (report or {}).get("data_note")
        if note:
            lines.append(note)
        lines += list(hv.get("sentences") or [])
        tab = ((hv.get("engine_by_intent") or {}).get("table")) or []
        if tab:
            lines.append("")
            lines.append(f"{'движок':<14}{'интент':<44}{'упоминания':<14}{'рекомендации':<14}")
            for r in tab:
                mv, rv = r.get("mention") or {}, r.get("recommendation") or {}
                lines.append(f"{str(r.get('engine'))[:13]:<14}{str(r.get('intent'))[:43]:<44}"
                             f"{(str(mv.get('k')) + '/' + str(mv.get('n'))) if mv.get('n') else '—':<14}"
                             f"{(str(rv.get('k')) + '/' + str(rv.get('n'))) if rv and rv.get('n') else '—':<14}")
        appr = ((report or {}).get("full") or {}).get("approval") or {}
        if appr.get("label"):
            lines.append("")
            lines.append("План: " + appr["label"])
        return "\n".join(lines) if lines else "Заголовок ещё не построен."
    except Exception:  # console output must never break a run
        return "Заголовок не построен (ошибка формата отчёта)."


def _row(row_id, label, engine, collector, metric_like, calc, fact_ids):
    mv = metric_like or {}
    return {"row_id": row_id, "label": label, "engine": engine, "collector": collector,
            "numerator_ids": list(mv.get("num_ids") or []), "denominator_ids": list(mv.get("den_ids") or []),
            "value": mv.get("value", mv.get("rate")), "ci95": mv.get("ci95"), "verdict": mv.get("verdict"),
            "k": mv.get("k"), "n": mv.get("n"), "calc": calc, "fact_ids": fact_ids}


def _facts_for(facts_doc, answer_ids, kinds, role=None):
    ids = set(answer_ids or [])
    out = []
    for f in (facts_doc or {}).get("facts") or []:
        if f.get("answer_id") in ids and f.get("kind") in kinds and f.get("offer_id", "offer") == "offer":
            if role and f.get("kind") == "mention" and f.get("role") != role:
                continue
            out.append(f.get("fact_id"))
    return [x for x in out if x]


CALC_MENTION = ("k/n; k = ответы, где разбор нашёл оффер; n = базовые ответы на небрендовые вопросы со статусом "
                "answered или links_not_extracted ({engine}); collection_error и not_finished исключены; значение: "
                "среднее долей по ячейкам (промпт, движок); интервал {method} по кластерам промптов")
CALC_RECOMMEND = ("k/n; k = ответы с ролью recommended по таблице фактов (валидные факты); n = тот же знаменатель, что "
                  "у доли упоминаний ({engine}); спорные факты не считаются, пока их не решит человек")
CALC_FIRST = ("k/n; k = ответы, где оффер на первом месте по факту place из разметки; n = знаменатель доли "
              "упоминаний ({engine})")
CALC_INSTEAD = ("k/n; k = ответы, где назван подтверждённый конкурент или двойник и не назван оффер; n = базовые "
                "небрендовые ответы ({engine})")
CALC_FUSION = ("k/n; k = ответы, где оффер и двойник слиты в одну сущность; n = ответы, где назван оффер ({engine})")


def _collector_of(engine, answers_by_engine):
    for a in answers_by_engine.get(engine, []):
        if a.get("collector"):
            return a["collector"]
    return ENGINE_COLLECTOR.get(engine, engine)


def report_rows(metrics, headline, facts_doc, answers) -> list:
    """Fedor's 'строки отчёта': one row per headline number with ids behind it."""
    m = metrics or {}
    abe = {}
    for a in answers or []:
        abe.setdefault(a.get("engine"), []).append(a)
    rows = []
    roles = m.get("roles") if isinstance(m.get("roles"), dict) else {}
    for e, ms in sorted((m.get("by_engine") or {}).items()):
        col = _collector_of(e, abe)
        mr = (ms or {}).get("mention_rate")
        if isinstance(mr, dict):
            rows.append(_row(f"mention_rate.{e}", f"Доля упоминаний, {ENGINE_DISPLAY.get(e, e)}", e, col, mr,
                             CALC_MENTION.format(engine=e, method=mr.get("ci_method") or "—"),
                             _facts_for(facts_doc, mr.get("num_ids"), ("mention",))))
        hb = ((headline or {}).get("by_engine") or {}).get(e) or {}
        rr = ((roles.get("by_engine") or {}).get(e) or {}).get("recommendation_rate") if roles else None
        rec = rr if isinstance(rr, dict) else hb.get("recommendation")
        if isinstance(rec, dict) and rec.get("n"):
            rows.append(_row(f"recommendation_rate.{e}", f"Доля рекомендаций, {ENGINE_DISPLAY.get(e, e)}", e, col, rec,
                             CALC_RECOMMEND.format(engine=e) + ("" if rec.get("ci95") else "; интервал не посчитан"),
                             _facts_for(facts_doc, rec.get("num_ids"), ("mention", "recommendation"), role=None)))
        fr = ((roles.get("by_engine") or {}).get(e) or {}).get("first_place_rate_judged") if roles else None
        fp = fr if isinstance(fr, dict) else hb.get("first_place_judged")
        if isinstance(fp, dict) and fp.get("n"):
            rows.append(_row(f"first_place_judged.{e}", f"Первое место по разметке, {ENGINE_DISPLAY.get(e, e)}", e, col,
                             fp, CALC_FIRST.format(engine=e), _facts_for(facts_doc, fp.get("num_ids"), ("place",))))
        ci = ((m.get("competitor_instead") or {}).get("by_engine") or {}).get(e) if isinstance(m.get("competitor_instead"), dict) else None
        if isinstance(ci, dict):
            rows.append(_row(f"competitor_instead.{e}", f"Конкурент вместо оффера, {ENGINE_DISPLAY.get(e, e)}", e, col, ci,
                             CALC_INSTEAD.format(engine=e), []))
        fu = (((m.get("identity") or {}).get("by_engine") or {}).get(e) or {}).get("identity_fusion_rate") \
            if isinstance(m.get("identity"), dict) else None
        if isinstance(fu, dict) and fu.get("n"):
            rows.append(_row(f"identity_fusion.{e}", f"Слияние с двойником, {ENGINE_DISPLAY.get(e, e)}", e, col, fu,
                             CALC_FUSION.format(engine=e), _facts_for(facts_doc, fu.get("num_ids"), ("mention",))))
    ov = (m.get("overall") or {}).get("mention_rate")
    if isinstance(ov, dict):
        rows.append(_row("mention_rate.all", "Доля упоминаний, все движки вместе", "all",
                         ",".join(sorted({_collector_of(e, abe) for e in abe if e})), ov,
                         CALC_MENTION.format(engine="все движки", method=ov.get("ci_method") or "—")
                         + "; оба движка одного промпта в одном кластере", _facts_for(facts_doc, ov.get("num_ids"), ("mention",))))
    return rows


def answer_status(a: dict) -> str:
    st = a.get("status")
    if st in ("answered", "no_ai_block", "collection_error", "links_not_extracted", "not_finished"):
        return st
    return "answered" if a.get("ok") else "collection_error"


def funnel_block(metrics, answers, facts_doc, plan_version, review_queue) -> dict:
    """metrics.funnel when D2 wrote it ({overall, by_engine}); otherwise counted here from the answers in the same
    shape (source says which)."""
    f = (metrics or {}).get("funnel")
    if isinstance(f, dict) and f:
        return {**f, "source": f.get("source") or "metrics.funnel"}
    def count(ans):
        c = {"planned": None, "received": 0, "no_ai_block": 0, "collection_error": 0, "links_not_extracted": 0,
             "not_finished": 0}
        for a in ans:
            st = answer_status(a)
            if st in ("answered", "links_not_extracted"):
                c["received"] += 1
            if st != "answered":
                c[st] = c.get(st, 0) + 1
        return c
    total = count(answers)
    exp = ((plan_version or {}).get("expected") or {}) if isinstance(plan_version, dict) else {}
    total["planned"] = exp.get("calls_total") if isinstance(exp.get("calls_total"), int) else len(answers)
    labelled = list((facts_doc or {}).get("answers_labelled") or [])
    total["labelled"] = len(labelled) if facts_doc else None
    total["disputed_facts"] = (sum(1 for x in (facts_doc or {}).get("facts") or []
                                   if (x.get("validation") or {}).get("status") == "disputed") if facts_doc else None)
    total["open_review_items"] = sum(1 for q in review_queue or [] if isinstance(q, dict) and q.get("status", "open") == "open")
    by_engine = {}
    for e in sorted({a.get("engine") for a in answers if a.get("engine")}):
        by_engine[e] = count([a for a in answers if a.get("engine") == e])
        by_engine[e]["planned"] = None
    return {"overall": total, "by_engine": by_engine,  # same shape as D2's metrics.funnel
            "planned_note": "plan_version.expected.calls_total" if exp.get("calls_total") else
            "план до режима Фёдора: запланировано = число попыток в папке замера",
            "source": "report (counted from answers; metrics.funnel absent)"}


def approval_block(plan_version, approvals, confirmation) -> dict:
    pv = plan_version if isinstance(plan_version, dict) else None
    if not pv:
        return {"status": "no_plan_version", "label": "план этого замера не проходил шаг подтверждения "
                "(замер сделан до режима «проверяемый замер»)", "label_en": "this measurement predates the "
                "plan approval step"}
    h = pv.get("content_hash")
    rec = next((a for a in (approvals or []) if isinstance(a, dict) and a.get("content_hash") == h), None)
    if not rec:
        return {"status": "not_approved", "content_hash": h, "label": "версия плана не подтверждена",
                "label_en": "plan version not approved"}
    mode = str(rec.get("mode") or "")
    if mode.startswith("auto"):
        label, label_en = f"{AUTO_APPROVAL_RU}, режим {mode}", f"{AUTO_APPROVAL_EN}, mode {mode}"
    elif mode == "lead-demo":
        label = f"подтверждено лидом для демо-прогона ({rec.get('approved_by') or '—'}, {rec.get('approved_at') or '—'})"
        label_en = f"approved by the lead for the demo run ({rec.get('approved_by') or '—'})"
    else:
        label = f"подтверждено: {rec.get('approved_by') or '—'}, {rec.get('approved_at') or '—'}"
        label_en = f"approved by {rec.get('approved_by') or '—'}"
    conf = confirmation if isinstance(confirmation, dict) else None
    cmode = str((conf or {}).get("mode") or "")
    return {"status": "approved", "content_hash": h, "approved_by": rec.get("approved_by"),
            "approved_at": rec.get("approved_at"), "mode": mode, "label": label, "label_en": label_en,
            "confirmation": ({"confirmed_by": conf.get("confirmed_by"), "mode": cmode,
                              "label": AUTO_APPROVAL_RU if cmode.startswith("auto") else
                              f"офферы подтвердил: {conf.get('confirmed_by') or '—'}"} if conf else None)}


_MD_MARKS = "*`"   # the marks facts.normalise_ws ignores when it checks phrase_verbatim


def md_normal(text) -> str:
    """Markdown emphasis/code marks removed, whitespace collapsed (the comparison facts.py makes)."""
    s = "".join(c for c in str(text or "") if c not in _MD_MARKS)
    return re.sub(r"\s+", " ", s).strip()


def phrase_raw_fields(phrase, span, raw_text) -> dict:
    """P2: the exact slice of the raw answer at the stored span, and whether the phrase differs from it only by
    Markdown marks (the check is called phrase_verbatim but ignores '*' and '`'; see facts.normalise_ws)."""
    raw = raw_text or ""
    if not (isinstance(span, (list, tuple)) and len(span) == 2 and all(isinstance(x, int) for x in span)
            and 0 <= span[0] <= span[1] <= len(raw)):
        return {"phrase_raw": None, "phrase_differs_markdown_only": None, "phrase_differs": None}
    sl = raw[span[0]:span[1]]
    differs = sl != (phrase or "")
    return {"phrase_raw": sl, "phrase_differs": differs,
            "phrase_differs_markdown_only": bool(differs and md_normal(sl) == md_normal(phrase))}


def fact_rows(facts_doc, answers) -> list:
    """full.fact_rows: every fact with its stored phrase, span and the raw slice at that span (P2)."""
    raw = {a.get("answer_id"): a.get("raw_text") or "" for a in answers or []}
    out = []
    for f in (facts_doc or {}).get("facts") or []:
        if not isinstance(f, dict):
            continue
        row = {k: f.get(k) for k in ("fact_id", "answer_id", "engine", "prompt_id", "kind", "offer_id", "role",
                                     "place", "phrase", "span", "cited_urls", "source")}
        row["validation_status"] = (f.get("validation") or {}).get("status")
        row.update(phrase_raw_fields(f.get("phrase"), f.get("span"), raw.get(f.get("answer_id"))))
        out.append(row)
    return out


def facts_summary_block(facts_doc) -> dict | None:
    if not facts_doc:
        return None
    try:
        from .facts import summarise  # D1
        s = summarise(facts_doc)
        s.pop("by_engine", None) if False else None
        return s
    except Exception:
        facts = facts_doc.get("facts") or []
        return {"labelled": len(facts_doc.get("answers_labelled") or []), "facts": len(facts),
                "disputed_facts": sum(1 for f in facts if (f.get("validation") or {}).get("status") == "disputed")}


def client_caveats(report_parts: dict, lang: str = "ru") -> list:
    """At most 5 client-facing caveats, built from structured data (never from raw engine strings)."""
    p = report_parts
    out = []
    if p.get("role") and p["role"] != "primary":
        out.append("Контрольный повтор замера: служит проверке интервала, не заголовку." if lang != "en" else
                   "Hold-out re-run: used to check the interval, not for the headline.")
    if p.get("mock"):
        out.append(MOCK_CAVEAT if lang != "en" else "mock engine: simulated answers of a fictional world, not a measurement")
    out.append(ENGINE_CAVEAT if lang != "en" else
               "Answers come from models through CLI/API with web search, not from consumer apps (ChatGPT, the Gemini "
               "app, Google AI Overviews) with their personalisation and location.")
    if p.get("headline_base") and p["headline_base"].get("questions"):
        out.append(sample_sentence(p["headline_base"], lang))
    elif p.get("n_nb") is not None and p.get("n_nb_prompts"):
        out.append(f"Заголовочные числа считаются только по небрендовым вопросам ({p['n_nb_prompts']} вопросов, "
                   f"{p['n_nb']} ответов); интервалы 95% учитывают разброс между вопросами." if lang != "en" else
                   f"Headline numbers use non-branded questions only ({p['n_nb_prompts']} questions, {p['n_nb']} "
                   f"answers); 95% intervals account for the spread between questions.")
    fc = _failed_caveat(p.get("failed_main", p.get("failed")) or [], lang, requested=p.get("main_requested"),
                        funnel=p.get("funnel"))
    if fc:
        out.append(fc)
    if p.get("cmp_label"):
        out.append(p["cmp_label"].get("label_ru") if lang != "en" else p["cmp_label"].get("label"))
    if not p.get("roles"):
        out.append("Доля рекомендаций ещё не размечена: упоминание не значит рекомендацию." if lang != "en" else
                   "Recommendation roles are not labelled yet: a mention is not a recommendation.")
    return [sanitize_client_text(c) for c in out if c][:MAX_CLIENT_CAVEATS]


def d4b_extend(report: dict, store, mid, metrics, prompts, offer, jobs, answers, plan, caveats, cmp_label,
               extra_parts: dict | None = None) -> None:
    """Add the D4b keys to a built report in place. Each part guarded: a failure drops that part only."""
    full = report.setdefault("full", {})
    errors = []

    def guard(key, fn):
        try:
            return fn()
        except Exception as e:  # pragma: no cover - defensive
            errors.append(f"{key}: {type(e).__name__}")
            return None

    facts_doc = guard("facts", lambda: _facts_doc(store, mid))
    queue = guard("review_queue", lambda: store.read_json(mid, "review_queue", None))
    plan_version = guard("plan_version", lambda: store.read_json(mid, "plan_version", None))
    approvals = guard("approvals", lambda: store.read_json(mid, "approvals", None))
    confirmation = guard("confirmation", lambda: store.read_json(mid, "confirmation", None))
    alternatives = guard("alternatives", lambda: store.read_json(mid, "alternatives", None))
    hv = guard("headline_v2", lambda: headline_v2(metrics, prompts, offer, jobs, facts_doc))
    if hv:
        report["headline_v2"] = hv
    full["rows"] = guard("rows", lambda: report_rows(metrics, hv, facts_doc, answers)) or []
    full["funnel"] = guard("funnel", lambda: funnel_block(metrics, answers, facts_doc, plan_version, queue))
    full["facts_summary"] = guard("facts_summary", lambda: facts_summary_block(facts_doc))
    rows_f = guard("fact_rows", lambda: fact_rows(facts_doc, answers))
    if rows_f is not None:
        full["fact_rows"] = rows_f
        if isinstance(full.get("facts_summary"), dict):
            full["facts_summary"]["phrase_raw"] = {
                "facts": len(rows_f), "slice_differs": sum(1 for r in rows_f if r.get("phrase_differs")),
                "differs_markdown_only": sum(1 for r in rows_f if r.get("phrase_differs_markdown_only")),
                "note": ("phrase_verbatim ignores Markdown marks ('*', '`') and whitespace; phrase_raw is the exact "
                         "slice of the raw answer at the stored span")}
    raw_by = {a.get("answer_id"): a.get("raw_text") or "" for a in answers}
    cp = (((metrics or {}).get("verifiable") or {}).get("click_path")) if isinstance(metrics, dict) else None
    for c in cp or []:
        if isinstance(c, dict) and "phrase" in c and "span" in c:
            c.update(phrase_raw_fields(c.get("phrase"), c.get("span"), raw_by.get(c.get("answer_id"))))
    q = queue if isinstance(queue, list) else []
    by_fid = {r.get("fact_id"): r for r in rows_f or []}
    q = [dict(x, **{k: (by_fid.get(x.get("fact_id")) or {}).get(k)  # P2: span and raw slice on queue items
                     for k in ("span", "phrase_raw", "phrase_differs", "phrase_differs_markdown_only")})
         if isinstance(x, dict) else x for x in q]
    full["review_queue"] = {"open": sum(1 for x in q if isinstance(x, dict) and x.get("status", "open") == "open"),
                            "items": q, "label": "нужен человек"} if queue is not None else None
    full["alternatives"] = _public_gate_record(alternatives)
    full["confirmation"] = _public_gate_record(confirmation)
    full["plan_version"] = _public_gate_record(plan_version)
    full["approval"] = guard("approval", lambda: approval_block(plan_version, approvals, confirmation))
    nb_ids = {p.get("id") for p in prompts if p.get("family", "non_branded") == "non_branded"}
    parts = {"role": plan.get("role") or "primary",
             "mock": any(str(e).startswith("mock") for e in report.get("engines") or []),
             "n_nb": sum(1 for a in answers if a.get("ok") and a.get("prompt_id") in nb_ids) if prompts else None,
             "n_nb_prompts": len(nb_ids), "failed": [a for a in answers if not a.get("ok")], "cmp_label": cmp_label,
             "roles": bool(hv and (hv.get("inputs") or {}).get("roles"))}
    parts.update(extra_parts or {})
    if parts.get("headline_base"):
        full["headline_base"] = parts["headline_base"]
    report["client_caveats"] = client_caveats(parts, "ru")
    full["client_caveats_en"] = client_caveats(parts, "en")
    full["method_notes"] = [c for c in caveats if c not in report["client_caveats"]]
    if errors:
        full["d4b_errors"] = errors


# ---------------------------------------------------------------------- claim checks (contract v1.1 "Mirror")
CLAIM_RULE = ("Без модели. Слова утверждения (строчные, от 3 символов, без служебных слов; числа от 2 знаков) "
              "сравниваются с каждым предложением ответов, где разбор нашёл оффер (все семейства вопросов). "
              "seen: хотя бы в одном предложении есть не меньше 60% слов утверждения; contradicted: судья при разборе "
              "сохранил утверждение со статусом contradicts или stale, в котором не меньше 50% слов утверждения, и "
              "таких ответов не меньше, чем seen; not_measured: в утверждении меньше 2 значимых слов или в замере нет "
              "ответов с оффером; иначе not_seen. mentions = ответы seen, runs = ответы с оффером.")
_STOP = set("""the and for with from that this are was were has have had its into about over under than then they them
their there what which who whom will would can could should our your you not but all any per via der die das und mit
für von den dem des ein eine einer ist sind auf bei aus zum zur wie auch oder nicht это как что для при или его она они
""".split())
_TOKEN_RE = re.compile(r"\w+", re.U)
_SENT_RE = re.compile(r"(?<=[.!?\n])\s+")


def _claim_tokens(text) -> set:
    out = set()
    for t in _TOKEN_RE.findall(str(text or "").casefold()):
        if t.isdigit():
            if len(t) >= 2:
                out.add(t)
        elif len(t) >= 3 and t not in _STOP:
            out.add(t)
    return out


def claim_checks(store, mid, claims, answers=None, parsed=None) -> list:
    """claim_checks for contract v1.1 from the saved measurement, no model calls. Claim texts are data: they are
    only tokenised and compared, never sent anywhere."""
    if answers is None:
        answers = list(store.iter_answers(mid)) if mid else []
    if parsed is None:
        parsed = {p.get("answer_id"): p for p in store.iter_parsed(mid)} if mid else {}
    with_offer = [a for a in answers if a.get("ok") and (parsed.get(a.get("answer_id")) or {}).get("offer_mentioned")]
    out = []
    for c in claims or []:
        if not isinstance(c, dict):
            continue
        toks = _claim_tokens(c.get("text"))
        base = {"item_id": c.get("item_id"), "verdict": "not_measured", "mentions": 0, "runs": len(with_offer),
                "evidence_urls": [], "contradictions": 0, "answer_ids": []}
        if len(toks) < 2 or not with_offer:
            base["reason"] = "claim has fewer than 2 content words" if len(toks) < 2 else "no answers mention the offer"
            out.append(base)
            continue
        seen, contra, urls = [], [], []
        for a in with_offer:
            sents = _SENT_RE.split(str(a.get("raw_text") or ""))
            if any(len(toks & _claim_tokens(s)) / len(toks) >= 0.6 for s in sents):
                seen.append(a["answer_id"])
                for ci in a.get("citations") or []:
                    u = ci.get("url") if isinstance(ci, dict) else ci
                    if isinstance(u, str) and u.startswith(("http://", "https://")) and u not in urls:
                        urls.append(u)
            for f in (parsed.get(a.get("answer_id")) or {}).get("offer_facts") or []:
                if (isinstance(f, dict) and f.get("status") in ("contradicts", "stale")
                        and len(toks & _claim_tokens(f.get("text"))) / len(toks) >= 0.5):
                    contra.append(a["answer_id"])
                    break
        verdict = "contradicted" if contra and len(contra) >= len(seen) else ("seen" if seen else "not_seen")
        base.update(verdict=verdict, mentions=len(seen), evidence_urls=urls[:5], contradictions=len(contra),
                    answer_ids=(seen + [x for x in contra if x not in seen])[:10])
        out.append(base)
    return out
