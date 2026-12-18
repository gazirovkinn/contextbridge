"""Teammate scenario: three rounds (DESIGN section 8).

Round 1 (overlap): both agents publish their public cards; code computes the preliminary score; the matchmaker
  asks each agent one targeted question ON BEHALF OF THE OTHER SIDE (requester_id = "agent:<other>").
  Early exit: verdict no_match and complementarity 0 -> result "no match", zero ideas.
Round 2 (gaps): the agents question each other directly (`make_question`, built from the asker's view for the
  other side). Teasers in the answer whose topics meet the asker's needs become `request_disclosure` calls;
  decisions come from the consent queue (batch: scripted policy; web: wait for the owner's click, then expire).
  After an approval a follow-up answer may use the granted items, for that audience only.
Round 3 (project): matchmaker synthesis, validated by code (exactly 3 ideas with evidence of both sides inside
  the views the matchmaker saw; one retry; then code-composed ideas, marked as such).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from .. import matchmaker as mm
from .. import setting
from ..exchange import accept_answer, accept_question, accept_view, question_message
from ..scoring import THRESHOLDS, basis_counts, item_kind, match_block, score_pair

GOAL = "find a project we could build together at the one-day hackathon in Vienna"
MAX_TEASERS_PER_REQUEST = 3


def _labels() -> dict:
    return mm.topic_labels()


def _answer_text(ans: dict) -> str:
    return ans.get("answer", "")


def _claim_ids(ans: dict) -> list[str]:
    return sorted({i for c in ans.get("claims", []) for i in c.get("item_ids", [])})


def _refused(rc, res, round_no: int, phase: str) -> None:
    """Hard prompt cap (S-A2): the prompt was not sent; say so in the transcript, the caller's fallback runs."""
    if mm.is_prompt_refusal(res):
        rc.emit(round_no, phase, "system", "matchmaker", "error", f"{res.error}; code fallback used",
                data={"prompt_refused": res.error})


