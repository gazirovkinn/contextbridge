"""Engine interface (DESIGN.md section 7).

Engine.ask(prompt_text, **ctx) -> dict with the keys of answers/<answer_id>.json minus the ids:
engine, model, ts, seconds, ok, error, prompt_text, raw_text, citations, usage, engine_meta.
ctx may carry measurement_id, prompt_id, rep (used for logging and by the mock for determinism).
Engines never save anything; runner.py saves the answer.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone

from .. import no_live


class LiveDisabled(RuntimeError):
    """Raised by every live adapter when GEOLAB_NO_LIVE=1 or the adapter is switched off."""


class EngineError(RuntimeError):
    pass


def require_live(engine: str, allow_env: str | None = None):
    if no_live():
        raise LiveDisabled(f"{engine}: live calls disabled (GEOLAB_NO_LIVE=1)")
    if allow_env and os.environ.get(allow_env) != "1":
        raise LiveDisabled(f"{engine}: live calls disabled (set {allow_env}=1 to enable)")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# DESIGN 12.4 outcome statuses; surface and collector per adapter (same maps as store.derive_status)
STATUSES = ("answered", "no_ai_block", "collection_error", "links_not_extracted", "not_finished")
OK_STATUSES = ("answered", "links_not_extracted")
RESULT_SURFACE = {"claude-cli": "cli", "claude": "cli", "gemini": "cli", "xai": "api", "grok": "api", "openai": "api",
                  "chatgpt-search": "consumer_web", "google-aio": "consumer_web"}
RESULT_COLLECTOR = {"claude-cli": "claude-cli", "claude": "claude-cli", "gemini": "agy", "xai": "xai-api",
                    "grok": "xai-api", "openai": "openai-api", "chatgpt-search": "apify:zen-studio",
                    "google-aio": "apify:kaleidoscopelabs"}


def make_result(engine: str, model, prompt_text: str, raw_text: str = "", ok: bool = True,
                error=None, seconds: float = 0.0, citations=None, usage=None, engine_meta=None,
                ts: str | None = None, status: str | None = None, surface: str | None = None,
                collector: str | None = None) -> dict:
    """Answer record without ids. status (DESIGN 12.4) defaults from ok; an explicit status sets ok
    (ok = status in answered, links_not_extracted). surface and collector default from the engine name."""
    u = {"input_tokens": None, "output_tokens": None, "cost_usd": None}
    u.update(usage or {})
    if status in STATUSES:
        ok = status in OK_STATUSES
    else:
        status = "answered" if ok else "collection_error"
    mock = str(engine).startswith("mock")
    surface = surface or ("mock" if mock else RESULT_SURFACE.get(engine, "cli"))
    collector = collector or ("fixture" if mock else RESULT_COLLECTOR.get(engine, engine))
    return {
        "engine": engine,
        "model": model,
        "ts": ts or now_iso(),
        "seconds": round(float(seconds), 3),
        "ok": bool(ok),
        "error": error,
        "prompt_text": prompt_text,
        "raw_text": raw_text or "",
        "citations": list(citations or []),
        "usage": u,
        "engine_meta": dict(engine_meta or {}),
        "status": status,
        "surface": surface,
        "collector": collector,
    }


_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]\}|,]+")
_MD_LINK_RE = re.compile(r"\[([^\]\n]{1,300})\]\((https?://[^\s\)]+)\)")


def extract_citations(text: str) -> list:
    """URLs visible in an answer text, markdown titles kept; order of first appearance, de-duplicated."""
    out, seen = [], set()
    for m in _MD_LINK_RE.finditer(text or ""):
        url = m.group(2).rstrip(".,;:")
        if url not in seen:
            seen.add(url)
            out.append({"url": url, "title": m.group(1).strip()})
    for m in _URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;:*_")
        if url not in seen:
            seen.add(url)
            out.append({"url": url, "title": ""})
    return out


def clean_env(extra: dict | None = None, drop_prefixes=("OPENAI_", "XAI_", "GROK_", "ANTHROPIC_API_KEY")) -> dict:
    """Environment for child CLIs: without API keys the child does not need."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(tuple(drop_prefixes))}
    env.update(extra or {})
    return env


def run_cli(cmd: list, stdin_text: str | None, timeout: float, cwd: str | None = None,
            env: dict | None = None) -> dict:
    """Run a CLI in an empty temp dir (unless cwd is given). Never raises on non-zero exit."""
    tmp = None
    if cwd is None:
        tmp = tempfile.mkdtemp(prefix="geolab-iso-")
        cwd = tmp
    t0 = time.monotonic()
    try:
        io = {"input": stdin_text} if stdin_text is not None else {"stdin": subprocess.DEVNULL}
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env, **io)
        return {"rc": p.returncode, "stdout": p.stdout, "stderr": p.stderr,
                "seconds": time.monotonic() - t0, "timeout": False, "cwd": cwd}
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
        return {"rc": None, "stdout": out, "stderr": err, "seconds": time.monotonic() - t0,
                "timeout": True, "cwd": cwd}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


class Engine:
    name = "base"
    model = None
    live = False

    def ask(self, prompt_text: str, **ctx) -> dict:  # pragma: no cover - interface
        raise NotImplementedError

    def describe(self) -> dict:
        return {"name": self.name, "model": self.model, "live": self.live}


# ------------------------------------------------------------------------------ measurement labels

SURFACE = {"claude-cli": "cli", "gemini": "cli", "xai": "api", "grok-cli": "cli", "openai": "api",
           "chatgpt-search": "consumer_web", "google-aio": "consumer_web"}


def _web_search_label(meta: dict, engine: str) -> str:
    """'on' when web search was available to the engine for this answer (whether or not it searched)."""
    ws = (meta or {}).get("web_search")
    avail = (meta or {}).get("web_search_available")
    if ws is True or avail is True:
        return "on"
    if ws is False or avail is False:
        return "off"
    if isinstance(ws, str) and ws.strip():
        s = ws.strip().lower()
        if s.startswith("likely"):
            return "on (likely; not observable per answer)"
        return ws.strip()[:80]
    return "unknown"


def answer_labels(answer: dict, offer: dict | None = None) -> dict:
    """Labels every answer and parsed record carries: engine, model version, web search on/off, locale and
    surface ("cli" or "api"; never a consumer app). Derived from the answer's own fields and engine_meta, so
    older answers can be labelled at analysis time without touching their raw text."""
    meta = answer.get("engine_meta") or {}
    eng = str(answer.get("engine") or "")
    lang = answer.get("language") or ""
    country = (((offer or {}).get("market") or {}).get("country") or "") if isinstance((offer or {}).get("market"), dict) else ""
    locale = f"{lang}-{country}" if lang and country else (lang or country or "unknown")
    surface = SURFACE.get(eng) or ("mock" if eng.startswith("mock") else "cli")
    used = meta.get("web_search") if isinstance(meta.get("web_search"), bool) else None
    return {"engine": eng, "model": answer.get("model") or meta.get("resolved_model") or "unknown",
            "web_search": _web_search_label(meta, eng), "web_search_used": used, "locale": locale,
            "surface": surface}
