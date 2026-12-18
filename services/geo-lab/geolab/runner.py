"""Measurement runner: pilot, then adaptive rounds (DESIGN.md section 6).

run_measurement(store, mid, prompts, plan, offer, engines=None, allocator=None, outcome_fn=None) -> plan

- Pilot: every cell (prompt, engine) of the plan gets plan["pilot_reps"] ok answers.
- Adaptive: allocator(plan, outcomes) -> [(prompt_id, engine)] picks the next batch; empty = stop
  (the allocator fills plan["stop_reason"]). Only non_branded prompts get extra reps.
  Defaults: allocator = geolab.sampling.next_batch, outcome_fn = geolab.parser.offer_mentioned (B2).
- Resumable: answers already on disk (ok) are never re-asked; a failed answer is retried under
  the same answer_id; a cell failing twice in one run is dropped for that run.
- Budget: stops with stop_reason "budget" at plan["budget_calls"] answers or when budget.check raises.
- Engine calls run with small parallelism (at most 3 at a time).
"""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor

from . import budget
from .engines.base import LiveDisabled

MAX_WORKERS = 3
MAX_ROUNDS = 500
MAX_ENGINE_FAILURES = 6  # more failed answers than this in one run: the engine is stopped for the run


def answer_id(engine: str, prompt_id: str, rep: int) -> str:
    return f"a-{engine}-{prompt_id}-r{rep}"


# ------------------------------------------------------------------------------ reader wording of failures

def failure_kind(raw: str) -> str:
    """Class of a raw engine error, for reader text (the raw string never goes into client-facing text)."""
    s = str(raw or "").lower()
    if any(k in s for k in ("limit", "usage", "quota", "credits", "rate")):
        return "usage_limit"
    if any(k in s for k in ("permission_denied", "permission denied", "denied a permissioned tool", "agy-doctor")):
        return "tool_refused"  # E2 13.12: agy's headless refusal exits rc=15 and was read as a timeout
    if any(k in s for k in ("timeout", "timed out", "rc=15", "rc=-15", "rc=none")):
        return "timeout"
    if any(k in s for k in ("auth", "sign in", "login", "unauthor")):
        return "auth"
    return "error"


FAILURE_TEXT = {"usage_limit": "движок упёрся в лимит подписки",
                "timeout": "движок не ответил вовремя",
                "auth": "движок не авторизован",
                "tool_refused": "движок отказал в инструменте (команда запрещена в режиме без интерфейса)",
                "error": "ошибка сбора"}

STOP_REASON_TEXT = {
    "engine_errors": "сбор остановлен из-за ошибок движка (ответы, которые не удалось получить, исключены из знаменателей)",
    "budget": "исчерпан бюджет вызовов замера", "target_reached": "достигнута целевая точность",
    "max_reps": "у всех вопросов достигнут максимум повторов", "pilot_done": "пилот завершён",
    "wave_done": "волна завершена", "queue_done": "очередь плана выполнена",
    "queue_incomplete": "очередь выполнена не полностью: незавершённые позиции подберёт следующий geolab run"}


def engine_stopped_text(n_failed: int, raw_last: str) -> str:
    return f"после {n_failed} неудачных ответов ({FAILURE_TEXT[failure_kind(raw_last)]})"


