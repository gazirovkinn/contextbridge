"""Metrics with intervals and traceable answer ids (DESIGN sections 5 and 6, metrics.json).

compute_metrics(answers, parsed_list, prompts, jobs, offer, entities) -> metrics
compare(metrics_inputs_a, metrics_inputs_b, metric="mention_rate", scope=None) -> dict (experiments)

Headline scope: non_branded prompts. Every estimate is a macro average over (prompt, engine) cells;
when intents carry demand weights (weight_source "keywords") cells are weighted by intent weight split
over the intent's prompts and engines. Every Metric lists den_ids (answers in the denominator) and
num_ids (answers in the numerator).
"""
import json
import re
from pathlib import Path

from . import entities as ENT
from . import stats

BINARY = ("mention_rate", "top3_rate", "citation_rate", "first_place_rate")
METRIC_KEYS = ("mention_rate", "top3_rate", "first_place_rate", "avg_position", "share_of_voice", "sentiment",
               "citation_rate")

# Verdict on every slice metric (round 2, R4 sections 3 and 5; relative since 13.12, DESIGN 12.6).
# One place for the thresholds.
VERDICT_RULE = {
    "min_prompts": 4, "min_answers": 8, "max_halfwidth": 0.20,
    "relative": 0.5, "min_halfwidth": 0.05,
    "max_halfwidth_by_metric": {"avg_position": 1.0, "sentiment": 0.40},
    "text": "not_enough_data if fewer than 4 prompts or fewer than 8 answers in the slice (no conclusions); "
            "for rates: ok if the 95% half-width (ci95) is at most max(0.05, p/2), capped at 0.20, else wide "
            "(19.8% +/- 13 pp is wide); avg_position: 1.0 rank, sentiment: 0.40 on [-1, 1] (absolute)",
}
STATUSES = ("answered", "no_ai_block", "collection_error", "links_not_extracted", "not_finished")
USABLE = ("answered", "links_not_extracted")
BRANDED_TYPES = ("comparison", "single_choice")
QUESTION_TYPES = ("open_search", "ranking", "comparison", "condition", "single_choice", "purchase")
MAIN_SLICE = "main"
ROLE_METRICS = (("recommendation_rate", "recommended"), ("listed_rate", "listed"),
                ("past_or_na_rate", "past_or_not_applicable"), ("negative_rate", "negative"))
WILSON_T_NOTE = ("нижняя граница этого интервала (Wilson с t и эффективным n) обычно выше, чем у простого "
                 "t-интервала и кластерного бутстрэпа (SAII, claude-cli: 9,8 против 6,3 и 7,8 п.п.): интервал "
                 "Уилсона несимметричен у малых долей и не опускается к нулю; это свойство метода, не ошибка")
ENGINE_DIFF_MIN_PROMPTS = 6
AVG_POSITION_NOTE = ("описательная величина, не заголовочная: средний ранг по прогонам не валиден, потому что списки "
                     "почти не повторяются между прогонами (первое место совпадает в 66-72% повторов, R4 §5); "
                     "смотрите mention_rate и first_place_rate; среднее по ответам, где предложение названо (1 = первое)")
LABEL_KEYS = ("surface", "model", "web_search", "locale")
SOV_TYPES = ("offer", "direct", "indirect", "lookalike")  # a declared look-alike counts as another brand (marked)
IDENTITY_KEYS = ("identity_fusion_rate", "lookalike_only_rate")


def _r(x, nd=4):
    return None if x is None else round(float(x), nd)


def empty_metric(note=""):
    return {"value": None, "n": 0, "k": 0, "ci95": [None, None], "ci_method": "none", "ci95_runs": [None, None],
            "num_ids": [], "den_ids": [], "note": note, "n_prompts": 0}


def _prompt_list(prompts):
    if isinstance(prompts, dict):
        prompts = prompts.get("prompts", [])
    return list(prompts or [])


def answer_status(a):
    """DESIGN 12.4: status of an answer; old answers without one: ok -> answered, not ok -> collection_error."""
    st = (a or {}).get("status")
    if st in STATUSES:
        return st
    return "answered" if (a or {}).get("ok", True) else "collection_error"


def answer_set(a):
    """DESIGN 12.4: "base" | "stability"; old answers: base."""
    st = (a or {}).get("set")
    return st if st in ("base", "stability") else "base"


def question_type(prompt):
    """DESIGN 12.3: the prompt's question_type; old prompts: non_branded -> open_search, else the family."""
    qt = (prompt or {}).get("question_type")
    if qt:
        return qt
    fam = (prompt or {}).get("family", "non_branded")
    return "open_search" if fam == "non_branded" else fam


def is_branded(prompt):
    p = prompt or {}
    return bool(p.get("branded")) or question_type(p) in BRANDED_TYPES or p.get("family", "non_branded") != "non_branded"


def cluster_of(prompt):
    """DESIGN 12.6: a paraphrase is clustered with its source prompt."""
    p = prompt or {}
    return p.get("paraphrase_of") or p.get("id")


def _rows(answers, parsed_list, prompts):
    """Join answers, parsed records and prompts into rows; answers whose status is not usable (answered or
    links_not_extracted, DESIGN 12.4) or that have no parsed record are excluded (second return value)."""
    pm = {p.get("id"): p for p in _prompt_list(prompts)}
    by_id = {p.get("answer_id"): p for p in parsed_list or []}
    rows, failed = [], []
    for a in answers or []:
        aid = a.get("answer_id")
        status = answer_status(a)
        if status not in USABLE or aid not in by_id:
            failed.append(aid)
            continue
        pr = pm.get(a.get("prompt_id"), {})
        fam = pr.get("family", "non_branded")
        rows.append({"aid": aid, "pid": a.get("prompt_id"), "engine": a.get("engine"), "rep": a.get("rep") or 0,
                     "family": fam, "intent": pr.get("intent_id"),
                     "lang": pr.get("language") or by_id[aid].get("lang"), "competitor": pr.get("competitor"),
                     "p": by_id[aid], "a": a, "status": status, "set": answer_set(a),
                     "cluster": cluster_of(pr) or a.get("prompt_id"), "qtype": question_type(pr) if pr else
                     ("open_search" if fam == "non_branded" else fam), "branded": is_branded(pr) if pr else False,
                     "slice": pr.get("slice") or MAIN_SLICE, "leading": bool(pr.get("leading"))})
    rows.sort(key=lambda r: (str(r["pid"]), str(r["engine"]), r["rep"], str(r["aid"])))
    return rows, failed


def _weights(rows, jobs):
    """Cell weights keyed by (prompt_id, engine) or None for plain macro."""
    intents = (jobs or {}).get("intents") or []
    if not any(i.get("weight_source") == "keywords" for i in intents):
        return None
    w_int = {i["id"]: float(i.get("weight") or 0) for i in intents}
    prompts_of = {}
    engines_of = {}
    for r in rows:
        prompts_of.setdefault(r["intent"], set()).add(r["pid"])
        engines_of.setdefault(r["pid"], set()).add(r["engine"])
    present = [i for i in prompts_of if i in w_int and w_int[i] > 0]
    if not present:
        return None
    tot = sum(w_int[i] for i in present)
    out = {}
    for i in present:
        for pid in prompts_of[i]:
            for e in engines_of[pid]:
                out[(pid, e)] = w_int[i] / tot / len(prompts_of[i]) / len(engines_of[pid])
    return out


def _cells(rows, fn, weights=None):
    """Binary cells: fn(row) -> 0/1 or None (excluded). Returns (cells, num_ids, den_ids)."""
    cells, num, den = {}, [], []
    for r in rows:
        v = fn(r)
        if v is None:
            continue
        key = (r["pid"], r["engine"])
        c = cells.setdefault(key, {"prompt_id": r["pid"], "engine": r["engine"], "outcomes": [],
                                   "cluster": r.get("cluster") or r["pid"]})
        if weights is not None:
            c["weight"] = weights.get(key, 0.0)
        c["outcomes"].append(1 if v else 0)
        den.append(r["aid"])
        if v:
            num.append(r["aid"])
    return list(cells.values()), num, den


def _ucells(rows, fn, weights=None):
    """Unit cells: fn(row) -> (num, den) or None."""
    cells, ids = {}, []
    for r in rows:
        u = fn(r)
        if u is None:
            continue
        key = (r["pid"], r["engine"])
        c = cells.setdefault(key, {"prompt_id": r["pid"], "engine": r["engine"], "units": [],
                                   "cluster": r.get("cluster") or r["pid"]})
        if weights is not None:
            c["weight"] = weights.get(key, 0.0)
        c["units"].append(u)
        ids.append(r["aid"])
    return list(cells.values()), ids


def binary_metric(cells, num, den, seed=0):
    if not den:
        return empty_metric("no answers in scope")
    v = stats.cell_rate(cells)
    lo, hi, m = stats.prompt_interval(cells, seed=seed)
    rlo, rhi, _ = stats.run_interval(cells, seed=seed)
    n, k = len(den), len(num)
    n_p = len({c["prompt_id"] for c in cells})
    n_cl = len({c.get("cluster") or c["prompt_id"] for c in cells})
    note = "macro over %d cells (prompt x engine); pooled k/n = %.3f" % (len(cells), k / n)
    if n_cl < n_p:
        note += ("; интервал по %d кластерам промптов (перефраз считается вместе с исходным промптом, "
                 "paraphrase_of), промптов %d" % (n_cl, n_p))
    if m == "wilson_t_prompts":
        note += "; " + WILSON_T_NOTE
    return {"value": _r(v), "n": n, "k": k, "ci95": [_r(lo), _r(hi)], "ci_method": m, "ci95_runs": [_r(rlo), _r(rhi)],
            "num_ids": num, "den_ids": den, "note": note, "n_prompts": n_p, "n_clusters": n_cl}


def unit_metric(ucells, num_ids, den_ids, bounds=None, seed=0, note="", k=None):
    est, _ = stats.unit_estimate(ucells)
    if est is None:
        return empty_metric(note or "no answers in scope")
    lo, hi, m = stats.unit_interval(ucells, "prompt", B=1000, seed=seed, bounds=bounds)
    rlo, rhi, _ = stats.unit_interval(ucells, "run", B=1000, seed=seed, bounds=bounds)
    return {"value": _r(est), "n": len(den_ids), "k": len(num_ids) if k is None else k, "ci95": [_r(lo), _r(hi)],
            "ci_method": m, "ci95_runs": [_r(rlo), _r(rhi)], "num_ids": num_ids, "den_ids": den_ids, "note": note,
            "n_prompts": len({c["prompt_id"] for c in ucells if c.get("units")})}


def add_verdict(metric, name=None, rule=VERDICT_RULE):
    """Set metric["verdict"] (ok | wide | not_enough_data) and a Russian verdict_reason. In place; returns it."""
    if not isinstance(metric, dict):
        return metric
    n_p = metric.get("n_prompts") or 0
    n = metric.get("n") or 0
    lo, hi = (metric.get("ci95") or [None, None])[:2]
    maxhw = verdict_threshold(metric.get("value"), name, rule)
    if metric.get("value") is None or n_p < rule["min_prompts"] or n < rule["min_answers"]:
        metric["verdict"] = "not_enough_data"
        metric["verdict_reason"] = ("мало данных: %d промптов, %d ответов (нужно не меньше %d и %d); выводов не делать"
                                    % (n_p, n, rule["min_prompts"], rule["min_answers"]))
    elif lo is None or hi is None or (hi - lo) / 2 > maxhw:
        hw = None if lo is None or hi is None else (hi - lo) / 2
        metric["verdict"] = "wide"
        metric["verdict_reason"] = ("интервал слишком широкий: ±%s (порог ±%.2f); только ориентир"
                                    % ("?" if hw is None else "%.3f" % hw, maxhw))
    else:
        metric["verdict"] = "ok"
        metric["verdict_reason"] = "полуширина интервала ±%.3f не больше порога ±%.2f" % ((hi - lo) / 2, maxhw)
    return metric


