"""Command line (DESIGN.md section 9).

python3 -m geolab demo
python3 -m geolab audit <url> --engines claude-cli,gemini --budget 80 [--mock]
python3 -m geolab analyse <measurement_id>
python3 -m geolab trace <measurement_id> <metric> [--engine E] [--intent I]
python3 -m geolab experiments list|propose|remeasure [<exp_id>] [--budget N]
python3 -m geolab readiness <url>
python3 -m geolab calls                       # model calls used / cap
verifiable measurement (Fedor's schema, DESIGN 12.9):
python3 -m geolab alternatives|confirm|plan|approve|run <draft>; python3 -m geolab facts <measurement_id>
product path: python3 -m geolab new <url> [--name N] [--market M] [--languages de,en] [--search claude-cli-websearch|manual
--urls U1,U2]; status <draft>; report <draft-or-measurement>; add-engine <measurement_id> --engine NAME [--reps N] [--questions headline|all] [--yes]
"""
from __future__ import annotations

import argparse
import json
import sys

from . import budget
from .store import Store

DEMO_DOMAIN = "saii.at"


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def _short(text: str, n: int = 160) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


# ------------------------------------------------------------------------------ demo

def find_demo_measurement(store: Store, require: str = "report.json"):
    """Real SAII measurement first, else the newest mock measurement with a report."""
    mid = store.latest_for_domain(DEMO_DOMAIN, require=require) or store.latest_for_domain(DEMO_DOMAIN)
    if mid:
        return mid, False
    mocks = [m for m in store.list_measurements()
             if any(str(e).startswith("mock") for e in (store.read_json(m, "plan", {}) or {}).get("engines", []))]
    with_report = [m for m in mocks if store.path(m, require).exists()]
    pick = (with_report or mocks)
    return (max(pick, key=lambda m: (Store._stamp(m), m)), True) if pick else (None, True)


def headline_lines(rep: dict) -> list:
    sc = rep.get("scores") or {}
    ci = sc.get("ci95") or {}
    full = rep.get("full") or {}
    mr = ((full.get("metrics") or {}).get("overall") or {})

    def f(v, pct=True):
        if v is None:
            return "н/д"
        return f"{v * 100:.1f}%" if pct else f"{v:.2f}"

    def iv(m, key="ci95", pct=True):
        c = (m or {}).get(key)
        return f"[{f(c[0], pct)}; {f(c[1], pct)}]" if isinstance(c, list) and len(c) == 2 and None not in c else "н/д"
    lines = [f"{rep['offer'].get('name')} ({rep['offer'].get('url')}), движки: {', '.join(rep.get('engines') or [])}, "
             f"промптов {rep['sample']['prompts']}, ответов {rep['sample']['runs']}"]
    for key, label, pct in (("mention_rate", "доля упоминаний", True), ("top3_rate", "доля топ-3", True),
                            ("avg_position", "средняя позиция", False), ("share_of_voice", "доля голоса", True),
                            ("sentiment", "тональность", False)):
        m = mr.get(key) or {}
        lines.append(f"  {label}: {f(sc.get(key), pct)}  95% по промптам {iv(m, 'ci95', pct)}"
                     f"  по повторам {iv(m, 'ci95_runs', pct)}")
    gh = full.get("geohealth") or {}
    if gh.get("score") is not None:
        lines.append(f"  GeoHealth v0: {gh.get('score')}")
    hl = rep.get("headline") or {}
    names = {"mention_rate": "доля упоминаний", "first_place_rate": "доля первых мест", "top3_rate": "доля топ-3",
             "identity_fusion_rate": "слияние с двойником", "lookalike_only_rate": "только двойник"}
    if hl.get("by_engine"):
        lines.append("  по движкам (95% по промптам; вердикт):")
    for e, row in (hl.get("by_engine") or {}).items():
        for k in ("mention_rate", "first_place_rate", "identity_fusion_rate", "lookalike_only_rate"):
            m = row.get(k)
            if not m:
                continue
            lines.append(f"    {e:<11} {names[k]}: {f(m.get('value'))} {iv(m)}  n={m.get('n')}"
                         f"  вердикт: {m.get('verdict') or 'н/д'}")
    for d in hl.get("engine_difference") or []:
        c = d.get("ci95") or [None, None]
        lines.append(f"  разница {d.get('engine_b')} - {d.get('engine_a')} ({d.get('metric')}): "
                     f"{f(d.get('diff'))} [{f(c[0])}; {f(c[1])}]  вердикт: {d.get('verdict')}")
    return lines


def cmd_demo(args, store):
    from . import pipeline
    from .report import build_report
    if getattr(args, "measurement", None):
        if not store.exists(args.measurement):
            raise FileNotFoundError(args.measurement)
        mid, is_mock = args.measurement, False
    else:
        mid, is_mock = find_demo_measurement(store)
    if mid is None:
        print("[demo] no SAII measurement yet: running a mock measurement (no model calls)", file=sys.stderr)
        mid = pipeline.audit("https://hivedesk.example/", ["mock"], args.budget, mock=True, store=store)
    if not is_mock and store.path(mid, "report.json").exists():
        rep = build_report(store, mid)  # files only: no model calls, judge/entities results kept
        rep = pipeline.verifiable_public(store, mid, rep)  # gated measurements only; SAII unchanged
    else:
        rep = pipeline.analyse(mid, store=store, llm=None, write_html=False,
                               extra_caveats=["demo: нет реального замера SAII, показан mock-замер"] if is_mock else None)
    html = pipeline.render_dashboard(store, mid, rep)
    if is_mock:
        print("[demo] no real saii.at measurement on disk: showing a MOCK measurement (fictional world, not a "
              "measurement)")
    print(f"measurement: {mid}{'  (mock fallback)' if is_mock else ''}")
    print(f"report.json: {store.path(mid, 'report.json')}")
    print(f"report.html: {html if html else 'not rendered'}")
    print(headline_text(rep))
    v = ((rep.get("full") or {}).get("metrics") or {}).get("verifiable") or {}
    if v.get("headline_sentences"):
        print("\nПроверяемый замер:")
        for line in [(v.get("funnel") or {}).get("sentence")] + list(v["headline_sentences"]) + \
                [v.get("verdict_summary"), (v.get("gates") or {}).get("sentence")]:
            if line:
                print(line)
    return 0


def headline_text(rep: dict) -> str:
    """D4b's report.render_headline_text (per engine: named k of n, recommended k of n, intervals; GeoHealth not
    in the headline) when it is on disk; else the old lines."""
    try:
        from . import report as report_mod
        fn = getattr(report_mod, "render_headline_text", None)
        if fn is not None:
            txt = fn(rep)
            if txt:
                return txt
    except Exception as e:
        print(f"[demo] render_headline_text failed ({type(e).__name__}); old headline shown", file=sys.stderr)
    return "\n".join(headline_lines(rep))


