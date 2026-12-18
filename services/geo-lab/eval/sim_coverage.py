"""Model-free coverage simulation for GEO Lab intervals and the sequential stopping rule.

Plain Bernoulli draws, no engine. For each scenario (true mention probabilities per prompt and engine)
and number of prompts, N simulated measurements are run through geolab.sampling (pilot 2, max 6,
target half-width 0.10, budget = cells * max_reps) and every interval method of geolab.stats is scored:
  run-level coverage    target: mean of the fixed p over the measured cells
  prompt-level coverage target: population mean of the scenario
Also: mean width, bias of the macro estimator and of the naive pooled proportion under the adaptive
allocation, mean calls of the stopping rule and the calls of the cheapest fixed design (same reps on every
cell) whose mean run-level half-width is at most the adaptive one.

Usage (from geo-lab/):  python3 eval/sim_coverage.py [--n 1000] [--boot-b 200] [--out eval]
Writes eval/sim_coverage.json and eval/sim_coverage.md.
"""
import argparse
import json
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from geolab import sampling, stats  # noqa: E402

ENGINES = ["e1", "e2"]


def _bimodal(rng):
    a, b = (8, 2) if rng.random() < 0.35 else (1, 19)
    return [rng.betavariate(a, b) for _ in ENGINES]


def _uniform(rng):
    u = rng.random()
    return [min(1.0, max(0.0, u + rng.uniform(-0.2, 0.2))) for _ in ENGINES]


def _zero(rng):
    return [0.0 for _ in ENGINES]


def _rare(rng):
    if rng.random() < 0.15:
        return [rng.betavariate(2, 8) for _ in ENGINES]
    return [0.0 for _ in ENGINES]


def _high(rng):
    return [rng.betavariate(18, 2) for _ in ENGINES]


SCENARIOS = {
    # name: (generator, analytic population mean, description)
    "bimodal": (_bimodal, 0.35 * 0.8 + 0.65 * 0.05, "35% of prompts p~Beta(8,2), else p~Beta(1,19)"),
    "uniform": (_uniform, 0.5, "prompt u~U(0,1), engine p=clip(u+U(-0.2,0.2))"),
    "all_zero": (_zero, 0.0, "p=0 everywhere"),
    "rare": (_rare, 0.15 * 0.2, "15% of prompts p~Beta(2,8), else 0"),
    "all_high": (_high, 0.9, "p~Beta(18,2) everywhere"),
}
PROMPT_COUNTS = [6, 8, 12]
PILOT, MAX_REPS, TARGET = 2, 6, 0.10
FIXED_REPS = list(range(1, 13))


def _mc_population_mean(gen, n=200000, seed=12345):
    rng = random.Random(seed)
    s = 0.0
    for _ in range(n):
        ps = gen(rng)
        s += sum(ps) / len(ps)
    return s / n


def one_measurement(gen, P, rng, boot_b, boot_seed):
    ps = {}
    for i in range(P):
        for e, p in zip(ENGINES, gen(rng)):
            ps[("p%02d" % (i + 1), e)] = p
    prompts = [{"id": "p%02d" % (i + 1), "family": "non_branded"} for i in range(P)]
    budget = P * len(ENGINES) * MAX_REPS
    plan = sampling.make_plan(prompts, ENGINES, budget, PILOT, MAX_REPS, TARGET)
    outcomes = sampling.run_plan(plan, lambda pid, e, r: 1 if rng.random() < ps[(pid, e)] else 0)
    cells = [{"prompt_id": k[0], "engine": k[1], "outcomes": v} for k, v in outcomes.items()]
    truth_run = sum(ps.values()) / len(ps)
    res = {"calls": plan["calls_made"], "stop": plan["stop_reason"], "truth_run": truth_run,
           "macro": stats.cell_rate(cells), "pooled": stats.pooled_rate(cells), "iv": {}}
    for m in stats.RUN_METHODS:
        b = boot_b if m == "run_bootstrap" else 0
        lo, hi, used = stats.run_interval(cells, method=m, B=b or 1, seed=boot_seed)
        res["iv"]["run:" + m] = (lo, hi, used)
    for m in stats.PROMPT_METHODS:
        b = boot_b if m == "prompt_bootstrap" else 0
        lo, hi, used = stats.prompt_interval(cells, method=m, B=b or 1, seed=boot_seed)
        res["iv"]["prompt:" + m] = (lo, hi, used)
    # fixed designs on the same true p: run-level half-width of the default method
    fixed_hw = {}
    for r in FIXED_REPS:
        fc = [{"prompt_id": k[0], "engine": k[1], "outcomes": [1 if rng.random() < p else 0 for _ in range(r)]}
              for k, p in ps.items()]
        lo, hi, _ = stats.run_interval(fc)
        fixed_hw[r] = (hi - lo) / 2
    res["fixed_hw"] = fixed_hw
    return res


