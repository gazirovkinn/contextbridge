"""Consumer-surface adapters from Fedor's schema, stage 4 (DESIGN 12.4, IMPROVE F5): ChatGPT Search and Google
AI Overviews collected through Apify actors. Same interface as every engine: Engine.ask(prompt) -> answer dict.

  chatgpt-search  surface consumer_web, collector apify:zen-studio        (source chatgpt.com)
  google-aio      surface consumer_web, collector apify:kaleidoscopelabs (source: the AI Overview block of Google
                                                                          Search; a result page without the block
                                                                          is status no_ai_block, not an error)

Modes:
  fixture (default)  reads saved actor items (tests/fixtures/d4b/*.json, invented and labelled as fixtures)
  dry_run            prints the request it would send and the unit it would be billed in; returns not_finished
  live               refused unless the operator sets GEOLAB_ALLOW_APIFY=1 (and never under GEOLAB_NO_LIVE=1);
                     this builder never set it and never called Apify. The token is read only inside the live
                     transport (APIFY_TOKEN) and never logged or returned.

NOT VERIFIED (needs a live check, as Fedor's own note on the schema says: "Доступ, режим, география, поля и
скорость требуют живой проверки"): the actor ids, their input field names (query list, country, language,
proxy), the item field names parsed below, the access mode (sign-in state of ChatGPT, Google locale), the
geography a run is served from, the billing unit and its price, and the run time. The parsers read items
defensively under several plausible names and record the raw item keys in engine_meta so that the first
live item shows which names are real.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from .. import budget
from .base import Engine, LiveDisabled, extract_citations, make_result, require_live

ALLOW_ENV = "GEOLAB_ALLOW_APIFY"
APIFY_RUN_SYNC = "https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
FIXTURE_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "d4b"

SURFACES = {
    "chatgpt-search": {
        "collector": "apify:zen-studio",
        "actor": "zen-studio~chatgpt-search-scraper",  # placeholder id: not verified
        "source": "chatgpt.com (ChatGPT Search)",
        "fixture": "chatgpt_search_items.json",
        "billing_unit": "1 dataset item (one ChatGPT answer) per prompt; pay-per-result price from the actor page "
                        "(not verified)",
    },
    "google-aio": {
        "collector": "apify:kaleidoscopelabs",
        "actor": "kaleidoscopelabs~google-ai-overview-scraper",  # placeholder id: not verified
        "source": "Google Search result page, AI Overview block",
        "fixture": "google_aio_items.json",
        "billing_unit": "1 dataset item (one Google result page) per prompt, charged also when the page has no AI "
                        "Overview block; pay-per-result price from the actor page (not verified)",
    },
}
TEXT_KEYS = ("answer", "response", "text", "markdown", "content", "answerText", "result")
LINK_KEYS = ("citations", "sources", "links", "references", "searchResults")
AIO_KEYS = ("aiOverview", "ai_overview", "aio", "aiOverviewBlock")
NOT_DONE = ("RUNNING", "READY", "TIMED-OUT", "TIMED_OUT", "ABORTED", "ABORTING", "PENDING")


def build_actor_input(surface: str, prompt: str, country: str = "AT", language: str = "en") -> dict:
    """Actor input as we expect it; field names not verified."""
    if surface == "google-aio":
        return {"queries": [prompt], "countryCode": country.lower(), "languageCode": language, "maxPagesPerQuery": 1,
                "includeAiOverview": True}
    return {"prompts": [prompt], "country": country, "language": language, "webSearch": True}


def build_request(surface: str, prompt: str, country: str = "AT", language: str = "en", actor: str | None = None) -> dict:
    """{"method","url","headers","body","billing_unit"}; the token is a placeholder."""
    cfg = SURFACES[surface]
    return {"method": "POST", "url": APIFY_RUN_SYNC.format(actor=actor or cfg["actor"]),
            "headers": {"Content-Type": "application/json", "Authorization": "Bearer <redacted>"},
            "body": build_actor_input(surface, prompt, country, language),
            "billing_unit": cfg["billing_unit"], "collector": cfg["collector"], "source": cfg["source"]}


def _links(obj) -> list | None:
    """Citations from an item; None when no link field exists at all (links not extracted)."""
    found = None
    for k in LINK_KEYS:
        if k in (obj or {}):
            found = found or []
            for x in obj.get(k) or []:
                if isinstance(x, str):
                    found.append({"url": x, "title": ""})
                elif isinstance(x, dict):
                    u = x.get("url") or x.get("link") or x.get("href")
                    if isinstance(u, str):
                        found.append({"url": u, "title": str(x.get("title") or x.get("name") or "")})
    return found


def _text(obj) -> str:
    for k in TEXT_KEYS:
        v = (obj or {}).get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def parse_item(surface: str, item) -> dict:
    """One actor item -> {status, text, citations, error, meta}. Statuses per DESIGN 12.4."""
    if not isinstance(item, dict):
        return {"status": "collection_error", "text": "", "citations": [], "error": "item is not an object",
                "meta": {}}
    meta = {"item_keys": sorted(item)[:30]}
    run_status = str(item.get("runStatus") or item.get("status") or "").upper()
    if run_status in NOT_DONE:
        return {"status": "not_finished", "text": "", "citations": [], "error": None, "meta": meta}
    if item.get("error") or item.get("errorMessage") or run_status == "FAILED":
        return {"status": "collection_error", "text": "", "citations": [],
                "error": str(item.get("error") or item.get("errorMessage") or "actor run failed")[:300], "meta": meta}
    body = item
    if surface == "google-aio":
        aio = next((item[k] for k in AIO_KEYS if k in item), None)
        if aio in (None, {}, "", []) or item.get("hasAiOverview") is False:
            return {"status": "no_ai_block", "text": "", "citations": [], "error": None, "meta": meta}
        body = aio if isinstance(aio, dict) else {"text": str(aio)}
    text = _text(body)
    if not text.strip():
        return {"status": "collection_error", "text": "", "citations": [], "error": "empty answer", "meta": meta}
    links = _links(body)
    if links is None and surface == "google-aio":
        links = _links(item)
    if links is None:
        inline = extract_citations(text)
        if inline:
            return {"status": "answered", "text": text, "citations": inline, "error": None, "meta": meta}
        return {"status": "links_not_extracted", "text": text, "citations": [], "error": None, "meta": meta}
    return {"status": "answered", "text": text, "citations": links, "error": None, "meta": meta}


def load_fixture(surface: str, path=None) -> dict:
    p = Path(path) if path else FIXTURE_DIR / SURFACES[surface]["fixture"]
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def _live_transport(request: dict, timeout: float = 300) -> list:
    """Gated: GEOLAB_ALLOW_APIFY=1 and not GEOLAB_NO_LIVE. Never exercised in this round."""
    require_live("apify", ALLOW_ENV)
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise LiveDisabled("apify: APIFY_TOKEN not set")
    headers = dict(request["headers"])
    headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(request["url"], data=json.dumps(request["body"]).encode(), headers=headers,
                                 method=request["method"])
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https URL)
        out = json.loads(r.read().decode())
    return out if isinstance(out, list) else [out]


class ApifySurfaceEngine(Engine):
    """mode: fixture | dry_run | live. transport: callable(request) -> list of items (tests)."""

    def __init__(self, surface: str, mode: str = "fixture", fixture_path=None, transport=None, country: str = "AT",
                 language: str = "en", actor: str | None = None, out=None, **_):
        if surface not in SURFACES:
            raise KeyError(f"unknown surface {surface!r}")
        if mode not in ("fixture", "dry_run", "live"):
            raise ValueError("mode must be fixture, dry_run or live")
        self.name = surface
        self.surface = surface
        self.mode = mode
        self.fixture_path = fixture_path
        self.transport = transport
        self.country, self.language, self.actor = country, language, actor
        self.model = f"{surface} via {SURFACES[surface]['collector']}"
        self.live = mode == "live" and transport is None
        self.out = out
        self._fixture = None

    def _items_for(self, prompt: str, ctx: dict) -> list:
        if self._fixture is None:
            self._fixture = load_fixture(self.surface, self.fixture_path)
        fx = self._fixture
        by = fx.get("by_prompt") or {}
        item = by.get(prompt) or by.get(str(ctx.get("prompt_id") or "")) or fx.get("default")
        return [item] if item is not None else []

    def ask(self, prompt_text: str, **ctx) -> dict:
        cfg = SURFACES[self.surface]
        req = build_request(self.surface, prompt_text, self.country, self.language, self.actor)
        meta = {"mode": self.mode, "source": cfg["source"], "actor": req["url"].split("/acts/")[1].split("/")[0],
                "billing_unit": cfg["billing_unit"], "web_search": True, "isolated": True,
                "cmd": f"POST {req['url']} Authorization: Bearer <redacted>",
                "not_verified": "actor id, input and item field names, access mode, geography, billing unit"}
        common = dict(surface="consumer_web", collector=cfg["collector"])
        if self.mode == "dry_run":
            shown = {k: req[k] for k in ("method", "url", "headers", "body", "billing_unit", "collector")}
            print(f"[dry-run {self.surface}] would send:\n" + json.dumps(shown, ensure_ascii=False, indent=1),
                  file=self.out or sys.stderr)
            return make_result(self.name, self.model, prompt_text, "", engine_meta={**meta, "dry_run": True,
                               "request": shown}, status="not_finished", **common)
        t0 = time.monotonic()
        if self.mode == "live" and self.transport is None:
            require_live(self.surface, ALLOW_ENV)
            budget.check(1)
        try:
            if self.mode == "fixture":
                items = self._items_for(prompt_text, ctx)
                meta["fixture"] = True
            else:
                items = (self.transport or _live_transport)(req)
        except LiveDisabled:
            raise
        except Exception as e:  # transport failure is a collection error, not a crash
            items, err = None, f"{type(e).__name__}: {e}"[:300]
            return make_result(self.name, self.model, prompt_text, "", error=err, seconds=time.monotonic() - t0,
                               engine_meta=meta, status="collection_error", **common)
        parsed = parse_item(self.surface, items[0] if items else {"error": "no item returned"})
        meta.update(parsed["meta"])
        secs = time.monotonic() - t0
        if self.mode == "live" and self.transport is None:
            budget.log_run(self.name, self.model, ctx.get("purpose", "engine"), parsed["status"] != "collection_error",
                           secs, measurement_id=ctx.get("measurement_id"), error=parsed["error"])
        return make_result(self.name, self.model, prompt_text, parsed["text"], error=parsed["error"], seconds=secs,
                           citations=parsed["citations"], engine_meta=meta, status=parsed["status"], **common)