def verdict_threshold(value, name=None, rule=VERDICT_RULE):
    """Largest 95% half-width that still counts as ok. Rates: max(min_halfwidth, relative * p), capped at
    max_halfwidth (DESIGN 12.6); avg_position and sentiment: absolute (rule["max_halfwidth_by_metric"])."""
    if name in rule["max_halfwidth_by_metric"]:
        return rule["max_halfwidth_by_metric"][name]
    cap = rule["max_halfwidth"]
    if value is None or "relative" not in rule:
        return cap
    return min(cap, max(rule.get("min_halfwidth", 0.05), rule["relative"] * abs(float(value))))


def _brand_types(entities):
    ents = (entities or {}).get("entities", []) if isinstance(entities, dict) else (entities or [])
    return {e.get("id"): e.get("type") for e in ents}


def metric_set(rows, weights=None, entities=None, seed=0):
    """The six headline metrics for a set of rows (one scope / slice)."""
    types = _brand_types(entities)
    out = {}
    c, num, den = _cells(rows, lambda r: bool(r["p"].get("offer_mentioned")), weights)
    out["mention_rate"] = binary_metric(c, num, den, seed)
    c, num, den = _cells(rows, lambda r: bool(r["p"].get("offer_in_top3")), weights)
    out["top3_rate"] = binary_metric(c, num, den, seed)
    c, num, den = _cells(rows, lambda r: r["p"].get("offer_position") == 1, weights)
    out["first_place_rate"] = binary_metric(c, num, den, seed)
    out["first_place_rate"]["note"] += "; offer named first (position 1); denominator: all answers in scope"
    pos_rows = [r for r in rows if r["p"].get("offer_position")]
    uc, ids = _ucells(pos_rows, lambda r: (float(r["p"]["offer_position"]), 1.0), weights)
    out["avg_position"] = unit_metric(uc, ids, ids, bounds=(1.0, float("inf")), seed=seed, note=AVG_POSITION_NOTE)
    if out["avg_position"]["value"] is None:
        out["avg_position"]["note"] = AVG_POSITION_NOTE

    def sov(r):
        bs = r["p"].get("brands") or []
        counted = [b for b in bs if not types or b.get("is_offer") or types.get(b.get("entity_id"), "direct") in SOV_TYPES]
        if not counted:
            return None
        return (1.0 if r["p"].get("offer_mentioned") else 0.0, float(len(counted)))

    uc, ids = _ucells(rows, sov, weights)
    sov_num = [r["aid"] for r in rows if r["p"].get("offer_mentioned") and sov(r)]
    n_mentions = sum(int(u[1]) for cc in uc for u in cc["units"])
    m = unit_metric(uc, sov_num, ids, bounds=(0.0, 1.0), seed=seed, k=len(sov_num),
                    note="offer mentions / mentions of all offer, direct and indirect brands (%d brand mentions)" % n_mentions)
    out["share_of_voice"] = m
    s_rows = [r for r in rows if r["p"].get("offer_mentioned") and r["p"].get("sentiment") is not None]
    uc, ids = _ucells(s_rows, lambda r: (float(r["p"]["sentiment"]), 1.0), weights)
    if ids:
        out["sentiment"] = unit_metric(uc, ids, ids, bounds=(-1.0, 1.0), seed=seed,
                                       note="mean sentiment in [-1, 1] over answers that name the offer")
    else:
        n_m = sum(1 for r in rows if r["p"].get("offer_mentioned"))
        out["sentiment"] = empty_metric("not judged (rules mode: sentiment needs the llm judge)" if n_m else
                                        "offer not named in any answer")
    c, num, den = _cells(rows, lambda r: bool(r["p"].get("offer_cited")), weights)
    out["citation_rate"] = binary_metric(c, num, den, seed)
    # identity_fusion_rate / lookalike_only_rate live in metrics["identity"] (overall, by_engine), not here:
    # the dashboard walks every key of these slices
    for name, metric in out.items():
        add_verdict(metric, name)
    return out


def identity_metrics(rows, weights=None, seed=0):
    """Diagnosis numbers for declared look-alikes (offer.lookalikes):
    identity_fusion_rate: among answers that name the offer, the share where the offer and a look-alike are
    presented as one thing (parsed identity == fused_with_lookalike);
    lookalike_only_rate: among the answers in scope (headline scope: non_branded), the share that name a
    look-alike and not the offer. Same Metric shape as every other metric (num_ids, den_ids, intervals)."""
    named = [r for r in rows if r["p"].get("offer_mentioned")]
    c, num, den = _cells(named, lambda r: r["p"].get("identity") == "fused_with_lookalike", weights)
    fus = binary_metric(c, num, den, seed)
    fus["note"] = ("доля ответов, где предложение и двойник (offer.lookalikes) поданы как одно целое; знаменатель: "
                   "ответы, называющие предложение; " + fus["note"])
    c, num, den = _cells(rows, lambda r: (r["p"].get("identity") == "lookalike_only"
                                          or (r["p"].get("lookalike_mentioned") and not r["p"].get("offer_mentioned"))),
                         weights)
    lo = binary_metric(c, num, den, seed)
    lo["note"] = ("доля ответов, где назван двойник, а предложение нет; знаменатель: все ответы в области; "
                  + lo["note"])
    return {"identity_fusion_rate": fus, "lookalike_only_rate": lo}


def _identity_block(rows, offer, entities, weights, seed=0):
    from .parser import lookalike_names
    counts = {}
    for r in rows:
        k = r["p"].get("identity") or "unknown"
        counts[k] = counts.get(k, 0) + 1
    by_engine = {}
    for e, rs in sorted(_by(rows, "engine").items()):
        im = identity_metrics(rs, weights, seed)
        for name, metric in im.items():
            add_verdict(metric, name)
        by_engine[e] = im
    overall = identity_metrics(rows, weights, seed)
    for name, metric in overall.items():
        add_verdict(metric, name)
    ents = (entities or {}).get("entities", []) if isinstance(entities, dict) else (entities or [])
    return {"declared_lookalikes": lookalike_names(offer),
            "lookalike_entities": [{"entity_id": e.get("id"), "name": e.get("name")} for e in ents
                                   if e.get("type") == "lookalike"],
            "counts": counts, "overall": overall, "by_engine": by_engine,
            "evidence": [{"answer_id": r["aid"], "engine": r["engine"], "identity": r["p"].get("identity"),
                          "snippet": r["p"].get("identity_evidence")} for r in rows
                         if r["p"].get("identity") == "fused_with_lookalike"][:40],
            "fusion_sources": _fusion_sources(rows),
            "fusion_sources_note": "процитированные страницы слитых ответов с числом ответов; страницы не "
                                   "открывались: стоят ли оба имени вместе на самой странице, не проверено",
            "deprecated": {"lookalike_only_rate": "устаревший синоним: «назван конкурент вместо вас» теперь "
                                                  "metrics.competitor_instead; путаница только identity_fusion_rate"},
            "note": "диагноз: движок не отличает предложение от двойника; в слитом ответе предложение считается "
                    "названным, двойник никогда не считается упоминанием предложения"}


def _by(rows, key):
    groups = {}
    for r in rows:
        groups.setdefault(r[key], []).append(r)
    return groups


def _by_prompt(rows):
    out = {}
    for r in rows:
        d = out.setdefault(r["pid"], {}).setdefault(r["engine"], {"n": 0, "mentions": 0, "top3": 0, "positions": [],
                                                                 "answer_ids": []})
        d["n"] += 1
        d["mentions"] += 1 if r["p"].get("offer_mentioned") else 0
        d["top3"] += 1 if r["p"].get("offer_in_top3") else 0
        if r["p"].get("offer_position"):
            d["positions"].append(r["p"]["offer_position"])
        d["answer_ids"].append(r["aid"])
    return out


def _competitors(rows, entities, weights, seed=0, max_items=40, kinds=None, types=("direct", "indirect", "lookalike")):
    """Competitor table. Institutions (entities.entity_kind) are left out unless kinds asks for them."""
    ents = (entities or {}).get("entities", []) if isinstance(entities, dict) else (entities or [])
    out = []
    for e in ents:
        if e.get("type") not in types:
            continue
        kind = ENT.entity_kind(e)
        if kinds is None and kind == "institution" and e.get("type") != "lookalike":
            continue
        if kinds is not None and kind not in kinds:
            continue
        eid = e["id"]

        def pos(r):
            return next((b.get("position") for b in r["p"].get("brands") or [] if b.get("entity_id") == eid), None)

        c, num, den = _cells(rows, lambda r: pos(r) is not None, weights)
        if not num:
            continue
        c3, num3, den3 = _cells(rows, lambda r: (pos(r) or 99) <= 3, weights)
        c1, num1, den1 = _cells(rows, lambda r: pos(r) == 1, weights)
        ps = [pos(r) for r in rows if pos(r) is not None]
        item = {"entity_id": eid, "name": e.get("name"), "type": e.get("type"),
                "type_source": e.get("type_source"), "url": e.get("url"),
                "mention_rate": binary_metric(c, num, den, seed), "top3_rate": binary_metric(c3, num3, den3, seed),
                "first_place_rate": binary_metric(c1, num1, den1, seed),
                "avg_position": _r(sum(ps) / len(ps)) if ps else None,
                "avg_position_note": "descriptive only (see overall.avg_position.note)",
                "lookalike_of_offer": bool(e.get("lookalike_of_offer")), "kind": kind,
                "declared_lookalike": e.get("type") == "lookalike"}
        for k_ in ("mention_rate", "top3_rate", "first_place_rate"):
            add_verdict(item[k_], k_)
        out.append(item)
    out.sort(key=lambda x: (-(x["mention_rate"]["value"] or 0), x["name"] or ""))
    return out[:max_items]


def _win_rate(comp, seed=0):
    score = {"offer": 1.0, "tie": 0.5, "competitor": 0.0}
    judged = [r for r in comp if (r["p"].get("comparison") or {}).get("winner") in score]
    uc, ids = _ucells(judged, lambda r: (score[r["p"]["comparison"]["winner"]], 1.0))
    wins = [r["aid"] for r in judged if r["p"]["comparison"]["winner"] == "offer"]
    if ids:
        wr = unit_metric(uc, wins, ids, bounds=(0.0, 1.0), seed=seed, k=len(wins),
                         note="win = 1, tie = 0.5, loss = 0; answers without a winner excluded")
    else:
        wr = empty_metric("no judged comparison answers (needs the llm judge)" if comp else "no comparison prompts")
    return add_verdict(wr, "win_rate")


def _comparison(rows, seed=0):
    comp = [r for r in rows if r["family"] == "comparison"]
    wr = _win_rate(comp, seed)
    by_engine = {e: _win_rate(rs, seed) for e, rs in sorted(_by(comp, "engine").items())}
    rows_out = {}
    for r in comp:
        cmp_ = r["p"].get("comparison") or {}
        key = (r["pid"], r["competitor"] or cmp_.get("competitor") or "")
        d = rows_out.setdefault(key, {"prompt_id": key[0], "competitor": key[1], "wins": 0, "ties": 0, "losses": 0,
                                      "no_winner": 0, "answer_ids": []})
        w = cmp_.get("winner")
        d["wins" if w == "offer" else "ties" if w == "tie" else "losses" if w == "competitor" else "no_winner"] += 1
        d["answer_ids"].append(r["aid"])
    return {"win_rate": wr, "rows": list(rows_out.values()), "by_engine": by_engine}