def run_scenario(name, P, n_sims, boot_b, seed):
    gen, pop_mean, desc = SCENARIOS[name]
    rng = random.Random(seed)
    acc = {"calls": 0.0, "bias_macro": 0.0, "bias_pooled": 0.0, "stops": {}}
    cov, width, used_methods = {}, {}, {}
    fixed_sum = {r: 0.0 for r in FIXED_REPS}
    adaptive_hw_sum = 0.0
    for i in range(n_sims):
        r = one_measurement(gen, P, rng, boot_b, seed * 100003 + i)
        acc["calls"] += r["calls"]
        acc["bias_macro"] += r["macro"] - r["truth_run"]
        acc["bias_pooled"] += r["pooled"] - r["truth_run"]
        acc["stops"][r["stop"]] = acc["stops"].get(r["stop"], 0) + 1
        for key, (lo, hi, used) in r["iv"].items():
            target = r["truth_run"] if key.startswith("run:") else pop_mean
            hit = lo - 1e-12 <= target <= hi + 1e-12
            cov[key] = cov.get(key, 0) + (1 if hit else 0)
            width[key] = width.get(key, 0.0) + (hi - lo)
            used_methods.setdefault(key, {})
            used_methods[key][used] = used_methods[key].get(used, 0) + 1
        lo, hi, _ = r["iv"]["run:" + stats.DEFAULT_METHOD["run"]]
        adaptive_hw_sum += (hi - lo) / 2
        for k, v in r["fixed_hw"].items():
            fixed_sum[k] += v
    n = float(n_sims)
    adaptive_hw = adaptive_hw_sum / n
    fixed_mean = {k: v / n for k, v in fixed_sum.items()}
    eq = [k for k in FIXED_REPS if fixed_mean[k] <= adaptive_hw + 1e-12]
    eq_reps = eq[0] if eq else None
    cells = P * len(ENGINES)
    return {
        "scenario": name, "description": desc, "prompts": P, "engines": len(ENGINES), "n_sims": n_sims,
        "population_mean": pop_mean,
        "mean_calls_adaptive": acc["calls"] / n,
        "stop_reasons": acc["stops"],
        "adaptive_mean_run_halfwidth": adaptive_hw,
        "fixed_equal_precision_reps": eq_reps,
        "fixed_equal_precision_calls": (eq_reps * cells) if eq_reps else None,
        "fixed_mean_run_halfwidth": {str(k): round(v, 4) for k, v in fixed_mean.items()},
        "bias_macro": acc["bias_macro"] / n, "bias_pooled": acc["bias_pooled"] / n,
        "coverage": {k: v / n for k, v in cov.items()},
        "mean_width": {k: v / n for k, v in width.items()},
        "methods_used": used_methods,
    }


