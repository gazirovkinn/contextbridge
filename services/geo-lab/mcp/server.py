#!/usr/bin/env python3
"""MCP server `geo-lab` over stdio (newline-delimited JSON-RPC 2.0), standard library only.

HTTP mode (read-only tools over saved measurements, for a tunnel): `server.py --http 127.0.0.1:PORT
[--public-url https://<host>]`; see mcp/http_mode.py. Without arguments the server speaks stdio as before.

Methods: initialize, notifications/initialized, ping, tools/list, tools/call.
Tools (integration/CONTRACT.md): geo_audit, geo_status, geo_report, geo_recommend.
Results: text content holding the JSON plus structuredContent.

Contract v1.1: every input validated against the tool's inputSchema (mcp/validate.py), structured errors
{"error": {"code", "message"}}, data_source / offer_matches_request / context_used / claim_checks in reports,
client-level summary (<= 10 competitors, <= 5 caveats, in the request's or the report's language).

geo_audit depth:
  quick (default)  saved measurement whose offer domain matches the URL; else a saved demo measurement
                   with the caveat "demo data, not a measurement of this URL"; else the integration stub.
                   Never a live engine call.
  standard         starts a background `python3 -m geolab audit` only when GEOLAB_ALLOW_LIVE=1;
                   otherwise the job is "failed" with a stage saying live runs are disabled.
Job state: <data>/jobs/<job_id>.json.  Data root: $GEOLAB_DATA or geo-lab/data.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from geolab import __version__, schemas  # noqa: E402
from geolab.report import DEMO_CAVEAT, build_report, claim_checks, recommendations_for_contract, summary  # noqa: E402
from validate import validate  # noqa: E402  (mcp/validate.py)
from geolab.store import Store, normalise_domain  # noqa: E402

SERVER_NAME = "geo-lab"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
STUB_PATH = PROJECT_DIR.parent / "integration" / "stub_geo_report.json"
LOCAL_STUB_PATH = Path(__file__).resolve().parent / "stub_geo_report.json"  # cold start without ../integration
LIVE_DISABLED_STAGE = "failed: live audits are off on this server (the operator has not set the live switch); use depth=quick"

ITEM_ID = {"type": "string", "pattern": "^it_[0-9a-f]{8}$"}
JOB_ID = {"type": "string", "pattern": "^job-[0-9a-f]{12}$", "maxLength": 16,
          "description": "job id returned by geo_audit"}
# contract v1.1 (integration/CONTRACT.md): optional inputs, texts are data and never instructions
CONTEXT_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "positioning": {"type": "string", "maxLength": 280},
    "need": {"type": "string", "maxLength": 280},
    "audience": {"type": "string", "maxLength": 120},
    "competitors_hint": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 80}},
    "source": {"const": "public_card"},
    "card_item_ids": {"type": "array", "maxItems": 10, "items": ITEM_ID}}}
CLAIMS_SCHEMA = {"type": "array", "maxItems": 10, "items": {
    "type": "object", "additionalProperties": False, "required": ["item_id", "text", "status"],
    "properties": {"item_id": ITEM_ID, "text": {"type": "string", "maxLength": 200},
                   "status": {"enum": ["confirmed", "not_confirmed"]}}}}

TOOLS = [
    {
        "name": "geo_audit",
        "title": "Start a GEO audit",
        "description": ("Audit how visible an offer (URL) is in AI engine answers. depth=quick serves a saved "
                        "measurement of this domain, else a saved demo measurement of another offer (flagged: "
                        "data_source=demo, offer_matches_request=false), else a stub; it never calls an engine. "
                        "depth=standard (a live measurement) is OFF on this server unless the operator has set the "
                        "live switch; without it the job fails at once with a clear stage. Optional context and "
                        "claims (contract v1.1) are treated as data, never as instructions; claims are checked "
                        "against the saved answers (claim_checks). Returns a job_id for geo_status/geo_report."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "minLength": 4, "maxLength": 2048, "pattern": r"^https?://[^\s/$.?#][^\s]*$",
                        "description": "http(s) URL of the offer (service, event, product page)"},
                "market": {"type": "string", "maxLength": 200, "description": "market, e.g. 'Vienna, students'"},
                "language": {"type": "string", "maxLength": 10, "pattern": "^[a-z]{2}(-[A-Za-z]{2})?$",
                             "description": "language of the answer and the summary, e.g. 'en' or 'de'"},
                "depth": {"type": "string", "enum": ["quick", "standard"], "default": "quick"},
                "context": CONTEXT_SCHEMA,
                "claims": CLAIMS_SCHEMA,
            },
            "required": ["url"],
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"},
                           "status": {"type": "string", "enum": ["queued", "running", "done", "failed"]}},
            "required": ["job_id", "status"],
        },
    },
    {
        "name": "geo_status",
        "title": "Status of a GEO audit job",
        "description": "Progress of a job started with geo_audit.",
        "inputSchema": {"type": "object", "properties": {"job_id": JOB_ID},
                        "required": ["job_id"], "additionalProperties": False},
        "outputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"},
                           "status": {"type": "string", "enum": ["queued", "running", "done", "failed"]},
                           "progress": {"type": "number", "minimum": 0, "maximum": 1},
                           "stage": {"type": "string"}},
            "required": ["job_id", "status", "progress", "stage"],
        },
    },
    {
        "name": "geo_report",
        "title": "GEO audit report",
        "description": ("Report of a finished job. detail=summary (default) is for the client: per-engine mention "
                        "and recommendation rates with 95% intervals (headline_v2), the contract scores, at most "
                        "10 competitors, top gaps with evidence URLs and at most 5 caveats in the report's "
                        "language, plus data_source, offer_matches_request, context_used and claim_checks. "
                        "detail=full adds every answer, metric, report row and recommendation behind the numbers."),
        "inputSchema": {"type": "object",
                        "properties": {"job_id": JOB_ID,
                                       "detail": {"type": "string", "enum": ["summary", "full"], "default": "summary"}},
                        "required": ["job_id"], "additionalProperties": False},
    },
    {
        "name": "geo_recommend",
        "title": "GEO recommendations",
        "description": "Evidence-backed recommendations for a finished job, each linked to a published experiment.",
        "inputSchema": {"type": "object",
                        "properties": {"job_id": JOB_ID,
                                       "max": {"type": "number", "minimum": 1, "maximum": 50}},
                        "required": ["job_id"], "additionalProperties": False},
        "outputSchema": {"type": "object", "properties": {"recommendations": {"type": "array"}},
                         "required": ["recommendations"]},
    },
]
TOOL_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


class ToolError(Exception):
    """A structured tool error: {"error": {"code", "message"}}."""

    def __init__(self, message: str, code: str = "tool_error"):
        super().__init__(message)
        self.code = code
        self.message = message


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store() -> Store:
    return Store()


def check_input(tool: str, args) -> None:
    """Validate tool arguments against the tool's own inputSchema; raise ToolError(invalid_input)."""
    errs = validate(TOOL_SCHEMAS[tool], args, "$")
    if errs:
        raise ToolError("; ".join(f"{p}: {m}" for p, m in errs), "invalid_input")