def _accuracy(rows):
    facts = []
    for r in rows:
        for f in r["p"].get("offer_facts") or []:
            facts.append({"text": f.get("text"), "status": f.get("status"), "claim_id": f.get("claim_id"),
                          "kind": f.get("kind"), "answer_id": r["aid"], "engine": r["engine"], "family": r["family"],
                          "note": f.get("note", "")})
    probe = [f for f in facts if f["family"] == "brand_probe"]
    used, note = (probe, "facts from brand_probe answers") if probe else (facts, "no brand_probe facts: all families")
    checked = [f for f in used if f["status"] in ("matches", "contradicts", "stale", "not_on_page")]

    def error_rate(chk):
        bad = [f for f in chk if f["status"] in ("contradicts", "stale")]
        n, k = len(chk), len(bad)
        if not n:
            return empty_metric("no checked facts")
        lo, hi = stats.wilson(k, n)
        return {"value": _r(k / n), "n": n, "k": k, "ci95": [_r(lo), _r(hi)], "ci_method": "wilson",
                "ci95_runs": [_r(lo), _r(hi)], "num_ids": sorted({f["answer_id"] for f in bad}),
                "den_ids": sorted({f["answer_id"] for f in chk}),
                "note": note + "; error = contradicts or stale; facts treated as independent (Wilson)"}

    engines = sorted({f["engine"] for f in checked}, key=str)
    return {"facts_checked": len(checked), "contradicted": sum(1 for f in checked if f["status"] == "contradicts"),
            "stale": sum(1 for f in checked if f["status"] == "stale"),
            "not_on_page": sum(1 for f in checked if f["status"] == "not_on_page"),
            "error_rate": error_rate(checked), "facts": facts,
            "by_engine": {e: error_rate([f for f in checked if f["engine"] == e]) for e in engines}}


def _sources(rows, offer):
    from .parser import _domain_matches, offer_domain
    odom = offer_domain(offer)
    n = len(rows)
    dom = {}
    for r in rows:
        seen = set()
        for u in r["p"].get("cited_urls") or []:
            from .parser import domain_of
            d = domain_of(u)
            if not d:
                continue
            e = dom.setdefault(d, {"domain": d, "count": 0, "share": 0.0, "mentions_offer": None, "urls": [],
                                   "answer_ids": []})
            if u not in e["urls"] and len(e["urls"]) < 10:
                e["urls"].append(u)
            if d not in seen:
                seen.add(d)
                e["count"] += 1
                e["answer_ids"].append(r["aid"])
    out = []
    for e in dom.values():
        e["share"] = _r(e["count"] / n) if n else 0.0
        if _domain_matches(e["domain"], odom):
            e["mentions_offer"] = True
        out.append(e)
    out.sort(key=lambda e: (-e["count"], e["domain"]))
    return out


# --------------------------------------------------------------------------- round 13.12 (D2): DESIGN 12.4-12.6


def _find_mdir(answers, measurement_dir=None):
    """The measurement folder: given, or data/measurements/<measurement_id> of the answers (one id only)."""
    from pathlib import Path
    if measurement_dir:
        p = Path(measurement_dir)
        return p if p.is_dir() else None
    mids = {a.get("measurement_id") for a in answers or [] if a.get("measurement_id")}
    if len(mids) != 1:
        return None
    try:
        from . import data_root
        p = data_root() / "measurements" / str(next(iter(mids)))
    except Exception:
        return None
    return p if p.is_dir() else None


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_facts(facts=None, answers=None, measurement_dir=None):
    """facts.json as a dict: the given dict, a path, or <measurement folder>/facts.json. None if absent.
    A facts file of another measurement (measurement_id differs from the answers') is ignored."""
    if isinstance(facts, dict):
        return facts
    if isinstance(facts, str) or (facts is not None and hasattr(facts, "is_file")):
        return _read_json(facts)
    if facts is False:
        return None
    md = _find_mdir(answers, measurement_dir)
    if md is None:
        return None
    f = _read_json(md / "facts.json")
    if not isinstance(f, dict):
        return None
    mids = {a.get("measurement_id") for a in answers or [] if a.get("measurement_id")}
    if f.get("measurement_id") and mids and f["measurement_id"] not in mids:
        return None
    return f


def _disk_failed(answers, measurement_dir=None):
    """Answers on disk that are not usable (DESIGN 12.4) and were not passed in: the pipeline passes only ok
    answers, so n_failed_excluded and the funnel read the rest from the measurement folder. Limited to the
    prompts of the passed answers (hold-out comparisons pass a subset)."""
    md = _find_mdir(answers, measurement_dir)
    if md is None or not (md / "answers").is_dir():
        return []
    have = {a.get("answer_id") for a in answers or []}
    pids = {a.get("prompt_id") for a in answers or []}
    out = []
    for f in sorted((md / "answers").glob("*.json")):
        a = _read_json(f)
        if not isinstance(a, dict) or a.get("answer_id") in have or a.get("prompt_id") not in pids:
            continue
        if answer_status(a) not in USABLE:
            out.append(a)
    return out


def _per_answer(facts, offer_id="offer"):
    pa = (facts or {}).get("per_answer") or {}
    return {aid: (d or {}).get(offer_id) for aid, d in pa.items() if isinstance(d, dict)}


def _role_rows(rows, per):
    """Split rows into (judged rows, excluded {answer_id: reason}). An answer that names the offer by the parser
    or by the facts and has no valid facts entry is excluded (disputed or not labelled, DESIGN 12.5)."""
    keep, excl = [], {}
    for r in rows:
        e = per.get(r["aid"])
        named = bool(r["p"].get("offer_mentioned")) or bool(e and e.get("mentioned"))
        if e is None:
            if named:
                excl[r["aid"]] = "not_labelled"
                continue
        elif e.get("valid") is False:
            excl[r["aid"]] = "disputed"
            continue
        keep.append(r)
    return keep, excl


def _role(e):
    if not e or not e.get("mentioned", True):
        return None
    role = e.get("role")
    if role is None and e.get("recommended"):
        role = "recommended"
    return role


def role_metrics(rows, per, weights=None, seed=0):
    """recommendation / listed / past_or_na / negative rates and the judged first-place rate; denominator: all
    base non_branded answers of the slice (minus disputed or unlabelled mentions, listed in the note)."""
    keep, excl = _role_rows(rows, per)
    out = {}
    for name, role in ROLE_METRICS:
        c, num, den = _cells(keep, lambda r, role=role: _role(per.get(r["aid"])) == role, weights)
        out[name] = binary_metric(c, num, den, seed)
    c, num, den = _cells(keep, lambda r: bool(_role(per.get(r["aid"])) and (per.get(r["aid"]) or {}).get("place") == 1),
                         weights)
    out["first_place_rate_judged"] = binary_metric(c, num, den, seed)
    for name, metric in out.items():
        if excl:
            metric["note"] += ("; исключены %d ответов с упоминанием без проверенной роли (%s)"
                               % (len(excl), ", ".join("%s: %d" % (k, sum(1 for v in excl.values() if v == k))
                                                       for k in sorted(set(excl.values())))))
        metric["excluded_ids"] = sorted(excl)
        add_verdict(metric, name)
    return out


def roles_block(rows, facts, weights=None, seed=0, offer_id="offer"):
    """metrics["roles"] (DESIGN 12.6) from facts.json per_answer; without facts: source "none", no numbers."""
    per = _per_answer(facts, offer_id)
    if not facts or not per:
        return {"source": "none", "note": "facts.json нет (или в нём нет per_answer): роли упоминаний не измерены, "
                                          "доля рекомендаций и первое место по судье не показываются"}
    out = {"source": "facts.json", "offer_id": offer_id,
           "extractor": (facts or {}).get("extractor"),
           "overall": role_metrics(rows, per, weights, seed),
           "by_engine": {e: role_metrics(rs, per, weights, seed) for e, rs in sorted(_by(rows, "engine").items())},
           "by_intent": {str(i): role_metrics(rs, per, weights, seed)
                         for i, rs in sorted(_by(rows, "intent").items(), key=lambda x: str(x[0]))}}
    counts = {}
    for r in rows:
        k = _role(per.get(r["aid"])) or ("not_labelled" if r["aid"] not in per and r["p"].get("offer_mentioned")
                                         else "not_named")
        if (per.get(r["aid"]) or {}).get("valid") is False:
            k = "disputed"
        counts[k] = counts.get(k, 0) + 1
    out["counts"] = counts
    out["note"] = ("роль одна на пару (ответ, оффер): recommended, listed, past_or_not_applicable, negative; "
                   "знаменатель каждой доли: все базовые небрендовые ответы среза; первое место по судье "
                   "(facts place == 1) заменяет в заголовке первое место парсера")
    return out


def _diff_row(rows_a, rows_b, fn, intent_id, ea, eb, metric, seed=0, min_clusters=3):
    def cells(rs):
        cs, _, _ = _cells(rs, fn)
        for c in cs:
            c["engine"] = "pair"  # pair the same prompt across the two engines
        return cs
    ca, cb = cells(rows_a), cells(rows_b)
    d = stats.diff_ci(ca, cb, B=500, seed=seed)
    ci = [_r(x) for x in d["ci95"]]
    mde_v = d.get("mde")
    if d["diff"] is None:
        v, text = "not_enough_data", "нет общих промптов"
    elif d["n_clusters"] < min_clusters:
        v, text = "not_enough_data", "мало общих кластеров промптов: %d (нужно не меньше %d)" % (d["n_clusters"],
                                                                                                min_clusters)
    elif ci[0] is not None and (ci[0] > 0 or ci[1] < 0):
        v = "distinguishable"
        text = ("различимо: %s минус %s %+.0f п.п. [%+.0f; %+.0f]" % (eb, ea, 100 * d["diff"], 100 * ci[0], 100 * ci[1]))
    else:
        v = "not_distinguishable"
        if mde_v is not None and abs(mde_v) >= 1.0:  # P2: a smallest detectable difference >= 100 pp is no number
            text = ("эта выборка не может различить никакую разницу между движками для этого интента "
                    "(%s: %d ответов, %s: %d ответов)" % (ea, len(rows_a), eb, len(rows_b)))
        else:
            text = stats.not_distinguishable_text(mde_v)
    return {"intent_id": intent_id, "engines": [ea, eb], "metric": metric, "direction": "b - a",
            "n_a": len(rows_a), "n_b": len(rows_b),
            "diff": _r(d["diff"]), "ci95": ci, "ci_method": d["ci_method"], "mde": _r(mde_v),
            "n_prompts": d["n_prompts"], "n_clusters": d["n_clusters"], "a": _r(d["a"]), "b": _r(d["b"]),
            "verdict": v, "text": text}