HISTORY = """\
- Design default for the prompt level was the two-stage percentile bootstrap (`prompt_bootstrap`) with a
  Wilson-by-prompts fallback; for the run level a within-cell bootstrap (`run_bootstrap`).
- `run_bootstrap` under-covers badly (about 0.62-0.86 in this grid): with 2-6 reps per cell the plug-in
  variance p(1-p)/n is biased low and is exactly 0 for all-0 / all-1 cells. Rejected.
- First replacement `wilson_runs` (Wilson with an effective n from the unbiased per-cell variance) still
  under-covered in the uniform and bimodal worlds (0.84-0.89 in a 300-run pilot) because the stopping
  rule stops exactly when the noisy variance estimate happens to be small. Rejected as default.
- Now: run level `normal_jeffreys_runs` (normal interval, per-cell variance from the Jeffreys-smoothed
  p~ = (k+0.5)/(n+1), truncated to [0,1]); the stopping rule uses the same interval, so the reported
  half-width is the one the rule checked. Prompt level `wilson_t_prompts` (Wilson interval with
  z = t(P-1) and an effective n from the between-prompt variance; n = all answers when no prompt
  differs). It does not collapse to a point at 0 or 1, unlike the plain t-interval and the bootstrap.
- Remaining limits: with 6 prompts a bimodal world has a 7.5% chance (0.65^6) that no visible prompt
  is drawn at all, which no prompt-level interval built from these data can cover without becoming
  useless; that is the main reason for coverage near 0.91 at P=6. The run-level default is
  conservative (0.93-1.00, widths about 0.19); the cheaper `wilson_runs` would be narrower but misses
  the 0.90 bar. The macro estimator is not exactly unbiased under the adaptive stopping (all_high:
  +0.012 to +0.025, because cells that start 1,1 stop early); the pooled proportion is biased in both
  directions (-0.027 to +0.017 in the bimodal world), so the design choice of the macro estimator
  holds for mixed worlds but not for the all_high world.
"""


WIDTH_DESIGNS = [(12, 6), (36, 2)]
WIDTH_ICCS = [0.3, 0.6]
WIDTH_MEAN = 0.3


def _beta_params(mean, icc):
    """Beta(a, b) with the given mean and ICC = Var(p) / (mean (1 - mean)) = 1 / (a + b + 1)."""
    s = 1.0 / icc - 1.0
    return mean * s, (1 - mean) * s


def run_width_vs_depth(n_sims, seed, boot_b=200):
    """Fixed designs at equal calls (12 prompts x 6 runs vs 36 prompts x 2 runs, 2 engines, 144 calls):
    prompt-level coverage of the population mean and mean width. Prompt p ~ Beta with mean 0.3 and the given
    ICC; both engines share the prompt's p."""
    out = []
    for icc in WIDTH_ICCS:
        a, b = _beta_params(WIDTH_MEAN, icc)
        for P, m in WIDTH_DESIGNS:
            rng = random.Random(seed + int(icc * 1000) + P)
            cov, wid, icc_hat = {}, {}, 0.0
            for i in range(n_sims):
                cells = []
                for k in range(P):
                    p = rng.betavariate(a, b)
                    for e in ENGINES:
                        cells.append({"prompt_id": "p%02d" % k, "engine": e,
                                      "outcomes": [1 if rng.random() < p else 0 for _ in range(m)]})
                icc_hat += stats.variance_components(cells)["icc"]
                for meth in stats.PROMPT_METHODS:
                    lo, hi, _ = stats.prompt_interval(cells, method=meth, B=boot_b if meth == "prompt_bootstrap" else 1,
                                                      seed=seed + i)
                    cov[meth] = cov.get(meth, 0) + (1 if lo - 1e-12 <= WIDTH_MEAN <= hi + 1e-12 else 0)
                    wid[meth] = wid.get(meth, 0.0) + (hi - lo)
            out.append({"icc_true": icc, "prompts": P, "reps": m, "engines": len(ENGINES),
                        "calls": P * m * len(ENGINES), "n_sims": n_sims, "population_mean": WIDTH_MEAN,
                        "icc_estimated_mean": icc_hat / n_sims,
                        "coverage": {k: v / n_sims for k, v in cov.items()},
                        "mean_width": {k: v / n_sims for k, v in wid.items()}})
    return out


