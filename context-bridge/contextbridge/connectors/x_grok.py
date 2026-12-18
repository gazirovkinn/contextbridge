"""X connector through Grok's x_search tool. Adapter only (DESIGN section 4).

`XSearchAdapter` builds the request for any object following the ModelBackend protocol (section 9) and parses the
response. The response shape is ASSUMED, NOT VERIFIED against the xAI API: we ask the model to return
{"handle": ..., "posts": [{id, url, author_handle, created_at, text}]} and accept that object in `data` or as JSON
in `text`. Never called live in this round: tests use a fake backend, the demo reads a recorded fixture.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .base import Evidence, make_evidence

SYSTEM = ("You have the x_search tool. Search X for recent original posts written by the given handle. "
          "Return only JSON: {\"handle\": str, \"posts\": [{\"id\": str, \"url\": str, \"author_handle\": str, "
          "\"created_at\": ISO-8601, \"text\": str}]}. Include only posts authored by that handle; no replies by "
          "others, no summaries, no invented posts.")
_URL_OK = re.compile(r"^https://(x|twitter)\.com/[A-Za-z0-9_]{1,15}/status/\d+$")
_HANDLE = re.compile(r"^@?([A-Za-z0-9_]{1,15})$")


def normalize_handle(handle: str) -> str:
    m = _HANDLE.match((handle or "").strip())
    if not m:
        raise ValueError(f"not an X handle: {handle!r}")
    return m.group(1)


class XSearchAdapter:
    def __init__(self, backend, model: str | None = None):
        self.backend = backend
        self.model = model

    @staticmethod
    def build_request(handle: str, max_posts: int = 20) -> dict:
        h = normalize_handle(handle)
        ctx = {"task": "x_search", "handle": h, "max_posts": int(max_posts), "tools": [{"type": "x_search"}]}
        prompt = (f"Find up to {int(max_posts)} recent posts by @{h} on X.\n\n"
                  f"<context_json>{json.dumps(ctx, ensure_ascii=False)}</context_json>\n")
        return {"system": SYSTEM, "prompt": prompt, "purpose": "x_search", "json_mode": True, "context": ctx}

    def fetch(self, handle: str, max_posts: int = 20) -> list[dict]:
        req = self.build_request(handle, max_posts)
        res = self.backend.complete(system=req["system"], prompt=req["prompt"], purpose=req["purpose"],
                                    json_mode=True, model=self.model)
        if not getattr(res, "ok", False):
            raise RuntimeError(f"x_search failed: {getattr(res, 'error', 'unknown error')}")
        return parse_response({"data": res.data, "text": res.text}, handle)


def parse_response(response: dict, handle: str) -> list[dict]:
    """Keep only well-formed posts authored by `handle` with an x.com/twitter.com status URL."""
    h = normalize_handle(handle).lower()
    data = response.get("data")
    if not isinstance(data, dict):
        try:
            data = json.loads(response.get("text") or "")
        except (json.JSONDecodeError, TypeError):
            data = None
    posts = (data or {}).get("posts") or []
    out = []
    for p in posts:
        if not isinstance(p, dict):
            continue
        url, text = str(p.get("url") or ""), str(p.get("text") or "").strip()
        author = str(p.get("author_handle") or "").lstrip("@").lower()
        if not text or author != h or not _URL_OK.match(url) or f"/{h}/" not in url.lower():
            continue
        out.append({"id": str(p.get("id") or url.rsplit("/", 1)[-1]), "url": url, "text": text,
                    "created_at": str(p.get("created_at") or "") or None, "author_handle": author})
    return out


class XGrokConnector:
    name = "x"

    def __init__(self, backend=None, handle: str | None = None):
        self.backend = backend
        self.handle = handle

    def collect(self, source: str, **opts) -> list[Evidence]:
        """`source`: a recorded fixture file, or a handle when a backend is given."""
        p = Path(source)
        if p.suffix == ".json" and p.exists():
            fx = json.loads(p.read_text("utf-8"))
            handle = self.handle or fx.get("request", {}).get("handle") or (fx.get("response", {}).get("data") or {}).get("handle")
            posts = parse_response(fx.get("response") or {}, handle)
        elif self.backend is not None:
            handle = source
            posts = XSearchAdapter(self.backend).fetch(handle, int(opts.get("max_posts", 20)))
        else:
            raise ValueError("x connector needs a fixture file or a backend")
        handle = normalize_handle(handle)
        out = []
        for post in sorted(posts, key=lambda q: (q.get("created_at") or "", q["id"])):
            date = (post.get("created_at") or "")[:10] or None
            out.append(make_evidence("x", "wrote", post["url"], f"@{handle} on X", post["text"], date, True,
                                     {"public_url": post["url"], "handle": handle}))
        return out
