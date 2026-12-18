#!/usr/bin/env python3
"""HTTP mode of the geo-lab MCP server: read-only tools over saved measurements, safe to put behind a tunnel.

Start:  python3 mcp/server.py --http 127.0.0.1:PORT [--public-url https://<host>]

What is served (MCP Streamable HTTP, the request/response half only):
  POST /mcp   one JSON-RPC 2.0 message per request, Content-Type application/json, answer application/json
              (initialize, ping, tools/list, tools/call); notifications and client responses get 202, no body.
  GET  /mcp   405 (this server opens no SSE stream).
Not implemented, on purpose: server-initiated SSE streams (GET, text/event-stream answers), session ids
(Mcp-Session-Id) and DELETE, resumption (Last-Event-ID), JSON-RPC batches, server-to-client requests,
OAuth discovery (the bearer token is static). No rate limit.

Guards, in this order: Host allow-list (421), Origin allow-list when the header is present (403), bearer token
compared in constant time (401 + WWW-Authenticate: Bearer), path (404), method (405), MCP-Protocol-Version when
present (400), Content-Type (415), Content-Length (411 / 413), JSON (400 with a JSON-RPC parse error).

Tools in this mode: geo_measurements, geo_status, geo_report, geo_recommend, geo_slot_machine. geo_audit does not
exist here, nothing is written to the data folder and no engine or model is called whatever the environment says.
Every tool answer passes scrub(): no local paths, operator keys, raw engine errors or usage-limit texts.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

_HERE = Path(__file__).resolve().parent
for _p in (str(_HERE.parent), str(_HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import server as core  # noqa: E402  (mcp/server.py; a second copy when server.py itself runs as __main__)
from validate import validate  # noqa: E402
from geolab.report import ENGINE_DISPLAY, recommendations_for_contract, summary  # noqa: E402
from geolab.stats import wilson  # noqa: E402
from geolab.store import OK_STATUSES, OPERATOR_META_KEYS, Store, normalise_domain  # noqa: E402

BIND_HOST = "127.0.0.1"
ENDPOINT = "/mcp"
TOKEN_ENV = "GEOLAB_MCP_TOKEN"
MIN_TOKEN_LEN = 16
MAX_BODY = 64 * 1024  # bytes; a tools/call of this server is a few hundred bytes
REQUEST_TIMEOUT = 15  # seconds per connection
LIVE_ENV_SWITCHES = ("GEOLAB_ALLOW_LIVE", "GEOLAB_ALLOW_XAI", "GEOLAB_MCP_MOCK")
NOT_IMPLEMENTED = ("server-initiated SSE streams (GET /mcp answers 405; answers are never text/event-stream)",
                   "session ids (no Mcp-Session-Id header is issued or required; DELETE /mcp answers 405)",
                   "resumption and redelivery (Last-Event-ID)",
                   "JSON-RPC batches (HTTP 400 with -32600; one message per POST)",
                   "server-to-client requests and notifications (sampling, elicitation, list_changed)",
                   "OAuth discovery and token issuance (one static bearer token per server start)")

# ------------------------------------------------------------------------------ tools of the HTTP mode

JOB_ID = dict(core.JOB_ID, description="job id of a saved measurement, from geo_measurements")
QUESTION_ID = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,24}$",
               "description": "id of one buyer question of the measurement (from the list this tool returns "
                              "without question_id), e.g. 'p01'"}
_BY_NAME = {t["name"]: t for t in core.TOOLS}

HTTP_TOOLS = [
    {
        "name": "geo_measurements",
        "title": "Saved GEO measurements",
        "description": ("List the measurements saved on this server, each with the job_id that the other tools "
                        "take. Read-only: this server starts no audit and calls no engine; it serves what was "
                        "measured earlier."),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "outputSchema": {"type": "object", "properties": {"measurements": {"type": "array"}},
                         "required": ["measurements"]},
    },
    {
        "name": "geo_status",
        "title": "Status of a saved measurement",
        "description": ("Whether the saved measurement behind a job_id has a finished report (status done) or "
                        "not. Read-only."),
        "inputSchema": {"type": "object", "properties": {"job_id": JOB_ID},
                        "required": ["job_id"], "additionalProperties": False},
        "outputSchema": _BY_NAME["geo_status"]["outputSchema"],
    },
    {
        "name": "geo_report",
        "title": "GEO report of a saved measurement",
        "description": ("Report of a saved measurement. Per engine: in how many answers to non-branded buyer "
                        "questions the offer is named and, separately, in how many it is recommended, each as "
                        "k of n with a 95% interval. A mention is not a recommendation. detail=summary "
                        "(default) also gives at most 10 competitors, top gaps with evidence URLs and at most 5 "
                        "caveats. detail=full adds the report rows with the answer ids behind every number, the "
                        "funnel and the sample statement; single answers are served by geo_slot_machine, "
                        "question by question."),
        "inputSchema": _BY_NAME["geo_report"]["inputSchema"] | {"properties": {
            "job_id": JOB_ID, "detail": {"type": "string", "enum": ["summary", "full"], "default": "summary"}}},
    },
    {
        "name": "geo_recommend",
        "title": "GEO recommendations and the do-not-do list",
        "description": ("Actions for a saved measurement, each tied to a published experiment and marked do, "
                        "test or dont, plus do_not_do: tactics whose published tests found no measurable "
                        "effect. An expected effect is a direction to test, not a promised number."),
        "inputSchema": {"type": "object",
                        "properties": {"job_id": JOB_ID, "max": {"type": "number", "minimum": 1, "maximum": 50}},
                        "required": ["job_id"], "additionalProperties": False},
        "outputSchema": {"type": "object", "properties": {"recommendations": {"type": "array"},
                                                          "do_not_do": {"type": "array"}},
                         "required": ["recommendations", "do_not_do"]},
    },
    {
        "name": "geo_slot_machine",
        "title": "Slot machine: one question, its repeated answers",
        "description": ("The same buyer question was asked several times per engine; this shows the repeated "
                        "answers side by side. For each answer: the offers it names, in order; whether it names "
                        "the measured offer; and the role of the offer (recommended, listed, "
                        "past_or_not_applicable, negative, not_labelled, or not_named when the answer does not "
                        "name it). For the question: the mention rate as numerator of denominator with a 95% "
                        "interval, and the recommendation count as a separate field: a mention is not a "
                        "recommendation. Without question_id it returns the questions with their ids. The "
                        "answers differ from run to run, so one screenshot of one answer proves nothing."),
        "inputSchema": {"type": "object",
                        "properties": {"job_id": JOB_ID, "question_id": QUESTION_ID,
                                       "max_names": {"type": "integer", "minimum": 1, "maximum": 40, "default": 15,
                                                     "description": "at most this many names per answer"}},
                        "required": ["job_id"], "additionalProperties": False},
    },
]
HTTP_SCHEMAS = {t["name"]: t["inputSchema"] for t in HTTP_TOOLS}
HTTP_INSTRUCTIONS = ("GEO Lab, read-only over saved measurements. Start with geo_measurements to get a job_id, "
                     "then geo_slot_machine (one question, its repeated answers), geo_report and geo_recommend. "
                     "No audit can be started here and no engine is called. Read every number with its "
                     "denominator; a mention is not a recommendation. Errors come as {error: {code, message}}.")

# ------------------------------------------------------------------------------ scrubbing of operator details

DROP_KEYS = frozenset(OPERATOR_META_KEYS) | {"engine_meta", "error_raw", "error", "error_kind", "usage", "judge_note",
                                             "raw_text", "restored_from"}
# "restored" is dropped only where it holds a provenance record (who restored what from which operator file);
# "restored": true and the counts "lost_in_incident" stay: they explain a denominator (P1, review point 2).
DROP_IF_RECORD = frozenset({"restored"})
_PATH_RE = re.compile(
    r"(?:file://\S+"
    r"|(?<![\w.:/-])(?:/Users|/home|/root|/private/(?:tmp|var)|/var/folders|/tmp|/opt|/etc)/[^\s\"'<>)]*"
    r"|(?<![\w/])~/[^\s\"'<>)]*"
    r"|\b[A-Za-z]:\\\\?(?:Users|Documents and Settings)\\[^\s\"'<>)]*)")
_REASON_TAIL_RE = re.compile(r"\s*(?:Причина|Reason):[^.]*\.")
_ERROR_RE = re.compile(
    r"hit your [^.;\n]{0,60}limit|usage limit|usage credits|rate.?limit|out of (?:extra )?usage|resets \d"
    r"|\brc=-?\d+|Traceback \(most recent|\b\w+(?:Error|Exception): |PERMISSION_DENIED|permission denied"
    r"|agy-doctor|--yolo|--dangerously|permissions\.allow|stderr|GEOLAB_[A-Z_]+|\b[A-Z]+_API_KEY\b|APIFY_TOKEN"
    r"|лимит\w* (?:подписк|использован)|упёрся в лимит|квот\w* (?:исчерпан|превышен)|превышен\w* квот"
    r"|quota (?:exceeded|exhausted)|exceeded (?:your |the )?quota|RESOURCE_EXHAUSTED|отказал в инструменте"
    r"|engine refused a tool|engine quota|(?:request|call|read|connection|subprocess|operation) timed out"
    r"|timed out after \d|движок не ответил вовремя", re.I)
# ordinary words ("quota", "timed out", "не ответил вовремя") alone do not withhold a string: an answer or a
# recommendation may use them in their normal sense; only the operator phrasings above do (P1, review point 4)
WITHHELD = "[operator detail withheld]"


def scrub_text(s: str) -> str:
    s = _PATH_RE.sub("[path withheld]", s)
    if _ERROR_RE.search(s):
        s = _REASON_TAIL_RE.sub("", s)  # "N answers were not received (...); ... Reason: <category>." keeps the count
        if _ERROR_RE.search(s):
            return WITHHELD
    return s


def scrub(obj):
    """A copy of a tool answer without operator details: operator keys dropped, local paths and raw engine
    error or usage-limit texts replaced. Applied to every answer of the HTTP mode."""
    if isinstance(obj, dict):
        return {(scrub_text(k) if isinstance(k, str) else k): scrub(v) for k, v in obj.items()
                if k not in DROP_KEYS and not (k in DROP_IF_RECORD and isinstance(v, (dict, list)))}
    if isinstance(obj, list):
        return [scrub(x) for x in obj]
    if isinstance(obj, str):
        return scrub_text(obj)
    return obj


# ------------------------------------------------------------------------------ jobs without writing files

def derived_job_id(measurement_id: str) -> str:
    """Stable job id of a saved measurement; nothing is written to <data>/jobs in HTTP mode."""
    return "job-" + hashlib.sha256(("geo-lab-http:" + measurement_id).encode()).hexdigest()[:12]


def _virtual_job(store: Store, mid: str) -> dict:
    offer = store.read_json(mid, "offer") or {}
    url = offer.get("url") or offer.get("final_url") or ""
    job = {"job_id": derived_job_id(mid), "url": url, "domain": normalise_domain(url), "market": None,
           "language": None, "depth": "quick", "measurement_id": mid, "demo": False, "source": "measurement"}
    if store.path(mid, "report.json").exists():
        job.update(status="done", progress=1.0, stage="done: saved measurement")
    else:
        job.update(status="failed", progress=0.0,
                   stage=("no finished report: the collection or analysis of this saved measurement is "
                          "unfinished, and this read-only server does not continue it"))
    return job


def _check(tool: str, args: dict) -> None:
    errs = validate(HTTP_SCHEMAS[tool], args, "$")
    if errs:
        raise core.ToolError("; ".join(f"{p}: {m}" for p, m in errs), "invalid_input")


def _job(store: Store, args: dict) -> dict:
    jid = args.get("job_id")
    for mid in store.list_measurements():
        if derived_job_id(mid) == jid:
            return _virtual_job(store, mid)
    try:
        job = store.read_job(jid)  # a job saved earlier by the stdio server (read only)
    except (ValueError, OSError, TypeError):
        job = None
    if not isinstance(job, dict) or not job.get("job_id"):
        raise core.ToolError("unknown job_id; geo_measurements lists the valid ones", "unknown_job")
    return job


def _done(job: dict) -> None:
    if job.get("status") != "done":
        raise core.ToolError(f"job is {job.get('status')}: {job.get('stage')}", "job_not_done")


# ------------------------------------------------------------------------------ tools

def tool_measurements(args: dict) -> dict:
    _check("geo_measurements", args)
    store = Store()
    saved = {}
    if store.jroot.is_dir():
        for p in sorted(store.jroot.glob("job-*.json")):
            job = store.read_job(p.stem) or {}
            if job.get("measurement_id") and job.get("status") == "done":
                saved.setdefault(job["measurement_id"], []).append(p.stem)
    out = []
    for mid in store.list_measurements():
        offer = store.read_json(mid, "offer") or {}
        plan = store.read_json(mid, "plan") or {}
        prompts = (store.read_json(mid, "prompts") or {}).get("prompts") or []
        has_report = store.path(mid, "report.json").exists()
        out.append({"measurement_id": mid, "job_id": derived_job_id(mid),
                    "offer": {"name": offer.get("name"), "url": offer.get("url") or offer.get("final_url")},
                    "role": plan.get("role") or "primary", "engines": list(plan.get("engines") or []),
                    "questions": len(prompts), "has_report": has_report,
                    "status": "done" if has_report else "no finished report",
                    "saved_job_ids": saved.get(mid, [])[:5]})
    return {"measurements": out,
            "note": ("job_id works with geo_status, geo_report, geo_recommend and geo_slot_machine. A measurement "
                     "with role other than primary is a re-run kept for checking and stays out of headlines.")}


def tool_status(args: dict) -> dict:
    _check("geo_status", args)
    job = _job(Store(), args)
    return {"job_id": job["job_id"], "status": job.get("status", "queued"),
            "progress": float(job.get("progress") or 0.0), "stage": str(job.get("stage") or "")}


FULL_KEEP = ("measurement_id", "role", "rows", "funnel", "sample_statement", "facts_summary", "frozen_prompt_set",
             "comparison_label", "client_caveats_en")


def tool_report(args: dict) -> dict:
    _check("geo_report", args)
    store = Store()
    job = _job(store, args)
    _done(job)
    rep = core._report_for_job(store, job)
    rep.pop("_recommendations", None)
    lang = rep.pop("_language", None)
    out = summary(rep, language=lang)
    gates = _gates(rep.get("full") or {})
    if gates:
        out["gates"] = gates
    if (args.get("detail") or "summary") == "full":
        full = rep.get("full") or {}
        out["full"] = {k: full[k] for k in FULL_KEEP if k in full}
        appr = full.get("approval")
        if isinstance(appr, dict):
            out["full"]["approval"] = {k: appr.get(k) for k in ("status", "label", "label_en") if k in appr}
        out["full_note"] = ("Over HTTP the full report leaves out single answers, entities and the run plan; "
                            "geo_slot_machine serves the answers of one question at a time.")
    return out


def _gates(full: dict) -> dict | None:
    """The report's gate summary (confirmation, plan approval, provenance) in words. The provenance records
    themselves (who restored what from which file) stay on the server; the sentence saying that the gate records
    were restored after an incident is served (P1, review point 2)."""
    g = ((full.get("metrics") or {}).get("verifiable") or {}).get("gates")
    if not isinstance(g, dict):
        return None
    out = {k: g[k] for k in ("restored", "hash_reverifiable", "sentence", "provenance_sentence",
                             "provenance_sentence_en") if k in g and not isinstance(g[k], (dict, list))}
    out["lost_question_ids"] = [str(x) for x in g.get("lost_prompt_ids") or []]
    for step in ("confirmation", "approval"):
        st = g.get(step)
        if isinstance(st, dict):
            out[step] = {k: st[k] for k in ("at", "mode", "mode_label", "plan_version") if k in st}
    return out


def _lost_question_ids(full: dict) -> list:
    g = ((full.get("metrics") or {}).get("verifiable") or {}).get("gates") or {}
    return [str(x) for x in (g.get("lost_prompt_ids") or []) if isinstance(x, str)]


def _lost_note(qid: str, full: dict) -> str:
    lost = ((full.get("funnel") or {}).get("overall") or {}).get("lost_in_incident")
    att = f"; its {lost} planned answer(s) are lost too" if isinstance(lost, int) and lost else ""
    return (f"Question {qid} lost its text in an incident{att}. It is outside every denominator of this report: "
            "nothing was measured for it, which is not an error of the measurement.")


def tool_recommend(args: dict) -> dict:
    _check("geo_recommend", args)
    store = Store()
    job = _job(store, args)
    _done(job)
    rep = core._report_for_job(store, job)
    mx = args.get("max")
    mx = int(mx) if isinstance(mx, (int, float)) and mx >= 1 else None
    internal = rep.get("_recommendations") or (rep.get("full") or {}).get("recommendations") or []
    kinds = {str(r.get("id") or ""): r.get("kind") for r in internal if isinstance(r, dict)}
    recs = recommendations_for_contract(internal, mx)
    for r in recs:
        r["kind"] = kinds.get(r["id"]) if kinds.get(r["id"]) in ("do", "test", "dont") else "test"
    donts, seen = [], set()
    extra = store.read_json(job["measurement_id"], "recommendations_extra") if job.get("measurement_id") else None
    for d in ((extra or {}).get("dont_first") or []) + [r for r in internal if isinstance(r, dict) and r.get("kind") == "dont"]:
        action = str(d.get("action") or "")
        if not action or action in seen:
            continue
        seen.add(action)
        ev = d.get("experiments") or d.get("evidence") or []
        donts.append({"action": action, "expected_effect": str(d.get("expected_effect") or ""),
                      "evidence": [{"source": str(e.get("source") or ""), "url": str(e.get("url") or ""),
                                    "result": str(e.get("result") or "")} for e in ev if isinstance(e, dict)]})
    return {"recommendations": recs, "do_not_do": donts,
            "note": ("kind: do = a mechanical fix, test = a direction to try and re-measure, dont = a tactic whose "
                     "published test found no measurable effect in its own setting.")}


# ------------------------------------------------------------------------------ slot machine

ROLES = ("recommended", "listed", "past_or_not_applicable", "negative")
ROLE_KEYS = ROLES + ("not_labelled", "not_named")


def _rate(k: int, n: int) -> dict:
    if not n:
        return {"numerator": k, "denominator": 0, "value": None, "ci95": None, "ci_method": "none: no answers"}
    lo, hi = wilson(k, n)
    return {"numerator": k, "denominator": n, "value": round(k / n, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "ci_method": "wilson, over the answers of this one question"}


def _counted_ids(full: dict, qid: str) -> dict | None:
    """{engine: [answer ids in the report's denominator]} from metrics.by_prompt, or None when absent."""
    cell = ((full.get("metrics") or {}).get("by_prompt") or {}).get(qid)
    if not isinstance(cell, dict):
        return None
    return {e: list(v.get("answer_ids") or []) for e, v in cell.items() if isinstance(v, dict)}


def _headline_ids(full: dict) -> set | None:
    """Answer ids in the denominators of the report's mention-rate rows, or None for a report without rows."""
    rows = [r for r in full.get("rows") or [] if isinstance(r, dict) and str(r.get("row_id") or "").startswith("mention_rate.")]
    if not rows:
        return None
    return {aid for r in rows for aid in r.get("denominator_ids") or []}


def _in_headline(prompt: dict, got: dict, headline) -> bool:
    if headline is None:
        return prompt.get("family") == "non_branded"
    return any(a.get("answer_id") in headline for v in got.values() for a in v)


def _is_received(a: dict) -> bool:
    status = a.get("status") or ("answered" if a.get("ok") else "collection_error")
    return status in OK_STATUSES and isinstance(a.get("parsed"), dict)


def _question_answers(full: dict, qid: str) -> tuple:
    """(received answers that count, number of attempts without a usable answer) per engine for one question."""
    mine = [a for a in full.get("answers") or [] if isinstance(a, dict) and a.get("prompt_id") == qid]
    counted = _counted_ids(full, qid)
    got, lost = {}, {}
    for a in mine:
        eng = str(a.get("engine") or "unknown")
        ok = (a.get("answer_id") in (counted.get(eng) or [])) if counted is not None else _is_received(a)
        if ok and isinstance(a.get("parsed"), dict):
            got.setdefault(eng, []).append(a)
        else:
            lost[eng] = lost.get(eng, 0) + 1
    for eng in got:
        got[eng].sort(key=lambda a: (int(a.get("rep") or 0) if str(a.get("rep") or "").isdigit() else 0,
                                     str(a.get("answer_id"))))
    return got, lost


def _answer_view(a: dict, roles: dict, ent_names: dict, offer_name: str, max_names: int) -> dict:
    p = a.get("parsed") or {}
    names = []
    for b in sorted((x for x in p.get("brands") or [] if isinstance(x, dict)),
                    key=lambda b: b.get("position") if isinstance(b.get("position"), int) else 10 ** 6):
        name = offer_name if b.get("is_offer") else (ent_names.get(b.get("entity_id")) or b.get("name_raw") or "")
        name = " ".join(str(name).split())[:80]
        if name and name not in names:
            names.append(name)
    named = bool(p.get("offer_mentioned"))
    cell = roles.get(a.get("answer_id")) or {}
    if not named:
        role = "not_named"
    elif cell.get("role") in ROLES and cell.get("valid", True):
        role = cell["role"]
    else:
        role = "not_labelled"
    rep = a.get("rep")
    return {"answer_id": a.get("answer_id"), "run": int(rep) if str(rep or "").isdigit() else rep,
            "offers_named": names[:max_names], "offers_named_total": len(names),
            "names_measured_offer": named,
            "measured_offer_position": p.get("offer_position") if named else None,
            "role": role,
            "fused_with_lookalike": (p.get("identity") == "fused_with_lookalike") if named else None}


def tool_slot_machine(args: dict) -> dict:
    _check("geo_slot_machine", args)
    store = Store()
    job = _job(store, args)
    _done(job)
    mid = job.get("measurement_id")
    rep = store.read_json(mid, "report") if mid else None
    full = (rep or {}).get("full") or {}
    prompts = [p for p in full.get("prompts") or [] if isinstance(p, dict) and p.get("id")]
    if not prompts or not full.get("answers"):
        raise core.ToolError("this job has no saved answers to show (demo stub or a report without answers)",
                             "not_found")
    offer = rep.get("offer") or {}
    offer_name = str(offer.get("name") or "the measured offer")
    head = {"job_id": job["job_id"], "measurement_id": mid, "offer": {"name": offer_name, "url": offer.get("url")}}
    qid = args.get("question_id")
    headline = _headline_ids(full)
    if not qid:
        rows = []
        for p in prompts:
            got, lost = _question_answers(full, p["id"])
            n = sum(len(v) for v in got.values())
            k = sum(1 for v in got.values() for a in v if (a.get("parsed") or {}).get("offer_mentioned"))
            rows.append({"question_id": p["id"], "text": p.get("text"), "family": p.get("family"),
                         "language": p.get("language"), "counts_in_headline": _in_headline(p, got, headline),
                         "answers": n, "named_in": k, "answers_vary": 0 < k < n,
                         "answers_by_engine": {e: len(v) for e, v in sorted(got.items())}})
        known = {p["id"] for p in prompts}
        for lid in _lost_question_ids(full):
            if lid not in known:
                rows.append({"question_id": lid, "text": None, "family": None, "language": None,
                             "counts_in_headline": False, "answers": 0, "named_in": 0, "answers_vary": False,
                             "answers_by_engine": {}, "status": "lost_in_incident", "note": _lost_note(lid, full)})
        rows.sort(key=lambda r: (len(r["question_id"]), r["question_id"]))
        vary = sorted((r for r in rows if r["answers_vary"]), key=lambda r: (-r["answers"], r["question_id"]))
        return {**head, "questions": rows, "suggested_question_ids": [r["question_id"] for r in vary[:5]],
                "note": (f"named_in of answers: in how many of the received answers to this question {offer_name} "
                         "is named (a mention, not a recommendation). counts_in_headline: whether the question's "
                         "answers are in the denominators of the report's headline rates. Call again with "
                         "question_id to see the repeated answers side by side.")}
    prompt = next((p for p in prompts if p["id"] == qid), None)
    if prompt is None and qid in _lost_question_ids(full):
        return {**head,
                "question": {"question_id": qid, "text": None, "family": None, "language": None,
                             "counts_in_headline": False, "status": "lost_in_incident"},
                "engines": [], "mention_rate": _rate(0, 0), "recommendation_rate": _rate(0, 0),
                "roles": {r: 0 for r in ROLE_KEYS},
                "variation": {"answers": 0, "different_name_lists": 0, "different_first_names": 0},
                "reading": _lost_note(qid, full), "note": "No answers to show for a lost question."}
    if prompt is None:
        raise core.ToolError("unknown question_id; call without question_id for the list", "unknown_question")
    facts = store.read_json(mid, "facts") or {}
    offer_id = next((o.get("offer_id") for o in facts.get("offers") or [] if isinstance(o, dict)), "offer")
    roles = {aid: (cells or {}).get(offer_id) or {} for aid, cells in (facts.get("per_answer") or {}).items()}
    ent_names = {e.get("id"): e.get("name") for e in full.get("entities") or [] if isinstance(e, dict)}
    got, lost = _question_answers(full, qid)
    max_names = int(args.get("max_names") or 15)
    engines, views = [], []
    for eng in sorted(set(got) | set(lost)):
        vs = [_answer_view(a, roles, ent_names, offer_name, max_names) for a in got.get(eng, [])]
        views += vs
        engines.append({"engine": eng, "engine_label": ENGINE_DISPLAY.get(eng, eng), "answers": vs,
                        "answers_received": len(vs), "attempts_without_answer": lost.get(eng, 0),
                        "named_in": sum(1 for v in vs if v["names_measured_offer"])})
    n = len(views)
    k = sum(1 for v in views if v["names_measured_offer"])
    by_role = {r: sum(1 for v in views if v["role"] == r) for r in ROLE_KEYS}
    n_lab = n - by_role["not_labelled"]
    mention, recommend = _rate(k, n), _rate(by_role["recommended"], n_lab)
    recommend["note"] = ("denominator = received answers minus the answers that name the offer but have no valid "
                         "role label")
    lists = len({tuple(v["offers_named"]) for v in views})
    firsts = len({(v["offers_named"] or [None])[0] for v in views})
    ci = (f" (95% interval {round(mention['ci95'][0] * 100)}-{round(mention['ci95'][1] * 100)}%)"
          if mention["ci95"] else "")
    reading = (f"One question, {n} answers from {len(got)} engine(s): {offer_name} is named in {k} of {n}{ci} and "
               f"recommended in {by_role['recommended']} of {n_lab}. The answers give {lists} different name "
               f"list(s) and {firsts} different first name(s). One screenshot shows one of these answers and "
               f"proves nothing about the rate.")
    return {**head,
            "question": {"question_id": qid, "text": prompt.get("text"), "family": prompt.get("family"),
                         "language": prompt.get("language"),
                         "counts_in_headline": _in_headline(prompt, got, headline)},
            "engines": engines, "mention_rate": mention, "recommendation_rate": recommend, "roles": by_role,
            "variation": {"answers": n, "different_name_lists": lists, "different_first_names": firsts},
            "reading": reading,
            "note": ("A mention is not a recommendation: mention_rate counts answers that name the offer, "
                     "recommendation_rate counts answers whose label says the offer is recommended. With this "
                     "few answers per question the interval is wide; the report's rates pool all questions.")}


def _safe(fn):
    def run(args: dict) -> dict:
        try:
            return scrub(fn(args))
        except core.ToolError as e:
            raise core.ToolError(scrub_text(str(e.message))[:400], e.code) from None
    return run


HTTP_HANDLERS = {"geo_measurements": _safe(tool_measurements), "geo_status": _safe(tool_status),
                 "geo_report": _safe(tool_report), "geo_recommend": _safe(tool_recommend),
                 "geo_slot_machine": _safe(tool_slot_machine)}


def handle_http(msg):
    """One JSON-RPC message of the HTTP mode -> response dict, or None for notifications."""
    if isinstance(msg, list):
        return core._error(None, -32600, "batches are not supported: send one message per POST")
    return core.handle(msg, tools=HTTP_TOOLS, handlers=HTTP_HANDLERS, instructions=HTTP_INSTRUCTIONS)


# ------------------------------------------------------------------------------ HTTP

def allowed_hosts(port: int, public_url: str | None = None) -> frozenset:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if public_url:
        u = urlsplit(public_url)
        if u.scheme != "https" or not u.hostname or u.username or u.password:
            raise ValueError("--public-url must look like https://<host> (https only, no credentials)")
        host = u.hostname.lower()
        try:
            pub_port = u.port
        except ValueError:
            raise ValueError("--public-url has a bad port") from None
        hosts.add(f"{host}:{pub_port}" if pub_port else host)
        if pub_port in (None, 443):
            hosts.update({host, f"{host}:443"})
    return frozenset(hosts)


def _origin_ok(origin: str, hosts: frozenset) -> bool:
    try:
        u = urlsplit(origin.strip())
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not u.netloc or u.path not in ("", "/") or u.query or u.fragment:
        return False
    return u.netloc.lower() in hosts


class McpHttpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "geo-lab-mcp"
    sys_version = ""
    timeout = REQUEST_TIMEOUT

    # --- plumbing
    def log_message(self, fmt, *args):  # one line per request on the operator's terminal: no headers, no token
        if getattr(self.server, "quiet", False):
            return
        path = urlsplit(self.path or "").path[:40]
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.command or '-'} {path} -> {args[1] if len(args) > 1 else '-'}\n")

    def _send(self, status: int, payload=None, headers=()):
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _refuse(self, status: int, reason: str, headers=()):
        self._send(status, {"error": reason}, headers)

    # --- guards shared by every method
    def _guard(self) -> bool:
        srv = self.server
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].strip().lower() not in srv.allowed_hosts:
            self._refuse(421, "host not served here")
            return False
        origin = self.headers.get("Origin")
        if origin is not None and not _origin_ok(origin, srv.allowed_hosts):
            self._refuse(403, "origin not allowed")
            return False
        auth = self.headers.get_all("Authorization") or []
        value = auth[0].strip() if len(auth) == 1 else ""
        scheme, _, given = value.partition(" ")
        if " " not in value and value:  # FIX1: the bare token (xAI's `authorization` field may omit "Bearer ")
            scheme, given = "bearer", value
        if scheme.lower() != "bearer" or not given.strip():
            self._refuse(401, "bearer token required", [("WWW-Authenticate", 'Bearer realm="geo-lab"')])
            return False
        if not hmac.compare_digest(given.strip().encode("utf-8", "replace"), srv.token_bytes):
            self._refuse(401, "invalid token",
                         [("WWW-Authenticate", 'Bearer realm="geo-lab", error="invalid_token"')])
            return False
        if urlsplit(self.path).path != ENDPOINT:
            self._refuse(404, "not found: the only endpoint is POST /mcp")
            return False
        return True

    def _not_allowed(self):
        if self._guard():
            self._refuse(405, "method not allowed: POST only (no SSE stream, no sessions)", [("Allow", "POST")])

    do_GET = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed

    def do_POST(self):
        if not self._guard():
            return
        ver = self.headers.get("MCP-Protocol-Version")
        if ver is not None and not header_version_ok(ver):
            return self._refuse(400, "unsupported MCP-Protocol-Version")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self._refuse(415, "Content-Type must be application/json")
        accept = self.headers.get("Accept")
        # Accept naming only text/event-stream is answered with JSON, not 406: the spec lets the server answer a
        # request with application/json, this server never streams, and a lenient client on stage must not fail
        # on a header that carries no security meaning (P1, review point 3). A type list without JSON, SSE or a
        # wildcard (e.g. text/html only) still gets 406.
        if accept and not any(t.split(";")[0].strip().lower() in ("application/json", "application/*", "*/*",
                                                                  "text/event-stream")
                              for t in accept.split(",")):
            return self._refuse(406, "this server answers application/json only")
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or not raw_len.strip().isdigit():
            return self._refuse(411, "Content-Length required (chunked bodies are not accepted)")
        length = int(raw_len)
        if length > self.server.max_body:
            return self._refuse(413, f"body larger than {self.server.max_body} bytes")
        raw = self.rfile.read(length) if length else b""
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send(400, core._error(None, -32700, "parse error"))
        if isinstance(msg, list):  # JSON-RPC batch: HTTP 400 with -32600 (P1, review point 1, as G1-O did)
            return self._send(400, handle_http(msg))
        resp = handle_http(msg)
        if resp is None:
            return self._send(202)
        self._send(200, resp)


def header_version_ok(ver: str) -> bool:
    """FIX1: the MCP-Protocol-Version header is accepted when it is a supported revision or a later dated one
    (2025-11-25 and whatever current clients send); `initialize` then answers with a revision this server speaks
    (server.SUPPORTED_PROTOCOLS[0]) and the client decides. Older or malformed values still get 400."""
    import re
    v = (ver or "").strip()
    if v in core.SUPPORTED_PROTOCOLS:
        return True
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v)) and v > max(core.SUPPORTED_PROTOCOLS)


class McpHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):  # a dropped connection is not worth a traceback
        if not getattr(self, "quiet", False):
            sys.stderr.write(f"{time.strftime('%H:%M:%S')} connection error ({sys.exc_info()[0].__name__})\n")


def make_server(port: int, token: str, public_url: str | None = None, host: str = BIND_HOST,
                max_body: int = MAX_BODY, quiet: bool = False) -> McpHttpServer:
    if host != BIND_HOST:
        raise ValueError(f"refusing to bind {host}: the HTTP mode binds {BIND_HOST} only (put a tunnel in front)")
    if not isinstance(token, str) or len(token) < MIN_TOKEN_LEN:
        raise ValueError(f"the bearer token must have at least {MIN_TOKEN_LEN} characters")
    srv = McpHttpServer((BIND_HOST, int(port)), McpHttpHandler)
    try:
        srv.allowed_hosts = allowed_hosts(srv.server_address[1], public_url)
    except ValueError:
        srv.server_close()
        raise
    srv.token_bytes = token.encode("utf-8")
    srv.max_body = int(max_body)
    srv.quiet = quiet
    return srv