def width_markdown(rows, boot_b):
    L = ["## Width versus depth at equal calls (round 2)\n",
         "Fixed designs, 2 engines, 144 calls each; prompt p ~ Beta with mean 0.3 and the stated ICC (both engines "
         "share the prompt's p); target: population mean 0.3; %d simulations per row; bootstrap B=%d.\n"
         % (rows[0]["n_sims"] if rows else 0, boot_b),
         "| true ICC | design | calls | est. ICC | " + " | ".join(stats.PROMPT_METHODS) + " |",
         "|" + "---|" * (4 + len(stats.PROMPT_METHODS))]
    for r in rows:
        L.append("| %.1f | %d prompts x %d | %d | %.2f | %s |" % (
            r["icc_true"], r["prompts"], r["reps"], r["calls"], r["icc_estimated_mean"],
            " | ".join("%.3f (%.3f)" % (r["coverage"][m], r["mean_width"][m]) for m in stats.PROMPT_METHODS)))
    L.append("\nCells: coverage (mean width). Same calls, three times the prompts: the prompt-level interval of the "
             "default method is narrower with 36 x 2 in both worlds, which is why the main run spends extra budget "
             "on new paraphrases (sampling.plan_main_run) and the adaptive phase stops at 3 repeats.\n")
    return "\n".join(L)


