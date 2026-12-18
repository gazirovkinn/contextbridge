"""Code score of a negotiation (DESIGN section 8), computed only from views the counterparty may see.

    score = round(100 * (W_OVERLAP * overlap + W_COMPLEMENTARITY * complementarity)) + model_adjustment

Calibrated on personas/ground_truth.json (B3, 12.12.2026). Two documented changes against the DESIGN defaults:

1. overlap = confidence-weighted OVERLAP COEFFICIENT over the topics of capability items
   (sum_t min(wA(t), wB(t)) / min(sum wA, sum wB)) instead of the weighted Jaccard index.
   Reason: Jaccard divides by the union, so it punishes every extra topic a broad profile shows; two people
   who share most of the narrower profile scored ~0.19. The overlap coefficient asks "how much of the narrower
   profile is shared ground". `looking_for` items are needs, not capabilities, and stay out of the overlap.
   The weighted Jaccard value is still reported in score_parts["overlap_jaccard"].
2. complementarity = 1 - (1 - cA)(1 - cB) (soft OR of the two directions) instead of the mean (cA + cB) / 2.
   Reason: a one-sided fit (one person's need is fully served) is a real teammate match at a hackathon; the
   mean halves it. The soft OR still rewards two-sided fits more than one-sided ones.
3. Thresholds: strong >= 60, possible >= 25 (DESIGN default 35). The designed non-matches score 0 (no shared
   topic, no covered need); the weakest designed "possible" pair scores in the low 30s. 25 means "one third of
   one side's need covered (20 points) is not enough alone; it also needs some shared ground".
Weights stay at the DESIGN values 0.4 / 0.6.

Round 2 (C3, DESIGN 16.6): every item has a kind (built | wrote | asked). A topic that rests only on `asked`
items has its weight multiplied by settings `asked.match_weight` (1.0 = the owner's rule "asked means you
probably know it"; 0.0 = "interest, not skill") in both overlap and coverage. Reasons and gaps carry
`basis: {built, wrote, asked}` (counts of cited capability items by kind); the code-written reason texts say
"shows" for built/wrote topics and "asked about" for asked-only topics.
"""
from __future__ import annotations

CAPABILITY_SECTIONS = ("skill", "project", "can_give")
NEED_SECTION = "looking_for"
W_OVERLAP = 0.4
W_COMPLEMENTARITY = 0.6
THRESHOLDS = {"strong": 60, "possible": 25}
FORMULA = ("score = round(100*(0.4*overlap + 0.6*complementarity)) + model_adjustment; overlap = weighted overlap "
           "coefficient of capability topics; complementarity = 1-(1-cA)(1-cB); strong >= 60, possible >= 25")


def verdict_for(score: float) -> str:
    if score >= THRESHOLDS["strong"]:
        return "strong"
    if score >= THRESHOLDS["possible"]:
        return "possible"
    return "no_match"


KINDS = ("built", "wrote", "asked")


def _items(view: dict) -> list[dict]:
    return list(view.get("items", []))


def item_kind(it: dict) -> str:
    """built | wrote | asked: the item's source_type, else the strongest evidence kind (built > wrote > asked)."""
    st = it.get("source_type")
    if st in KINDS:
        return st
    kinds = [e.get("kind") for e in it.get("evidence", []) if isinstance(e, dict) and e.get("kind") in KINDS]
    for k in KINDS:
        if k in kinds:
            return k
    return "wrote"


def asked_match_weight(value: float | None = None) -> float:
    """settings asked.match_weight (DESIGN 16.1), clamped to [0, 1]."""
    if value is None:
        from . import setting
        value = setting("asked.match_weight", 1.0)
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 1.0


def topic_weights(view: dict, sections=None, asked_weight: float = 1.0) -> dict[str, tuple[float, list[str]]]:
    """topic -> (weight, ids of items carrying it). weight = max confidence, times `asked_weight` when every item
    carrying the topic is of kind `asked` (DESIGN 16.6). Topics whose weight drops to 0 are left out.
    Needs (looking_for) never count as capability."""
    raw: dict[str, tuple[float, list[str], set]] = {}
    for it in _items(view):
        sec = it.get("section")
        if sec == NEED_SECTION or (sections is not None and sec not in sections):
            continue
        c = float(it.get("confidence") or 0)
        for t in it.get("topics", []):
            w, ids, kinds = raw.get(t, (0.0, [], set()))
            raw[t] = (max(w, c), ids + [it["id"]], kinds | {item_kind(it)})
    out = {}
    for t, (w, ids, kinds) in raw.items():
        if kinds == {"asked"}:
            w = w * asked_weight
        if w > 0:
            out[t] = (w, ids)
    return out