def engine_by_intent(rows, per=None, weights=None, seed=0):
    """metrics["engine_by_intent"] (DESIGN 12.6): engine x intent cells and the engine differences inside
    every intent (paired by prompt, clustered by paraphrase_of), plus the pooled difference (intent "all")."""
    fns = {"mention_rate": lambda r: bool(r["p"].get("offer_mentioned"))}
    keep = rows
    if per:
        keep, _ = _role_rows(rows, per)
        fns["recommendation_rate"] = lambda r: _role(per.get(r["aid"])) == "recommended"
    cells = {}
    for e, rs in sorted(_by(rows, "engine").items()):
        for i, ri in sorted(_by(rs, "intent").items(), key=lambda x: str(x[0])):
            d = {}
            for name, fn in fns.items():
                src = ri if name == "mention_rate" else [r for r in ri if r in keep]
                c, num, den = _cells(src, fn, weights)
                d[name] = add_verdict(binary_metric(c, num, den, seed), name)
            cells.setdefault(e, {})[str(i)] = d
    engines = sorted(cells, key=str)
    diffs = []
    groups = [(str(i), ri) for i, ri in sorted(_by(rows, "intent").items(), key=lambda x: str(x[0]))] + [("all", rows)]
    for iid, ri in groups:
        by_e = _by(ri, "engine")
        for x, ea in enumerate(engines):
            for eb in engines[x + 1:]:
                for name, fn in fns.items():
                    ra, rb = by_e.get(ea, []), by_e.get(eb, [])
                    if name != "mention_rate":
                        ra, rb = [r for r in ra if r in keep], [r for r in rb if r in keep]
                    diffs.append(_diff_row(ra, rb, fn, iid, ea, eb, name, seed))
    within = [d for d in diffs if d["intent_id"] != "all" and d["verdict"] == "distinguishable"]
    pooled = [d for d in diffs if d["intent_id"] == "all"]
    summary = []
    for d in pooled:
        s_ = "%s, все намерения: %s" % (d["metric"], d["text"])
        hid = [w for w in within if w["metric"] == d["metric"]]
        if hid and d["verdict"] != "distinguishable":
            s_ += ("; общая разница скрывает различия внутри намерений: " +
                   "; ".join("%s %s" % (w["intent_id"], w["text"]) for w in hid))
        summary.append(s_)
    return {"cells": cells, "differences": diffs, "summary": summary,
            "note": "разница b - a по общим промптам, парная по промпту, интервал t по кластерам промптов "
                    "(перефраз вместе с исходным); mde: наименьшая различимая разница при мощности 80%; "
                    "вердикт distinguishable, если интервал не содержит 0"}


CONFIRMED_TYPE_SOURCES = ("llm", "model", "hint", "declared", "manual", "confirmed", "person", "alternatives")


def _competitor_ids(entities, offer=None):
    """Competitors that count for "named instead of you" outside the gated mode (P2, 13.12): a declared look-alike,
    an entity confirmed as an alternative (status confirmed), or an entity whose type comes from a model, a hint or a
    person (type_source in CONFIRMED_TYPE_SOURCES) as an organisation or offer; institutions and generic words never.
    Rule-typed entities no longer count as a fallback (they inflated the SAII line with words like "Einstieg"): they go
    to the also-named list. Returns ({id: entity}, True)."""
    ents = (entities or {}).get("entities", []) if isinstance(entities, dict) else (entities or [])
    cand = [e for e in ents if e.get("type") in ("direct", "indirect", "lookalike") and ENT.entity_kind(e) != "institution"
            and not ENT.is_generic_key(ENT.canon(e.get("name")))]
    confirmed = [e for e in cand if e.get("type") == "lookalike" or e.get("type_source") in CONFIRMED_TYPE_SOURCES
                 or e.get("status") == "confirmed"]
    return {e.get("id"): e for e in confirmed}, True


ALSO_NAMED_LABEL_RU = "также названы, не подтверждены как альтернативы"
ALSO_NAMED_LABEL_EN = "also named, not confirmed as alternatives"


def _also_named(rows, entities, counted_names, max_items=15):
    """Names of other entities in answers that do not name the offer, not counted as competitors (P2)."""
    ents = (entities or {}).get("entities", []) if isinstance(entities, dict) else (entities or [])
    by_id = {e.get("id"): e for e in ents if e.get("type") not in ("offer", "source")}
    def squash(x):
        return re.sub(r"[^0-9a-zäöüß]+", "", str(x or "").lower())
    low = [squash(n) for n in counted_names if n and len(squash(n)) >= 4]
    counts = {}
    for r in rows:
        if r["p"].get("offer_mentioned"):
            continue
        for eid in dict.fromkeys(b.get("entity_id") for b in r["p"].get("brands") or []):
            e = by_id.get(eid)
            if not e:
                continue
            keys = [squash(x) for x in [e.get("name")] + list(e.get("keys") or []) + list(e.get("aliases") or []) if x]
            if any(k and (k in c or c in k) for k in keys if len(k) >= 4 for c in low):
                continue  # the counted competitor itself under another spelling
            counts.setdefault(eid, set()).add(r["aid"])
    out = [{"entity_id": eid, "name": by_id[eid].get("name"), "type": by_id[eid].get("type"),
            "type_source": by_id[eid].get("type_source"), "kind": ENT.entity_kind(by_id[eid]),
            "k": len(ids), "n": len(rows)} for eid, ids in counts.items()]
    out.sort(key=lambda x: (-x["k"], x["name"] or ""))
    return out[:max_items]


def competitor_instead(rows, entities, weights=None, seed=0, max_items=15, gated=None):
    """metrics["competitor_instead"] (DESIGN 12.6): the answer does not name the offer and names a competitor.
    A competitor's win, not a confusion (see identity).
    gated (P2): {"alternatives": [confirmed alternatives], "per_answer": facts per_answer} for a measurement made
    through the gates: only confirmed alternatives count (named by a valid fact), and they are named; other names go to
    "also_named_unconfirmed". Otherwise: _competitor_ids (declared look-alike, confirmed alternative, model-typed)."""
    if gated is not None:
        alts = [a for a in gated.get("alternatives") or [] if a.get("offer_id")]
        pa = gated.get("per_answer") or {}
        comp = {a["offer_id"]: {"name": a.get("short_name") or a.get("name"), "type": "confirmed_alternative",
                                "kind": "offer"} for a in alts}

        def named(r):
            d = pa.get(r["aid"]) or {}
            return [oid for oid in comp if isinstance(d.get(oid), dict) and d[oid].get("valid") is not False
                    and d[oid].get("mentioned", True)]
        basis_code = "confirmed_alternatives"
        basis = "confirmed alternatives of the gated measurement (named by a valid fact)"
        from urllib.parse import urlparse
        stems = [(urlparse(a.get("url") or "").hostname or "").removeprefix("www.").split(".")[0] for a in alts]
        counted_names = [a.get("name") for a in alts] + [a.get("short_name") for a in alts] + stems
    else:
        ents, _ = _competitor_ids(entities)
        comp = {eid: {"name": e.get("name"), "type": e.get("type"), "kind": ENT.entity_kind(e)} for eid, e in ents.items()}

        def named(r):
            return [b.get("entity_id") for b in r["p"].get("brands") or [] if b.get("entity_id") in comp]
        basis_code = "confirmed_types"
        basis = ("declared look-alikes, confirmed alternatives and entities typed by a model, hint or person as an "
                 "organisation or offer (rule-typed names not counted)")
        counted_names = [c["name"] for c in comp.values()]

    def fn(r):
        return (not r["p"].get("offer_mentioned")) and bool(named(r))

    def metric(rs):
        c, num, den = _cells(rs, fn, weights)
        return add_verdict(binary_metric(c, num, den, seed), "competitor_instead")

    by_comp = []
    for eid, e in comp.items():
        c, num, den = _cells(rows, lambda r, eid=eid: (not r["p"].get("offer_mentioned")) and eid in named(r), weights)
        if not num:
            continue
        m = add_verdict(binary_metric(c, num, den, seed), "competitor_instead")
        by_comp.append({"entity_id": eid, "name": e.get("name"), "type": e.get("type"),
                        "kind": e.get("kind"), "declared_lookalike": e.get("type") == "lookalike", "rate": m})
    by_comp.sort(key=lambda x: (-(x["rate"]["value"] or 0), x["name"] or ""))
    return {"overall": metric(rows),
            "by_engine": {e: metric(rs) for e, rs in sorted(_by(rows, "engine").items())},
            "by_intent": {str(i): metric(rs) for i, rs in sorted(_by(rows, "intent").items(), key=lambda x: str(x[0]))},
            "by_competitor": by_comp[:max_items], "n_competitors_counted": len(comp),
            "competitor_basis": basis, "basis_code": basis_code,
            "also_named_unconfirmed": _also_named(rows, entities, counted_names),
            "also_named_label": ALSO_NAMED_LABEL_RU, "also_named_label_en": ALSO_NAMED_LABEL_EN,
            "note": "ответ называет конкурента и не называет оффер: это победа конкурента, не путаница; путаница "
                    "(слияние) только в metrics.identity; в проверяемом замере конкурент = подтверждённая альтернатива"}


def _fusion_sources(rows):
    from .parser import domain_of
    srcs = {}
    for r in rows:
        if r["p"].get("identity") != "fused_with_lookalike":
            continue
        urls = list(r["p"].get("cited_urls") or []) or [c.get("url") for c in r["a"].get("citations") or []
                                                        if isinstance(c, dict) and c.get("url")]
        for u in dict.fromkeys(urls):
            e = srcs.setdefault(u, {"url": u, "domain": domain_of(u), "count": 0, "answer_ids": []})
            e["count"] += 1
            e["answer_ids"].append(r["aid"])
    out = sorted(srcs.values(), key=lambda e: (-e["count"], e["url"]))
    return out


def institutions_list(rows, entities, weights, seed=0):
    """metrics["institutions"]: universities and other institutions named in the answers, listed separately
    and never ranked among the offer's competitors (EXPERT_GEO findings 6, 9)."""
    return _competitors(rows, entities, weights, seed, kinds=("institution",),
                        types=("direct", "indirect", "other", "lookalike"))


def funnel(answers, disk_failed, rows_all_usable, facts, engines=None):
    """metrics["funnel"] (DESIGN 12.4), overall and by engine."""
    allans = list(answers or []) + list(disk_failed or [])
    per = _per_answer(facts)
    labelled = set((facts or {}).get("answers_labelled") or per.keys())
    disputed_by_answer = {}
    for f in (facts or {}).get("facts") or []:
        if ((f.get("validation") or {}).get("status")) == "disputed":
            disputed_by_answer[f.get("answer_id")] = disputed_by_answer.get(f.get("answer_id"), 0) + 1
    mentioned = {r["aid"] for r in rows_all_usable if r["p"].get("offer_mentioned")}
    mentioned_nb = {r["aid"] for r in rows_all_usable if r["p"].get("offer_mentioned") and r["family"] == "non_branded"
                    and not r["branded"]}

    def one(ans):
        ids = {a.get("answer_id") for a in ans}
        st = [answer_status(a) for a in ans]
        d = {"planned": len(ans), "received": sum(1 for s_ in st if s_ in USABLE)}
        for k in STATUSES[1:]:
            d[k] = sum(1 for s_ in st if s_ == k)
        d["base"] = sum(1 for a in ans if answer_set(a) == "base")
        d["stability"] = sum(1 for a in ans if answer_set(a) == "stability")
        d["no_ai_block_rate"] = _r(d["no_ai_block"] / (d["received"] + d["no_ai_block"])) if (d["received"] + d["no_ai_block"]) else None
        m_ids = mentioned & ids
        d["offer_named_by_parser"] = len(m_ids)
        d["labelled"] = len(labelled & ids) if facts else 0
        d["labelled_coverage"] = _r(len(labelled & m_ids) / len(m_ids)) if (facts and m_ids) else None
        nb_ids = mentioned_nb & ids
        d["offer_named_by_parser_non_branded"] = len(nb_ids)
        d["labelled_coverage_non_branded"] = _r(len(labelled & nb_ids) / len(nb_ids)) if (facts and nb_ids) else None
        d["disputed_facts"] = sum(v for k, v in disputed_by_answer.items() if k in ids)
        return d
    out = {"overall": one(allans),
           "by_engine": {e: one([a for a in allans if a.get("engine") == e])
                         for e in sorted({a.get("engine") for a in allans if a.get("engine")})},
           "facts_source": "facts.json" if facts else "none",
           "note": "planned = попытки, записанные в замере (ответы и ошибки); доли упоминаний и рекомендаций по "
                   "base со статусом answered или links_not_extracted; collection_error и not_finished исключены "
                   "и посчитаны здесь; старые ответы без status: ok -> answered, иначе collection_error, set base"}
    return out