def to_markdown(results, meta):
    run_m = ["run:" + m for m in stats.RUN_METHODS]
    pr_m = ["prompt:" + m for m in stats.PROMPT_METHODS]
    L = []
    L.append("# Coverage simulation of GEO Lab intervals (model-free)\n")
    L.append("Generated by `eval/sim_coverage.py` on %s; %d simulated measurements per row; bootstrap B=%d; "
             "2 engines, pilot %d, max %d reps, target run-level half-width %.2f, budget = cells x max reps; "
             "seeded, deterministic. Run time %.0f s.\n" % (meta["generated"], meta["n_sims"], meta["boot_b"],
                                                           PILOT, MAX_REPS, TARGET, meta["seconds"]))
    L.append("Default methods now: run level `%s`, prompt level `%s`.\n" % (stats.DEFAULT_METHOD["run"], stats.DEFAULT_METHOD["prompt"]))
    L.append("## Coverage of nominal 95% intervals (mean width in brackets)\n")
    L.append("Run level: target = mean of the fixed p of the measured cells. Prompt level: target = population mean.\n")
    hdr = ["scenario", "P"] + [m.split(":")[1] for m in run_m] + [m.split(":")[1] for m in pr_m]
    L.append("| " + " | ".join(hdr) + " |")
    L.append("|" + "---|" * len(hdr))
    for r in results:
        row = [r["scenario"], str(r["prompts"])]
        for m in run_m + pr_m:
            row.append("%.3f (%.3f)" % (r["coverage"][m], r["mean_width"][m]))
        L.append("| " + " | ".join(row) + " |")
    L.append("\nColumns 3-5 are run-level methods, 6-8 prompt-level methods.\n")
    L.append("## Bias under adaptive allocation, calls of the stopping rule vs fixed design\n")
    hdr = ["scenario", "P", "pop. mean", "bias macro", "bias pooled", "mean calls adaptive", "stop reasons",
           "adaptive run half-width", "fixed reps for same half-width", "fixed calls"]
    L.append("| " + " | ".join(hdr) + " |")
    L.append("|" + "---|" * len(hdr))
    for r in results:
        stops = ", ".join("%s %d" % (k, v) for k, v in sorted(r["stop_reasons"].items(), key=lambda x: str(x[0])))
        L.append("| %s | %d | %.4f | %+.4f | %+.4f | %.1f | %s | %.4f | %s | %s |" % (
            r["scenario"], r["prompts"], r["population_mean"], r["bias_macro"], r["bias_pooled"],
            r["mean_calls_adaptive"], stops, r["adaptive_mean_run_halfwidth"],
            r["fixed_equal_precision_reps"] if r["fixed_equal_precision_reps"] else "> %d" % FIXED_REPS[-1],
            r["fixed_equal_precision_calls"] if r["fixed_equal_precision_calls"] else "-"))
    L.append("")
    worst = []
    for r in results:
        for m, v in r["coverage"].items():
            if m in ("run:" + stats.DEFAULT_METHOD["run"], "prompt:" + stats.DEFAULT_METHOD["prompt"]) and v < 0.90:
                worst.append("%s P=%d %s %.3f" % (r["scenario"], r["prompts"], m, v))
    L.append("## Method history (what changed and why)\n")
    L.append(HISTORY)
    if meta.get("width_vs_depth"):
        L.append(width_markdown(meta["width_vs_depth"], meta.get("width_boot_b", 200)))
    L.append("## Under 90% for the default methods\n")
    L.append(("\n".join("- " + w for w in worst)) if worst else "- none")
    L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--boot-b", type=int, default=200)
    ap.add_argument("--out", default=HERE)
    ap.add_argument("--seed", type=int, default=20261212)
    ap.add_argument("--scenarios", default=",".join(SCENARIOS))
    ap.add_argument("--md-only", action="store_true", help="rewrite the .md from the existing .json")
    ap.add_argument("--width-only", action="store_true",
                    help="run only the width-vs-depth comparison and merge it into the existing .json/.md")
    ap.add_argument("--prompts", default=",".join(str(p) for p in PROMPT_COUNTS))
    a = ap.parse_args(argv)
    if a.width_only:
        path = os.path.join(a.out, "sim_coverage.json")
        with open(path) as f:
            d = json.load(f)
        t0 = time.time()
        d["meta"]["width_vs_depth"] = run_width_vs_depth(a.n, a.seed, a.boot_b)
        d["meta"]["width_boot_b"] = a.boot_b
        d["meta"]["width_seconds"] = time.time() - t0
        with open(path, "w") as f:
            json.dump(d, f, indent=1)
        a.md_only = True
    if a.md_only:
        with open(os.path.join(a.out, "sim_coverage.json")) as f:
            d = json.load(f)
        with open(os.path.join(a.out, "sim_coverage.md"), "w") as f:
            f.write(to_markdown(d["results"], d["meta"]))
        return
    t0 = time.time()
    results = []
    for si, name in enumerate(a.scenarios.split(",")):
        for P in [int(x) for x in a.prompts.split(",")]:
            r = run_scenario(name, P, a.n, a.boot_b, a.seed + 1000 * si + P)
            r["population_mean_mc"] = _mc_population_mean(SCENARIOS[name][0])
            results.append(r)
            print("%-9s P=%2d calls=%.1f cov_run=%.3f cov_prompt=%.3f" % (
                name, P, r["mean_calls_adaptive"], r["coverage"]["run:" + stats.DEFAULT_METHOD["run"]],
                r["coverage"]["prompt:" + stats.DEFAULT_METHOD["prompt"]]), flush=True)
    width = run_width_vs_depth(a.n, a.seed, a.boot_b)
    meta = {"generated": time.strftime("%Y-%m-%d %H:%M"), "n_sims": a.n, "boot_b": a.boot_b,
            "width_vs_depth": width, "width_boot_b": a.boot_b,
            "seconds": time.time() - t0, "seed": a.seed, "default_method": stats.DEFAULT_METHOD,
            "pilot": PILOT, "max_reps": MAX_REPS, "target_halfwidth": TARGET, "engines": len(ENGINES)}
    with open(os.path.join(a.out, "sim_coverage.json"), "w") as f:
        json.dump({"meta": meta, "results": results}, f, indent=1)
    with open(os.path.join(a.out, "sim_coverage.md"), "w") as f:
        f.write(to_markdown(results, meta))
    print("wrote sim_coverage.json and sim_coverage.md in %.0f s" % meta["seconds"])


if __name__ == "__main__":
    main()
