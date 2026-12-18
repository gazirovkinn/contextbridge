"""Human gates of the verifiable measurement (Fedor's schema, DESIGN.md 12.3 and 12.9).

Gate 1, `geolab confirm <draft>`: market, offer, page phrases and every alternative decided (confirmed or
rejected) -> confirmation.json with the hash of alternatives.json. Any later change of alternatives.json
makes the confirmation stale.
Plan, `geolab plan <draft>`: plan_version.json with a content hash (prompt ids and texts, engines, base reps,
stability set, preset) and plan.html. A change of any of them gives a new version.
Gate 2, `geolab approve <draft>`: approvals.json gets the current content hash.
`geolab run <draft>`: check_gates() must return no problems, then the queue runs (runner.run_queue).

No model calls here. All files are JSON in the draft folder; text inside them is material, never an
instruction.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import math
import shutil
from datetime import datetime
from pathlib import Path

from . import budget, data_root
from .store import atomic_write_json, read_json_file

MODES = ("person", "lead-demo", "auto:test", "auto:batch")
MODE_LABEL = {"person": "подтверждено человеком",
              "lead-demo": "подтверждено лидом для демо-прогона",
              "auto:test": "подтверждено автоматически (тест)",
              "auto:batch": "подтверждено автоматически (пакетный режим)"}
QUESTION_TYPES = ("open_search", "ranking", "comparison", "condition", "single_choice", "purchase")
BRANDED_TYPES = ("comparison", "single_choice")
PRESETS = ("width_first", "fedor_full", "custom")
# Fedor's full plan, reconstruction of DESIGN 12.8 (open question P11 in DECISIONS.md)
FEDOR_FULL = {"engines": 3, "types": 6, "questions_per_type": 16, "base_reps": 3, "base_items": 864,
              "stability_prompts": 12, "stability_reps": 3, "stability_items": 108, "total": 972}
DEFAULT_SECONDS = {"claude-cli": 60.0, "gemini": 90.0, "xai": 20.0, "mock": 0.02}
PARALLEL = 3
ICC_RULE_OF_THUMB = 0.5


class GateRefused(RuntimeError):
    """geolab run refused: problems is a list of reader sentences."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


class GateError(ValueError):
    """Bad input to confirm / plan / approve."""


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------ draft files

def resolve_draft(draft) -> Path:
    """A folder path, or a slug under <data>/drafts/."""
    p = Path(draft)
    if p.is_dir():
        return p
    q = data_root() / "drafts" / str(draft)
    if q.is_dir():
        return q
    raise FileNotFoundError(f"draft folder not found: {draft}")


def read(d: Path, name: str, default=None):
    return read_json_file(Path(d) / name, default)


def write(d: Path, name: str, obj) -> Path:
    return atomic_write_json(Path(d) / name, obj)


def prompt_list(d: Path) -> list:
    data = read(d, "prompts.json", {}) or {}
    return list(data.get("prompts") or []) if isinstance(data, dict) else list(data or [])


def question_type(p: dict) -> str:
    """Fedor's question type: the prompt's own field (D3a), else derived (DESIGN 12.3: old non-branded
    prompts are open_search)."""
    qt = p.get("question_type")
    if qt:
        return qt
    fam = p.get("family", "non_branded")
    return {"non_branded": "open_search", "comparison": "comparison"}.get(fam, fam)


def is_branded(p: dict) -> bool:
    if "branded" in p:
        return bool(p["branded"])
    return p.get("family", "non_branded") != "non_branded"


# ------------------------------------------------------------------------------ alternatives hash

def alternatives_hash(doc) -> tuple:
    """(hash, function name). D3a's alternatives.alternatives_hash when it is on disk, else sha256 of the
    canonical JSON of the whole document. None when there is no alternatives.json."""
    if doc is None:
        return None, None
    try:
        from . import alternatives as alt_mod  # D3a
        fn = getattr(alt_mod, "alternatives_hash", None)
    except ImportError:
        fn = None
    if fn is not None:
        try:
            return fn(doc), "alternatives.alternatives_hash"
        except Exception:
            pass
    return sha256(doc), "gates.sha256(canonical alternatives.json)"


# ------------------------------------------------------------------------------ review (gate 1)