def reader_plan(plan: dict) -> tuple:
    """Rewrite raw engine error strings and stop codes in a plan dict for readers. Returns (plan, changed).
    stop_reason keeps its code (the sampler and resumed runs read it) and the reader sentence goes to
    stop_reason_text; only a finished multi-wave measurement whose top-level code is wave 1's stale
    "engine_errors" gets the reader sentence in stop_reason itself (code kept in stop_reason_code), because the
    report prints stop_reason. engines_stopped gets reader text; the raw string stays in the failed answer files."""
    changed = False

    def fix(rec, top=False):
        nonlocal changed
        es = rec.get("engines_stopped") or {}
        for e, why in list(es.items()):
            if isinstance(why, str) and e not in (rec.get("engines_stopped_kind") or {}):
                m = __import__("re").match(r"\s*(\d+)\s+failed", why)
                es[e] = engine_stopped_text(int(m.group(1)), why) if m else FAILURE_TEXT[failure_kind(why)]
                rec.setdefault("engines_stopped_kind", {})[e] = failure_kind(why)
                changed = True
        code = rec.get("stop_reason")
        if top and len(plan.get("waves") or []) > 1 and (code == "engine_errors" or plan.get("stop_reason_code")):
            return
        if code in STOP_REASON_TEXT and rec.get("stop_reason_text") != STOP_REASON_TEXT[code]:
            rec["stop_reason_text"] = STOP_REASON_TEXT[code]
            changed = True
    for w in plan.get("waves") or []:
        fix(w)
    fix(plan, top=True)
    waves = plan.get("waves") or []
    if len(waves) > 1 and "engine_errors" in (plan.get("stop_reason"), plan.get("stop_reason_code")):
        # the top-level code is wave 1's; later waves completed the sample
        txt = (f"волна 1: {STOP_REASON_TEXT['engine_errors']}; выборка затем добрана волнами "
               + ", ".join(str(w.get("wave")) for w in waves[1:])
               + f" (последняя: {waves[-1].get('stop_reason_text') or waves[-1].get('stop_reason') or 'завершена'})")
        if plan.get("stop_reason_text") != txt or plan.get("stop_reason") != txt:
            plan["stop_reason_code"] = "engine_errors"
            plan["stop_reason_text"] = plan["stop_reason"] = txt
            changed = True
    return plan, changed


def _prompt_list(prompts) -> list:
    if isinstance(prompts, dict):
        return list(prompts.get("prompts") or [])
    return list(prompts or [])


def _default_allocator():
    from .sampling import next_batch  # B2
    return next_batch


def _default_outcome_fn():
    from .parser import offer_mentioned  # B2
    return offer_mentioned


def _resolve_engines(engines, plan) -> dict:
    from .engines import get_engine
    if engines is None:
        engines = list(plan.get("engines") or [])
    if isinstance(engines, dict):
        return dict(engines)
    out = {}
    for e in engines:
        if isinstance(e, str):
            out[e] = get_engine(e)
        else:
            out[e.name] = e
    return out


class _State:
    def __init__(self, store, mid, prompts, plan, offer, engines, outcome_fn, log):
        self.store, self.mid, self.plan, self.offer = store, mid, plan, offer
        self.prompts = {p["id"]: p for p in prompts}
        self.engines = engines
        self.outcome_fn = outcome_fn
        self.log = log
        self.ok_reps: dict = {}     # (pid, eng) -> set(rep) with ok answers
        self.outcomes: dict = {}    # (pid, eng) -> [0|1] in rep order
        self.failed_runs: dict = {}  # (pid, eng) -> failures in this run
        self.calls_this_run = 0
        self.engine_failures: dict = dict(plan.get("failures") or {})  # carried over from the pilot
        self.stopped_engines: dict = dict(plan.get("engines_stopped") or {})
        self._outcome_by_rep: dict = {}
        for a in store.iter_answers(mid):
            if a.get("ok"):
                self._register(a)

    def _register(self, a):
        key = (a["prompt_id"], a["engine"])
        self.ok_reps.setdefault(key, set()).add(int(a["rep"]))
        try:
            o = 1 if self.outcome_fn(a.get("raw_text") or "", self.offer) else 0
        except Exception as e:  # parser problems must not kill a paid run
            self.log(f"outcome_fn failed on {a.get('answer_id')}: {e}")
            o = 0
        self._outcome_by_rep[(key, int(a["rep"]))] = o
        reps = sorted(self.ok_reps[key])
        self.outcomes[key] = [self._outcome_by_rep[(key, r)] for r in reps]

    def fail(self, key, why: str):
        self.failed_runs[key] = self.failed_runs.get(key, 0) + 1
        eng = key[1]
        self.engine_failures[eng] = self.engine_failures.get(eng, 0) + 1
        if self.engine_failures[eng] > MAX_ENGINE_FAILURES and eng not in self.stopped_engines:
            # reader text only; the raw engine error stays in the failed answer files (full.failed_answers)
            self.stopped_engines[eng] = engine_stopped_text(self.engine_failures[eng], why)
            self.log(f"engine {eng} stopped after {self.engine_failures[eng]} failed answers")
            self.plan.setdefault("engines_stopped", {})[eng] = self.stopped_engines[eng]
        self.plan.setdefault("failures", {})[eng] = self.engine_failures[eng]

    def reps_done(self, key) -> int:
        return len(self.ok_reps.get(key, ()))

    def next_rep(self, key, taken: set) -> int:
        r = 1
        have = self.ok_reps.get(key, set())
        while r in have or r in taken:
            r += 1
        return r

    def sync_plan(self):
        for c in self.plan.get("cells", []):
            c["reps_done"] = self.reps_done((c["prompt_id"], c["engine"]))
        self.plan["calls_made"] = sum(len(v) for v in self.ok_reps.values())
        self.store.write_json(self.mid, "plan", self.plan)

    def total_answers(self) -> int:
        return sum(len(v) for v in self.ok_reps.values())

    def spent(self) -> int:
        """Answers counted against plan["budget_calls"]: ok answers plus failed attempts of this run."""
        return self.total_answers() + sum(self.failed_runs.values())


