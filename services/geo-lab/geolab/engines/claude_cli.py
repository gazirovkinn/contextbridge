"""claude-cli engine: `claude -p --model sonnet` with web search, isolated from the owner's context.

Isolation (what each flag does, from `claude --help`, Claude Code 2.1.337):
  --safe-mode                  CLAUDE.md, skills, plugins, hooks, MCP servers, custom commands/agents,
                               output styles off; auth and built-in tools work normally
  --strict-mcp-config          no MCP servers except --mcp-config (none given)
  --disable-slash-commands     no skills / commands
  --system-prompt <neutral>    replaces the default (coding-agent) system prompt
  --tools WebSearch            the only built-in tool available (no file, shell, fetch tools)
  --allowedTools WebSearch + --permission-mode dontAsk + --permission-prompts none
                               web search runs without a prompt, anything else is denied
  --no-session-persistence     nothing saved for --resume
  cwd = empty temp dir         no project files, no project CLAUDE.md, no project memory
  env without API keys of other providers; CLAUDE_CODE_DISABLE_AUTO_MEMORY=1
`--bare` is NOT used: it needs ANTHROPIC_API_KEY and does not work with the subscription.

Output: --output-format stream-json --verbose, from which we take the final text, the WebSearch
queries the model issued (engine_meta.search_queries), the search result URLs, the init event
(tools, MCP servers, slash commands seen by the session: isolation evidence), tokens and cost.
"""
from __future__ import annotations

import json
import re
from datetime import date

from .. import budget
from .base import (Engine, EngineError, LiveDisabled, clean_env, extract_citations, make_result,
                   require_live, run_cli)

CLAUDE_BIN = "claude"

NEUTRAL_SYSTEM_PROMPT = (
    "You are Claude, a helpful AI assistant made by Anthropic, answering a person in a chat app. "
    "Today's date is {today}. Answer the user's question directly and helpfully. "
    "Use web search when current or local information would improve the answer, and cite the "
    "sources you used."
)

HELPER_SYSTEM_PROMPT = (
    "You are a careful data-processing assistant inside an analysis script. Follow the instructions "
    "in the user message exactly. Do not ask questions back."
)


def build_cmd(model: str = "sonnet", tools: str = "WebSearch", system_prompt: str | None = None,
              output_format: str = "stream-json") -> list:
    sp = system_prompt if system_prompt is not None else NEUTRAL_SYSTEM_PROMPT.format(today=date.today().isoformat())
    cmd = [CLAUDE_BIN, "-p", "--model", model,
           "--output-format", output_format,
           "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
           "--no-session-persistence",
           "--system-prompt", sp,
           "--tools", tools,
           "--permission-mode", "dontAsk", "--permission-prompts", "none"]
    if tools:
        cmd += ["--allowedTools", tools]
    if output_format == "stream-json":
        cmd.append("--verbose")
    return cmd


def redact_cmd(cmd: list) -> str:
    """Printable command line (no secrets are ever on it; the long system prompt is shortened)."""
    out = []
    skip = False
    for i, a in enumerate(cmd):
        if skip:
            out.append('"<neutral system prompt>"')
            skip = False
            continue
        out.append(a if re.fullmatch(r"[A-Za-z0-9_./:=,-]+", a) else json.dumps(a))
        if a == "--system-prompt":
            skip = True
    return " ".join(out) + "  < prompt on stdin"


_LINK_JSON_RE = re.compile(r'"url"\s*:\s*"(https?://[^"]+)"')


def parse_stream(stdout: str) -> dict:
    """Parse `--output-format stream-json --verbose` lines."""
    res = {"text": "", "search_queries": [], "search_result_urls": [], "tool_uses": [],
           "init": None, "result": None, "assistant_text": [], "is_error": False}
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            res["init"] = {k: ev.get(k) for k in ("model", "tools", "mcp_servers", "slash_commands",
                                                  "agents", "skills", "plugins", "permissionMode",
                                                  "output_style", "memory_paths", "cwd") if k in ev}
        elif t == "assistant":
            for c in (ev.get("message") or {}).get("content") or []:
                if c.get("type") == "tool_use":
                    inp = c.get("input") or {}
                    res["tool_uses"].append(c.get("name"))
                    if c.get("name") == "WebSearch" and inp.get("query"):
                        res["search_queries"].append(inp["query"])
                elif c.get("type") == "text" and c.get("text"):
                    res["assistant_text"].append(c["text"])
        elif t == "user":
            content = (ev.get("message") or {}).get("content")
            blobs = []
            if isinstance(content, list):
                for c in content:
                    if c.get("type") == "tool_result":
                        cc = c.get("content")
                        if isinstance(cc, str):
                            blobs.append(cc)
                        elif isinstance(cc, list):
                            blobs += [x.get("text", "") for x in cc if isinstance(x, dict)]
            tr = ev.get("tool_use_result")
            if tr is not None:
                blobs.append(json.dumps(tr, ensure_ascii=False))
            for b in blobs:
                for u in _LINK_JSON_RE.findall(b or ""):
                    if u not in res["search_result_urls"]:
                        res["search_result_urls"].append(u)
        elif t == "result":
            res["result"] = ev
            res["text"] = ev.get("result") or ""
            res["is_error"] = bool(ev.get("is_error")) or ev.get("subtype") not in (None, "success")
    if not res["text"] and res["assistant_text"]:
        res["text"] = res["assistant_text"][-1]
    return res