def parse_bind(value: str) -> tuple:
    host, sep, port = str(value or "").rpartition(":")
    if not sep or not port.isdigit() or not 0 <= int(port) <= 65535:
        raise ValueError("--http wants 127.0.0.1:PORT")
    if host != BIND_HOST:
        raise ValueError(f"refusing to bind {host or '<empty>'}: the HTTP mode binds {BIND_HOST} only "
                         "(put a tunnel in front)")
    return host, int(port)


def run_http(bind: str, public_url: str | None = None, err=None) -> int:
    """Blocking entry of `server.py --http`. Returns a process exit code."""
    err = err or sys.stderr
    try:
        host, port = parse_bind(bind)
        token = os.environ.get(TOKEN_ENV) or ""
        generated = not token
        if generated:
            token = secrets.token_urlsafe(32)
        os.environ["GEOLAB_NO_LIVE"] = "1"  # live engine calls stay off in this mode whatever the environment says
        for k in LIVE_ENV_SWITCHES:
            os.environ.pop(k, None)
        srv = make_server(port, token, public_url, host=host)
    except (ValueError, OSError) as e:
        print(f"geo-lab MCP over HTTP: not started: {e}", file=err)
        return 2
    port = srv.server_address[1]
    print(f"geo-lab MCP over HTTP: http://{BIND_HOST}:{port}{ENDPOINT} (bind {BIND_HOST} only; read-only tools: "
          f"{', '.join(t['name'] for t in HTTP_TOOLS)}; live engine calls off)", file=err)
    print(f"  Host allow-list: {', '.join(sorted(srv.allowed_hosts))}", file=err)
    if public_url:
        print(f"  public MCP URL to register: {public_url.rstrip('/')}{ENDPOINT}", file=err)
    if generated:
        print(f"  bearer token (shown once, valid until this process stops): {token}", file=err)
    else:
        print(f"  bearer token: taken from {TOKEN_ENV} (not shown)", file=err)
    print("  stop: Ctrl+C", file=err)
    err.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("geo-lab MCP over HTTP: stopped", file=err)
    finally:
        srv.server_close()
    return 0
