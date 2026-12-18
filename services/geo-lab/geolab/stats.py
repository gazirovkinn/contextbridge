"""Statistics for GEO Lab measurements (DESIGN section 6). Standard library only, seeded, deterministic.

Unit of observation: a cell (prompt, engine) with n repetitions.
cells = [{"prompt_id": "p01", "engine": "claude-cli", "outcomes": [0, 1, ...], "weight": optional float}, ...]

Estimator: weighted macro average over cells (equal cell weights unless every cell carries "weight").
A prompt's weight is the sum of its cells' weights; a prompt's rate is the weighted mean of its cells.

Two intervals:
  level="run"    for fixed prompts ("if the same prompts were asked again tomorrow").
  level="prompt" for questions of this kind in general (prompts as a sample).  Headline.

The default method per level is chosen by the simulation in eval/sim_coverage.py; see DEFAULT_METHOD.
Every function returns the method name it actually used, so ci_method in metrics.json says what was done.
"""
import math
import random
from statistics import NormalDist

Z975 = 1.959963984540054
Z80 = 0.8416212335729143

# Default interval methods, chosen from eval/sim_coverage.json (see eval/sim_coverage.md):
#   run level:    "normal_jeffreys_runs" normal interval, per-cell variance from Jeffreys-smoothed
#                                        p~ = (k+0.5)/(n+1), truncated to [0, 1]; covered 0.93-1.00 in the
#                                        grid, also under the sequential stopping rule (which uses it)
#   prompt level: "wilson_t_prompts"     Wilson interval with z = t(P-1) and an effective n from the
#                                        between-prompt (cluster) variance; covers near 0 and 1 where a plain
#                                        t-interval or the percentile bootstrap collapse to a point.
DEFAULT_METHOD = {"run": "normal_jeffreys_runs", "prompt": "wilson_t_prompts"}

RUN_METHODS = ("wilson_runs", "wilson_t_runs", "wilson_shrunk_runs", "normal_jeffreys_runs", "run_bootstrap")
PROMPT_METHODS = ("wilson_t_prompts", "t_prompts", "prompt_bootstrap")

_T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262,
         10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110,
         18: 2.101, 19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064, 25: 2.060,
         26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}
_T975_TAIL = [(30, 2.042), (40, 2.021), (60, 2.000), (120, 1.980)]


def t975(df):
    """Two-sided 95% quantile of Student's t (table, interpolated in 1/df above 30)."""
    if df is None or df < 1:
        return float("inf")
    df = int(df)
    if df in _T975:
        return _T975[df]
    for (d0, t0), (d1, t1) in zip(_T975_TAIL, _T975_TAIL[1:]):
        if d0 <= df <= d1:
            x = (1 / df - 1 / d0) / (1 / d1 - 1 / d0)
            return t0 + x * (t1 - t0)
    x = (1 / df) / (1 / 120)
    return Z975 + x * (1.980 - Z975)


def wilson(k, n, z=Z975):
    """Wilson score interval for k successes out of n (k may be fractional). Returns (lo, hi)."""
    if not n or n <= 0:
        return (0.0, 1.0)
    p = min(1.0, max(0.0, k / n))
    z2 = z * z
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(max(0.0, p * (1 - p) / n + z2 / (4 * n * n))) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _quantile(sorted_vals, q):
    if not sorted_vals:
        return None
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (pos - lo) * (sorted_vals[hi] - sorted_vals[lo])


def _binom(rng, n, p):
    if p <= 0.0:
        return 0
    if p >= 1.0:
        return n
    return sum(1 for _ in range(n) if rng.random() < p)


# --------------------------------------------------------------------------- cell preparation

def _prep(cells):
    """Normalise cells: drop empty ones, attach normalised weights. Returns list of dicts."""
    out = []
    for c in cells or []:
        vals = [float(v) for v in (c.get("outcomes") if c.get("outcomes") is not None else c.get("values", []))]
        if not vals:
            continue
        out.append({"prompt_id": c.get("prompt_id"), "engine": c.get("engine"), "values": vals,
                    "n": len(vals), "k": sum(vals), "p": sum(vals) / len(vals), "w_raw": c.get("weight"),
                    "cluster": c.get("cluster") if c.get("cluster") is not None else c.get("prompt_id")})
    if not out:
        return out
    if all(c["w_raw"] is not None for c in out) and sum(float(c["w_raw"]) for c in out) > 0:
        tot = sum(float(c["w_raw"]) for c in out)
        for c in out:
            c["w"] = float(c["w_raw"]) / tot
    else:
        for c in out:
            c["w"] = 1.0 / len(out)
    return out


def _prompts(pc, key="cluster"):
    """Group prepared cells by prompt cluster: [(W_p, m_p, [cells])].

    key="cluster" (default, every prompt-level interval): a cell's "cluster" (DESIGN 12.6: the prompt's
    paraphrase_of if set, else its own id); cells without a cluster fall back to their prompt id.
    key="prompt_id": plain prompts (variance components for planning)."""
    groups = {}
    order = []
    for c in pc:
        pid = c.get(key) if c.get(key) is not None else c["prompt_id"]
        if pid not in groups:
            groups[pid] = []
            order.append(pid)
        groups[pid].append(c)
    out = []
    for pid in order:
        cs = groups[pid]
        W = sum(c["w"] for c in cs)
        m = sum(c["w"] * c["p"] for c in cs) / W if W > 0 else 0.0
        out.append((W, m, cs))
    return out


def cell_rate(cells):
    """Weighted macro average of per-cell rates. None if no cell has data."""
    pc = _prep(cells)
    if not pc:
        return None
    return sum(c["w"] * c["p"] for c in pc)


def pooled_rate(cells):
    """Naive pooled proportion over all answers (biased under adaptive allocation; for comparison only)."""
    pc = _prep(cells)
    n = sum(c["n"] for c in pc)
    return (sum(c["k"] for c in pc) / n) if n else None


def _is_binary(pc):
    return all(v in (0.0, 1.0) for c in pc for v in c["values"])


def _run_var_unbiased(pc):
    """Sum of w_c^2 * unbiased Var(p_hat_c); cells with n=1 use a Jeffreys-smoothed value."""
    v = 0.0
    for c in pc:
        n = c["n"]
        if n >= 2:
            vals = c["values"]
            mean = c["p"]
            s2 = sum((x - mean) ** 2 for x in vals) / (n - 1)
            vc = s2 / n
        else:
            pj = (c["k"] + 0.5) / (n + 1)
            vc = pj * (1 - pj) / n
        v += c["w"] ** 2 * vc
    return v


def _satterthwaite_df(pc):
    """Satterthwaite degrees of freedom of the unbiased run-level variance (inf if no cell varies)."""
    num, den = 0.0, 0.0
    for c in pc:
        n = c["n"]
        if n < 2:
            continue
        s2 = sum((x - c["p"]) ** 2 for x in c["values"]) / (n - 1)
        v = c["w"] ** 2 * s2 / n
        if v > 0:
            num += v
            den += v * v / (n - 1)
    return (num * num / den) if den > 0 else float("inf")


def _run_var_shrunk(pc, m=1.0):
    """Per-cell p shrunk towards the pooled Jeffreys rate with m pseudo-answers; variance p~(1-p~)/(n-1)
    (n for n=1), which keeps always-0/always-1 cells from contributing exactly zero."""
    K = sum(c["k"] for c in pc)
    N = sum(c["n"] for c in pc)
    pbar = (K + 0.5) / (N + 1)
    v = 0.0
    for c in pc:
        pt = (c["k"] + m * pbar) / (c["n"] + m)
        v += c["w"] ** 2 * pt * (1 - pt) / max(1, c["n"] - 1)
    return v


def _run_var_jeffreys(pc):
    v = 0.0
    for c in pc:
        pj = (c["k"] + 0.5) / (c["n"] + 1)
        v += c["w"] ** 2 * pj * (1 - pj) / c["n"]
    return v


def _prompt_var(pc):
    """Cluster (between-prompt) variance of the macro estimate: P/(P-1) * sum W_p^2 (m_p - est)^2."""
    pr = _prompts(pc)
    P = len(pr)
    if P < 2:
        return None, P
    est = sum(W * m for W, m, _ in pr)
    v = P / (P - 1) * sum(W * W * (m - est) ** 2 for W, m, _ in pr)
    return v, P


def _wilson_eff(est, var, N, z):
    """Wilson interval around est with effective n = p(1-p)/var (p Jeffreys-smoothed), n = N if var is 0."""
    pj = (est * N + 0.5) / (N + 1)
    if var is None or var <= 1e-15:
        n_eff = float(N)
    else:
        n_eff = max(1.0, pj * (1 - pj) / var)
    lo, hi = wilson(est * n_eff, n_eff, z=z)
    # the Wilson centre can sit away from est; make sure the interval contains the estimate
    return (min(lo, est), max(hi, est)), n_eff