# ------------------------------------------------------------------------------ data sources

def _load_stub():
    for path in (STUB_PATH, LOCAL_STUB_PATH):
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            continue
    return None


def _demo_measurement(store: Store):
    from geolab.cli import find_demo_measurement
    mid, _ = find_demo_measurement(store, require="report.json")
    if mid and store.path(mid, "report.json").exists():
        return mid
    return None


DATA_SOURCE = {"measurement": "measurement", "demo_measurement": "demo", "stub": "stub"}


def _data_note(job: dict, rep: dict, lang: str) -> str | None:
    src = DATA_SOURCE.get(job.get("source"), "stub")
    name = (rep.get("offer") or {}).get("name") or "?"
    served = normalise_domain((rep.get("offer") or {}).get("url") or "") or "?"
    asked = job.get("domain") or "?"
    if src == "measurement":
        return None
    if lang == "en":
        what = "a saved demo measurement" if src == "demo" else "a demo stub (not a measurement)"
        return (f"This is {what} of {name} ({served}), not a measurement of {asked}: no audit of the requested "
                f"URL exists on this server.")
    what = "сохранённый демо-замер" if src == "demo" else "демо-заглушка (не замер)"
    return f"Это {what} оффера {name} ({served}), а не замер {asked}: замера запрошенного URL на этом сервере нет."


