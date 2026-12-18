"""Negotiation package (B3). `settings()` reads B1's `contextbridge.settings.get()` (DESIGN 16.1) and falls back to
the normative defaults while that module is missing."""
from __future__ import annotations

import copy
import os

DEFAULT_SETTINGS = {"asked": {"confidence_base": 0.35, "match_weight": 1.0},
                    "model_adjustment": {"enabled": False},
                    "matchmaker": {"hide_names": True},
                    "rounds_max": 3,
                    "live_call_cap": 200}


def settings() -> dict:
    try:
        from ..settings import get  # B1, round 2
        s = get()
        if isinstance(s, dict):
            return s
    except Exception:
        pass
    s = copy.deepcopy(DEFAULT_SETTINGS)
    env = os.environ.get("CB_ASKED_MATCH_WEIGHT")
    if env:
        try:
            s["asked"]["match_weight"] = float(env)
        except ValueError:
            pass
    return s


def setting(path: str, default=None):
    cur = settings()
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur
