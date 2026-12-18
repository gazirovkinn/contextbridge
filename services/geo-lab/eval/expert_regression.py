"""Regression of the expert's recomputation (ROOT/evals/EXPERT_GEO.md, table "Пересчёт и отчёт").

Recomputes from the raw files of the SAII measurement, independently of geolab.metrics, the figures the expert
reproduced, with the expert's own method (re-implemented from evals/_scratch_geo/recompute.py: cell means,
variance between prompts, Wilson with t(P-1) and effective n; no paraphrase clustering), and compares them with
the expected values from his table. Counts must match exactly; intervals to 0.1 p.p.
Then it reads the project's current metrics.json / report.json and shows the same figures as the project reports
them now (they may differ on purpose: paraphrase clustering, DESIGN 12.6).

    python3 eval/expert_regression.py [--measurement DIR]  -> eval/expert_regression.json
"""
import argparse
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_M = os.path.join(os.path.dirname(HERE), "data", "measurements", "m-saii-at-20261212-200050")
T = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201,
     12: 2.179, 13: 2.16, 14: 2.145, 15: 2.131, 16: 2.12, 17: 2.11, 18: 2.101, 19: 2.093, 20: 2.086, 21: 2.08, 22: 2.074,
     23: 2.069, 24: 2.064, 25: 2.06, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042, 31: 2.04}
RX = re.compile(r"\bSAII\b|saii\.at|Solutions for AI Integration", re.I)

# expected: EXPERT_GEO.md table (values in %), counts exact
EXPECTED = {
    "mention claude-cli": {"k": 13, "n": 65, "value": 19.8, "ci": [9.8, 35.9]},
    "mention gemini": {"k": 14, "n": 71, "value": 19.4, "ci": [10.0, 34.2]},
    "mention pooled": {"value": 19.6, "ci": [13.0, 28.3]},
    "mention i1": {"value": 27.1}, "mention i2": {"value": 8.3}, "mention i3": {"value": 5.2}, "mention i4": {"value": 38.9},
    "i4 claude-cli": {"k": 12, "n": 17}, "i4 gemini": {"k": 0, "n": 15},
    "i1 claude-cli": {"k": 1, "n": 16}, "i1 gemini": {"k": 9, "n": 19},
    "engine diff gemini-claude": {"value": 0.5, "ci": [-20.6, 21.7]},
    "fusion gemini": {"k": 11, "n": 14},
    "failed excluded": {"k": 7},
    "regex vs parser mention agreement": {"k": 152, "n": 152},
}


def wilson(k, n, z=1.96):
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def code_method(rs, key="pm"):
    cells = {}
    for r in rs:
        cells.setdefault((r["pid"], r["eng"]), []).append(1 if r[key] else 0)
    n = sum(len(v) for v in cells.values())
    k = sum(sum(v) for v in cells.values())
    macro = sum(sum(v) / len(v) for v in cells.values()) / len(cells)
    pr = {}
    for (pid, e), v in cells.items():
        pr.setdefault(pid, []).append(sum(v) / len(v))
    P = len(pr)
    W = {p: len(v) / len(cells) for p, v in pr.items()}
    mp = {p: sum(v) / len(v) for p, v in pr.items()}
    var = P / (P - 1) * sum(W[p] ** 2 * (mp[p] - macro) ** 2 for p in pr) if P > 1 else float("nan")
    t = T.get(P - 1, 1.96)
    pj = (macro * n + .5) / (n + 1)
    neff = max(1, pj * (1 - pj) / var) if var > 1e-15 else n
    lo, hi = wilson(macro * neff, neff, t)
    return {"k": k, "n": n, "value": round(100 * macro, 1), "ci": [round(100 * lo, 1), round(100 * hi, 1)]}


def run(mdir=DEFAULT_M):
    P = {p["id"]: p for p in json.load(open(os.path.join(mdir, "prompts.json"), encoding="utf-8"))["prompts"]}
    rows, fails, agree, total = [], 0, 0, 0
    for f in sorted(os.listdir(os.path.join(mdir, "answers"))):
        a = json.load(open(os.path.join(mdir, "answers", f), encoding="utf-8"))
        if not a.get("ok"):
            fails += 1
            continue
        pp = os.path.join(mdir, "parsed", f)
        pr = json.load(open(pp, encoding="utf-8")) if os.path.exists(pp) else {}
        rx = bool(RX.search(a.get("raw_text") or ""))
        pm = bool(pr.get("offer_mentioned"))
        total += 1
        agree += rx == pm
        p = P[a["prompt_id"]]
        rows.append({"aid": a["answer_id"], "pid": a["prompt_id"], "eng": a["engine"], "fam": p["family"],
                     "intent": p["intent_id"], "pm": pm, "ident": pr.get("identity")})
    nb = [r for r in rows if r["fam"] == "non_branded"]
    got = {}
    for e in ("claude-cli", "gemini"):
        got[f"mention {e}"] = code_method([r for r in nb if r["eng"] == e])
    got["mention pooled"] = code_method(nb)
    for i in ("i1", "i2", "i3", "i4"):
        got[f"mention {i}"] = code_method([r for r in nb if r["intent"] == i])
        for e in ("claude-cli", "gemini"):
            s = [r for r in nb if r["intent"] == i and r["eng"] == e]
            got[f"{i} {e}"] = {"k": sum(r["pm"] for r in s), "n": len(s)}
    ce = {}
    for r in nb:
        ce.setdefault(r["eng"], {}).setdefault(r["pid"], []).append(1 if r["pm"] else 0)
    common = sorted(set(ce["claude-cli"]) & set(ce["gemini"]))
    d = [sum(ce["gemini"][p]) / len(ce["gemini"][p]) - sum(ce["claude-cli"][p]) / len(ce["claude-cli"][p]) for p in common]
    md = sum(d) / len(d)
    sd = math.sqrt(sum((x - md) ** 2 for x in d) / (len(d) - 1))
    t = T[len(d) - 1]
    got["engine diff gemini-claude"] = {"value": round(100 * md, 1),
                                        "ci": [round(100 * (md - t * sd / math.sqrt(len(d))), 1), round(100 * (md + t * sd / math.sqrt(len(d))), 1)]}
    named = [r for r in nb if r["eng"] == "gemini" and r["pm"]]
    got["fusion gemini"] = {"k": sum(1 for r in named if r["ident"] == "fused_with_lookalike"), "n": len(named)}
    got["failed excluded"] = {"k": fails}
    got["regex vs parser mention agreement"] = {"k": agree, "n": total}
    checks = []
    for key, exp in EXPECTED.items():
        g = got.get(key, {})
        ok = True
        for f in ("k", "n"):
            if f in exp:
                ok &= g.get(f) == exp[f]
        if "value" in exp:
            ok &= g.get("value") is not None and abs(g["value"] - exp["value"]) <= 0.1
        if "ci" in exp:
            ok &= g.get("ci") is not None and all(abs(a - b) <= 0.1 for a, b in zip(g["ci"], exp["ci"]))
        checks.append({"figure": key, "expected": exp, "recomputed": g, "ok": bool(ok)})
    # what the project reports now
    proj = {}
    mpath = os.path.join(mdir, "metrics.json")
    if os.path.exists(mpath):
        m = json.load(open(mpath, encoding="utf-8"))
        for e in ("claude-cli", "gemini"):
            x = ((m.get("by_engine") or {}).get(e) or {}).get("mention_rate") or {}
            proj[f"mention {e}"] = {"k": x.get("k"), "n": x.get("n"), "value": x.get("value"), "ci95": x.get("ci95"),
                                    "ci_method": x.get("ci_method")}
        proj["n_failed_excluded"] = m.get("n_failed_excluded")
        ed = m.get("engine_difference")
        if isinstance(ed, list) and ed:
            proj["engine_difference"] = {k: ed[0].get(k) for k in ("diff", "ci95", "verdict", "mde")}
    return {"measurement": os.path.basename(mdir.rstrip("/")), "checks": checks,
            "passed": sum(c["ok"] for c in checks), "total": len(checks), "project_now": proj}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--measurement", default=DEFAULT_M)
    a = ap.parse_args(argv)
    res = run(a.measurement)
    json.dump(res, open(os.path.join(HERE, "expert_regression.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("expert recomputation reproduced: %d of %d figures" % (res["passed"], res["total"]))
    for c in res["checks"]:
        if not c["ok"]:
            print("  DIFF", c["figure"], "expected", c["expected"], "got", c["recomputed"])
    print("project now:", json.dumps(res["project_now"], ensure_ascii=False))
    return 0 if res["passed"] == res["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
