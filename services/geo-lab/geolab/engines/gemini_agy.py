"""gemini engine: Antigravity CLI through `agy-delegate --tier flash`, read-only, URL reads allowed.

Command: agy-delegate --tier flash --read-only --allow-url --timeout 5m -   (prompt on stdin, verbatim)
cwd = empty temp dir, so the agent's workspace holds no files.
agy-delegate prints the unwrapped answer on stdout and one `AGY_USAGE {json}` line on stderr
(status, usage tokens, model, duration_seconds, num_turns). We also point AGY_USAGE_LOG at a temp file.

Limits of isolation we cannot change from here: agy has its own agent system prompt (a coding agent)
and may load the account's global rules; the canary in eval/isolation_canary.json records what it sees.
Web search: agy-delegate unwraps agy's JSON and hides tool calls (num_turns is 1 even when the agent
searched). A direct probe on 12.12.2026 with the same model and the same read-only settings but
`--output-format stream-json` showed 7 `search_web` calls for one buyer prompt (see WEB_SEARCH_FINDING).
mode="stream" (opt-in) calls `agy` directly with exactly those settings and records the search queries
per answer; mode="delegate" (default, as briefed) goes through agy-delegate.
"""
from __future__ import annotations

import json
import os
import re
import tempfile

from .. import budget
from .base import Engine, clean_env, extract_citations, make_result, require_live, run_cli

AGY_BIN = "agy-delegate"

# From the live checks of 12.12.2026 (eval/isolation_canary.json): search_web is in the tool list and was
# called 7 times in a direct stream-json probe; through agy-delegate it cannot be seen per answer.
WEB_SEARCH_FINDING = "likely: search_web available and used in a direct probe; not observable per answer via agy-delegate"
AGY_MODEL_BY_TIER = {"flash": "Gemini 4 Hydrogen (High)", "flash-lo": "Gemini 4 Hydrogen (Low)", "pro": "Gemini 4 Neon (High)"}
READ_ONLY_SETTINGS = {"agentMode": "", "allowNonWorkspaceAccess": False, "toolPermission": "request-review",
                      "permissions": {"allow": ["read_url(*)"], "ask": ["write_file(*)", "command(*)"]}}

_USAGE_RE = re.compile(r"^AGY_USAGE (\{.*\})\s*$", re.M)
_SIGNAL_RE = re.compile(r"^AGY_SIGNAL (\{.*\})\s*$", re.M)


def build_cmd(tier: str = "flash", timeout: str = "5m") -> list:
    return [AGY_BIN, "--tier", tier, "--read-only", "--allow-url", "--timeout", timeout, "-"]


def build_stream_cmd(tier: str = "flash", timeout: str = "5m", prompt: str = "") -> list:
    """Direct agy call with the settings agy-delegate synthesizes for --read-only --allow-url, plus stream-json."""
    return ["agy", "--model", AGY_MODEL_BY_TIER.get(tier, tier), "--print-timeout", timeout,
            "--settings", json.dumps(READ_ONLY_SETTINGS), "--disable-slash-commands",
            "--output-format", "stream-json", "-p", prompt]


def parse_agy_stream(stdout: str) -> dict:
    out = {"text": "", "search_queries": [], "read_urls": [], "tool_calls": [], "tools_available": None,
           "model": None, "status": None, "usage": {}, "conversation_id": None}
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("event") == "init":
            init = ev.get("init") or {}
            out["tools_available"] = init.get("tools")
            out["model"] = init.get("model")
        su = ev.get("step_update") or {}
        if su.get("step_type") == "tool" and su.get("state") == "ACTIVE":
            name = su.get("tool_name")
            params = (su.get("tool_info") or {}).get("parameters") or {}
            out["tool_calls"].append(name)
            if name == "search_web" and params.get("query"):
                out["search_queries"].append(params["query"])
            if name in ("read_url_content", "open_browser_url", "read_browser_page") and params.get("Url", params.get("url")):
                out["read_urls"].append(params.get("Url", params.get("url")))
        if ev.get("event") == "result":
            r = ev.get("result") or {}
            out["text"] = r.get("response") or ""
            out["status"] = r.get("status")
            out["usage"] = r.get("usage") or {}
            out["conversation_id"] = r.get("conversation_id")
    return out


def parse_meta(stderr: str, usage_log_text: str = "") -> dict:
    meta = {}
    for blob in (usage_log_text or "", stderr or ""):
        m = _USAGE_RE.findall(blob)
        if m:
            try:
                meta = json.loads(m[-1])
                break
            except ValueError:
                pass
    sig = _SIGNAL_RE.findall(stderr or "")
    if sig:
        try:
            meta["signal"] = json.loads(sig[-1])
        except ValueError:
            pass
    return meta


def web_search_verdict(text: str, meta: dict) -> object:
    """True if the answer shows URLs (it read or searched), else the recorded finding."""
    if extract_citations(text):
        return True
    return WEB_SEARCH_FINDING