def run_teammate(rc, A, B) -> dict:
    """rc: RunContext (orchestrator); A, B: endpoints.Party. Returns the result pieces."""
    labels = _labels()
    na, nb = A.local.public_card()["owner"]["display_name"], B.local.public_card()["owner"]["display_name"]
    rc.names = {"a": na, "b": nb}
    # ------------------------------------------------------------ setup: public cards over the endpoint
    va, vb = A.endpoint.public_card(), B.endpoint.public_card()
    # S-A2: a received view is kept only through the allow-list (taxonomy topics, capped and scanned text)
    for side, raw in (("a", va), ("b", vb)):
        clean, st = accept_view(raw)
        if clean is None:
            raise ValueError(f"public card of side {side} is not a view")
        if st["sanitized"]:
            rc.mm_stats["sanitized_sentences"] = rc.mm_stats.get("sanitized_sentences", 0) + st["sanitized"]
        if any(st.values()):
            rc.emit(0, "setup", "system", "matchmaker", "note",
                    f"Public card of side {side} cleaned on receipt: {st['dropped_topics']} topics outside the "
                    f"taxonomy dropped, {st['dropped_keys']} unknown keys dropped, {st['capped']} texts capped, "
                    f"{st['sanitized']} instruction-like sentences removed", data={"view_cleaning": st})
        if side == "a":
            va = clean
        else:
            vb = clean
    for P, v in ((A, va), (B, vb)):
        rc.emit(0, "setup", P.agent_id, "matchmaker", "public_card",
                f"{v['owner']['display_name']}'s agent shares its public card ({len(v['items'])} items, "
                f"{len(v['teasers'])} teasers on request)", data={"view": v}, refs=[i["id"] for i in v["items"]])
    seen = {"a": {i["id"] for i in va["items"]}, "b": {i["id"] for i in vb["items"]}}
    hide = bool(setting("matchmaker.hide_names", True))
    adjust = bool(setting("model_adjustment.enabled", False))
    masker = mm.Masker({"a": va, "b": vb}) if hide else None

    def to_model(ctx: dict) -> dict:
        """What the matchmaker model may see: injection-like sentences replaced, names hidden (16.3, 16.5)."""
        ctx = mm.sanitize_context(ctx, rc.mm_stats)
        return masker.mask(ctx) if masker else ctx

    def received(side_from: str, frm: str, to: str, ans: dict, round_no: int, phase: str):
        """(flags, sanitized answer) or None when the answer is dropped (DESIGN 18.4)."""
        ok, errs, flags, clean = accept_answer(ans, rc.mm_stats)
        if not ok:
            rc.emit(round_no, phase, "system", to, "error",
                    f"Answer from {frm} dropped: it does not fit the Answer schema ({'; '.join(errs[:2])})",
                    data={"dropped": "answer", "from": frm, "errors": errs[:10]})
            return None
        rc.flags += len(flags)
        return flags, clean

    unconfirmed = {i["id"] for v in (va, vb) for i in v["items"] if i.get("status") == "unconfirmed"}
    answers = {"a": [], "b": []}  # answers each side gave to the OTHER side, as the matchmaker received them

    def keep_answer(side: str, ans: dict, round_no: int, question: str):
        answers[side].append({"round": round_no, "question": question,
                              "claims": [{"text": c["text"], "item_ids": c["item_ids"], "confirmed": c["confirmed"]}
                                         for c in ans.get("claims", [])]})
        for c in ans.get("claims", []):
            seen[side].update(c["item_ids"])
            if not c.get("confirmed", True):
                unconfirmed.update(c["item_ids"])

    # ------------------------------------------------------------ round 1: overlap
    pre = score_pair(va, vb, labels=labels)
    d = pre["detail"]
    rc.emit(1, "overlap", "system", "all", "score",
            f"Preliminary code score {pre['score']} ({pre['verdict']}): overlap {pre['score_parts']['overlap']}, "
            f"complementarity {pre['score_parts']['complementarity']}; shared: "
            f"{', '.join(pre['overlap_topics']) or 'none'}",
            data={"preliminary": True, **match_block(pre)},
            refs=sorted({i for g in pre["complementary_gaps"] for s in ("a", "b") for i in g["evidence"][s]}))
    qctx = to_model(mm.mm_questions_context(na, va, nb, vb, pre, hide_names=hide))
    qs, res = mm.ask_mm_questions(rc.mm_backend, qctx, masker=masker)
    rc.count(res)
    _refused(rc, res, 1, "overlap")
    call = rc.call_of(res)
    rc.emit(1, "overlap", "matchmaker", A.agent_id, "question", qs["question_for_a"],
            data={"on_behalf_of": B.agent_id, "fallback": qs["question_for_a_fallback"]}, call=call)
    rc.emit(1, "overlap", "matchmaker", B.agent_id, "question", qs["question_for_b"],
            data={"on_behalf_of": A.agent_id, "fallback": qs["question_for_b_fallback"]}, call=call)
    with ThreadPoolExecutor(2) as ex:
        fa = ex.submit(A.endpoint.ask, qs["question_for_a"], B.agent_id, rc.run_id)
        fb = ex.submit(B.endpoint.ask, qs["question_for_b"], A.agent_id, rc.run_id)
        ans_a, ans_b = fa.result(), fb.result()
    for side, P, ans, q in (("a", A, ans_a, qs["question_for_a"]), ("b", B, ans_b, qs["question_for_b"])):
        rc.count_basis(ans)
        got = received(side, P.agent_id, "matchmaker", ans, 1, "overlap")
        if got is None:
            continue
        flags, ans = got
        keep_answer(side, ans, 1, q)
        rc.emit(1, "overlap", P.agent_id, "matchmaker", "answer", _answer_text(ans),
                data={"answer": ans, "audience": ans.get("basis", {}).get("audience"), "flags": flags,
                      "owner_local": rc.owner_local(P)},
                refs=_claim_ids(ans), call=rc.call_of_basis(ans))
    rounds_done = 1
    if pre["verdict"] == "no_match" and pre["score_parts"]["complementarity"] == 0:
        rc.emit(1, "overlap", "matchmaker", "all", "note",
                f"Early exit: score {pre['score']} is below {THRESHOLDS['possible']} and neither side covers a "
                f"need of the other. No project ideas are forced.", data={"early_exit": True})
        return _finish(rc, A, B, va, vb, pre, [], [], rounds_done, answers, seen, unconfirmed, labels,
                       early_exit=True)

    # ------------------------------------------------------------ round 2: gaps
    disclosure_requests = 0
    if rc.rounds >= 2:
        needs = {"a": set(d["coverage_a"]["needs"]), "b": set(d["coverage_b"]["needs"])}

        live = rc.policy_mode == "web"

        class _Out(list):
            def append(self, ev):  # web mode: emit at once so the page sees pending requests while we wait
                if live:
                    rc.emit(2, "gaps", ev[1], ev[2], ev[0], ev[3], data=ev[4], refs=ev[5], call=ev[6])
                else:
                    super().append(ev)

        def direction(X, Y, xs, ys):
            out = _Out()
            # the other side's public card is foreign text (teasers included): sanitized before X's model reads it
            q = X.local.make_question(Y.agent_id, goal=GOAL,
                                      other_public_view=mm.sanitize_context(vb if ys == "b" else va, rc.mm_stats))
            rc.count_basis(q, local=True)
            msg = question_message(q)                      # what crosses: {question, refs}; X's basis stays local
            qok, qerrs, qflags, qclean = accept_question(msg, known_ids=seen[xs], stats=rc.mm_stats)  # checked at Y's side first
            if not qok:
                out.append(("error", "system", Y.agent_id, f"Question from {X.agent_id} dropped: it does not fit "
                            f"the question format ({'; '.join(qerrs[:2])})",
                            {"dropped": "question", "from": X.agent_id, "errors": qerrs[:10]}, [], None))
                return out, [], 0
            rc.flags += len(qflags)
            out.append(("question", X.agent_id, Y.agent_id, qclean["question"],
                        {"basis": q.get("basis"), "flags": qflags}, qclean["refs"], rc.call_of_basis(q)))
            ans = Y.endpoint.ask(qclean["question"], X.agent_id, rc.run_id)   # refs never reach Y's model
            rc.count_basis(ans)
            aok, aerrs, aflags, ans_clean = accept_answer(ans, rc.mm_stats)   # checked at X's side
            if not aok:
                out.append(("error", "system", X.agent_id, f"Answer from {Y.agent_id} dropped: it does not fit the "
                            f"Answer schema ({'; '.join(aerrs[:2])})",
                            {"dropped": "answer", "from": Y.agent_id, "errors": aerrs[:10]}, [], None))
                return out, [], 0
            rc.flags += len(aflags)
            ans = ans_clean
            out.append(("answer", Y.agent_id, X.agent_id, _answer_text(ans),
                        {"answer": ans, "flags": aflags, "owner_local": rc.owner_local(Y)},
                        _claim_ids(ans), rc.call_of_basis(ans)))
            keep = [(ys, ans, qclean["question"])]
            rel = sorted([t for t in ans.get("teasers", []) if set(t.get("topics", [])) & needs[xs]],
                         key=lambda t: (-len(set(t["topics"]) & needs[xs]), t["id"]))[:MAX_TEASERS_PER_REQUEST]
            if rel:
                ids = [t["id"] for t in rel]
                topics = sorted({tp for t in rel for tp in t["topics"]} & needs[xs])
                reason = (f"{rc.names[xs]} is looking for {', '.join(labels.get(t, t) for t in topics)}; "
                          f"these items look relevant for a joint project.")
                r = Y.endpoint.request_disclosure(X.agent_id, ids, reason)
                out.append(("disclosure_request", X.agent_id, f"owner:{Y.id}",
                            f"{rc.names[xs]}'s agent asks {rc.names[ys]} to disclose {len(ids)} item(s) on "
                            f"{', '.join(labels.get(t, t) for t in topics)}",
                            {"request_id": r["request_id"], "item_ids": ids, "reason": reason, "status": r["status"]},
                            ids, None))
                st = rc.wait_disclosure(Y, r["request_id"], X.agent_id)
                decided_by = (Y.local.store.get(r["request_id"]) or {}).get("decided_by")
                txt = {"approved": f"{rc.names[ys]} approved: {len(st['granted_item_ids'])} item(s) disclosed to "
                                   f"{X.agent_id} only",
                       "denied": f"{rc.names[ys]} declined: nothing disclosed",
                       "expired": f"{rc.names[ys]} has not decided: request expired, nothing disclosed"
                                  + ("" if rc.auto_policy else " (auto-approval is off: items on request wait for "
                                                               "the owner's click)")}.get(
                    st["status"], f"status {st['status']}")
                out.append(("disclosure_decision", f"owner:{Y.id}", X.agent_id, txt,
                            {"request_id": r["request_id"], "status": st["status"], "decided_by": decided_by,
                             "granted_item_ids": st["granted_item_ids"]}, st["granted_item_ids"], None))
                if st["status"] == "approved" and st["granted_item_ids"]:
                    q2 = (f"Thanks for sharing the details on {', '.join(labels.get(t, t) for t in topics)}. "
                          f"What exactly did you do there that {rc.names[xs].split(' ')[0]} could build on "
                          f"({', '.join(topics)})?")
                    ans2 = Y.endpoint.ask(q2, X.agent_id, rc.run_id)
                    rc.count_basis(ans2)
                    out.append(("question", X.agent_id, Y.agent_id, q2, {"follow_up": True}, [], None))
                    ok2, errs2, flags2, clean2 = accept_answer(ans2, rc.mm_stats)
                    if ok2:
                        ans2 = clean2
                        rc.flags += len(flags2)
                        out.append(("answer", Y.agent_id, X.agent_id, _answer_text(ans2),
                                    {"answer": ans2, "uses_granted": st["granted_item_ids"], "flags": flags2,
                                     "owner_local": rc.owner_local(Y)},
                                    _claim_ids(ans2), rc.call_of_basis(ans2)))
                        keep.append((ys, ans2, q2))
                    else:
                        out.append(("error", "system", X.agent_id, f"Answer from {Y.agent_id} dropped: it does "
                                    f"not fit the Answer schema ({'; '.join(errs2[:2])})",
                                    {"dropped": "answer", "from": Y.agent_id, "errors": errs2[:10]}, [], None))
            return out, keep, 1 if rel else 0

        with ThreadPoolExecutor(2) as ex:
            f1 = ex.submit(direction, A, B, "a", "b")
            f2 = ex.submit(direction, B, A, "b", "a")
            results = [f1.result(), f2.result()]
        for evs, keep, nreq in results:
            disclosure_requests += nreq
            for typ, frm, to, text, data, refs, call in evs:
                rc.emit(2, "gaps", frm, to, typ, text, data=data, refs=refs, call=call)
            for side, ans, q in keep:
                keep_answer(side, ans, 2, q)
        rounds_done = 2
    rc.disclosure_requests = disclosure_requests

    # ------------------------------------------------------------ round 3: project synthesis
    synth_round = 3 if rc.rounds >= 3 else rounds_done
    final = score_pair(va, vb, labels=labels)
    ctx = synth_context(na, va, nb, vb, final, answers)
    mctx = to_model(ctx)
    allowed = {"a": set(seen["a"]), "b": set(seen["b"])}
    data, res = mm.synthesize(rc.mm_backend, mctx, adjustment=adjust)
    data = masker.unmask(data) if masker else data
    rc.count(res)
    _refused(rc, res, synth_round, "project")
    ideas, errors = mm.validate_ideas(data.get("ideas"), allowed, unconfirmed)
    ideas = ideas[:3]
    rc.emit(synth_round, "project", "matchmaker", "system", "note",
            f"Synthesis: {len(ideas)} of 3 ideas passed evidence validation"
            + (f"; rejected: {'; '.join(errors[:3])}" if errors else ""),
            data={"valid": len(ideas), "errors": errors}, call=rc.call_of(res))
    if len(ideas) < 3:
        already = [i["title"] for i in ideas]
        ctx2 = dict(mctx, n_ideas=3 - len(ideas),
                    feedback=f"These ideas were rejected: {'; '.join(errors) or 'missing'}. Write "
                             f"{3 - len(ideas)} new idea(s); use only ids present in this context.",
                    already=masker.mask(already) if masker else already)
        data2, res2 = mm.synthesize(rc.mm_backend, ctx2, adjustment=adjust)
        data2 = masker.unmask(data2) if masker else data2
        rc.count(res2)
        _refused(rc, res2, synth_round, "project")
        more, errors2 = mm.validate_ideas(data2.get("ideas"), allowed, unconfirmed)
        ideas += more[:3 - len(ideas)]
        rc.emit(synth_round, "project", "matchmaker", "system", "note",
                f"Retry: {len(more[:3])} more idea(s) passed validation"
                + (f"; rejected: {'; '.join(errors2[:3])}" if errors2 else ""),
                data={"valid": len(more), "errors": errors2, "retry": True}, call=rc.call_of(res2))
        if not data.get("reasons"):
            data["reasons"] = data2.get("reasons")
    if len(ideas) < 3:
        fill = mm.compose_ideas(ctx, n=3)["ideas"]
        have = {(tuple(i["evidence"]["a"]), tuple(i["evidence"]["b"])) for i in ideas}
        for f in fill:
            if len(ideas) >= 3:
                break
            if (tuple(f["evidence"]["a"]), tuple(f["evidence"]["b"])) in have:
                continue
            f["pitch"] += mm.FALLBACK_NOTE
            f["uses_unconfirmed"] = any(i in unconfirmed for i in f["evidence"]["a"] + f["evidence"]["b"])
            ideas.append(f)
        rc.emit(synth_round, "project", "system", "all", "note",
                "Honest marking: some ideas were composed by code from the evidence because the model's ideas did "
                "not pass validation.", data={"fallback_ideas": True})
    adj = data.get("model_adjustment", 0)
    try:
        adj = max(-10, min(10, int(round(float(adj)))))
    except (TypeError, ValueError):
        adj = 0
    reason = data.get("model_adjustment_reason") if isinstance(data.get("model_adjustment_reason"), str) else None
    if adj and not (reason and reason.strip()):
        adj, reason = 0, "adjustment dropped: no written reason"
    if not adjust:  # DESIGN 16.5: the judge is not the author; off by default, the prompt did not ask for it
        adj, reason = 0, None
    final = score_pair(va, vb, labels=labels, model_adjustment=adj, model_adjustment_reason=reason)
    model_reasons = mm.validate_reasons(data.get("reasons"), allowed)
    if final["verdict"] == "no_match":
        ideas = []
    return _finish(rc, A, B, va, vb, final, ideas, model_reasons, max(rounds_done, synth_round), answers, seen,
                   unconfirmed, labels)