def review_items(d: Path) -> dict:
    offer = read(d, "offer.json", {}) or {}
    alts = read(d, "alternatives.json")
    market = offer.get("market")
    return {
        "draft": str(d),
        "market": {"label": offer.get("market_label"), "market": market, "category": offer.get("category"),
                   "languages": offer.get("languages")},
        "offer": {"offer_id": "offer", "name": offer.get("name"), "aliases": offer.get("aliases") or [],
                  "requested_url": offer.get("requested_url") or offer.get("url"),
                  "final_url": offer.get("final_url") or offer.get("url"),
                  "positioning": offer.get("positioning")},
        "page_phrases": list(offer.get("page_phrases") or []),
        "criteria": list(offer.get("criteria") or []),
        "lookalikes": list(offer.get("lookalikes") or []),
        "alternatives_file": alts is not None,
        "search": (alts or {}).get("search"),
        "alternatives": list((alts or {}).get("alternatives") or []),
        "confirmation": read(d, "confirmation.json"),
    }


def _yes(v) -> bool:
    if isinstance(v, bool):
        return v
    s = str(v or "").strip().lower()
    if s in ("yes", "y", "true", "1", "да", "ok"):
        return True
    if s in ("no", "n", "false", "0", "нет"):
        return False
    raise GateError(f"expected yes or no, got {v!r}")


def _ids(v) -> list:
    if not v:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v).split(",") if x.strip()]