# ------------------------------------------------------------------------------ verifiable measurement

def _next(cmd: str):
    print(f"дальше: {cmd}")


def cmd_new(args, store):
    """Stages 1-3 for a URL into a draft; gates stay with a person."""
    from . import pipeline
    fetch, llm = None, None
    urls = [u for u in (args.urls or "").split(",") if u]
    if args.mock:  # fictional pages for the alternatives' URLs (mock demo; nothing is fetched)
        pages = {}
        for u in urls:
            nm = pipeline.normalise_domain(u).split(".")[0].replace("-", " ").title()
            pages[u] = (f"<html><head><title>{nm}</title></head><body><h1>{nm}</h1><p>{nm}: Arbeitsplatz für bis zu 6 Personen, 25 EUR pro Stunde, "
                        f"mit WLAN in 1010 Wien, stundenweise buchbar.</p></body></html>")
        fetch = pipeline.mock_fetch_factory(extra_pages=pages)
        if args.search != "manual":
            args.search = "manual"
    elif not args.no_llm:
        llm = pipeline.helper_llm(args.max_calls)
    if args.search == "manual" and not urls and not args.mock:
        print("--search manual needs --urls URL1,URL2", file=sys.stderr)
        return 2
    d, s = pipeline.new_draft(args.url, name=args.name, market=args.market, languages=args.languages,
                              search=args.search, urls=urls, llm=llm, fetch=fetch, slug=args.slug,
                              max_alt_calls=args.alt_calls)
    print(f"черновик: {d}")
    print(f"оффер: {s['offer']}  ({s['url']} -> {s['final_url']})  рынок: {s['market'] or 'н/д'}")
    print(f"этап 1: фраз страницы {s['page_phrases']}, критериев {s['criteria']}, работ {s['jobs']}, интентов {s['intents']}")
    print(f"этап 2: альтернатив предложено {len(s['alternatives'])} (все ждут решения человека)")
    for a in s["alternatives"]:
        print(f"  [{a['offer_id']}] {a['name']}  {a['url']}  ({a['status']})")
    print(f"этап 3: вопросов {s['questions']} (с брендом {s['branded_questions']}): "
          + ", ".join(f"{k} {v}" for k, v in sorted(s["questions_by_type"].items())))
    for n in s.get("notes") or []:
        print(f"  заметка: {n}")
    _next(f"python3 -m geolab confirm {d.name}   (страница review.html: рынок, оффер, фразы, альтернативы)")
    return 0


