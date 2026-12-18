"""Sequential sampling plan and stopping rule (DESIGN section 6). Deterministic, no model calls.

Pilot: pilot_reps on every cell (prompt x engine). Then, for non_branded cells only, one more repetition
at a time to the cells with the largest expected variance reduction p~(1-p~)/(n(n+1)), p~ Jeffreys
smoothed ((k+0.5)/(n+1)). Stop when the run-level 95% half-width of the macro mention rate over the
non_branded cells is <= target_halfwidth, or the budget is used, or every adaptive cell is at max_reps.
comparison and brand_probe cells get the pilot repetitions only.

Default max_reps is 3 (round 2): extra budget belongs to new paraphrases, sized by plan_main_run() from the
pilot's variance components (n_eff = k*m / (1 + (m-1)*ICC), R4 table 5).
"""
import math

from . import stats

RULE_TEXT = ("pilot {pilot} reps per cell; then non_branded cells get +1 rep in batches to the cells with "
             "the largest p~(1-p~)/(n(n+1)) (Jeffreys p~); stop when the run-level 95% half-width of the "
             "macro mention rate <= {target} ({method}), or budget {budget} calls used, or all adaptive "
             "cells at max_reps={max_reps}. The rule looks only at interval width, budget and max reps, never "
             "at the value of the estimate. Further budget goes to new paraphrases (more prompts, "
             "sampling.plan_main_run), not to more repeats: at a fixed budget width beats depth (R4 table 5)")

FAMILY_ORDER = {"non_branded": 0, "comparison": 1, "brand_probe": 2}


def _prompt_list(prompts):
    if isinstance(prompts, dict):
        prompts = prompts.get("prompts", [])
    out = []
    for p in prompts or []:
        if isinstance(p, str):
            out.append({"id": p, "family": "non_branded"})
        else:
            out.append({"id": p.get("id") or p.get("prompt_id"), "family": p.get("family") or "non_branded"})
    return out


