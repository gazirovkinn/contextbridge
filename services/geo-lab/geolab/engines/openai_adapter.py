"""openai engine: OpenAI Responses API with the web_search tool. Live calls are hard-disabled.

Live only if GEOLAB_ALLOW_OPENAI=1 (never set in this round) and not under GEOLAB_NO_LIVE=1.
The key (OPENAI_API_KEY) is read only inside the live transport, never logged, printed or stored.
Request shape from memory of the public Responses API docs (POST /v1/responses, tools [{"type":
"web_search"}], output items "web_search_call" and "message" with output_text annotations
"url_citation"): not verified against the live docs in this round.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

from .. import budget
from .base import Engine, LiveDisabled, extract_citations, make_result, require_live

OPENAI_URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-5"
ALLOW_ENV = "GEOLAB_ALLOW_OPENAI"


def build_request(prompt: str, model: str = DEFAULT_MODEL, web_search: bool = True,
                  user_location: dict | None = None) -> dict:
    body = {"model": model, "input": prompt}
    if web_search:
        tool = {"type": "web_search"}
        if user_location:
            tool["user_location"] = {"type": "approximate", **user_location}
        body["tools"] = [tool]
    return {"method": "POST", "url": OPENAI_URL,
            "headers": {"Content-Type": "application/json", "Authorization": "Bearer <redacted>"},
            "body": body}


def parse_output(resp: dict) -> dict:
    text_parts, cites, queries, seen = [], [], [], set()
    for item in resp.get("output") or []:
        t = item.get("type")
        if t == "web_search_call":
            q = (item.get("action") or {}).get("query")
            if q:
                queries.append(q)
        elif t == "message":
            for c in item.get("content") or []:
                if c.get("type") == "output_text":
                    text_parts.append(c.get("text") or "")
                    for a in c.get("annotations") or []:
                        if a.get("type") == "url_citation" and a.get("url") and a["url"] not in seen:
                            seen.add(a["url"])
                            cites.append({"url": a["url"], "title": a.get("title") or ""})
    text = "\n".join(text_parts) or (resp.get("output_text") or "")
    u = resp.get("usage") or {}
    return {"text": text, "citations": cites or extract_citations(text), "search_queries": queries,
            "usage": {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
                      "cost_usd": None}, "model": resp.get("model")}


def _live_transport(request: dict, timeout: float = 120) -> dict:
    require_live("openai", ALLOW_ENV)
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise LiveDisabled("openai: OPENAI_API_KEY not set")
    headers = dict(request["headers"])
    headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(request["url"], data=json.dumps(request["body"]).encode(),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read().decode())


class OpenAIEngine(Engine):
    name = "openai"

    def __init__(self, model: str = DEFAULT_MODEL, transport=None, web_search: bool = True, **_):
        self.model = model
        self.transport = transport
        self.web_search = web_search
        self.live = transport is None

    def ask(self, prompt_text: str, **ctx) -> dict:
        if self.transport is None:
            require_live(self.name, ALLOW_ENV)
            budget.check(1)
        req = build_request(prompt_text, self.model, self.web_search)
        t0 = time.monotonic()
        err, parsed, ok = None, None, False
        try:
            parsed = parse_output((self.transport or _live_transport)(req))
            ok = bool(parsed["text"].strip())
            err = None if ok else "empty answer"
        except LiveDisabled:
            raise
        except Exception as e:
            err = f"{type(e).__name__}: {e}"[:400]
        secs = time.monotonic() - t0
        if self.transport is None:
            budget.log_run(self.name, self.model, ctx.get("purpose", "engine"), ok, secs,
                           measurement_id=ctx.get("measurement_id"), error=err)
        parsed = parsed or {"text": "", "citations": [], "search_queries": [], "usage": {}, "model": None}
        meta = {"web_search": self.web_search, "search_queries": parsed["search_queries"], "isolated": True,
                "transport": "mock" if self.transport else "live",
                "cmd": f"POST {OPENAI_URL} Authorization: Bearer <redacted>"}
        return make_result(self.name, parsed["model"] or self.model, prompt_text, parsed["text"], ok=ok,
                           error=err, seconds=secs, citations=parsed["citations"], usage=parsed["usage"],
                           engine_meta=meta)