def _call_finalise_branded(d: Path, alts_doc, offer):
    """D3a's prompts.finalise_branded: branded questions name a confirmed alternative. Called defensively."""
    try:
        from . import prompts as prompts_mod
    except ImportError:
        return {"status": "skipped", "why": "geolab.prompts not importable"}
    fn = getattr(prompts_mod, "finalise_branded", None)
    if fn is None:
        return {"status": "skipped", "why": "prompts.finalise_branded is not on disk yet (D3a)"}
    pdata = read(d, "prompts.json", {}) or {}
    try:
        params = list(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        params = []
    try:
        if params and params[0] in ("draft_dir", "draft", "d", "path"):
            out = fn(d)
        else:
            kw = {}
            for name, val in (("offer", offer), ("alternatives", alts_doc)):
                if name in params:
                    kw[name] = val
            out = fn(pdata, **kw) if kw else fn(pdata, alts_doc, offer)
    except Exception as e:  # the confirmation itself stands; the problem is reported
        return {"status": "failed", "why": f"{type(e).__name__}: {e}"[:300]}
    if isinstance(out, dict) and out.get("prompts") is not None:
        write(d, "prompts.json", out)
        return {"status": "done", "prompts": len(out.get("prompts") or [])}
    return {"status": "done", "returned": type(out).__name__}


def confirm(draft, by: str, mode: str, market, offer, phrases, accept=None, reject=None, note: str = "",
            finalise: bool = True) -> dict:
    """Record gate 1. Every alternative must end confirmed or rejected. Returns confirmation.json."""
    d = resolve_draft(draft)
    if not by or not str(by).strip():
        raise GateError("--by NAME is required")
    if mode not in MODES:
        raise GateError(f"--mode must be one of {', '.join(MODES)}")
    items = {"market": _yes(market), "offer": _yes(offer), "page_phrases": _yes(phrases)}
    accept, reject = _ids(accept), _ids(reject)
    both = sorted(set(accept) & set(reject))
    if both:
        raise GateError(f"accepted and rejected at the same time: {', '.join(both)}")
    alts = read(d, "alternatives.json")
    ts = now()
    if alts is not None:
        known = {a.get("offer_id") for a in alts.get("alternatives") or []}
        unknown = sorted((set(accept) | set(reject)) - known)
        if unknown:
            raise GateError(f"unknown alternative ids: {', '.join(unknown)} (known: {', '.join(sorted(known))})")
        for a in alts.get("alternatives") or []:
            aid = a.get("offer_id")
            if aid in accept or aid in reject:
                a["status"] = "confirmed" if aid in accept else "rejected"
                a["decided_by"], a["decided_at"] = by, ts
                a["decision_note"] = note or a.get("decision_note")
                a["decision_mode"] = mode
        left = [a.get("offer_id") for a in alts.get("alternatives") or [] if a.get("status") not in ("confirmed", "rejected")]
        if left:
            raise GateError("every alternative must be confirmed or rejected; still proposed: " + ", ".join(left))
        write(d, "alternatives.json", alts)
    items["alternatives"] = True
    h, hfn = alternatives_hash(alts)
    conf = {"confirmed_by": by, "confirmed_at": ts, "mode": mode, "mode_label": MODE_LABEL[mode], "items": items,
            "alternatives_hash": h, "alternatives_hash_fn": hfn,
            "alternatives_confirmed": [a.get("offer_id") for a in (alts or {}).get("alternatives") or []
                                       if a.get("status") == "confirmed"],
            "alternatives_rejected": [a.get("offer_id") for a in (alts or {}).get("alternatives") or []
                                      if a.get("status") == "rejected"],
            "note": note or None}
    if alts is None:
        conf["note"] = ((note + "; ") if note else "") + "no alternatives.json in the draft: nothing to decide"
    write(d, "confirmation.json", conf)
    if finalise and all(items.values()):
        conf["finalise_branded"] = _call_finalise_branded(d, alts, read(d, "offer.json", {}) or {})
        write(d, "confirmation.json", conf)
    return conf


def confirmation_problems(d: Path) -> list:
    conf = read(d, "confirmation.json")
    if conf is None:
        return ["нет подтверждения офферов (шаг человека 1): выполните geolab confirm"]
    out = []
    no = [k for k, v in (conf.get("items") or {}).items() if v is not True]
    if no:
        out.append("подтверждение отрицательное по пунктам: " + ", ".join(no))
    alts = read(d, "alternatives.json")
    h, _ = alternatives_hash(alts)
    if h != conf.get("alternatives_hash"):
        out.append("alternatives.json изменился после подтверждения: подтверждение устарело, выполните geolab confirm снова")
    left = [a.get("offer_id") for a in (alts or {}).get("alternatives") or [] if a.get("status") == "proposed"]
    if left:
        out.append("альтернативы ещё в статусе proposed: " + ", ".join(left))
    return out


# ------------------------------------------------------------------------------ plan

def _order_by_type(prompts: list) -> list:
    """Round-robin over question types (stable within a type), so a budget cut keeps every type."""
    groups = {}
    for p in prompts:
        groups.setdefault(question_type(p), []).append(p)
    out, i = [], 0
    while any(i < len(g) for g in groups.values()):
        for g in groups.values():
            if i < len(g):
                out.append(g[i])
        i += 1
    return out


def _avg_seconds(engine: str) -> float:
    vals = [float(r.get("seconds") or 0) for r in budget.read_runs()
            if r.get("engine") == engine and r.get("ok") and str(r.get("purpose", "")).startswith(("answer", "measure", "engine"))]
    if not vals:
        vals = [float(r.get("seconds") or 0) for r in budget.read_runs() if r.get("engine") == engine and r.get("ok")]
    if vals:
        vals.sort()
        return round(vals[len(vals) // 2], 1)
    return DEFAULT_SECONDS.get(engine, DEFAULT_SECONDS["mock"] if engine.startswith("mock") else 60.0)


def rule_of_thumb_halfwidth(n_clusters: int, reps: int, engines: int, icc: float = ICC_RULE_OF_THUMB) -> float:
    """Worst case p = 0.5: n_eff = P*m*E / (1 + (m-1)*ICC); half-width = 1.96 * sqrt(0.25 / n_eff) per engine
    uses E = 1."""
    if n_clusters <= 0:
        return None
    n_eff = n_clusters * reps * engines / (1 + (reps - 1) * icc)
    return round(1.96 * math.sqrt(0.25 / n_eff), 4)


def _precision(prompts_nb: list, engines: list, base_reps: int, pilot_mid=None, store=None) -> dict:
    clusters = sorted({p.get("paraphrase_of") or p["id"] for p in prompts_nb})
    P = len(clusters)
    out = {"nonbranded_prompts": len(prompts_nb), "clusters": P}
    if pilot_mid and store is not None:
        try:
            from .pipeline import metrics_inputs
            from .sampling import plan_main_run
            cells = [c for c in metrics_inputs(store, pilot_mid)["cells"] if c["engine"] in engines] or \
                metrics_inputs(store, pilot_mid)["cells"]
            res = plan_main_run(cells, 1, P * base_reps, reps_options=(base_reps,))
            opt = next((o for o in res["options"] if o["reps"] == base_reps), res.get("recommended"))
            out.update({"halfwidth_prompts": (opt or {}).get("expected_halfwidth"), "source": "sampling.plan_main_run",
                        "pilot_measurement": pilot_mid, "icc": res.get("icc"),
                        "halfwidth_note": f"по пилоту {pilot_mid} (ICC {res.get('icc')}): {P} кластеров промптов × "
                                          f"{base_reps} повтора на один движок, ожидаемая полуширина 95% "
                                          f"±{round(100 * ((opt or {}).get('expected_halfwidth') or 0), 1)} п.п."})
            return out
        except Exception as e:  # fall back to the rule of thumb
            out["pilot_error"] = f"{type(e).__name__}: {e}"[:200]
    hw = rule_of_thumb_halfwidth(P, base_reps, 1)
    out.update({"halfwidth_prompts": hw, "source": "rule_of_thumb",
                "halfwidth_note": ("пилота нет: правило большого пальца, худший случай p = 0,5, ICC 0,5 "
                                   f"(порядок замера SAII 12.12): n_eff = P·m/(1+(m−1)·ICC) на движок, "
                                   f"P = {P} кластеров, m = {base_reps}; полуширина 95% ≈ 1,96·√(0,25/n_eff) "
                                   f"= ±{round(100 * hw, 1) if hw else 'н/д'} п.п. на движок; при доле около "
                                   "10% интервал уже примерно вдвое")})
    return out


def content_of(plan: dict, prompts_by_id: dict) -> dict:
    """What the content hash covers (DESIGN 12.3): prompt ids and texts, engines, base reps, stability, preset."""
    return {"preset": plan["preset"], "engines": list(plan["engines"]), "base_reps": int(plan["base_reps"]),
            "stability": {"prompt_ids": list(plan["stability"]["prompt_ids"]),
                          "extra_reps": int(plan["stability"]["extra_reps"])},
            "prompts": [{"id": pid, "text": (prompts_by_id.get(pid) or {}).get("text")} for pid in plan["prompt_ids"]]}


def make_plan(draft, preset: str = "width_first", engines=None, base_reps=None, stability_prompts=None,
              stability_reps=None, budget_calls=None, pilot_measurement=None, store=None) -> dict:
    """Write plan_version.json (+ archive of the previous version) and return it. Same content -> same version."""
    d = resolve_draft(draft)
    if preset not in PRESETS:
        raise GateError(f"--preset must be one of {', '.join(PRESETS)}")
    engines = [e for e in (engines.split(",") if isinstance(engines, str) else (engines or ["claude-cli", "gemini"])) if e]
    if not engines:
        raise GateError("no engines")
    prompts = prompt_list(d)
    if not prompts:
        raise GateError(f"{d}/prompts.json has no prompts")
    by_id = {p["id"]: p for p in prompts}
    full = preset == "fedor_full"
    base_reps = int(base_reps if base_reps is not None else (FEDOR_FULL["base_reps"] if full else 2))
    K = int(stability_prompts if stability_prompts is not None else (FEDOR_FULL["stability_prompts"] if full else 3))
    M = int(stability_reps if stability_reps is not None else (FEDOR_FULL["stability_reps"] if full else 2))
    if base_reps < 1 or K < 0 or M < 0:
        raise GateError("base reps must be >= 1, stability numbers >= 0")
    ordered = _order_by_type(prompts)
    E = len(engines)

    def stab_ids(chosen):
        nb = [p for p in chosen if not is_branded(p)]
        return [p["id"] for p in _order_by_type(nb)[:K]] if M > 0 else []
    chosen = list(ordered)
    dropped = []
    if budget_calls:
        while chosen and (len(chosen) * base_reps * E + len(stab_ids(chosen)) * M * E) > int(budget_calls):
            dropped.append(chosen.pop()["id"])
    if not chosen:
        raise GateError(f"budget {budget_calls} does not fit one question at {base_reps} reps on {E} engines")
    chosen_ids = [p["id"] for p in prompts if p["id"] in {c["id"] for c in chosen}]  # draft order
    sids = stab_ids([by_id[i] for i in chosen_ids])
    calls_base = len(chosen_ids) * base_reps * E
    calls_stab = len(sids) * M * E
    secs = sum(_avg_seconds(e) * (len(chosen_ids) * base_reps + len(sids) * M) for e in engines) / PARALLEL
    nb = [by_id[i] for i in chosen_ids if not is_branded(by_id[i])]
    prec = _precision(nb, engines, base_reps, pilot_measurement, store)
    used, cap = budget.calls_used(), budget.cap()
    live = [e for e in engines if not str(e).startswith("mock")]
    cost_note = ("mock: ни одного вызова модели" if not live else
                 f"движки {', '.join(live)} идут через подписку владельца (claude -p, agy): денег не стоят, расходуют "
                 f"окно подписки; журнал вызовов сейчас {used} из лимита {cap}, после прогона до {used + calls_base + calls_stab}"
                 + ("; ВНИМАНИЕ: больше лимита, прогон остановится на лимите" if used + calls_base + calls_stab > cap else ""))
    types = {}
    for i in chosen_ids:
        types.setdefault(question_type(by_id[i]), []).append(i)
    plan = {"plan_id": None, "version": None, "preset": preset, "engines": engines, "prompt_ids": chosen_ids,
            "prompts_hash": sha256([{"id": i, "text": by_id[i].get("text")} for i in chosen_ids]),
            "base_reps": base_reps, "stability": {"prompt_ids": sids, "extra_reps": M},
            "checks": ["статус каждой попытки: answered / no_ai_block / collection_error / links_not_extracted / not_finished",
                       "доли только по базовым повторам (set = base), устойчивость по набору stability",
                       "брендовые типы (comparison, single_choice) не входят в небрендовый заголовок",
                       "факты: фраза дословно в ответе, оффер из подтверждённого списка, URL среди ссылок ответа; "
                       "спорное в review_queue.json",
                       "интервалы 95% по кластерам промптов и вердикт по полуширине max(5 п.п., p/2)"],
            "expected": {"calls_base": calls_base, "calls_stability": calls_stab, "calls_total": calls_base + calls_stab,
                         "seconds": int(round(secs)), "cost_note": cost_note,
                         "halfwidth_prompts": prec.get("halfwidth_prompts"), "halfwidth_note": prec.get("halfwidth_note"),
                         "precision": prec},
            "question_types": types,
            "branded_prompt_ids": [i for i in chosen_ids if is_branded(by_id[i])],
            "dropped_for_budget": dropped, "budget_calls": int(budget_calls) if budget_calls else None,
            "supports": [], "does_not_support": []}
    if full:
        n_need = FEDOR_FULL["types"] * FEDOR_FULL["questions_per_type"]
        plan["fedor_full_target"] = dict(FEDOR_FULL, note=(
            f"полная схема Фёдора: {FEDOR_FULL['engines']} движка × {FEDOR_FULL['types']} типов × "
            f"{FEDOR_FULL['questions_per_type']} вопросов × {FEDOR_FULL['base_reps']} повтора = 864 и "
            f"{FEDOR_FULL['engines']} × {FEDOR_FULL['stability_prompts']} × {FEDOR_FULL['stability_reps']} = 108 "
            f"(реконструкция, вопрос P11); в черновике {len(chosen_ids)} вопросов из {n_need}, движков {E} из 3"))
    hw = prec.get("halfwidth_prompts")
    plan["supports"] = [
        f"долю упоминаний и рекомендаций по каждому движку для небрендовых вопросов ({len(nb)} вопросов, "
        f"{prec.get('clusters')} кластеров) с интервалом 95%" + (f", ожидаемая полуширина около ±{round(100 * hw)} п.п." if hw else ""),
        "ответ на вопрос «назван ли оффер вместо подтверждённой альтернативы» по тем же ответам",
        (f"устойчивость: меняется ли исход «назван или нет» между повторами на {len(sids)} вопросах" if sids
         else "устойчивость не измеряется (набор пуст)"),
        "переход от каждой цифры к вопросу, ответу, фразе и ссылкам"]
    plan["does_not_support"] = [
        "выводы о потребительских приложениях (ChatGPT, приложение Gemini, AI Overviews), если движки CLI",
        "выводы о других городах, языках и формулировках, чем в плане",
        (f"различия между движками меньше примерно ±{round(100 * hw * 1.4)} п.п." if hw else "малые различия между движками"),
        "брендовые доли в одном заголовке с небрендовыми"]
    content = content_of(plan, by_id)
    plan["content_hash"] = sha256(content)
    prev = read(d, "plan_version.json")
    if prev and prev.get("content_hash") == plan["content_hash"]:
        plan["version"], plan["plan_id"], plan["created_at"] = prev["version"], prev["plan_id"], prev.get("created_at")
    else:
        if prev:
            write(d, f"plan_versions/v{prev.get('version')}.json", prev)
        plan["version"] = int((prev or {}).get("version") or 0) + 1
        plan["plan_id"] = f"plan-{d.name}-v{plan['version']}"
        plan["created_at"] = now()
    write(d, "plan_version.json", plan)
    return plan


def current_content_hash(d: Path) -> str | None:
    pv = read(d, "plan_version.json")
    if not pv:
        return None
    by_id = {p["id"]: p for p in prompt_list(d)}
    return sha256(content_of(pv, by_id))


def plan_problems(d: Path) -> list:
    pv = read(d, "plan_version.json")
    if pv is None:
        return ["нет версии плана: выполните geolab plan"]
    out = []
    missing = [i for i in pv.get("prompt_ids") or [] if i not in {p["id"] for p in prompt_list(d)}]
    if missing:
        out.append("в prompts.json нет вопросов плана: " + ", ".join(missing))
    cur = current_content_hash(d)
    if cur != pv.get("content_hash"):
        out.append("тексты вопросов изменились после версии плана: выполните geolab plan снова (новая версия)")
    return out


# ------------------------------------------------------------------------------ approve (gate 2)

def approve(draft, by: str, mode: str, note: str = "") -> dict:
    d = resolve_draft(draft)
    if not by or not str(by).strip():
        raise GateError("--by NAME is required")
    if mode not in MODES:
        raise GateError(f"--mode must be one of {', '.join(MODES)}")
    probs = plan_problems(d)
    if probs:
        raise GateError("; ".join(probs))
    pv = read(d, "plan_version.json")
    rec = {"content_hash": pv["content_hash"], "approved_by": by, "approved_at": now(), "mode": mode,
           "mode_label": MODE_LABEL[mode], "plan_id": pv.get("plan_id"), "plan_version": pv.get("version"),
           "calls_total": (pv.get("expected") or {}).get("calls_total"), "note": note or None}
    apps = read(d, "approvals.json", []) or []
    apps.append(rec)
    write(d, "approvals.json", apps)
    return rec


def approval_for(d: Path, content_hash: str):
    hits = [a for a in read(d, "approvals.json", []) or [] if a.get("content_hash") == content_hash]
    return hits[-1] if hits else None


def check_gates(draft) -> list:
    """Reader sentences; empty list = geolab run may start."""
    d = resolve_draft(draft)
    out = confirmation_problems(d) + plan_problems(d)
    pv = read(d, "plan_version.json")
    if pv and not plan_problems(d) and approval_for(d, pv.get("content_hash")) is None:
        out.append(f"версия плана {pv.get('version')} (hash {str(pv.get('content_hash'))[:12]}) не одобрена "
                   "(шаг человека 2): выполните geolab approve")
    return out


def gate_record(d: Path) -> dict:
    """What the report shows about the gates (copied into the measurement as gates.json)."""
    conf = read(d, "confirmation.json") or {}
    pv = read(d, "plan_version.json") or {}
    app = approval_for(d, pv.get("content_hash")) or {}
    auto = [x for x in (conf.get("mode"), app.get("mode")) if str(x or "").startswith("auto:")]
    return {"confirmation": {k: conf.get(k) for k in ("confirmed_by", "confirmed_at", "mode", "mode_label")},
            "approval": {k: app.get(k) for k in ("approved_by", "approved_at", "mode", "mode_label", "plan_version")},
            "plan_id": pv.get("plan_id"), "content_hash": pv.get("content_hash"),
            "auto": bool(auto),
            "label": ("подтверждено автоматически (тест)" if "auto:test" in auto else
                      "подтверждено автоматически (пакетный режим)" if auto else
                      f"офферы: {MODE_LABEL.get(conf.get('mode'), '?')} ({conf.get('confirmed_by')}); "
                      f"запуск: {MODE_LABEL.get(app.get('mode'), '?')} ({app.get('approved_by')})")}


def copy_into_measurement(d: Path, mdir: Path) -> list:
    """alternatives.json, confirmation.json, plan_version.json, approvals.json (current hash only), gates.json."""
    mdir = Path(mdir)
    done = []
    for name in ("alternatives.json", "confirmation.json", "plan_version.json"):
        if (d / name).exists():
            shutil.copyfile(d / name, mdir / name)
            done.append(name)
    pv = read(d, "plan_version.json") or {}
    apps = [a for a in read(d, "approvals.json", []) or [] if a.get("content_hash") == pv.get("content_hash")]
    atomic_write_json(mdir / "approvals.json", apps)
    atomic_write_json(mdir / "gates.json", gate_record(d))
    return done + ["approvals.json", "gates.json"]
