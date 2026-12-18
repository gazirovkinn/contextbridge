"""Experiment registry (owner: B3).

Registry(path=None, compare=None, mde=None)
  .all() .get(id) .add(exp) .save()
  .propose(offer, gaps, recs, metrics_inputs, baseline_mid) -> [exp]   at least five experiments
  .start(id, notes="")                                                   planned -> running (the change went live)
  .record_followup(id, followup_mid, comparison)                         running|planned -> measured, verdict by rule
  .close(id, notes="")                                                   measured -> closed
  .due(today=None) -> [exp]                                              running experiments whose remeasure date has come

Statistics are injected (B2): `compare` = geolab.metrics.compare, `mde` = geolab.stats.mde.
Defaults are imported lazily; tests pass fakes.

metrics_inputs (what propose reads, all optional):
  {"metrics": metrics.json, "cells": [{"prompt_id","engine","outcomes":[0|1,...]}] (non_branded mention cells),
   "intent_of": {prompt_id: intent_id}}
  A bare metrics.json is accepted too.

Round 3:
- The offer's real defects come first: data/drafts/<slug>/defects.json (SAII: the agent-readiness 403/530 and
  the Learn platform), then the identity experiment when the offer has an identity gap or declared look-alikes,
  then experiments from the recommendations, then the A/A repeat, then fallbacks up to min_count.
- Every experiment carries treated_prompt_ids (non_branded prompts of the intents the change should move; all
  of them for a site-wide change), control_prompt_ids (non_branded prompts of the other intents) and a `power`
  block from stats.planned_power (injected as `power`): runs_needed_per_side, runs_available, mde, effect,
  verdict powered | underpowered, and a text "underpowered: needs N runs per side, has M" at planning time.
- `before` is the measurement the registry is proposed from (baseline_measurement_id).
- After a follow-up the verdict is signal | noise | underpowered (stats.effect_verdict, or compare's own
  verdict when it already uses that vocabulary), with the control's movement next to it (`control_movement`);
  `verdict_legacy` keeps the round-1 words below.

Legacy verdict rule (verdict_legacy): with comparison {"diff", "ci95": [lo, hi]} and an optional control diff:
  "improved"  if lo > 0 and the control did not rise by at least as much;
  "worsened"  if hi < 0 and the control did not fall by at least as much;
  "drift"     if the effect has the same sign and size as the control's change (engine drift, not the change);
  "no_detectable_effect" otherwise.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path

from . import data_root

STATUSES = ("planned", "running", "measured", "closed")
NEXT = {"planned": {"running", "measured"}, "running": {"measured"}, "measured": {"closed", "running"}, "closed": set()}

NEW_VERDICTS = ("signal", "noise", "underpowered")
HYPOTHESISED_EFFECT = 0.10  # absolute change of the rate an experiment is planned to detect (compare's min_effect)
METRIC_FOR_GAP = {"identity": ("identity_fusion_rate", "non_branded"), "competitor_instead": ("mention_rate", "non_branded"),
                  "discovery": ("mention_rate", "non_branded"), "name": ("mention_rate", "non_branded"), "visibility": ("mention_rate", "non_branded"), "source": ("mention_rate", "non_branded"),
                  "criterion": ("mention_rate", "non_branded"), "positioning": ("win_rate", "comparison"),
                  "stale_fact": ("error_rate", "brand_probe"), "technical": ("mention_rate", "non_branded")}


def _now():
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _slug(offer: dict) -> str:
    d = (offer or {}).get("domain") or (offer or {}).get("name") or "offer"
    return re.sub(r"[^a-z0-9]+", "-", d.split(".")[0].lower()).strip("-") or "offer"


def _metric_from(metrics: dict, name: str):
    if not metrics:
        return None
    if name == "win_rate":
        return (metrics.get("comparison") or {}).get("win_rate")
    if name == "error_rate":
        return (metrics.get("accuracy") or {}).get("error_rate")
    if name in ("identity_fusion_rate", "lookalike_only_rate"):
        v = (metrics.get("overall") or {}).get(name) or ((metrics.get("identity") or {}).get("overall") or {}).get(name)
        return v if isinstance(v, dict) else None
    if name in ("past_or_na_rate", "recommendation_rate"):
        v = ((metrics.get("roles") or {}).get("overall") or {}).get(name)
        return v if isinstance(v, dict) else None
    return (metrics.get("overall") or {}).get(name)


def _competitor_mean(metrics: dict):
    comps = (metrics or {}).get("competitors") or []
    try:  # clubs are compared with clubs: institutions and parser noise out (gaps.club_competitors), look-alike in
        from .gaps import club_competitors
        clubs = club_competitors(metrics) + [c for c in comps if c.get("type") == "lookalike"]
        comps = sorted(clubs, key=lambda c: -(((c.get("mention_rate") or {}).get("value")) or 0)) or comps
    except Exception:
        pass
    vals = [((c.get("mention_rate") or {}).get("value")) for c in comps]
    vals = [v for v in vals if isinstance(v, (int, float))][:5]
    return round(sum(vals) / len(vals), 4) if vals else None


class Registry:
    def __init__(self, path=None, compare=None, mde=None, power=None, drafts_dir=None, power_prompts=None, today=None):
        self.path = Path(path) if path else data_root() / "experiments" / "registry.json"
        self._compare = compare
        self._mde = mde
        self._power = power
        self._power_prompts = power_prompts
        self._today = today
        self._drafts = Path(drafts_dir) if drafts_dir else Path(__file__).resolve().parent.parent / "data" / "drafts"
        self.data = {"experiments": []}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                self.data = {"experiments": []}
        self.data.setdefault("experiments", [])

    # -- basic
    def all(self) -> list:
        return list(self.data["experiments"])

    def get(self, eid: str):
        return next((e for e in self.data["experiments"] if e["id"] == eid), None)

    def add(self, exp: dict) -> dict:
        for k in ("id", "metric", "baseline_measurement_id", "status"):
            if k not in exp:
                raise ValueError(f"experiment without {k}")
        if exp["status"] not in STATUSES:
            raise ValueError(f"bad status {exp['status']}")
        if self.get(exp["id"]):
            raise ValueError(f"duplicate experiment id {exp['id']}")
        self.data["experiments"].append(exp)
        return exp

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        return self.path

    def _set_status(self, exp: dict, new: str):
        if new not in NEXT[exp["status"]]:
            raise ValueError(f"{exp['id']}: cannot go from {exp['status']} to {new}")
        exp["status"] = new
        exp.setdefault("history", []).append({"ts": _now(), "status": new})

    def _next_id(self, slug: str) -> str:
        """Lowest free number (D3b): ids of a fresh proposal start at 01 when earlier planned proposals were
        removed, instead of continuing after them (exp-saii-19 ... in round 1)."""
        n = 1
        while self.get(f"exp-{slug}-{n:02d}"):
            n += 1
        return f"exp-{slug}-{n:02d}"

    # -- statistics helpers
    def _mde_for(self, cells):
        fn = self._mde
        if fn is None:
            try:
                from .stats import mde as fn
            except Exception:
                fn = None
        if fn is None or not cells:
            return None, "mde not computed: no cells or geolab.stats.mde unavailable"
        try:
            return round(float(fn(cells)), 4), "geolab.stats.mde on the baseline cells"
        except Exception as e:
            return None, f"mde failed: {type(e).__name__}: {e}"[:160]

    def _prompts_for(self, cells, pw: dict, effect: float) -> dict:
        """Prompts needed per side at the measured within-prompt correlation (stats.power_prompts, D2), next to
        the answers needed. Read defensively: no function or no ICC -> keys absent, a note says why."""
        fn = self._power_prompts
        if fn is None:
            try:
                from .stats import power_prompts as fn
            except Exception:
                fn = None
        icc, reps = pw.get("icc"), pw.get("reps")
        if icc is None or reps is None:
            try:
                from .stats import variance_components
                vc = variance_components(cells or [])
                icc = vc.get("icc") if icc is None else icc
                reps = max(1, int(round(vc.get("mean_reps") or 1))) if reps is None else reps
            except Exception:
                pass
        p0 = pw.get("baseline")
        if not isinstance(p0, (int, float)) and cells:
            n = sum(len(c.get("outcomes") or []) for c in cells)
            p0 = sum(sum(c.get("outcomes") or []) for c in cells) / n if n else None
        if fn is None or not isinstance(p0, (int, float)) or icc is None or reps is None:
            return {"prompts_note": "prompts needed not computed (stats.power_prompts, baseline or ICC unavailable)"}
        p0 = min(0.999, max(0.001, float(p0)))
        p1 = min(0.999, max(0.001, p0 + effect))
        try:
            r = fn(p0, p1, icc, reps)
        except Exception as e:
            return {"prompts_note": f"power_prompts failed: {type(e).__name__}"}
        if isinstance(r, dict):
            need_p, need_a = r.get("prompts_per_side"), r.get("answers_per_side")
        else:
            need_p, need_a = r, (r * reps if isinstance(r, int) else None)
        have_p = len({c.get("prompt_id") for c in cells or []})
        return {"prompts_needed_per_side": need_p, "answers_needed_per_side": need_a, "prompts_available": have_p,
                "icc": round(float(icc), 3), "reps": reps, "p0": round(p0, 4), "p1": round(p1, 4),
                "direction": "decrease" if effect < 0 else "increase",
                "prompts_text": (f"нужно {need_p} промптов на сторону ({need_a} ответов при {reps} повторах; ICC {float(icc):.2f}, "
                                 f"{p0:.2f} → {p1:.2f}); есть {have_p} промптов. Повторы почти не помогают при высоком ICC: "
                                 "нужны новые промпты")}

    def _power_for(self, cells, effect=HYPOTHESISED_EFFECT) -> dict:
        fn = self._power
        if fn is None:
            try:
                from .stats import planned_power as fn
            except Exception:
                fn = None
        if fn is None:
            return {"runs_needed_per_side": None, "runs_available": sum(len(c.get("outcomes") or []) for c in cells or []),
                    "mde": None, "effect": effect, "verdict": "underpowered",
                    "text": "underpowered: power not computed (geolab.stats.planned_power unavailable)"}
        try:
            pw = dict(fn(cells or [], effect))
        except Exception as e:
            pw = {"runs_needed_per_side": None, "runs_available": 0, "mde": None, "effect": effect,
                  "verdict": "underpowered", "note": f"planned_power failed: {type(e).__name__}: {e}"[:160]}
        need, have = pw.get("runs_needed_per_side"), pw.get("runs_available")
        v = pw.get("verdict") if pw.get("verdict") in ("powered", "underpowered") else (
            "powered" if need is not None and have is not None and have >= need else "underpowered")
        pw["verdict"] = v
        n_txt = need if need is not None else "?"
        pw["text"] = (f"{v}: needs {n_txt} runs per side, has {have}; effect planned {effect:+.2f}"
                      + (f", MDE {pw['mde']:.3f}" if isinstance(pw.get("mde"), (int, float)) else ""))
        return pw

    def _defects(self, offer, slug):
        f = self._drafts / slug / "defects.json"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        dom = (offer or {}).get("domain") or ""
        if d.get("offer_domain") and dom and d["offer_domain"] not in dom:
            return None
        return d

    # -- propose
    def propose(self, offer, gaps, recs, metrics_inputs, baseline_mid, min_count: int = 5, save: bool = False,
                evidence=None, defects=None, effect: float = HYPOTHESISED_EFFECT) -> list:
        """defects: optional {"defects": [...], "lookalikes": [...]} (default: data/drafts/<slug>/defects.json)."""
        planned_effect = float(effect)
        mi = metrics_inputs or {}
        metrics = mi.get("metrics") if "metrics" in mi else (mi if "overall" in mi else {})
        cells = mi.get("cells") or []
        intent_of = mi.get("intent_of") or {}
        if "answers" in mi and "parsed_list" in mi:  # B2's metrics_inputs shape
            cells, intent_of = cells_from_inputs(mi)
            if not metrics:
                try:
                    from .metrics import compute_metrics
                    metrics = compute_metrics(mi["answers"], mi["parsed_list"], mi.get("prompts") or [], mi.get("jobs") or {},
                                              mi.get("offer") or offer, mi.get("entities") or {})
                except Exception:
                    metrics = {}
        gaps_by_id = {g["id"]: g for g in gaps or []}
        slug = _slug(offer)
        ctrl0 = _competitor_mean(metrics)
        proposed = []
        prompts = mi.get("prompts") or []
        if isinstance(prompts, dict):
            prompts = prompts.get("prompts", [])
        for p in prompts:
            if isinstance(p, dict) and p.get("id") and p.get("intent_id"):
                intent_of.setdefault(p["id"], p["intent_id"])
        nb_ids = sorted({c["prompt_id"] for c in cells} | {p["id"] for p in prompts if isinstance(p, dict)
                                                           and p.get("family") == "non_branded" and p.get("id")})
        intents = (mi.get("jobs") or {}).get("intents") or []
        parsed_by = {p.get("answer_id"): p for p in mi.get("parsed_list") or [] if isinstance(p, dict)}

        def groups(intent_ids, family="non_branded"):
            if family != "non_branded":
                fam_ids = sorted(p["id"] for p in prompts if isinstance(p, dict) and p.get("family") == family and p.get("id"))
                return fam_ids, []
            if not intent_ids:
                return list(nb_ids), []
            t = [p for p in nb_ids if intent_of.get(p) in intent_ids]
            return t, [p for p in nb_ids if p not in t]

        def intent_matching(words):
            """First word that matches an intent name wins, then descriptions (word order = preference)."""
            for field in ("name", "description"):
                for w in words:
                    for it in intents:
                        if w in str(it.get(field, "")).lower():
                            return [it["id"]]
            return []

        def identity_cells(treated):
            """Outcome 1 = the answer fuses the offer with a look-alike or names only the look-alike (C2's
            parsed `identity`); None when the parsed records do not carry it yet."""
            if not any("identity" in p for p in parsed_by.values()):
                return None
            out = {}
            for a in mi.get("answers") or []:
                pp = parsed_by.get(a.get("answer_id"))
                if not pp or a.get("prompt_id") not in treated or "identity" not in pp:
                    continue
                c = out.setdefault((a["prompt_id"], a.get("engine")), {"prompt_id": a["prompt_id"], "engine": a.get("engine"), "outcomes": []})
                c["outcomes"].append(1 if pp.get("identity") in ("fused_with_lookalike", "lookalike_only") else 0)
            return list(out.values())

        def past_cells(treated, gap_ids):
            past = {a for gid in gap_ids for a in (gaps_by_id.get(gid) or {}).get("answer_ids") or []}
            if not past:
                return None
            out = {}
            for a in mi.get("answers") or []:
                pp = parsed_by.get(a.get("answer_id"))
                if not pp or not pp.get("offer_mentioned") or a.get("prompt_id") not in treated:
                    continue
                c = out.setdefault((a["prompt_id"], a.get("engine")), {"prompt_id": a["prompt_id"], "engine": a.get("engine"), "outcomes": []})
                c["outcomes"].append(1 if a.get("answer_id") in past else 0)
            return list(out.values())

        def scope_cells(scope):
            if not scope.get("intent_ids") and not scope.get("engines"):
                return cells
            return [c for c in cells if (not scope.get("intent_ids") or intent_of.get(c["prompt_id"]) in scope["intent_ids"])
                    and (not scope.get("engines") or c["engine"] in scope["engines"])]

        def make(title, hypothesis, change, metric, family, gap_ids, evidence_ids, days, scope_extra=None, notes=""):
            scope = {"family": family, "intent_ids": [], "engines": []}
            for gid in gap_ids:
                sc = (gaps_by_id.get(gid) or {}).get("scope") or {}
                if sc.get("intent_id") and sc["intent_id"] not in scope["intent_ids"]:
                    scope["intent_ids"].append(sc["intent_id"])
                if sc.get("engine") and sc["engine"] not in scope["engines"]:
                    scope["engines"].append(sc["engine"])
            if scope_extra:
                scope.update(scope_extra)
            m = _metric_from(metrics, metric) or {}
            mde_val, mde_note = self._mde_for(scope_cells(scope)) if metric == "mention_rate" else (None, f"mde for {metric}: not computed by stats.mde (cells are mention outcomes)")
            treated, control = groups(scope.get("intent_ids"), family)
            pcells = [c for c in scope_cells(scope) if c["prompt_id"] in set(treated)]
            power_note = "on the baseline mention cells of the treated prompts"
            if metric == "past_or_na_rate":
                pc = [c for c in (past_cells(set(treated), gap_ids) or [])
                      if not scope.get("engines") or c["engine"] in scope["engines"]]
                if pc:
                    pcells, power_note = pc, ("on the answers that name the offer: outcome 1 = the answer calls it past "
                                              "or not applicable (facts.json role or the judge's statements)")
            elif metric.startswith("identity") or metric == "lookalike_only_rate":
                ic = identity_cells(set(treated))
                if ic:
                    pcells, power_note = ic, "on the baseline identity cells (fused or look-alike only) of the treated prompts"
                else:
                    power_note = "identity outcomes not in the parsed records yet: computed on the mention cells of the treated prompts"
            eff = -abs(planned_effect) if metric.startswith("identity") or metric in ("lookalike_only_rate", "error_rate", "past_or_na_rate") else planned_effect
            pw = self._power_for(pcells, eff)
            pw["computed"] = power_note
            pw.update(self._prompts_for(pcells, pw, eff))
            if pw.get("prompts_needed_per_side") is not None:
                pw["text"] += f"; prompts: needs {pw['prompts_needed_per_side']} per side, has {pw['prompts_available']}"
            exp = {"id": self._next_id(slug), "offer_url": (offer or {}).get("url", ""), "title": title,
                   "hypothesis": hypothesis, "change": change, "metric": metric, "scope": scope,
                   "baseline_measurement_id": baseline_mid or "",
                   "baseline": {"value": m.get("value"), "ci95": m.get("ci95"), "n": m.get("n")},
                   "mde": mde_val, "mde_note": mde_note, "followup_measurement_id": None, "followup": None,
                   "control": {"metric": "competitors_mean_mention_rate", "baseline": ctrl0, "followup": None},
                   "status": "planned", "verdict": None, "evidence_ids": evidence_ids, "gap_ids": gap_ids,
                   "created_at": _now(), "remeasure_after_days": days, "notes": notes,
                   "treated_prompt_ids": treated, "control_prompt_ids": control,
                   "control_note": ("контроль: промпты других интентов, которых изменение не касается, и средняя доля "
                                    "упоминаний конкурентов" if control else
                                    "контрольных промптов нет: изменение касается сайта целиком. Вместо контроля — средняя доля "
                                    "упоминаний конкурентов" + (f" (сейчас {ctrl0:.2f})" if isinstance(ctrl0, (int, float)) else "")
                                    + " и повтор A/A без изменений; это слабее настоящего контроля"),
                   "has_control_prompts": bool(control),
                   "power": pw,
                   "before": {"measurement_id": baseline_mid or "",
                              "note": "«до» — замер, из которого предложен реестр; эффекты требуют дней, хакатон 18.12"}}
            if scope_extra and scope_extra.get("_extra"):
                exp.update(scope_extra.pop("_extra"))
                scope.pop("_extra", None)
            self.add(exp)
            proposed.append(exp)
            return exp

        from .gaps import names
        name = names(offer)["gen"]  # «SAII» or "вашего бренда": reads correctly after "для" and "на сайте"
        if evidence is None:
            from .evidence import load_evidence
            evidence = load_evidence()
        from .evidence import by_id as _by_id, by_number as _by_number
        _num, _ids = _by_number(evidence or []), _by_id(evidence or [])

        def ev_ids(refs):
            out = []
            for e in refs or []:
                it = _ids.get("paper-" + e[6:]) if isinstance(e, str) and e.startswith("paper:") else _num.get(e)
                if it:
                    out.append(it["id"])
            return out

        dd = defects if defects is not None else self._defects(offer, slug)
        for d in (dd or {}).get("defects") or []:
            iids = list((d.get("scope") or {}).get("intent_ids") or []) or intent_matching(d.get("scope_intent_match") or [])
            make(d.get("title", d.get("key", "defect"))[:120], d.get("hypothesis", ""), d.get("change", ""),
                 d.get("metric", "mention_rate"), d.get("family", "non_branded"), [], ev_ids(d.get("evidence")),
                 d.get("days", 14), scope_extra={"intent_ids": iids, "engines": list((d.get("scope") or {}).get("engines") or []),
                                                 "_extra": {"defect": {"key": d.get("key"), "observed": d.get("observed", ""),
                                                                       "status_of_fact": d.get("status_of_fact", ""),
                                                                       "url": d.get("url", "")}}},
                 notes="реальный дефект, названный командой")
        id_gaps = [g for g in gaps or [] if g.get("kind") == "identity"]
        looks = list((offer or {}).get("lookalikes") or []) or list((dd or {}).get("lookalikes") or [])
        if id_gaps or looks:
            club = intent_matching(["club", "communit", "verein", "group", "клуб"]) or ([intents[0]["id"]] if intents else [])
            lk = (id_gaps[0].get("identity") or {}).get("lookalike") if id_gaps else None
            lk = lk or (looks[0] if looks else "похожая организация")
            id_rec = next((r for r in recs or [] if r.get("tactic_key") == "identity_disambiguation"), {})
            make(f"Разделить {name} и «{lk}» в ответах ИИ (identity)",
                 f"Если {name} будет называться одинаково на сайте и на сторонних страницах, которые цитируют движки, и "
                 f"получит разметку Organization с alternateName и sameAs, то доля ответов, где {name} смешан с «{lk}» "
                 f"(identity_fusion_rate), снизится на вопросах о поиске клуба (план: снижение на 0,10); доля ответов, где "
                 f"назван только «{lk}», — вторичная метрика (это победа конкурента, а не путаница); на других интентах "
                 "изменений не ждём",
                 id_rec.get("action") or "одинаковые факты об организации на сайте и на цитируемых сторонних страницах; "
                                         "Organization с alternateName и sameAs",
                 "identity_fusion_rate", "non_branded", [g["id"] for g in id_gaps],
                 list(id_rec.get("evidence_ids") or ev_ids([3, 6, 8])), 21,
                 scope_extra={"intent_ids": club, "_extra": {"secondary_metrics": ["lookalike_only_rate"],
                                                             "lookalikes": looks}},
                 notes="собственный эксперимент: ни один опубликованный эксперимент не проверял разведение двух "
                       "похожих организаций")
        for r in sorted([r for r in recs or [] if r.get("kind") in ("do", "test")
                         and r.get("tactic_key") != "identity_disambiguation"], key=lambda r: r.get("priority", 99)):
            kinds = [gaps_by_id[g]["kind"] for g in r.get("gap_ids") or [] if g in gaps_by_id]
            own_page = any((gaps_by_id.get(g) or {}).get("source_of_error") == "own_page" for g in r.get("gap_ids") or [])
            metric, family = ("past_or_na_rate", "non_branded") if own_page else \
                METRIC_FOR_GAP.get(kinds[0] if kinds else "visibility", ("mention_rate", "non_branded"))
            effect = "снизится" if metric in ("error_rate", "past_or_na_rate") else "вырастет"
            hyp = (f"Если {r['action'][0].lower() + r['action'][1:]}, то {metric} ({family}) для {name} {effect} "
                   f"не меньше чем на MDE за {r.get('remeasure_after_days', 14)} дней, а средняя доля упоминаний "
                   f"конкурентов (контроль) не сдвинется так же")
            sx = None
            if own_page:
                engs = sorted({e for g in r.get("gap_ids") or [] for e in ((gaps_by_id.get(g) or {}).get("scope") or {}).get("engines") or []})
                sx = {"engines": engs} if engs else None
            make(r["action"][:90], hyp, r["action"], metric, family, list(r.get("gap_ids") or []),
                 list(r.get("evidence_ids") or []), r.get("remeasure_after_days", 14), scope_extra=sx,
                 notes=f"из рекомендации {r.get('id')} ({r.get('kind')})")
        # A/A drift control: always proposed, it is what makes the other verdicts interpretable
        make("Повтор без изменений (A/A, дрейф движков)",
             f"Без изменений на сайте {name} доля упоминаний не сдвинется сильнее, чем позволяет MDE; "
             "если сдвинется, это дрейф движков, и выводы других экспериментов надо делать с поправкой",
             "ничего не менять; повторить тот же замер (те же промпты, движки, число повторов)",
             "mention_rate", "non_branded", [], [], 14,
             notes="контроль качества метода: OtterlyAI №26 показал рост нетронутой страницы на 60% за две недели")
        fallback = [
            ("footer_facts", "Факты в футере", "добавить в футер одно-два фактических предложения о предложении", [3]),
            ("directories", "Каталоги", "внести предложение в 3 профильных каталога", [6]),
            ("listicles", "Подборки", "добиться упоминания в 2 подборках «лучшие ... в городе»", [7]),
            ("schema", "Разметка JSON-LD", "добавить JSON-LD Organization/LocalBusiness и Offer", [8]),
            ("feature_pages", "Страницы сценариев", "отдельная страница под главный интент", [41]),
        ]
        have_keys = {r.get("tactic_key") for r in recs or []}
        num = _num
        for key, title, change, nums in fallback:
            if len(proposed) >= min_count:
                break
            if key in have_keys:
                continue
            make(title, f"Если {change}, то mention_rate (non_branded) для {name} вырастет не меньше чем на MDE за 28 дней",
                 change, "mention_rate", "non_branded", [], [num[n]["id"] for n in nums if n in num], 28,
                 notes="резервный эксперимент: рекомендаций меньше пяти")
        today = self._today or _dt.date.today()
        if isinstance(today, _dt.datetime):
            today = today.date()
        for e in proposed:
            e["feasible_before"] = feasible_before(e, today)
        mark_separability(proposed)
        if save:
            self.save()
        return proposed

    # -- lifecycle
    def start(self, eid: str, notes: str = "") -> dict:
        exp = self.get(eid)
        if not exp:
            raise KeyError(eid)
        self._set_status(exp, "running")
        exp["started_at"] = _now()
        if notes:
            exp["notes"] = (exp.get("notes", "") + " | " + notes).strip(" |")
        return exp

    def record_followup(self, eid: str, followup_mid: str, comparison: dict) -> dict:
        """comparison: output of geolab.metrics.compare (expects "diff" and "ci95"/"diff_ci95", optional "b" metric,
        optional "control": {"baseline", "followup"} or "control_diff")."""
        exp = self.get(eid)
        if not exp:
            raise KeyError(eid)
        if exp["status"] not in ("planned", "running"):
            raise ValueError(f"{eid}: follow-up only for planned/running, not {exp['status']}")
        self._set_status(exp, "measured")
        c = comparison or {}
        b = c.get("b") or c.get("followup") or {}
        exp["followup_measurement_id"] = followup_mid
        exp["followup"] = {"value": b.get("value"), "ci95": b.get("ci95"), "n": b.get("n"),
                           "diff": c.get("diff"), "diff_ci95": c.get("ci95") or c.get("diff_ci95")}
        ctrl = c.get("control") or {}
        if "followup" in ctrl:
            exp["control"]["followup"] = ctrl["followup"]
        if ctrl.get("baseline") is not None:
            exp["control"]["baseline_compare"] = ctrl["baseline"]
        control_diff = c.get("control_diff", ctrl.get("diff"))
        if control_diff is None and exp["control"].get("baseline") is not None and exp["control"].get("followup") is not None:
            control_diff = exp["control"]["followup"] - exp["control"]["baseline"]
        legacy = verdict_rule(c.get("diff"), exp["followup"]["diff_ci95"], control_diff, exp.get("mde"))
        exp["verdict_legacy"] = legacy
        did = c.get("did") or {}
        cp = c.get("control_prompts") or {}
        effect = did.get("diff", c.get("diff")) if did else c.get("diff")
        eci = did.get("ci95") if did else (c.get("ci95") or c.get("diff_ci95"))
        cp_diff = cp.get("diff") if cp else None
        exp["control_movement"] = {"control_prompts_diff": cp_diff, "competitors_diff": control_diff,
                                   "text": "контроль: " + "; ".join(x for x in (
                                       (f"контрольные промпты {cp_diff:+.3f}" if isinstance(cp_diff, (int, float)) else ""),
                                       (f"конкуренты {control_diff:+.3f}" if isinstance(control_diff, (int, float)) else "")) if x)
                                           or "контроль: движение не измерено"}
        if c.get("verdict") in NEW_VERDICTS:
            v, why = c["verdict"], c.get("verdict_reason") or c.get("verdict_why") or "по сравнению geolab.metrics.compare"
        else:
            floor = abs(cp_diff) if isinstance(cp_diff, (int, float)) else control_diff
            try:
                from .stats import effect_verdict
                v, why = effect_verdict(effect, eci, noise_floor=floor, n_prompts=c.get("n_prompts"),
                                        mde_value=c.get("mde", exp.get("mde")))
            except Exception:
                v = {"improved": "signal", "worsened": "signal"}.get(legacy, "noise")
                why = f"по правилу round 1: {legacy}"
        if v != "signal" and (exp.get("power") or {}).get("verdict") == "underpowered":
            v, why = "underpowered", f"{why}; при планировании: {(exp.get('power') or {}).get('text', '')}"
        exp["verdict"] = v
        exp["verdict_reason"] = why
        exp["verdict_text"] = f"{v} ({exp['control_movement']['text']})"
        exp["measured_at"] = _now()
        return exp

    def close(self, eid: str, notes: str = "") -> dict:
        exp = self.get(eid)
        if not exp:
            raise KeyError(eid)
        self._set_status(exp, "closed")
        if notes:
            exp["notes"] = (exp.get("notes", "") + " | " + notes).strip(" |")
        return exp

    def due(self, today=None) -> list:
        today = today or _dt.datetime.now(_dt.timezone.utc)
        out = []
        for e in self.data["experiments"]:
            if e["status"] != "running" or not e.get("started_at"):
                continue
            start = _dt.datetime.fromisoformat(e["started_at"])
            if today >= start + _dt.timedelta(days=e.get("remeasure_after_days", 14)):
                out.append(e)
        return out

    def compare(self, inputs_a, inputs_b, metric="mention_rate", scope=None) -> dict:
        fn = self._compare
        if fn is None:
            from .metrics import compare as fn
        return fn(inputs_a, inputs_b, metric=metric, scope=scope)


DEADLINE = "2026-12-18"  # Grok Build Hackathon Vienna
SITE_EFFECT_DAYS = (14, 28)


def is_aa(exp: dict) -> bool:
    return "A/A" in (exp.get("title") or "") or exp.get("kind") == "aa"


def feasible_before(exp: dict, today, deadline: str = DEADLINE) -> dict:
    """Date logic: an A/A repeat (and taking the baseline) can be read out the day it is run; a site change needs
    its effect window (remeasure_after_days, at least 14 days; 14 to 28 by OtterlyAI's timings) after it went
    live. feasible = earliest readout <= deadline."""
    import datetime as dt
    dl = dt.date.fromisoformat(deadline)
    start = today
    if exp.get("started_at"):
        try:
            start = dt.date.fromisoformat(str(exp["started_at"])[:10])
        except ValueError:
            pass
    if is_aa(exp):
        ready = start
        sentence = (f"До {dl.strftime('%d.%m')} выполнимо: повтор без изменений можно снять в любой день, ответ — в тот же "
                    "день (вместе со снятием базы это единственное, что реально до хакатона)")
    else:
        days = max(SITE_EFFECT_DAYS[0], int(exp.get("remeasure_after_days") or SITE_EFFECT_DAYS[0]))
        ready = start + dt.timedelta(days=days)
        sentence = (f"До {dl.strftime('%d.%m')} не выполнимо: эффект изменений сайта ожидается через "
                    f"{SITE_EFFECT_DAYS[0]}–{SITE_EFFECT_DAYS[1]} дней; если изменение выйдет {start.strftime('%d.%m')}, "
                    f"повторный замер не раньше {ready.strftime('%d.%m.%Y')}. До хакатона реально только повтор A/A и снятие базы")
        if ready <= dl:
            sentence = f"До {dl.strftime('%d.%m')} выполнимо: повторный замер возможен {ready.strftime('%d.%m.%Y')}"
    return {"deadline": deadline, "feasible": ready <= dl, "earliest_readout": ready.isoformat(), "sentence": sentence}


def mark_separability(exps: list) -> list:
    """Experiments that change things in the same window on overlapping prompts cannot be told apart: each gets
    separable false and the ids it is confounded with. The A/A repeat is never a change."""
    changes = [e for e in exps if not is_aa(e)]
    for e in exps:
        if is_aa(e):
            e["separable"] = True
            e["separability_note"] = "повтор без изменений: ничего не меняет, с другими не смешивается"
            continue
        te = set(e.get("treated_prompt_ids") or [])
        conf = [o["id"] for o in changes if o is not e and (not te or not o.get("treated_prompt_ids")
                                                            or te & set(o.get("treated_prompt_ids") or []))]
        e["separable"] = not conf
        e["confounded_with"] = conf
        e["separability_note"] = ("отделимо: другие изменения не касаются этих промптов" if not conf else
                                  "не отделимо, если внедрять одновременно с " + ", ".join(conf) +
                                  ": изменения задевают те же промпты, эффект одного не отличить от другого; "
                                  "внедрять по очереди или считать общий эффект пакета")
    return exps


def cells_from_inputs(mi: dict, family: str = "non_branded"):
    """Mention cells [{"prompt_id","engine","outcomes"}] and {prompt_id: intent_id} from
    {"answers","parsed_list","prompts"} (B2's metrics_inputs)."""
    prompts = mi.get("prompts") or []
    if isinstance(prompts, dict):
        prompts = prompts.get("prompts", [])
    fam = {p["id"]: p.get("family") for p in prompts}
    intent_of = {p["id"]: p.get("intent_id") for p in prompts}
    parsed = {p["answer_id"]: p for p in mi.get("parsed_list") or []}
    cells = {}
    for a in mi.get("answers") or []:
        if not a.get("ok", True) or fam.get(a.get("prompt_id"), "non_branded") != family:
            continue
        p = parsed.get(a.get("answer_id"))
        if p is None:
            continue
        c = cells.setdefault((a["prompt_id"], a["engine"]), {"prompt_id": a["prompt_id"], "engine": a["engine"], "outcomes": []})
        c["outcomes"].append(1 if p.get("offer_mentioned") else 0)
    return list(cells.values()), intent_of


def verdict_rule(diff, ci, control_diff, mde=None) -> str:
    if diff is None or not ci or ci[0] is None or ci[1] is None:
        return "no_detectable_effect"
    lo, hi = ci
    if control_diff is not None and diff != 0 and (control_diff * diff) > 0 and abs(control_diff) >= 0.75 * abs(diff):
        return "drift"
    if lo > 0:
        return "improved"
    if hi < 0:
        return "worsened"
    return "no_detectable_effect"
