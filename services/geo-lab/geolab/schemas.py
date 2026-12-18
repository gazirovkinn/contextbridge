"""Light validators for the JSON shapes of DESIGN.md section 5 and integration/CONTRACT.md.

validate(kind, obj) -> list[str]   empty list = valid.

Checks required keys and their types (and a few enums). Extra keys are allowed:
the schemas are contracts for what must be there, not a closed world.
"""
from __future__ import annotations

NUM = "num"        # int or float, not bool
STR = "str"
BOOL = "bool"
INT = "int"
LIST = "list"
DICT = "dict"
NULL = "null"
ANY = "any"


def _type_ok(value, spec) -> bool:
    if isinstance(spec, (tuple, list)):
        return any(_type_ok(value, s) for s in spec)
    if spec == ANY:
        return True
    if spec == NULL:
        return value is None
    if spec == NUM:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if spec == INT:
        return isinstance(value, int) and not isinstance(value, bool)
    if spec == STR:
        return isinstance(value, str)
    if spec == BOOL:
        return isinstance(value, bool)
    if spec == LIST:
        return isinstance(value, list)
    if spec == DICT:
        return isinstance(value, dict)
    raise ValueError(f"unknown type spec {spec!r}")


def _check(obj, fields: dict, path: str, problems: list, enums: dict | None = None):
    if not isinstance(obj, dict):
        problems.append(f"{path}: expected object, got {type(obj).__name__}")
        return False
    for key, spec in fields.items():
        if key not in obj:
            problems.append(f"{path}.{key}: missing")
            continue
        if not _type_ok(obj[key], spec):
            problems.append(f"{path}.{key}: bad type {type(obj[key]).__name__}, expected {spec}")
    for key, allowed in (enums or {}).items():
        if key in obj and obj[key] is not None and obj[key] not in allowed:
            problems.append(f"{path}.{key}: {obj[key]!r} not in {sorted(allowed)}")
    return True


def _each(items, fn, path, problems):
    if not isinstance(items, list):
        problems.append(f"{path}: expected list")
        return
    for i, it in enumerate(items):
        fn(it, f"{path}[{i}]", problems)


# --------------------------------------------------------------------------- shapes

def _offer(o, p, pr):
    if _check(o, {"url": STR, "domain": STR, "name": STR, "aliases": LIST, "category": STR,
                  "market": DICT, "languages": LIST, "claims": LIST, "pages": LIST,
                  "recognised_by": STR}, p, pr, {"recognised_by": {"llm", "rules", "fixture", "mock"}}):
        for i, c in enumerate(o.get("claims") if isinstance(o.get("claims"), list) else []):
            _check(c, {"id": STR, "kind": STR, "text": STR}, f"{p}.claims[{i}]", pr)


def _jobs(o, p, pr):
    if _check(o, {"jobs": LIST, "intents": LIST}, p, pr):
        for i, j in enumerate(o.get("jobs") if isinstance(o.get("jobs"), list) else []):
            _check(j, {"id": STR, "statement": STR}, f"{p}.jobs[{i}]", pr,
                   {"level": {"big", "core", "small", "micro"}})
        for i, it in enumerate(o.get("intents") if isinstance(o.get("intents"), list) else []):
            _check(it, {"id": STR, "name": STR, "job_ids": LIST, "weight": NUM}, f"{p}.intents[{i}]", pr)


def _prompts(o, p, pr):
    if _check(o, {"prompts": LIST}, p, pr):
        for i, q in enumerate(o.get("prompts") if isinstance(o.get("prompts"), list) else []):
            _check(q, {"id": STR, "intent_id": (STR, NULL), "family": STR, "language": STR, "text": STR},
                   f"{p}.prompts[{i}]", pr, {"family": {"non_branded", "comparison", "brand_probe"}})


def _plan(o, p, pr):
    if _check(o, {"engines": LIST, "budget_calls": INT, "pilot_reps": INT, "max_reps": INT,
                  "target_halfwidth": NUM, "cells": LIST, "calls_made": INT,
                  "stop_reason": (STR, NULL), "history": LIST}, p, pr):
        for i, c in enumerate(o.get("cells") if isinstance(o.get("cells"), list) else []):
            _check(c, {"prompt_id": STR, "engine": STR, "reps_done": INT}, f"{p}.cells[{i}]", pr)


