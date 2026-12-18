"""Pipeline: URL -> recognise -> jobs -> prompts -> plan -> engines -> parse -> entities -> judge -> metrics
-> gaps -> readiness -> recommend -> report.json (+ report.html). DESIGN.md sections 1 and 8.

B2 / B3 / dashboard modules are imported lazily, stage by stage, so this module imports without them.
audit(url, engines, budget_calls, ...) -> measurement_id
analyse(mid, ...) -> report dict (no engine calls; llm only if passed)
"""
from __future__ import annotations

import copy
import importlib
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from . import report as report_mod
from .store import Store, normalise_domain, slugify


class MissingModule(ImportError):
    pass


def need(module: str, owner: str):
    try:
        return importlib.import_module(f"geolab.{module}")
    except ImportError as e:
        if getattr(e, "name", None) in (f"geolab.{module}", module):
            raise MissingModule(f"geolab.{module} (owner {owner}) is not available yet") from e
        raise


def _noop(stage, frac):
    pass


# ------------------------------------------------------------------------------ mock world helpers

def mock_offer_and_prompts(world=None):
    from .engines.mock import MockWorld
    world = world or MockWorld.load()
    offer = dict(world.offer)
    prompts = {"prompts": [{k: p.get(k) for k in ("id", "intent_id", "family", "language", "text", "competitor")}
                           | {"constraints": []} for p in world.prompts],
               "generated_by": "rules", "frozen": True, "source": "mock_world"}
    intents_seen = sorted({p["intent_id"] for p in world.prompts if p.get("intent_id")})
    names = {"i1": "coworking day pass", "i2": "cheap laptop workplace", "i3": "freelancer community"}
    jobs = {"jobs": [{"id": "j1", "level": "core",
                      "statement": "When I need to work away from home for a day, I want a quiet desk with Wi-Fi, so I can get focused work done.",
                      "situation": "single work day in Vienna", "constraints": ["budget<=30 EUR/day"],
                      "journey_stage": "consideration", "expected_alternatives": ["direct", "indirect"]}],
            "intents": [{"id": i, "name": names.get(i, i), "description": names.get(i, i), "job_ids": ["j1"],
                         "journey_stage": "consideration", "weight": round(1 / len(intents_seen), 4),
                         "weight_source": "equal"} for i in intents_seen],
            "derived_by": "rules", "keyword_source": "fixture"}
    return offer, jobs, prompts, world


def mock_fetch_factory(world=None, extra_pages=None):
    """fetch(url) for mock runs: serves a tiny HTML page for the world's offer (and extra_pages {url: html}),
    404 elsewhere."""
    from .engines.mock import MockWorld
    world = world or MockWorld.load()
    extra = dict(extra_pages or {})
    o = world.offer
    page = ("<html><head><title>{n}</title><meta name='description' content='{p}'></head><body><h1>{n}</h1><p>{p}</p>"
            "<ul>{c}</ul></body></html>").format(n=o["name"], p=o.get("positioning", ""),
                                                  c="".join(f"<li>{c['text']}</li>" for c in o.get("claims", [])))
    dom = normalise_domain(o["domain"])

    def fetch(url, timeout=15):
        if url in extra:
            return {"status": 200, "final_url": url, "headers": {"content-type": "text/html"}, "text": extra[url]}
        host = normalise_domain(url)
        path = urlparse(url if "://" in url else "http://" + url).path
        if host == dom and path in ("", "/", "/index.html"):
            return {"status": 200, "final_url": url, "headers": {"content-type": "text/html"}, "text": page}
        if host == dom and path == "/robots.txt":
            return {"status": 200, "final_url": url, "headers": {"content-type": "text/plain"},
                    "text": "User-agent: *\nAllow: /\nSitemap: https://hivedesk.example/sitemap.xml\n"}
        return {"status": 404, "final_url": url, "headers": {}, "text": ""}
    return fetch


# ------------------------------------------------------------------------------ drafts

DRAFT_FILES = ("offer", "jobs", "prompts")


class DraftNotReady(RuntimeError):
    pass


def load_draft(draft_dir, require_ready: bool = True) -> dict:
    """Reviewed offer/jobs/prompts (+ readiness when present) from a draft folder."""
    d = Path(draft_dir)
    if require_ready and not (d / "READY").exists():
        raise DraftNotReady(f"{d} has no READY file: the draft is not reviewed yet")
    out = {}
    for name in DRAFT_FILES:
        f = d / f"{name}.json"
        if not f.exists():
            raise FileNotFoundError(f"draft file missing: {f}")
        out[name] = json.loads(f.read_text(encoding="utf-8"))
    rd = d / "readiness.json"
    out["readiness"] = json.loads(rd.read_text(encoding="utf-8")) if rd.exists() else None
    out["pages_dir"] = d / "pages" if (d / "pages").is_dir() else None
    return out


def helper_llm(max_calls=None):
    """Callable for entities/judge/gaps: llm.call_json, capped when max_calls is given."""
    from . import llm as llm_mod
    return llm_mod.Limited(max_calls) if max_calls is not None else llm_mod.call_json


# ------------------------------------------------------------------------------ comparison retargeting

def _replace_competitor(prompts: dict, name: str) -> dict:
    """Fallback when prompts.retarget_comparison is missing: same behaviour, no model."""
    data = copy.deepcopy(prompts)
    for p in data["prompts"]:
        if p.get("family") != "comparison" or not p.get("competitor") or p["competitor"] == name:
            continue
        new = re.sub(re.escape(p["competitor"]), name, p["text"], flags=re.I)
        if name not in new:
            p["retarget_skipped"] = "old competitor name not found in text"
            continue
        p.setdefault("competitor_original", p["competitor"])
        p["text"], p["competitor"], p["retargeted"] = new, name, True
    return data


def top_direct_competitor(answers, offer):
    """Most mentioned direct competitor in the given answers, from rules-only entities. -> (entity|None, n_answers)."""
    parser = need("parser", "B2")
    entities_mod = need("entities", "B2")
    parsed = [parser.parse_answer(a, offer) for a in answers]
    ents = entities_mod.build_entities(parsed, offer, llm=None)
    cands = [e for e in ents["entities"] if e.get("type") == "direct"]
    cands.sort(key=lambda e: (-int(e.get("n_answers") or 0), e.get("name", "")))
    if not cands:
        return None, 0
    return cands[0], int(cands[0].get("n_answers") or 0)


COMPARATOR_RULE_MODEL = ("most mentioned pilot entity of the offer's own kind (model-typed in one helper call), "
                         "not a declared look-alike, not a source")
COMPARATOR_RULE_FALLBACK = ("fallback: most mentioned pilot entity that is not a declared look-alike and not a source "
                            "(no model typing available)")
COMPARATOR_RULE_OLD = "rules-only entities on the non_branded pilot"


def _typing_prompt(offer, cands) -> str:
    from . import safety  # P2: offer fields (from its page) and names (from engine answers) as JSON data blocks
    off = {"name": offer.get("name"), "category": offer.get("category") or "", "market": offer.get("market_label") or "",
           "description": offer.get("positioning") or ""}
    return ("You classify organisations named in AI answers about an offer. The offer is in field offer, the names "
            "in field names.\n" + safety.DATA_RULE + "\n\n"
            "For each name in field names say whether it is the same kind of thing as the offer (a buyer could choose it "
            "instead of the offer for the same job, and it is the same kind of organisation; for a student club: "
            "another club, society or community, not a university, company, programme or website), and its role: "
            "'competitor' (same kind), 'indirect' (other kind but an alternative), 'source' (a website, directory, "
            "platform or publication used as a source), 'other'.\n\n" + safety.data_block("offer", off) + "\n\n"
            + safety.data_block("names", [c["name"] for c in cands]) +
            '\n\nReturn JSON only: {"entities": [{"name": "...", "same_kind": true|false, "kind": "short type", '
            '"role": "competitor|indirect|source|other"}]}')