def _ask_one(st: _State, pid: str, eng_name: str, rep: int):
    if eng_name in st.stopped_engines:  # stopped while this call waited in the queue
        return None
    p = st.prompts[pid]
    aid = answer_id(eng_name, pid, rep)
    eng = st.engines[eng_name]
    res = eng.ask(p["text"], measurement_id=st.mid, prompt_id=pid, rep=rep, answer_id=aid)
    ans = {"answer_id": aid, "measurement_id": st.mid, "prompt_id": pid, "rep": rep, **res}
    ans.setdefault("prompt_text", p["text"])
    ans["family"] = p.get("family")
    ans["intent_id"] = p.get("intent_id")
    ans["language"] = p.get("language")
    if p.get("wave") is not None:
        ans["wave"] = p.get("wave")
    from .engines.base import answer_labels
    ans["labels"] = answer_labels(ans, st.offer)
    st.store.save_answer(st.mid, ans)
    return ans


def _execute(st: _State, batch: list) -> str | None:
    """Run a batch of (pid, engine) cells; returns a stop reason or None."""
    jobs, taken = [], {}
    remaining = int(st.plan.get("budget_calls") or 10**9) - st.spent()
    budget_hit = False
    for pid, eng in batch:
        if remaining <= 0:
            budget_hit = True
            break
        key = (pid, eng)
        if pid not in st.prompts or eng not in st.engines:
            st.log(f"skip unknown cell {key}")
            continue
        if st.failed_runs.get(key, 0) >= 2 or eng in st.stopped_engines:
            continue
        rep = st.next_rep(key, taken.setdefault(key, set()))
        taken[key].add(rep)
        jobs.append((pid, eng, rep))
        remaining -= 1
    if not jobs:
        return "budget" if budget_hit else None
    stop = "budget" if budget_hit else None
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(jobs))) as ex:
        futs = {ex.submit(_ask_one, st, pid, eng, rep): (pid, eng, rep) for pid, eng, rep in jobs}
        for f, (pid, eng, rep) in futs.items():
            try:
                ans = f.result()
            except budget.BudgetExceeded as e:
                st.log(f"budget: {e}")
                stop = "budget"
                continue
            except LiveDisabled:
                raise
            except Exception as e:
                st.log(f"engine error {eng}/{pid}/r{rep}: {type(e).__name__}: {e}")
                st.fail((pid, eng), f"{type(e).__name__}: {e}")
                continue
            if ans is None:
                continue
            st.calls_this_run += 1
            if ans.get("ok"):
                st._register(ans)
            else:
                st.fail((pid, eng), str(ans.get("error") or "not ok"))
    st.sync_plan()
    return stop