# --------------------------------------------------------------------------- intervals

def run_interval(cells, method=None, B=2000, seed=0):
    """95% interval for the macro rate with prompts fixed. Returns (lo, hi, method)."""
    method = method or DEFAULT_METHOD["run"]
    pc = _prep(cells)
    if not pc:
        return (None, None, "none")
    est = sum(c["w"] * c["p"] for c in pc)
    N = sum(c["n"] for c in pc)
    binary = _is_binary(pc)
    if method == "run_bootstrap" or not binary:
        rng = random.Random(seed)
        stats_b = []
        for _ in range(B):
            s = 0.0
            for c in pc:
                if binary:
                    p = c["p"]
                    s += c["w"] * _binom(rng, c["n"], p) / c["n"]
                else:
                    vals = rng.choices(c["values"], k=c["n"])
                    s += c["w"] * sum(vals) / c["n"]
            stats_b.append(s)
        stats_b.sort()
        return (_quantile(stats_b, 0.025), _quantile(stats_b, 0.975), "run_bootstrap")
    if method == "normal_jeffreys_runs":
        se = math.sqrt(_run_var_jeffreys(pc))
        return (max(0.0, est - Z975 * se), min(1.0, est + Z975 * se), "normal_jeffreys_runs")
    if method == "wilson_runs":
        (lo, hi), _ = _wilson_eff(est, _run_var_unbiased(pc), N, Z975)
        return (lo, hi, "wilson_runs")
    if method == "wilson_t_runs":
        df = _satterthwaite_df(pc)
        z = Z975 if df == float("inf") else t975(max(1, int(math.floor(df))))
        (lo, hi), _ = _wilson_eff(est, _run_var_unbiased(pc), N, z)
        return (lo, hi, "wilson_t_runs")
    if method == "wilson_shrunk_runs":
        (lo, hi), _ = _wilson_eff(est, _run_var_shrunk(pc), N, Z975)
        return (lo, hi, "wilson_shrunk_runs")
    raise ValueError("unknown run method: %s" % method)


def prompt_interval(cells, method=None, B=2000, seed=0):
    """95% interval for the macro rate with prompts as a sample. Returns (lo, hi, method).

    With a single prompt the prompt-level interval is not estimable: the run-level interval is returned
    with method "<run method>_single_prompt".
    """
    method = method or DEFAULT_METHOD["prompt"]
    pc = _prep(cells)
    if not pc:
        return (None, None, "none")
    est = sum(c["w"] * c["p"] for c in pc)
    N = sum(c["n"] for c in pc)
    binary = _is_binary(pc)
    pr = _prompts(pc)
    P = len(pr)
    if P < 2:
        lo, hi, m = run_interval(cells, B=B, seed=seed)
        return (lo, hi, m + "_single_prompt")
    var, _ = _prompt_var(pc)
    if method == "prompt_bootstrap":
        allsame = len(set(v for c in pc for v in c["values"])) <= 1
        if binary and (P < 6 or allsame):
            lo, hi = wilson(est * P, P)
            return (min(lo, est), max(hi, est), "wilson_prompts")
        rng = random.Random(seed)
        stats_b = []
        for _ in range(B):
            draw = [pr[rng.randrange(P)] for _ in range(P)]
            Wt = sum(W for W, _, _ in draw)
            s = 0.0
            for W, _, cs in draw:
                Wc = sum(c["w"] for c in cs)
                for c in cs:
                    if binary:
                        pb = _binom(rng, c["n"], c["p"]) / c["n"]
                    else:
                        pb = sum(rng.choices(c["values"], k=c["n"])) / c["n"]
                    s += (W / Wt) * (c["w"] / Wc) * pb
            stats_b.append(s)
        stats_b.sort()
        return (_quantile(stats_b, 0.025), _quantile(stats_b, 0.975), "prompt_bootstrap")
    t = t975(P - 1)
    if method == "t_prompts" or not binary:
        if var is None or var <= 1e-15:
            if binary:
                lo, hi = wilson(est * N, N)
                return (min(lo, est), max(hi, est), "wilson_answers_degenerate")
            return (est, est, "t_prompts_degenerate")
        se = math.sqrt(var)
        lo, hi = est - t * se, est + t * se
        if binary:
            lo, hi = max(0.0, lo), min(1.0, hi)
        return (lo, hi, "t_prompts")
    if method == "wilson_t_prompts":
        (lo, hi), _ = _wilson_eff(est, var, N, t)
        return (lo, hi, "wilson_t_prompts")
    raise ValueError("unknown prompt method: %s" % method)