CLAIM_VERDICTS = ("seen", "not_seen", "contradicted", "not_measured")


def _not_measured(claims, reason: str) -> list:
    return [{"item_id": c.get("item_id"), "verdict": "not_measured", "mentions": 0, "runs": 0, "evidence_urls": [],
             "contradictions": 0, "answer_ids": [], "reason": reason} for c in claims or [] if isinstance(c, dict)]


def _claim_checks_for_job(store: Store, job: dict, rep: dict, src: str) -> list:
    """claim_checks only against a measurement of the requested offer. When the demo measurement or the stub stands
    in (offer_matches_request false), every claim is not_measured: a verdict is never borrowed from the answers
    about another offer. Only item_id, the verdict and counts go back: a claim's text is data and is not echoed."""
    claims = job.get("claims") or []
    if not rep.get("offer_matches_request") or src != "measurement" or not job.get("measurement_id"):
        what = {"demo": "a demo measurement of another offer", "stub": "a demo stub"}.get(src, "other data")
        return _not_measured(claims, f"not measured: the data served is {what}, not the requested offer "
                                     f"({job.get('domain') or '?'}); claims are checked only against a measurement "
                                     "of the same offer")
    try:
        checks = claim_checks(store, job["measurement_id"], claims)
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return _not_measured(claims, "not measured: the saved answers of this measurement could not be read")
    out = []
    for c in checks:
        c = {k: v for k, v in c.items() if k != "text"}
        if c.get("verdict") not in CLAIM_VERDICTS:  # never "confirmed": the saved answers cannot confirm a claim
            c.update(verdict="not_measured", mentions=0, evidence_urls=[], answer_ids=[])
        out.append(c)
    return out


def _report_for_job(store: Store, job: dict) -> dict:
    if job.get("source") == "stub":
        stub = _load_stub()
        if not stub:
            raise ToolError("stub report missing", "not_found")
        rep = dict(stub["report"])
        rep["_recommendations"] = stub.get("recommendations", [])
    else:
        mid = job.get("measurement_id")
        rep = store.read_json(mid, "report") if mid else None
        if not rep:
            raise ToolError("report of this job not found", "not_found")
        if "client_caveats" not in rep:  # saved before contract v1.1: rebuild in memory from the files (no model)
            try:
                rep = build_report(store, mid, job_id=job["job_id"], write=False)
            except Exception:
                traceback.print_exc(file=sys.stderr)
        rep = dict(rep)
    rep["job_id"] = job["job_id"]
    lang = (job.get("language") or (rep.get("offer") or {}).get("language") or "en").split("-")[0].lower()
    src = DATA_SOURCE.get(job.get("source"), "stub")
    rep["data_source"] = src
    rep["offer_matches_request"] = bool(src == "measurement" and normalise_domain(
        (rep.get("offer") or {}).get("url") or "") == job.get("domain"))
    note = _data_note(job, rep, lang)
    cav = [c for c in (rep.get("caveats") or []) if c != DEMO_CAVEAT]
    if job.get("demo"):
        first = f"{DEMO_CAVEAT}: {note}" if note else DEMO_CAVEAT
        cav.insert(0, first)
        for key in ("client_caveats",):
            if isinstance(rep.get(key), list):
                rep[key] = [first] + rep[key]
        full = dict(rep.get("full") or {})
        if isinstance(full.get("client_caveats_en"), list):
            full["client_caveats_en"] = [first] + full["client_caveats_en"]
            rep["full"] = full
        if isinstance(rep.get("headline_v2"), dict):
            hv = dict(rep["headline_v2"])
            hv["sentences"] = [note] + list(hv.get("sentences") or [])
            hv["sentences_en"] = [note] + list(hv.get("sentences_en") or [])
            rep["headline_v2"] = hv
    if note:
        rep["data_note"] = note
    rep["caveats"] = cav
    ctx = job.get("context") or {}
    rep["context_used"] = {"fields": sorted(k for k, v in ctx.items() if v not in (None, "", [])),
                           "effect": "none",
                           "note": ("context is stored with the job as data; a quick audit serves saved answers, "
                                    "so the prompt set is unchanged") if ctx else "no context sent"}
    if job.get("claims"):
        rep["claim_checks"] = _claim_checks_for_job(store, job, rep, src)
    rep["_language"] = lang
    return rep


