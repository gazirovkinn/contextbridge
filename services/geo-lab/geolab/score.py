"""GeoHealth v0 (DESIGN section 6): 0-100 = 100 x weighted mean of the available parts.

visibility 0.35 (mention_rate), prominence 0.20 (top3_rate), comparison 0.10 (win_rate),
accuracy 0.15 (1 - error_rate), sentiment 0.05 ((s+1)/2), technical 0.15 (readiness.score).
A missing part is excluded and the weights are renormalised (said in the part's note).
The weights are a convention, not a validated index.

Interval: bootstrap. visibility and prominence are resampled jointly with a two-stage bootstrap over the
non_branded prompts in metrics["by_prompt"] (prompts, then answers in each cell); comparison, accuracy and
sentiment are drawn from normal approximations of their own 95% intervals; technical is fixed (no sampling).
"""
import random

from . import stats

PARTS = [
    ("visibility", "Видимость: доля ответов с упоминанием", 0.35, "overall.mention_rate"),
    ("prominence", "Заметность: доля ответов, где предложение в топ-3", 0.20, "overall.top3_rate"),
    ("comparison", "Сравнения: доля побед (ничья = 0.5)", 0.10, "comparison.win_rate"),
    ("accuracy", "Точность фактов: 1 - доля ошибочных или устаревших", 0.15, "accuracy.error_rate"),
    ("sentiment", "Тональность: (s + 1) / 2", 0.05, "overall.sentiment"),
    ("technical", "Техническая готовность сайта", 0.15, "readiness.score"),
]


def _get(d, path):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _part_value(pid, metrics, readiness):
    """(value in [0,1] or None, metric dict or None)."""
    if pid == "technical":
        s = (readiness or {}).get("score")
        return (float(s) if s is not None else None), None
    ref = dict((p[0], p[3]) for p in PARTS)[pid]
    m = _get(metrics or {}, ref)
    if not isinstance(m, dict) or m.get("value") is None:
        return None, m
    v = float(m["value"])
    if pid == "accuracy":
        v = 1.0 - v
    elif pid == "sentiment":
        v = (v + 1.0) / 2.0
    return max(0.0, min(1.0, v)), m


def _se(m, pid):
    ci = (m or {}).get("ci95") or [None, None]
    if ci[0] is None or ci[1] is None:
        return 0.0
    w = float(ci[1]) - float(ci[0])
    if pid == "sentiment":
        w /= 2.0
    return max(0.0, w / (2 * stats.Z975))


def _nb_cells(metrics):
    fam = (metrics or {}).get("prompt_families") or {}
    out = {}
    for pid, engines in ((metrics or {}).get("by_prompt") or {}).items():
        if fam and fam.get(pid, "non_branded") != "non_branded":
            continue
        for e, c in engines.items():
            if c.get("n"):
                out.setdefault(pid, []).append((int(c["n"]), int(c.get("mentions", 0)), int(c.get("top3", 0))))
    return out


