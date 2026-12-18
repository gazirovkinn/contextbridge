"""runs.jsonl: one line per real model call, budget cap, forbid-live switch (DESIGN section 9).

- `CB_RUNS_FILE` overrides the path (tests use a temp file); default `<project>/runs.jsonl`.
- `CB_FORBID_LIVE=1`: any real call raises LiveCallForbidden before anything runs.
- Hard cap: 300 `claude-cli` lines (settings `live_call_cap` / env `CB_LIVE_CALL_CAP` may lower it) in runs.jsonl (failed calls and retries count). In-flight calls hold a
  reservation so that parallel callers cannot overshoot the cap.
- `CB_BUILDER` env goes into the `builder` field; `CB_RUN_ID` into `run_id` when the caller passes none.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .base import BudgetExceeded, LiveCallForbidden

PROJECT_DIR = Path(__file__).resolve().parent.parent.parent
CLAUDE_CLI_CAP = 300  # hard ceiling (DESIGN 16.1; raised from 200 to the project cap of round 3, LEAD-A3 14.12); settings.live_call_cap / CB_LIVE_CALL_CAP can only lower it
CAPPED_ENGINES = ("claude-cli",)


def cap_for(engine: str) -> int | None:
    if engine not in CAPPED_ENGINES:
        return None
    from .. import settings
    return min(CLAUDE_CLI_CAP, int(settings.get("live_call_cap", CLAUDE_CLI_CAP)))
_STALE_RESERVATION_S = 15 * 60


def runs_path() -> Path:
    return Path(os.environ.get("CB_RUNS_FILE") or PROJECT_DIR / "runs.jsonl")


def _sidecar(path: Path, suffix: str) -> Path:
    return path.with_name(f".{path.name}{suffix}")


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(_sidecar(path, ".lock"), "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def check_live_allowed() -> None:
    if os.environ.get("CB_FORBID_LIVE") == "1":
        raise LiveCallForbidden("real model call attempted while CB_FORBID_LIVE=1")


def count_lines(engine: str, path: Path | None = None) -> int:
    path = path or runs_path()
    if not path.exists():
        return 0
    n = 0
    for line in path.read_text("utf-8").splitlines():
        try:
            if json.loads(line).get("engine") == engine:
                n += 1
        except json.JSONDecodeError:
            continue
    return n


def _read_inflight(path: Path) -> dict:
    p = _sidecar(path, ".inflight")
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text("utf-8"))
    except json.JSONDecodeError:
        return {}
    now = time.time()
    return {k: v for k, v in data.items() if now - v.get("t", 0) < _STALE_RESERVATION_S}


def _write_inflight(path: Path, data: dict) -> None:
    _sidecar(path, ".inflight").write_text(json.dumps(data), "utf-8")


def reserve(engine: str, path: Path | None = None) -> str:
    """Check forbid-live and the cap, then hold a reservation. Returns a token for `record`."""
    check_live_allowed()
    path = path or runs_path()
    with _locked(path):
        inflight = _read_inflight(path)
        cap = cap_for(engine)
        if cap is not None:
            used = count_lines(engine, path) + sum(1 for v in inflight.values() if v.get("engine") == engine)
            if used >= cap:
                raise BudgetExceeded(f"{engine} cap of {cap} calls reached ({used} used)")
        token = secrets.token_hex(6)
        inflight[token] = {"engine": engine, "t": time.time()}
        _write_inflight(path, inflight)
    return token


def remaining(engine: str = "claude-cli", path: Path | None = None) -> int | None:
    path = path or runs_path()
    cap = cap_for(engine)
    if cap is None:
        return None
    return max(0, cap - count_lines(engine, path))


def record(token: str | None, *, engine: str, model: str, purpose: str, ok: bool, seconds: float,
           tokens_in: int | None = None, tokens_out: int | None = None, cost_usd: float | None = None,
           run_id: str | None = None, error: str | None = None, path: Path | None = None) -> dict:
    """Append one line atomically (flock + single write) and release the reservation."""
    path = path or runs_path()
    line = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "engine": engine, "model": model,
            "purpose": purpose, "ok": bool(ok), "seconds": round(float(seconds), 3),
            "tokens_in": tokens_in, "tokens_out": tokens_out, "cost_usd": cost_usd,
            "run_id": run_id or os.environ.get("CB_RUN_ID"), "builder": os.environ.get("CB_BUILDER")}
    if error:
        line["error"] = str(error)[:200]
    with _locked(path):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        if token:
            inflight = _read_inflight(path)
            inflight.pop(token, None)
            _write_inflight(path, inflight)
    return line
