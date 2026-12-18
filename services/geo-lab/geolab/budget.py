"""Call log and call cap.

Every scripted model call (engine or helper, failed calls and retries included) appends one
JSON line to geo-lab/runs.jsonl ($GEOLAB_RUNS overrides; tests use a temp file).
The cap is the number of lines: $GEOLAB_CALL_CAP, default 480 (final round cap, 13.12 14:00).
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone

from . import runs_path

DEFAULT_CAP = 480
_LOCK = threading.Lock()

try:  # POSIX file lock so parallel processes do not interleave lines
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None


class BudgetExceeded(RuntimeError):
    pass


def cap() -> int:
    try:
        return int(os.environ.get("GEOLAB_CALL_CAP", DEFAULT_CAP))
    except ValueError:
        return DEFAULT_CAP


def calls_used() -> int:
    p = runs_path()
    try:
        with open(p, encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip())
    except FileNotFoundError:
        return 0


def check(n: int = 1):
    """Raise BudgetExceeded if n more calls would pass the cap."""
    used = calls_used()
    if used + n > cap():
        raise BudgetExceeded(f"call cap reached: {used} used + {n} > cap {cap()} (runs.jsonl {runs_path()})")
    return used


_SECRET_KEYS = ("key", "token", "authorization", "secret", "password")


def log_run(engine: str, model, purpose: str, ok: bool, seconds: float, **extra) -> dict:
    """Append one call line. Extra keys: measurement_id, answer_id, input_tokens, output_tokens,
    cost_usd, error, attempt, ... Keys that look like secrets are refused."""
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "engine": engine,
        "model": model,
        "purpose": purpose,
        "ok": bool(ok),
        "seconds": round(float(seconds or 0.0), 3),
        "builder": os.environ.get("GEOLAB_BUILDER", "unknown"),
    }
    for k, v in extra.items():
        if any(s in k.lower() for s in _SECRET_KEYS) and not k.endswith("_tokens"):
            raise ValueError(f"refusing to log secret-like key {k!r}")
        if v is not None:
            rec[k] = v
    line = json.dumps(rec, ensure_ascii=False)
    p = runs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with open(p, "a", encoding="utf-8") as fh:
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(line + "\n")
            fh.flush()
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_UN)
    return rec


def read_runs(measurement_id: str | None = None) -> list:
    out = []
    try:
        with open(runs_path(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if measurement_id is None or r.get("measurement_id") == measurement_id:
                    out.append(r)
    except FileNotFoundError:
        pass
    return out


def summarise(measurement_id: str | None = None) -> dict:
    runs = read_runs(measurement_id)

    def tot(k):
        vals = [r.get(k) for r in runs if isinstance(r.get(k), (int, float))]
        return round(sum(vals), 6) if vals else None

    return {"calls": len(runs), "seconds": round(sum(float(r.get("seconds") or 0) for r in runs), 3),
            "input_tokens": tot("input_tokens"), "output_tokens": tot("output_tokens"),
            "cost_usd": tot("cost_usd")}
