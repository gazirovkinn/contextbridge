"""Mutation check for the dashboard test suites (B5).

Usage (from geo-lab/): python3 eval/b5/mutate.py <dashboard.py to mutate> <test module> [<test module> ...]
Each mutant is a copy of the renderer with one string replacement, loaded in place of
geolab.dashboard in a fresh subprocess; the named unittest modules run against it.
A mutant is "killed" if the set of failing tests differs from the unmutated baseline.
Nothing is written into geolab/; mutants live in a temp dir.
"""
import json, os, subprocess, sys, tempfile, textwrap

MUTANTS = [
    # (id, description, old, new)
    ("M01", "no clickable trace element (span instead of button)", "    if not den_ids:\n        cls = f' class=", "    if True:\n        cls = f' class="),
    ("M02", "num_ids dropped from trace buttons", 'num_attr = ",".join(nums)', 'num_attr = ""'),
    ("M03", "JS: drawer lists every answer, not the metric's den_ids", "openDrawer(label, denIds, numIds);", "openDrawer(label, Array.from(answerMap.keys()), numIds);"),
    ("M04", "JS: numerator membership inverted", "var inNum = numSet.has(aid);", "var inNum = !numSet.has(aid);"),
    ("M05", "embedded JSON: '</' not escaped", 'raw = raw.replace("</", "<\\\\/")\n    raw = raw.replace("<", "\\\\u003c")', "pass"),
    ("M06", "URL filter accepts any scheme (javascript:)", "    if lower.startswith(\"http://\") or lower.startswith(\"https://\"):\n        return cleaned\n    return None", "    return cleaned"),
    ("M07", "raw answer text not escaped", "f'<pre class=\"raw-text\">{_esc(raw_text)}</pre>'", "f'<pre class=\"raw-text\">{raw_text}</pre>'"),
    ("M08", "interval printed hi;lo", 'return f"[{_fmt_val(lo, kind)}; {_fmt_val(hi, kind)}]"', 'return f"[{_fmt_val(hi, kind)}; {_fmt_val(lo, kind)}]"'),
    ("M09", "ci95_runs (second interval) not shown", "if runs_txt and runs_txt != MISSING", "if False"),
    ("M10", "by_engine rows not sorted (non-deterministic order)", "for engine_name, eng_metrics in sorted(by_engine.items()):", "for engine_name, eng_metrics in by_engine.items():"),
    ("M11", "k and n not shown on KPI cards", "        if n_val is not None:\n            if k_val", "        if False:\n            if k_val"),
    ("M12", "JS: textContent replaced by innerHTML in drawer (XSS)", "el.textContent = String(text);", "el.innerHTML = String(text);"),
    ("M13", "JS: engine filter compares wrong attribute", 'card.getAttribute("data-engine") !== engVal', 'card.getAttribute("data-prompt-id") !== engVal'),
    ("M14", "precision table rows dropped", "rows.append(\n                \"<tr>\"\n                f'<td class=\"num\">{_esc(_fmt_int(row.get(\"prompts\")))}</td>'", "(\n                \"<tr>\"\n                f'<td class=\"num\">{_esc(_fmt_int(row.get(\"prompts\")))}</td>'"),
    ("M15", "stop reason not shown", "        stop_txt = (", "        stop_txt = MISSING or ("),
    ("M16", "sources table empty", "        for src in sources:", "        for src in []:"),
    ("M17", "accuracy facts table empty", "            for f in facts:", "            for f in []:"),
    ("M18", "readiness checks table empty", "            for chk in checks:", "            for chk in []:"),
    ("M19", "rel=noopener removed from links", 'f\'rel="noopener noreferrer"{cls_attr}>', "f'{cls_attr}>"),
    ("M20", "offer row not highlighted", "row_cls = ' class=\"row-offer\"' if is_offer else \"\"", "row_cls = \"\""),
    ("M21", "null value shown as 0", "    if num is None:\n        return MISSING\n    if kind == \"rate\":", "    if num is None:\n        num = 0.0\n    if kind == \"rate\":"),
    ("M22", "caveats dropped", 'f"{caveats_html}"', '""'),
    # mutants of the B5 additions (anchors exist only in the fixed renderer)
    ("M10b", "by_* rows not sorted (fixed renderer anchor)", "for key, slice_metrics in sorted(slices.items()):", "for key, slice_metrics in slices.items():"),
    ("M21b", "null value shown as 0 (fixed renderer anchor)", "    if num is None:\n        return MISSING\n    if kind in (\"rate\", \"share\"):", "    if num is None:\n        num = 0.0\n    if kind in (\"rate\", \"share\"):"),
    ("M23", "B5: n removed from slice/competitor cells", 'n_line = f\'<div class="cell-ci cell-n">{_esc(_count_text(metric, kind))}</div>\'', 'n_line = ""'),
    ("M24", "B5: small-sample flag never shown", "    if n_prompts is None or n_prompts >= SMALL_PROMPTS:\n        return \"\"", "    if True:\n        return \"\""),
    ("M25", "B5: by_language section empty", 'body = _render_slice_table(full, "by_language"', 'body = f\'<p class="empty-msg">{EMPTY}</p>\' or _render_slice_table(full, "by_language"'),
    ("M26", "B5: precision rows not sorted by cost", "        rows_sorted = sorted(\n            precision_table,", "        rows_sorted = list(\n            precision_table) or sorted(precision_table,"),
    ("M27", "B5: stop rule text dropped", 'rule = str(plan.get("rule") or "").strip()', 'rule = ""'),
    ("M28", "B5: sample statement dropped", 'statement = [str(s) for s in _as_list(full.get("sample_statement"))', 'statement = [str(s) for s in _as_list(None)'),
    ("M29", "B5: two-interval explanation swapped", "95% ДИ {_esc(CI_RUNS_EXPLAIN)}: <strong>{_esc(runs_txt)}", "95% ДИ {_esc(CI_PROMPTS_EXPLAIN)}: <strong>{_esc(runs_txt)}"),
    ("M30", "B5: NaN no longer sanitised in embedded JSON", "raw = json.dumps(_finite(embedded_view(report)),", "raw = json.dumps(embedded_view(report),"),
    ("M31", "B5: expected_halfwidth_runs column dropped", 'has_runs = any(r.get("expected_halfwidth_runs") is not None for r in rows_sorted)', "has_runs = False"),
    # C5 (phase 2): mutants of the research blocks
    ("C01", "C5: first_place_rate dropped from the metric specs", '    ("first_place_rate", "Первое место", "rate"),  # C5', "    # dropped"),
    ("C02", "C5: slice verdict badge never shown", '    if not isinstance(metric, dict) or not metric.get("verdict"):\n        return ""', '    if True:\n        return ""'),
    ("C03", "C5: verdict reason hidden in the headline", "_verdict_badge(metric, show_reason=True), 1", "_verdict_badge(metric, show_reason=False), 1"),
    ("C04", "C5: GeoHealth shown without its per-engine breakdown", "    elif not gh_by_engine:", "    elif False:"),
    ("C05", "C5: look-alike can be shown as the offer", "is_offer = not is_look and (", "is_offer = ("),
    ("C06", "C5: identity story counts only fused answers", 'f"{len(num)} из {len(den_all)}", den_all', 'f"{k_f} из {len(den_all)}", den_all'),
    ("C07", "C5: frozen prompt set not disclosed", 'prompts = [p for p in _as_list(full.get("prompts")) if isinstance(p, dict)]\n    p_rows', "prompts = []\n    p_rows"),
    ("C08", "C5: CLI/API surface sentence dropped", "+ surface_note + engines_table", '+ "" + engines_table'),
    ("C09", "C5: reason quotes dropped", 'f"{_gap_reason_quotes(g)}"', '""'),
    ("C10", "C5: engines of a recommendation dropped", 'f"{_rec_engine_block(rec)}"', '""'),
    ("C11", "C5: evidence level/setting/source type dropped", "{_esc(ev_res)}{meta}</li>", "{_esc(ev_res)}</li>"),
    ("C12", "C5: promised effect size never flagged", 'if _EFFECT_NUMBER.search(effect) else ""', 'if False else ""'),
    ("C13", "C5: experiment power block dropped", "            if pw:\n                pw_v", "            if False:\n                pw_v"),
    ("C14", "C5: experiment verdict words and control movement dropped", "            if v_raw:\n", "            if False:\n"),
    ("C15", "C5: engine difference table dropped", '(_engine_difference_table(_as_list(metrics.get("engine_difference")))', '(""'),
    ("C16", "C5: verdict rule anchor removed", '<div id="verdict-rule"', '<div id="vr"'),
    ("C17", "C5: average position back as a headline card", 'if key == "avg_position":  # C5', "if False:  # C5"),
    ("C18", "C5: tracker-reconcile fallback text dropped", '"адаптер и фикстуры, без живых данных", None)', '"", None)'),
    ("C19", "C5: cited-URL check rows dropped", '    for x in _as_list(check.get("bad")):', "    for x in []:"),
    ("C20", "C5: headline trace buttons get wrong metric keys", 'f"{group_key}.{key}.{mkey}") + "</td>"', 'f"{group_key}.{key}.x{mkey}") + "</td>"'),
    ("C21", "C5: reason quote not escaped", "«{_esc(_fmt_text(q.get('quote')))}»", "«{_fmt_text(q.get('quote'))}»"),
    ("C22", "C5: identity per-engine table dropped", '            (e, _as_dict(m), f"identity.by_engine.{e}") for e, m in sorted(by_engine.items())', '            (e, _as_dict(m), f"identity.by_engine.{e}") for e, m in []'),
    # E4 (13.12): mutants of the code written since 00:46 (D5 round: headline_v2, funnel, rows, gates, roles, embedded view)
    # and of E4's additions (public view S-B2, gated measurement, first screen)
    ("E01", "D5: headline_v2 sentences dropped", "+ \"\".join(f'<p class=\"hv2-sentence\">{_esc(s)}</p>' for s in sentences)", "+ \"\""),
    ("E02", "D5: headline_v2 short form loses its answer ids", "                if ref.get(\"den_ids\"):\n                    m = {**ref,", "                if False:\n                    m = {**ref,"),
    ("E03", "D5: funnel rows per engine dropped", "rows += [_funnel_row(e, _as_dict(d)) for e, d in sorted(_as_dict(fun.get(\"by_engine\")).items())]", "rows += []"),
    ("E04", "D5: report rows numerator and denominator swapped on the button", "_render_trace_button(_esc(f\"{len(num)} из {len(den)}\"), den, num, label=str(r.get(\"label\") or rid)", "_render_trace_button(_esc(f\"{len(num)} из {len(den)}\"), num, den, label=str(r.get(\"label\") or rid)"),
    ("E05", "D5: approval always 'matches the plan version'", "if h and a.get(\"content_hash\") == h else", "if h else"),
    ("E06", "D5: gate mode words dropped", "    return MODE_WORDS.get(m, m or MISSING)", "    return m or MISSING"),
    ("E07", "D5: review queue (disputed facts) not listed", "    queue = [q for q in (_as_list(_as_dict(queue_raw).get(\"items\")) or _as_list(queue_raw)) if isinstance(q, dict)]", "    queue = []"),
    ("E08", "D5: embedded view keeps metric id lists", "        full[\"metrics\"] = _strip_metric_ids(full[\"metrics\"])", "        pass"),
    ("E09", "D5 JS: disputed facts shown as valid", "return !!(f && f.validation && f.validation.status === \"disputed\");", "return false;"),
    ("E10", "D5 JS: phrase not highlighted (no mark)", "var mk = makeEl(\"mark\", isDisputed(fs[q]) ? \"fact-mark fact-disputed\" : \"fact-mark\", text.slice(s0, s1));", "var mk = document.createTextNode(text.slice(s0, s1));"),
    ("E11", "D5 JS: role words replaced by codes", "\"роль: \" + (ROLE_WORDS[f.role] || f.role || \"не измерено\")", "\"роль: \" + (f.role || \"не измерено\")"),
    ("E12", "D5 JS: cited links of a fact dropped", "      var cu = Array.isArray(f.cited_urls) ? f.cited_urls : [];", "      var cu = [];"),
    ("E13", "D5: slot machine shows one repeat only", "    group = sorted(cells[key],", "    group = sorted(cells[key][:1],"),
    ("E14", "D5: own page section ignores own_page items", "if isinstance(g, dict) and g.get(\"source_of_error\") == \"own_page\"]", "if False]"),
    ("E15", "D5: do-not list empty", "    dont = [r for r in recs if r.get(\"dont_first\") or r.get(\"kind\") == \"dont\" or r.get(\"group\") == \"dont\"] + extra", "    dont = []"),
    ("E16", "E4: answers not through the allow-list", "            full[\"answers\"] = [public_answer(a) for a in full[\"answers\"]]", "            pass"),
    ("E17", "E4: denied keys kept anywhere", "                for k, v in obj.items() if str(k) not in DENY_KEYS}", "                for k, v in obj.items()}"),
    ("E18", "E4: local paths not masked", "    return LOCAL_PATH.sub(PATH_MASK, value) if (\"/\" in value or \"\\\\\" in value) else value\n\n\ndef _scrub", "    return value\n\n\ndef _scrub"),
    ("E19", "E4: failed answer keeps the engine text", "        if cat != \"no_ai_block\":\n            out[\"raw_text\"] = \"\"", "        if False:\n            out[\"raw_text\"] = \"\""),
    ("E20", "E4: sections render the raw report", "    rep = public_report(_as_dict(report))  # E4 S-B2", "    rep = _as_dict(report)  # E4 S-B2"),
    ("E21", "E4: error category always 'other'", "    if re.search(r\"limit|credits|quota|rate.?limit|usage\", low):\n        return \"usage_limit\"", "    if False:\n        return \"usage_limit\""),
    ("E22", "E4: rejected alternatives measured against", "    alts = [a for a in _alternatives_list(full) if a.get(\"status\") == \"confirmed\"]", "    alts = _alternatives_list(full)"),
    ("E23", "E4: disputed answers stay in the alternatives denominator", "        if any(_as_dict(f.get(\"validation\")).get(\"status\") == \"disputed\" for f in fs):\n            continue", "        if False:\n            continue"),
    ("E24", "E4: stability set counted in the shares", "        if not isinstance(a, dict) or _answer_failed(a) or str(a.get(\"set\") or \"base\") != \"base\":\n            continue\n        p = _as_dict", "        if not isinstance(a, dict) or _answer_failed(a):\n            continue\n        p = _as_dict"),
    ("E25", "E4: branded question types mixed into the plain table", "    plain = [q for q in sorted(rows) if q not in BRANDED_QTYPES]", "    plain = sorted(rows)"),
    ("E26", "E4: funnel by set counts failures as received", "        if st in (\"answered\", \"links_not_extracted\"):\n            d[\"received\"] += 1", "        if True:\n            d[\"received\"] += 1"),
    ("E27", "E4: gate summary missing from 'Как измерено'", "_render_gate_summary(full) + surface_note", "surface_note"),
    ("E28", "E4: rejection reason not shown", "            + (f'<div class=\"alt-reason\">{\"причина отказа\" if a.get(\"status\") == \"rejected\" else \"основание решения\"}: {_esc(a.get(\"decision_note\"))}</div>'", "            + (''"),
    ("E29", "E4 JS: shared-item wording dropped", "      } else if (f.kind === \"mention\" && f.via_shared_item) {", "      } else if (false) {"),
    ("E30", "E4 JS: failed answer shows the engine text", "        if (ans.error_category) {\n          var er", "        if (false) {\n          var er"),
    ("E31", "E4: denominators note never shown", "    if len(dens) < 2:\n        return \"\"", "    if True:\n        return \"\""),
    ("E32", "E4: 'noise' back in the engine difference", "    if v in (\"noise\", \"not_distinguishable\"):", "    if v in (\"not_distinguishable\",):"),
    ("E33", "E4: slot machine keeps dates as brands", "              and (b.get(\"is_offer\") or not _NOT_A_BRAND.search(str(b.get(\"name_raw\") or \"\").strip()))]", "]"),
    ("E34", "E4: offer and alternatives from different sources", "        if all(cand.values()):", "        if any(cand.values()):"),
]