def run_measurement(store, mid, prompts, plan, offer, engines=None, allocator=None, outcome_fn=None,
                    log=None):
    prompts = _prompt_list(prompts)
    if plan is None:
        from .sampling import make_plan  # B2
        plan = make_plan(prompts, ["mock"] if engines is None else list(engines), 80)
    log = log or (lambda msg: print(f"[runner] {msg}", file=sys.stderr))
    engines = _resolve_engines(engines, plan)
    outcome_fn = outcome_fn or _default_outcome_fn()
    st = _State(store, mid, prompts, plan, offer, engines, outcome_fn, log)
    plan.setdefault("history", [])
    plan.setdefault("stop_reason", None)

    pilot = int(plan.get("pilot_reps", 2))
    cells = [((c["prompt_id"], c["engine"]), int(c.get("reps_target", pilot)))
             for c in plan.get("cells", [])
             if c["prompt_id"] in st.prompts and c["engine"] in engines and not c.get("skipped")]

    # ---- pilot: bring every cell to its pilot reps (reps_target from sampling.make_plan, else pilot_reps)
    for attempt in range(2):
        batch = []
        for key, target in cells:
            batch += [key] * max(0, target - st.reps_done(key))
        if not batch:
            break
        if attempt == 0:
            plan["history"].append({"round": len(plan["history"]) + 1, "phase": "pilot",
                                    "cells": [list(k) for k in batch]})
        stop = _execute(st, batch)
        if stop:
            plan["stop_reason"] = stop
            st.sync_plan()
            return plan

    # ---- adaptive rounds (the allocator may also hand out pilot reps that failed above)
    if allocator is None:
        allocator = _default_allocator()
    non_branded = {pid for pid, p in st.prompts.items() if p.get("family", "non_branded") == "non_branded"}
    for _ in range(MAX_ROUNDS):
        outcomes = {k: list(v) for k, v in st.outcomes.items()}
        h_before = len(plan["history"])
        raw = [tuple(x) for x in (allocator(plan, outcomes) or [])]
        batch = [(pid, eng) for pid, eng in raw if eng in engines and pid in st.prompts
                 and st.failed_runs.get((pid, eng), 0) < 2 and eng not in st.stopped_engines
                 and (pid in non_branded or st.reps_done((pid, eng)) < pilot)]
        if not batch:
            if not plan.get("stop_reason"):
                plan["stop_reason"] = "engine_errors" if raw else "target_reached"
            break
        if len(plan["history"]) == h_before:  # allocator did not record the round itself
            plan["history"].append({"round": h_before + 1, "phase": "adaptive",
                                    "cells": [list(k) for k in batch]})
        stop = _execute(st, batch)
        if stop:
            plan["stop_reason"] = stop
            break
        if st.spent() >= int(plan.get("budget_calls") or 10**9):
            plan["stop_reason"] = "budget"
            break
    st.sync_plan()
    return plan


# ------------------------------------------------------------------------------ waves

def _stop_now(pl, outcomes):
    pl.setdefault("stop_reason", "wave_done")
    return []


def wave_one_record(plan: dict, prompts: list) -> dict:
    """The record of the first wave, reconstructed from a plan written before waves existed."""
    return {"wave": 1, "prompt_ids": [p["id"] for p in prompts], "engines": list(plan.get("engines") or []),
            "reps": plan.get("pilot_reps"), "max_reps": plan.get("max_reps"), "adaptive": True,
            "budget_calls": plan.get("budget_calls"),
            "calls": (plan.get("calls_made") or 0) + sum((plan.get("failures") or {}).values()),
            "ok_answers": plan.get("calls_made"),
            "failures": dict(plan.get("failures") or {}), "engines_stopped": dict(plan.get("engines_stopped") or {}),
            "stop_reason": plan.get("stop_reason"), "why": "first measurement: pilot and adaptive rounds"}