def pick_comparator(parsed, offer, llm=None, max_candidates: int = 25):
    """Comparator for comparison prompts from the pilot: (entity|None, info).
    Rule: the most mentioned entity that is not a declared look-alike, not a source and of the offer's own kind;
    the kind comes from ONE model-backed typing call on the pilot entities. Without a model (or when the call
    fails) the most mentioned entity that is not a look-alike and not a source is taken; info["rule"] says which."""
    entities_mod = need("entities", "B2")
    parser = need("parser", "B2")
    ents = entities_mod.build_entities(parsed, offer, llm=None)
    try:
        la = {x.lower() for x in parser.lookalike_names(offer)}
    except Exception:
        la = set()
    la |= {str(x).lower() for x in offer.get("lookalikes") or []}

    def excluded(e):
        names = [e.get("name", "")] + list(e.get("aliases") or [])
        return (e.get("type") in ("lookalike", "source", "offer") or e.get("lookalike_of_offer")
                or any(n.lower() in la for n in names if n))
    cands = [e for e in ents.get("entities", []) if not excluded(e) and int(e.get("n_answers") or 0) > 0]
    cands.sort(key=lambda e: (-int(e.get("n_answers") or 0), e.get("name", "")))
    cands = cands[:max_candidates]
    info = {"candidates": [{"name": e["name"], "n_answers": int(e.get("n_answers") or 0)} for e in cands],
            "excluded_lookalikes": sorted(la)}
    if not cands:
        return None, {**info, "rule": "no candidate"}
    if llm is not None:
        try:
            out = llm("comparator_typing", _typing_prompt(offer, cands))
            rows = {str(r.get("name", "")).strip().lower(): r for r in (out or {}).get("entities", [])
                    if isinstance(r, dict)}
            if not rows:
                raise ValueError("typing call returned no entities")
            typed = []
            for e in cands:
                r = rows.get(e["name"].strip().lower()) or {}
                typed.append({"name": e["name"], "n_answers": int(e.get("n_answers") or 0),
                              "same_kind": bool(r.get("same_kind")), "kind": r.get("kind"), "role": r.get("role")})
            info["candidates"] = typed
            pick = next((t for t, e in zip(typed, cands) if t["same_kind"] and t["role"] not in ("source", "other")),
                        None)
            if pick:
                ent = next(e for e in cands if e["name"] == pick["name"])
                return ent, {**info, "rule": COMPARATOR_RULE_MODEL, "kind": pick.get("kind")}
            info["note"] = "the typing call found no entity of the offer's own kind; fallback rule used"
        except Exception as e:  # helper budget, live disabled, bad JSON
            info["typing_error"] = f"{type(e).__name__}: {e}"[:200]
    return cands[0], {**info, "rule": COMPARATOR_RULE_FALLBACK}


def pilot_and_retarget(store, mid, offer, prompts, plan, engines, outcome_fn=None, log=None, llm=None) -> dict:
    """Run the non_branded pilot, pick the most mentioned direct competitor, retarget comparison prompts.
    Returns the (possibly) retargeted prompts dict; plan["retarget"] records the choice."""
    from .runner import run_measurement
    comps = [p for p in prompts["prompts"] if p.get("family") == "comparison"]
    if not comps:
        return prompts
    nb_ids = {p["id"] for p in prompts["prompts"] if p.get("family", "non_branded") == "non_branded"}
    pplan = copy.deepcopy(plan)
    pplan["cells"] = [c for c in pplan["cells"] if c["prompt_id"] in nb_ids]
    pplan["history"], pplan["stop_reason"] = [], None

    def stop_after_pilot(pl, outcomes):
        pl["stop_reason"] = "pilot_done"
        return []
    run_measurement(store, mid, [p for p in prompts["prompts"] if p["id"] in nb_ids], pplan, offer,
                    engines=engines, allocator=stop_after_pilot, outcome_fn=outcome_fn, log=log)
    for k in ("history", "failures", "engines_stopped"):
        if pplan.get(k):
            plan[k] = pplan[k]
    pilot_answers = [a for a in store.iter_answers(mid) if a.get("ok") and a.get("prompt_id") in nb_ids]
    parser = need("parser", "B2")
    from . import llm as llm_mod
    llm_mod.set_log_context(measurement_id=mid)
    try:
        ent, why = pick_comparator([parser.parse_answer(a, offer) for a in pilot_answers], offer, llm=llm)
    finally:
        llm_mod.set_log_context()
    n = int((ent or {}).get("n_answers") or 0)
    info = {"from": sorted({p.get("competitor") for p in comps if p.get("competitor")}),
            "to": ent["name"] if ent else None, "entity_aliases": (ent or {}).get("aliases", [])[:5],
            "answers_mentioning": n, "pilot_answers": len(pilot_answers),
            "prompt_ids": [p["id"] for p in comps], "method": why.get("rule"), "rule_version": 2,
            "comparator_kind": why.get("kind"), "candidates": why.get("candidates", [])[:10],
            "typing_error": why.get("typing_error"), "applied": False}
    if ent and n > 0:
        try:
            pm = need("prompts", "B3")
            fn = getattr(pm, "retarget_comparison", None)
        except MissingModule:
            fn = None
        new = fn(prompts, ent["name"], offer) if fn else _replace_competitor(prompts, ent["name"])
        info["helper"] = "prompts.retarget_comparison" if fn else "pipeline._replace_competitor"
        info["skipped"] = {p["id"]: p["retarget_skipped"] for p in new["prompts"] if p.get("retarget_skipped")}
        info["applied"] = any(p.get("retargeted") for p in new["prompts"])
        prompts = new
        store.write_json(mid, "prompts", prompts)
    else:
        info["note"] = "no comparator found in the pilot answers; comparison prompts kept"
    plan["retarget"] = info
    store.write_json(mid, "plan", plan)
    return prompts


# ------------------------------------------------------------------------------ audit