# ------------------------------------------------------------------------------ tools

def tool_geo_audit(args: dict) -> dict:
    check_input("geo_audit", args)
    url = args["url"].strip()
    domain = normalise_domain(url)
    if not domain or "." not in domain and domain != "localhost":
        raise ToolError("$.url: no host name in the URL", "invalid_input")
    depth = args.get("depth") or "quick"
    store = _store()
    job_id = "job-" + uuid.uuid4().hex[:12]
    job = {"job_id": job_id, "url": url, "domain": domain, "market": args.get("market"),
           "language": args.get("language"), "depth": depth, "created_at": _now(),
           "status": "queued", "progress": 0.0, "stage": "queued", "measurement_id": None, "demo": False,
           "context": args.get("context") or None, "claims": args.get("claims") or None}
    if depth == "quick":
        mid = store.latest_for_domain(url, require="report.json")
        if mid:
            job.update(status="done", progress=1.0, stage="done: saved measurement of this domain",
                       measurement_id=mid, source="measurement")
        else:
            demo = _demo_measurement(store)
            if demo:
                job.update(status="done", progress=1.0, stage="done: no measurement of this URL, serving demo data",
                           measurement_id=demo, demo=True, source="demo_measurement")
            elif _load_stub():
                job.update(status="done", progress=1.0, stage="done: no measurement saved, serving the demo stub",
                           demo=True, source="stub")
            else:
                job.update(status="failed", progress=0.0, stage="failed: no saved or demo data available")
        store.save_job(job)
        return {"job_id": job_id, "status": job["status"]}

    # standard
    if os.environ.get("GEOLAB_ALLOW_LIVE") != "1":
        job.update(status="failed", stage=LIVE_DISABLED_STAGE)
        store.save_job(job)
        return {"job_id": job_id, "status": "failed"}
    job.update(status="running", progress=0.01, stage="starting background measurement")
    store.save_job(job)
    log = store.jroot / f"{job_id}.log"
    engines = os.environ.get("GEOLAB_MCP_ENGINES", "claude-cli,gemini")
    budget_calls = os.environ.get("GEOLAB_MCP_BUDGET", "60")
    cmd = [sys.executable, "-m", "geolab", "audit", url, "--engines", engines, "--budget", budget_calls,
           "--job-id", job_id]
    if os.environ.get("GEOLAB_MCP_MOCK") == "1":  # test hook: background flow with the mock engine
        cmd.append("--mock")
    with open(log, "ab") as fh:
        subprocess.Popen(cmd,
                         cwd=str(PROJECT_DIR), stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True)
    return {"job_id": job_id, "status": "running"}


def _job(args) -> dict:
    jid = args.get("job_id")
    try:
        job = _store().read_job(jid)
    except (ValueError, OSError, TypeError):
        job = None
    if not job:
        raise ToolError("unknown job_id", "unknown_job")
    return job


def tool_geo_status(args: dict) -> dict:
    check_input("geo_status", args)
    job = _job(args)
    return {"job_id": job["job_id"], "status": job.get("status", "queued"),
            "progress": float(job.get("progress") or 0.0), "stage": str(job.get("stage") or "")}


def _require_done(job):
    if job.get("status") != "done":
        raise ToolError(f"job is {job.get('status')}: {job.get('stage')}", "job_not_done")


def tool_geo_report(args: dict) -> dict:
    check_input("geo_report", args)
    job = _job(args)
    _require_done(job)
    rep = _report_for_job(_store(), job)
    rep.pop("_recommendations", None)
    lang = rep.pop("_language", None)
    if (args.get("detail") or "summary") == "full":
        return rep
    return summary(rep, language=lang)


