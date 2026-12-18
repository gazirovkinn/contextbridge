"""Independent check of the model step "extract facts" (Fedor's stage 5) against D5's blind labels.

Reads eval/labels/saii_roles_27.json (labels written before facts.json was opened) and the measurement's
facts.json, recomputes from raw answers whether every fact phrase is verbatim, and writes
eval/facts_accuracy.json. Standard library only. Re-runnable:

    python3 eval/facts_accuracy.py [--measurement data/measurements/<id>] [--labels eval/labels/saii_roles_27.json]
"""
import argparse
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_M = os.path.join(ROOT, "data", "measurements", "m-saii-at-20261212-200050")
DEFAULT_L = os.path.join(HERE, "labels", "saii_roles_27.json")
ROLES = ["recommended", "listed", "past_or_not_applicable", "negative", None]


def wilson(k, n, z=1.96):
    if n <= 0:
        return [0.0, 1.0]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def _norm(s):
    # the tolerance D1 documents (whitespace collapsed, * and ` ignored) is applied only in the "tolerant" count
    return re.sub(r"\s+", " ", re.sub(r"[*`]", "", s or "")).strip()


def verbatim(phrase, text):
    """(strict, tolerant, span_ok-able index) for a phrase in raw text; recomputed here, never read from the file."""
    if not phrase:
        return False, False
    return phrase in text, _norm(phrase) in _norm(text)


def run(mdir=DEFAULT_M, labels_path=DEFAULT_L):
    labels = json.load(open(labels_path, encoding="utf-8"))["labels"]
    fpath = os.path.join(mdir, "facts.json")
    if not os.path.exists(fpath):
        return {"status": "facts.json not there yet", "n_labels": len(labels)}
    facts = json.load(open(fpath, encoding="utf-8"))
    per = facts.get("per_answer") or {}
    raw = {}
    for lab in labels:
        p = os.path.join(mdir, "answers", lab["answer_id"] + ".json")
        raw[lab["answer_id"]] = (json.load(open(p, encoding="utf-8")).get("raw_text") or "") if os.path.exists(p) else ""

    rows, confusion = [], {}
    role_agree = rec_agree = place_agree = place_both = 0
    for lab in labels:
        aid = lab["answer_id"]
        pa = (per.get(aid) or {}).get("offer") or {}
        m_role = pa.get("role")
        m_rec = bool(pa.get("recommended"))
        m_place = pa.get("place")
        confusion.setdefault(lab["role"] or "none", {}).setdefault(m_role or "none", 0)
        confusion[lab["role"] or "none"][m_role or "none"] += 1
        ra = lab["role"] == m_role
        rc = lab["recommended"] == m_rec
        pl = (lab["place"] == m_place)
        role_agree += ra
        rec_agree += rc
        place_agree += pl
        if lab["place"] is not None and m_place is not None:
            place_both += 1
        rows.append({"answer_id": aid, "engine": lab["engine"], "label_role": lab["role"], "model_role": m_role,
                     "label_recommended": lab["recommended"], "model_recommended": m_rec,
                     "label_place": lab["place"], "model_place": m_place, "role_agree": ra, "recommended_agree": rc,
                     "place_agree": pl, "in_facts": aid in per})
    n = len(labels)

    # verbatim share over every fact of the measurement (recomputed from raw answers)
    all_raw = {}
    strict = tolerant = span_ok = span_tol = 0
    bad = []
    flist = facts.get("facts") or []
    for f in flist:
        aid = f.get("answer_id")
        if aid not in all_raw:
            p = os.path.join(mdir, "answers", str(aid) + ".json")
            all_raw[aid] = (json.load(open(p, encoding="utf-8")).get("raw_text") or "") if os.path.exists(p) else ""
        t = all_raw[aid]
        s, tol = verbatim(f.get("phrase"), t)
        strict += s
        tolerant += tol
        sp = f.get("span") or [None, None]
        ok_span = isinstance(sp, list) and len(sp) == 2 and isinstance(sp[0], int) and t[sp[0]:sp[1]] == f.get("phrase")
        span_ok += ok_span
        span_tol += bool(isinstance(sp, list) and len(sp) == 2 and isinstance(sp[0], int) and _norm(t[sp[0]:sp[1]]) == _norm(f.get("phrase")))
        if not s:
            bad.append({"fact_id": f.get("fact_id"), "tolerant_match": tol, "phrase": (f.get("phrase") or "")[:160]})
    nf = len(flist)
    file_valid = sum(1 for f in flist if ((f.get("validation") or {}).get("status") == "valid"))

    # the label's own phrase: does the model's mention fact cover it (overlap of spans)?
    overlap = 0
    for lab in labels:
        ms = [f for f in flist if f.get("answer_id") == lab["answer_id"] and f.get("kind") == "mention"]
        if any(isinstance(f.get("span"), list) and f["span"][0] < lab["span"][1] and lab["span"][0] < f["span"][1] for f in ms):
            overlap += 1

    by_engine = {}
    for e in sorted({r["engine"] for r in rows}):
        s = [r for r in rows if r["engine"] == e]
        by_engine[e] = {"n": len(s), "role_agree": sum(r["role_agree"] for r in s),
                        "recommended_agree": sum(r["recommended_agree"] for r in s),
                        "place_agree": sum(r["place_agree"] for r in s)}
    out = {
        "status": "ok",
        "measurement": os.path.basename(mdir.rstrip("/")),
        "extractor": facts.get("extractor"),
        "n_labels": n,
        "labelled_by_model": sum(1 for r in rows if r["in_facts"]),
        "role_agreement": {"k": role_agree, "n": n, "rate": round(role_agree / n, 4), "ci95_wilson": wilson(role_agree, n)},
        "recommended_agreement": {"k": rec_agree, "n": n, "rate": round(rec_agree / n, 4), "ci95_wilson": wilson(rec_agree, n)},
        "place_agreement": {"k": place_agree, "n": n, "rate": round(place_agree / n, 4), "ci95_wilson": wilson(place_agree, n),
                             "both_non_null": place_both, "rule": "equal including both null"},
        "confusion_label_by_model": confusion,
        "by_engine": by_engine,
        "phrases": {"facts": nf, "verbatim_strict": strict, "verbatim_tolerant": tolerant, "span_exact": span_ok, "span_tolerant": span_tol,
                     "file_says_valid": file_valid, "not_verbatim": bad,
                     "label_phrase_covered_by_model_mention": overlap},
        "disagreements": [r for r in rows if not (r["role_agree"] and r["recommended_agree"] and r["place_agree"])],
    }
    return out