def audit(url, engines, budget_calls, mock: bool = False, store: Store | None = None, llm=None, fetch=None,
          n_non_branded: int = 8, n_comparison: int = 2, n_probe: int = 2, pilot_reps: int = 2,
          max_reps: int = 6, target_halfwidth: float = 0.10, progress=None, analyse_after: bool = True,
          allocator=None, outcome_fn=None, engine_objects=None, from_draft=None, require_ready: bool = True,
          helper_calls=None, retarget: bool = True, log=None) -> str:
    """Run a full measurement and return its measurement_id.

    from_draft: folder with reviewed offer.json, jobs.json, prompts.json (+ readiness.json); needs a READY file.
    helper_calls: cap on helper model calls (entities, judge, gaps) for this measurement; None = no cap."""
    store = store or Store()
    progress = progress or _noop
    sampling = need("sampling", "B2")
    if isinstance(engines, str):
        engines = [e for e in engines.split(",") if e]
    readiness = None
    if mock:
        engines = [e for e in (engines or []) if str(e).startswith("mock")] or ["mock"]
        offer, jobs, prompts, world = mock_offer_and_prompts()
        fetch = fetch or mock_fetch_factory(world)
        llm = None
        progress("recognise", 0.05)
    elif from_draft:
        d = load_draft(from_draft, require_ready=require_ready)
        offer, jobs, prompts, readiness = d["offer"], d["jobs"], d["prompts"], d["readiness"]
        if llm is None:
            llm = helper_llm(helper_calls)
        progress("draft loaded", 0.05)
    else:
        if llm is None:
            llm = helper_llm(helper_calls)
        progress("recognise", 0.02)
        offer = need("recognise", "B3").recognise_offer(url, llm=llm, fetch=fetch)
        progress("jobs", 0.06)
        jobs = need("jtbd", "B3").derive_jobs(offer, llm=llm)
        progress("prompts", 0.10)
        prompts = need("prompts", "B3").generate_prompts(offer, jobs, llm=llm, n_non_branded=n_non_branded,
                                                         n_comparison=n_comparison, n_probe=n_probe)
    mid = store.new_measurement(offer.get("domain") or slugify(offer.get("name") or url or "offer"))
    store.write_json(mid, "offer", offer)
    store.write_json(mid, "jobs", jobs)
    store.write_json(mid, "prompts", prompts)
    if from_draft:
        store.write_json(mid, "draft_source", {"draft_dir": str(from_draft)})
        if d.get("pages_dir"):
            import shutil
            shutil.copytree(d["pages_dir"], store.mdir(mid) / "pages", dirs_exist_ok=True)
    if readiness is None:
        try:
            progress("readiness", 0.12)
            readiness = need("readiness", "B3").check_site(offer.get("final_url") or offer.get("url") or url, fetch=fetch)
        except MissingModule as e:
            print(f"[pipeline] readiness skipped: {e}", file=sys.stderr)
    if readiness is not None:
        store.write_json(mid, "readiness", readiness)
    plan = sampling.make_plan(prompts["prompts"], engines, budget_calls, pilot_reps=pilot_reps,
                              max_reps=max_reps, target_halfwidth=target_halfwidth)
    store.write_json(mid, "plan", plan)
    run_engines = engine_objects or engines
    if retarget:
        progress("pilot (non_branded)", 0.15)
        prompts = pilot_and_retarget(store, mid, offer, prompts, plan, run_engines, outcome_fn=outcome_fn, log=log,
                                     llm=llm)
    progress("engines", 0.40)
    from .runner import run_measurement
    run_measurement(store, mid, prompts, plan, offer, engines=run_engines,
                    allocator=allocator, outcome_fn=outcome_fn, log=log)
    if analyse_after:
        progress("analyse", 0.85)
        analyse(mid, store=store, llm=llm, fetch=(False if mock else fetch))
    progress("done", 1.0)
    return mid


# ------------------------------------------------------------------------------ verifiable measurement (Fedor)

def run_draft(draft, store: Store | None = None, engine_objects=None, log=None) -> tuple:
    """`geolab run <draft>`: refuse unless both gates hold (gates.check_gates), then create or resume the
    measurement of this plan version and run its queue. Returns (measurement_id, queue doc)."""
    import shutil
    from . import gates
    from .runner import build_queue, run_queue
    store = store or Store()
    d = gates.resolve_draft(draft)
    problems = gates.check_gates(d)
    if problems:
        raise gates.GateRefused(problems)
    pv = gates.read(d, "plan_version.json")
    offer = gates.read(d, "offer.json", {}) or {}
    jobs = gates.read(d, "jobs.json", {"jobs": [], "intents": []}) or {"jobs": [], "intents": []}
    pdata = gates.read(d, "prompts.json", {}) or {}
    by_id = {p["id"]: p for p in pdata.get("prompts") or []}
    plist = []
    for pid in pv["prompt_ids"]:
        p = dict(by_id[pid])
        p.setdefault("question_type", gates.question_type(p))
        p.setdefault("branded", gates.is_branded(p))
        plist.append(p)
    pointer = gates.read(d, "measurements.json", {}) or {}
    mid = pointer.get(pv["content_hash"])
    if not (mid and store.exists(mid)):
        mid = store.new_measurement(offer.get("domain") or slugify(offer.get("name") or d.name))
        pointer[pv["content_hash"]] = mid
        gates.write(d, "measurements.json", pointer)
    store.write_json(mid, "offer", offer)
    store.write_json(mid, "jobs", jobs)
    store.write_json(mid, "prompts", {**{k: v for k, v in pdata.items() if k != "prompts"}, "prompts": plist,
                                      "plan_id": pv.get("plan_id"), "frozen": True})
    store.write_json(mid, "draft_source", {"draft_dir": str(d), "mode": "verifiable", "plan_id": pv.get("plan_id")})
    rd = gates.read(d, "readiness.json")
    if rd is not None:
        store.write_json(mid, "readiness", rd)
    if (d / "pages").is_dir():
        shutil.copytree(d / "pages", store.mdir(mid) / "pages", dirs_exist_ok=True)
    gates.copy_into_measurement(d, store.mdir(mid))
    st = pv["stability"]
    items = build_queue(pv["prompt_ids"], pv["engines"], pv["base_reps"], st["prompt_ids"], st["extra_reps"])
    stab = set(st["prompt_ids"])
    plan = store.read_json(mid, "plan") or {}
    plan.update({"role": "primary", "mode": "verifiable", "plan_id": pv.get("plan_id"), "plan_version": pv.get("version"),
                 "content_hash": pv["content_hash"], "preset": pv.get("preset"), "engines": pv["engines"],
                 "budget_calls": len(items), "pilot_reps": pv["base_reps"],
                 "max_reps": pv["base_reps"] + (st["extra_reps"] if stab else 0), "target_halfwidth": None,
                 "cells": [{"prompt_id": pid, "engine": e, "family": by_id[pid].get("family", "non_branded"),
                            "adaptive": False, "skipped": False, "set": "base+stability" if pid in stab else "base",
                            "reps_target": pv["base_reps"] + (st["extra_reps"] if pid in stab else 0), "reps_done": 0}
                           for pid in pv["prompt_ids"] for e in pv["engines"]],
                 "history": plan.get("history") or [], "stop_reason": None,
                 "why": "verifiable measurement (Fedor's schema): queue of the approved plan version"})
    store.write_json(mid, "plan", plan)
    q = run_queue(store, mid, plist, items, offer, engine_objects or pv["engines"], log=log,
                  meta={"plan_id": pv.get("plan_id"), "content_hash": pv["content_hash"]})
    done = {}
    for it in items:
        if it["status"] in ("answered", "links_not_extracted"):
            done[(it["prompt_id"], it["engine"])] = done.get((it["prompt_id"], it["engine"]), 0) + 1
    for c in plan["cells"]:
        c["reps_done"] = done.get((c["prompt_id"], c["engine"]), 0)
    plan["calls_made"] = sum(done.values())
    plan["stop_reason"], plan["stop_reason_text"] = q["stop_reason"], q.get("stop_reason_text")
    plan["engines_stopped"], plan["failures"] = q.get("engines_stopped") or {}, q.get("failures") or {}
    store.write_json(mid, "plan", plan)
    return mid, q


def confirmed_offers(store: Store, mid: str) -> list:
    """[{offer_id, name, aliases}] of the offer and the confirmed alternatives (for facts.py)."""
    offer = store.read_json(mid, "offer", {}) or {}
    out = [{"offer_id": "offer", "name": offer.get("name"), "aliases": list(offer.get("aliases") or [])}]
    for a in (store.read_json(mid, "alternatives", {}) or {}).get("alternatives") or []:
        if a.get("status") == "confirmed":
            out.append({"offer_id": a.get("offer_id"), "name": a.get("name"), "aliases": list(a.get("aliases") or [])})
    return out


def facts_step(store: Store, mid: str, llm=None, reuse: bool = True, max_calls=None, log=print) -> dict | None:
    """Stage 5 inside analyse: reuse facts.json when present; otherwise D1's extract_for_measurement with the
    given llm (None = rule fallback, no model call). Returns the facts document or None when facts.py is missing."""
    try:
        facts_mod = need("facts", "D1")
    except MissingModule as e:
        log(f"[pipeline] facts skipped: {e}")
        return store.read_json(mid, "facts")
    mdir = store.mdir(mid)
    if reuse and store.path(mid, "facts").exists():
        loader = getattr(facts_mod, "load", None)
        return loader(mdir) if loader else store.read_json(mid, "facts")
    # offers=None: facts.offers_for reads the offer and the confirmed alternatives from the folder itself
    out = facts_mod.extract_for_measurement(mdir, llm=llm, max_calls=max_calls)
    return out if isinstance(out, dict) else store.read_json(mid, "facts")