def bootstrap_ci(cells, level="prompt", B=2000, seed=0, method=None):
    """DESIGN signature. Returns (lo, hi, method) for level "prompt" or "run".

    Despite the name it returns the interval of the default method for the level (chosen by the
    coverage simulation); pass method="prompt_bootstrap" or "run_bootstrap" to force the bootstrap.
    """
    if level == "run":
        return run_interval(cells, method=method, B=B, seed=seed)
    return prompt_interval(cells, method=method, B=B, seed=seed)


def interval(cells, level="prompt", method=None, B=2000, seed=0):
    return bootstrap_ci(cells, level=level, B=B, seed=seed, method=method)


# --------------------------------------------------------------------------- ratio / mean metrics

def unit_estimate(ucells):
    """ucells: [{"prompt_id","engine","units":[(num, den), ...], "weight"?}]. Cell stat = sum num / sum den.
    Returns (estimate, prepared) where prepared is a list of (prompt_id, w, stat, units)."""
    prep = []
    for c in ucells or []:
        units = [(float(a), float(b)) for a, b in c.get("units", [])]
        den = sum(b for _, b in units)
        if den <= 0:
            continue
        # first slot: the prompt cluster (paraphrase_of or own id; DESIGN 12.6), used by the prompt-level interval
        prep.append([c.get("cluster") if c.get("cluster") is not None else c.get("prompt_id"), c.get("weight"),
                     sum(a for a, _ in units) / den, units])
    if not prep:
        return None, []
    if all(p[1] is not None for p in prep) and sum(p[1] for p in prep) > 0:
        tot = sum(p[1] for p in prep)
        for p in prep:
            p[1] = p[1] / tot
    else:
        for p in prep:
            p[1] = 1.0 / len(prep)
    return sum(p[1] * p[2] for p in prep), prep


def unit_interval(ucells, level="prompt", B=1000, seed=0, bounds=None):
    """Interval for a ratio or mean metric (share of voice, average position, sentiment, win rate).
    run level: percentile bootstrap of units within cells. prompt level: t over per-prompt statistics.
    Returns (lo, hi, method)."""
    est, prep = unit_estimate(ucells)
    if est is None:
        return (None, None, "none")

    def clip(lo, hi):
        if bounds:
            lo, hi = max(bounds[0], lo), min(bounds[1], hi)
        return lo, hi

    if level == "run":
        rng = random.Random(seed)
        bs = []
        for _ in range(B):
            s = 0.0
            for _, w, _, units in prep:
                draw = rng.choices(units, k=len(units))
                den = sum(b for _, b in draw)
                s += w * ((sum(a for a, _ in draw) / den) if den > 0 else 0.0)
            bs.append(s)
        bs.sort()
        lo, hi = clip(_quantile(bs, 0.025), _quantile(bs, 0.975))
        return (lo, hi, "run_bootstrap")
    groups = {}
    for pid, w, st, _ in prep:
        g = groups.setdefault(pid, [0.0, 0.0])
        g[0] += w
        g[1] += w * st
    pr = [(W, s / W) for W, s in groups.values() if W > 0]
    P = len(pr)
    if P < 2:
        lo, hi, m = unit_interval(ucells, level="run", B=B, seed=seed, bounds=bounds)
        return (lo, hi, m + "_single_prompt")
    var = P / (P - 1) * sum(W * W * (m - est) ** 2 for W, m in pr)
    if var <= 1e-15:
        lo, hi, m = unit_interval(ucells, level="run", B=B, seed=seed, bounds=bounds)
        return (lo, hi, "run_bootstrap_degenerate_prompts")
    se = math.sqrt(var)
    t = t975(P - 1)
    lo, hi = clip(est - t * se, est + t * se)
    return (lo, hi, "t_prompts")


# --------------------------------------------------------------------------- variance components and precision