def _answer(o, p, pr):
    _check(o, {"answer_id": STR, "measurement_id": STR, "engine": STR, "model": (STR, NULL),
               "prompt_id": STR, "rep": INT, "ts": STR, "seconds": NUM, "ok": BOOL,
               "error": (STR, NULL), "prompt_text": STR, "raw_text": STR, "citations": LIST,
               "usage": DICT, "engine_meta": DICT}, p, pr)


def _engine_result(o, p, pr):
    """What Engine.ask returns: the answer schema without ids."""
    _check(o, {"engine": STR, "model": (STR, NULL), "ts": STR, "seconds": NUM, "ok": BOOL,
               "error": (STR, NULL), "prompt_text": STR, "raw_text": STR, "citations": LIST,
               "usage": DICT, "engine_meta": DICT}, p, pr)
    for i, c in enumerate((o or {}).get("citations") or []):
        _check(c, {"url": STR}, f"{p}.citations[{i}]", pr)


def _parsed(o, p, pr):
    _check(o, {"answer_id": STR, "brands": LIST, "n_brands": INT, "offer_mentioned": BOOL,
               "offer_position": (INT, NULL), "offer_in_top3": BOOL, "cited_urls": LIST,
               "cited_domains": LIST, "offer_cited": BOOL}, p, pr,
           {"list_style": {"numbered", "bulleted", "headings", "table", "prose"}})


def _entities(o, p, pr):
    if _check(o, {"entities": LIST}, p, pr):
        for i, e in enumerate(o.get("entities") if isinstance(o.get("entities"), list) else []):
            _check(e, {"id": STR, "name": STR, "type": STR}, f"{p}.entities[{i}]", pr,
                   {"type": {"offer", "direct", "indirect", "source", "other"}})


def _metric(o, p, pr):
    if o is None:
        return
    _check(o, {"value": (NUM, NULL), "n": INT, "ci95": (LIST, NULL), "num_ids": LIST, "den_ids": LIST}, p, pr)


_METRIC_KEYS = ("mention_rate", "top3_rate", "avg_position", "share_of_voice", "sentiment", "citation_rate")


def _metrics(o, p, pr):
    if _check(o, {"overall": DICT}, p, pr):
        for k in _METRIC_KEYS:
            if isinstance(o.get("overall"), dict) and k in o["overall"]:
                _metric(o["overall"][k], f"{p}.overall.{k}", pr)


def _readiness(o, p, pr):
    if _check(o, {"url": STR, "score": (NUM, NULL), "checks": LIST}, p, pr):
        for i, c in enumerate(o.get("checks") if isinstance(o.get("checks"), list) else []):
            _check(c, {"id": STR, "status": STR}, f"{p}.checks[{i}]", pr,
                   {"status": {"pass", "warn", "fail", "info"}})


def _gap(o, p, pr):
    _check(o, {"id": STR, "kind": STR, "criterion": STR, "finding": STR, "evidence_urls": LIST,
               "answer_ids": LIST, "severity": STR}, p, pr, {"severity": {"high", "medium", "low"}})


def _contract_rec(o, p, pr):
    if _check(o, {"id": STR, "action": STR, "why": STR, "evidence": LIST, "effort": STR,
                  "expected_effect": STR, "remeasure_after_days": (INT, NUM)}, p, pr,
              {"effort": {"low", "medium", "high"}}):
        for i, e in enumerate(o.get("evidence") if isinstance(o.get("evidence"), list) else []):
            _check(e, {"source": STR, "url": STR, "result": STR}, f"{p}.evidence[{i}]", pr)


def _rec(o, p, pr):
    _contract_rec(o, p, pr)
    if isinstance(o, dict):
        _check(o, {"evidence_ids": LIST, "gap_ids": LIST, "kind": STR}, p, pr,
               {"kind": {"do", "dont", "test"}})


def _evidence_item(o, p, pr):
    _check(o, {"id": STR, "tactic": STR, "verdict": STR}, p, pr,
           {"verdict": {"works", "does_not_work", "mixed", "pending", "unknown"}})


def _experiment(o, p, pr):
    _check(o, {"id": STR, "metric": STR, "baseline_measurement_id": STR, "status": STR}, p, pr,
           {"status": {"planned", "running", "measured", "closed"}})


def _registry(o, p, pr):
    if _check(o, {"experiments": LIST}, p, pr):
        _each(o.get("experiments") if isinstance(o.get("experiments"), list) else [], _experiment, f"{p}.experiments", pr)