def _call_supported(fn, *args, **kw):
    """Call fn with only the keyword arguments its signature accepts (other builders' functions grow)."""
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args)
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kw)
    return fn(*args, **{k: v for k, v in kw.items() if k in params})


# ------------------------------------------------------------------------------ analyse

def metrics_inputs(store: Store, mid: str) -> dict:
    """Everything metrics.compare and experiments.Registry.propose read about one measurement.
    Only base answers with ok status (12.4: shares count base repetitions only)."""
    from .store import derive_status
    answers = [d for d in (derive_status(a) for a in store.iter_answers(mid)) if d["ok"] and d["set"] == "base"]
    parsed = list(store.iter_parsed(mid))
    prompts = (store.read_json(mid, "prompts", {}) or {}).get("prompts", [])
    fam = {p["id"]: p.get("family", "non_branded") for p in prompts}
    intent_of = {p["id"]: p.get("intent_id") for p in prompts}
    eng_of = {a["answer_id"]: (a["prompt_id"], a["engine"], a.get("rep", 0)) for a in answers}
    cells = {}
    for pa in sorted(parsed, key=lambda x: eng_of.get(x.get("answer_id"), ("", "", 0))):
        key = eng_of.get(pa.get("answer_id"))
        if key and fam.get(key[0]) == "non_branded":
            cells.setdefault(key[:2], []).append(1 if pa.get("offer_mentioned") else 0)
    return {"measurement_id": mid, "answers": answers, "parsed_list": parsed, "parsed": parsed, "prompts": prompts,
            "jobs": store.read_json(mid, "jobs", {}), "offer": store.read_json(mid, "offer", {}),
            "entities": store.read_json(mid, "entities", {}), "metrics": store.read_json(mid, "metrics", {}),
            "cells": [{"prompt_id": k[0], "engine": k[1], "outcomes": v} for k, v in sorted(cells.items())],
            "intent_of": intent_of}


def label_answers(answers, offer, prompts=None):
    """Backfill labels (engine, model, web search, locale, surface) and the wave number on answers in memory;
    the answer files on disk are not rewritten."""
    from .engines.base import answer_labels
    wave_of = {p["id"]: p.get("wave", 1) for p in (prompts or [])}
    for a in answers:
        a["labels"] = {**answer_labels(a, offer), **{k: v for k, v in (a.get("labels") or {}).items() if v}}
        a.setdefault("wave", wave_of.get(a.get("prompt_id"), 1))
    return answers


def propose_experiments(store: Store, mid: str, registry=None) -> list:
    """Fill the registry from this measurement (once per baseline) and write experiments.json."""
    exp_mod = need("experiments", "B3")
    reg = registry or exp_mod.Registry()
    existing = [e for e in reg.all() if e.get("baseline_measurement_id") == mid]
    if existing and all(e.get("status") == "planned" for e in existing):
        # nothing started yet: re-propose from the current analysis (baselines, new experiment kinds)
        ids = {e["id"] for e in existing}
        reg.data["experiments"] = [e for e in reg.all() if e["id"] not in ids]
        existing = []
    if not existing:
        existing = reg.propose(store.read_json(mid, "offer", {}), store.read_json(mid, "gaps", []) or [],
                               store.read_json(mid, "recommendations", []) or [], metrics_inputs(store, mid), mid)
        reg.save()
    store.write_json(mid, "experiments", existing)
    return existing


def _no_live() -> bool:
    from . import no_live
    return no_live()


def _is_mock(store, mid) -> bool:
    plan = store.read_json(mid, "plan", {}) or {}
    return any(str(e).startswith("mock") for e in plan.get("engines", []))


JUDGE_KEYS = ("offer_facts", "sentiment", "sentiment_label", "comparison", "judged_by", "judge_note")


def migrate_entities(ents: dict, entities_mod) -> dict:
    """Stored entities (an earlier analysis, reused under --reuse-model-work) moved to D2's fixed canon():
    entities the C1 workaround (pipeline.sanitize_entities, removed 13.12) had dropped come back; every key is
    recomputed from the name and aliases with entities.canon() plus the old multi-word keys; keys that
    entities.is_generic_key() rejects are removed; an entity whose own name is generic goes to "dropped"
    with D2's reason. The offer and declared look-alikes are kept as they are. Idempotent."""
    canon = entities_mod.canon
    generic = getattr(entities_mod, "is_generic_key", lambda k: False)
    keep, dropped, restored, rekeyed = [], [], [], []
    pool = list(ents.get("entities") or [])
    have = {canon(e.get("name")) for e in pool}
    for d in ents.get("dropped") or []:
        if "C1 sanitize" in str(d.get("reason") or "") and d.get("entity"):
            if canon(d["entity"].get("name")) not in have:
                pool.append(d["entity"])
                restored.append(d["entity"].get("name"))
        else:
            dropped.append(d)
    for e in pool:
        if e.get("type") in ("offer", "lookalike"):
            keep.append(e)
            continue
        own = canon(e.get("name"))
        if generic(own):
            dropped.append({"name": e.get("name"), "keys": [own], "reason": "generic word, not a name (D2 13.12)"})
            continue
        keys = {own} | {canon(a) for a in e.get("aliases") or [] if a} | set(e.get("keys") or [])
        keys = sorted(k for k in keys if k and not generic(k))
        aliases = [a for a in e.get("aliases") or [] if a and not generic(canon(a))]
        if keys != list(e.get("keys") or []) or aliases != list(e.get("aliases") or []):
            rekeyed.append(e.get("name"))
            e = dict(e, keys=keys, aliases=aliases)
        keep.append(e)
    keep, dropped = _entity_corrections(keep, dropped, canon)
    names = {e.get("name") for e in keep}
    restored = [n for n in restored if n in names]  # restored ones that D2's rule drops again are not counted
    out = {k: v for k, v in ents.items() if k != "sanitized_by_c1"}
    out.update(entities=keep, dropped=dropped)
    if restored or rekeyed or ents.get("sanitized_by_c1"):
        out["migrated_to_canon_d2"] = {"restored_from_c1_sanitize": sorted(restored), "rekeyed": len(rekeyed),
                                       "note": "keys recomputed with entities.canon() after D2's fix (13.12)"}
    return out


# FIX1 (EXPERT_GEO_R2 E): reviewed corrections of the stored entity lists. Names that are not organisations
# (a district word, a railway station, a tax) leave the list; aliases that belong to another thing (the
# Grok Build Hackathon of 18 Dec, a campus, a date) leave the entity that wrongly carried them.
NOT_ORGANISATIONS = {"bezirk": "district word, not an organisation", "hauptbahnhof": "railway station, not an organisation",
                     "vat": "tax (value added tax), not an organisation"}
WRONG_ALIASES = {"cursor hackathon vienna": {"grok build hackathon vienna", "grok build hackathon", "grok build",
                                             "18 dec", "wu campus"}}


def _entity_corrections(keep: list, dropped: list, canon) -> tuple:
    out = []
    for e in keep:
        nm = str(e.get("name") or "").strip().lower()
        if e.get("type") not in ("offer", "lookalike") and nm in NOT_ORGANISATIONS:
            dropped = list(dropped) + [{"name": e.get("name"), "reason": NOT_ORGANISATIONS[nm] + " (FIX1 14.12)"}]
            continue
        bad = WRONG_ALIASES.get(nm)
        if bad and any(str(a).strip().lower() in bad for a in e.get("aliases") or []):
            aliases = [a for a in e.get("aliases") or [] if str(a).strip().lower() not in bad]
            bad_keys = {canon(a) for a in bad}
            e = dict(e, aliases=aliases, keys=[k for k in e.get("keys") or [] if k not in bad_keys],
                     corrected="aliases of another event, campus or date removed (FIX1 14.12)")
        out.append(e)
    return out, dropped


