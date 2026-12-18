"""GEO Lab evaluation table (C5). Re-runnable, standard library + geolab, no model calls.

Writes eval/RESULTS.md (Russian) and eval/results.json from what is on disk now:
 a. parser accuracy against the hand labels      (eval/parser_accuracy.py -> eval/parser_accuracy.json)
 b. stability across repeated identical runs      (rep 1 vs rep 2 of the same non_branded prompts, per engine)
 c. interval coverage on a held-out re-run         (a second data/measurements/m-saii-at-* folder; else "not measured yet")
 d. simulation coverage of the two intervals       (eval/sim_coverage.json, produced by eval/sim_coverage.py)
 e. cost and time per report                       (answers' seconds/usage + runs.jsonl helper calls)
 f. recommendations -> evidence items with a URL   (report.full.recommendations vs evidence/evidence_base.json)
 g. traceability of every number on the dashboard  (render report.json; every data-den-id is an answer file on disk)
    plus the hostile-string and mutation checks    (eval/b5/hostile.py, eval/c5/mutation_results.txt)
 h. the full test suite                            (GEOLAB_NO_LIVE=1 python3 -m unittest discover -s tests -t .)
 i. the model step "extract facts" against blind labels (eval/facts_accuracy.py, eval/labels/saii_roles_27.json; D5)
 j. the funnel recomputed from the answer files vs metrics.funnel (D5)
 k. the expert's recomputation (evals/EXPERT_GEO.md table) reproduced from raw files (eval/expert_regression.py; D5)

Usage (from geo-lab/):
  python3 eval/run_eval.py [--measurement DIR] [--skip-tests] [--run-mutation]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

GEO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEO))

from geolab import dashboard  # noqa: E402
from geolab import entities as ENT  # noqa: E402
from geolab import metrics as M  # noqa: E402
from geolab import parser as PARSER  # noqa: E402

BASE_DEFAULT = GEO / "data" / "measurements" / "m-saii-at-20261212-200050"
Z = 1.959963984540054


def wilson(k, n):
    if not n:
        return [None, None]
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def pct(x, nd=1):
    return "н/д" if x is None else f"{x * 100:.{nd}f}%"


def ci_txt(ci):
    if not ci or ci[0] is None or ci[1] is None:
        return "н/д"
    return f"[{ci[0] * 100:.1f}; {ci[1] * 100:.1f}]%"


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def load_measurement(mdir: Path, parse_missing=True):
    answers = [load_json(f) for f in sorted(glob.glob(str(mdir / "answers" / "*.json")))]
    answers = [a for a in answers if isinstance(a, dict)]
    pj = load_json(mdir / "prompts.json", {}) or {}
    prompts = pj.get("prompts", pj) if isinstance(pj, dict) else pj
    offer = load_json(mdir / "offer.json", {}) or {}
    ents = load_json(mdir / "entities.json", None)
    parsed, reparsed = [], 0
    for a in answers:
        p = load_json(mdir / "parsed" / f"{a.get('answer_id')}.json")
        if p is None and parse_missing and a.get("ok") and a.get("raw_text"):
            p = PARSER.parse_answer(a, offer, ents)  # pure function, no model call
            reparsed += 1
        if p is not None:
            parsed.append(p)
    return {"dir": mdir, "answers": answers, "prompts": prompts or [], "offer": offer, "entities": ents,
            "parsed": parsed, "reparsed_missing": reparsed}


# ----------------------------------------------------------------------------- a. parser accuracy

def eval_parser(mdir: Path):
    out = GEO / "eval" / "parser_accuracy.json"
    cmd = [sys.executable, str(GEO / "eval" / "parser_accuracy.py"), "--measurement", str(mdir), "--json", str(out)]
    proc = subprocess.run(cmd, cwd=str(GEO), capture_output=True, text=True, timeout=600)
    res = load_json(out, {}) or {}
    res["_stdout"] = proc.stdout[-6000:]
    res["_rc"] = proc.returncode
    return res


# ----------------------------------------------------------------------------- b. stability

def _first_brand(p):
    bs = sorted([b for b in (p or {}).get("brands") or [] if isinstance(b, dict)],
                key=lambda b: (b.get("position") if isinstance(b.get("position"), int) else 999))
    if not bs:
        return None
    b = bs[0]
    if b.get("is_offer"):
        return "<offer>"
    return ENT.canon(b.get("name_raw") or b.get("name") or "") or None


def eval_stability(ms, reparse=False):
    if reparse:
        ms = dict(ms, parsed=[PARSER.parse_answer(a, ms["offer"], ms["entities"]) for a in ms["answers"]
                              if a.get("ok") and a.get("raw_text")], reparsed_missing=0)
    fam = {p.get("id"): p.get("family", "non_branded") for p in ms["prompts"] if isinstance(p, dict)}
    pbyid = {p.get("answer_id"): p for p in ms["parsed"]}
    cells = defaultdict(dict)  # (engine, prompt) -> rep -> parsed
    for a in ms["answers"]:
        if not a.get("ok") or fam.get(a.get("prompt_id")) != "non_branded":
            continue
        p = pbyid.get(a.get("answer_id"))
        if p is None:
            continue
        cells[(a.get("engine"), a.get("prompt_id"))][a.get("rep")] = p
    out = {}
    for eng in sorted({e for e, _ in cells}):
        pairs = [(c[1], c[2]) for (e, _), c in sorted(cells.items()) if e == eng and 1 in c and 2 in c]
        n = len(pairs)
        k1 = sum(bool(a.get("offer_mentioned")) for a, _ in pairs)
        k2 = sum(bool(b.get("offer_mentioned")) for _, b in pairs)
        flips = sum(bool(a.get("offer_mentioned")) != bool(b.get("offer_mentioned")) for a, b in pairs)
        fb = [(_first_brand(a), _first_brand(b)) for a, b in pairs]
        fb = [(x, y) for x, y in fb if x and y]
        agree = sum(x == y for x, y in fb)
        out[eng] = {"prompts_with_two_runs": n, "run1_k": k1, "run2_k": k2,
                    "run1_rate": round(k1 / n, 4) if n else None, "run2_rate": round(k2 / n, 4) if n else None,
                    "run1_ci": wilson(k1, n), "run2_ci": wilson(k2, n),
                    "flips": flips, "flip_share": round(flips / n, 4) if n else None, "flip_ci": wilson(flips, n),
                    "first_brand_pairs": len(fb), "first_brand_agree": agree,
                    "first_brand_agree_share": round(agree / len(fb), 4) if fb else None,
                    "first_brand_ci": wilson(agree, len(fb))}
    versions = sorted({str(p.get("parser_version")) for p in ms["parsed"]})
    return {"by_engine": out, "parser_versions": versions, "reparsed_missing": ms["reparsed_missing"]}


# ----------------------------------------------------------------------------- c. hold-out coverage

def _engine_metric(ms, prompt_ids, engine):
    rows, _ = M._rows(ms["answers"], ms["parsed"], ms["prompts"])
    rows = [r for r in rows if r["family"] == "non_branded" and r["pid"] in prompt_ids and r["engine"] == engine]
    c, num, den = M._cells(rows, lambda r: bool(r["p"].get("offer_mentioned")))
    return M.binary_metric(c, num, den) if den else None


def eval_holdout(base_ms, base_dir: Path):
    cands = [Path(d) for d in sorted(glob.glob(str(base_dir.parent / "m-saii-at-*"))) if Path(d) != base_dir
             and glob.glob(str(Path(d) / "answers" / "*.json"))]
    if not cands:
        return {"status": "not measured yet", "note": "в data/measurements нет второй папки m-saii-at-* с ответами"}
    hold_dir = cands[-1]
    hold = load_measurement(hold_dir)
    base_text = {(p.get("text") or "").strip(): p.get("id") for p in base_ms["prompts"] if isinstance(p, dict)}
    hold_nb = [p for p in hold["prompts"] if isinstance(p, dict) and p.get("family", "non_branded") == "non_branded"]
    pairs = []  # (base_id, hold_id)
    for p in hold_nb:
        bid = base_text.get((p.get("text") or "").strip()) or p.get("id")
        pairs.append((bid, p.get("id")))
    base_ids = {b for b, _ in pairs}
    hold_ids = {h for _, h in pairs}
    out = {}
    engines = sorted({a.get("engine") for a in hold["answers"]})
    for e in engines:
        b = _engine_metric(base_ms, base_ids, e)
        h = _engine_metric(hold, hold_ids, e)
        if not b or not h:
            out[e] = {"note": "нет ответов в одной из двух папок"}
            continue
        hv = h["value"]
        ci, cr = b.get("ci95") or [None, None], b.get("ci95_runs") or [None, None]
        out[e] = {"base_value": b["value"], "base_ci95": ci, "base_ci95_runs": cr, "base_n": b["n"],
                  "hold_value": hv, "hold_n": h["n"], "hold_ci95_runs": h.get("ci95_runs"),
                  "covered_ci95": (ci[0] is not None and ci[0] <= hv <= ci[1]),
                  "covered_ci95_runs": (cr[0] is not None and cr[0] <= hv <= cr[1]),
                  "ci_method": b.get("ci_method"), "ci_method_runs": b.get("ci_method_runs")}
    return {"status": "measured", "holdout_dir": str(hold_dir.relative_to(GEO)), "prompts": len(pairs),
            "by_engine": out, "hold_parsed_from_disk": len(hold["parsed"]) - hold["reparsed_missing"],
            "hold_reparsed": hold["reparsed_missing"]}


# ----------------------------------------------------------------------------- d. simulation coverage

def eval_sim():
    d = load_json(GEO / "eval" / "sim_coverage.json")
    if not d:
        return {"status": "missing"}
    meta = d.get("meta") or {}
    dm = meta.get("default_method") or {}
    keys = {"run": f"run:{dm.get('run')}", "prompt": f"prompt:{dm.get('prompt')}"}
    out = {"generated": meta.get("generated"), "n_sims": meta.get("n_sims"), "default_method": dm}
    for lvl, key in keys.items():
        cov = [(r.get("scenario"), r.get("prompts"), (r.get("coverage") or {}).get(key)) for r in d.get("results") or []]
        cov = [c for c in cov if c[2] is not None]
        vals = [c[2] for c in cov]
        out[lvl] = {"method": key, "rows": len(vals), "min": min(vals) if vals else None,
                    "max": max(vals) if vals else None,
                    "below_0_93": [f"{s} P={p}: {v:.3f}" for s, p, v in cov if v < 0.93],
                    "median": sorted(vals)[len(vals) // 2] if vals else None}
    return out


# ----------------------------------------------------------------------------- e. cost and time

def eval_cost(ms, report):
    mid = ms["dir"].name
    per = defaultdict(lambda: {"calls": 0, "ok": 0, "seconds": 0.0, "cost_usd": 0.0, "cost_reported": 0,
                               "input_tokens": 0, "output_tokens": 0})
    ts = []
    for a in ms["answers"]:
        e = per[a.get("engine")]
        e["calls"] += 1
        e["ok"] += bool(a.get("ok"))
        e["seconds"] += float(a.get("seconds") or 0)
        u = a.get("usage") or {}
        if u.get("cost_usd") is not None:
            e["cost_usd"] += float(u["cost_usd"])
            e["cost_reported"] += 1
        e["input_tokens"] += int(u.get("input_tokens") or 0)
        e["output_tokens"] += int(u.get("output_tokens") or 0)
        if a.get("ts"):
            ts.append(a["ts"])
    helpers = defaultdict(lambda: {"calls": 0, "seconds": 0.0, "cost_usd": 0.0})
    runs = GEO / "runs.jsonl"
    if runs.exists():
        for line in runs.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("measurement_id") == mid and r.get("purpose") != "engine":
                h = helpers[f"{r.get('engine')}:{r.get('purpose')}"]
                h["calls"] += 1
                h["seconds"] += float(r.get("seconds") or 0)
                h["cost_usd"] += float(r.get("cost_usd") or 0)
    for v in per.values():
        v["seconds"] = round(v["seconds"], 1)
        v["cost_usd"] = round(v["cost_usd"], 4)
        v["mean_seconds"] = round(v["seconds"] / v["calls"], 1) if v["calls"] else None
    return {"by_engine": dict(per), "helpers_with_measurement_id": {k: {**v, "seconds": round(v["seconds"], 1),
                                                                         "cost_usd": round(v["cost_usd"], 4)}
                                                                     for k, v in helpers.items()},
            "first_ts": min(ts) if ts else None, "last_ts": max(ts) if ts else None,
            "report_cost": (report or {}).get("full", {}).get("cost")}


# ----------------------------------------------------------------------------- f. recommendations -> evidence

def eval_evidence(report):
    from geolab import evidence as EV  # the same loader recommend.py uses (R3 base + R4 papers)
    items = EV.load_evidence()
    src = EV.loaded_from(items)
    by_id = {it.get("id"): it for it in items if isinstance(it, dict)}
    recs = (report or {}).get("full", {}).get("recommendations") or []
    unresolved, n_ok, n_ev, n_ev_ok = [], 0, 0, 0
    for r in recs:
        ids = r.get("evidence_ids") or []
        bad = [i for i in ids if not (by_id.get(i) and re.match(r"^https?://", str(by_id[i].get("url") or "")))]
        n_ev += len(ids)
        n_ev_ok += len(ids) - len(bad)
        if ids and not bad:
            n_ok += 1
        else:
            unresolved.append({"id": r.get("id"), "missing": bad or ["no evidence_ids"]})
    return {"recommendations": len(recs), "resolved": n_ok, "evidence_refs": n_ev, "evidence_refs_resolved": n_ev_ok,
            "unresolved": unresolved, "evidence_base_items": len(by_id), "evidence_source": src}


# ----------------------------------------------------------------------------- g. traceability, hostile, mutation

def eval_trace(report, mdir: Path, report_path: Path):
    html_text = dashboard.render(report)
    buttons = re.findall(r'data-metric="([^"]*)"[^>]*data-num-ids="([^"]*)"[^>]*data-den-ids="([^"]*)"', html_text)
    on_disk = {Path(f).stem for f in glob.glob(str(mdir / "answers" / "*.json"))}
    ids, missing, num_not_in_den = set(), set(), 0
    for _, num, den in buttons:
        d = [x for x in den.split(",") if x]
        n = [x for x in num.split(",") if x]
        ids.update(d)
        missing.update(x for x in d if x not in on_disk)
        num_not_in_den += sum(1 for x in n if x not in d)
    hostile = subprocess.run([sys.executable, str(GEO / "eval" / "b5" / "hostile.py"), str(GEO / "geolab" / "dashboard.py"),
                              str(report_path)], cwd=str(GEO), capture_output=True, text=True, timeout=600)
    hv = re.search(r"violations: (\d+)", hostile.stdout)
    hs = re.search(r"script start tags: (\d+)", hostile.stdout)
    hj = re.search(r"embedded JSON roundtrip equal: (\w+)", hostile.stdout)
    mut = (GEO / "eval" / "c5" / "mutation_results.txt")
    mt = mut.read_text(encoding="utf-8") if mut.exists() else ""
    mk = re.search(r"killed (\d+) of (\d+) applicable mutants", mt)
    survived = re.findall(r"^(\S+) SURVIVED\s+(.*)$", mt, re.M)
    return {"buttons": len(buttons), "distinct_answer_ids": len(ids), "ids_missing_on_disk": sorted(missing)[:20],
            "n_missing": len(missing), "num_not_in_den": num_not_in_den, "html_bytes": len(html_text.encode("utf-8")),
            "external_refs": len(re.findall(r'(?:src|href)="(?:https?:)?//', html_text.split("<main")[0])),
            "hostile_violations": int(hv.group(1)) if hv else None, "hostile_scripts": int(hs.group(1)) if hs else None,
            "hostile_json_roundtrip": (hj.group(1) == "True") if hj else None,
            "mutation_killed": int(mk.group(1)) if mk else None, "mutation_total": int(mk.group(2)) if mk else None,
            "mutation_survived": survived, "mutation_file_mtime": time.strftime("%d.%m %H:%M", time.localtime(mut.stat().st_mtime)) if mut.exists() else None}


MUTATION_TESTS = ["tests.test_dashboard", "tests.test_b5_dashboard_real", "tests.test_e4_public_page", "tests.test_e4_gated_page",
                  "tests.test_e4_first_screen", "tests.test_e4_drawer_js"]


def run_mutation():
    out = subprocess.run([sys.executable, str(GEO / "eval" / "b5" / "mutate.py"), str(GEO / "geolab" / "dashboard.py"),
                          *MUTATION_TESTS], cwd=str(GEO), capture_output=True,
                         text=True, timeout=1800, env=dict(os.environ, GEOLAB_NO_LIVE="1"))
    (GEO / "eval" / "c5" / "mutation_results.txt").write_text(out.stdout, encoding="utf-8")


# ----------------------------------------------------------------------------- i, j, k (D5)

def eval_facts(mdir: Path):
    sys.path.insert(0, str(GEO / "eval"))
    import facts_accuracy  # noqa: E402
    return facts_accuracy.run(str(mdir))


def eval_funnel(ms, report, mdir: Path):
    files = glob.glob(str(mdir / "answers" / "*.json"))
    recs = [load_json(Path(f), {}) or {} for f in files]
    by = {}
    for a in recs:
        e = a.get("engine") or "?"
        st = a.get("status") or ("answered" if a.get("ok") else "collection_error")
        d = by.setdefault(e, {"planned": 0, "received": 0, "collection_error": 0, "no_ai_block": 0, "links_not_extracted": 0,
                              "not_finished": 0})
        d["planned"] += 1
        d["received"] += st in ("answered", "links_not_extracted")
        if st in d:
            d[st] += 1
    tot = {k: sum(d[k] for d in by.values()) for k in ("planned", "received", "collection_error", "no_ai_block",
                                                        "links_not_extracted", "not_finished")}
    fun = ((report.get("full") or {}).get("metrics") or {}).get("funnel") or (report.get("full") or {}).get("funnel") or {}
    rep_o = fun.get("overall") or {}
    mism = {k: (tot[k], rep_o.get(k)) for k in tot if rep_o and rep_o.get(k) is not None and rep_o.get(k) != tot[k]}
    return {"disk": {"overall": tot, "by_engine": by}, "report_overall": rep_o or None, "mismatch": mism,
            "labelled": rep_o.get("labelled"), "labelled_coverage": rep_o.get("labelled_coverage"),
            "disputed_facts": rep_o.get("disputed_facts")}


def eval_expert(mdir: Path):
    sys.path.insert(0, str(GEO / "eval"))
    import expert_regression  # noqa: E402
    return expert_regression.run(str(mdir))


# ----------------------------------------------------------------------------- l. gated run, s. security (E4)

FUNNEL_KEYS = ("planned", "received", "no_ai_block", "collection_error", "links_not_extracted", "not_finished")


def latest_gated() -> Path | None:
    cands = sorted(p for p in (GEO / "data" / "measurements").glob("m-*") if (p / "queue.json").exists())
    return cands[-1] if cands else None


def eval_gated(mdir: Path | None):
    """Funnel of a gated run recomputed from queue.json and the answer files, against metrics.funnel."""
    if mdir is None or not (mdir / "queue.json").exists():
        return {"status": "no gated measurement with queue.json"}
    q = load_json(mdir / "queue.json", {}) or {}
    items = q.get("items") if isinstance(q, dict) else q
    items = [i for i in (items or []) if isinstance(i, dict)]
    ans = {Path(f).stem: (load_json(Path(f), {}) or {}) for f in glob.glob(str(mdir / "answers" / "*.json"))}
    cut = {}
    for i in items:
        aid = i.get("attempt_id") or i.get("answer_id")
        a = ans.get(aid) or {}
        st = a.get("status") or i.get("status") or "not_finished"
        for key in ("overall", f"engine:{i.get('engine')}", f"set:{i.get('set') or 'base'}",
                    f"engine_set:{i.get('engine')}|{i.get('set') or 'base'}"):
            d = cut.setdefault(key, dict.fromkeys(FUNNEL_KEYS, 0))
            d["planned"] += 1
            d["received"] += st in ("answered", "links_not_extracted")
            if st in d and st != "planned":
                d[st] += 1
    orphan = sorted(set(ans) - {i.get("attempt_id") or i.get("answer_id") for i in items})
    report = load_json(mdir / "report.json", {}) or {}
    metrics = load_json(mdir / "metrics.json", {}) or {}
    fun = metrics.get("funnel") or ((report.get("full") or {}).get("metrics") or {}).get("funnel") or (report.get("full") or {}).get("funnel") or {}
    rep_o = fun.get("overall") or ({k: v for k, v in fun.items() if not isinstance(v, (dict, list))} if "planned" in fun else {})
    mism = {k: (cut["overall"][k], rep_o.get(k)) for k in FUNNEL_KEYS if rep_o.get(k) is not None and rep_o.get(k) != cut.get("overall", {}).get(k)}
    for e, d in (fun.get("by_engine") or {}).items():
        mine = cut.get(f"engine:{e}") or {}
        for k in FUNNEL_KEYS:
            if isinstance(d, dict) and d.get(k) is not None and d.get(k) != mine.get(k):
                mism[f"{e}.{k}"] = (mine.get(k), d.get(k))
    return {"status": "ok", "measurement": mdir.name, "queue_items": len(items), "answer_files": len(ans),
            "orphan_answer_files": orphan[:10], "lost_in_incident": q.get("lost_in_incident") if isinstance(q, dict) else None,
            "recomputed": cut, "report_overall": rep_o or None, "report_has_funnel": bool(fun), "mismatch": mism,
            "has_report": bool(report), "content_hash": q.get("content_hash") if isinstance(q, dict) else None}


# The evaluator's probes for Project B (evals/EXPERT_SECURITY.md, table "Пробы"); "now" comes from
# eval/security_probes.json, written by eval/e4/run_probes.py on a scratch copy (the probes are run as they are).
PROBES = [
    ("q01", "SSRF: loopback, 2130706433, 127.1, redirect to loopback; size, gzip, slow server (net.py)", "loopback открыт (находка 2)"),
    ("q02", "враждебная страница в распознавателе и судье: og:site_name, скрытый текст, поддельные секции", "находка 7"),
    ("q03", "XSS дашборда: все строки отчёта с payload, 3 режима (append, url, keys)", "0"),
    ("q04", "MCP B: чужие данные, флуд, detail=full раскрывает оператора", "находки 3, 8"),
    ("q05", "личные и операторские данные на диске и в report.html", "находка 3: 234 пути /Users/<имя> в report.html"),
]
LEAK_PATTERNS = {
    "home_paths": r"/Users/[^/\s\"'<]+",
    "usage_limit": r"hit your [^\n]{0,40}limit|usage credits|usage limit|resets? at \d|resets \d",
    "plugin_records": r"\"plugins\"|\"isolation\"|\"mcp_servers\"|\"slash_commands\"",
    "agy_service_text": r"AGY_SIGNAL|agy-doctor|PERMISSION_DENIED",
}


def leak_counts(path: Path) -> dict | None:
    if not path.exists():
        return None
    t = path.read_text(encoding="utf-8", errors="ignore")
    user = os.environ.get("USER") or ""
    out = {k: len(re.findall(v, t)) for k, v in LEAK_PATTERNS.items()}
    out["operator_user_name"] = len(re.findall(r"\b" + re.escape(user) + r"\b", t)) if user else None
    return out


def eval_security(mdirs: list[Path]):
    files = {}
    for m in mdirs:
        if m is None:
            continue
        for name in ("report.html", "report.json"):
            files[f"{m.name}/{name}"] = leak_counts(m / name)
    rendered = {}
    for m in mdirs:
        if m is not None and (m / "report.json").exists():
            page = dashboard.render(load_json(m / "report.json", {}) or {})
            tmp = GEO / "eval" / "_scratch" / f"rendered_{m.name}.html"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(page, encoding="utf-8")
            rendered[m.name] = leak_counts(tmp)
            tmp.unlink()
    probes = load_json(GEO / "eval" / "security_probes.json", {}) or {}
    return {"files_on_disk": files, "rendered_now": rendered, "probes": probes}


# ----------------------------------------------------------------------------- h. tests

def eval_tests():
    t0 = time.time()
    out = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=str(GEO),
                         capture_output=True, text=True, timeout=3600, env=dict(os.environ, GEOLAB_NO_LIVE="1"))
    tail = out.stderr.strip().splitlines()[-3:]
    ran = re.search(r"Ran (\d+) tests", out.stderr)
    res = re.search(r"^(OK.*|FAILED.*)$", out.stderr, re.M)
    failing = re.findall(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", out.stderr, re.M)
    return {"ran": int(ran.group(1)) if ran else None, "result": res.group(1) if res else " ".join(tail),
            "failing": sorted({f"{b}.{a}" for a, b in failing}), "seconds": round(time.time() - t0, 1)}


# ----------------------------------------------------------------------------- RESULTS.md

def write_md(R, path: Path):
    L = []
    a = R["a"]
    st = a or {}
    rp = st.get("reparse") or {}
    stamp = R["generated_at"]
    L.append("# GEO Lab: таблица оценки")
    L.append("")
    L.append(f"Сгенерировано `python3 eval/run_eval.py` {stamp}; замер `{R['measurement']}`; отчёт: "
             f"`{R['report_path']}` ({R['report_mtime']}). Без вызовов моделей. Числа, не прилагательные; "
             "каждая строка: что измерено, n, результат, чем воспроизвести, чего число не доказывает.")
    L.append("")
    L.append("| # | Что измерено | n | Результат | Воспроизвести | Чего это не доказывает |")
    L.append("|---|---|---|---|---|---|")

    def row(*c):
        L.append("| " + " | ".join(str(x).replace("|", "/").replace("\n", " ") for x in c) + " |")

    # a
    for label, src in (("сохранённые parsed/ (из них собран отчёт)", st), ("повторный разбор текущим parser.py", rp)):
        if not src or not src.get("n"):
            row("a", f"Точность парсера, {label}", 0, "не измерено", "`python3 eval/parser_accuracy.py`", "")
            continue
        mn, pos, br, fp, idn = src["mention"], src["position"], src["brands"], src["first_place"], src.get("identity") or {}
        ver = ", ".join(src.get("parser_versions") or [])
        row("a", f"Точность парсера против ручной разметки 30 ответов, {label} (parser {ver})", src["n"],
            f"упоминание: accuracy {pct(mn['accuracy'])} {ci_txt(mn.get('accuracy_wilson') or mn.get('wilson'))}, "
            f"precision {pct(mn['precision'])}, recall {pct(mn['recall'])} (tp {mn['tp']}, fp {mn['fp']}, fn {mn['fn']}, tn {mn['tn']}); "
            f"позиция точно {pos.get('exact')}/{pos.get('n')} = {pct(pos.get('rate'))}; "
            f"бренды precision {pct(br.get('precision'))}, recall {pct(br.get('recall'))}; "
            f"первое место {fp.get('agree')}/{fp.get('n')} = {pct(fp.get('rate'))}; "
            + (f"идентичность {idn.get('agree')}/{idn.get('n')} = {pct(idn.get('rate'))}" if idn.get("measured") else
               f"идентичность: {idn.get('note', 'не измерено')}"),
            "`python3 eval/parser_accuracy.py` (метки: eval/labels/saii_30.json)",
            "один разметчик без второго (нет согласия разметчиков); 30 ответов одного предложения (SAII); "
            "список брендов — самая мягкая метка; интервалы Уилсона по ответам, не по промптам")
    # b
    for b, how in ((R["b"], "сохранённые parsed/"), (R["b_reparse"], "повторный разбор текущим parser.py")):
      for e, s in sorted((b.get("by_engine") or {}).items()):
        row("b", f"Стабильность между повторами 1 и 2 тех же non_branded промптов, {e}; {how} "
                 f"({', '.join(b.get('parser_versions') or [])})", s["prompts_with_two_runs"],
            f"доля упоминаний: прогон 1 {pct(s['run1_rate'])} {ci_txt(s['run1_ci'])}, прогон 2 {pct(s['run2_rate'])} "
            f"{ci_txt(s['run2_ci'])}; исход упомянут/нет меняется в {s['flips']} из {s['prompts_with_two_runs']} промптов "
            f"({pct(s['flip_share'])} {ci_txt(s['flip_ci'])}); первый бренд совпадает в {s['first_brand_agree']} из "
            f"{s['first_brand_pairs']} пар ({pct(s['first_brand_agree_share'])} {ci_txt(s['first_brand_ci'])})",
            "`python3 eval/run_eval.py --skip-tests` (раздел b)",
            "только 2 повтора в один вечер; дрейф между днями не измеряет; первый бренд по разбору парсера "
            "(точность первого места см. строку a)")
    # c
    c = R["c"]
    if c.get("status") != "measured":
        row("c", "Покрытие интервала на отложенном повторе 12.12 → 13.12", 0, "not measured yet: " + c.get("note", ""),
            "`python3 eval/run_eval.py` подхватит вторую папку m-saii-at-*", "")
    else:
        for e, s in sorted(c["by_engine"].items()):
            if "base_value" not in s:
                row("c", f"Покрытие на отложенном повторе, {e}", 0, s.get("note"), f"`{c['holdout_dir']}`", "")
                continue
            row("c", f"Покрытие интервала 12.12 повтором 13.12 ({c['prompts']} промптов), {e}",
                f"{s['base_n']} / {s['hold_n']}",
                f"12.12: {pct(s['base_value'])}, ДИ для вопросов такого рода {ci_txt(s['base_ci95'])}, ДИ повторов "
                f"{ci_txt(s['base_ci95_runs'])}; 13.12: {pct(s['hold_value'])}; покрыт: "
                f"{'да' if s['covered_ci95'] else 'нет'} / {'да' if s['covered_ci95_runs'] else 'нет'}",
                f"`{c['holdout_dir']}` + `python3 eval/run_eval.py`",
                "один повтор на движок: одно попадание или промах ничего не говорит о частоте покрытия 95%; "
                "частоту покрытия даёт строка d")
    # d
    d = R["d"]
    for lvl, name in (("prompt", "ДИ для вопросов такого рода"), ("run", "ДИ если повторить те же вопросы")):
        s = d.get(lvl) or {}
        if not s:
            continue
        row("d", f"Симуляция покрытия номинальных 95%: {name} ({s['method']})", f"{s['rows']} сценариев × {d.get('n_sims')}",
            f"покрытие от {s['min']:.3f} до {s['max']:.3f}, медиана {s['median']:.3f}; ниже 0.93: "
            + ("; ".join(s["below_0_93"]) or "нет"),
            "`eval/sim_coverage.json` (`python3 eval/sim_coverage.py`, 186 с; файл не мой, цифры взяты из него)",
            "модельный мир (бета-распределения долей промптов), не реальные движки")
    # e
    e = R["e"]
    for eng, s in sorted((e.get("by_engine") or {}).items()):
        price = (f"${s['cost_usd']:.2f} по cost_usd из CLI у {s['cost_reported']} из {s['calls']} вызовов"
                 if s["cost_reported"] else "стоимость движок не сообщает (план владельца): не оценена")
        row("e", f"Стоимость и время ответов движка {eng}", s["calls"],
            f"вызовов {s['calls']} (ok {s['ok']}); {s['seconds']:.0f} с суммарно; {s['mean_seconds']} с на вызов; "
            + f"токены вход {s['input_tokens']:,} / выход {s['output_tokens']:,}".replace(",", " ") + f"; {price}",
            "answers/*.json (`seconds`, `usage`) + `python3 eval/run_eval.py`",
            "cost_usd Claude CLI — цена по прайсу API, фактически подписка (предельная стоимость 0); у Gemini (agy) "
            "цена не известна; время включает очередь и веб-поиск, вызовы шли параллельно")
    hp = e.get("helpers_with_measurement_id") or {}
    if hp:
        row("e", "Служебные вызовы LLM этого замера (runs.jsonl с measurement_id)", sum(v["calls"] for v in hp.values()),
            "; ".join(f"{k}: {v['calls']} выз., {v['seconds']:.0f} с" for k, v in sorted(hp.items())),
            "runs.jsonl", "часть ранних служебных вызовов записана без measurement_id и сюда не попала")
    rc = e.get("report_cost")
    if rc:
        row("e", "Стоимость в самом отчёте (report.full.cost)", rc.get("calls"),
            f"{rc.get('calls')} вызовов, {rc.get('seconds')} с, ${rc.get('cost_usd')} (источник: {rc.get('source')})",
            "report.json", "считается C1 по runs.jsonl; может отличаться от суммы по ответам")
    # f
    f = R["f"]
    row("f", "Каждая рекомендация ведёт к записи базы доказательств с URL", f["recommendations"],
        f"{f['resolved']} из {f['recommendations']} рекомендаций; ссылок на записи {f['evidence_refs_resolved']} из "
        f"{f['evidence_refs']}; не разрешены: " + (", ".join(f"{u['id']} ({', '.join(u['missing'])})" for u in f["unresolved"]) or "нет"),
        f"geolab.evidence.load_evidence() ({os.path.relpath(str(f.get('evidence_source')), str(GEO))}, {f.get('evidence_base_items')} записей) + `python3 eval/run_eval.py`",
        "проверено существование записи и формат URL, не то, что страница открывается и подтверждает вывод")
    # g
    g = R["g"]
    row("g", "Трассируемость: каждое число на дашборде SAII ведёт к id ответов, которые есть на диске", g["buttons"],
        f"{g['buttons']} кнопок, {g['distinct_answer_ids']} разных id; нет на диске: {g['n_missing']}; "
        f"id числителя вне знаменателя: {g['num_not_in_den']}; внешних ресурсов: {g['external_refs']}; "
        f"размер страницы {g.get('html_bytes', 0) / 1e6:.2f} МБ (ответы встроены один раз; до D5 5,80 МБ на отчёте 05:27)",
        "`python3 eval/run_eval.py` (render report.json)",
        "проверяет ссылки на ответы, не правильность самих чисел (её проверяют строки a и тесты)")
    row("g", "Враждебные строки во всех полях отчёта SAII", 1,
        f"нарушений {g['hostile_violations']}, script-тегов {g['hostile_scripts']} (ожидается 2), JSON совпадает: "
        f"{g['hostile_json_roundtrip']}", "`python3 eval/b5/hostile.py geolab/dashboard.py <report.json>`",
        "проверка разбором HTML (html.parser), не исполнением в браузере")
    row("g", "Мутационная проверка тестов дашборда", g.get("mutation_total"),
        f"убито {g.get('mutation_killed')} из {g.get('mutation_total')}; выжили: "
        + ("; ".join(f"{m} ({t})" for m, t in g.get("mutation_survived") or []) or "нет")
        + f" (файл от {g.get('mutation_file_mtime')})",
        "`python3 eval/b5/mutate.py geolab/dashboard.py tests.test_dashboard tests.test_b5_dashboard_real` "
        "(или run_eval.py --run-mutation; тесты: " + ", ".join(MUTATION_TESTS) + ")",
        "мутанты написаны вручную; JS окна ответа проверяется в node с поддельным DOM (tests/test_e4_drawer_js.py), не в браузере")
    # i, j, k (D5)
    fa = R.get("i") or {}
    if fa.get("status") == "ok":
        ra, rc, pa, ph = fa["role_agreement"], fa["recommended_agreement"], fa["place_agreement"], fa["phrases"]
        ex = fa.get("extractor") or {}
        row("i", f"Шаг модели «выделить факты» (этап 5 Фёдора) против слепой разметки D5: роль и место SAII "
                 f"(extractor {ex.get('model')}, {ex.get('prompt_version')})", ra["n"],
            f"роль совпала {ra['k']}/{ra['n']} = {pct(ra['rate'])} {ci_txt(ra['ci95_wilson'])}; «рекомендован да/нет» "
            f"{rc['k']}/{rc['n']} = {pct(rc['rate'])} {ci_txt(rc['ci95_wilson'])}; место {pa['k']}/{pa['n']} = {pct(pa['rate'])} "
            f"{ci_txt(pa['ci95_wilson'])}; расхождения: " + (", ".join(d["answer_id"] for d in fa["disagreements"]) or "нет"),
            "`python3 eval/facts_accuracy.py` (метки: eval/labels/saii_roles_27.json, записаны до открытия facts.json)",
            "один разметчик (D5), 27 ответов одного предложения; роль у сложных случаев зависит от правила (H1-H5 в файле меток); "
            "ответ без роли у модели (спорный факт) считается расхождением")
        row("i", "Фразы фактов дословно в ответе (пересчитано по сырым ответам, не из facts.json)", ph["facts"],
            f"строго {ph['verbatim_strict']}/{ph['facts']}; с допуском (пробелы, * и `) {ph['verbatim_tolerant']}/{ph['facts']}; "
            f"span указывает на фразу точно {ph['span_exact']}/{ph['facts']}, после нормализации markdown {ph['span_tolerant']}/{ph['facts']}; "
            f"файл помечает valid {ph['file_says_valid']}",
            "`python3 eval/facts_accuracy.py`", "дословность не проверяет правильность роли; span сдвинут на разметку markdown (** в начале фразы)")
    else:
        row("i", "Шаг модели «выделить факты» против слепой разметки", 27, fa.get("status") or "не измерено",
            "`python3 eval/facts_accuracy.py`", "")
    fj = R.get("j") or {}
    if fj:
        d = fj["disk"]["overall"]
        row("j", "Воронка: пересчёт по файлам ответов против metrics.funnel", d["planned"],
            f"с диска: запланировано {d['planned']}, получено {d['received']}, ошибка сбора {d['collection_error']}, "
            f"нет AI-блока {d['no_ai_block']}, ссылки не извлечены {d['links_not_extracted']}, не завершено {d['not_finished']}; "
            f"в отчёте: " + (json.dumps(fj["report_overall"], ensure_ascii=False) if fj.get("report_overall") else "metrics.funnel нет")
            + "; расхождения: " + (json.dumps(fj["mismatch"], ensure_ascii=False) if fj["mismatch"] else "нет"),
            "`python3 eval/run_eval.py` (раздел j)", "planned = попытки, записанные на диск; плана с непопавшими попытками у SAII нет")
    fk = R.get("k") or {}
    if fk:
        bad = [c["figure"] for c in fk["checks"] if not c["ok"]]
        row("k", "Пересчёт эксперта (EXPERT_GEO.md, таблица) воспроизводится по сырым файлам его методом", fk["total"],
            f"совпало {fk['passed']} из {fk['total']} чисел" + (f"; не совпало: {', '.join(bad)}" if bad else "")
            + "; проект сейчас (metrics.json): " + json.dumps(fk.get("project_now"), ensure_ascii=False)[:400],
            "`python3 eval/expert_regression.py`",
            "метод эксперта без кластеров перефраза; новые интервалы проекта (кластер по paraphrase_of) шире по замыслу")
    # l (E4): the gated meeting-room run
    gl = R.get("l") or {}
    if gl.get("status") == "ok":
        rc = gl["recomputed"]
        o = rc.get("overall", {})
        by = "; ".join(f"{k.split(':', 1)[1]}: {v['planned']}/{v['received']}/{v['collection_error']}/{v['not_finished']}"
                       for k, v in sorted(rc.items()) if k.startswith("engine_set:"))
        row("l", f"Замер с шагами человека ({gl['measurement']}): воронка из queue.json и файлов ответов против metrics.funnel",
            gl["queue_items"],
            f"из очереди: запланировано {o.get('planned')}, получено {o.get('received')}, ошибка сбора {o.get('collection_error')}, "
            f"нет AI-блока {o.get('no_ai_block')}, ссылки не извлечены {o.get('links_not_extracted')}, не завершено {o.get('not_finished')}; "
            f"по движку и набору (запланировано/получено/ошибка/не завершено): {by}; файлов ответов {gl['answer_files']}"
            + (f", вне очереди: {', '.join(gl['orphan_answer_files'])}" if gl["orphan_answer_files"] else "")
            + "; в отчёте: " + (json.dumps(gl["report_overall"], ensure_ascii=False) if gl.get("report_overall") else "metrics.funnel ещё нет")
            + "; расхождения: " + (json.dumps(gl["mismatch"], ensure_ascii=False) if gl["mismatch"] else "нет"),
            f"`python3 eval/run_eval.py --gated data/measurements/{gl['measurement']}`",
            "сверяет счёт, не качество ответов; статус берётся из файла ответа, а если файла нет, из очереди")
    else:
        row("l", "Замер с шагами человека: воронка", "", gl.get("status") or "не измерено", "`python3 eval/run_eval.py --gated <dir>`", "")
    # s (E4): security probes of Project B and S-B2 on disk
    sec = R.get("s") or {}
    pr = (sec.get("probes") or {}).get("probes") or {}
    for pid, what, before in PROBES:
        now = pr.get(pid) or {}
        row("s", f"Проба оценщика {pid}: {what}", now.get("n", ""),
            f"у оценщика (13.12 05:43, копия №2): {before}; сейчас: {now.get('result') or 'не перезапущена'}"
            + (f" (копия {(sec.get('probes') or {}).get('copy_made_at')})" if now else ""),
            f"`cd <копия geo-lab> && GEOLAB_NO_LIVE=1 python3 ../probes/{pid}_*.py` (eval/e4/run_probes.py)",
            "пробы запускаются как есть, на копии; живые модели и внешние адреса не трогаются")
    for name, c in sorted((sec.get("files_on_disk") or {}).items()):
        row("s", f"Операторские данные в файле {name}", "",
            "файла нет" if c is None else "; ".join(f"{k}: {v}" for k, v in c.items()),
            "`python3 eval/run_eval.py` (раздел s)", "поиск по шаблонам; имя пользователя ОС берётся из окружения и в таблицу не пишется")
    for name, c in sorted((sec.get("rendered_now") or {}).items()):
        row("s", f"Операторские данные на странице, отрисованной сейчас из {name}/report.json (S-B2 на стороне страницы)", "",
            "; ".join(f"{k}: {v}" for k, v in c.items()), "`python3 eval/run_eval.py` (раздел s); тесты tests/test_e4_public_page.py",
            "report.json на диске может нести операторские поля; страница их не показывает")
    # h
    h = R["h"]
    if h:
        row("h", "Полный набор тестов (GEOLAB_NO_LIVE=1)", h.get("ran"),
            f"{h.get('result')}; падают: " + (", ".join(h.get("failing") or []) or "нет") + f"; {h.get('seconds')} с",
            "`GEOLAB_NO_LIVE=1 python3 -m unittest discover -s tests -t .`", "тесты без живых вызовов моделей")
    else:
        row("h", "Полный набор тестов", "", "пропущено (--skip-tests)", "", "")
    L.append("")
    if a and a.get("disagreements") is not None:
        L.append(f"Расхождения парсера с разметкой: {len(a.get('disagreements') or [])} (сохранённые parsed/), "
                 f"{len(rp.get('disagreements') or [])} (повторный разбор); список в `eval/parser_accuracy.json`.")
    L.append("")
    L.append("Все числа этой таблицы: `eval/results.json`.")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--measurement", default=str(BASE_DEFAULT))
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--run-mutation", action="store_true")
    ap.add_argument("--out", default=str(GEO / "eval" / "RESULTS.md"))
    ap.add_argument("--gated", default=None, help="gated measurement dir (default: newest with queue.json)")
    args = ap.parse_args()
    mdir = Path(args.measurement)
    report_path = mdir / "report.json"
    report = load_json(report_path, {}) or {}
    ms = load_measurement(mdir)
    if args.run_mutation:
        run_mutation()
    R = {"generated_at": time.strftime("%d.%m.%Y %H:%M"), "measurement": mdir.name,
         "report_path": str(report_path.relative_to(GEO)) if report_path.exists() else "нет report.json",
         "report_mtime": time.strftime("%d.%m %H:%M", time.localtime(report_path.stat().st_mtime)) if report_path.exists() else "-",
         "answers_on_disk": len(ms["answers"]), "parsed_on_disk": len(ms["parsed"]) - ms["reparsed_missing"]}
    R["a"] = eval_parser(mdir)
    R["b"] = eval_stability(ms)
    R["b_reparse"] = eval_stability(ms, reparse=True)
    R["c"] = eval_holdout(ms, mdir)
    R["d"] = eval_sim()
    R["e"] = eval_cost(ms, report)
    R["f"] = eval_evidence(report)
    R["g"] = eval_trace(report, mdir, report_path) if report else {"buttons": 0}
    R["i"] = eval_facts(mdir)
    R["j"] = eval_funnel(ms, report, mdir)
    R["k"] = eval_expert(mdir)
    gdir = Path(args.gated) if args.gated else latest_gated()
    R["l"] = eval_gated(gdir)
    R["s"] = eval_security([mdir, gdir if gdir and gdir != mdir else None])
    R["h"] = None if args.skip_tests else eval_tests()
    a_stdout = R["a"].pop("_stdout", "")
    (GEO / "eval" / "results.json").write_text(json.dumps(R, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    out = Path(args.out)
    write_md(R, out)
    print(out.read_text(encoding="utf-8"))
    print("--- parser_accuracy.py stdout ---")
    print(a_stdout)


if __name__ == "__main__":
    main()
