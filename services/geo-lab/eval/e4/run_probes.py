"""E4: re-run the evaluator's Project B probes (evals/_scratch_sec/probes/q01..q05) as they are, on a scratch copy.

    python3 eval/e4/run_probes.py <scratch dir outside ROOT>

The copy is made with shutil.copytree (no symlinks followed out of the tree); each probe runs with cwd = the copy and
GEOLAB_NO_LIVE=1, timeout 300 s. Probes start their own listeners on 127.0.0.1 and never call a model. Output goes to
eval/e4/probe_out/<probe>.txt with the operator's user name and home paths masked; eval/security_probes.json gets the
run metadata (the one-line results are written by hand after reading the outputs).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

GEO = Path(__file__).resolve().parents[2]
PROBES = GEO.parent / "evals" / "_scratch_sec" / "probes"
RUN = ["q01_ssrf_fetch.py", "q02_recognise_and_judge.py", "q03_dashboard_fuzz.py", "q04_mcp_server.py", "q05_data_pii.py"]


def mask(t: str) -> str:
    user = os.environ.get("USER") or "\0"
    t = re.sub(r"/Users/[^/\s\"']+", "/Users/<name>", t)
    return t.replace(user, "<user>")


def main():
    scratch = Path(sys.argv[1]).resolve()
    if str(scratch).startswith(str(GEO.parent)):
        sys.exit("scratch dir must be outside ROOT")
    copy = scratch / f"geo-lab-copy-{time.strftime('%H%M%S')}"
    shutil.copytree(GEO, copy, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "_scratch"))
    made = time.strftime("%d.%m %H:%M")
    out_dir = GEO / "eval" / "e4" / "probe_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"copy_made_at": made, "copy_path": "<scratch>/" + copy.name, "runs": {}}
    for p in RUN:
        t0 = time.time()
        try:
            r = subprocess.run([sys.executable, str(PROBES / p)], cwd=str(copy), capture_output=True, text=True, timeout=300,
                               env=dict(os.environ, GEOLAB_NO_LIVE="1"))
            text, rc = r.stdout + ("\n--- stderr ---\n" + r.stderr[-3000:] if r.stderr.strip() else ""), r.returncode
        except subprocess.TimeoutExpired as e:
            text, rc = f"TIMEOUT after 300 s\n{(e.stdout or '')[-3000:] if isinstance(e.stdout, str) else ''}", -1
        (out_dir / (p[:-3] + ".txt")).write_text(mask(text), encoding="utf-8")
        meta["runs"][p[:3]] = {"rc": rc, "seconds": round(time.time() - t0, 1), "output": f"eval/e4/probe_out/{p[:-3]}.txt"}
        print(p, "rc", rc, round(time.time() - t0, 1), "s")
    old = {}
    sp = GEO / "eval" / "security_probes.json"
    if sp.exists():
        old = json.loads(sp.read_text(encoding="utf-8"))
    old.update(meta)
    sp.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(copy, ignore_errors=True)


if __name__ == "__main__":
    main()