def merge_prior_model_gaps(gaps: list, prior: list) -> list:
    """Keep model-derived criterion gaps of an earlier analysis when re-analysing without a model."""
    have = {str(g.get("criterion")).lower() for g in gaps}
    extra = [dict(g, reused_from_earlier_analysis=True) for g in prior or []
             if g.get("kind") == "criterion" and (g.get("derived_by") == "llm" or g.get("what_compared"))
             and str(g.get("criterion")).lower() not in have]
    out = list(gaps) + extra
    n = 0
    for g in out:
        n += 1
        g["id"] = f"g{n}"
    return out


def judge_with_reuse(judge, store, mid, answers, parsed, offer, prompts, llm, reuse: bool = True,
                     reuse_without_llm: bool = False):
    """Judge answers; with a model, answers already judged by the model in an earlier analysis of this
    measurement keep that judgement (no new helper call for them). Sentiment is dropped where the offer is no
    longer found by the current parser; comparison results only on comparison prompts."""
    prior = {}
    if (llm is not None and reuse) or reuse_without_llm:
        prior = {p["answer_id"]: p for p in store.iter_parsed(mid)
                 if p.get("answer_id") and p.get("judged_by") == "llm"}
    if not prior:
        return judge.judge_answers(answers, parsed, offer, prompts, llm=llm)
    fam = {p["id"]: p.get("family", "non_branded") for p in prompts}
    old = [p for p in parsed if p.get("answer_id") in prior]
    new = [p for p in parsed if p.get("answer_id") not in prior]
    out_old = judge.judge_answers(answers, old, offer, prompts, llm=None)
    for q in out_old:
        pr = prior[q["answer_id"]]
        for k in JUDGE_KEYS:
            if k in pr:
                q[k] = pr[k]
        if not q.get("offer_mentioned"):
            q["sentiment"], q["sentiment_label"] = None, None
        if fam.get(q.get("prompt_id")) != "comparison":
            q["comparison"] = None
        q["judge_note"] = ((q.get("judge_note") or "") + " [model judgement reused from an earlier analysis]").strip()
    out_new = judge.judge_answers(answers, new, offer, prompts, llm=llm)
    by = {q["answer_id"]: q for q in out_old + out_new}
    return [by.get(p.get("answer_id"), p) for p in parsed]


def analyse(mid, store: Store | None = None, llm=None, write_html: bool = True, fetch=None, job_id=None,
            extra_caveats=None, reuse_judged: bool = True, reuse_model_work: bool = False, do_facts: bool = True,
            facts_max_calls=None) -> dict:
    """parse .. report from raw answers on disk. No engine calls; llm (call_json-like) only when passed."""
    store = store or Store()
    parser = need("parser", "B2")
    entities_mod = need("entities", "B2")
    metrics_mod = need("metrics", "B2")
    from . import llm as llm_mod
    if llm is not None and not callable(llm):
        llm = getattr(llm, "call_json")
    if fetch is None and (_is_mock(store, mid) or _no_live()):
        fetch = False  # FIX1: under GEOLAB_NO_LIVE=1 a rebuild reads stored work only (no page fetches either)
    llm_mod.set_log_context(measurement_id=mid)
    try:
        offer = store.read_json(mid, "offer", {})
        jobs = store.read_json(mid, "jobs", {"jobs": [], "intents": []})
        prompts = store.read_json(mid, "prompts", {"prompts": []})
        plan = store.read_json(mid, "plan")
        if plan:
            from .runner import reader_plan
            plan, changed = reader_plan(plan)
            if changed:
                store.write_json(mid, "plan", plan)
        from .store import derive_status
        all_answers = [derive_status(a) for a in store.iter_answers(mid)]  # 12.4 reading, files untouched
        answers = [a for a in all_answers if a["ok"]]
        label_answers(answers, offer, prompts.get("prompts", []))

        parsed = [parser.parse_answer(a, offer) for a in answers]
        prior_ents = store.read_json(mid, "entities", None) if reuse_model_work else None
        prior_gaps = (store.read_json(mid, "gaps", []) or []) if reuse_model_work else []
        if prior_ents and prior_ents.get("entities"):
            ents = prior_ents
            ents["reused_from_earlier_analysis"] = True
        else:
            ents = entities_mod.build_entities(parsed, offer, llm=llm)
        if prior_ents and prior_ents.get("entities"):
            ents = migrate_entities(ents, entities_mod)
        parsed = entities_mod.apply(parsed, ents, offer)
        try:
            judge = need("judge", "B2")
            parsed = judge_with_reuse(judge, store, mid, answers, parsed, offer, prompts.get("prompts", []), llm,
                                      reuse=reuse_judged, reuse_without_llm=reuse_model_work)
        except MissingModule as e:
            print(f"[pipeline] judge skipped: {e}", file=sys.stderr)
        lab = {a["answer_id"]: a["labels"] for a in answers}
        for p in parsed:
            if p.get("answer_id") in lab:
                p["labels"] = lab[p["answer_id"]]
            store.save_parsed(mid, p)
        store.write_json(mid, "entities", ents)
        facts_doc = None
        if do_facts:
            facts_doc = facts_step(store, mid, llm=llm, reuse=True, max_calls=facts_max_calls,
                                   log=lambda m: print(m, file=sys.stderr))
        # all usable answers of both sets (with set/status/surface/collector from derive_status): metrics counts
        # shares on set == base and stability on the stability set (D2); failed answers it reads from the folder
        metrics = _call_supported(
            metrics_mod.compute_metrics, answers, parsed, prompts.get("prompts", []), jobs, offer, ents,
            facts=facts_doc, measurement_dir=store.mdir(mid), queue=store.read_json(mid, "queue"))
        store.write_json(mid, "metrics", metrics)
        readiness = store.read_json(mid, "readiness", None)

        gaps, recs = [], []
        try:
            gaps = need("gaps", "B3").find_gaps(offer, answers, parsed, ents, metrics, readiness,
                                                llm=llm, fetch=fetch, jobs=jobs, prompts=prompts.get("prompts", []))
            if reuse_model_work and llm is None:
                gaps = merge_prior_model_gaps(gaps, prior_gaps)
        except MissingModule as e:
            print(f"[pipeline] gaps skipped: {e}", file=sys.stderr)
        store.write_json(mid, "gaps", gaps)
        try:
            evidence = need("evidence", "B3").load_evidence()
            recs = need("recommend", "B3").recommend(gaps, readiness, metrics, evidence, max_items=9, offer=offer)  # FIX1: 8 -> 9 (Impressum)
        except MissingModule as e:
            print(f"[pipeline] recommend skipped: {e}", file=sys.stderr)
        store.write_json(mid, "recommendations", recs)
        # D3b's RecList carries two blocks a plain JSON list drops: kept next to it for report/dashboard
        store.write_json(mid, "recommendations_extra", {"dont_first": list(getattr(recs, "dont_first", None) or []),
                                                         "notes": list(getattr(recs, "notes", None) or [])})
        try:
            propose_experiments(store, mid)
        except MissingModule as e:
            print(f"[pipeline] experiments skipped: {e}", file=sys.stderr)
        helper = {"max_calls": getattr(llm, "max_lines", None), "used": llm.used() if hasattr(llm, "used") else None,
                  "refused": getattr(llm, "refused", None)} if llm is not None else {"mode": "rules only"}
        store.write_json(mid, "analysis_meta", {"helper_llm": helper, "entities_built_by": ents.get("built_by"),
                                                "entities_note": ents.get("note")})
    finally:
        llm_mod.set_log_context()
    rep = report_mod.build_report(store, mid, job_id=job_id, extra_caveats=extra_caveats)
    rep = verifiable_public(store, mid, rep)
    if write_html:
        render_dashboard(store, mid, rep)
    return rep