def asked_only(view: dict) -> list[str]:
    """Capability topics of this view that rest only on `asked` items (questions the person asked)."""
    kinds: dict[str, set] = {}
    for it in _items(view):
        if it.get("section") == NEED_SECTION:
            continue
        for t in it.get("topics", []):
            kinds.setdefault(t, set()).add(item_kind(it))
    return sorted(t for t, k in kinds.items() if k == {"asked"})


def needs(view: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for it in _items(view):
        if it.get("section") == NEED_SECTION:
            for t in it.get("topics", []):
                out.setdefault(t, []).append(it["id"])
    return out


def overlap(va: dict, vb: dict, asked_weight: float = 1.0) -> dict:
    wa, wb = topic_weights(va, asked_weight=asked_weight), topic_weights(vb, asked_weight=asked_weight)
    shared = sorted(set(wa) & set(wb), key=lambda t: (-min(wa[t][0], wb[t][0]), t))
    smin = sum(min(wa[t][0], wb[t][0]) for t in shared)
    sa, sb = sum(w for w, _ in wa.values()), sum(w for w, _ in wb.values())
    union = sum(max(wa.get(t, (0, []))[0], wb.get(t, (0, []))[0]) for t in set(wa) | set(wb))
    coef = smin / min(sa, sb) if min(sa, sb) > 0 else 0.0
    return {"value": round(min(1.0, coef), 4), "jaccard": round(smin / union, 4) if union else 0.0,
            "topics": shared, "evidence": {t: {"a": wa[t][1], "b": wb[t][1]} for t in shared}}


def coverage(need_view: dict, cap_view: dict, asked_weight: float = 1.0) -> dict:
    """Share of the need topics of `need_view` covered by skill|project|can_give items of `cap_view`. A need that
    only an asked-only topic covers counts `asked_weight` instead of 1 (and not at all at 0)."""
    n = needs(need_view)
    caps = topic_weights(cap_view, CAPABILITY_SECTIONS, asked_weight=asked_weight)
    ask = set(asked_only(cap_view))
    covered = [t for t in sorted(n) if t in caps]
    total = sum(asked_weight if t in ask else 1.0 for t in covered)
    return {"value": round(total / len(n), 4) if n else 0.0, "needs": sorted(n), "covered": covered,
            "uncovered": [t for t in sorted(n) if t not in caps],
            "evidence": {t: {"need": n[t], "cap": caps[t][1]} for t in covered}}


def basis_counts(ids, kinds: dict[str, str]) -> dict:
    out = {k: 0 for k in KINDS}
    for i in dict.fromkeys(ids):
        k = kinds.get(i)
        if k in out:
            out[k] += 1
    return out


def _shows(name: str, topics: list[str], asked: set, labels: dict) -> str:
    shown = [labels.get(t, t) for t in topics if t not in asked]
    ask = [labels.get(t, t) for t in topics if t in asked]
    parts = []
    if shown:
        parts.append(f"{name} shows {', '.join(shown)}")
    if ask:
        parts.append(f"{name} asked about {', '.join(ask)}")
    return "; ".join(parts)


def score_pair(va: dict, vb: dict, *, model_adjustment: float = 0, model_adjustment_reason: str | None = None,
               labels: dict | None = None, match_weight: float | None = None) -> dict:
    """`va` = A's view for agent:B, `vb` = B's view for agent:A. Returns a dict shaped like result.match
    (without project ideas) plus a `detail` block for the transcript."""
    labels = labels or {}
    mw = asked_match_weight(match_weight)
    name_a = va.get("owner", {}).get("display_name") or "A"
    name_b = vb.get("owner", {}).get("display_name") or "B"
    fa, fb = name_a.split(" ")[0], name_b.split(" ")[0]
    kinds = {it["id"]: item_kind(it) for v in (va, vb) for it in _items(v)}
    ask = {"a": set(asked_only(va)), "b": set(asked_only(vb))}
    ov = overlap(va, vb, mw)
    ca, cb = coverage(va, vb, mw), coverage(vb, va, mw)          # ca: A's needs covered by B
    comp = 1 - (1 - ca["value"]) * (1 - cb["value"])
    adj = max(-10, min(10, int(round(model_adjustment or 0))))
    code_score = int(round(100 * (W_OVERLAP * ov["value"] + W_COMPLEMENTARITY * comp)))
    score = code_score + adj
    gaps = []
    for needer, cov in (("a", ca), ("b", cb)):
        coverer = "b" if needer == "a" else "a"
        for t in cov["covered"]:
            ev = {needer: cov["evidence"][t]["need"], coverer: cov["evidence"][t]["cap"]}
            gaps.append({"need": labels.get(t, t), "needed_by": needer, "covered_by": coverer,
                         "evidence": {"a": ev["a"], "b": ev["b"]},
                         "basis": basis_counts(ev[coverer], kinds)})
    reasons = []
    if ov["topics"]:
        ta = sorted({i for t in ov["topics"] for i in ov["evidence"][t]["a"]})
        tb = sorted({i for t in ov["topics"] for i in ov["evidence"][t]["b"]})
        top = ov["topics"][:5]
        if not any(t in ask["a"] or t in ask["b"] for t in top):
            text = f"Shared ground: both show {', '.join(labels.get(t, t) for t in top)}."
        else:
            text = f"Shared ground: {_shows(fa, top, ask['a'], labels)}; {_shows(fb, top, ask['b'], labels)}."
        reasons.append({"text": text, "evidence": {"a": ta, "b": tb}, "basis": basis_counts(ta + tb, kinds)})
    for needer, cov, nn, cn in (("a", ca, fa, fb), ("b", cb, fb, fa)):
        if cov["covered"]:
            coverer = "b" if needer == "a" else "a"
            ev_need = sorted({i for t in cov["covered"] for i in cov["evidence"][t]["need"]})
            ev_cap = sorted({i for t in cov["covered"] for i in cov["evidence"][t]["cap"]})
            ev = {needer: ev_need, coverer: ev_cap}
            reasons.append({"text": f"{cn} covers {len(cov['covered'])} of {len(cov['needs'])} topics {nn} is "
                                    f"looking for: {_shows(cn, cov['covered'], ask[coverer], labels)}.",
                            "evidence": {"a": ev["a"], "b": ev["b"]}, "basis": basis_counts(ev_cap, kinds)})
    not_confirmed = []
    for nn, cn, cov in ((name_a, name_b, ca), (name_b, name_a, cb)):
        for t in cov["uncovered"]:
            not_confirmed.append(f"{nn} looks for {labels.get(t, t)}: nothing {cn} shows covers it")
    unconf = sorted({it["title"] for v in (va, vb) for it in _items(v) if it.get("status") == "unconfirmed"
                     and any(it["id"] in (g["evidence"]["a"] + g["evidence"]["b"]) for g in gaps)})
    not_confirmed += [f"{t} (not confirmed)" for t in unconf]
    return {
        "score": score, "verdict": verdict_for(score),
        "score_parts": {"overlap": ov["value"], "complementarity": round(comp, 4), "model_adjustment": adj,
                        "model_adjustment_reason": model_adjustment_reason, "overlap_jaccard": ov["jaccard"],
                        "coverage_a": ca["value"], "coverage_b": cb["value"], "code_score": code_score,
                        "asked_match_weight": mw, "formula": FORMULA},
        "reasons": reasons, "overlap_topics": ov["topics"], "complementary_gaps": gaps,
        "not_confirmed": not_confirmed,
        "asked_only_topics": {"a": sorted(ask["a"]), "b": sorted(ask["b"])},
        "detail": {"coverage_a": ca, "coverage_b": cb, "overlap": ov},
    }


def match_block(scored: dict) -> dict:
    """result.match without the transcript-only detail."""
    return {k: scored[k] for k in ("score", "verdict", "score_parts", "reasons", "overlap_topics",
                                    "complementary_gaps", "not_confirmed", "asked_only_topics")}