def _contract_report(o, p, pr):
    if not _check(o, {"job_id": STR, "offer": DICT, "measured_at": STR, "engines": LIST,
                      "sample": DICT, "scores": DICT, "competitors": LIST, "top_gaps": LIST,
                      "caveats": LIST}, p, pr):
        return
    if isinstance(o.get("offer"), dict):
        _check(o["offer"], {"url": STR, "name": STR, "market": STR, "language": STR}, f"{p}.offer", pr)
    if isinstance(o.get("sample"), dict):
        _check(o["sample"], {"intents": INT, "prompts": INT, "runs": INT}, f"{p}.sample", pr)
    s = o.get("scores")
    if isinstance(s, dict):
        _check(s, {"mention_rate": (NUM, NULL), "top3_rate": (NUM, NULL), "avg_position": (NUM, NULL),
                   "share_of_voice": (NUM, NULL), "sentiment": (NUM, NULL), "ci95": DICT}, f"{p}.scores", pr)
        if isinstance(s.get("ci95"), dict):
            for k in ("mention_rate", "top3_rate"):
                v = s["ci95"].get(k, "missing")
                if v == "missing":
                    pr.append(f"{p}.scores.ci95.{k}: missing")
                elif v is not None and not (isinstance(v, list) and len(v) == 2
                                            and all(_type_ok(x, (NUM, NULL)) for x in v)):
                    pr.append(f"{p}.scores.ci95.{k}: expected [lo, hi] or null")
    for i, c in enumerate(o.get("competitors") if isinstance(o.get("competitors"), list) else []):
        _check(c, {"name": STR, "mention_rate": (NUM, NULL), "top3_rate": (NUM, NULL)}, f"{p}.competitors[{i}]", pr)
    for i, g in enumerate(o.get("top_gaps") if isinstance(o.get("top_gaps"), list) else []):
        _check(g, {"criterion": STR, "finding": STR, "evidence_urls": LIST}, f"{p}.top_gaps[{i}]", pr)
    for i, c in enumerate(o.get("caveats") if isinstance(o.get("caveats"), list) else []):
        if not isinstance(c, str):
            pr.append(f"{p}.caveats[{i}]: expected string")


def _report(o, p, pr):
    _contract_report(o, p, pr)
    if isinstance(o, dict):
        _check(o, {"schema_version": STR, "full": DICT}, p, pr)
        full = o.get("full")
        if isinstance(full, dict):
            _check(full, {"measurement_id": STR, "offer": DICT, "prompts": LIST, "plan": DICT,
                          "metrics": DICT, "gaps": LIST, "recommendations": LIST, "answers": LIST,
                          "cost": DICT}, f"{p}.full", pr)
            for i, r in enumerate(full.get("recommendations") or []):
                _contract_rec(r, f"{p}.full.recommendations[{i}]", pr)


def _job_state(o, p, pr):
    _check(o, {"job_id": STR, "status": STR, "progress": NUM, "stage": STR}, p, pr,
           {"status": {"queued", "running", "done", "failed"}})


_KINDS = {
    "offer": _offer,
    "jobs": _jobs,
    "prompts": _prompts,
    "plan": _plan,
    "answer": _answer,
    "engine_result": _engine_result,
    "parsed": _parsed,
    "entities": _entities,
    "metric": _metric,
    "metrics": _metrics,
    "readiness": _readiness,
    "gap": _gap,
    "gaps": lambda o, p, pr: _each(o, _gap, p, pr),
    "recommendation": _rec,
    "recommendations": lambda o, p, pr: _each(o, _rec, p, pr),
    "contract_recommendation": _contract_rec,
    "evidence_item": _evidence_item,
    "evidence_base": lambda o, p, pr: _each(o, _evidence_item, p, pr),
    "experiment": _experiment,
    "registry": _registry,
    "contract_report": _contract_report,
    "report": _report,
    "job_state": _job_state,
}

KINDS = tuple(sorted(_KINDS))


def validate(kind: str, obj) -> list:
    """Return a list of problems ("path: what"); empty list means valid."""
    if kind not in _KINDS:
        raise KeyError(f"unknown schema kind {kind!r}; known: {', '.join(KINDS)}")
    problems: list = []
    _KINDS[kind](obj, kind, problems)
    return problems


def assert_valid(kind: str, obj):
    problems = validate(kind, obj)
    if problems:
        raise ValueError(f"{kind} invalid: " + "; ".join(problems[:10]))
    return obj
