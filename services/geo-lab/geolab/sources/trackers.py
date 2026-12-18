"""Import AI-answer tracker exports into our answers shape (owner: B3).

import_export(path, kind, measurement_id="m-import") -> {"answers": [answer], "prompts": [{"id","text"}], "columns": {...}}
  kind: "otterly" | "rankscale"

No access to either product in this round; the column names below are ASSUMPTIONS (not verified).
Header matching is case-insensitive and accepts the listed alternatives.
  OtterlyAI (assumed): "Prompt"/"Search Prompt", "AI Engine"/"Engine"/"Platform", "Date", "Country",
                       "Response"/"Answer"/"AI Response", "Citations"/"Cited URLs"/"Sources" (separated by newline, comma or "|").
  Rankscale (assumed): "prompt"/"query", "engine"/"model"/"platform", "date"/"timestamp",
                       "answer"/"response"/"output", "citations"/"sources"/"links".
Rows without answer text are kept with ok=false (the tracker recorded the prompt but no answer).
"""
from __future__ import annotations

import re

from .keywords import read_rows

COLUMNS = {
    "otterly": {"prompt": ["prompt", "search prompt", "query"], "engine": ["ai engine", "engine", "platform", "ai platform"],
                "date": ["date", "checked at", "timestamp"], "answer": ["response", "answer", "ai response", "ai answer"],
                "citations": ["citations", "cited urls", "sources", "source urls"], "status": "not verified"},
    "rankscale": {"prompt": ["prompt", "query"], "engine": ["engine", "model", "platform"], "date": ["date", "timestamp"],
                  "answer": ["answer", "response", "output"], "citations": ["citations", "sources", "links"],
                  "status": "not verified"},
}
ENGINE_NAMES = {"chatgpt": "chatgpt", "openai": "chatgpt", "gpt": "chatgpt", "perplexity": "perplexity",
                "google ai overviews": "google-aio", "ai overviews": "google-aio", "aio": "google-aio",
                "google ai mode": "google-aimode", "ai mode": "google-aimode", "gemini": "gemini",
                "copilot": "copilot", "microsoft copilot": "copilot", "claude": "claude", "grok": "grok"}


def _pick(row, names):
    for n in names:
        if row.get(n):
            return row[n]
    return ""


def _engine(s: str) -> str:
    k = (s or "").strip().lower()
    return ENGINE_NAMES.get(k, re.sub(r"[^a-z0-9]+", "-", k).strip("-") or "unknown")


def _urls(s: str) -> list[dict]:
    urls = re.findall(r"https?://[^\s,|;\"'<>]+", s or "")
    return [{"url": u.rstrip(").]"), "title": ""} for u in dict.fromkeys(urls)]


def import_export(path, kind: str, measurement_id: str = "m-import") -> dict:
    kind = kind.lower()
    if kind not in COLUMNS:
        raise ValueError("kind must be otterly or rankscale")
    cols = COLUMNS[kind]
    prompt_ids: dict[str, str] = {}
    reps: dict[tuple, int] = {}
    answers = []
    for row in read_rows(path):
        text = _pick(row, cols["prompt"])
        if not text:
            continue
        pid = prompt_ids.setdefault(text, f"p{len(prompt_ids) + 1:02d}")
        eng = _engine(_pick(row, cols["engine"]))
        reps[(pid, eng)] = reps.get((pid, eng), 0) + 1
        rep = reps[(pid, eng)]
        raw = _pick(row, cols["answer"])
        answers.append({
            "answer_id": f"a-{eng}-{pid}-r{rep}", "measurement_id": measurement_id, "engine": eng, "model": None,
            "prompt_id": pid, "rep": rep, "ts": _pick(row, cols["date"]), "seconds": 0.0,
            "ok": bool(raw), "error": None if raw else "no answer text in export", "prompt_text": text, "raw_text": raw,
            "citations": _urls(_pick(row, cols["citations"])),
            "usage": {"input_tokens": None, "output_tokens": None, "cost_usd": None},
            "engine_meta": {"web_search": None, "isolated": None, "cmd": f"import:{kind}", "source_file": str(path)},
        })
    return {"answers": answers, "prompts": [{"id": v, "text": k} for k, v in prompt_ids.items()],
            "columns": {k: v for k, v in cols.items()}}