def variance_components(cells):
    """Method-of-moments components for a binary rate with cells nested in prompts.

    between_prompt_var  sigma2_p:  variance of true prompt rates (averaged over engines)
    engine_prompt_var   sigma2_pe: variance of true cell rates around their prompt rate (needs >= 2 engines)
    within_prompt_var   sigma2_w:  mean Bernoulli variance p(1-p) inside a cell (per answer)
    icc = (sigma2_p + sigma2_pe) / (sigma2_p + sigma2_pe + sigma2_w)
    """
    pc = _prep(cells)
    out = {"between_prompt_var": 0.0, "engine_prompt_var": 0.0, "within_prompt_var": 0.0, "icc": 0.0,
           "n_cells": len(pc), "n_prompts": 0, "n_engines": 0, "mean_reps": 0.0, "mean": None, "n_answers": 0}
    if not pc:
        return out
    pr = _prompts(pc, key="prompt_id")
    P = len(pr)
    engines = sorted(set(c["engine"] for c in pc), key=str)
    E = len(engines)
    nbar = sum(c["n"] for c in pc) / len(pc)
    # within: unbiased p(1-p) from cells with n >= 2
    ws = [c["n"] / (c["n"] - 1) * c["p"] * (1 - c["p"]) for c in pc if c["n"] >= 2]
    s2w = sum(ws) / len(ws) if ws else 0.0
    # engine x prompt: spread of cell rates inside a prompt, minus sampling noise
    s2pe = 0.0
    if E >= 2:
        terms = []
        for _, _, cs in pr:
            if len(cs) >= 2:
                mean = sum(c["p"] for c in cs) / len(cs)
                obs = sum((c["p"] - mean) ** 2 for c in cs) / (len(cs) - 1)
                noise = sum(s2w / c["n"] for c in cs) / len(cs)
                terms.append(obs - noise)
        s2pe = max(0.0, sum(terms) / len(terms)) if terms else 0.0
    s2p = 0.0
    if P >= 2:
        ms = [sum(c["p"] for c in cs) / len(cs) for _, _, cs in pr]
        mean = sum(ms) / P
        obs = sum((m - mean) ** 2 for m in ms) / (P - 1)
        noise = sum((s2pe / len(cs)) + sum(s2w / c["n"] for c in cs) / len(cs) ** 2 for _, _, cs in pr) / P
        s2p = max(0.0, obs - noise)
    tot = s2p + s2pe + s2w
    out.update({"between_prompt_var": s2p, "engine_prompt_var": s2pe, "within_prompt_var": s2w,
                "icc": (s2p + s2pe) / tot if tot > 0 else 0.0, "n_prompts": P, "n_engines": E,
                "mean_reps": nbar, "mean": sum(c["w"] * c["p"] for c in pc),
                "n_answers": sum(c["n"] for c in pc)})
    return out


def expected_halfwidth(vc, prompts, reps, engines, level="prompt"):
    """Expected 95% half-width of the macro mention rate for a design (prompts x engines x reps),
    from measured variance components. level="prompt" (headline) or "run" (fixed prompts)."""
    P, r, E = int(prompts), int(reps), int(engines)
    if P < 1 or r < 1 or E < 1:
        return None
    s2p, s2pe, s2w = vc.get("between_prompt_var", 0.0), vc.get("engine_prompt_var", 0.0), vc.get("within_prompt_var", 0.0)
    if s2w <= 0:
        # nothing observed to vary inside cells (all 0 or all 1): use a Jeffreys floor from the measured mean
        n = max(1, vc.get("n_answers") or 1)
        m = vc.get("mean") or 0.0
        pj = (m * n + 0.5) / (n + 1)
        s2w = pj * (1 - pj)
    var_run = s2w / (P * E * r)
    if level == "run":
        return Z975 * math.sqrt(var_run)
    var = s2p / P + s2pe / (P * E) + var_run
    t = t975(P - 1) if P >= 2 else Z975
    return t * math.sqrt(var)


PRECISION_PROMPTS_GRID = (4, 6, 8, 10, 12, 16, 20, 30, 40, 50, 60)


def precision_table(vc, engines, prompts_grid=PRECISION_PROMPTS_GRID, reps_grid=(1, 2, 3, 4, 5, 6)):
    rows = []
    for P in prompts_grid:
        for r in reps_grid:
            rows.append({"prompts": P, "reps": r, "engines": engines, "calls": P * r * engines,
                         "expected_halfwidth": round(expected_halfwidth(vc, P, r, engines, "prompt"), 4),
                         "expected_halfwidth_runs": round(expected_halfwidth(vc, P, r, engines, "run"), 4)})
    return rows


# --------------------------------------------------------------------------- experiments

def _paired(cells_a, cells_b):
    pa = {(c["prompt_id"], c["engine"]): c for c in _prep(cells_a)}
    pb = {(c["prompt_id"], c["engine"]): c for c in _prep(cells_b)}
    keys = [k for k in pa if k in pb]
    return keys, pa, pb