RUNNER = textwrap.dedent('''
    import importlib.util, sys, unittest, json
    spec = importlib.util.spec_from_file_location("geolab.dashboard", sys.argv[1])
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    import geolab; geolab.dashboard = mod; sys.modules["geolab.dashboard"] = mod
    suite = unittest.TestSuite()
    for name in sys.argv[2:]:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromName(name))
    res = unittest.TextTestRunner(stream=open("/dev/null", "w"), verbosity=0).run(suite)
    bad = sorted(t.id() for t, _ in res.failures + res.errors)
    print(json.dumps({"run": res.testsRun, "bad": bad}))
''')

def run(path, tests):
    env = dict(os.environ, GEOLAB_NO_LIVE="1")
    out = subprocess.run([sys.executable, "-c", RUNNER, path, *tests], capture_output=True, text=True, env=env, timeout=600)
    try:
        return json.loads(out.stdout.strip().splitlines()[-1])
    except Exception:
        return {"run": 0, "bad": ["<crash> " + out.stderr[-300:]]}

def main():
    src_path, tests = sys.argv[1], sys.argv[2:]
    src = open(src_path, encoding="utf-8").read()
    base = run(src_path, tests)
    print(f"baseline: {base['run']} tests, failing: {base['bad']}")
    killed = 0; rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for mid, desc, old, new in MUTANTS:
            n = src.count(old)
            if n == 0:
                rows.append((mid, desc, "n/a (anchor not found)", [])); continue
            mpath = os.path.join(tmp, f"{mid}.py")
            open(mpath, "w", encoding="utf-8").write(src.replace(old, new, 1))
            res = run(mpath, tests)
            newly = sorted(set(res["bad"]) - set(base["bad"]))
            status = "killed" if newly else "SURVIVED"
            killed += bool(newly)
            rows.append((mid, desc, status, newly))
    applicable = sum(1 for r in rows if not r[2].startswith("n/a"))
    for mid, desc, status, newly in rows:
        print(f"{mid} {status:9s} {desc}" + (f"  <- {', '.join(x.split('.')[-1] for x in newly[:3])}" if newly else ""))
    print(f"killed {killed} of {applicable} applicable mutants")

if __name__ == "__main__":
    main()