def append_wave(store, mid, new_prompts, engines, reps: int = 2, budget_calls: int = 80, why: str = "",
                wave: int | None = None, engine_objects=None, outcome_fn=None, log=None) -> dict:
    """Append prompts to an existing measurement as a new wave and ask them (no adaptive deepening).

    - prompts.json gains the new prompts with a "wave" number (old prompts get wave 1); ids already in the
      measurement are not added twice, so re-running the same command resumes the wave.
    - plan.json gains "waves" (prompt ids, engines, reps, calls, failures, why); cells already answered
      are never re-asked (runner resumability); at most budget_calls engine calls in this wave, counting
      failed attempts of this run.
    - failures and stopped engines of earlier waves are kept in their wave record and do not stop this wave.
    Returns the updated plan."""
    log = log or (lambda msg: print(f"[wave] {msg}", file=sys.stderr))
    if isinstance(engines, str):
        engines = [e for e in engines.split(",") if e]
    plan = store.read_json(mid, "plan", None)
    pdata = store.read_json(mid, "prompts", None)
    if plan is None or pdata is None:
        raise FileNotFoundError(f"{mid}: plan.json or prompts.json missing")
    plist = pdata["prompts"]
    waves = plan.get("waves")
    if not waves:
        waves = [wave_one_record(plan, plist)]
        for p in plist:
            p.setdefault("wave", 1)
    new_prompts = _prompt_list(new_prompts)
    have = {p["id"] for p in plist}
    new_ids = [p["id"] for p in new_prompts]
    if wave is None:
        prior = [w for w in waves if set(w.get("prompt_ids") or []) == set(new_ids)]
        wave = prior[0]["wave"] if prior else max(w["wave"] for w in waves) + 1
    for p in new_prompts:
        if p["id"] in have:
            continue
        q = dict(p)
        q["wave"] = wave
        plist.append(q)
    pdata["prompts"] = plist
    pdata.setdefault("waves", {})[str(wave)] = {"prompt_ids": new_ids, "why": why}
    store.write_json(mid, "prompts", pdata)

    rec = next((w for w in waves if w["wave"] == wave), None)
    if rec is None:
        rec = {"wave": wave}
        waves.append(rec)
    rec.update({"prompt_ids": new_ids, "engines": list(engines), "reps": reps, "adaptive": False,
                "budget_calls": budget_calls, "why": why})
    plan["waves"] = waves
    store.write_json(mid, "plan", plan)

    offer = store.read_json(mid, "offer", {})
    wanted = {pid for pid in new_ids}
    by_id = {p["id"]: p for p in plist}
    already = sum(1 for a in store.iter_answers(mid) if a.get("ok") and a.get("prompt_id") in wanted)
    sub = {"engines": list(engines), "pilot_reps": reps, "max_reps": reps,
           "budget_calls": sum(1 for a in store.iter_answers(mid) if a.get("ok")) - already + budget_calls,
           "cells": [{"prompt_id": pid, "engine": e, "reps_done": 0, "family": by_id[pid].get("family", "non_branded"),
                      "adaptive": False, "reps_target": reps, "skipped": False, "wave": wave}
                     for pid in new_ids for e in engines],
           "history": [], "stop_reason": None, "failures": {}, "engines_stopped": {}}

    class _SubStore:  # plan writes of the sub-run go to a side file, not over the measurement's plan.json
        def __init__(self, s):
            self._s = s

        def __getattr__(self, k):
            return getattr(self._s, k)

        def write_json(self, m, name, obj):
            if name == "plan":
                return self._s.write_json(m, f"plan_wave{wave}", obj)
            return self._s.write_json(m, name, obj)

    run_measurement(_SubStore(store), mid, [by_id[pid] for pid in new_ids], sub, offer,
                    engines=engine_objects or engines, allocator=_stop_now, outcome_fn=outcome_fn, log=log)
    ok_new = [a for a in store.iter_answers(mid) if a.get("ok") and a.get("prompt_id") in wanted]
    all_new = [a for a in store.iter_answers(mid) if a.get("prompt_id") in wanted]
    plan = store.read_json(mid, "plan", plan)
    rec = next(w for w in plan["waves"] if w["wave"] == wave)
    rec.update({"calls": len(ok_new) + sum((sub.get("failures") or {}).values()),
                "ok_answers": len(ok_new), "failed_answer_files": len(all_new) - len(ok_new),
                "failures": sub.get("failures") or {}, "engines_stopped": sub.get("engines_stopped") or {},
                "stop_reason": sub.get("stop_reason"),
                "reps_done": {f"{c['prompt_id']}|{c['engine']}": c["reps_done"] for c in sub["cells"]}})
    known = {(c["prompt_id"], c["engine"]) for c in plan.get("cells", [])}
    for c in sub["cells"]:
        if (c["prompt_id"], c["engine"]) not in known:
            plan.setdefault("cells", []).append(c)
        else:
            for c0 in plan["cells"]:
                if (c0["prompt_id"], c0["engine"]) == (c["prompt_id"], c["engine"]):
                    c0["reps_done"] = c["reps_done"]
    plan.setdefault("history", []).extend({**h, "wave": wave} for h in sub.get("history", []))
    plan["calls_made"] = sum(1 for a in store.iter_answers(mid) if a.get("ok"))
    store.write_json(mid, "plan", plan)
    return plan