def cmd_status(args, store):
    from . import pipeline
    st = pipeline.draft_status(args.draft, store=store)
    if args.json:
        _print(st)
        return 0
    print(f"черновик {st['draft']}: {st['offer']} ({st['url']})")
    print(f"  этапы 1-3: фраз {st['page_phrases']}, альтернатив {len(st['alternatives'])}, вопросов {st['questions']}")
    g1 = st["gate1_confirmation"]
    print(f"  шаг человека 1 (подтверждение): {'закрыт' if g1 == 'closed' else 'открыт'}"
          + (f" ({st['confirmation']['confirmed_by']}, {st['confirmation']['mode']})" if st.get("confirmation") else "")
          + (f"; не решены: {', '.join(st['alternatives_open'])}" if st["alternatives_open"] else ""))
    pl = st.get("plan")
    print("  план: " + (f"версия {pl['version']}, hash {pl['hash']}, вызовов {pl['calls']}"
                        + (f"; проблемы: {'; '.join(pl['problems'])}" if pl["problems"] else "") if pl else "нет"))
    print(f"  шаг человека 2 (одобрение плана): {'закрыт' if st['gate2_approval'] == 'closed' else 'открыт'}")
    print(f"  замер: {st['measurement_id'] or 'нет'}")
    q = st.get("queue")
    if q:
        print(f"  воронка: запланировано {q['planned']}, получено {q['answered']}, без блока ИИ {q['no_ai_block']}, "
              f"ошибок сбора {q['collection_error']}, ссылки не извлечены {q['links_not_extracted']}, "
              f"не завершено {q['not_finished']}")
        for e, c in sorted((q.get("by_engine") or {}).items()):
            print(f"    {e}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
    if st.get("facts"):
        print(f"  факты: размечено ответов {st['facts']['answers_labelled']}, фактов {st['facts']['facts']}")
    if st.get("report"):
        print(f"  отчёт: {st['report']}")
    _next(st["next"])
    return 0


def cmd_report(args, store):
    from . import pipeline
    llm = pipeline.helper_llm(args.helper_calls) if args.llm else None
    try:
        mid, rep, html = pipeline.report_step(args.target, store=store, llm=llm, facts_max_calls=args.facts_calls,
                                              reuse_model_work=args.reuse_model_work, redo_facts=args.redo_facts)
    except pipeline.QueueUnfinished as e:
        print(f"report refused: {e}", file=sys.stderr)
        _next(e.next_cmd)
        return 6
    print(f"замер: {mid}")
    print(f"отчёт: {html or store.path(mid, 'report.json')}")
    print(headline_text(rep))
    _next(f"python3 -m geolab add-engine {mid} --engine NAME   (тот же набор вопросов на новом движке)")
    return 0


def add_engine_count_lines(info) -> list:
    """The count lines of `geolab add-engine` (also used by tests and docs)."""
    lines = [f"{info['measurement_id']}: движок {info['engine']}, вопросы {info["questions"]} ({info["scope"]}): "
             f"вопросов {info['prompts']} x повторов {info['reps']} = {info['attempts']} попыток; "
             f"вызовов будет сделано: {info['calls_to_make']}"]
    if info.get("skipped"):
        lines.append("пропущены вопросы без текста: " + ", ".join(f"{x['id']} ({x['reason']})" for x in info["skipped"]))
    lines.append(f"runs.jsonl сейчас: {info['runs_lines']} строк; лимит {info['cap']}; после волны "
                 f"{info['runs_lines'] + info['calls_to_make']}: " + ("помещается" if info["fits"] else "НЕ помещается"))
    if info.get("mock_only_note"):
        lines.append(f"внимание: {info['mock_only_note']}")
    return lines


def cmd_add_engine(args, store):
    from . import pipeline
    qs = getattr(args, "questions", None) or "headline"
    try:
        info = pipeline.add_engine(store, args.measurement_id, args.engine, reps=args.reps, yes=False, questions=qs)
    except pipeline.AddEngineRefused as e:
        print(f"отказ: {e}", file=sys.stderr)
        return 7
    for line in add_engine_count_lines(info):
        print(line)
    tail = (f" --reps {args.reps}" if args.reps else "") + (f" --questions {qs}" if qs != "headline" else "")
    if info["calls_to_make"] == 0:
        print("все попытки этого движка уже завершены")
        _next(f"python3 -m geolab report {args.measurement_id}")
        return 0
    if not args.yes:
        print("ничего не вызвано: повторите с --yes, чтобы начать (повторный запуск продолжает волну)")
        _next(f"python3 -m geolab add-engine {args.measurement_id} --engine {args.engine}{tail} --yes")
        return 0
    if not info["fits"]:
        print(f"отказ: {info['calls_to_make']} вызовов не помещаются под лимит {info['cap']} "
              f"(в runs.jsonl уже {info['runs_lines']}); ничего не вызвано", file=sys.stderr)
        _next(f"python3 -m geolab add-engine {args.measurement_id} --engine {args.engine} --reps 1   (меньше вызовов)")
        return 7
    if info.get("preflight"):
        print(f"отказ, ничего не записано: {info['preflight']}", file=sys.stderr)
        _next(f"python3 -m geolab report {args.measurement_id} --reuse-model-work   (отчёт по прежним движкам)")
        return 7
    try:
        info = pipeline.add_engine(store, args.measurement_id, args.engine, reps=args.reps, yes=True, questions=qs)
    except pipeline.AddEngineRefused as e:
        print(f"отказ: {e}", file=sys.stderr)
        _next(f"python3 -m geolab report {args.measurement_id} --reuse-model-work")
        return 7
    c = info.get("counts") or {}
    e = (c.get("by_engine") or {}).get(args.engine, {})
    print(f"волна {args.engine}: " + ", ".join(f"{k} {v}" for k, v in e.items()) + f"; {info.get('stop_reason_text')}")
    if e.get("not_finished") or e.get("collection_error"):
        _next(f"python3 -m geolab add-engine {args.measurement_id} --engine {args.engine}{tail} --yes   (продолжить)")
    else:
        _next(f"python3 -m geolab report {args.measurement_id} --reuse-model-work")
    return 0


def resolve_preview(store, mid, fact_id, decision, role=None) -> dict:
    """What a person's decision changes for the next no-model rebuild (nothing written): the (answer, offer) cell of
    facts.per_answer before and after, and whether the answer is in the headline (non-branded, base, main slice).
    Raises KeyError (unknown fact id) or ValueError (not in the review queue, or already decided)."""
    import copy
    from . import facts as F
    from .metrics import is_branded
    doc = F.load(store.mdir(mid))
    if not doc:
        raise FileNotFoundError(f"no facts.json in {mid}")
    fact = next((f for f in doc["facts"] if f.get("fact_id") == fact_id), None)
    if fact is None:
        raise KeyError(fact_id)
    queue = F.load_queue(store.mdir(mid))
    item = next((x for x in queue if x.get("fact_id") == fact_id), None)
    if (fact.get("validation") or {}).get("status") != "disputed" and item is None:
        raise ValueError(f"{fact_id} is valid and not in the review queue: nothing to decide")
    if (item or {}).get("status") not in (None, "open") or (fact.get("validation") or {}).get("resolution"):
        r = (item or {}).get("resolution") or (fact.get("validation") or {}).get("resolution") or {}
        raise ValueError(f"{fact_id} is already decided: {r.get('decision')} by {r.get('by')} at {r.get('at')}")
    aid, oid = fact.get("answer_id"), fact.get("offer_id", "offer")
    before = (doc.get("per_answer") or {}).get(aid, {}).get(oid)
    facts2 = copy.deepcopy(doc["facts"])
    f2 = next(f for f in facts2 if f.get("fact_id") == fact_id)
    res = {"decision": decision}
    if role:
        res["corrections"] = {"role": role}
    f2.setdefault("validation", {})["resolution"] = res
    after = F.per_answer_from_facts(facts2, doc.get("answers_labelled")).get(aid, {}).get(oid)
    a = next((x for x in store.iter_answers(mid) if x.get("answer_id") == aid), {}) or {}
    prompts = {p.get("id"): p for p in (store.read_json(mid, "prompts") or {}).get("prompts") or []}
    p = prompts.get(a.get("prompt_id")) or {}
    in_headline = bool(p) and not is_branded(p) and not p.get("slice") and (a.get("set") or "base") == "base"
    return {"fact_id": fact_id, "answer_id": aid, "offer_id": oid, "engine": a.get("engine"),
            "prompt_id": a.get("prompt_id"), "in_headline": in_headline, "before": before, "after": after}


def _cell_text(c):
    if not c:
        return "нет записи"
    return (f"valid {c.get('valid')}, mentioned {c.get('mentioned')}, role {c.get('role')}, place {c.get('place')}")


def cmd_resolve(args, store):
    """geolab resolve <mid> <fact_id> accept|reject --by NAME [--role ROLE] [--note TEXT]: a person decides one item
    of the review queue (facts.resolve writes facts.json and review_queue.json with who and when)."""
    from . import facts as F
    if not store.exists(args.measurement_id):
        raise FileNotFoundError(args.measurement_id)
    try:
        pv = resolve_preview(store, args.measurement_id, args.fact_id, args.decision, args.role)
    except KeyError:
        print(f"resolve refused: unknown fact id {args.fact_id} in {args.measurement_id}", file=sys.stderr)
        return 8
    except ValueError as e:
        print(f"resolve refused: {e}", file=sys.stderr)
        return 8
    res = {"decision": args.decision}
    if args.role:
        res["corrections"] = {"role": args.role}
    if args.note:
        res["note"] = args.note
    item = F.resolve(store.mdir(args.measurement_id), args.fact_id, res, args.by)
    r = item["resolution"]
    open_n = sum(1 for x in F.load_queue(store.mdir(args.measurement_id)) if x.get("status", "open") == "open")
    print(f"{args.fact_id}: {r['decision']} ({r['by']}, {r['at']}); открытых в очереди: {open_n}")
    oid = pv["offer_id"]
    who = "оффер" if oid == "offer" else f"альтернатива {oid}"
    print(f"ответ {pv['answer_id']} ({pv['engine']}, {pv['prompt_id']}), {who}: до: {_cell_text(pv['before'])}; "
          f"после: {_cell_text(pv['after'])}")
    b, a = pv["before"] or {}, pv["after"] or {}
    if not pv["in_headline"]:
        print("следующая пересборка: ответ вне заголовка (брендовый вопрос или другой срез): доли заголовка не изменятся")
    elif b.get("valid") is False and a.get("valid") is not False:
        print(f"следующая пересборка: ответ входит в знаменатель «{who}» ({pv['engine']})"
              + ("; и в числитель (назван)" if a.get("mentioned") else "")
              + ("; роль recommended -> в числитель рекомендаций" if a.get("recommended") and oid == "offer" else ""))
    elif a.get("valid") is False:
        print(f"следующая пересборка: ответ по-прежнему вне знаменателя «{who}»: в долю ничего не входит")
    else:
        print("следующая пересборка: доли не изменятся")
    _next(f"python3 -m geolab analyse {args.measurement_id} --reuse-model-work --no-fetch")
    return 0


def cmd_operator_log(args, store):
    """Operator only: raw engine errors, command lines, isolation evidence of a measurement (never in reports)."""
    rows = store.read_operator_log(args.measurement_id)
    for r in rows[-args.tail:]:
        print(json.dumps(r, ensure_ascii=False)[:2000])
    print(f"{len(rows)} lines in {store.mdir(args.measurement_id) / 'operator_log.jsonl'} (operator only)")
    return 0


def cmd_alternatives(args, store):
    from . import gates
    d = gates.resolve_draft(args.draft)
    try:
        alt_mod = __import__("geolab.alternatives", fromlist=["run_for_draft"])
    except ImportError:
        print("geolab.alternatives (D3a) is not on disk yet: stage 2 cannot run", file=sys.stderr)
        return 4
    kw = {"max_candidates": args.max_candidates, "max_calls": args.max_calls}
    if args.manual:
        kw["manual_urls"] = [u for u in args.manual.split(",") if u]
    if args.adapter:
        kw["adapter"] = args.adapter
    out = alt_mod.run_for_draft(d, **kw)
    doc = out if isinstance(out, dict) else gates.read(d, "alternatives.json", {})
    for a in (doc or {}).get("alternatives") or []:
        print(f"{a.get('offer_id')}  {a.get('status')}  {a.get('name')}  {a.get('url')}")
    print(f"alternatives.json: {d / 'alternatives.json'}")
    _next(f"python3 -m geolab confirm {d.name}")
    return 0


def cmd_confirm(args, store):
    from . import gates, planpage
    d = gates.resolve_draft(args.draft)
    decided = any(v is not None for v in (args.by, args.mode, args.market, args.offer, args.phrases, args.accept,
                                          args.reject))
    if decided:
        missing = [n for n, v in (("--by", args.by), ("--mode", args.mode), ("--market", args.market),
                                  ("--offer", args.offer), ("--phrases", args.phrases)) if v is None]
        if missing:
            print("confirm with decisions needs " + ", ".join(missing), file=sys.stderr)
            return 2
        try:
            conf = gates.confirm(d, args.by, args.mode, args.market, args.offer, args.phrases, args.accept,
                                 args.reject, args.note or "")
        except gates.GateError as e:
            print(f"confirm refused: {e}", file=sys.stderr)
            return 2
    items = gates.review_items(d)
    (d / "review.html").write_text(planpage.review_html(items), encoding="utf-8")
    print(planpage.review_text(items))
    print(f"review.html: {d / 'review.html'}")
    if decided:
        print(f"confirmation.json: {d / 'confirmation.json'} ({conf['mode_label']}; hash альтернатив "
              f"{str(conf.get('alternatives_hash'))[:12]}; finalise_branded: "
              f"{(conf.get('finalise_branded') or {}).get('status', 'not called')})")
        _next(f"python3 -m geolab plan {d.name} --engines claude-cli,gemini --budget 100")
    else:
        _next(f"python3 -m geolab confirm {d.name} --by NAME --mode person --market yes --offer yes --phrases yes "
              "--accept alt-.. --reject alt-..")
    return 0


def cmd_plan(args, store):
    from . import gates, planpage
    d = gates.resolve_draft(args.draft)
    try:
        pv = gates.make_plan(d, preset=args.preset, engines=args.engines, base_reps=args.base_reps,
                             stability_prompts=args.stability_prompts, stability_reps=args.stability_reps,
                             budget_calls=args.budget, pilot_measurement=args.pilot_measurement, store=store)
    except gates.GateError as e:
        print(f"plan refused: {e}", file=sys.stderr)
        return 2
    by_id = {p["id"]: p for p in gates.prompt_list(d)}
    (d / "plan.html").write_text(planpage.plan_html(pv, by_id), encoding="utf-8")
    print(planpage.plan_text(pv, by_id))
    print(f"plan_version.json: {d / 'plan_version.json'}  plan.html: {d / 'plan.html'}")
    _next(f"python3 -m geolab approve {d.name} --by NAME --mode person   (after reading plan.html)")
    return 0


def cmd_approve(args, store):
    from . import gates
    try:
        rec = gates.approve(args.draft, args.by, args.mode, args.note or "")
    except gates.GateError as e:
        print(f"approve refused: {e}", file=sys.stderr)
        return 2
    print(f"approved {rec['plan_id']} (version {rec['plan_version']}, hash {rec['content_hash'][:12]}) by "
          f"{rec['approved_by']}: {rec['mode_label']}; calls {rec['calls_total']}")
    _next(f"python3 -m geolab run {args.draft}")
    return 0


def cmd_run(args, store):
    from . import gates, pipeline, planpage
    try:
        mid, q = pipeline.run_draft(args.draft, store=store)
    except gates.GateRefused as e:
        print(planpage.refusal_text(e.problems), file=sys.stderr)
        return 6
    c = q["counts"]
    print(mid)
    print(f"queue: planned {c['planned']} (base {c['by_set']['base']}, stability {c['by_set']['stability']}); "
          f"answered {c['answered']}, no_ai_block {c['no_ai_block']}, collection_error {c['collection_error']}, "
          f"links_not_extracted {c['links_not_extracted']}, not_finished {c['not_finished']}; "
          f"{q.get('stop_reason_text')}")
    if c["not_finished"] or c["collection_error"]:
        print(f"resume: python3 -m geolab run {args.draft}", file=sys.stderr)
        _next(f"python3 -m geolab run {args.draft}   (asks only unfinished and failed attempts)")
    else:
        _next(f"python3 -m geolab report {args.draft}")
    return 0


def cmd_facts(args, store):
    from . import pipeline
    if not store.exists(args.measurement_id):
        raise FileNotFoundError(args.measurement_id)
    llm = pipeline.helper_llm(args.max_calls) if args.llm else None
    doc = pipeline.facts_step(store, args.measurement_id, llm=llm, reuse=not args.redo, max_calls=args.max_calls,
                              log=lambda m: print(m, file=sys.stderr))
    if doc is None:
        print("facts.py (D1) is not on disk yet", file=sys.stderr)
        return 4
    try:
        summ = pipeline.need("facts", "D1").summarise(doc)
    except Exception:
        summ = {"facts": len(doc.get("facts") or []), "answers_labelled": len(doc.get("answers_labelled") or [])}
    _print(summ)
    print(f"facts.json: {store.path(args.measurement_id, 'facts.json')}")
    _next(f"python3 -m geolab analyse {args.measurement_id}")
    return 0


def cmd_audit(args, store):
    from . import pipeline
    engines = [e for e in args.engines.split(",") if e]
    if not (args.url or args.from_draft or args.mock):
        print("audit needs a URL, --from-draft <dir> or --mock", file=sys.stderr)
        return 2

    def progress(stage, frac):
        print(f"[audit] {stage} {frac:.0%}", file=sys.stderr)
        if args.job_id and stage != "done":
            _update_job(store, args.job_id, status="running", progress=round(frac, 3), stage=stage)

    mid = pipeline.audit(args.url, engines, args.budget, mock=args.mock, store=store,
                         n_non_branded=args.prompts, progress=progress, from_draft=args.from_draft,
                         require_ready=not args.no_ready_check, helper_calls=args.helper_calls,
                         pilot_reps=args.pilot, max_reps=args.max_reps, target_halfwidth=args.target)
    print(mid)
    if args.job_id:
        _update_job(store, args.job_id, status="done", progress=1.0, stage="done", measurement_id=mid)
    return 0


def _update_job(store, job_id, **kw):
    job = store.read_job(job_id) or {"job_id": job_id}
    job.update(kw)
    store.save_job(job)


def cmd_analyse(args, store):
    from . import pipeline
    llm = pipeline.helper_llm(args.helper_calls) if args.llm else None
    rep = pipeline.analyse(args.measurement_id, store=store, llm=llm, reuse_model_work=args.reuse_model_work,
                           do_facts=not args.no_facts, fetch=(False if args.no_fetch else None))
    print(headline_text(rep))
    html = store.mdir(args.measurement_id) / "report.html"
    print(f"report: {html if html.exists() else store.path(args.measurement_id, 'report.json')}")
    _next(f"open the report; python3 -m geolab trace {args.measurement_id} mention_rate (answers behind a number)")
    return 0


# ------------------------------------------------------------------------------ trace

def resolve_metric(metrics: dict, name: str, engine=None, intent=None, language=None):
    """'mention_rate' | 'overall.top3_rate' | 'comparison.win_rate' | 'accuracy.error_rate' | 'competitors.<name>.mention_rate'"""
    if name.startswith("competitors."):
        _, cname, key = name.split(".", 2)
        for c in metrics.get("competitors") or []:
            if c.get("name", "").lower() == cname.lower() or c.get("entity_id") == cname:
                return c.get(key), f"competitors[{c.get('name')}].{key}"
        return None, name
    if name.startswith(("comparison.", "accuracy.")):
        sec, key = name.split(".", 1)
        return (metrics.get(sec) or {}).get(key), name
    key = name.split(".", 1)[1] if name.startswith("overall.") else name
    if engine:
        return ((metrics.get("by_engine") or {}).get(engine) or {}).get(key), f"by_engine.{engine}.{key}"
    if intent:
        return ((metrics.get("by_intent") or {}).get(intent) or {}).get(key), f"by_intent.{intent}.{key}"
    if language:
        return ((metrics.get("by_language") or {}).get(language) or {}).get(key), f"by_language.{language}.{key}"
    return (metrics.get("overall") or {}).get(key), f"overall.{key}"


def trace_lines(store: Store, mid: str, metric_name: str, engine=None, intent=None, language=None,
                limit: int = 200) -> list:
    metrics = store.read_json(mid, "metrics")
    if metrics is None:
        rep = store.read_json(mid, "report") or {}
        metrics = (rep.get("full") or {}).get("metrics") or {}
    m, path = resolve_metric(metrics, metric_name, engine, intent, language)
    if not isinstance(m, dict):
        return [f"metric {path} not found in {mid}"]
    num = set(m.get("num_ids") or [])
    den = list(m.get("den_ids") or [])
    lines = [f"{mid}  {path}",
             f"value={m.get('value')}  ci95={m.get('ci95')} ({m.get('ci_method')})  n={m.get('n')} k={m.get('k')}",
             f"numerator {len(num)} answers / denominator {len(den)} answers", ""]
    for aid in den[:limit]:
        a = store.read_answer(mid, aid) or {}
        mark = "+" if aid in num else "-"
        lines.append(f"{mark} {aid}  [{a.get('engine')}] {a.get('prompt_id')} r{a.get('rep')}")
        lines.append(f"    Q: {_short(a.get('prompt_text'), 120)}")
        lines.append(f"    A: {_short(a.get('raw_text'), 220)}")
        lines.append(f"    file: {store.answer_path(mid, aid)}")
    if len(den) > limit:
        lines.append(f"... {len(den) - limit} more")
    if m.get("note"):
        lines.append(f"note: {m['note']}")
    return lines


def cmd_trace(args, store):
    print("\n".join(trace_lines(store, args.measurement_id, args.metric, args.engine, args.intent, args.language)))
    return 0


# ------------------------------------------------------------------------------ experiments / readiness

def metrics_inputs(store: Store, mid: str) -> dict:
    from .pipeline import metrics_inputs as mi
    return mi(store, mid)


def cmd_experiments(args, store):
    from .pipeline import need
    exp = need("experiments", "B3")
    reg = exp.Registry()
    if args.action == "list":
        _print(reg.all())
        return 0
    if args.action == "propose":
        from . import pipeline
        from .report import build_report
        mid = args.measurement_id or (find_demo_measurement(store)[0])
        if not mid:
            print("no measurement to propose from", file=sys.stderr)
            return 2
        props = pipeline.propose_experiments(store, mid, registry=reg)
        rep = build_report(store, mid)
        pipeline.render_dashboard(store, mid, rep)
        _print(props)
        return 0
    if args.action == "remeasure":
        if not args.exp_id:
            print("remeasure needs <exp_id>", file=sys.stderr)
            return 2
        return remeasure(store, reg, args.exp_id, args.budget, mock=args.mock)
    return 2


def remeasure(store, reg, exp_id, budget_calls, mock=False):
    """Re-run the baseline's frozen prompts on the same engines, then compare (metrics.compare)."""
    from . import pipeline
    from .runner import run_measurement
    e = reg.get(exp_id)
    if not e:
        print(f"unknown experiment {exp_id}", file=sys.stderr)
        return 2
    base = e["baseline_measurement_id"]
    offer = store.read_json(base, "offer")
    prompts = store.read_json(base, "prompts")
    jobs = store.read_json(base, "jobs")
    bplan = store.read_json(base, "plan", {})
    engines = bplan.get("engines") or ["mock"]
    if mock:
        engines = [x for x in engines if str(x).startswith("mock")] or ["mock"]
    sampling = pipeline.need("sampling", "B2")
    mid = store.new_measurement(offer.get("domain") or "offer")
    for name, obj in (("offer", offer), ("prompts", prompts), ("jobs", jobs)):
        store.write_json(mid, name, obj)
    rd = store.read_json(base, "readiness")
    if rd:
        store.write_json(mid, "readiness", rd)
    plan = sampling.make_plan(prompts["prompts"], engines, budget_calls or bplan.get("budget_calls", 80),
                              pilot_reps=bplan.get("pilot_reps", 2), max_reps=bplan.get("max_reps", 6),
                              target_halfwidth=bplan.get("target_halfwidth", 0.10))
    store.write_json(mid, "plan", plan)
    run_engines = engines
    if mock:  # a fresh seed per follow-up, otherwise the deterministic mock repeats the baseline answers
        from .engines import get_engine
        seed = int("".join(ch for ch in mid if ch.isdigit())[-9:] or 1)
        run_engines = {e: get_engine(e, seed=seed) for e in engines}
    run_measurement(store, mid, prompts, plan, offer, engines=run_engines)
    pipeline.analyse(mid, store=store)
    metrics_mod = pipeline.need("metrics", "B2")

    comp = metrics_mod.compare(metrics_inputs(store, base), metrics_inputs(store, mid), metric=e.get("metric", "mention_rate"), scope=e.get("scope"))
    reg.record_followup(exp_id, mid, comp)
    reg.save()
    _print({"experiment": exp_id, "followup_measurement_id": mid, "comparison": comp})
    return 0


def main_run_sizing(store: Store, mid: str, budget_calls: int) -> dict:
    """sampling.plan_main_run on the measurement's non_branded cells; stored in plan.json -> main_run_plan."""
    from .pipeline import metrics_inputs, need
    sampling = need("sampling", "B2")
    inp = metrics_inputs(store, mid)
    plan = store.read_json(mid, "plan", {}) or {}
    engines = plan.get("engines") or sorted({c["engine"] for c in inp["cells"]})
    out = sampling.plan_main_run(inp["cells"], engines, budget_calls)
    plan["main_run_plan"] = {"budget_calls": budget_calls, "engines": engines, "n_cells": len(inp["cells"]),
                             "cells_from": "non_branded cells with ok answers (pilot and adaptive reps)",
                             "result": out}
    store.write_json(mid, "plan", plan)
    return plan["main_run_plan"]


def cmd_wave(args, store):
    from .runner import append_wave
    if args.size_budget:
        sz = main_run_sizing(store, args.measurement_id, args.size_budget)
        rec = (sz["result"] or {}).get("recommended") or (sz["result"] or {}).get("recommendation")
        print(f"[wave] plan_main_run stored in plan.json -> main_run_plan (recommended: {json.dumps(rec, ensure_ascii=False)})",
              file=sys.stderr)
    data = json.loads(open(args.prompts_file, encoding="utf-8").read())
    plist = data["prompts"] if isinstance(data, dict) else data
    if args.only:
        keep = set(args.only.split(","))
        plist = [p for p in plist if p["id"] in keep]
    plan = append_wave(store, args.measurement_id, plist, args.engines, reps=args.reps, budget_calls=args.budget,
                       why=args.why)
    w = plan["waves"][-1]
    _print({k: w.get(k) for k in ("wave", "engines", "reps", "calls", "ok_answers", "failures", "stop_reason")})
    return 0


def cmd_rerun(args, store):
    """Hold-out re-run: same offer, jobs and prompts (a subset) as a new measurement marked as a re-run."""
    from .runner import run_measurement
    src = args.measurement_id
    offer = store.read_json(src, "offer")
    jobs = store.read_json(src, "jobs")
    pdata = store.read_json(src, "prompts")
    keep = [p for p in pdata["prompts"] if p.get("family", "non_branded") == args.family
            and (not args.wave or int(p.get("wave", 1)) == args.wave)]
    engines = [e for e in args.engines.split(",") if e]
    slug = f"{offer.get('domain') or 'offer'}-holdout-rerun"
    mid = args.into or store.new_measurement(slug)
    if not store.exists(mid):
        raise FileNotFoundError(mid)
    store.write_json(mid, "offer", offer)
    store.write_json(mid, "jobs", jobs)
    if store.read_json(mid, "prompts") is None:
        store.write_json(mid, "prompts", {**{k: v for k, v in pdata.items() if k != "prompts"}, "prompts": keep,
                                          "rerun_of": src})
    for name in ("readiness",):
        obj = store.read_json(src, name)
        if obj is not None:
            store.write_json(mid, name, obj)
    plan = store.read_json(mid, "plan") or {
        "role": "holdout_rerun", "rerun_of": src, "engines": engines, "budget_calls": len(keep) * len(engines) * args.reps,
        "pilot_reps": args.reps, "max_reps": args.reps, "target_halfwidth": None,
        "cells": [{"prompt_id": p["id"], "engine": e, "reps_done": 0, "family": p.get("family"), "adaptive": False,
                   "reps_target": args.reps, "skipped": False} for p in keep for e in engines],
        "history": [], "stop_reason": None,
        "why": "hold-out re-run: does the 95% interval of the source measurement cover the rate measured again?"}
    store.write_json(mid, "plan", plan)
    print(mid, file=sys.stderr)
    run_measurement(store, mid, keep, plan, offer, engines=engines, allocator=lambda pl, o: [])
    print(mid)
    return 0


def cmd_reconcile(args, store):
    """Our per-engine mention rate with its interval next to a tracker export (OtterlyAI / Rankscale CSV)."""
    from .sources import trackers
    from .report import build_report
    offer = store.read_json(args.measurement_id, "offer", {})
    metrics = store.read_json(args.measurement_id, "metrics", {})
    imp = trackers.import_export(args.export, args.kind, measurement_id=args.measurement_id)
    rec = trackers.reconcile(metrics, imp, offer=offer, tracker=args.kind, label=args.label)
    rec["export"] = str(args.export)
    store.write_json(args.measurement_id, "reconcile", rec)
    build_report(store, args.measurement_id)
    _print(rec)
    return 0


def holdout_check(store: Store, rerun_mid: str) -> dict:
    """Does the 95% interval of the source measurement (same prompts, same engines, its own date) cover the rate
    of the hold-out re-run? Both sides recomputed from parsed answers on disk with the same metric code;
    no model calls. Written to <rerun>/holdout.json."""
    from .pipeline import need
    metrics_mod = need("metrics", "C2")
    plan = store.read_json(rerun_mid, "plan", {}) or {}
    src = plan.get("rerun_of")
    if not src:
        raise ValueError(f"{rerun_mid} is not a hold-out re-run (plan.rerun_of missing)")
    ids = {p["id"] for p in (store.read_json(rerun_mid, "prompts", {}) or {}).get("prompts", [])}

    def side(mid):
        answers = [a for a in store.iter_answers(mid) if a.get("ok") and a.get("prompt_id") in ids]
        aids = {a["answer_id"] for a in answers}
        parsed = [p for p in store.iter_parsed(mid) if p.get("answer_id") in aids]
        prompts = [p for p in (store.read_json(mid, "prompts", {}) or {}).get("prompts", []) if p["id"] in ids]
        m = metrics_mod.compute_metrics(answers, parsed, prompts, store.read_json(mid, "jobs", {}) or {},
                                        store.read_json(mid, "offer", {}) or {}, store.read_json(mid, "entities", {}) or {})
        dates = sorted(a.get("ts", "")[:10] for a in answers if a.get("ts"))
        return m, (dates[0], dates[-1]) if dates else (None, None), len(answers)
    ms, ds, ns = side(src)
    mr, dr, nr = side(rerun_mid)
    rows = []
    for e in sorted(set(ms.get("by_engine") or {}) | set(mr.get("by_engine") or {})):
        a = ((ms.get("by_engine") or {}).get(e) or {}).get("mention_rate") or {}
        b = ((mr.get("by_engine") or {}).get(e) or {}).get("mention_rate") or {}
        ci = a.get("ci95") or [None, None]
        cov = (ci[0] <= b["value"] <= ci[1]) if None not in ci and isinstance(b.get("value"), (int, float)) else None
        rows.append({"engine": e, "source_value": a.get("value"), "source_ci95": a.get("ci95"),
                     "source_ci95_runs": a.get("ci95_runs"), "source_n": a.get("n"),
                     "rerun_value": b.get("value"), "rerun_ci95": b.get("ci95"), "rerun_n": b.get("n"),
                     "covered": cov})
    out = {"source": src, "rerun": rerun_mid, "prompt_ids": sorted(ids), "source_dates": ds, "rerun_dates": dr,
           "source_answers": ns, "rerun_answers": nr, "rows": rows,
           "question": "does the 95% interval of the source measurement cover the rate of the re-run?",
           "note": "same prompts and engines; source side uses only the answers to these prompts; metric code "
                   "and parser identical on both sides"}
    store.write_json(rerun_mid, "holdout", out)
    return out


def cmd_holdout(args, store):
    _print(holdout_check(store, args.rerun_id))
    return 0


def cmd_readiness(args, store):
    from .pipeline import need
    _print(need("readiness", "B3").check_site(args.url))
    return 0


def cmd_calls(args, store):
    _print({"calls_used": budget.calls_used(), "cap": budget.cap(), "runs": str(__import__("geolab").runs_path())})
    return 0


# ------------------------------------------------------------------------------ main

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="geolab", description="GEO Lab: AI visibility measurement")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("demo", help="rebuild report and dashboard from the saved SAII measurement (mock fallback)")
    p.add_argument("--budget", type=int, default=60)
    p.add_argument("--measurement", default=None,
                   help="measurement id to show instead of the SAII one (a folder name under data/measurements)")
    p.set_defaults(fn=cmd_demo)

    p = sub.add_parser("audit", help="full measurement of a URL")
    p.add_argument("url", nargs="?", default=None)
    p.add_argument("--from-draft", default=None, help="folder with reviewed offer/jobs/prompts(/readiness).json and READY")
    p.add_argument("--no-ready-check", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--helper-calls", type=int, default=None, help="cap on helper model calls (entities, judge, gaps)")
    p.add_argument("--pilot", type=int, default=2)
    p.add_argument("--max-reps", type=int, default=6)
    p.add_argument("--target", type=float, default=0.10, help="target half-width of the mention rate")
    p.add_argument("--engines", default="claude-cli,gemini")
    p.add_argument("--budget", type=int, default=80)
    p.add_argument("--prompts", type=int, default=8, help="number of non-branded prompts")
    p.add_argument("--mock", action="store_true", help="mock engine and mock world, no model calls")
    p.add_argument("--job-id", default=None, help=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_audit)

    p = sub.add_parser("analyse", help="parse..report again from raw answers")
    p.add_argument("measurement_id")
    p.add_argument("--llm", action="store_true", help="allow helper model calls (judge, entity merge, gaps)")
    p.add_argument("--helper-calls", type=int, default=None, help="cap on helper model calls")
    p.add_argument("--reuse-model-work", action="store_true",
                   help="no new helper calls: reuse the model-built entities, judgements and criterion gaps on disk")
    p.add_argument("--no-facts", action="store_true", help="skip the facts step (stage 5)")
    p.add_argument("--no-fetch", action="store_true",
                   help="do not fetch cited pages (gaps read only what is on disk; no network)")
    p.set_defaults(fn=cmd_analyse)

    # product path: URL -> draft (stages 1-3) -> gates -> run -> report
    p = sub.add_parser("new", help="stages 1-3 for a URL: page phrases, jobs, alternatives proposed, questions by type")
    p.add_argument("url")
    p.add_argument("--name", default=None, help="name of the specific offer on the page (focus)")
    p.add_argument("--market", default=None, help='e.g. "Wien, Meetingräume stundenweise"')
    p.add_argument("--languages", default="de,en")
    p.add_argument("--search", default="claude-cli-websearch", choices=["claude-cli-websearch", "manual", "apify-fixture"])
    p.add_argument("--urls", default=None, help="comma-separated exact offer URLs of alternatives (with --search manual)")
    p.add_argument("--slug", default=None)
    p.add_argument("--max-calls", type=int, default=8, help="cap on helper model calls of stages 1-3")
    p.add_argument("--alt-calls", type=int, default=6)
    p.add_argument("--no-llm", action="store_true", help="rules only (no model call)")
    p.add_argument("--mock", action="store_true", help="mock world page and no model call (demo and tests)")
    p.set_defaults(fn=cmd_new)

    p = sub.add_parser("status", help="where a draft stands: open gate, measurement, funnel so far, next step")
    p.add_argument("draft")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("report", help="after a finished run: facts (stage 5), analysis and report (stage 6)")
    p.add_argument("target", help="draft slug/folder or measurement id")
    p.add_argument("--llm", action="store_true", help="facts and helpers with the model (capped)")
    p.add_argument("--facts-calls", type=int, default=26)
    p.add_argument("--helper-calls", type=int, default=34, help="cap on all helper calls of this command")
    p.add_argument("--reuse-model-work", action="store_true")
    p.add_argument("--redo-facts", action="store_true")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("add-engine", help="add an engine to a measurement: same prompts, new wave (asks for --yes)")
    p.add_argument("measurement_id")
    p.add_argument("--engine", required=True)
    p.add_argument("--reps", type=int, default=None)
    p.add_argument("--questions", choices=("headline", "all"), default="headline",
                   help="headline (default): the questions behind the headline; all: every question with a text")
    p.add_argument("--yes", action="store_true", help="start the calls (without it: count only; refuses over the cap)")
    p.set_defaults(fn=cmd_add_engine)

    p = sub.add_parser("resolve", help="a person decides one review-queue item (accept|reject); no model calls")
    p.add_argument("measurement_id")
    p.add_argument("fact_id")
    p.add_argument("decision", choices=("accept", "reject"))
    p.add_argument("--by", required=True)
    p.add_argument("--role", default=None, help="corrected role (recommended, listed, past_or_not_applicable, negative)")
    p.add_argument("--note", default=None)
    p.set_defaults(fn=cmd_resolve)

    p = sub.add_parser("operator-log", help="operator only: raw engine errors and isolation evidence of a measurement")
    p.add_argument("measurement_id")
    p.add_argument("--tail", type=int, default=20)
    p.set_defaults(fn=cmd_operator_log)

    # verifiable measurement (Fedor's schema): six stages, two human gates
    p = sub.add_parser("alternatives", help="stage 2: find, read and check alternatives (D3a) -> alternatives.json")
    p.add_argument("draft")
    p.add_argument("--manual", default=None, help="comma-separated exact offer URLs instead of a search")
    p.add_argument("--adapter", default=None)
    p.add_argument("--max-candidates", type=int, default=8)
    p.add_argument("--max-calls", type=int, default=6)
    p.set_defaults(fn=cmd_alternatives)

    p = sub.add_parser("confirm", help="gate 1: review.html; with decision flags records confirmation.json")
    p.add_argument("draft")
    p.add_argument("--by")
    p.add_argument("--mode", choices=["person", "lead-demo", "auto:test", "auto:batch"])
    p.add_argument("--market")
    p.add_argument("--offer")
    p.add_argument("--phrases")
    p.add_argument("--accept", default=None, help="alt-01,alt-02")
    p.add_argument("--reject", default=None, help="alt-03")
    p.add_argument("--note", default=None)
    p.set_defaults(fn=cmd_confirm)

    p = sub.add_parser("plan", help="plan version with content hash, plan.html")
    p.add_argument("draft")
    p.add_argument("--preset", default="width_first", choices=["width_first", "fedor_full", "custom"])
    p.add_argument("--engines", default="claude-cli,gemini")
    p.add_argument("--base-reps", type=int, default=None)
    p.add_argument("--stability-prompts", type=int, default=None)
    p.add_argument("--stability-reps", type=int, default=None)
    p.add_argument("--budget", type=int, default=None, help="max engine calls of the plan (questions are cut to fit)")
    p.add_argument("--pilot-measurement", default=None, help="size the precision by sampling.plan_main_run on this pilot")
    p.set_defaults(fn=cmd_plan)

    p = sub.add_parser("approve", help="gate 2: approve the current plan version")
    p.add_argument("draft")
    p.add_argument("--by", required=True)
    p.add_argument("--mode", required=True, choices=["person", "lead-demo", "auto:test", "auto:batch"])
    p.add_argument("--note", default=None)
    p.set_defaults(fn=cmd_approve)

    p = sub.add_parser("run", help="stage 4: run the approved plan's queue (refuses without both gates)")
    p.add_argument("draft")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("facts", help="stage 5: facts table of a measurement (D1); no model unless --llm")
    p.add_argument("measurement_id")
    p.add_argument("--llm", action="store_true")
    p.add_argument("--max-calls", type=int, default=None)
    p.add_argument("--redo", action="store_true", help="do not reuse an existing facts.json")
    p.set_defaults(fn=cmd_facts)

    p = sub.add_parser("trace", help="show the answers behind a number")
    p.add_argument("measurement_id")
    p.add_argument("metric")
    p.add_argument("--engine")
    p.add_argument("--intent")
    p.add_argument("--language")
    p.set_defaults(fn=cmd_trace)

    p = sub.add_parser("experiments", help="experiment registry")
    p.add_argument("action", choices=["list", "propose", "remeasure"])
    p.add_argument("exp_id", nargs="?")
    p.add_argument("--measurement-id")
    p.add_argument("--budget", type=int, default=None)
    p.add_argument("--mock", action="store_true")
    p.set_defaults(fn=cmd_experiments)

    p = sub.add_parser("readiness", help="technical AI-readiness checks of a URL")
    p.add_argument("url")
    p.set_defaults(fn=cmd_readiness)

    p = sub.add_parser("wave", help="append prompts to an existing measurement as a new wave (resumable)")
    p.add_argument("measurement_id")
    p.add_argument("prompts_file")
    p.add_argument("--engines", default="claude-cli,gemini")
    p.add_argument("--reps", type=int, default=2)
    p.add_argument("--budget", type=int, default=80, help="max engine calls in this wave (failed attempts count)")
    p.add_argument("--why", default="")
    p.add_argument("--only", default=None, help="comma-separated prompt ids")
    p.add_argument("--size-budget", type=int, default=None, help="first store sampling.plan_main_run for this budget")
    p.set_defaults(fn=cmd_wave)

    p = sub.add_parser("rerun", help="hold-out re-run of a measurement's prompts as a separate measurement")
    p.add_argument("measurement_id")
    p.add_argument("--engines", default="claude-cli,gemini")
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--family", default="non_branded")
    p.add_argument("--wave", type=int, default=1)
    p.add_argument("--into", default=None, help="resume into this re-run measurement id")
    p.set_defaults(fn=cmd_rerun)

    p = sub.add_parser("reconcile", help="compare our rates with a tracker export (otterly|rankscale CSV)")
    p.add_argument("measurement_id")
    p.add_argument("export")
    p.add_argument("--kind", default="otterly", choices=["otterly", "rankscale"])
    p.add_argument("--label", default=None, help='e.g. "fixture: invented numbers"')
    p.set_defaults(fn=cmd_reconcile)

    p = sub.add_parser("holdout", help="does the source interval cover the hold-out re-run's rate? (no model calls)")
    p.add_argument("rerun_id")
    p.set_defaults(fn=cmd_holdout)

    p = sub.add_parser("calls", help="model calls used and cap")
    p.set_defaults(fn=cmd_calls)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    store = Store()
    try:
        return int(args.fn(args, store) or 0)
    except budget.BudgetExceeded as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 3
    except FileNotFoundError as e:
        print(f"not found: {e}", file=sys.stderr)
        return 5
    except FileExistsError as e:
        print(f"exists: {e}", file=sys.stderr)
        return 5
    except RuntimeError as e:
        if type(e).__name__ != "DraftNotReady":
            if getattr(args, "job_id", None):
                _update_job(store, args.job_id, status="failed", stage=f"failed: {type(e).__name__}: {e}"[:300])
            raise
        print(f"draft not ready: {e}", file=sys.stderr)
        return 5
    except ImportError as e:
        print(f"missing module: {e}", file=sys.stderr)
        if getattr(args, "job_id", None):
            _update_job(store, args.job_id, status="failed", stage=f"failed: {e}")
        return 4
    except Exception as e:
        if getattr(args, "job_id", None):
            _update_job(store, args.job_id, status="failed", stage=f"failed: {type(e).__name__}: {e}"[:300])
        raise
