"""Project settings (DESIGN 16.1): `contextbridge/settings.json`, read through `get()`.

    get()                       -> whole settings dict (defaults merged with the file, env overrides applied)
    get("asked.match_weight")   -> one value by dotted path
Env overrides:
    CB_SETTINGS_FILE        other settings file (tests)
    CB_ASKED_MATCH_WEIGHT   asked.match_weight (float)
    CB_LIVE_CALL_CAP        live_call_cap (int; may only LOWER the cap)
`live_call_cap` is clamped to HARD_LIVE_CALL_CAP (300): settings and env can lower it, never raise it.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

HARD_LIVE_CALL_CAP = 300
SETTINGS_PATH = Path(__file__).resolve().parent / "settings.json"
DEFAULTS = {"asked": {"confidence_base": 0.35, "match_weight": 1.0},
            "model_adjustment": {"enabled": False},
            "matchmaker": {"hide_names": True},
            "rounds_max": 3,
            "live_call_cap": HARD_LIVE_CALL_CAP}
_MISSING = object()


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load() -> dict:
    path = Path(os.environ.get("CB_SETTINGS_FILE") or SETTINGS_PATH)
    data = DEFAULTS
    if path.exists():
        data = _merge(DEFAULTS, json.loads(path.read_text("utf-8")))
    else:
        data = copy.deepcopy(DEFAULTS)
    env_w = os.environ.get("CB_ASKED_MATCH_WEIGHT")
    if env_w not in (None, ""):
        data["asked"]["match_weight"] = float(env_w)
    cap = int(data.get("live_call_cap", HARD_LIVE_CALL_CAP))
    env_cap = os.environ.get("CB_LIVE_CALL_CAP")
    if env_cap not in (None, ""):
        cap = min(cap, int(env_cap))
    data["live_call_cap"] = max(0, min(cap, HARD_LIVE_CALL_CAP))
    return data


def get(path: str | None = None, default=_MISSING):
    """Read settings fresh each call (cheap; lets env overrides apply in tests and long-running servers)."""
    data = load()
    if not path:
        return data
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif default is not _MISSING:
            return default
        else:
            raise KeyError(path)
    return cur