def diff_ci(cells_a, cells_b, B=2000, seed=0, cluster_of=None, power=0.8):
    """Difference (b - a) of the macro rate on the same frozen prompts, paired by (prompt, engine).

    Headline interval: t over per-cluster differences (df = G-1) with a run-level variance floor
    (method "t_paired_prompts"). Also a paired percentile bootstrap over clusters ("ci95_bootstrap")
    and a run-level interval ("ci95_runs"). A cluster is cluster_of[prompt_id] if given, else the cell's
    "cluster" key, else the prompt id (DESIGN 12.6: a paraphrase is clustered with its source prompt).
    "mde": smallest difference this design detects at `power` (two-sided 5%): (t(G-1) + z_power) * se.
    To pair the same prompt across two engines, give both sides the same "engine" value in the cells."""
    keys, pa, pb = _paired(cells_a, cells_b)
    res = {"diff": None, "ci95": [None, None], "ci_method": "none", "ci95_runs": [None, None],
           "ci95_bootstrap": [None, None], "n_pairs": len(keys), "n_prompts": 0, "a": None, "b": None,
           "mde": None, "se": None, "n_clusters": 0}
    if not keys:
        return res
    w = 1.0 / len(keys)
    by_p = {}
    for k in keys:
        cl = (cluster_of or {}).get(k[0]) or pa[k].get("cluster") or k[0]
        by_p.setdefault(cl, []).append(k)
    a_est = sum(w * pa[k]["p"] for k in keys)
    b_est = sum(w * pb[k]["p"] for k in keys)
    d = b_est - a_est
    pr = [(w * len(ks), sum(pb[k]["p"] - pa[k]["p"] for k in ks) / len(ks)) for ks in by_p.values()]
    P = len(pr)
    v_run = 0.0
    for k in keys:
        for c in (pa[k], pb[k]):
            pj = (c["k"] + 0.5) / (c["n"] + 1)
            v_run += w * w * pj * (1 - pj) / c["n"]
    v_p = P / (P - 1) * sum(W * W * (m - d) ** 2 for W, m in pr) if P >= 2 else 0.0
    t = t975(P - 1) if P >= 2 else Z975
    se = math.sqrt(max(v_p, v_run))
    rng = random.Random(seed)
    plist = list(by_p.values())
    bs = []
    for _ in range(B):
        draw = [plist[rng.randrange(P)] for _ in range(P)]
        tot = sum(len(ks) for ks in draw)
        bs.append(sum(pb[k]["p"] - pa[k]["p"] for ks in draw for k in ks) / tot)
    bs.sort()
    se_run = math.sqrt(v_run)
    res.update({"diff": d, "a": a_est, "b": b_est, "n_prompts": len({k[0] for k in keys}), "n_clusters": P,
                "se": se, "mde": (t + NormalDist().inv_cdf(power)) * se,
                "ci95": [max(-1.0, d - t * se), min(1.0, d + t * se)], "ci_method": "t_paired_prompts",
                "ci95_runs": [max(-1.0, d - Z975 * se_run), min(1.0, d + Z975 * se_run)],
                "ci95_bootstrap": [_quantile(bs, 0.025), _quantile(bs, 0.975)]})
    return res


def paired_drift(cells_a, cells_b, prompts_grid=(16, 32, 64), power=0.8):
    """A/A drift between two measurements of the same prompts without any change (EXPERT_GEO, aa_drift):
    per (prompt, engine) cell the change b - a of the cell rate; mean, SD over cells, and the MDE of a paired
    before/after design with P prompts per engine: (t(P-1) + z_power) * SD / sqrt(P)."""
    keys, pa, pb = _paired(cells_a, cells_b)
    d = [pb[k]["p"] - pa[k]["p"] for k in keys]
    if len(d) < 2:
        return {"n_cells": len(d), "mean_change": d[0] if d else None, "sd": None, "mde": {}}
    m = sum(d) / len(d)
    sd = math.sqrt(sum((x - m) ** 2 for x in d) / (len(d) - 1))
    zb = NormalDist().inv_cdf(power)
    return {"n_cells": len(d), "mean_change": m, "sd": sd,
            "mde": {int(P): (t975(P - 1) + zb) * sd / math.sqrt(P) for P in prompts_grid}}


def mde(cells, power=0.8):
    """Minimum detectable effect (two-sided 5%, given power) of a re-measurement of the same size on the
    same frozen prompts: (t(P-1) + z_power) * sqrt(2 * sum w_c^2 * var_c), var_c Jeffreys-smoothed."""
    pc = _prep(cells)
    if not pc:
        return None
    P = len(_prompts(pc))
    zb = NormalDist().inv_cdf(power)
    t = t975(P - 1) if P >= 2 else Z975
    return (t + zb) * math.sqrt(2 * _run_var_jeffreys(pc))