def make_plan(prompts, engines, budget_calls, pilot_reps=2, max_reps=3, target_halfwidth=0.10,
              batch_size=None, run_method=None):
    plist = _prompt_list(prompts)
    engines = list(engines)
    cells = []
    for p in sorted(plist, key=lambda x: FAMILY_ORDER.get(x["family"], 3)):
        for e in engines:
            cells.append({"prompt_id": p["id"], "engine": e, "reps_done": 0, "family": p["family"],
                          "adaptive": p["family"] == "non_branded", "reps_target": pilot_reps, "skipped": False})
    notes = []
    budget_calls = int(budget_calls)
    n = len(cells)
    pilot_eff = pilot_reps
    if n and budget_calls < n * pilot_reps:
        pilot_eff = max(1, budget_calls // n) if budget_calls >= n else 1
        notes.append("budget %d < pilot cost %d: pilot reduced to %d rep(s) per cell" % (budget_calls, n * pilot_reps, pilot_eff))
        for c in cells:
            c["reps_target"] = pilot_eff
        if budget_calls < n:
            for c in cells[budget_calls:]:
                c["skipped"] = True
            notes.append("budget %d < number of cells %d: %d cell(s) skipped (brand_probe, then comparison first)"
                         % (budget_calls, n, n - budget_calls))
    method = run_method or stats.DEFAULT_METHOD["run"]
    return {"engines": engines, "budget_calls": budget_calls, "pilot_reps": pilot_reps,
            "pilot_reps_effective": pilot_eff, "max_reps": max_reps, "target_halfwidth": target_halfwidth,
            "batch_size": batch_size, "run_method": method,
            "cells": cells, "calls_made": 0, "stop_reason": None, "history": [], "last_halfwidth": None,
            "rule": RULE_TEXT.format(pilot=pilot_reps, target=target_halfwidth, method=method,
                                     budget=budget_calls, max_reps=max_reps),
            "notes": notes}


def _outcomes_for(outcomes, pid, eng):
    if not outcomes:
        return []
    for key in ((pid, eng), "%s|%s" % (pid, eng)):
        if key in outcomes:
            return list(outcomes[key])
    sub = outcomes.get(pid) if isinstance(outcomes.get(pid, None), dict) else None
    if sub and eng in sub:
        return list(sub[eng])
    return []


def adaptive_cells(plan, outcomes):
    return [{"prompt_id": c["prompt_id"], "engine": c["engine"],
             "outcomes": _outcomes_for(outcomes, c["prompt_id"], c["engine"])}
            for c in plan["cells"] if c["adaptive"] and not c["skipped"]]


def current_halfwidth(plan, outcomes):
    cells = [c for c in adaptive_cells(plan, outcomes) if c["outcomes"]]
    if not cells:
        return None
    lo, hi, _ = stats.run_interval(cells, method=plan.get("run_method"))
    return (hi - lo) / 2


def next_batch(plan, outcomes):
    """Return the next list of (prompt_id, engine) calls; [] means stop (plan["stop_reason"] is set).

    outcomes: {(prompt_id, engine): [0|1, ...]} (also accepts "pid|engine" keys or {pid: {engine: [...]}}).
    The plan is updated in place (reps_done, calls_made, history, stop_reason, last_halfwidth)."""
    total = 0
    for c in plan["cells"]:
        c["reps_done"] = len(_outcomes_for(outcomes, c["prompt_id"], c["engine"]))
        total += c["reps_done"]
    plan["calls_made"] = total
    if plan.get("stop_reason"):
        return []
    remaining = plan["budget_calls"] - total
    rnd = len(plan["history"]) + 1

    # 1) pilot (and fixed reps of comparison / brand_probe)
    batch = []
    for c in plan["cells"]:
        if c["skipped"]:
            continue
        missing = max(0, c["reps_target"] - c["reps_done"])
        if missing and c.get("pilot_tries", 0) >= 1:
            # handed out once already and still missing (engine errors): do not block the adaptive phase
            c["unavailable"] = c["reps_done"] == 0
            continue
        if missing:
            c["pilot_tries"] = c.get("pilot_tries", 0) + 1
        for _ in range(missing):
            batch.append((c["prompt_id"], c["engine"]))
    if batch:
        if remaining <= 0:
            plan["stop_reason"] = "budget"
            return []
        batch = batch[:remaining]
        plan["history"].append({"round": rnd, "phase": "pilot", "cells": [list(b) for b in batch]})
        return batch

    # 2) adaptive phase
    hw = current_halfwidth(plan, outcomes)
    plan["last_halfwidth"] = hw
    if hw is not None and hw <= plan["target_halfwidth"]:
        plan["stop_reason"] = "target_reached"
        return []
    if remaining <= 0:
        plan["stop_reason"] = "budget"
        return []
    elig = []
    for i, c in enumerate(plan["cells"]):
        if c["adaptive"] and not c["skipped"] and not c.get("unavailable") and c["reps_done"] < plan["max_reps"]:
            o = _outcomes_for(outcomes, c["prompt_id"], c["engine"])
            n = len(o)
            pj = (sum(o) + 0.5) / (n + 1)
            score = pj * (1 - pj) / (n * (n + 1)) if n else float("inf")
            elig.append((-score, i, c))
    if not elig:
        plan["stop_reason"] = "max_reps"
        return []
    elig.sort(key=lambda x: (x[0], x[1]))
    n_adapt = sum(1 for c in plan["cells"] if c["adaptive"] and not c["skipped"])
    size = plan.get("batch_size") or max(1, math.ceil(n_adapt / 4))
    size = min(size, remaining, len(elig))
    batch = [(c["prompt_id"], c["engine"]) for _, _, c in elig[:size]]
    plan["history"].append({"round": rnd, "phase": "adaptive", "halfwidth": hw, "cells": [list(b) for b in batch]})
    return batch


def run_plan(plan, outcome_fn):
    """Convenience loop for simulations and the mock engine: outcome_fn(prompt_id, engine, rep) -> 0|1."""
    outcomes = {}
    while True:
        batch = next_batch(plan, outcomes)
        if not batch:
            return outcomes
        for pid, eng in batch:
            o = outcomes.setdefault((pid, eng), [])
            o.append(int(outcome_fn(pid, eng, len(o) + 1)))


def plan_main_run(cells, engines, budget_calls, target_halfwidth=0.10, reps_options=(2, 3)):
    """Size the main run from the pilot: how many prompts at how many runs each, for budget_calls calls.

    cells: pilot cells [{"prompt_id","engine","outcomes"}] (or a variance_components dict).
    engines: list of engines or their number. Options cover reps_options (recommended set) plus deeper
    designs (4, 6, 10 reps) for contrast. The recommendation is the reps option with the smallest expected
    prompt-level half-width (ties -> fewer reps, i.e. more prompts)."""
    vc = cells if isinstance(cells, dict) and "within_prompt_var" in cells else stats.variance_components(cells)
    E = engines if isinstance(engines, int) else len(list(engines))
    E = max(1, E)
    pilot_P = vc.get("n_prompts", 0) or 0
    budget_calls = int(budget_calls)
    reps_all = sorted(set(int(m) for m in reps_options) | {4, 6, 10})
    options = []
    for m in reps_all:
        k = budget_calls // (m * E)
        if k < 2:
            continue
        options.append({"prompts": k, "reps": m, "engines": E, "calls": k * m * E,
                        "new_prompts": max(0, k - pilot_P), "in_reps_options": m in reps_options,
                        "design_effect": round(1 + (m - 1) * vc["icc"], 3),
                        "effective_n": round(k * m * E / (1 + (m - 1) * vc["icc"]), 1),
                        "expected_halfwidth": round(stats.expected_halfwidth(vc, k, m, E, "prompt"), 4),
                        "expected_halfwidth_runs": round(stats.expected_halfwidth(vc, k, m, E, "run"), 4)})
    cand = [o for o in options if o["in_reps_options"]] or options
    rec = None
    if cand:
        rec = dict(min(cand, key=lambda o: (o["expected_halfwidth"], o["reps"])))
        rec["meets_target"] = rec["expected_halfwidth"] <= target_halfwidth
    # calls needed to reach the target with the recommended reps
    for_target = None
    m_rec = rec["reps"] if rec else min(reps_options)
    for k in range(2, 2001):
        if stats.expected_halfwidth(vc, k, m_rec, E, "prompt") <= target_halfwidth:
            for_target = {"prompts": k, "reps": m_rec, "calls": k * m_rec * E, "new_prompts": max(0, k - pilot_P)}
            break
    s2p, s2pe, s2w = vc["between_prompt_var"], vc["engine_prompt_var"], vc["within_prompt_var"]
    deep = [o for o in options if not o["in_reps_options"]]
    if rec is None:
        reason = "бюджета %d вызовов не хватает даже на 2 промпта по %d прогона" % (budget_calls, min(reps_options))
    else:
        dom = "между промптами" if (s2p + s2pe) >= s2w else "внутри промпта"
        reason = ("ICC пилота %.2f (дисперсия между промптами %.3f, внутри промпта %.3f; больше %s). "
                  "При фиксированном бюджете ожидаемая ширина растёт с числом повторов на промпт, поэтому "
                  "рекомендуется ширина: %d промптов по %d прогона (%d новых перефразов к %d пилотным), "
                  "ожидаемая полуширина ±%.3f%s."
                  % (vc["icc"], s2p + s2pe, s2w, dom, rec["prompts"], rec["reps"], rec["new_prompts"], pilot_P,
                     rec["expected_halfwidth"],
                     "" if not deep else "; для сравнения глубина %d×%d дала бы ±%.3f" % (
                         deep[-1]["prompts"], deep[-1]["reps"], deep[-1]["expected_halfwidth"])))
        if s2p + s2pe == 0 and s2w > 0:
            reason += " Различий между промптами в пилоте не видно: ширина и глубина почти равноценны."
        if not rec["meets_target"] and for_target:
            reason += " Цель ±%.2f требует около %d вызовов." % (target_halfwidth, for_target["calls"])
    return {"icc": vc["icc"], "between_prompt_var": s2p, "engine_prompt_var": s2pe, "within_prompt_var": s2w,
            "pilot_prompts": pilot_P, "engines": E, "budget_calls": budget_calls,
            "target_halfwidth": target_halfwidth, "options": options, "recommended": rec,
            "calls_for_target": for_target, "reason": reason}


# --------------------------------------------------------------------------- plan presets (DESIGN 12.8, D2 13.12)

QUESTION_TYPES = ("open_search", "ranking", "comparison", "condition", "single_choice", "purchase")
NON_BRANDED_TYPES = ("open_search", "ranking", "condition", "purchase")


def _split(n, keys):
    base, rest = divmod(int(n), len(keys))
    return {k: base + (1 if i < rest else 0) for i, k in enumerate(keys)}


def width_first(cells=None, engines=2, budget_calls=160, target_halfwidth=0.10, stability_share=0.1,
                stability_extra_reps=2, types=NON_BRANDED_TYPES):
    """Preset "width_first" (default): many questions at 2 base repeats, sized by plan_main_run from the pilot
    cells (or a variance_components dict; without a pilot an ICC of 0.7 is assumed, as measured for SAII);
    about stability_share of the budget goes to a stability set (a few questions with extra repeats).
    Returns {preset, prompts_per_type, prompts, base_reps, stability {prompts, extra_reps}, calls_base,
    calls_stability, calls_total, engines, sizing}."""
    E = engines if isinstance(engines, int) else len(list(engines))
    E = max(1, E)
    vc = cells
    if cells is None:
        vc = {"between_prompt_var": 0.0, "engine_prompt_var": 0.13, "within_prompt_var": 0.058, "icc": 0.7,
              "n_prompts": 0, "mean": 0.2, "n_answers": 100}
    stab_budget = int(budget_calls * stability_share)
    base_budget = int(budget_calls) - stab_budget
    sz = plan_main_run(vc, E, max(base_budget, 4 * E), target_halfwidth=target_halfwidth, reps_options=(2,))
    rec = sz.get("recommended") or {"prompts": max(2, base_budget // (2 * E)), "reps": 2}
    P = int(rec["prompts"])
    sp = max(1, stab_budget // (stability_extra_reps * E)) if stab_budget else 0
    out = {"preset": "width_first", "engines": E, "prompts": P, "prompts_per_type": _split(P, list(types)),
           "base_reps": 2, "stability": {"prompts": min(sp, P), "extra_reps": stability_extra_reps},
           "calls_base": P * 2 * E, "calls_stability": min(sp, P) * stability_extra_reps * E,
           "sizing": {k: sz.get(k) for k in ("icc", "reason", "recommended", "calls_for_target")}}
    out["calls_total"] = out["calls_base"] + out["calls_stability"]
    return out


def fedor_full(engines=3, types=QUESTION_TYPES, prompts_per_type=16, base_reps=3, stability_prompts=12,
               stability_extra_reps=3):
    """Preset "fedor_full" (DESIGN 12.8): 864 base and 108 extra positions on 3 engines. Reconstruction (the
    schema does not decompose the numbers; question P11 in DECISIONS.md): 3 engines x 6 types x 16 questions x
    3 repeats = 864 and 3 engines x 12 questions x 3 extra repeats = 108. All parameters are open."""
    E = engines if isinstance(engines, int) else len(list(engines))
    P = prompts_per_type * len(types)
    out = {"preset": "fedor_full", "engines": E, "prompts": P,
           "prompts_per_type": {t: prompts_per_type for t in types}, "base_reps": base_reps,
           "stability": {"prompts": stability_prompts, "extra_reps": stability_extra_reps},
           "calls_base": E * P * base_reps, "calls_stability": E * stability_prompts * stability_extra_reps,
           "branded_types": [t for t in types if t in ("comparison", "single_choice")],
           "note": "реконструкция 864 + 108; брендовые типы (comparison, single_choice) в небрендовый заголовок не входят"}
    out["calls_total"] = out["calls_base"] + out["calls_stability"]
    return out


PRESETS = {"width_first": width_first, "fedor_full": fedor_full}