# ------------------------------------------------------------------------------ verifiable measurement: client text
# P2 13.12: the client text of gated measurements (neutral failed answers, not-received caveat from the plan funnel,
# answered-of-planned sample sentence, difference wording) is built in report.py. The F8 rewriting that lived here
# is gone; the name stays for callers (cli demo, analyse).

def verifiable_public(store: Store, mid: str, rep: dict, write: bool = True) -> dict:
    """Kept for callers: report.build_report already writes the client text; nothing is rewritten here."""
    return rep


def render_dashboard(store, mid, rep):
    try:
        dash = need("dashboard", "Antigravity")
        out = store.mdir(mid) / "report.html"
        dash.write(rep, str(out))
        return out
    except MissingModule as e:
        print(f"[pipeline] dashboard skipped: {e}", file=sys.stderr)
    except Exception as e:
        print(f"[pipeline] dashboard failed: {type(e).__name__}: {e}", file=sys.stderr)
    return None


# ------------------------------------------------------------------------------ product path (E2, 13.12)
# geolab new <url> -> confirm -> plan -> approve -> run -> report; geolab status <draft>; geolab add-engine.

def drafts_root() -> Path:
    from . import data_root
    return data_root() / "drafts"


def new_draft(url: str, name: str | None = None, market: str | None = None, languages=("de", "en"),
              search: str = "claude-cli-websearch", urls=None, llm=None, fetch=None, slug: str | None = None,
              max_alt_calls: int = 6, preset: str = "width_first", log=None) -> tuple:
    """Stages 1 to 3 of Fedor's schema for a URL, into data/drafts/<slug>/: offer.json (page phrases and
    criteria), jobs.json, alternatives.json (all proposed), prompts.json (questions by type). Nothing is
    confirmed: gate 1 (geolab confirm) and gate 2 (geolab approve) stay with a person. Returns (draft_dir,
    summary). llm=None: rules only, no model call (search 'manual' then needs urls)."""
    from . import alternatives as alt_mod
    from . import jtbd
    from . import prompts as prompts_mod
    from . import recognise
    log = log or (lambda m: print(m, file=sys.stderr))
    langs = [l.strip() for l in (languages.split(",") if isinstance(languages, str) else languages) if l.strip()]
    d = drafts_root() / slugify(slug or name or normalise_domain(url) or "offer")
    if (d / "offer.json").exists():
        raise FileExistsError(f"draft exists: {d} (geolab status {d.name})")
    d.mkdir(parents=True, exist_ok=True)
    notes = []
    log("[new] stage 1: fetch and recognise the page")
    offer = recognise.recognise_offer(url, llm=llm, fetch=fetch, out_dir=d, focus=name)
    if llm is not None:
        texts = [(d / "pages" / f"{i}.txt").read_text(encoding="utf-8")
                 for i in range(len(offer.get("pages") or [])) if (d / "pages" / f"{i}.txt").exists()]
        try:
            offer = recognise.add_page_phrases(offer, texts, llm=llm, requested_url=url)
        except Exception as e:  # rules phrases stay
            notes.append(f"page phrases by rules only ({type(e).__name__})")
    if name:
        offer["name_given"] = name
    if market:
        offer["market_label"] = market
        offer["market_given_by_user"] = True
    if langs:
        offer["languages"] = langs
    (d / "offer.json").write_text(json.dumps(offer, ensure_ascii=False, indent=1), encoding="utf-8")
    log("[new] stage 1: jobs")
    jobs = jtbd.derive_jobs(offer, llm=llm)
    (d / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"[new] stage 2: alternatives ({search})")
    try:
        alts = alt_mod.run_for_draft(d, adapter=search, manual_urls=list(urls or []) or None, llm=llm, fetch=fetch,
                                     max_calls=max_alt_calls)
    except Exception as e:
        notes.append(f"alternatives not found: {type(e).__name__}: {str(e)[:160]}; "
                     f"add them with geolab alternatives {d.name} --manual URL1,URL2")
        alts = {"version": 1, "offer_id": "offer", "search": {"adapter": search, "queries": [], "error": str(e)[:200]},
                "alternatives": []}
        (d / "alternatives.json").write_text(json.dumps(alts, ensure_ascii=False, indent=1), encoding="utf-8")
    log("[new] stage 3: questions by type")
    plist = prompts_mod.generate_by_question_type(offer, jobs, alternatives=alts, per_type=preset,
                                                  languages=tuple(langs) or ("de", "en"), llm=llm)
    bank = prompts_mod.bank_doc(plist, offer, preset=preset, alternatives=alts)
    (d / "prompts.json").write_text(json.dumps(bank, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "READY_FOR_CONFIRM").touch()
    summary = draft_summary(d)
    summary["notes"] = notes
    return d, summary


def draft_summary(d: Path) -> dict:
    """What a draft holds (stages 1-3), for the `new` printout and `status`."""
    def rd(n, default=None):
        p = d / n
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default
        except ValueError:
            return default
    offer = rd("offer.json", {}) or {}
    jobs = rd("jobs.json", {}) or {}
    alts = rd("alternatives.json", {}) or {}
    pr = rd("prompts.json", {}) or {}
    plist = pr.get("prompts") or []
    by_type = {}
    for p in plist:
        t = p.get("question_type") or "?"
        by_type[t] = by_type.get(t, 0) + 1
    return {"draft": d.name, "dir": str(d), "offer": offer.get("name"), "url": offer.get("requested_url") or offer.get("url"),
            "final_url": offer.get("final_url"), "market": offer.get("market_label"),
            "page_phrases": len(offer.get("page_phrases") or []), "criteria": len(offer.get("criteria") or []),
            "jobs": len(jobs.get("jobs") or []), "intents": len(jobs.get("intents") or []),
            "alternatives": [{"offer_id": a.get("offer_id"), "name": a.get("name"), "url": a.get("url"),
                              "status": a.get("status")} for a in alts.get("alternatives") or []],
            "questions": len(plist), "questions_by_type": by_type,
            "branded_questions": sum(1 for p in plist if p.get("branded"))}


def draft_measurement(d: Path, store: Store | None = None):
    """Measurement of the draft's current plan version (measurements.json pointer), else its newest one."""
    from . import gates
    store = store or Store()
    pointer = gates.read(d, "measurements.json", {}) or {}
    pv = gates.read(d, "plan_version.json") or {}
    mid = pointer.get(pv.get("content_hash"))
    if mid and store.exists(mid):
        return mid
    mids = [m for m in pointer.values() if store.exists(m)]
    return max(mids, key=lambda m: (Store._stamp(m), m)) if mids else None


def draft_status(draft, store: Store | None = None) -> dict:
    """Where a draft stands: stages done, which gate is open, its measurement, the funnel so far, next step."""
    from . import gates
    store = store or Store()
    d = gates.resolve_draft(draft)
    s = draft_summary(d)
    conf = gates.read(d, "confirmation.json")
    pv = gates.read(d, "plan_version.json")
    proposed = [a["offer_id"] for a in s["alternatives"] if a["status"] == "proposed"]
    gate1 = "closed" if conf and not gates.confirmation_problems(d) else "open"
    plan_probs = gates.plan_problems(d) if pv else ["no plan version"]
    approved = bool(pv and not plan_probs and gates.approval_for(d, pv.get("content_hash")))
    mid = draft_measurement(d, store)
    out = {**s, "gate1_confirmation": gate1, "alternatives_open": proposed,
           "confirmation": {k: (conf or {}).get(k) for k in ("confirmed_by", "confirmed_at", "mode")} if conf else None,
           "plan": ({"version": pv.get("version"), "hash": str(pv.get("content_hash"))[:12],
                     "calls": (pv.get("expected") or {}).get("calls_total"), "problems": plan_probs} if pv else None),
           "gate2_approval": "closed" if approved else "open", "measurement_id": mid, "queue": None,
           "facts": None, "report": None}
    if mid:
        q = store.read_json(mid, "queue") or {}
        c = q.get("counts")
        if c:
            out["queue"] = {k: c.get(k) for k in ("planned", "answered", "no_ai_block", "collection_error",
                                                  "links_not_extracted", "not_finished")}
            out["queue"]["by_engine"] = c.get("by_engine")
            out["queue"]["finished"] = bool(q.get("finished_at"))
        f = store.read_json(mid, "facts")
        if f:
            out["facts"] = {"answers_labelled": len(f.get("answers_labelled") or []), "facts": len(f.get("facts") or [])}
        if store.path(mid, "report").exists():
            out["report"] = str(store.mdir(mid) / "report.html")
    out["next"] = next_step(out)
    return out


def next_step(st: dict) -> str:
    name = st["draft"]
    if st["gate1_confirmation"] == "open":
        return (f"python3 -m geolab confirm {name}   (read review.html, then the same command with --by NAME --mode person "
                f"--market yes --offer yes --phrases yes --accept alt-.. --reject alt-..)")
    if not st.get("plan") or st["plan"].get("problems"):
        return f"python3 -m geolab plan {name} --engines claude-cli,gemini --budget 100"
    if st["gate2_approval"] == "open":
        return f"python3 -m geolab approve {name} --by NAME --mode person   (after reading plan.html)"
    q = st.get("queue")
    if not st.get("measurement_id") or not q or q.get("not_finished") or q.get("collection_error"):
        return f"python3 -m geolab run {name}   (resumes: only unfinished and failed attempts are asked)"
    if not st.get("report"):
        return f"python3 -m geolab report {name}   (facts, analysis, report)"
    return f"open {st['report']}; python3 -m geolab add-engine {st['measurement_id']} --engine NAME (new wave)"


def resolve_measurement(target, store: Store | None = None) -> str:
    """A measurement id, or a draft (slug or folder) -> the draft's measurement."""
    from . import gates
    store = store or Store()
    if isinstance(target, str) and target.startswith("m-") and store.exists(target):
        return target
    d = gates.resolve_draft(target)
    mid = draft_measurement(d, store)
    if not mid:
        raise FileNotFoundError(f"draft {d.name} has no measurement yet (geolab run {d.name})")
    return mid


class QueueUnfinished(RuntimeError):
    """`geolab report` refused: the queue has open attempts. .next_cmd is the command that finishes them: the resume
    of an added engine's wave (add-engine ... --yes) when the open attempts belong to it, else `run <draft>`."""

    def __init__(self, mid: str, q: dict, target):
        added = {w.get("engine"): w for w in (q.get("added_engines") or [])}
        open_eng = sorted({it.get("engine") for it in q.get("items") or [] if it.get("status") == "not_finished"})
        n = (q.get("counts") or {}).get("not_finished")
        if open_eng and all(e in added for e in open_eng):
            w = added[open_eng[0]]
            tail = f" --questions {w['questions']}" if w.get("questions") not in (None, "headline") else ""
            self.next_cmd = f"python3 -m geolab add-engine {mid} --engine {open_eng[0]}{tail} --yes   (продолжает волну)"
        else:
            self.next_cmd = (f"python3 -m geolab run {target}" if not str(target).startswith("m-")
                             else "python3 -m geolab status <draft>   (черновик, из которого сделан замер)")
        super().__init__(f"queue of {mid} has {n} unfinished attempts ({', '.join(open_eng) or '?'})")


def report_step(target, store: Store | None = None, llm=None, facts_max_calls=None, reuse_model_work: bool = False,
                redo_facts: bool = False, log=None) -> tuple:
    """`geolab report`: after a finished run, stage 5 (facts) and stage 6 (analysis, report). Refuses while the
    queue has open attempts. Returns (measurement_id, report dict, report.html path or None)."""
    store = store or Store()
    log = log or (lambda m: print(m, file=sys.stderr))
    mid = resolve_measurement(target, store)
    q = store.read_json(mid, "queue") or {}
    c = q.get("counts") or {}
    if c.get("not_finished"):
        raise QueueUnfinished(mid, q, target)
    facts_step(store, mid, llm=llm, reuse=not redo_facts, max_calls=facts_max_calls, log=log)
    rep = analyse(mid, store=store, llm=llm, reuse_model_work=reuse_model_work, do_facts=False)
    html = store.mdir(mid) / "report.html"
    return mid, rep, (html if html.exists() else None)


MOCK_ONLY_ENGINES = {"xai": "адаптер xAI проверен только на заглушке (mock), живых вызовов им ещё не было",
                     "grok": "адаптер xAI проверен только на заглушке (mock), живых вызовов им ещё не было"}


def _engine_question_scope(store: Store, mid: str, base_ids: list, prompts: list, plan: dict, questions: str):
    """(ids to ask, skipped [{"id", "reason"}], scope sentence). headline: the questions behind the headline
    (non-branded, main slice: metrics.is_branded false and no prompt "slice"); all: every question of the measurement.
    A question without text in prompts.json is skipped and named, never an error."""
    from .metrics import is_branded
    by_id = {p["id"]: p for p in prompts}
    fam = {}
    for c in plan.get("cells") or []:
        fam.setdefault(c.get("prompt_id"), c.get("family"))
    ids = list(base_ids)
    for p in prompts:  # 'all' also covers prompts outside the base set (e.g. a later slice)
        if p["id"] not in ids:
            ids.append(p["id"])
    if questions == "headline":
        def in_headline(pid):
            p = by_id.get(pid) or {"family": fam.get(pid) or "non_branded"}
            return not is_branded(p) and not p.get("slice")
        ids = [pid for pid in ids if in_headline(pid)]
        scope = "вопросы заголовка: небрендовые, основной срез"
    elif questions == "all":
        scope = "все вопросы замера с текстом"
    else:
        raise ValueError(f"--questions must be headline or all, not {questions!r}")
    skipped = [{"id": pid, "reason": "нет текста в prompts.json"} for pid in ids
               if not str((by_id.get(pid) or {}).get("text") or "").strip()]
    sk = {x["id"] for x in skipped}
    return [pid for pid in ids if pid not in sk], skipped, scope


def add_engine(store: Store, mid: str, engine: str, reps: int | None = None, engine_objects=None, yes: bool = False,
               log=None, questions: str = "headline") -> dict:
    """Add an engine to an existing measurement as a new wave (P2, 13.12).
    questions="headline" (default): the questions that feed the headline; "all": every question with a text.
    Questions without text are skipped and named (info["skipped"]). Without yes=True only the count is returned
    (nothing called): questions, reps, calls, runs.jsonl lines now, the cap and whether the calls fit. With yes=True
    the call refuses (RuntimeError) when the calls do not fit under the cap. Resumable: a second call asks only the
    new engine's unfinished or failed attempts."""
    from datetime import datetime
    from . import budget
    from .runner import build_queue, run_queue
    from .store import FINAL_STATUSES
    if not store.exists(mid):
        raise FileNotFoundError(mid)
    q = store.read_json(mid, "queue") or {}
    plan = store.read_json(mid, "plan") or {}
    pdoc = store.read_json(mid, "prompts") or {}
    prompts = pdoc.get("prompts") or []
    items = list(q.get("items") or [])
    if items:
        base_ids = []
        for it in items:
            if it.get("set", "base") == "base" and it["prompt_id"] not in base_ids:
                base_ids.append(it["prompt_id"])
        base_reps = max((it["rep"] for it in items if it.get("set", "base") == "base"), default=1)
    else:  # measurements from before the queue (SAII): every prompt of the measurement
        base_ids = [p["id"] for p in prompts]
        base_reps = int(plan.get("pilot_reps") or 2)
        for a in store.iter_answers(mid):
            items.append({"attempt_id": a["answer_id"], "prompt_id": a.get("prompt_id"), "engine": a.get("engine"),
                          "rep": a.get("rep") or 1, "set": a.get("set") or "base"})
    # FIX1 (14.12): the repetitions are stored with the measurement and reused. A wave already recorded for this
    # engine fixes its reps (a repeat is a resume or a no-op, never a further repetition); otherwise the stored
    # base_reps of the measurement; the max over the queue is only the fallback for a measurement without either.
    prior = [w for w in (plan.get("added_engines") or []) if w.get("engine") == engine]
    stored = int(prior[-1]["reps"]) if prior and prior[-1].get("reps") else None
    if plan.get("base_reps"):
        base_reps = int(plan["base_reps"])
    if stored is not None:
        if reps and int(reps) != stored:
            raise AddEngineRefused(f"the {engine} wave of {mid} was started with --reps {stored}; "
                                   f"--reps {int(reps)} would change the sample: repeat the command with --reps {stored} "
                                   f"or without --reps")
        reps = stored
    reps = int(reps or base_reps)
    ask_ids, skipped, scope = _engine_question_scope(store, mid, base_ids, prompts, plan, questions)
    want = {it["attempt_id"] for it in build_queue(ask_ids, [engine], reps)}
    have = {it["attempt_id"] for it in items}
    new = [it for it in build_queue(ask_ids, [engine], reps) if it["attempt_id"] not in have]
    done = {a["answer_id"]: a.get("status") for a in store.iter_answers(mid) if a.get("engine") == engine}
    mine = [it for it in items if it["engine"] == engine and it["attempt_id"] in want] + new
    open_n = sum(1 for it in mine if done.get(it["attempt_id"]) not in FINAL_STATUSES)
    used, cap = budget.calls_used(), budget.cap()
    info = {"measurement_id": mid, "engine": engine, "questions": questions, "scope": scope,
            "prompts": len(ask_ids), "prompt_ids": ask_ids, "skipped": skipped, "reps": reps,
            "attempts": len(mine), "calls_to_make": open_n, "runs_lines": used, "cap": cap,
            "fits": used + open_n <= cap, "mock_only_note": MOCK_ONLY_ENGINES.get(engine), "started": False}
    info["preflight"] = None if engine_objects else engine_preflight(engine)
    if not yes or open_n == 0:
        return info
    if not info["fits"]:
        raise AddEngineRefused(f"add-engine refused: {open_n} calls + {used} lines in runs.jsonl > cap {cap}")
    if info["preflight"]:  # FIX1: refuse before anything is written (no placeholders, plan and queue untouched)
        raise AddEngineRefused(f"add-engine refused, nothing written: {info['preflight']}")
    all_items = items + new
    waves = list(plan.get("added_engines") or [])
    if prior:  # resume: the wave keeps its first record (reps, questions); only the resume time is added
        waves[max(i for i, w in enumerate(waves) if w.get("engine") == engine)].setdefault("resumed_at", []).append(
            datetime.now().astimezone().isoformat(timespec="seconds"))
    else:
        waves.append({"engine": engine, "reps": reps, "prompts": len(ask_ids), "questions": questions,
                      "skipped": [x["id"] for x in skipped], "attempts": len(mine),
                      "confirmed_by": "--yes (operator)",
                      "added_at": datetime.now().astimezone().isoformat(timespec="seconds")})
    snap = _snapshot(store, mid, ("plan", "queue"))
    before_ids = {a["answer_id"] for a in store.iter_answers(mid)}
    plan["added_engines"] = waves
    plan.setdefault("base_reps", base_reps)
    if engine not in (plan.get("engines") or []):
        plan["engines"] = list(plan.get("engines") or []) + [engine]
    store.write_json(mid, "plan", plan)
    meta = {k: q.get(k) for k in ("plan_id", "content_hash") if q.get(k)}
    meta["added_engines"] = waves
    try:
        doc = run_queue(store, mid, prompts, all_items, store.read_json(mid, "offer") or {},
                        engine_objects or [engine], log=log, meta=meta, only_engines={engine})
    except BaseException as e:  # LiveDisabled, Ctrl+C, a crash: leave no unfinished attempt behind
        kept = _undo_open_attempts(store, mid, engine, before_ids, snap)
        if isinstance(e, Exception):
            from .engines.base import LiveDisabled
            msg = str(e) if isinstance(e, LiveDisabled) else f"{type(e).__name__}: {e}"
            raise AddEngineRefused(f"add-engine stopped: {msg}; " + (
                f"{kept} answers of {engine} were received and kept; the same command resumes the wave"
                if kept else "nothing kept, the measurement is as before")) from e
        raise
    info.update(started=True, counts=doc["counts"], stop_reason_text=doc.get("stop_reason_text"))
    return info


class AddEngineRefused(RuntimeError):
    """add-engine refused or stopped; the message is one line for the terminal (no traceback)."""


def engine_preflight(engine: str):
    """Why a live engine cannot run now (one short sentence), or None. Checked before add-engine writes anything."""
    import os
    from . import no_live
    if str(engine).startswith("mock"):
        return None
    if no_live():
        return f"live calls are off (GEOLAB_NO_LIVE=1); unset it in the terminal that runs the {engine} wave"
    if engine in ("xai", "grok"):
        if os.environ.get("GEOLAB_ALLOW_XAI") != "1":
            return "GEOLAB_ALLOW_XAI=1 is not set"
        if not os.environ.get("XAI_API_KEY"):
            return "XAI_API_KEY is not set in this terminal"
    if engine == "openai":
        if os.environ.get("GEOLAB_ALLOW_OPENAI") != "1":
            return "GEOLAB_ALLOW_OPENAI=1 is not set"
        if not os.environ.get("OPENAI_API_KEY"):
            return "OPENAI_API_KEY is not set in this terminal"
    return None


def _snapshot(store: Store, mid: str, names) -> dict:
    return {n: (store.path(mid, n).read_bytes() if store.path(mid, n).exists() else None) for n in names}


def _undo_open_attempts(store: Store, mid: str, engine: str, before_ids: set, snap: dict) -> int:
    """After a stopped add-engine wave: remove the placeholders this run wrote that never got a final answer; if no
    answer of the engine was received, restore plan.json and queue.json as they were (the measurement is unchanged);
    otherwise keep the received answers and rewrite the queue without open items. Returns answers kept."""
    from .store import FINAL_STATUSES
    from .runner import queue_counts
    kept = 0
    for a in list(store.iter_answers(mid)):
        if a.get("engine") != engine or a["answer_id"] in before_ids:
            continue
        if a.get("status") in FINAL_STATUSES or a.get("status") == "collection_error":
            kept += 1
            continue
        p = store.answer_path(mid, a["answer_id"])
        if p.exists() and (store.read_answer(mid, a["answer_id"]) or {}).get("status") == "not_finished":
            p.unlink()
    if not kept:
        for n, data in snap.items():
            p = store.path(mid, n)
            if data is None:
                if p.exists():
                    p.unlink()
            else:
                p.write_bytes(data)
        return 0
    q = store.read_json(mid, "queue") or {}
    have = {a["answer_id"] for a in store.iter_answers(mid)}
    q["items"] = [it for it in q.get("items") or []
                  if not (it.get("engine") == engine and it["attempt_id"] not in before_ids
                          and it["attempt_id"] not in have)]
    q["counts"] = queue_counts(q["items"])
    q["stop_reason"], q["stop_reason_text"] = "wave_interrupted", "волна прервана; повтор той же команды её продолжит"
    store.write_json(mid, "queue", q)
    return kept