class GeminiAgyEngine(Engine):
    name = "gemini"
    live = True

    def __init__(self, tier: str = "flash", timeout: str = "5m", retries: int = 1, runner=run_cli,
                 mode: str = "delegate", **_):
        self.mode = mode
        self.tier = tier
        self.model = f"agy:{tier}"
        self.timeout = timeout
        self.retries = retries
        self.runner = runner

    def _timeout_seconds(self) -> float:
        t = self.timeout.strip()
        mult = {"s": 1, "m": 60, "h": 3600}.get(t[-1:], 1)
        num = float(t[:-1]) if t[-1:] in "smh" else float(t)
        return num * mult + 60  # wrapper enforces its own timeout; ours is a safety net

    def ask(self, prompt_text: str, **ctx) -> dict:
        require_live(self.name)
        if self.mode == "stream":
            return self._ask_stream(prompt_text, **ctx)
        cmd = build_cmd(self.tier, self.timeout)
        extra = {k: ctx[k] for k in ("measurement_id", "answer_id", "prompt_id") if ctx.get(k)}
        last = None
        for attempt in range(1 + max(0, self.retries)):
            budget.check(1)
            fd, ulog = tempfile.mkstemp(prefix="agy-usage-", suffix=".log")
            os.close(fd)
            try:
                r = self.runner(cmd, prompt_text, self._timeout_seconds(),
                                env=clean_env({"AGY_USAGE_LOG": ulog}))
                try:
                    with open(ulog, encoding="utf-8") as fh:
                        ulog_text = fh.read()
                except OSError:
                    ulog_text = ""
            finally:
                try:
                    os.unlink(ulog)
                except OSError:
                    pass
            meta = parse_meta(r["stderr"], ulog_text)
            text = (r["stdout"] or "").strip()
            ok = r["rc"] == 0 and not r["timeout"] and bool(text)
            err = None
            if not ok:
                err = ("timeout" if r["timeout"] else f"rc={r['rc']}") + " " + (r["stderr"] or "")[-300:].strip()
            u = meta.get("usage") or {}
            usage = {"input_tokens": u.get("input"), "output_tokens": (u.get("output") or 0) + (u.get("thinking") or 0) if u else None,
                     "cost_usd": None}
            budget.log_run(self.name, meta.get("model") or self.model, ctx.get("purpose", "engine"), ok,
                           r["seconds"], attempt=attempt + 1, input_tokens=usage["input_tokens"],
                           output_tokens=usage["output_tokens"], error=err,
                           num_turns=meta.get("num_turns"), **extra)
            engine_meta = {
                "web_search": web_search_verdict(text, meta),
                "web_search_finding": WEB_SEARCH_FINDING,
                "num_turns": meta.get("num_turns"),
                "resolved_model": meta.get("model"),
                "agy_status": meta.get("status"),
                "agy_seconds": meta.get("duration_seconds"),
                "isolated": "partial",
                "isolation_note": "empty cwd, read-only, URL reads allowed; agy's own agent prompt and account rules cannot be replaced",
                "attempts": attempt + 1,
                "cmd": " ".join(cmd) + "  < prompt on stdin",
            }
            if meta.get("signal"):
                engine_meta["signal"] = meta["signal"]
            last = make_result(self.name, meta.get("model") or self.model, prompt_text, text, ok=ok, error=err,
                               seconds=r["seconds"], citations=extract_citations(text), usage=usage,
                               engine_meta=engine_meta)
            if ok:
                return last
            if "PERMISSION_DENIED" in str(err) or (meta.get("signal") or {}).get("status") == "PERMISSION_DENIED":
                # E2 13.12: agy refused a tool (headless, no shell); a retry is refused the same way and costs a call
                last["engine_meta"]["no_retry"] = "tool refused (PERMISSION_DENIED)"
                return last
        return last

    def _ask_stream(self, prompt_text: str, **ctx) -> dict:
        cmd = build_stream_cmd(self.tier, self.timeout, prompt_text)
        extra = {k: ctx[k] for k in ("measurement_id", "answer_id", "prompt_id") if ctx.get(k)}
        last = None
        for attempt in range(1 + max(0, self.retries)):
            budget.check(1)
            r = self.runner(cmd, None, self._timeout_seconds(), env=clean_env())
            p = parse_agy_stream(r["stdout"])
            text = (p["text"] or "").strip()
            ok = r["rc"] == 0 and not r["timeout"] and p["status"] == "SUCCESS" and bool(text)
            err = None if ok else (("timeout" if r["timeout"] else f"rc={r['rc']} status={p['status']}") + " "
                                   + (r["stderr"] or "")[-300:].strip())
            u = p["usage"]
            usage = {"input_tokens": u.get("input_tokens"),
                     "output_tokens": (u.get("output_tokens") or 0) + (u.get("thinking_tokens") or 0) if u else None,
                     "cost_usd": None}
            budget.log_run(self.name, p["model"] or self.model, ctx.get("purpose", "engine"), ok, r["seconds"],
                           attempt=attempt + 1, input_tokens=usage["input_tokens"],
                           output_tokens=usage["output_tokens"], error=err, **extra)
            meta = {"web_search": bool(p["search_queries"]), "search_queries": p["search_queries"],
                    "read_urls": p["read_urls"], "tool_calls": p["tool_calls"],
                    "tools_available_count": len(p["tools_available"] or []), "resolved_model": p["model"],
                    "isolated": "partial", "attempts": attempt + 1,
                    "isolation_note": "empty cwd, read-only settings, URL reads allowed; agy's own agent prompt and account rules cannot be replaced",
                    "cmd": "agy --model <tier model> --print-timeout %s --settings <read-only+read_url> "
                           "--disable-slash-commands --output-format stream-json -p <prompt>" % self.timeout}
            last = make_result(self.name, p["model"] or self.model, prompt_text, text, ok=ok, error=err,
                               seconds=r["seconds"], citations=extract_citations(text), usage=usage, engine_meta=meta)
            if ok:
                return last
        return last