def table(res):
    if res.get("status") != "ok":
        return res.get("status")
    lines = []
    c = res["confusion_label_by_model"]
    cols = sorted({k for v in c.values() for k in v})
    lines.append("label \\ model | " + " | ".join(cols))
    for r in sorted(c):
        lines.append(r + " | " + " | ".join(str(c[r].get(k, 0)) for k in cols))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--measurement", default=DEFAULT_M)
    ap.add_argument("--labels", default=DEFAULT_L)
    ap.add_argument("--out", default=os.path.join(HERE, "facts_accuracy.json"))
    a = ap.parse_args(argv)
    res = run(a.measurement, a.labels)
    json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if res.get("status") != "ok":
        print(res["status"])
        return 0
    for k in ("role_agreement", "recommended_agreement", "place_agreement"):
        v = res[k]
        print("%-22s %d/%d = %.1f%% [%.1f; %.1f]" % (k, v["k"], v["n"], 100 * v["rate"], 100 * v["ci95_wilson"][0], 100 * v["ci95_wilson"][1]))
    p = res["phrases"]
    print("phrases verbatim (strict) %d/%d, tolerant %d/%d, span exact %d/%d, span equal after markdown/whitespace normalisation %d/%d, file says valid %d" % (
        p["verbatim_strict"], p["facts"], p["verbatim_tolerant"], p["facts"], p["span_exact"], p["facts"], p["span_tolerant"], p["facts"], p["file_says_valid"]))
    print("label phrase covered by a model mention span: %d/%d" % (p["label_phrase_covered_by_model_mention"], res["n_labels"]))
    print(table(res))
    print("by engine", json.dumps(res["by_engine"]))
    for d in res["disagreements"]:
        print("DIS %s: role %s vs %s; rec %s vs %s; place %s vs %s" % (
            d["answer_id"], d["label_role"], d["model_role"], d["label_recommended"], d["model_recommended"], d["label_place"], d["model_place"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