def usage_from_result(result: dict | None) -> dict:
    if not result:
        return {"input_tokens": None, "output_tokens": None, "cost_usd": None}
    u = result.get("usage") or {}
    inp = u.get("input_tokens")
    if isinstance(inp, int):
        inp += int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
    return {"input_tokens": inp, "output_tokens": u.get("output_tokens"),
            "cost_usd": result.get("total_cost_usd")}


def run_claude(prompt: str, *, purpose: str, model: str = "sonnet", tools: str = "WebSearch",
               system_prompt: str | None = None, timeout: float = 240, retries: int = 1,
               engine_label: str = "claude-cli", log_extra: dict | None = None, runner=run_cli) -> dict:
    """One logical call = at most 1 + retries subprocess runs; each run is budget-checked and logged."""
    require_live(engine_label)
    cmd = build_cmd(model=model, tools=tools, system_prompt=system_prompt)
    env = clean_env({"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "DISABLE_AUTOUPDATER": "1"})
    last = None
    for attempt in range(1 + max(0, retries)):
        budget.check(1)
        r = runner(cmd, prompt, timeout, env=env)
        parsed = parse_stream(r["stdout"])
        usage = usage_from_result(parsed["result"])
        ok = (r["rc"] == 0 and not r["timeout"] and not parsed["is_error"] and bool(parsed["text"].strip()))
        err = None
        if not ok:
            err = ("timeout after %ss" % timeout) if r["timeout"] else (
                f"rc={r['rc']} " + (parsed["text"] or r["stderr"] or "")[-400:]).strip()
        budget.log_run(engine_label, model, purpose, ok, r["seconds"], attempt=attempt + 1,
                       input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
                       cost_usd=usage["cost_usd"], error=err, **(log_extra or {}))
        last = {"ok": ok, "error": err, "parsed": parsed, "usage": usage, "seconds": r["seconds"],
                "attempts": attempt + 1, "cmd": redact_cmd(cmd), "stderr_tail": (r["stderr"] or "")[-300:]}
        if ok:
            return last
    return last


class ClaudeCliEngine(Engine):
    name = "claude-cli"
    live = True

    def __init__(self, model: str = "sonnet", timeout: float = 240, retries: int = 1, web: bool = True,
                 runner=run_cli, **_):
        self.model = model
        self.timeout = timeout
        self.retries = retries
        self.tools = "WebSearch" if web else ""
        self.runner = runner

    def ask(self, prompt_text: str, **ctx) -> dict:
        extra = {k: ctx[k] for k in ("measurement_id", "answer_id", "prompt_id") if ctx.get(k)}
        out = run_claude(prompt_text, purpose=ctx.get("purpose", "engine"), model=self.model,
                         tools=self.tools, timeout=self.timeout, retries=self.retries,
                         engine_label=self.name, log_extra=extra, runner=self.runner)
        p = out["parsed"]
        init = p.get("init") or {}
        meta = {
            "web_search": bool(p["search_queries"]),
            "web_search_available": "WebSearch" in (init.get("tools") or []) if init else bool(self.tools),
            "search_queries": p["search_queries"],
            "search_result_urls": p["search_result_urls"][:50],
            "tool_uses": p["tool_uses"],
            "isolated": True,
            "isolation": {"tools": init.get("tools"), "mcp_servers": init.get("mcp_servers"),
                          "slash_commands": init.get("slash_commands"), "skills": init.get("skills"),
                          "plugins": init.get("plugins")},
            "resolved_model": init.get("model"),
            "num_turns": (p["result"] or {}).get("num_turns"),
            "attempts": out["attempts"],
            "cmd": out["cmd"],
        }
        return make_result(self.name, init.get("model") or self.model, prompt_text, p["text"], ok=out["ok"],
                           error=out["error"], seconds=out["seconds"], citations=extract_citations(p["text"]),
                           usage=out["usage"], engine_meta=meta)


__all__ = ["ClaudeCliEngine", "run_claude", "build_cmd", "parse_stream", "LiveDisabled", "EngineError"]