def by_question_type(rows_base, weights=None, seed=0):
    """metrics["by_question_type"]: Fedor's six types (DESIGN 12.3) as a second axis; branded types
    (comparison, single_choice) are reported but never enter the non_branded headline."""
    out = {}
    for qt, rs in sorted(_by(rows_base, "qtype").items(), key=lambda x: str(x[0])):
        branded = any(r["branded"] for r in rs)
        d = {"branded": branded, "in_headline": not branded, "n_answers": len(rs),
             "n_prompts": len({r["pid"] for r in rs})}
        c, num, den = _cells(rs, lambda r: bool(r["p"].get("offer_mentioned")), weights)
        d["mention_rate"] = add_verdict(binary_metric(c, num, den, seed), "mention_rate")
        if branded:
            d["mention_rate"]["note"] += "; брендовый тип: оффер назван в вопросе, в заголовок не входит"
        out[str(qt)] = d
    return out


def stability(rows_nb):
    """metrics["stability"] (DESIGN 12.4): over prompts of the stability set (its answers plus the base
    answers of the same prompts): flip rate of named / not named between repeats, first-place agreement.
    Without a stability set: source "none" and the same numbers over base repeats as a proxy."""
    stab = [r for r in rows_nb if r["set"] == "stability"]
    if stab:
        pids = {(r["pid"], r["engine"]) for r in stab}
        use = [r for r in rows_nb if (r["pid"], r["engine"]) in pids]
        src = "stability_set"
    else:
        use = rows_nb
        src = "none"
    cells = {}
    for r in use:
        cells.setdefault((r["pid"], r["engine"]), []).append(r)
    flips, firsts = [], []
    for key, rs in sorted(cells.items(), key=lambda x: (str(x[0][0]), str(x[0][1]))):
        if len(rs) < 2:
            continue
        o = {bool(r["p"].get("offer_mentioned")) for r in rs}
        flips.append((key, len(o) > 1, [r["aid"] for r in rs]))
        fb = []
        for r in rs:
            b1 = next((b for b in r["p"].get("brands") or [] if b.get("position") == 1), None)
            fb.append((b1 or {}).get("entity_id") or (b1 or {}).get("name_raw"))
        mode = max(set(fb), key=lambda x: (fb.count(x), str(x)))
        firsts.append(sum(1 for x in fb if x == mode) / len(fb))
    res = {"source": src, "n_cells": len(flips),
           "flip_rate": _r(sum(1 for f in flips if f[1]) / len(flips)) if flips else None,
           "flip_cells": [{"prompt_id": k[0], "engine": k[1], "answer_ids": ids} for k, fl, ids in flips if fl],
           "first_place_agreement": _r(sum(firsts) / len(firsts)) if firsts else None}
    if src == "none":
        res["proxy"] = "base_repeats"
        res["note"] = ("у замера нет набора на устойчивость (set: stability); числа посчитаны по базовым повторам "
                       "тех же ячеек и являются заменой, не измерением по схеме")
    else:
        res["note"] = "доля ячеек (промпт, движок), где «назван / не назван» меняется между повторами; согласие " \
                      "первого места: доля повторов с тем же первым брендом, что у моды ячейки"
    return res


def parser_accuracy_path():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent / "eval" / "parser_accuracy.json"


RELIABILITY_MIN_AGREEMENT = 0.80


def reliability(parser_accuracy=None, parser_version=None):
    """metrics["reliability"] (DESIGN 12.6) from eval/parser_accuracy.json: a parser-derived metric is
    unreliable when its agreement with the hand labels is below 0.80 (or the upper Wilson bound is)."""
    pa = parser_accuracy
    if pa is None:
        pa = _read_json(parser_accuracy_path())
    if not isinstance(pa, dict):
        return {"flag": "unknown", "by_metric": {}, "inputs": {},
                "note": "eval/parser_accuracy.json нет: надёжность парсера не измерена"}
    src = pa.get("reparse") if isinstance(pa.get("reparse"), dict) and pa["reparse"].get("n") else pa
    used = "reparse" if src is not pa else "stored"
    by = {}

    def put(name, agree, n, wil):
        if agree is None or not n:
            return
        flag = "ok" if agree >= RELIABILITY_MIN_AGREEMENT else "unreliable"
        by[name] = {"flag": flag, "agreement": _r(agree), "n": n, "wilson": wil}
    mn = src.get("mention") or {}
    put("mention_rate", mn.get("accuracy"), src.get("n"), mn.get("accuracy_wilson"))
    fp = src.get("first_place") or {}
    put("first_place_rate", fp.get("rate"), fp.get("n"), fp.get("wilson"))
    ps = src.get("position") or {}
    put("avg_position", ps.get("rate"), ps.get("n"), ps.get("wilson"))
    idt = src.get("identity") or {}
    if idt.get("measured", True):
        put("identity_fusion_rate", idt.get("rate"), idt.get("n"), idt.get("wilson"))
    flag = "unreliable" if any(v["flag"] == "unreliable" for v in by.values()) else ("ok" if by else "unknown")
    versions = pa.get("parser_versions") or []
    note = ("согласие парсера с ручной разметкой (%s, %s ответов): метрика с согласием ниже %.0f%% помечена "
            "unreliable и в заголовок не идёт" % (pa.get("labels"), src.get("n"), 100 * RELIABILITY_MIN_AGREEMENT))
    if parser_version and versions and parser_version not in versions:
        note += "; оценка сделана для версии %s, метрики посчитаны версией %s" % (", ".join(versions), parser_version)
    return {"flag": flag, "by_metric": by,
            "inputs": {"file": "eval/parser_accuracy.json", "source": used, "labels": pa.get("labels"),
                       "measurement": pa.get("measurement"), "generated_at": pa.get("generated_at"),
                       "parser_versions": versions, "min_agreement": RELIABILITY_MIN_AGREEMENT},
            "note": note}


def by_slice(rows_nb_base, weights=None, entities=None, seed=0):
    """metrics["by_slice"]: prompt slices other than the main one (prompt "slice", e.g. "short_wu")."""
    out = {}
    for sl, rs in sorted(_by(rows_nb_base, "slice").items(), key=lambda x: str(x[0])):
        if sl == MAIN_SLICE:
            continue
        c, num, den = _cells(rs, lambda r: bool(r["p"].get("offer_mentioned")), weights)
        d = {"mention_rate": add_verdict(binary_metric(c, num, den, seed), "mention_rate"),
             "by_engine": {}}
        for e, re_ in sorted(_by(rs, "engine").items()):
            c, num, den = _cells(re_, lambda r: bool(r["p"].get("offer_mentioned")), weights)
            d["by_engine"][e] = add_verdict(binary_metric(c, num, den, seed), "mention_rate")
        out[str(sl)] = d
    return out


def leading_sensitivity(rows, weights=None, seed=0, leading_ids=None):
    """Headline mention rate with and without prompts flagged leading (prompt "leading": true)."""
    lead = set(leading_ids or []) | {r["pid"] for r in rows if r.get("leading")}
    if not lead:
        return None
    rest = [r for r in rows if r["pid"] not in lead]

    def mr(rs):
        c, num, den = _cells(rs, lambda r: bool(r["p"].get("offer_mentioned")), weights)
        return add_verdict(binary_metric(c, num, den, seed), "mention_rate")
    out = {"leading_prompt_ids": sorted(lead), "with": {"overall": mr(rows)}, "without": {"overall": mr(rest)}}
    for e, rs in sorted(_by(rows, "engine").items()):
        out["with"][e] = mr(rs)
        out["without"][e] = mr([r for r in rs if r["pid"] not in lead])
    w, wo = out["with"]["overall"]["value"], out["without"]["overall"]["value"]
    out["text"] = ("доля упоминаний с наводящими промптами %s, без них %s" %
                   ("—" if w is None else "%.1f%%" % (100 * w), "—" if wo is None else "%.1f%%" % (100 * wo)))
    return out


def experiment_power(vc, p0=0.68, effects=(0.10, -0.10), reps=2):
    """Power figures at the measured within-prompt correlation (DESIGN 12.6)."""
    icc = (vc or {}).get("icc") or 0.0
    out = []
    for eff in effects:
        p1 = min(0.999, max(0.001, p0 + eff))
        r = stats.power_prompts(p0, p1, icc, reps)
        if r:
            out.append(r)
    return {"icc_measured": _r(icc), "rows": out}


