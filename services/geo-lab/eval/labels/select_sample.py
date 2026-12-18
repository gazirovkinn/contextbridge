"""Pick 30 ok answers of the SAII measurement for independent labelling.

Stratified: 15 gemini + 15 claude-cli; within each engine 8 German, 7 English
(filled from the other language if a stratum is short). Fixed seed 20261212.
Reads answers/ only; never opens parsed/.

Usage: python3 eval/labels/select_sample.py [measurement_dir]
"""
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GEO = HERE.parent.parent
DEFAULT = GEO / "data" / "measurements" / "m-saii-at-20261212-200050"
SEED = 20261212
PLAN = {"gemini": {"de": 8, "en": 7}, "claude-cli": {"de": 8, "en": 7}}


def main() -> None:
    mdir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    pool: dict = {}
    for f in sorted((mdir / "answers").glob("*.json")):
        a = json.loads(f.read_text(encoding="utf-8"))
        if not a.get("ok") or not (a.get("raw_text") or "").strip():
            continue
        pool.setdefault((a.get("engine"), a.get("language")), []).append(a["answer_id"])
    rng = random.Random(SEED)
    chosen = []
    for engine, langs in PLAN.items():
        picked = []
        for lang, k in langs.items():
            cands = sorted(pool.get((engine, lang), []))
            picked += rng.sample(cands, min(k, len(cands)))
        need = sum(langs.values()) - len(picked)
        if need > 0:
            rest = sorted(x for (e, _l), ids in pool.items() if e == engine for x in ids if x not in picked)
            picked += rng.sample(rest, min(need, len(rest)))
        chosen += sorted(picked)
    out = HERE / "saii_30_ids.json"
    out.write_text(json.dumps({"seed": SEED, "measurement": mdir.name, "plan": PLAN, "ids": chosen}, indent=2) + "\n", encoding="utf-8")
    for x in chosen:
        print(x)
    print(f"{len(chosen)} ids -> {out}")


if __name__ == "__main__":
    main()
