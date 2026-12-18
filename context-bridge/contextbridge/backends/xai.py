"""xAI backends, written and unit-tested against fakes only (no network, no sign-in in this round).

- `xai-api`: OpenAI-compatible chat completions over HTTPS (`https://api.x.ai/v1/chat/completions`).
  Optional `tools` (e.g. [{"type": "x_search"}]) are passed through unchanged. The key is read from the
  environment (`XAI_API_KEY`) at call time, sent only in the Authorization header, never printed or logged,
  and scrubbed from any error text.
- `grok-cli`: Grok Build CLI single-turn headless mode:
      grok -p --prompt-file <tmp> --output-format json --system-prompt-override <system>
           --no-memory --no-subagents --no-plan --disable-web-search --max-turns 1 --cwd <empty tmp dir> [-m model]
  Flags taken from `grok --help` (v. installed 12.12.2026); the JSON output shape is not verified (CLI not
  signed in), so the parser accepts several common shapes.
Both go through runlog: CB_FORBID_LIVE blocks them, every attempt is a line in runs.jsonl.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from typing import Callable

from . import runlog
from .base import ModelResult, parse_json_loose

XAI_URL = "https://api.x.ai/v1/chat/completions"
KEY_ENV = "XAI_API_KEY"

# transport(url, headers, body_bytes, timeout) -> (status_code, response_text)
Transport = Callable[[str, dict, bytes, int], tuple[int, str]]


def urllib_transport(url: str, headers: dict, body: bytes, timeout: int) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _scrub(text: str, secret: str | None) -> str:
    if secret and text:
        text = text.replace(secret, "[key]")
    return text


class XaiApiBackend:
    name = "xai-api"

    def __init__(self, model: str = "grok-4", transport: Transport | None = None, url: str = XAI_URL,
                 tools: list[dict] | None = None, run_id: str | None = None, **_):
        self.model = model
        self.transport = transport or urllib_transport
        self.url = url
        self.tools = tools
        self.run_id = run_id

    def build_body(self, system: str, prompt: str, model: str, json_mode: bool) -> dict:
        body = {"model": model, "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": prompt}], "temperature": 0.2}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if self.tools:
            body["tools"] = self.tools
        return body

    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult:
        model = model or self.model
        runlog.check_live_allowed()
        key = os.environ.get(KEY_ENV)
        if not key:
            return ModelResult(False, "", None, 0.0, self.name, model, {}, f"{KEY_ENV} is not set")
        token = runlog.reserve(self.name)
        t0 = time.perf_counter()
        ok, text, data, err, usage = False, "", None, None, {}
        try:
            body = json.dumps(self.build_body(system, prompt, model, json_mode)).encode("utf-8")
            headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
            status, resp_text = self.transport(self.url, headers, body, timeout)
            if status != 200:
                err = _scrub(f"HTTP {status}: {resp_text[:200]}", key)
            else:
                resp = json.loads(resp_text)
                msg = (resp.get("choices") or [{}])[0].get("message") or {}
                text = msg.get("content") or ""
                u = resp.get("usage") or {}
                usage = {"tokens_in": u.get("prompt_tokens"), "tokens_out": u.get("completion_tokens"),
                         "cost_usd": None}
                ok = True
                if json_mode:
                    data = parse_json_loose(text)
                    if data is None:
                        ok, err = False, "model output is not a JSON object"
        except Exception as e:  # transport errors must not leak the key
            err = _scrub(f"{type(e).__name__}: {e}", key)[:200]
        finally:
            seconds = time.perf_counter() - t0
            runlog.record(token, engine=self.name, model=model, purpose=purpose, ok=ok, seconds=seconds,
                          tokens_in=usage.get("tokens_in"), tokens_out=usage.get("tokens_out"),
                          run_id=self.run_id, error=err)
        return ModelResult(ok, text, data, seconds, self.name, model, usage, err)


def build_grok_command(system: str, prompt_file: str, workdir: str, model: str | None,
                       exe: str = "grok") -> list[str]:
    cmd = [exe, "-p", "--prompt-file", prompt_file, "--output-format", "json",
           "--system-prompt-override", system, "--no-memory", "--no-subagents", "--no-plan",
           "--disable-web-search", "--max-turns", "1", "--cwd", workdir]
    if model:
        cmd += ["-m", model]
    return cmd


def parse_grok_output(stdout: str) -> tuple[str, dict]:
    """Accept: {"result": ...} | {"text": ...} | {"content": ...} | {"response": ...} |
    {"message": {"content": ...}} | a JSON list of events (last with text) | plain text."""
    try:
        env = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return (stdout or "").strip(), {}
    if isinstance(env, list):
        env = next((e for e in reversed(env) if isinstance(e, dict) and
                    any(k in e for k in ("result", "text", "content", "response", "message"))), {})
    if not isinstance(env, dict):
        return str(env), {}
    text = None
    for k in ("result", "text", "content", "response"):
        if isinstance(env.get(k), str):
            text = env[k]
            break
    if text is None and isinstance(env.get("message"), dict):
        text = env["message"].get("content")
    u = env.get("usage") or {}
    usage = {"tokens_in": u.get("input_tokens") or u.get("prompt_tokens"),
             "tokens_out": u.get("output_tokens") or u.get("completion_tokens"),
             "cost_usd": env.get("total_cost_usd") or env.get("cost_usd")}
    return (text if isinstance(text, str) else json.dumps(env)), usage


class GrokCliBackend:
    name = "grok-cli"

    def __init__(self, model: str | None = None, exe: str | None = None,
                 runner: Callable[..., subprocess.CompletedProcess] | None = None, run_id: str | None = None, **_):
        self.model = model
        self.exe = exe or shutil.which("grok") or "grok"
        self.runner = runner or subprocess.run
        self.run_id = run_id

    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult:
        model = model or self.model
        token = runlog.reserve(self.name)
        t0 = time.perf_counter()
        ok, text, data, err, usage = False, "", None, None, {}
        workdir = tempfile.mkdtemp(prefix="cb-grok-")
        try:
            pf = os.path.join(workdir, "prompt.txt")
            with open(pf, "w", encoding="utf-8") as fh:
                fh.write(prompt)
            sys_prompt = system + ("\n\nReturn exactly one JSON object and nothing else." if json_mode else "")
            proc = self.runner(build_grok_command(sys_prompt, pf, workdir, model, self.exe), capture_output=True,
                               text=True, timeout=timeout, cwd=workdir)
            text, usage = parse_grok_output(proc.stdout)
            if proc.returncode != 0:
                err = (proc.stderr or f"exit {proc.returncode}")[:300]
            else:
                ok = True
                if json_mode:
                    data = parse_json_loose(text)
                    if data is None:
                        ok, err = False, "model output is not a JSON object"
        except subprocess.TimeoutExpired:
            err = f"timeout after {timeout}s"
        except OSError as e:
            err = f"cannot run grok: {e}"
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
            seconds = time.perf_counter() - t0
            runlog.record(token, engine=self.name, model=model or "default", purpose=purpose, ok=ok,
                          seconds=seconds, tokens_in=usage.get("tokens_in"), tokens_out=usage.get("tokens_out"),
                          cost_usd=usage.get("cost_usd"), run_id=self.run_id, error=err)
        return ModelResult(ok, text, data, seconds, self.name, model or "default", usage, err)
