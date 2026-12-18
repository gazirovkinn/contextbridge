"""MCP interop check: a real MCP host (`claude -p`) uses the geo-lab server.

python3 mcp/interop_check.py [--no-safe-mode]

Same isolation flags as the claude-cli engine adapter (neutral system prompt, no slash commands, no session
persistence, empty temp cwd, auto memory off, no built-in tools), plus --mcp-config pointing at mcp/server.py
and --strict-mcp-config so that geo-lab is the only MCP server. One model call, logged to runs.jsonl
(purpose "mcp_interop"). The transcript (init event, tool calls, tool results, final text) goes to
eval/mcp_interop.json; an existing file gets the new attempt appended.
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))

from geolab import budget  # noqa: E402
from geolab.engines.base import require_live  # noqa: E402
from geolab.engines.claude_cli import build_cmd, clean_env, redact_cmd, run_cli, usage_from_result  # noqa: E402

TOOLS = ["mcp__geo-lab__geo_audit", "mcp__geo-lab__geo_status", "mcp__geo-lab__geo_report", "mcp__geo-lab__geo_recommend"]
SYSTEM = ("You are an assistant agent of a student club. You can use the tools of the MCP server geo-lab. "
          "Follow the user's instructions and use the tools; do not invent tool results.")
PROMPT = ("Use the geo-lab MCP tools. 1) Call geo_audit with url \"https://saii.at\" and depth \"quick\". "
          "2) Call geo_report with the job_id you got and detail \"summary\". Then answer in 5 short lines: "
          "the job_id, the measured_at date, the mention rate per engine with its 95% interval if the report "
          "has it, the top competitor, and the first caveat. Quote numbers exactly as the tool returned them.")
OUT = PROJECT / "eval" / "mcp_interop.json"


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    require_live("claude-cli")
    safe = "--no-safe-mode" not in argv
    work = Path(tempfile.mkdtemp(prefix="geolab-mcp-interop-"))
    cfg = work / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"geo-lab": {"command": sys.executable,
                                                          "args": [str(HERE / "server.py")]}}}), encoding="utf-8")
    cmd = build_cmd(model="sonnet", tools="", system_prompt=SYSTEM)
    if not safe:
        cmd = [a for a in cmd if a != "--safe-mode"]
    cmd += ["--mcp-config", str(cfg), "--allowedTools", *TOOLS]
    env = clean_env({"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "DISABLE_AUTOUPDATER": "1"})
    budget.check(1)
    r = run_cli(cmd, PROMPT, 300, cwd=str(work), env=env)
    events = []
    for line in (r["stdout"] or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    result = next((e for e in events if e.get("type") == "result"), {})
    calls, results = [], []
    for e in events:
        for c in ((e.get("message") or {}).get("content") or []) if isinstance(e.get("message"), dict) else []:
            if c.get("type") == "tool_use":
                calls.append({"name": c.get("name"), "input": c.get("input")})
            elif c.get("type") == "tool_result":
                txt = c.get("content")
                if isinstance(txt, list):
                    txt = "".join(x.get("text", "") for x in txt if isinstance(x, dict))
                results.append({"tool_use_id": c.get("tool_use_id"), "is_error": c.get("is_error"),
                                "content": str(txt)[:4000]})
    usage = usage_from_result(result)
    names = [c["name"] for c in calls]
    worked = ("mcp__geo-lab__geo_audit" in names and "mcp__geo-lab__geo_report" in names
              and results and not any(x.get("is_error") for x in results))
    ok = r["rc"] == 0 and not r["timeout"] and bool(result)
    budget.log_run("claude-cli", "sonnet", "mcp_interop", ok, r["seconds"], input_tokens=usage["input_tokens"],
                   output_tokens=usage["output_tokens"], cost_usd=usage["cost_usd"],
                   error=None if ok else f"rc={r['rc']} {(r['stderr'] or '')[-200:]}")
    servers = init.get("mcp_servers")
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "safe_mode": safe,
           "cmd": redact_cmd(cmd).replace(str(cfg), "<tmp>/mcp.json"), "prompt": PROMPT,
           "init": {"mcp_servers": servers, "tools": init.get("tools"), "model": init.get("model")},
           "tool_calls": calls, "tool_results": results, "final_text": result.get("result"),
           "rc": r["rc"], "seconds": r["seconds"], "usage": usage,
           "worked": bool(worked),
           "verdict": ("worked: the host listed geo-lab, called geo_audit and geo_report and got results"
                       if worked else "did not work: see init.mcp_servers, tool_calls and stderr_tail"),
           "stderr_tail": (r["stderr"] or "")[-300:]}
    prev = []
    if OUT.exists():
        try:
            data = json.loads(OUT.read_text(encoding="utf-8"))
            prev = data.get("attempts", []) if isinstance(data, dict) else []
        except ValueError:
            prev = []
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"attempts": prev + [rec], "worked": bool(worked) or any(a.get("worked") for a in prev)},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"worked": rec["worked"], "mcp_servers": servers, "tool_calls": names,
                      "final_text": (rec["final_text"] or "")[:800]}, ensure_ascii=False, indent=1))
    return 0 if worked else 1


if __name__ == "__main__":
    raise SystemExit(main())