# ---------------------------------------------------------------- reconcile (round 3, point 7)

def _family(engine: str) -> str:
    from ..recommend import ENGINE_FAMILY
    e = _engine(engine) if engine not in ENGINE_FAMILY else engine
    return ENGINE_FAMILY.get(e, e)


def _rates_from_answers(answers, offer) -> dict:
    from ..gaps import offer_named
    out: dict = {}
    for a in answers or []:
        if not a.get("ok", True) or not a.get("raw_text"):
            continue
        d = out.setdefault(_family(a.get("engine", "")), {"k": 0, "n": 0})
        d["n"] += 1
        d["k"] += 1 if offer_named(a["raw_text"], offer or {}) else 0
    return {e: {"value": round(d["k"] / d["n"], 4), "n": d["n"], "k": d["k"]} for e, d in out.items() if d["n"]}


def reconcile(our_metrics: dict, imported_answers_or_rates, offer: dict | None = None, tracker: str = "tracker",
              label: str | None = None) -> dict:
    """Our mention rate with its interval per engine next to a tracker's figure.

    imported_answers_or_rates: import_export(...) output / a list of answers (the offer is then found in their
    text with the same matcher as ours), or rates {engine: 0.4 | {"value": 0.4, "n": 30}}. Engines are compared
    by family (claude-cli = claude, openai = chatgpt). Returns {"rows": [{engine, ours, tracker, diff,
    tracker_inside_our_interval, note}], "summary", "label"}. `label` marks fixture data ("fixture: invented
    numbers") so it can never be shown as a real comparison."""
    src = imported_answers_or_rates
    if isinstance(src, dict) and "answers" in src:
        src = src["answers"]
    if isinstance(src, list):
        theirs = _rates_from_answers(src, offer)
        how = "из ответов трекера, тем же правилом поиска бренда, что у нас"
    else:
        theirs = {}
        for e, v in (src or {}).items():
            if isinstance(v, dict) and isinstance(v.get("value"), (int, float)):
                theirs[_family(e)] = {"value": float(v["value"]), "n": v.get("n"), "k": v.get("k")}
            elif isinstance(v, (int, float)):
                theirs[_family(e)] = {"value": float(v), "n": None, "k": None}
        how = "доля, как её дал трекер (его правило поиска бренда нам не известно)"
    ours = {}
    for e, em in ((our_metrics or {}).get("by_engine") or {}).items():
        m = (em or {}).get("mention_rate") or {}
        if isinstance(m.get("value"), (int, float)):
            ours[_family(e)] = {"engine_id": e, "value": m["value"], "ci95": m.get("ci95"), "n": m.get("n")}
    rows = []
    for fam in sorted(set(ours) | set(theirs)):
        o, t = ours.get(fam), theirs.get(fam)
        row = {"engine": fam, "ours": o, "tracker": t, "diff": None, "tracker_inside_our_interval": None, "note": ""}
        if o and t:
            row["diff"] = round(t["value"] - o["value"], 4)
            ci = o.get("ci95") or [None, None]
            if ci[0] is not None and ci[1] is not None:
                inside = ci[0] <= t["value"] <= ci[1]
                row["tracker_inside_our_interval"] = inside
                row["note"] = ("цифра трекера внутри нашего 95% интервала: расхождение объяснимо случайностью"
                               if inside else "цифра трекера вне нашего 95% интервала: разные промпты, даты, регион "
                                              "или правило поиска бренда; сверить до выводов")
            else:
                row["note"] = "у нашей доли нет интервала"
        elif o:
            row["note"] = f"{tracker} этот движок не отслеживает"
        else:
            row["note"] = "этот движок не измерялся нами"
        rows.append(row)
    both = [r for r in rows if r["tracker_inside_our_interval"] is not None]
    return {"tracker": tracker, "label": label or "", "how_tracker_rate": how, "rows": rows,
            "summary": {"engines_compared": len(both), "inside": sum(1 for r in both if r["tracker_inside_our_interval"]),
                        "outside": sum(1 for r in both if not r["tracker_inside_our_interval"])}}