# ------------------------------------------------------------------------------ queue (DESIGN 12.4, Fedor's stage 4)

def build_queue(prompt_ids, engines, base_reps: int, stability_ids=(), extra_reps: int = 0) -> list:
    """One item per attempt: base reps 1..base_reps, then the stability set reps base_reps+1..+extra_reps.
    attempt_id = answer_id (one id per repetition, same text on every engine)."""
    items = []
    for pid in prompt_ids:
        for e in engines:
            for r in range(1, int(base_reps) + 1):
                items.append({"attempt_id": answer_id(e, pid, r), "prompt_id": pid, "engine": e, "rep": r, "set": "base"})
    for pid in stability_ids or ():
        for e in engines:
            for r in range(int(base_reps) + 1, int(base_reps) + int(extra_reps) + 1):
                items.append({"attempt_id": answer_id(e, pid, r), "prompt_id": pid, "engine": e, "rep": r,
                              "set": "stability"})
    return items


def queue_counts(items) -> dict:
    out = {"planned": len(items)}
    for s in ("answered", "no_ai_block", "collection_error", "links_not_extracted", "not_finished"):
        out[s] = sum(1 for i in items if i.get("status") == s)
    by_e = {}
    for i in items:
        d = by_e.setdefault(i["engine"], {"planned": 0})
        d["planned"] += 1
        d[i.get("status") or "not_finished"] = d.get(i.get("status") or "not_finished", 0) + 1
    out["by_engine"] = by_e
    out["by_set"] = {s: sum(1 for i in items if i["set"] == s) for s in ("base", "stability")}
    return out


def _status_of(res: dict) -> str:
    from .store import STATUSES
    st = res.get("status")
    if st in STATUSES and st != "not_finished":
        return st
    return "answered" if res.get("ok") else "collection_error"


