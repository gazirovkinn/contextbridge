"""Parser accuracy against the independent hand labels (eval/labels/saii_30.json).

Re-runnable, standard library only, no model calls. Compares two parser outputs with the labels:
  stored  = the parsed/<answer_id>.json records on disk (what report.json is built from);
  reparse = geolab.parser.parse_answer run now on answers/ + offer.json + entities.json
            (pure function; sentiment is filled by the LLM judge later, so it is not measured here).

Usage (from geo-lab/):
  python3 eval/parser_accuracy.py [--measurement DIR] [--labels FILE] [--json OUT] [--no-reparse]

Brand matching rule (name level, stated so the number can be argued with):
  1. normalise: Unicode accent fold, casefold, '&' -> 'and', every non-alphanumeric char -> space,
     drop legal suffixes (gmbh, ag, ev, e v, verein, ltd, inc) and a leading 'the';
  2. a label item 'A / B (C)' has aliases A, B and C (a fused item such as 'AI Society Vienna / SAII'
     matches either name);
  3. two names match if equal after normalising, or if the shorter one's tokens occur as a contiguous
     whole-word run inside the longer one ('TU Wien' ~ 'TU Wien Academy'), or equal with spaces removed
     ('Blckalpaca' ~ 'Blck Alpaca'), or a shorter name of 2+ tokens whose tokens all occur in order in the
     longer one ('WU Skills Academy' ~ 'WU Vienna Skills Academy'); a one-token name that is a generic
     word (ai, wien, vienna, austria, wu, tu, data, digital, it, a, free ...) matches only exactly;
  4. look-alike rule: a parser name that is the offer's declared look-alike (AI Society Vienna,
     aisocietyvienna) never matches an offer alias (SAII ...) and vice versa;
  5. each label item counts once: parser names that hit an item already matched are 'duplicates',
     not false positives; parser names that hit no item are false positives.
  precision = matched items / (matched items + false positives); recall = matched items / label items.
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
GEO = HERE.parent
DEFAULT_M = GEO / "data" / "measurements" / "m-saii-at-20261212-200050"
DEFAULT_LABELS = HERE / "labels" / "saii_30.json"

OFFER_KEYS = {"saii", "saii wu", "saii at", "solutions for ai integration", "saii talks", "saii learn"}
LOOKALIKE_KEYS = {"ai society vienna", "aisocietyvienna", "aisocietyvienna tech", "ai society vienna tech"}
GENERIC = {"ai", "wien", "vienna", "austria", "wu", "tu", "data", "digital", "it", "a", "free", "the",
           "community", "club", "events", "luma", "academy", "uni", "university", "you", "best", "note"}
LEGAL = {"gmbh", "ag", "ev", "verein", "ltd", "inc", "e"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold().replace("&", " and ")
    s = s.replace("ß", "ss")
    toks = re.sub(r"[^0-9a-z]+", " ", s).split()
    toks = [t for t in toks if t not in LEGAL]
    if toks and toks[0] == "the":
        toks = toks[1:]
    return " ".join(toks)


def aliases(item: str) -> list[str]:
    parts = []
    for p in re.split(r"\s+/\s+", item):
        m = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", p)
        if m:
            parts += [m.group(1), m.group(2)]
        else:
            parts.append(p)
    return [k for k in (norm(p) for p in parts) if k]


def is_offer_key(k: str) -> bool:
    return k in OFFER_KEYS or k.startswith("saii ")


def is_lookalike_key(k: str) -> bool:
    return k in LOOKALIKE_KEYS or k.startswith("ai society vienna")


def contains(long: str, short: str) -> bool:
    return re.search(r"(^| )" + re.escape(short) + r"( |$)", long) is not None


def names_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if (is_offer_key(a) and is_lookalike_key(b)) or (is_lookalike_key(a) and is_offer_key(b)):
        return False
    if a == b or a.replace(" ", "") == b.replace(" ", ""):
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if " " not in short and (short in GENERIC or len(short) < 3):
        return False
    if contains(long, short):
        return True
    st, lt = short.split(), long.split()
    if len(st) >= 2:
        it = iter(lt)
        return all(t in it for t in st)
    return False


def item_matches(item: str, name: str) -> bool:
    k = norm(name)
    return any(names_match(al, k) for al in aliases(item))


def wilson(k: int, n: int, z: float = 1.959964) -> list | None:
    if n <= 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def rate(k: int, n: int) -> float | None:
    return round(k / n, 4) if n else None


def brand_names(rec: dict) -> list[str]:
    return [b.get("name_raw") or "" for b in rec.get("brands") or []]


def compare(labels: list[dict], parsed: dict[str, dict], with_sentiment: bool) -> dict:
    tp = fp = fn = tn = 0
    pos_n = pos_exact = 0
    b_tp = b_fp = b_fn = b_dup = 0
    fp_names: dict[str, int] = {}
    first_n = first_agree = 0
    id_n = id_agree = 0
    id_measured = False
    s_n = s_agree = 0
    dis = []
    missing = []
    for lab in labels:
        aid = lab["answer_id"]
        rec = parsed.get(aid)
        if rec is None:
            missing.append(aid)
            continue
        d = {"answer_id": aid}
        lm, pm = bool(lab["offer_mentioned"]), bool(rec.get("offer_mentioned"))
        if lm and pm:
            tp += 1
        elif lm:
            fn += 1
        elif pm:
            fp += 1
        else:
            tn += 1
        if lm != pm:
            d["mention"] = {"label": lm, "parser": pm}
        lp, pp = lab.get("offer_position"), rec.get("offer_position")
        if lp is not None or pp is not None:
            pos_n += 1
            if lp == pp:
                pos_exact += 1
            else:
                d["position"] = {"label": lp, "parser": pp}
        items = lab.get("brands") or []
        names = brand_names(rec)
        matched = set()
        fps = []
        for nm in names:
            hit = next((i for i, it in enumerate(items) if item_matches(it, nm)), None)
            if hit is None:
                fps.append(nm)
            elif hit in matched:
                b_dup += 1
            else:
                matched.add(hit)
        b_tp += len(matched)
        b_fp += len(fps)
        b_fn += len(items) - len(matched)
        for nm in fps:
            fp_names[nm] = fp_names.get(nm, 0) + 1
        missed = [it for i, it in enumerate(items) if i not in matched]
        if missed or fps:
            d["brands"] = {"missed": missed, "extra": fps}
        if items and names:
            first_n += 1
            if item_matches(items[0], names[0]):
                first_agree += 1
            else:
                d["first_place"] = {"label": items[0], "parser": names[0]}
        if "identity" in rec:
            id_measured = True
            id_n += 1
            if rec.get("identity") == lab.get("identity"):
                id_agree += 1
            else:
                d["identity"] = {"label": lab.get("identity"), "parser": rec.get("identity")}
        if with_sentiment and lm and pm:
            s_n += 1
            ps = rec.get("sentiment_label")
            if ps == lab.get("sentiment"):
                s_agree += 1
            else:
                d["sentiment"] = {"label": lab.get("sentiment"), "parser": ps}
        if len(d) > 1:
            dis.append(d)
    n = tp + fp + fn + tn
    out = {
        "n": n,
        "mention": {"accuracy": rate(tp + tn, n), "accuracy_wilson": wilson(tp + tn, n),
                    "precision": rate(tp, tp + fp), "precision_wilson": wilson(tp, tp + fp),
                    "recall": rate(tp, tp + fn), "recall_wilson": wilson(tp, tp + fn),
                    "wilson": wilson(tp + tn, n), "tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "position": {"n": pos_n, "exact": pos_exact, "rate": rate(pos_exact, pos_n),
                     "wilson": wilson(pos_exact, pos_n)},
        "brands": {"precision": rate(b_tp, b_tp + b_fp), "recall": rate(b_tp, b_tp + b_fn),
                   "tp": b_tp, "fp": b_fp, "fn": b_fn, "duplicates": b_dup,
                   "top_false_positive_names": sorted(fp_names.items(), key=lambda x: -x[1])[:15],
                   "rule": "see module docstring: normalise, aliases per item, whole-word containment, "
                           "generic one-token names exact only, offer and look-alike never cross-match, "
                           "one hit per label item"},
        "first_place": {"n": first_n, "agree": first_agree, "rate": rate(first_agree, first_n),
                        "wilson": wilson(first_agree, first_n)},
        "identity": ({"measured": True, "n": id_n, "agree": id_agree, "rate": rate(id_agree, id_n),
                      "wilson": wilson(id_agree, id_n)} if id_measured else
                     {"measured": False, "note": "not measured: parsed records have no identity field"}),
        "sentiment": ({"measured": True, "n": s_n, "agree": s_agree, "rate": rate(s_agree, s_n)}
                      if with_sentiment else
                      {"measured": False, "note": "not measured: sentiment is set by the LLM judge after parsing"}),
        "disagreements": dis,
        "parsed_missing": missing,
    }
    return out


def load_parsed(mdir: Path, ids: list[str]) -> dict:
    out = {}
    for aid in ids:
        f = mdir / "parsed" / f"{aid}.json"
        if f.exists():
            out[aid] = json.loads(f.read_text(encoding="utf-8"))
    return out


def reparse(mdir: Path, ids: list[str]) -> tuple[dict, str]:
    sys.path.insert(0, str(GEO))
    from geolab import parser  # noqa: E402  (pure function, no model calls)
    offer = json.loads((mdir / "offer.json").read_text(encoding="utf-8"))
    ef = mdir / "entities.json"
    ents = json.loads(ef.read_text(encoding="utf-8")) if ef.exists() else None
    out = {}
    for aid in ids:
        a = json.loads((mdir / "answers" / f"{aid}.json").read_text(encoding="utf-8"))
        out[aid] = parser.parse_answer(a, offer, ents)
    return out, getattr(parser, "PARSER_VERSION", "?")


def fmt_pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def fmt_ci(ci):
    return "" if not ci else f" [Wilson 95%: {100 * ci[0]:.1f}-{100 * ci[1]:.1f}%]"


def print_block(title: str, r: dict) -> None:
    m = r["mention"]
    print(f"== {title} ==")
    print(f"n compared: {r['n']}" + (f"  (missing parsed: {', '.join(r['parsed_missing'])})" if r["parsed_missing"] else ""))
    print(f"mention: accuracy {fmt_pct(m['accuracy'])}{fmt_ci(m['accuracy_wilson'])}; "
          f"precision {fmt_pct(m['precision'])}{fmt_ci(m['precision_wilson'])}; "
          f"recall {fmt_pct(m['recall'])}{fmt_ci(m['recall_wilson'])}  (tp {m['tp']}, fp {m['fp']}, fn {m['fn']}, tn {m['tn']})")
    p = r["position"]
    print(f"offer position exact match: {p['exact']}/{p['n']} = {fmt_pct(p['rate'])}{fmt_ci(p['wilson'])}")
    b = r["brands"]
    print(f"brands (name level): precision {fmt_pct(b['precision'])}, recall {fmt_pct(b['recall'])} "
          f"(matched items {b['tp']}, parser extras {b['fp']}, missed items {b['fn']}, duplicate hits {b['duplicates']})")
    print("  most frequent parser extras: " + ", ".join(f"{k!r}x{v}" for k, v in b["top_false_positive_names"]))
    f = r["first_place"]
    print(f"first-place brand agreement: {f['agree']}/{f['n']} = {fmt_pct(f['rate'])}{fmt_ci(f['wilson'])}")
    i = r["identity"]
    print("identity agreement: " + (f"{i['agree']}/{i['n']} = {fmt_pct(i['rate'])}{fmt_ci(i['wilson'])}"
                                    if i.get("measured") else i["note"]))
    s = r["sentiment"]
    print("sentiment agreement (both say mentioned): " + (f"{s['agree']}/{s['n']} = {fmt_pct(s['rate'])}"
                                                          if s.get("measured") else s["note"]))
    print(f"disagreements ({len(r['disagreements'])} answers):")
    for d in r["disagreements"]:
        parts = []
        for k in ("mention", "position", "first_place", "identity", "sentiment"):
            if k in d:
                parts.append(f"{k}: label={d[k]['label']!r} parser={d[k]['parser']!r}")
        if "brands" in d:
            parts.append(f"brands missed={len(d['brands']['missed'])} extra={len(d['brands']['extra'])}")
        print(f"  {d['answer_id']}: " + "; ".join(parts))
    print()


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--measurement", default=str(DEFAULT_M))
    ap.add_argument("--labels", default=str(DEFAULT_LABELS))
    ap.add_argument("--json", default=str(HERE / "parser_accuracy.json"))
    ap.add_argument("--no-reparse", action="store_true")
    a = ap.parse_args(argv)
    mdir = Path(a.measurement)
    lab = json.loads(Path(a.labels).read_text(encoding="utf-8"))
    labels = lab["labels"]
    ids = [x["answer_id"] for x in labels]
    stored = load_parsed(mdir, ids)
    versions = sorted({r.get("parser_version", "?") for r in stored.values()})
    res = compare(labels, stored, with_sentiment=True)
    res.update({"source": "stored parsed/ records", "parser_versions": versions,
                "measurement": mdir.name, "labels": str(Path(a.labels).name),
                "generated_at": datetime.datetime.now().isoformat(timespec="seconds")})
    print(f"labels: {a.labels} ({len(labels)} answers, labeller {lab.get('labeller')})")
    print_block(f"stored parsed/ records, parser_version {', '.join(versions) or '-'}", res)
    if not a.no_reparse:
        try:
            rp, ver = reparse(mdir, ids)
            r2 = compare(labels, rp, with_sentiment=False)
            r2.update({"source": "geolab.parser.parse_answer now", "parser_versions": [ver]})
            res["reparse"] = r2
            print_block(f"re-parse with current geolab/parser.py ({ver})", r2)
        except Exception as e:  # parser is being edited by another builder; report, do not fail
            res["reparse"] = {"error": f"{type(e).__name__}: {e}"}
            print(f"re-parse failed: {type(e).__name__}: {e}")
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"json -> {a.json}")
    return res


if __name__ == "__main__":
    main()
