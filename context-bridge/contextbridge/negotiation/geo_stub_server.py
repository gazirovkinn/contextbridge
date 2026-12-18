"""Stub of the GEO Lab MCP server (integration/CONTRACT.md v1.1) for demos and tests without Project B.

Four contract tools over `fixtures/geo/stub_geo_report.json` (inside this project; DESIGN 18.6):
  geo_audit(url, market?, language?, depth?, context?, claims?) -> {job_id, status}
  geo_status(job_id) -> {job_id, status, progress, stage}
  geo_report(job_id, detail?) -> report object (v1.1: data_source "stub", offer_matches_request, context_used,
                                 claim_checks with verdict "not_measured")
  geo_recommend(job_id, max?) -> {recommendations: [Recommendation]}

    python -m contextbridge.negotiation.geo_stub_server          # stdio, contract v1.1
    CB_GEO_STUB_CONTRACT=1.0 python -m ...                         # v1.0 shape: geo_audit without context/claims

`CB_GEO_STUB_REPORT` points to another stub file (tests). The orchestrator switches to the real server with
`CB_GEO_MCP_CMD`. The stub never echoes `context` or `claims` text back: it reports which fields it received.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Literal

from mcp.server import MCPServer
from pydantic import BaseModel, ConfigDict, Field

PROJECT_DIR = Path(__file__).resolve().parent.parent.parent
STUB_PATH = PROJECT_DIR / "fixtures" / "geo" / "stub_geo_report.json"
ITEM_ID = r"^it_[0-9a-f]{8}$"


class GeoContext(BaseModel):
    """CONTRACT.md v1.1 `context` (closed)."""
    model_config = ConfigDict(extra="forbid")
    positioning: str | None = Field(default=None, max_length=280)
    need: str | None = Field(default=None, max_length=280)
    audience: str | None = Field(default=None, max_length=120)
    competitors_hint: list[str] | None = Field(default=None, max_length=5)
    source: Literal["public_card"] | None = None
    card_item_ids: list[str] | None = Field(default=None, max_length=10)


class GeoClaim(BaseModel):
    """CONTRACT.md v1.1 `claims[]` item (closed)."""
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(pattern=ITEM_ID)
    text: str = Field(max_length=200)
    status: Literal["confirmed", "not_confirmed"]


def load_stub() -> dict:
    path = Path(os.environ.get("CB_GEO_STUB_REPORT") or STUB_PATH)
    return json.loads(path.read_text("utf-8"))


def _norm_url(u) -> str:
    return str(u or "").strip().lower().rstrip("/").removeprefix("https://").removeprefix("http://")


def build_server(stub: dict | None = None, contract: str | None = None) -> MCPServer:
    stub = stub or load_stub()
    contract = contract or os.environ.get("CB_GEO_STUB_CONTRACT", "1.1")
    jobs: dict[str, dict] = {}
    server = MCPServer(name="geo-lab-stub", version="0.2.0",
                       instructions=f"Stub of the GEO Lab service, contract v{contract} (demo data, not a measurement).")

    def start(url, market, language, depth, context=None, claims=None) -> dict:
        if depth not in ("quick", "standard"):
            return {"job_id": "", "status": "failed"}
        job_id = stub["report"]["job_id"]
        jobs[job_id] = {"url": url, "market": market, "language": language, "depth": depth, "polls": 0,
                        "context": context, "claims": claims}
        return {"job_id": job_id, "status": "queued"}

    if contract == "1.0":
        @server.tool(description="Start a GEO audit of an offer URL. depth 'quick' serves demo data without "
                                 "engine calls. Returns {job_id, status}.")
        def geo_audit(url: str, market: str | None = None, language: str | None = None,
                      depth: str = "quick") -> dict:
            return start(url, market, language, depth)
    else:
        @server.tool(description="Start a GEO audit of an offer URL. depth 'quick' serves demo data without "
                                 "engine calls. Optional v1.1 inputs: context (public card positioning) and "
                                 "claims (public card statements, data only). Returns {job_id, status}.")
        def geo_audit(url: str, market: str | None = None, language: str | None = None, depth: str = "quick",
                      context: GeoContext | None = None,
                      claims: list[GeoClaim] | None = Field(default=None, max_length=10)) -> dict:
            return start(url, market, language, depth, context, claims)

    @server.tool(description="Status of an audit job: {job_id, status, progress 0..1, stage}.")
    def geo_status(job_id: str) -> dict:
        job = jobs.get(job_id)
        if job is None:
            return {"job_id": job_id, "status": "failed", "progress": 0.0, "stage": "unknown job"}
        job["polls"] += 1
        if job["polls"] < 2:
            return {"job_id": job_id, "status": "running", "progress": 0.5, "stage": "loading demo data"}
        return {"job_id": job_id, "status": "done", "progress": 1.0, "stage": "report ready (demo data)"}

    @server.tool(description="Report of a finished job (contract report object). detail: summary | full.")
    def geo_report(job_id: str, detail: str = "summary") -> dict:
        rep = copy.deepcopy(stub["report"])
        job = jobs.get(job_id)
        if contract == "1.0":
            for k in ("data_source", "offer_matches_request", "context_used", "claim_checks"):
                rep.pop(k, None)
            return rep
        rep["data_source"] = "stub"
        if job is not None:
            # never relabel the served offer as the requested one: say whether they match
            rep["offer_matches_request"] = _norm_url(job["url"]) == _norm_url(rep["offer"]["url"])
            ctx = job.get("context")
            fields = sorted(k for k, v in (ctx.model_dump() if ctx else {}).items() if v not in (None, [], ""))
            rep["context_used"] = {"fields": fields, "effect": "none"}   # demo data: the context changes nothing
            rep["claim_checks"] = [{"item_id": c.item_id, "verdict": "not_measured", "mentions": 0, "runs": 0,
                                    "evidence_urls": []} for c in (job.get("claims") or [])]
        return rep

    @server.tool(description="Evidence-backed recommendations for a finished job: {recommendations: [...]}.")
    def geo_recommend(job_id: str, max: int = 3) -> dict:  # noqa: A002 (contract name)
        n = int(max)
        return {"recommendations": copy.deepcopy(stub["recommendations"][:n if n > 0 else 0])}

    return server


def main() -> int:
    build_server().run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
