"""`claude -p` backend in a clean headless mode.

Invocation (one turn, no tools, no project/user settings, no MCP servers, no session saved, JSON envelope
with usage and cost), run from a fresh empty temp directory so no CLAUDE.md or project config is found:

    claude -p --model sonnet --output-format json --system-prompt <system> --tools "" \
           --setting-sources "" --strict-mcp-config --no-session-persistence --disable-slash-commands

The prompt goes through stdin (no length limit on argv, nothing in `ps`). Every attempt is appended to
runs.jsonl via runlog (cap 120, CB_FORBID_LIVE).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from typing import Callable

from . import runlog
from .base import ModelResult, parse_json_loose

Runner = Callable[..., subprocess.CompletedProcess]


def build_command(system: str, model: str, exe: str = "claude") -> list[str]:
    return [exe, "-p", "--model", model, "--output-format", "json", "--system-prompt", system,
            "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
            "--disable-slash-commands"]


def parse_envelope(stdout: str) -> dict:
    """Parse the `--output-format json` envelope. Returns {} if stdout is not JSON."""
    try:
        env = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return {}
    if isinstance(env, list):  # some versions emit a list of events; take the result event
        env = next((e for e in reversed(env) if isinstance(e, dict) and e.get("type") == "result"), {})
    return env if isinstance(env, dict) else {}


def usage_of(env: dict) -> dict:
    u = env.get("usage") or {}
    tin = None
    if u:
        tin = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return {"tokens_in": tin, "tokens_out": u.get("output_tokens"), "cost_usd": env.get("total_cost_usd"),
            "duration_ms": env.get("duration_ms"), "raw": u}


class ClaudeCliBackend:
    name = "claude-cli"

    def __init__(self, model: str = "sonnet", exe: str | None = None, runner: Runner | None = None,
                 run_id: str | None = None, **_):
        self.model = model
        self.exe = exe or shutil.which("claude") or "claude"
        self.runner = runner or subprocess.run
        self.run_id = run_id

    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult:
        model = model or self.model
        token = runlog.reserve(self.name)  # raises LiveCallForbidden / BudgetExceeded before anything runs
        t0 = time.perf_counter()
        ok, text, data, err, env = False, "", None, None, {}
        workdir = tempfile.mkdtemp(prefix="cb-claude-")
        try:
            sys_prompt = system
            if json_mode:
                sys_prompt += "\n\nReturn exactly one JSON object and nothing else."
            proc = self.runner(build_command(sys_prompt, model, self.exe), input=prompt, capture_output=True,
                               text=True, timeout=timeout, cwd=workdir,
                               env={**os.environ, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})
            env = parse_envelope(proc.stdout)
            text = env.get("result", "") if env else (proc.stdout or "")
            if proc.returncode != 0 or env.get("is_error"):
                err = (env.get("result") or proc.stderr or f"exit {proc.returncode}")[:300]
            else:
                ok = True
                if json_mode:
                    data = parse_json_loose(text)
                    if data is None:
                        ok, err = False, "model output is not a JSON object"
        except subprocess.TimeoutExpired:
            err = f"timeout after {timeout}s"
        except OSError as e:
            err = f"cannot run claude: {e}"
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
            seconds = time.perf_counter() - t0
            u = usage_of(env)
            runlog.record(token, engine=self.name, model=model, purpose=purpose, ok=ok, seconds=seconds,
                          tokens_in=u["tokens_in"], tokens_out=u["tokens_out"], cost_usd=u["cost_usd"],
                          run_id=self.run_id, error=err)
        return ModelResult(ok, text, data, seconds, self.name, model,
                           {k: u[k] for k in ("tokens_in", "tokens_out", "cost_usd", "duration_ms")}, err)