def compute_metrics(answers, parsed_list, prompts, jobs, offer, entities, seed=0, facts=None, measurement_dir=None,
                    parser_accuracy=None, leading_prompt_ids=None, queue=None):
    """facts: facts.json dict or path (DESIGN 12.5); default: <measurement folder>/facts.json if present
    (folder = measurement_dir or data/measurements/<measurement_id of the answers>); False: never read.
    parser_accuracy: eval/parser_accuracy.json dict; default: read the file; False: skip metrics["reliability"]."""
    rows_usable, failed = _rows(answers, parsed_list, prompts)
    # R1 13.12: the headline, n_failed_excluded and the funnel stay on the main slice; answers of other prompt
    # slices (e.g. wave 3 "short_wu") and their failures are reported apart under by_slice
    slice_of_pid = {p.get("id"): (p.get("slice") or MAIN_SLICE) for p in _prompt_list(prompts)}
    a_slice = lambda a: slice_of_pid.get(a.get("prompt_id"), MAIN_SLICE)
    aslice_by_id = {a.get("answer_id"): a_slice(a) for a in answers or []}
    failed_main = [x for x in failed if aslice_by_id.get(x, MAIN_SLICE) == MAIN_SLICE]
    rows_all = [r for r in rows_usable if r["set"] == "base"]
    rows_nb_all = [r for r in rows_all if r["family"] == "non_branded" and not r["branded"]]
    rows = [r for r in rows_nb_all if r["slice"] == MAIN_SLICE]
    weights = _weights(rows, jobs)
    engines = sorted({r["engine"] for r in rows_all})
    disk_failed_all = _disk_failed(answers, measurement_dir)
    disk_failed = [a for a in disk_failed_all if a_slice(a) == MAIN_SLICE]
    facts_d = load_facts(facts, answers, measurement_dir)
    m = {"scope": "non_branded", "parser_version": (parsed_list[0].get("parser_version") if parsed_list else None),
         "n_answers": len(rows), "n_answers_all_families": len(rows_all),
         "n_failed_excluded": len(failed_main) + len(disk_failed),
         "n_failed_note": ("ответы со статусом collection_error / no_ai_block / not_finished или без разбора; %d "
                           "переданы, %d найдены в папке замера (pipeline передаёт только ok); только основной срез "
                           "промптов, другие срезы в by_slice"
                           % (len(failed_main), len(disk_failed))),
         "weighting": "intent weights (keywords)" if weights else "equal cells (macro over prompt x engine)",
         "ci_methods": {"ci95": stats.DEFAULT_METHOD["prompt"], "ci95_runs": stats.DEFAULT_METHOD["run"]}}
    m["overall"] = metric_set(rows, weights, entities, seed)
    m["by_engine"] = {e: metric_set(rs, weights, entities, seed) for e, rs in sorted(_by(rows, "engine").items())}
    m["by_intent"] = {str(i): metric_set(rs, weights, entities, seed) for i, rs in sorted(_by(rows, "intent").items(), key=lambda x: str(x[0]))}
    m["by_language"] = {str(l): metric_set(rs, weights, entities, seed) for l, rs in sorted(_by(rows, "lang").items(), key=lambda x: str(x[0]))}
    m["by_prompt"] = _by_prompt(rows_all)
    m["prompt_families"] = {p.get("id"): p.get("family", "non_branded") for p in _prompt_list(prompts)}
    m["competitors"] = _competitors(rows, entities, weights, seed)
    m["comparison"] = _comparison(rows_all, seed)
    m["accuracy"] = _accuracy(rows_all)
    m["sources"] = _sources(rows, offer)
    m["identity"] = _identity_block(rows, offer, entities, weights, seed)
    cells, _, _ = _cells(rows, lambda r: bool(r["p"].get("offer_mentioned")), weights)
    vc = stats.variance_components(cells)
    m["variance"] = {k: (_r(v, 6) if isinstance(v, float) else v) for k, v in vc.items()}
    m["precision_table"] = stats.precision_table(vc, engines=max(1, len({r["engine"] for r in rows}) or len(engines)))
    m["mde_mention_rate"] = _r(stats.mde(cells)) if cells else None
    m["verdict_rule"] = VERDICT_RULE
    m["headline"] = _headline(m)
    m["engine_difference"] = engine_difference(rows, seed=seed)
    # ---- round 13.12 (D2), DESIGN 12.4-12.6: new top-level blocks only
    per = _per_answer(facts_d) if facts_d else {}
    m["roles"] = roles_block(rows, facts_d, weights, seed)
    m["engine_by_intent"] = engine_by_intent(rows, per or None, weights, seed)
    m["competitor_instead"] = competitor_instead(rows, entities, weights, seed)
    m["institutions"] = institutions_list(rows, entities, weights, seed)
    m["by_question_type"] = by_question_type(rows_all, weights, seed)
    answers_main = [a for a in answers or [] if a_slice(a) == MAIN_SLICE]
    m["funnel"] = funnel(answers_main, disk_failed, [r for r in rows_usable if r["slice"] == MAIN_SLICE], facts_d)
    m["stability"] = stability([r for r in rows_usable if r["family"] == "non_branded" and not r["branded"]])
    if parser_accuracy is not False:
        m["reliability"] = reliability(parser_accuracy if isinstance(parser_accuracy, dict) else None,
                                       m["parser_version"])
        fp_rel = m["reliability"]["by_metric"].get("first_place_rate")
        if fp_rel:
            for ms in [m["overall"]] + list(m["by_engine"].values()):
                ms["first_place_rate"]["reliability"] = fp_rel["flag"]
    m["headline"]["first_place_source"] = ("judged: metrics.roles.*.first_place_rate_judged (facts.json)"
                                           if m["roles"].get("source") == "facts.json"
                                           else "parser: first_place_rate (см. metrics.reliability)")
    if m["roles"].get("source") == "facts.json":
        m["headline"]["roles_by_engine"] = {e: {k: v[k] for k in ("recommendation_rate", "first_place_rate_judged")}
                                            for e, v in m["roles"]["by_engine"].items()}
    for d in m["engine_difference"]:
        d["see_also"] = "metrics.engine_by_intent: общая разница без таблицы по намерениям не выводится"
        d["engine_by_intent_summary"] = [x for x in m["engine_by_intent"]["summary"] if x.startswith("mention_rate")]
    sl = by_slice(rows_nb_all, weights, entities, seed)
    for name in sorted({a_slice(a) for a in list(answers or []) + disk_failed_all} - {MAIN_SLICE}):
        ans_s = [a for a in answers or [] if a_slice(a) == name]
        dsk_s = [a for a in disk_failed_all if a_slice(a) == name]
        d = sl.setdefault(str(name), {"mention_rate": None, "by_engine": {}})
        d["n_failed_excluded"] = sum(1 for x in failed if aslice_by_id.get(x) == name) + len(dsk_s)
        d["funnel"] = funnel(ans_s, dsk_s, [r for r in rows_usable if r["slice"] == name], facts_d)
    if sl:
        m["by_slice"] = sl
    sens = leading_sensitivity(rows, weights, seed, leading_prompt_ids)
    if sens:
        m["sensitivity_leading"] = sens
    m["experiment_power"] = experiment_power(vc)
    labels = measurement_labels(answers)
    if labels:
        m["measurement_labels"] = labels
    if cells:
        from . import sampling
        n_eng = max(1, len({r["engine"] for r in rows}))
        sz = sampling.plan_main_run(cells, n_eng, budget_calls=max(len(rows), 4 * n_eng))
        sz["note"] = ("budget = the non_branded calls of this measurement: how the same number of calls would be "
                      "best spent in the next run (width over depth)")
        m["main_run_sizing"] = sz
    md_v = measurement_dir if measurement_dir is not None else _find_mdir(answers, None)
    try:
        v = verifiable_case(rows_usable, answers_main, disk_failed, prompts, facts_d, md_v, queue=queue,
                            weights=weights, seed=seed)
    except Exception as e:  # pragma: no cover - the block must never cost the rest of the metrics
        v = {"error": "%s: %s" % (type(e).__name__, str(e)[:200])}
    if v:
        m["verifiable"] = v
        if not v.get("error"):  # P2: gated measurement -> confirmed alternatives only
            alts_doc = _read_json(Path(md_v) / "alternatives.json") or {} if md_v else {}
            m["competitor_instead"] = competitor_instead(
                rows, entities, weights, seed,
                gated={"alternatives": [a for a in alts_doc.get("alternatives") or [] if a.get("status") == "confirmed"],
                       "per_answer": (facts_d or {}).get("per_answer") or {}})
        vf = (v.get("funnel") or {})
        for scope, d in [("overall", m["funnel"].get("overall"))] + list((m["funnel"].get("by_engine") or {}).items()):
            src = vf.get("overall") if scope == "overall" else (vf.get("by_engine") or {}).get(scope)
            if isinstance(d, dict) and isinstance(src, dict):
                for k in ("planned", "received", "answered", "lost_in_incident", "not_labelled",
                          "names_offer_or_confirmed_alternative"):
                    d[k] = src.get(k)
        m["funnel"]["note"] = ("planned = вызовы движков по одобренному плану (queue.json); received = файлы ответов "
                               "в папке замера; answered = ответы со статусом answered или links_not_extracted; "
                               "lost_in_incident = позиции, потерянные при сбое и заново не запрошенные; "
                               "planned = received + lost_in_incident")
    return m


def _headline(m):
    """Mention rate and first-place rate per engine and per intent: no cross-engine number without them."""
    pick = ("mention_rate", "first_place_rate")
    return {"by_engine": {e: {k: ms[k] for k in pick} for e, ms in m["by_engine"].items()},
            "by_intent": {i: {k: ms[k] for k in pick} for i, ms in m["by_intent"].items()},
            "note": "заголовок: доля упоминаний и доля первых мест по каждому движку и намерению с интервалом; "
                    "общая цифра по всем движкам показывается только вместе с этой разбивкой (R4 §5)"}


def engine_difference(rows, seed=0, min_prompts=ENGINE_DIFF_MIN_PROMPTS):
    """Paired difference of the mention rate between each pair of engines over their common prompts."""
    by_e = {}
    for r in rows:
        c = by_e.setdefault(r["engine"], {}).setdefault(r["pid"], {"prompt_id": r["pid"], "engine": "x", "outcomes": [],
                                                                   "cluster": r.get("cluster") or r["pid"]})
        c["outcomes"].append(1 if r["p"].get("offer_mentioned") else 0)
    engines = sorted(by_e, key=str)
    out = []
    for i, ea in enumerate(engines):
        for eb in engines[i + 1:]:
            common = sorted(set(by_e[ea]) & set(by_e[eb]))
            ca = [by_e[ea][p] for p in common]
            cb = [by_e[eb][p] for p in common]
            d = stats.diff_ci(ca, cb, B=500, seed=seed) if common else {"diff": None, "ci95": [None, None],
                                                                       "ci_method": "none"}
            ci = d["ci95"]
            if len(common) < min_prompts:
                v, why = "underpowered", "мало общих промптов: %d (нужно не меньше %d)" % (len(common), min_prompts)
                legacy = "underpowered"
            elif ci[0] is not None and (ci[0] > 0 or ci[1] < 0):
                v, why = "distinguishable", "различимо: интервал [%.3f; %.3f] не содержит 0" % (ci[0], ci[1])
                legacy = "signal"
            else:
                v, why = "not_distinguishable", ("интервал содержит 0: %s; общая разница может прятать "
                                                 "противоположные профили по намерениям (metrics.engine_by_intent)"
                                                 % stats.not_distinguishable_text(d.get("mde")))
                legacy = "noise"
            out.append({"engine_a": ea, "engine_b": eb, "metric": "mention_rate", "diff": _r(d["diff"]),
                        "ci95": [_r(x) for x in ci], "ci_method": d["ci_method"], "n_prompts": len(common),
                        "mde": _r(d.get("mde")), "verdict": v, "verdict_legacy": legacy, "verdict_reason": why,
                        "direction": "b - a"})
    return out


def measurement_labels(answers):
    """Distinct values with counts of surface, model, web_search and locale over the answers (top level,
    engine_meta or labels), only for keys that are present."""
    out = {}
    for a in answers or []:
        for k in LABEL_KEYS:
            v = None
            for src in (a, a.get("labels") or {}, a.get("engine_meta") or {}):
                if isinstance(src, dict) and k in src and src[k] is not None:
                    v = src[k]
                    break
            if v is None:
                continue
            key = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
            out.setdefault(k, {})
            out[k][key] = out[k].get(key, 0) + 1
    return out


# --------------------------------------------------------------------------- experiments


def _inputs(mi):
    return (mi.get("answers") or [], mi.get("parsed_list") or mi.get("parsed") or [], mi.get("prompts") or [],
            mi.get("jobs") or {}, mi.get("offer") or {}, mi.get("entities") or {})


def _scoped_rows(mi, scope):
    answers, parsed, prompts, jobs, offer, ents = _inputs(mi)
    rows, _ = _rows(answers, parsed, prompts)
    scope = scope or {}
    fam = scope.get("family") or "non_branded"
    rows = [r for r in rows if r["family"] == fam]
    if scope.get("intent_ids"):
        rows = [r for r in rows if r["intent"] in scope["intent_ids"]]
    if scope.get("engines"):
        rows = [r for r in rows if r["engine"] in scope["engines"]]
    return rows


_FN = {"mention_rate": lambda r: bool(r["p"].get("offer_mentioned")),
       "top3_rate": lambda r: bool(r["p"].get("offer_in_top3")),
       "citation_rate": lambda r: bool(r["p"].get("offer_cited"))}


def _competitor_keys(mi, max_items=10):
    _, _, _, _, _, ents = _inputs(mi)
    el = (ents or {}).get("entities", []) if isinstance(ents, dict) else (ents or [])
    comp = [e for e in el if e.get("type") in ("direct", "indirect")]
    comp.sort(key=lambda e: (-(e.get("n_answers") or 0), e.get("name") or ""))
    out = []
    for e in comp[:max_items]:
        keys = set(e.get("keys") or []) | {ENT.canon(a) for a in e.get("aliases") or []} | {ENT.canon(e.get("name"))}
        out.append((e.get("name"), {k for k in keys if k}))
    return out


def _control(rows, comps):
    """Mean over competitors of the macro mention rate (competitor found by canonical name keys)."""
    vals = []
    for _, keys in comps:
        def f(r, keys=keys):
            for b in r["p"].get("brands") or []:
                if ENT.canon(b.get("name_raw")) in keys or any(ENT.canon(a) in keys for a in b.get("alt_names") or []):
                    return True
            return False
        c, _, _ = _cells(rows, f)
        v = stats.cell_rate(c)
        if v is not None:
            vals.append(v)
    return (sum(vals) / len(vals)) if vals else None


