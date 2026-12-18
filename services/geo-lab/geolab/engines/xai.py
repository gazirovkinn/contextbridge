"""xai engine: Grok via the xAI Responses API (web search) or the Grok Build CLI. Mock-tested only.

Live use is OFF unless GEOLAB_ALLOW_XAI=1 (and never under GEOLAB_NO_LIVE=1). Nothing here signs in
or reads ~/.grok. The API key is read from XAI_API_KEY only inside the live transport and is never
logged, returned or stored (engine_meta.cmd shows "Bearer <redacted>").

Request shape verified 12.12.2026 against xAI public docs:
  https://docs.grok.com/docs/guides/tools/search-tools  (docs.x.ai redirects there)
    POST https://api.x.ai/v1/responses, body {"model", "input":[{"role":"user","content":...}],
    "tools":[{"type":"web_search"}]}; filters.allowed_domains / excluded_domains (max 5, not both);
    user_location {"type":"approximate", country, city, region, timezone}. Examples use "grok-4.7".
  https://docs.grok.com/developers/tools/citations
    response: top-level "citations" (list of URL strings, all sources encountered);
    output[] item {"type":"message","content":[{"type":"output_text","text","annotations":
    [{"type":"url_citation","url","title","start_index","end_index"}]}]}; inline "[[N]](url)" on by default.
  Not verified from docs: the JSON shape of web_search_call items and of usage/cost fields;
  the parser below reads them defensively (OpenAI-compatible names).
Grok Build CLI flags from `grok --help` (local binary, 12.12.2026); never executed here with a prompt.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

from .. import budget
from .base import Engine, LiveDisabled, extract_citations, make_result, require_live

XAI_URL = "https://api.x.ai/v1/responses"
DEFAULT_MODEL = "grok-4.7"
ALLOW_ENV = "GEOLAB_ALLOW_XAI"


def build_responses_request(prompt: str, model: str = DEFAULT_MODEL, web_search: bool = True,
                            allowed_domains=None, excluded_domains=None, user_location: dict | None = None) -> dict:
    """Return {"method","url","headers","body"}; the Authorization header holds a placeholder."""
    if allowed_domains and excluded_domains:
        raise ValueError("allowed_domains and excluded_domains cannot be combined")
    tools = []
    if web_search:
        tool = {"type": "web_search"}
        filters = {}
        if allowed_domains:
            filters["allowed_domains"] = list(allowed_domains)[:5]
        if excluded_domains:
            filters["excluded_domains"] = list(excluded_domains)[:5]
        if filters:
            tool["filters"] = filters
        if user_location:
            tool["user_location"] = {"type": "approximate", **user_location}
        tools.append(tool)
    body = {"model": model, "input": [{"role": "user", "content": prompt}]}
    if tools:
        body["tools"] = tools
    return {"method": "POST", "url": XAI_URL,
            "headers": {"Content-Type": "application/json", "Authorization": "Bearer <redacted>"},
            "body": body}


def build_grok_cli_cmd(prompt: str, model: str | None = None, system_prompt: str | None = None,
                       cwd: str | None = None) -> list:
    """Grok Build CLI single-turn command (headless, no memory, no subagents, prompt verbatim)."""
    cmd = ["grok", "-p", prompt, "--verbatim", "--output-format", "json", "--no-memory",
           "--no-subagents", "--no-plan", "--permission-mode", "dontAsk", "--max-turns", "8"]
    if model:
        cmd += ["--model", model]
    if system_prompt:
        cmd += ["--system-prompt-override", system_prompt]
    if cwd:
        cmd += ["--cwd", cwd]
    return cmd


def parse_responses_output(resp: dict) -> dict:
    text_parts, cites, queries = [], [], []
    seen = set()
    for item in resp.get("output") or []:
        t = item.get("type")
        if t == "message":
            for c in item.get("content") or []:
                if c.get("type") in ("output_text", "text"):
                    text_parts.append(c.get("text") or "")
                    for a in c.get("annotations") or []:
                        if a.get("type") == "url_citation" and a.get("url") and a["url"] not in seen:
                            seen.add(a["url"])
                            cites.append({"url": a["url"], "title": a.get("title") or ""})
        elif t and "search" in t:
            act = item.get("action") or {}
            q = act.get("query") or item.get("query")
            if q:
                queries.append(q)
    text = "\n".join(p for p in text_parts if p)
    if not text and isinstance(resp.get("output_text"), str):
        text = resp["output_text"]
    all_sources = [u for u in resp.get("citations") or [] if isinstance(u, str)]
    if not cites:
        cites = extract_citations(text)
    u = resp.get("usage") or {}
    usage = {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
             "cost_usd": u.get("cost_usd") if isinstance(u.get("cost_usd"), (int, float)) else None}
    return {"text": text, "citations": cites, "all_sources": all_sources, "search_queries": queries,
            "usage": usage, "model": resp.get("model")}


def _live_transport(request: dict, timeout: float = 120) -> dict:
    require_live("xai", ALLOW_ENV)
    key = os.environ.get("XAI_API_KEY")
    if not key:
        raise LiveDisabled("xai: XAI_API_KEY not set")
    headers = dict(request["headers"])
    headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(request["url"], data=json.dumps(request["body"]).encode(),
                                 headers=headers, method=request["method"])
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https URL)
        return json.loads(r.read().decode())


class XaiEngine(Engine):
    name = "xai"

    def __init__(self, model: str = DEFAULT_MODEL, transport=None, web_search: bool = True, **_):
        self.model = model
        self.web_search = web_search
        self.transport = transport  # callable(request_dict) -> response_dict; None = live (gated)
        self.live = transport is None

    def ask(self, prompt_text: str, **ctx) -> dict:
        if self.transport is None:
            require_live(self.name, ALLOW_ENV)
            budget.check(1)
        req = build_responses_request(prompt_text, self.model, self.web_search)
        t0 = time.monotonic()
        err, parsed, ok = None, None, False
        try:
            resp = (self.transport or _live_transport)(req)
            parsed = parse_responses_output(resp)
            ok = bool(parsed["text"].strip())
            if not ok:
                err = "empty answer"
        except LiveDisabled:
            raise
        except Exception as e:  # transport errors become a failed answer
            err = f"{type(e).__name__}: {e}"[:400]
        secs = time.monotonic() - t0
        if self.transport is None:
            budget.log_run(self.name, self.model, ctx.get("purpose", "engine"), ok, secs,
                           measurement_id=ctx.get("measurement_id"), error=err,
                           **({} if not parsed else {"input_tokens": parsed["usage"]["input_tokens"],
                                                     "output_tokens": parsed["usage"]["output_tokens"],
                                                     "cost_usd": parsed["usage"]["cost_usd"]}))
        parsed = parsed or {"text": "", "citations": [], "all_sources": [], "search_queries": [],
                            "usage": {}, "model": None}
        meta = {"web_search": self.web_search, "search_queries": parsed["search_queries"],
                "all_sources": parsed["all_sources"][:50], "isolated": True,
                "transport": "mock" if self.transport else "live",
                "cmd": f"POST {XAI_URL} Authorization: Bearer <redacted> body.tools={json.dumps(req['body'].get('tools'))}"}
        return make_result(self.name, parsed["model"] or self.model, prompt_text, parsed["text"], ok=ok,
                           error=err, seconds=secs, citations=parsed["citations"], usage=parsed["usage"],
                           engine_meta=meta)