def run_queue(store, mid, prompts, items, offer, engines, log=None, max_engine_failures: int = MAX_ENGINE_FAILURES,
              meta: dict | None = None, only_engines=None) -> dict:
    """Run a queue of attempts. Resumable: items whose answer file has a final status (answered, no_ai_block,
    links_not_extracted) are not asked again; collection_error and not_finished are. queue.json is written
    before the first call with every open item as not_finished and updated after each attempt, so an
    interrupted run leaves not_finished items for the next run. Every answer carries status, set, surface,
    collector and attempt_id (ok = status in answered, links_not_extracted)."""
    import threading
    from .store import FINAL_STATUSES, derive_status, OK_STATUSES
    from .engines.base import answer_labels
    log = log or (lambda msg: print(f"[queue] {msg}", file=sys.stderr))
    by_id = {p["id"]: p for p in _prompt_list(prompts)}
    eng_objs = _resolve_engines(engines, {"engines": sorted({i["engine"] for i in items})})
    have = {a["answer_id"]: derive_status(a) for a in store.iter_answers(mid)}
    for it in items:
        a = have.get(it["attempt_id"])
        if a is None and only_engines and it["engine"] not in only_engines:
            continue  # add-engine (P2): other engines' records (e.g. answers lost in an incident) stay as they are
        it["status"] = a["status"] if a else "not_finished"
        if a is None:  # placeholder: the attempt is planned and on disk as not_finished until it runs
            p = by_id[it["prompt_id"]]
            ph = {"answer_id": it["attempt_id"], "attempt_id": it["attempt_id"], "measurement_id": mid,
                  "prompt_id": it["prompt_id"], "engine": it["engine"], "rep": it["rep"], "set": it["set"],
                  "status": "not_finished", "ok": False, "error": None, "prompt_text": p["text"], "raw_text": "",
                  "citations": [], "model": None, "ts": None}
            for k in ("family", "intent_id", "language", "question_type", "branded"):
                if p.get(k) is not None:
                    ph[k] = p.get(k)
            d = derive_status(ph)
            ph["surface"], ph["collector"] = d["surface"], d["collector"]
            store.save_answer(mid, ph)
    lock = threading.Lock()
    doc = {"measurement_id": mid, **(meta or {}), "items": items, "counts": queue_counts(items),
           "started_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
           "finished_at": None}
    store.write_json(mid, "queue", doc)
    todo = [it for it in items if it["status"] not in FINAL_STATUSES
            and (not only_engines or it["engine"] in only_engines)]  # add-engine: other engines untouched
    failures, stopped, stop = {}, {}, {"budget": False}

    def save():
        doc["counts"] = queue_counts(items)
        store.write_json(mid, "queue", doc)

    def one(it):
        e = it["engine"]
        if stop["budget"] or e in stopped:
            return
        p = by_id[it["prompt_id"]]
        try:
            res = eng_objs[e].ask(p["text"], measurement_id=mid, prompt_id=p["id"], rep=it["rep"], answer_id=it["attempt_id"])
        except budget.BudgetExceeded as ex:
            stop["budget"] = True
            log(f"budget: {ex}")
            return
        except LiveDisabled:
            raise
        except Exception as ex:  # adapter crashed: a collection error with the raw text kept in the file
            from .engines.base import make_result
            res = make_result(e, None, p["text"], ok=False, error=f"{type(ex).__name__}: {ex}")
        ans = {"answer_id": it["attempt_id"], "attempt_id": it["attempt_id"], "measurement_id": mid,
               "prompt_id": p["id"], "rep": it["rep"], **res}
        ans.setdefault("prompt_text", p["text"])
        ans["status"] = _status_of(res)
        ans["ok"] = ans["status"] in OK_STATUSES
        ans["set"] = it["set"]
        for k in ("family", "intent_id", "language", "question_type", "branded"):
            if p.get(k) is not None:
                ans[k] = p.get(k)
        d = derive_status(ans)
        ans["surface"], ans["collector"] = d["surface"], d["collector"]
        ans["labels"] = answer_labels(ans, offer)
        store.save_answer(mid, ans)
        with lock:
            it["status"] = ans["status"]
            if ans["status"] == "collection_error":
                failures[e] = failures.get(e, 0) + 1
                if failures[e] > max_engine_failures and e not in stopped:
                    stopped[e] = engine_stopped_text(failures[e], ans.get("error"))
                    log(f"engine {e} stopped after {failures[e]} failed answers")
            save()

    log(f"{len(todo)} of {len(items)} attempts open")
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        list(ex.map(one, todo))
    doc["engines_stopped"] = stopped
    doc["failures"] = failures
    open_left = sum(1 for i in items if i["status"] == "not_finished")
    doc["stop_reason"] = ("budget" if stop["budget"] else "queue_incomplete" if open_left else "queue_done")
    doc["stop_reason_text"] = STOP_REASON_TEXT.get(doc["stop_reason"])
    doc["finished_at"] = __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds")
    save()
    return doc