def compare(metrics_inputs_a, metrics_inputs_b, metric="mention_rate", scope=None, B=2000, seed=0,
            treated_prompt_ids=None, control_prompt_ids=None, min_effect=0.10):
    """Difference (b - a) of a binary metric between two measurements on the same frozen prompts.

    metrics_inputs_*: {"answers", "parsed_list", "prompts", "jobs", "offer", "entities"}.
    Without prompt groups: diff over all shared prompts, paired over prompts.
    With treated_prompt_ids and control_prompt_ids: treated difference, control difference and the
    difference-in-differences (did) with an interval; the verdict is then on the did.
    verdict: signal | noise | underpowered (stats.effect_verdict). A difference not larger than the control's
    own movement (control prompts if given, else the competitors' mean mention rate) is noise whatever its
    interval says. verdict_legacy keeps the round-1 words (improved / no detectable change / worse)."""
    if metric not in _FN:
        raise ValueError("compare supports %s" % ", ".join(_FN))
    ra, rb = _scoped_rows(metrics_inputs_a, scope), _scoped_rows(metrics_inputs_b, scope)
    ca, _, _ = _cells(ra, _FN[metric])
    cb, _, _ = _cells(rb, _FN[metric])
    treated = set(treated_prompt_ids) if treated_prompt_ids else None
    control_ids = set(control_prompt_ids) if control_prompt_ids else None
    ca_t = [c for c in ca if treated is None or c["prompt_id"] in treated]
    cb_t = [c for c in cb if treated is None or c["prompt_id"] in treated]
    d = stats.diff_ci(ca_t, cb_t, B=B, seed=seed)
    comps = _competitor_keys(metrics_inputs_a)
    ctrl_a, ctrl_b = _control(ra, comps), _control(rb, comps)
    ctrl_diff = (ctrl_b - ctrl_a) if (ctrl_a is not None and ctrl_b is not None) else None
    drift = bool(ctrl_diff is not None and d["diff"] is not None and abs(ctrl_diff) >= max(0.05, 0.5 * abs(d["diff"]))
                 and (ctrl_diff > 0) == (d["diff"] > 0))
    legacy = stats.verdict(d["ci95"]) if d["n_pairs"] else "not measured"
    notes = []
    pa = {c["prompt_id"] for c in ca_t}
    pb = {c["prompt_id"] for c in cb_t}
    if pa != pb:
        notes.append("prompt sets differ: %d only in a, %d only in b; compared on the %d shared cells"
                     % (len(pa - pb), len(pb - pa), d["n_pairs"]))
    if drift:
        notes.append("competitors moved in the same direction: the change may be engine drift, not the effect")
    mde_v = stats.mde(ca_t) if ca_t else None
    out = {"metric": metric, "scope": scope or {"family": "non_branded"},
           "a": {"value": _r(d["a"]), "cells": len(ca_t), "n": sum(len(c["outcomes"]) for c in ca_t)},
           "b": {"value": _r(d["b"]), "cells": len(cb_t), "n": sum(len(c["outcomes"]) for c in cb_t)},
           "diff": _r(d["diff"]), "ci95": [_r(x) for x in d["ci95"]], "ci_method": d["ci_method"],
           "ci95_runs": [_r(x) for x in d["ci95_runs"]], "ci95_bootstrap": [_r(x) for x in d["ci95_bootstrap"]],
           "n_pairs": d["n_pairs"], "n_prompts": d["n_prompts"], "verdict_legacy": legacy,
           "mde": _r(mde_v),
           "control": {"metric": "competitors_mean_mention_rate", "baseline": _r(ctrl_a), "followup": _r(ctrl_b),
                       "diff": _r(ctrl_diff), "n_competitors": len(comps), "drift_warning": drift}}
    effect, effect_ci, n_p, floor = d["diff"], d["ci95"], d["n_prompts"], ctrl_diff
    if treated is not None and control_ids is not None:
        did = stats.did_ci(ca, cb, treated, control_ids)
        out["treated"] = {"diff": _r(did["treated"]["diff"]), "ci95": [_r(x) for x in did["treated"].get("ci95", [None, None])],
                          "n_prompts": did["treated"]["n_prompts"], "prompt_ids": sorted(treated)}
        out["control_prompts"] = {"diff": _r(did["control"]["diff"]),
                                  "ci95": [_r(x) for x in did["control"].get("ci95", [None, None])],
                                  "n_prompts": did["control"]["n_prompts"], "prompt_ids": sorted(control_ids)}
        out["did"] = {"diff": _r(did["diff"]), "ci95": [_r(x) for x in did["ci95"]], "ci_method": did["ci_method"]}
        effect, effect_ci = did["diff"], did["ci95"]
        n_p = min(did["treated"]["n_prompts"], did["control"]["n_prompts"])
        out["control_diff"] = out["control_prompts"]["diff"]
        # noise floor: the control prompts' own movement; a did not larger than it is noise
        floor = abs(did["control"]["diff"]) if did["control"]["diff"] is not None else None
        if did["control"]["n_prompts"] < 2:
            notes.append("fewer than 2 control prompts: control movement not estimable")
    else:
        out["control_diff"] = _r(ctrl_diff)
    v, why = stats.effect_verdict(effect, effect_ci, noise_floor=floor, n_prompts=n_p, mde_value=mde_v,
                                  min_effect=min_effect)
    out["verdict"] = v
    out["verdict_reason"] = why
    out["effect"] = {"diff": _r(effect), "ci95": [_r(x) for x in effect_ci], "basis": "did" if "did" in out else "diff",
                     "noise_floor": _r(abs(floor)) if floor is not None else None}
    out["power"] = stats.planned_power(ca_t, min_effect) if ca_t else None
    out["note"] = "; ".join(notes)
    return out


# ------------------------------------------------------------------------------ verifiable measurement (F8, 13.12)
# Fedor's "verifiable measurement" mode as one block: funnel of denominators from the plan, named and recommended
# per engine with prompt-clustered intervals, question types (branded apart), confirmed alternatives, stability,
# the click path behind each headline number and the gate summary. Built only when the measurement folder holds a
# plan_version.json (measurements made through the gates); older measurements (SAII) are untouched.

ENGINE_LABEL = {"claude-cli": "Claude", "gemini": "Gemini", "claude-cli-websearch": "Claude"}
VERDICT_TEXT_RU = {"ok": "данных достаточно", "wide": "недостаточно данных (интервал шире порога)",
                   "not_enough_data": "недостаточно данных"}
VERDICT_TEXT_EN = {"ok": "enough data", "wide": "not enough data (interval wider than the threshold)",
                   "not_enough_data": "not enough data"}
GATE_PROVENANCE_RU = ("Записи шагов подтверждения (офферы и альтернативы, одобрение плана v1) восстановлены после "
                      "сбоя 13.12: папку проекта удалили в 14:02 и восстановили; хеш плана перепроверить нельзя, "
                      "потому что текст одного вопроса ({lost}) утерян.")
GATE_PROVENANCE_EN = ("The gate records (offers and alternatives confirmed, plan v1 approved) were restored after an "
                      "incident on 13.12: the project folder was deleted at 14:02 and restored; the plan hash cannot "
                      "be re-verified because the text of one question ({lost}) is lost.")
FAILED_SENTENCE_RU = ("Часть запланированных ответов не получена (ошибка сбора, незавершённая попытка или потеря при "
                      "сбое); такие ответы не входят ни в один знаменатель и показаны только в воронке.")
FAILED_SENTENCE_EN = ("Some planned answers were not received (collection error, unfinished attempt or lost in the "
                      "incident); they enter no denominator and appear only in the funnel.")
_REJECT_REASON_RU = {"js": "страница альтернативы не читается (текст подгружается скриптом), оффер не проверен",
                     "not_fetched": "страница альтернативы не открылась, оффер не проверен",
                     "capacity": "вместимость на странице не указана: замена для 6-8 человек не подтверждена",
                     "other": "отклонена на шаге подтверждения"}


def _verdict_texts(metric):
    if isinstance(metric, dict) and metric.get("verdict"):
        metric["verdict_text"] = VERDICT_TEXT_RU.get(metric["verdict"], metric["verdict"])
        metric["verdict_text_en"] = VERDICT_TEXT_EN.get(metric["verdict"], metric["verdict"])
    return metric


def _vc_metric(rows, fn, name, weights=None, seed=0):
    c, num, den = _cells(rows, fn, weights)
    met = binary_metric(c, num, den, seed)
    add_verdict(met, name)
    met["denominator"] = "%d ответов (%d вопросов)" % (met.get("n") or 0, met.get("n_prompts") or 0)
    return _verdict_texts(met)


def _alt_reason(a):
    note = " ".join(str(a.get(k) or "") for k in ("note", "decision_note")).lower()
    oid = str(a.get("offer_id") or "")
    num = oid.split("-")[-1]
    dn = str(a.get("decision_note") or "")
    if "javascript" in str(a.get("note") or "").lower():
        return "js"
    if "not fetched" in str(a.get("note") or "").lower():
        return "not_fetched"
    if "capacity" in dn.lower() and ("(%s)" % num in dn or ",%s" % num in dn or "%s," % num in dn):
        return "capacity"
    return "other" if note else "other"


def _queue_counts(queue):
    c = (queue or {}).get("counts") or {}
    held = list(((queue or {}).get("resumed") or {}).get("held_back") or [])
    return c, held