def verdict(ci):
    lo, hi = ci
    if lo is None or hi is None:
        return "not measured"
    if lo > 0:
        return "improved"
    if hi < 0:
        return "worse"
    return "no detectable change"


# --------------------------------------------------------------------------- power, difference-in-differences

def power_two_proportions(p0, p1, alpha=0.05, power=0.8, icc=0.0, reps=1):
    """Runs per side to detect p0 -> p1 (two-sided z test, unpooled variances, as R4 table 4), inflated by
    the design effect 1 + (reps - 1) * icc when the runs come as `reps` repeats of each prompt."""
    if p0 == p1:
        return None
    nd = NormalDist()
    za, zb = nd.inv_cdf(1 - alpha / 2), nd.inv_cdf(power)
    n = (za + zb) ** 2 * (p0 * (1 - p0) + p1 * (1 - p1)) / (p1 - p0) ** 2
    deff = 1 + (max(1, int(reps)) - 1) * max(0.0, float(icc))
    return int(math.ceil(n * deff - 1e-9))


def power_prompts(p0, p1, icc, reps, alpha=0.05, power=0.8):
    """Prompts needed per side to detect p0 -> p1 when every prompt is asked `reps` times and answers of one
    prompt correlate with intra-prompt correlation `icc` (DESIGN 12.6).

    answers per side = n_independent * (1 + (reps - 1) * icc) (power_two_proportions with that design
    effect); prompts = ceil(answers / reps). With icc near 1 more repeats buy almost nothing: only new
    prompts add information. Returns a dict (prompts_per_side, answers_per_side, n_independent,
    design_effect, ...) or None if p0 == p1."""
    if p0 == p1:
        return None
    reps = max(1, int(reps))
    icc = max(0.0, min(1.0, float(icc or 0.0)))
    n_ind = power_two_proportions(p0, p1, alpha, power, icc=0.0, reps=1)
    deff = 1 + (reps - 1) * icc
    answers = power_two_proportions(p0, p1, alpha, power, icc=icc, reps=reps)
    prompts = int(math.ceil(answers / reps - 1e-9))
    return {"prompts_per_side": prompts, "answers_per_side": answers, "n_independent": n_ind,
            "design_effect": round(deff, 4), "p0": p0, "p1": p1, "icc": icc, "reps": reps, "alpha": alpha,
            "power": power, "direction": "decrease" if p1 < p0 else "increase",
            "note": "answers = independent n x (1 + (reps-1) x ICC); prompts = answers / reps; two-sided z test, "
                    "unpooled variances (R4 table 4)"}


def planned_power(cells, effect, alpha=0.05, power=0.8):
    """Would a re-measurement of the same size detect `effect` (absolute change of the macro rate)?

    runs_needed_per_side: power_two_proportions from the measured rate, ICC and mean reps per cell
    (independent-samples view, conservative); runs_available: answers in `cells`; mde: paired MDE of a
    same-size re-measurement on the same prompts (stats.mde)."""
    pc = _prep(cells)
    if not pc:
        return {"runs_needed_per_side": None, "runs_available": 0, "mde": None, "effect": effect,
                "verdict": "underpowered", "note": "no data"}
    p0 = sum(c["w"] * c["p"] for c in pc)
    N = sum(c["n"] for c in pc)
    p0s = min(max((p0 * N + 0.5) / (N + 1), 0.001), 0.999)  # Jeffreys-smoothed: p0 = 0 has a variance too
    p1 = min(0.999, max(0.001, p0s + effect))
    vc = variance_components(cells)
    reps = max(1, int(round(vc["mean_reps"] or 1)))
    need = power_two_proportions(p0s, p1, alpha, power, icc=vc["icc"], reps=reps)
    m = mde(cells, power=power)
    ok = need is not None and N >= need
    return {"runs_needed_per_side": need, "runs_available": N, "mde": m, "effect": effect, "baseline": p0,
            "icc": vc["icc"], "reps": reps, "verdict": "powered" if ok else "underpowered",
            "note": "runs needed from the two-proportion formula with design effect 1+(m-1)*ICC (R4 tables 4-5); "
                    "mde from the paired same-prompt analysis"}


