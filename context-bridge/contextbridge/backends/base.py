"""Model backend interface (DESIGN section 9, NORMATIVE) plus prompt and JSON helpers shared by all backends."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass
class ModelResult:
    ok: bool
    text: str
    data: dict | None
    seconds: float
    engine: str
    model: str
    usage: dict = field(default_factory=dict)
    error: str | None = None


@runtime_checkable
class ModelBackend(Protocol):
    name: str

    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult: ...


class LiveCallForbidden(RuntimeError):
    """Raised when a real model call is attempted while CB_FORBID_LIVE=1."""


class BudgetExceeded(RuntimeError):
    """Raised when the project-wide claude-cli cap (runlog.CLAUDE_CLI_CAP lines in runs.jsonl) is reached."""


# ---------------------------------------------------------------- <context_json> block

_CTX_RE = re.compile(r"<context_json>([^<]*)</context_json>", re.S)


def context_block(ctx: dict) -> str:
    """Render the machine-readable block every prompt carries. `ctx` must contain 'task'."""
    if "task" not in ctx:
        raise ValueError("context_json needs a 'task'")
    # '<' is escaped inside the JSON so that no string value (e.g. an attacker's question) can close the block
    return "<context_json>" + json.dumps(ctx, ensure_ascii=False).replace("<", "\\u003c") + "</context_json>"


def make_prompt(ctx: dict, instructions: str = "") -> str:
    body = context_block(ctx)
    return f"{instructions.strip()}\n\n{body}\n" if instructions else body + "\n"


def extract_context(prompt: str) -> dict | None:
    for m in reversed(list(_CTX_RE.finditer(prompt or ""))):
        try:
            v = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(v, dict):
            return v
    return None


# ---------------------------------------------------------------- robust JSON parsing of model output

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)


def _scan_objects(text: str):
    """Yield every balanced top-level {...} substring (string-aware)."""
    depth, start, in_str, esc = 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"' and depth > 0:
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start is not None:
                yield text[start:i + 1]
                start = None


def parse_json_loose(text: str) -> dict | None:
    """Parse a JSON object out of model text: plain JSON, ```json fences, or leading/trailing prose.
    Returns the largest parseable object, or None."""
    if not text:
        return None
    t = text.strip()
    try:
        v = json.loads(t)
        if isinstance(v, dict):
            return v
    except json.JSONDecodeError:
        pass
    for m in _FENCE_RE.finditer(t):
        try:
            v = json.loads(m.group(1).strip())
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            continue
    best = None
    for cand in _scan_objects(t):
        try:
            v = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(v, dict) and (best is None or len(cand) > best[0]):
            best = (len(cand), v)
    return best[1] if best else None


# ---------------------------------------------------------------- registry

def get_backend(name: str, **opts) -> ModelBackend:
    """mock | mock-leaky | claude-cli | xai-api | grok-cli"""
    if name == "mock":
        from .mock import MockBackend
        return MockBackend(**opts)
    if name == "mock-leaky":
        from .mock import LeakyMockBackend
        return LeakyMockBackend(**opts)
    if name == "claude-cli":
        from .claude_cli import ClaudeCliBackend
        return ClaudeCliBackend(**opts)
    if name == "xai-api":
        from .xai import XaiApiBackend
        return XaiApiBackend(**opts)
    if name == "grok-cli":
        from .xai import GrokCliBackend
        return GrokCliBackend(**opts)
    raise ValueError(f"unknown backend {name!r}")


BACKEND_NAMES = ("mock", "mock-leaky", "claude-cli", "xai-api", "grok-cli")