def geohealth(metrics, readiness, B=2000, seed=0, by_engine=True):
    """GeoHealth v0. A part whose metric has verdict not_enough_data is excluded like a missing one (D2 13.12,
    EXPERT_GEO finding 5); geohealth["excluded_parts"] says which and why."""
    parts, avail, excluded = [], [], []
    for pid, label, w, ref in PARTS:
        v, m = _part_value(pid, metrics, readiness)
        parts.append({"id": pid, "label": label, "value": None if v is None else round(v, 4), "weight": 0.0,
                      "weight_nominal": w, "metric_ref": ref, "note": ""})
        if v is None:
            excluded.append({"id": pid, "reason": "no data (metric missing or value null)"})
            continue
        if isinstance(m, dict) and m.get("verdict") == "not_enough_data":
            excluded.append({"id": pid, "reason": "not_enough_data: %s" % (m.get("verdict_reason") or
                                                                          "%s answers" % m.get("n")),
                             "value_ignored": round(v, 4)})
            parts[-1]["note"] = "мало данных (not_enough_data): часть исключена, веса остальных перенормированы"
            continue
        avail.append((pid, w, v, m))
    tot = sum(w for _, w, _, _ in avail)
    renorm = bool(avail) and abs(tot - 1.0) > 1e-9
    wmap = {pid: w / tot for pid, w, _, _ in avail} if tot > 0 else {}
    for p in parts:
        if p["id"] in wmap:
            p["weight"] = round(wmap[p["id"]], 4)
            if renorm:
                p["note"] = "вес перенормирован (%.2f -> %.3f), потому что часть частей недоступна" % (
                    p["weight_nominal"], wmap[p["id"]])
        elif not p["note"]:
            p["note"] = "нет данных: часть исключена, веса остальных перенормированы"
    if not avail:
        out = {"score": None, "ci95": [None, None], "ci_method": "none", "parts": parts, "version": "v0",
               "weights_renormalised": False, "note": "нет ни одной доступной части", "excluded_parts": excluded,
               "role": "diagnosis_panel"}
        if by_engine:
            out["by_engine"] = geohealth_by_engine(metrics, readiness, B=B, seed=seed)
        return out
    score = 100.0 * sum(wmap[pid] * v for pid, _, v, _ in avail)

    rng = random.Random(seed)
    cells = _nb_cells(metrics)
    pids = sorted(cells)
    vals = {pid: v for pid, _, v, _ in avail}
    ms = {pid: m for pid, _, _, m in avail}
    use_cells = bool(pids) and ("visibility" in wmap or "prominence" in wmap)
    draws = []
    for _ in range(B):
        d = dict(vals)
        if use_cells:
            pick = [pids[rng.randrange(len(pids))] for _ in pids]
            ment, top, nc = 0.0, 0.0, 0
            for pid in pick:
                for n, k, t in cells[pid]:
                    mk = tk = 0
                    for _ in range(n):
                        u = rng.random()
                        if u < t / n:
                            mk += 1
                            tk += 1
                        elif u < k / n:
                            mk += 1
                    ment += mk / n
                    top += tk / n
                    nc += 1
            if "visibility" in d:
                d["visibility"] = ment / nc
            if "prominence" in d:
                d["prominence"] = top / nc
        else:
            for pid in ("visibility", "prominence"):
                if pid in d:
                    d[pid] = min(1.0, max(0.0, rng.gauss(vals[pid], _se(ms[pid], pid))))
        for pid in ("comparison", "accuracy", "sentiment"):
            if pid in d:
                d[pid] = min(1.0, max(0.0, rng.gauss(vals[pid], _se(ms[pid], pid))))
        draws.append(100.0 * sum(wmap[p] * d[p] for p in wmap))
    draws.sort()
    lo, hi = stats._quantile(draws, 0.025), stats._quantile(draws, 0.975)
    lo, hi = min(lo, score), max(hi, score)
    out = {"score": round(score, 1), "ci95": [round(lo, 1), round(hi, 1)],
           "ci_method": "bootstrap_prompts+parametric" if use_cells else "parametric",
           "parts": parts, "version": "v0", "weights_renormalised": renorm, "note": NOTE,
           "excluded_parts": excluded, "role": "diagnosis_panel"}
    if by_engine:
        out["by_engine"] = geohealth_by_engine(metrics, readiness, B=B, seed=seed)
    return out


NOTE = ("панель диагноза, не заголовок: заголовок отчёта это доля упоминаний и доля рекомендаций по движкам "
        "(вопрос владельца P7); части с вердиктом not_enough_data исключены (excluded_parts); "
        "индекс является соглашением, а не проверенной мерой, и показывается только вместе с разбивкой по движкам "
        "(by_engine): сводный балл по всем движкам без разбивки R4 относит к невалидным метрикам; средний ранг не "
        "входит ни в одну часть, first_place_rate пока не входит в веса; интервал: bootstrap по промптам для "
        "видимости и заметности, нормальное приближение для остальных частей; техническая часть без выборочной ошибки")


def geohealth_by_engine(metrics, readiness, B=2000, seed=0):
    """GeoHealth v0 per engine: the same parts from metrics["by_engine"][engine], the engine's comparison
    win rate and fact error rate (metrics["comparison"]["by_engine"], metrics["accuracy"]["by_engine"]) and
    its by_prompt cells; technical (readiness) is shared. {engine: geohealth dict without by_engine}."""
    metrics = metrics or {}
    out = {}
    for e, ms in sorted((metrics.get("by_engine") or {}).items()):
        sub = {"overall": ms,
               "comparison": {"win_rate": ((metrics.get("comparison") or {}).get("by_engine") or {}).get(e)},
               "accuracy": {"error_rate": ((metrics.get("accuracy") or {}).get("by_engine") or {}).get(e)},
               "by_prompt": {pid: {e: engs[e]} for pid, engs in (metrics.get("by_prompt") or {}).items() if e in engs},
               "prompt_families": metrics.get("prompt_families") or {}}
        out[e] = geohealth(sub, readiness, B=B, seed=seed, by_engine=False)
    return out