def _per_prompt_diffs(cells_a, cells_b, prompt_ids=None):
    keys, pa, pb = _paired(cells_a, cells_b)
    if prompt_ids is not None:
        ids = set(prompt_ids)
        keys = [k for k in keys if k[0] in ids]
    by_p = {}
    for k in keys:
        by_p.setdefault(k[0], []).append(k)
    diffs = {pid: sum(pb[k]["p"] - pa[k]["p"] for k in ks) / len(ks) for pid, ks in by_p.items()}
    v_run = {}
    for pid, ks in by_p.items():
        v = 0.0
        for k in ks:
            for c in (pa[k], pb[k]):
                pj = (c["k"] + 0.5) / (c["n"] + 1)
                v += pj * (1 - pj) / c["n"]
        v_run[pid] = v / len(ks) ** 2
    return diffs, v_run


def _group_mean_var(diffs, v_run):
    """Mean of per-prompt differences and the variance of that mean (prompt-level, floored by run-level)."""
    P = len(diffs)
    if P == 0:
        return None, None, 0
    d = list(diffs.values())
    mean = sum(d) / P
    v_p = sum((x - mean) ** 2 for x in d) / (P - 1) / P if P >= 2 else 0.0
    v_r = sum(v_run.values()) / P ** 2
    return mean, max(v_p, v_r), P


def did_ci(cells_a, cells_b, treated_ids, control_ids):
    """Difference-in-differences of the macro rate: (b - a on treated prompts) - (b - a on control prompts).
    Interval: t with min(k_treated, k_control) - 1 degrees of freedom (conservative), method "t_did_prompts"."""
    dt_, vt_ = _per_prompt_diffs(cells_a, cells_b, treated_ids)
    dc_, vc_ = _per_prompt_diffs(cells_a, cells_b, control_ids)
    mt, vt, kt = _group_mean_var(dt_, vt_)
    mc, vcv, kc = _group_mean_var(dc_, vc_)
    out = {"treated": {"diff": mt, "n_prompts": kt}, "control": {"diff": mc, "n_prompts": kc},
           "diff": None, "ci95": [None, None], "ci_method": "none"}
    for name, m_, v_, k_ in (("treated", mt, vt, kt), ("control", mc, vcv, kc)):
        if m_ is not None:
            t = t975(k_ - 1) if k_ >= 2 else Z975
            se = math.sqrt(v_)
            out[name]["ci95"] = [max(-1.0, m_ - t * se), min(1.0, m_ + t * se)]
    if mt is None or mc is None:
        return out
    d = mt - mc
    se = math.sqrt(vt + vcv)
    t = t975(min(kt, kc) - 1) if min(kt, kc) >= 2 else Z975
    out.update({"diff": d, "ci95": [max(-2.0, d - t * se), min(2.0, d + t * se)], "ci_method": "t_did_prompts"})
    return out


def effect_verdict(diff, ci, noise_floor=None, n_prompts=None, mde_value=None, min_effect=0.10, min_prompts=6):
    """signal / noise / underpowered with a reason (English key, Russian reason).

    underpowered: fewer than min_prompts prompts, or the interval contains 0 while the design's MDE is above
    min_effect; noise: |diff| <= noise floor (the control's own movement) whatever the interval says, or the
    interval contains 0; signal: otherwise."""
    if diff is None or ci is None or ci[0] is None:
        return "underpowered", "нет данных для сравнения"
    if n_prompts is not None and n_prompts < min_prompts:
        return "underpowered", "мало общих промптов: %d (нужно не меньше %d)" % (n_prompts, min_prompts)
    if noise_floor is not None and abs(diff) <= abs(noise_floor):
        return "noise", "разница %.3f не больше движения контроля %.3f: это шум, не эффект" % (diff, abs(noise_floor))
    if ci[0] > 0 or ci[1] < 0:
        return "signal", "интервал [%.3f; %.3f] не содержит 0" % (ci[0], ci[1])
    if mde_value is not None and mde_value > min_effect:
        return "underpowered", ("интервал содержит 0, а минимальный обнаружимый эффект %.3f больше %.2f: "
                                "замер слишком мал, чтобы что-то утверждать" % (mde_value, min_effect))
    # machine key stays "noise" (experiments.py reads it); the words say what it means
    return "noise", "интервал [%.3f; %.3f] содержит 0: %s" % (ci[0], ci[1], not_distinguishable_text(mde_value))


def not_distinguishable_text(mde_value):
    """Russian wording for a difference whose interval contains 0 (replaces the word "noise")."""
    if mde_value is None:
        return "не различимо"
    return "не различимо, наименьшая различимая разница %.0f п.п." % (100 * abs(mde_value))
