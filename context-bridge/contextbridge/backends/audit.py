"""AuditBackend (DESIGN 16.8 / 17): wraps any ModelBackend and appends every prompt it forwards to a sink file.

One JSON line per call, written BEFORE the inner call (so a crash or a BudgetExceeded still leaves the input
on record): {"n", "ts", "role", "task", "purpose", "system", "prompt"}.
`n` counts lines already in the sink (shared sinks stay monotonically numbered across wrappers).
The eval reads the sink to check canaries in internal channels, and for the "two worlds" byte-equality test.
"""
from __future__ import annotations

import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .base import ModelResult, extract_context


class AuditBackend:
    def __init__(self, inner, sink: str | os.PathLike, role: str):
        self.inner = inner
        self.sink = Path(sink)
        self.role = str(role)

    # .name / .model pass through so basis.engine and runs.jsonl stay unchanged
    @property
    def name(self) -> str:
        return getattr(self.inner, "name", "unknown")

    @property
    def model(self):
        return getattr(self.inner, "model", None)

    def __getattr__(self, item):  # other attributes of the wrapped backend (only called when not found here)
        if item == "inner":
            raise AttributeError(item)
        return getattr(self.inner, item)

    def _append(self, system: str, prompt: str, purpose: str) -> None:
        ctx = extract_context(prompt) or {}
        self.sink.parent.mkdir(parents=True, exist_ok=True)
        with open(self.sink, "a+", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fh.seek(0)
                n = sum(1 for line in fh if line.strip())
                rec = {"n": n + 1, "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "role": self.role, "task": ctx.get("task"), "purpose": purpose,
                       "system": system, "prompt": prompt}
                fh.seek(0, os.SEEK_END)
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult:
        self._append(system, prompt, purpose)
        return self.inner.complete(system=system, prompt=prompt, purpose=purpose, json_mode=json_mode,
                                   model=model, timeout=timeout)


def wrap_audit(backend, audit_path: str | os.PathLike | None, role: str | None):
    """Wrap `backend` when audit_path is given (idempotent for the same sink); otherwise return it unchanged."""
    if not audit_path:
        return backend
    if isinstance(backend, AuditBackend) and backend.sink == Path(audit_path):
        return backend
    return AuditBackend(backend, audit_path, role or "agent")