def verifiable_case(rows_usable, answers, disk_failed, prompts, facts, measurement_dir, queue=None,
                    weights=None, seed=0):
    """metrics["verifiable"]: see the block comment above. None when the folder has no plan_version.json."""
    md = Path(measurement_dir) if measurement_dir else None
    if md is None or not (md / "plan_version.json").exists():
        return None
    pv = _read_json(md / "plan_version.json") or {}
    queue = queue if isinstance(queue, dict) else (_read_json(md / "queue.json") or {})
    alts_doc = _read_json(md / "alternatives.json") or {}
    pr_doc = _read_json(md / "prompts.json") or {}
    plist = {p.get("id"): p for p in _prompt_list(prompts)}
    facts = facts or {}
    per_all = (facts.get("per_answer") or {})
    labelled = set(facts.get("answers_labelled") or per_all.keys())
    facts_list = facts.get("facts") or []
    engines = sorted({a.get("engine") for a in list(answers or []) + list(disk_failed or []) if a.get("engine")}
                     | set(pv.get("engines") or []))
    main = [r for r in rows_usable if r["slice"] == MAIN_SLICE]
    base = [r for r in main if r["set"] == "base"]
    nb = [r for r in base if r["family"] == "non_branded" and not r["branded"]]
    per_offer = _per_answer(facts, "offer")
    alts = [a for a in alts_doc.get("alternatives") or [] if a.get("offer_id")]
    conf_ids = [a["offer_id"] for a in alts if a.get("status") == "confirmed"]

    # ---- funnel of denominators
    counts, held = _queue_counts(queue)
    on_disk = list(answers or []) + list(disk_failed or [])
    disk_ids = {a.get("answer_id") for a in on_disk}

    def names_any(aid, row=None):
        if aid in labelled:
            return True
        return bool(row and row["p"].get("offer_mentioned"))
    row_by_aid = {r["aid"]: r for r in main}

    def fun(eng=None):
        ans = [a for a in on_disk if eng is None or a.get("engine") == eng]
        st = [answer_status(a) for a in ans]
        if eng is None:
            planned = counts.get("planned")
        else:
            planned = ((counts.get("by_engine") or {}).get(eng) or {}).get("planned")
        planned = planned if isinstance(planned, int) else (pv.get("expected") or {}).get("calls_total") \
            if eng is None else planned
        lost = [h for h in held if h not in disk_ids and (eng is None or h.startswith("a-%s-" % eng))]
        d = {"planned": planned, "received": len(ans), "answered": sum(1 for s in st if s in USABLE),
             "collection_error": sum(1 for s in st if s == "collection_error"),
             "no_ai_block": sum(1 for s in st if s == "no_ai_block"),
             "not_finished": sum(1 for s in st if s == "not_finished"),
             "lost_in_incident": len(lost)}
        usable_ids = [a.get("answer_id") for a, s in zip(ans, st) if s in USABLE]
        named = [x for x in usable_ids if names_any(x, row_by_aid.get(x))]
        d["names_offer_or_confirmed_alternative"] = len(named)
        d["labelled"] = sum(1 for x in named if x in labelled)
        d["not_labelled"] = d["names_offer_or_confirmed_alternative"] - d["labelled"]
        d["labelled_coverage"] = _r(d["labelled"] / len(named)) if named else None
        d["disputed_facts"] = sum(1 for f in facts_list if f.get("answer_id") in set(usable_ids)
                                  and (f.get("validation") or {}).get("status") == "disputed")
        d["answers_offer_disputed"] = sum(1 for x in usable_ids if (per_offer.get(x) or {}).get("valid") is False)
        other = (planned - d["received"] - d["lost_in_incident"]) if isinstance(planned, int) else None
        d["missing_other"] = other
        d["adds_up"] = bool(isinstance(planned, int) and other == 0
                            and d["received"] == d["answered"] + d["collection_error"] + d["no_ai_block"]
                            + d["not_finished"])
        return d
    funnel_v = {"overall": fun(), "by_engine": {e: fun(e) for e in engines}}
    o = funnel_v["overall"]
    funnel_v["sentence"] = (
        "Запланировано %s вызовов движков; получено %d файлов ответов; из них %d с ответом, %d с ошибкой сбора, "
        "%d незавершённых; %d потеряны при сбое и заново не запрашивались. Ответов, где назван оффер или "
        "подтверждённая альтернатива: %d; размечено %d из %d (не размечено %d); спорных фактов %d, они вынесены "
        "в очередь проверки и не входят в знаменатель."
        % (o["planned"], o["received"], o["answered"], o["collection_error"], o["not_finished"],
           o["lost_in_incident"], o["names_offer_or_confirmed_alternative"], o["labelled"],
           o["names_offer_or_confirmed_alternative"], o["not_labelled"], o["disputed_facts"]))
    funnel_v["failed_sentence"] = FAILED_SENTENCE_RU
    funnel_v["failed_sentence_en"] = FAILED_SENTENCE_EN

    # ---- per engine: named and recommended (non-branded base, prompt-clustered intervals)
    keep, excl = _role_rows(nb, per_offer)

    def named_fn(r):
        return bool(r["p"].get("offer_mentioned"))

    def rec_fn(r):
        return _role(per_offer.get(r["aid"])) == "recommended"
    headline = {}
    for e in engines:
        rs = [r for r in nb if r["engine"] == e]
        ks = [r for r in keep if r["engine"] == e]
        hn = _vc_metric(rs, named_fn, "mention_rate", weights, seed)
        hr = _vc_metric(ks, rec_fn, "recommendation_rate", weights, seed)
        hr["excluded_ids"] = sorted(x for x in excl if x in {r["aid"] for r in rs})
        headline[e] = {"named": hn, "recommended": hr}
    headline_sent = []
    for e, h in headline.items():
        n, r = h["named"], h["recommended"]
        if not n.get("n"):
            headline_sent.append("%s: ответов на небрендовые вопросы нет." % ENGINE_LABEL.get(e, e))
            continue
        headline_sent.append(
            "%s называет оффер в %d из %d ответов на небрендовые вопросы (95%% ДИ %s-%s%%, по вопросам), "
            "рекомендует в %d из %d (95%% ДИ %s-%s%%); %s."
            % (ENGINE_LABEL.get(e, e), n["k"], n["n"], _pc(n["ci95"][0]), _pc(n["ci95"][1]), r.get("k") or 0, r.get("n") or 0,
               _pc((r.get("ci95") or [None])[0]), _pc((r.get("ci95") or [None, None])[1]), n["verdict_text"]))

    # ---- question types (branded types apart, never in the non-branded headline)
    qtypes = {}
    for qt, rs in sorted(_by(base, "qtype").items(), key=lambda x: str(x[0])):
        branded = any(r["branded"] for r in rs)
        d = {"branded": branded, "in_headline": not branded, "n_prompts": len({r["pid"] for r in rs}),
             "n_answers": len(rs), "by_engine": {}}
        for e in engines:
            ers = [r for r in rs if r["engine"] == e]
            if not ers:
                continue
            k2, _ = _role_rows(ers, per_offer)
            d["by_engine"][e] = {"named": _vc_metric(ers, named_fn, "mention_rate", None, seed),
                                 "recommended": _vc_metric(k2, rec_fn, "recommendation_rate", None, seed)}
        if branded:
            d["note"] = "брендовый тип: оффер назван в самом вопросе; в небрендовый заголовок не входит"
        qtypes[str(qt)] = d

    # ---- confirmed alternatives: share of non-branded base answers naming each, per engine (valid facts)
    def alt_state(aid, oid):
        e = (per_all.get(aid) or {}).get(oid)
        if not e:
            return False
        if e.get("valid") is False:
            return None  # disputed: out of the denominator
        return bool(e.get("mentioned", True))
    alt_out = {"confirmed": [], "rejected_or_unverified": []}
    for a in alts:
        if a.get("status") == "confirmed":
            row = {"offer_id": a["offer_id"], "name": a.get("short_name") or a.get("name"), "url": a.get("url"),
                   "by_engine": {}}
            for e in engines:
                rs = [r for r in nb if r["engine"] == e]
                row["by_engine"][e] = _vc_metric(rs, lambda r, oid=a["offer_id"]: alt_state(r["aid"], oid),
                                                 "mention_rate", None, seed)
            alt_out["confirmed"].append(row)
        else:
            why = _alt_reason(a)
            alt_out["rejected_or_unverified"].append({"offer_id": a["offer_id"], "name": a.get("short_name") or
                                                      a.get("name"), "status": a.get("status"),
                                                      "verified": bool(a.get("verified")),
                                                      "reason": _REJECT_REASON_RU[why], "reason_code": why})
    alt_out["note"] = ("доля небрендовых базовых ответов движка, где альтернатива названа по проверенному факту; "
                       "ответ со спорным фактом об этой альтернативе выходит из её знаменателя; брендовые вопросы "
                       "называют альтернативу в самом вопросе и сюда не входят")

    # ---- stability: the stability set's questions, every answer of them (base + stability), per engine
    stab_ids = list((pv.get("stability") or {}).get("prompt_ids") or [])
    cells = []
    for pid in stab_ids:
        for e in engines:
            rs = [r for r in main if r["pid"] == pid and r["engine"] == e]
            if not rs:
                cells.append({"prompt_id": pid, "engine": e, "answers": 0, "named": 0, "recommended": 0,
                              "note": "нет ответов"})
                continue
            nm = sum(1 for r in rs if named_fn(r))
            rc = sum(1 for r in rs if rec_fn(r))
            cells.append({"prompt_id": pid, "engine": e, "answers": len(rs), "named": nm, "recommended": rc,
                          "flip": 0 < nm < len(rs), "answer_ids": sorted(r["aid"] for r in rs)})
    with_ans = [c for c in cells if c["answers"] >= 2]
    stab = {"prompt_ids": stab_ids, "cells": cells,
            "cells_with_flip": sum(1 for c in with_ans if c["flip"]), "cells_compared": len(with_ans),
            "note": "в каждой клетке (вопрос × движок) все ответы: 2 базовых и 2 дополнительных повтора; «перескок» = "
                    "оффер назван в части ответов, но не во всех"}
    stab["sentence"] = ("Устойчивость: %d из %d клеток (вопрос × движок) меняют ответ «назван / не назван» между "
                        "повторами; по %d клеткам вывод об устойчивости не делать (недостаточно данных)."
                        % (stab["cells_with_flip"], stab["cells_compared"], stab["cells_compared"]))

    # ---- click path: every answer behind the headline numerators
    fact_by_answer = {}
    for f in facts_list:
        if f.get("offer_id") == "offer" and (f.get("validation") or {}).get("status") == "valid":
            fact_by_answer.setdefault(f["answer_id"], []).append(f)
    clicks = []
    for e, h in headline.items():
        for metric_name, ids in (("named", h["named"].get("num_ids") or []),
                                 ("recommended", h["recommended"].get("num_ids") or [])):
            for i, aid in enumerate(ids, 1):
                r = row_by_aid.get(aid)
                fs = fact_by_answer.get(aid) or []
                pick = next((f for f in fs if f.get("kind") == ("recommendation" if metric_name == "recommended"
                                                                 else "mention")), fs[0] if fs else None)
                a = (r or {}).get("a") or {}
                clicks.append({"number": "%s.%s" % (e, metric_name), "n": i, "engine": e, "answer_id": aid,
                               "prompt_id": (r or {}).get("pid"),
                               "question": (plist.get((r or {}).get("pid")) or {}).get("text") or a.get("prompt_text"),
                               "phrase": (pick or {}).get("phrase"), "span": (pick or {}).get("span"),
                               "links": list((pick or {}).get("cited_urls") or [])
                               or [c.get("url") if isinstance(c, dict) else c for c in a.get("citations") or []][:5],
                               "phrase_source": "facts.json (valid)" if pick else "parser only: no valid fact"})

    # ---- gate summary
    restored = any(isinstance(x, dict) and x.get("restored") for x in
                   [pv, _read_json(md / "confirmation.json"), _read_json(md / "gates.json")]) \
        or any(isinstance(x, dict) and x.get("restored") for x in (_read_json(md / "approvals.json") or []))
    lost_p = list(((pr_doc.get("restored") or {}).get("missing_prompt_ids")) or [])
    conf = _read_json(md / "confirmation.json") or {}
    appr = next((x for x in (_read_json(md / "approvals.json") or []) if isinstance(x, dict)
                 and x.get("content_hash") == pv.get("content_hash")), None)
    gates_v = {"confirmation": {"by": conf.get("confirmed_by"), "at": conf.get("confirmed_at"),
                                "mode": conf.get("mode"), "mode_label": conf.get("mode_label")},
               "approval": {"by": (appr or {}).get("approved_by"), "at": (appr or {}).get("approved_at"),
                            "mode": (appr or {}).get("mode"), "plan_version": pv.get("version"),
                            "content_hash": (pv.get("content_hash") or "")[:12]},
               "restored": bool(restored), "lost_prompt_ids": lost_p,
               "hash_reverifiable": not lost_p}
    if restored:
        gates_v["provenance_sentence"] = GATE_PROVENANCE_RU.format(lost=", ".join(lost_p) or "нет")
        gates_v["provenance_sentence_en"] = GATE_PROVENANCE_EN.format(lost=", ".join(lost_p) or "none")
    gates_v["sentence"] = ("Офферы и альтернативы подтверждены (%s, режим «%s»), план v%s одобрен до сбора ответов (%s). "
                           % (conf.get("confirmed_at") or "—", conf.get("mode_label") or conf.get("mode") or "—",
                              pv.get("version"), (appr or {}).get("approved_at") or "—")
                           + (gates_v.get("provenance_sentence") or ""))

    verdicts = [h[k].get("verdict") for h in headline.values() for k in ("named", "recommended")]
    small = sum(1 for v in verdicts if v != "ok")
    return {"source": "plan_version.json + queue.json + facts.json", "funnel": funnel_v,
            "headline": headline, "headline_sentences": headline_sent, "by_question_type": qtypes,
            "alternatives": alt_out, "stability": stab, "click_path": clicks, "gates": gates_v,
            "verdict_summary": ("%d из %d заголовочных чисел: недостаточно данных; выборка мала, выводов по ним не "
                                "делать." % (small, len(verdicts))),
            "verdict_rule": VERDICT_RULE["text"]}


def _pc(x):
    return "н/д" if x is None else "%d" % round(100 * float(x))
