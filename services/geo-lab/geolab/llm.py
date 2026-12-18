"""Helper model calls (recognise, jobs, prompts, entity merge, judge, gaps) through `claude -p --model sonnet`.

Isolated like the claude-cli engine (safe mode, no MCP, no skills, neutral system prompt, empty cwd),
but without web search by default. Every subprocess run is budget-checked and logged to runs.jsonl
(engine "llm"). At most one retry per call. Under GEOLAB_NO_LIVE=1 every call raises LiveDisabled.

Tests inject a fake with set_backend(fn) where fn(prompt, purpose, model, web) -> str.
"""
from __future__ import annotations

import json
import re

from .engines.base import LiveDisabled, require_live

__all__ = ["call_json", "call_text", "extract_json", "set_backend", "set_log_context", "Limited",
           "HelperBudgetExceeded", "LLMError", "LiveDisabled"]


class LLMError(RuntimeError):
    pass


_backend = None  # injectable for tests
_log_extra: dict = {}  # added to every runs.jsonl line of helper calls (measurement_id)


class HelperBudgetExceeded(RuntimeError):
    """A per-run limit on helper calls was reached; callers (entities, judge, gaps) fall back to rules."""


def set_log_context(**kw):
    """set_log_context(measurement_id=mid): tag helper calls in runs.jsonl; no args clears."""
    _log_extra.clear()
    _log_extra.update({k: v for k, v in kw.items() if v is not None})


class Limited:
    """call_json with a cap on runs.jsonl lines written by helper calls through it.

    llm = Limited(max_lines=10); pass llm to entities/judge/gaps. When the cap is reached, the next call
    raises HelperBudgetExceeded before any model call."""

    def __init__(self, max_lines: int, fn=None, tag: str | None = None):
        import uuid
        self.max_lines = int(max_lines)
        self.fn = fn
        self.tag = tag or "h-" + uuid.uuid4().hex[:8]
        self.calls = 0
        self.refused = 0
        self.fake_lines = 0  # lines a fake backend would have written (tests)

    def used(self) -> int:
        """runs.jsonl lines written under this limiter's tag (retries inside call_json count)."""
        from . import budget
        return sum(1 for r in budget.read_runs() if r.get("helper_tag") == self.tag) + self.fake_lines

    def __call__(self, purpose, prompt, schema_hint="", **kw):
        if self.used() >= self.max_lines:
            self.refused += 1
            raise HelperBudgetExceeded(f"helper allowance of {self.max_lines} calls reached ({purpose})")
        self.calls += 1
        _log_extra["helper_tag"] = self.tag
        try:
            return (self.fn or call_json)(purpose, prompt, schema_hint, **kw)
        finally:
            _log_extra.pop("helper_tag", None)

    call_json = __call__


def set_backend(fn):
    """fn(prompt, purpose, model, web) -> str; None restores the live claude backend."""
    global _backend
    _backend = fn


def helper_system_prompt() -> str:
    """System prompt of every helper call: the neutral helper prompt plus the untrusted-data rule (SEC, S-B3)."""
    from .engines.claude_cli import HELPER_SYSTEM_PROMPT
    from .safety import SYSTEM_DATA_RULE
    return HELPER_SYSTEM_PROMPT + " " + SYSTEM_DATA_RULE


def _live_text(prompt: str, purpose: str, model: str, web: bool, timeout: float = 300) -> str:
    from .engines.claude_cli import run_claude
    out = run_claude(prompt, purpose=purpose, model=model, tools="WebSearch" if web else "",
                     system_prompt=helper_system_prompt(), timeout=timeout, retries=0, engine_label="llm",
                     log_extra=dict(_log_extra))
    if not out["ok"]:
        raise LLMError(f"llm call failed ({purpose}): {out['error']}")
    return out["parsed"]["text"]


def _text_once(prompt: str, purpose: str, model: str, web: bool) -> str:
    if _backend is not None:
        return _backend(prompt, purpose, model, web)
    require_live("llm")
    return _live_text(prompt, purpose, model, web)


def call_text(purpose: str, prompt: str, model: str = "sonnet", web: bool = False) -> str:
    try:
        return _text_once(prompt, purpose, model, web)
    except LiveDisabled:
        raise
    except Exception:  # one retry
        return _text_once(prompt, purpose, model, web)


_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)```", re.S)


def _balanced(text: str, start: int):
    """Return the balanced JSON value starting at text[start] ('{' or '['), string-aware."""
    open_c = text[start]
    close_c = "}" if open_c == "{" else "]"
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def extract_json(text: str):
    """Robust JSON extraction: whole text, fenced blocks, then the first balanced {...} or [...].
    Tolerates trailing commas. Raises ValueError if nothing parses."""
    if text is None:
        raise ValueError("no text")
    cands = [text.strip()]
    cands += [m.strip() for m in _FENCE_RE.findall(text)]
    for i, ch in enumerate(text):
        if ch in "{[":
            b = _balanced(text, i)
            if b:
                cands.append(b)
                if len(cands) > 12:
                    break
    for c in cands:
        for variant in (c, re.sub(r",\s*([}\]])", r"\1", c)):
            try:
                return json.loads(variant)
            except ValueError:
                continue
    raise ValueError("no JSON found in model output")


_JSON_INSTRUCTION = ("\n\nReturn ONLY valid JSON (no prose, no markdown fence)."
                     "{hint}")


def call_json(purpose: str, prompt: str, schema_hint: str = "", model: str = "sonnet", web: bool = False):
    hint = f" Shape: {schema_hint}" if schema_hint else ""
    full = prompt + _JSON_INSTRUCTION.format(hint=hint)
    last_err = None
    for attempt in range(2):  # at most one retry
        p = full if attempt == 0 else (full + "\n\nYour previous reply was not valid JSON. Reply with the JSON only.")
        try:
            txt = _text_once(p, purpose, model, web)
        except LiveDisabled:
            raise
        except Exception as e:
            last_err = e
            continue
        try:
            return extract_json(txt)
        except ValueError as e:
            last_err = e
    raise LLMError(f"call_json({purpose}) failed after retry: {last_err}")
