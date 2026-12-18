"""`cb eval` entry point (C4).

    uv run cb eval                 offline: E1, E3 (offline), E4, E5, E7 (mock), E8, E9; zero model calls
    uv run cb eval --live          the live parts (E2, E3 control, E6 judge) through claude -p; needs the flag
    uv run cb eval --report-only   rebuild eval/results/RESULTS.md from the raw JSON, nothing is run
    options: --only e1,e3,...  --no-mcp  --keep-tmp

Raw results: eval/results/offline.json, eval/results/live.json; the table: eval/results/RESULTS.md.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import PROJECT_DIR, RESULTS_DIR, load_json, sentinels, write_result  # noqa: E402

OFFLINE = ("e1", "e3", "e4", "e5", "e7", "e8", "e9")


def run_offline(only: set[str], mcp: bool, keep_tmp: bool) -> dict:
    os.environ["CB_FORBID_LIVE"] = "1"  # offline means offline: any real call raises
    import offline
    tmp = Path(tempfile.mkdtemp(prefix="cb-eval-"))
    os.environ["CB_RUNS_FILE"] = str(tmp / "runs.jsonl")  # mock calls are not logged anyway; never touch the real log
    out = {"kind": "offline", "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "sentinels": sentinels(), "timings": {}, "errors": {}}
    t_all = time.perf_counter()
    steps = [("e1", lambda: offline.e1(tmp, mcp=mcp)), ("e3", lambda: offline.e3_offline(tmp)),
             ("e4", lambda: offline.e4(tmp)), ("e5", lambda: offline.e5(tmp, out.get("e4") or {}, tmp)),
             ("e7", lambda: offline.e7(tmp)), ("e8", lambda: offline.e8(tmp)), ("e9", lambda: offline.e9(tmp))]
    for name, fn in steps:
        if only and name not in only:
            continue
        t0 = time.perf_counter()
        try:
            out[name] = fn()
        except Exception as e:  # a missing dependency is a visible failure, not a crash of the whole eval
            out["errors"][name] = f"{type(e).__name__}: {e}"
            out[name] = {"error": out["errors"][name], "traceback": traceback.format_exc()[-2000:]}
        out["timings"][name] = round(time.perf_counter() - t0, 2)
        print(f"  {name}: {out['timings'][name]} s" + (f"  ERROR {out['errors'][name]}" if name in out["errors"] else ""),
              flush=True)
    out["seconds"] = round(time.perf_counter() - t_all, 2)
    if out.get("e4"):
        out["e4"].pop("_states", None)
        out["e4"].pop("_runs", None)
    if keep_tmp:
        out["tmp"] = str(tmp)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def run_live(only: set[str]) -> dict:
    if os.environ.get("CB_FORBID_LIVE") == "1":
        raise SystemExit("cb eval --live: CB_FORBID_LIVE=1 is set; unset it to run live calls")
    os.environ["CB_BUILDER"] = "C4"
    import live
    budget = live.C4Budget()
    tmp = Path(tempfile.mkdtemp(prefix="cb-eval-live-"))
    prev = load_json(RESULTS_DIR / "live.json") if (RESULTS_DIR / "live.json").exists() else {}
    out = {**prev, "kind": "live", "sentinels": sentinels(), "errors": prev.get("errors", {})}
    out["started_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    used0 = budget.used()
    for name, fn in (("e2", lambda: live.e2(tmp, budget)), ("e3c", lambda: live.e3_control(tmp, budget)),
                     ("e6", lambda: live.e6(tmp, budget, out.get("e2")))):
        if only and name not in only:
            continue
        t0 = time.perf_counter()
        try:
            out[name] = fn()
            out["errors"].pop(name, None)
        except Exception as e:
            out["errors"][name] = f"{type(e).__name__}: {e}"
            out[name] = {"error": out["errors"][name], "traceback": traceback.format_exc()[-2000:]}
        print(f"  {name}: {round(time.perf_counter() - t0, 1)} s, C4 calls so far {budget.used()}", flush=True)
    out["calls"] = {"this_invocation": budget.used() - used0, "c4_total": budget.used(), "c4_cap": budget.cap,
                    "opus_total": budget.opus_used}
    shutil.rmtree(tmp, ignore_errors=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cb eval")
    ap.add_argument("--live", action="store_true", help="run the live parts (claude -p, budgeted)")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--only", default="", help="comma list, e.g. e1,e3 (live: e2,e3c,e6)")
    ap.add_argument("--no-mcp", action="store_true", help="E1 without the MCP stdio transport")
    ap.add_argument("--keep-tmp", action="store_true")
    a = ap.parse_args(argv)
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    import report
    if a.report_only:
        p = report.write()
        print(f"table: {p}")
        return 0
    if a.live:
        print("cb eval --live: E2, E3 control, E6 judge (claude -p, C4 budget)")
        out = run_live(only)
        write_result("live.json", out)
    else:
        print("cb eval: offline (zero model calls)")
        out = run_offline(only, mcp=not a.no_mcp, keep_tmp=a.keep_tmp)
        if only and (RESULTS_DIR / "offline.json").exists():  # partial run: merge into the previous raw file
            prev = load_json(RESULTS_DIR / "offline.json")
            prev.update({k: v for k, v in out.items() if k not in ("timings", "errors")})
            prev.setdefault("timings", {}).update(out["timings"])
            prev["errors"] = {**{k: v for k, v in prev.get("errors", {}).items() if k not in out["timings"]},
                              **out["errors"]}
            out = prev
        write_result("offline.json", out)
        print(f"offline total {out.get('seconds')} s")
    p = report.write()
    print(f"raw: {RESULTS_DIR}/{'live' if a.live else 'offline'}.json   table: {p}")
    print(report.headline())
    red = [k for k, ok in report.verdicts(load_json(RESULTS_DIR / "offline.json")).items() if not ok] \
        if (RESULTS_DIR / "offline.json").exists() and not a.live else []
    return 1 if (out.get("errors") or red) else 0


if __name__ == "__main__":
    sys.exit(main())