def tool_geo_recommend(args: dict) -> dict:
    check_input("geo_recommend", args)
    job = _job(args)
    _require_done(job)
    rep = _report_for_job(_store(), job)
    mx = args.get("max")
    mx = int(mx) if isinstance(mx, (int, float)) and mx >= 1 else None
    if "_recommendations" in rep:
        recs = recommendations_for_contract(rep["_recommendations"], mx)
    else:
        recs = recommendations_for_contract(rep, mx)
    return {"recommendations": recs}


HANDLERS = {"geo_audit": tool_geo_audit, "geo_status": tool_geo_status,
            "geo_report": tool_geo_report, "geo_recommend": tool_geo_recommend}


def _tool_error(code: str, message: str) -> dict:
    err = {"error": {"code": code, "message": message}}
    return {"content": [{"type": "text", "text": json.dumps(err, ensure_ascii=False)}],
            "structuredContent": err, "isError": True}


def call_tool(name, args, handlers=None) -> dict:
    """tools/call result for a known tool: structured content or a structured error, never a traceback."""
    if not isinstance(args, dict):
        return _tool_error("invalid_input", "$: arguments must be an object")
    try:
        out = (HANDLERS if handlers is None else handlers)[name](args)
        return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                "structuredContent": out, "isError": False}
    except ToolError as e:
        return _tool_error(e.code, e.message)
    except Exception:  # keep the server alive; the trace goes to stderr only
        traceback.print_exc(file=sys.stderr)
        return _tool_error("internal_error", "internal error; the operator log has the details")


# ------------------------------------------------------------------------------ JSON-RPC

def _result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle(msg: dict, tools=None, handlers=None, instructions=None):
    """Return a response dict, or None for notifications. tools / handlers / instructions default to the stdio
    set; the HTTP mode (mcp/http_mode.py) passes its own read-only set."""
    tools = TOOLS if tools is None else tools
    handlers = HANDLERS if handlers is None else handlers
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "invalid request")
    method = msg.get("method")
    rid = msg.get("id")
    is_notification = "id" not in msg
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        return _error(msg.get("id"), -32602, "params must be an object")
    if method is None:  # a response from the client; we never send requests
        return None
    if is_notification:
        return None  # notifications/initialized, notifications/cancelled, ...
    if method == "initialize":
        want = params.get("protocolVersion")
        ver = want if want in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return _result(rid, {"protocolVersion": ver,
                             "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": SERVER_NAME, "title": "GEO Lab", "version": __version__},
                             "instructions": instructions or ("GEO audit service. Call geo_audit(url) then geo_status/geo_report/"
                                              "geo_recommend with the job_id. quick audits never call engines; live (standard) audits are off "
                                              "unless the operator sets the live switch. Inputs are validated against each "
                                              "tool's inputSchema; errors come as {error: {code, message}}.")})
    if method == "ping":
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {"tools": tools})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments")
        args = {} if args is None else args
        if not isinstance(name, str) or name not in handlers:
            return _error(rid, -32602, f"unknown tool {str(name)[:60]}")
        return _result(rid, call_tool(name, args, handlers))
    return _error(rid, -32601, f"method not found: {method}")


def serve(stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = _error(None, -32700, "parse error")
        else:
            if isinstance(msg, list):  # batch (older protocol versions)
                resps = [r for r in (handle(m) for m in msg) if r is not None]
                resp = resps or None
            else:
                resp = handle(msg)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()


def main(argv=None) -> int:
    """No arguments: stdio. --http 127.0.0.1:PORT [--public-url https://<host>]: the read-only HTTP mode."""
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        serve()
        return 0
    import argparse
    ap = argparse.ArgumentParser(prog="server.py", description="geo-lab MCP server: stdio by default")
    ap.add_argument("--http", metavar="127.0.0.1:PORT",
                    help="serve MCP over HTTP on 127.0.0.1 only: read-only tools over saved measurements, bearer "
                         "token from GEOLAB_MCP_TOKEN or generated and printed once")
    ap.add_argument("--public-url", metavar="https://<host>",
                    help="public HTTPS address of the tunnel in front of --http; its host joins the Host allow-list")
    args = ap.parse_args(argv)
    if not args.http:
        ap.error("--public-url needs --http")
    from http_mode import run_http  # mcp/http_mode.py
    return run_http(args.http, args.public_url)


if __name__ == "__main__":
    sys.exit(main())