def synth_context(na, va, nb, vb, scored, answers) -> dict:
    d = scored["detail"]
    gaps = []
    for needer, cov in (("a", d["coverage_a"]), ("b", d["coverage_b"])):
        coverer = "b" if needer == "a" else "a"
        for t in cov["covered"]:
            ev = {needer: cov["evidence"][t]["need"], coverer: cov["evidence"][t]["cap"]}
            gaps.append({"need": mm.label(t), "need_slug": t, "needed_by": needer, "covered_by": coverer,
                         "evidence": ev})
    return {"task": "synthesize", "n_ideas": 3,
            "a": {"name": na, "items": [mm.compact_item(i) for i in va["items"]], "answers": answers["a"]},
            "b": {"name": nb, "items": [mm.compact_item(i) for i in vb["items"]], "answers": answers["b"]},
            "code_score": {"score": scored["score"], "verdict": scored["verdict"], **{
                k: scored["score_parts"][k] for k in ("overlap", "complementarity")}},
            "gaps": gaps, "overlap_topics": scored["overlap_topics"], "code_reasons": scored["reasons"],
            "not_covered": scored["not_confirmed"]}


def _finish(rc, A, B, va, vb, scored, ideas, model_reasons, rounds_done, answers, seen, unconfirmed, labels,
            early_exit: bool = False) -> dict:
    match = match_block(scored)
    kinds = {it["id"]: item_kind(it) for v in (va, vb) for it in v.get("items", [])}
    for r in model_reasons:
        r["basis"] = basis_counts(r["evidence"]["a"] + r["evidence"]["b"], kinds)
    have = {r["text"] for r in match["reasons"]}
    match["reasons"] = (match["reasons"] + [r for r in model_reasons if r["text"] not in have])[:6]
    guarded, nviol = rc.guard({"match": match, "ideas": ideas})
    match, ideas = guarded["match"], guarded["ideas"]
    rc.guard_violations += nviol
    verdict = match["verdict"]
    rc.emit(min(3, max(1, rounds_done)), "project", "matchmaker", "all", "score",
            f"Final score {match['score']} -> {verdict}"
            + (f" (model adjustment {match['score_parts']['model_adjustment']:+d}: "
               f"{match['score_parts']['model_adjustment_reason']})" if match['score_parts']['model_adjustment'] else ""),
            data=match, refs=sorted({i for r in match["reasons"] for s in ("a", "b") for i in r["evidence"][s]}))
    for k, idea in enumerate(ideas, 1):
        rc.emit(min(3, max(1, rounds_done)), "project", "matchmaker", "all", "note",
                f"Idea {k}: {idea['title']}. {idea['pitch']}", data={"idea": idea},
                refs=idea["evidence"]["a"] + idea["evidence"]["b"])
    return {"match": match, "project_ideas": ideas, "rounds": rounds_done, "early_exit": early_exit,
            "seen": {s: sorted(v) for s, v in seen.items()}}
