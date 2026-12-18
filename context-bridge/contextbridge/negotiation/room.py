"""Room mode (DESIGN 16.5): `cb room --me <id> [--top 3] [--seed S] [--negotiate N]`, `GET /api/room/{id}`.

Why a room and not "talk to one candidate after another": in agent marketplaces the first offer anchors the
decision (R6: first-offer bias of 60 to 100%). So the room
  1. collects ALL candidates first (every person card except me),
  2. shuffles them with the seed (the order carries no meaning),
  3. scores all of them in ONE pass by the code rule (`scoring.score_pair`) from public views only,
  4. ranks by score, ties broken by id (never by arrival order), cuts the shortlist at `top`.
No model call happens in steps 1-4 and no name goes to any model. `--negotiate N` then runs full negotiations
(`run_negotiation`) with the top N, each a separate run with its own state.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from ..card import PROJECT_DIR, load_card
from ..policy import public_view
from . import matchmaker as mm
from .scoring import asked_match_weight, score_pair

PERSONAS_DIR = PROJECT_DIR / "personas"
ROOM_PEOPLE = ("mira", "jonas", "leila", "tomas")
METHOD = ("all candidates collected, shuffled, scored in one pass by the code rule, names hidden from any model")


def _card(pid: str, personas_dir: Path) -> dict:
    return load_card(Path(personas_dir) / pid / "card.json")


def candidate_ids(me: str, personas_dir: Path = PERSONAS_DIR) -> list[str]:
    """Every person card in personas/ except me (companies and services are not teammates)."""
    out = []
    for p in sorted(Path(personas_dir).iterdir()):
        if p.is_dir() and p.name != me and (p / "card.json").exists():
            if _card(p.name, personas_dir)["owner"].get("kind") == "person":
                out.append(p.name)
    return out


def rank(me_view: dict, views: list[dict], seed: int = 7, match_weight: float | None = None) -> list[dict]:
    """One pass over all candidate views (already collected), after a seeded shuffle. Pure code."""
    pool = list(views)
    random.Random(seed).shuffle(pool)
    labels = mm.topic_labels()
    scored = []
    for v in pool:                       # one pass: every candidate is scored before any is ranked
        s = score_pair(me_view, v, labels=labels, match_weight=match_weight)
        d = s["detail"]
        o = v["owner"]
        scored.append({"id": o["id"], "display_name": o.get("display_name"), "kind": o.get("kind"),
                       "score": s["score"], "verdict": s["verdict"],
                       "score_parts": {k: s["score_parts"][k] for k in
                                       ("overlap", "complementarity", "model_adjustment", "coverage_a",
                                        "coverage_b", "asked_match_weight")},
                       "overlap_topics": s["overlap_topics"],
                       "covers_my_needs": d["coverage_a"]["covered"],
                       "i_cover_their_needs": d["coverage_b"]["covered"],
                       "asked_only_topics": s["asked_only_topics"]["b"]})
    return sorted(scored, key=lambda c: (-c["score"], c["id"]))


def room(me: str, top: int = 3, seed: int = 7, personas_dir: str | Path | None = None,
         candidates: list[str] | None = None, match_weight: float | None = None) -> dict:
    personas_dir = Path(personas_dir or PERSONAS_DIR)
    me_view = public_view(_card(me, personas_dir))
    ids = list(candidates) if candidates is not None else candidate_ids(me, personas_dir)
    views = [public_view(_card(c, personas_dir)) for c in ids if c != me]   # collect all first
    ranked = rank(me_view, views, seed=seed, match_weight=match_weight)
    return {"me": me, "seed": seed, "top": top, "method": METHOD, "pool_size": len(ranked),
            "asked_match_weight": asked_match_weight(match_weight), "model_calls": 0,
            "candidates": ranked[:max(0, int(top))]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cb room", description="Rank all candidates for one person (code only)")
    ap.add_argument("--me", required=True)
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--negotiate", type=int, default=0, help="then run full negotiations with the top N")
    ap.add_argument("--backend", default="mock")
    ap.add_argument("--model", default=None)
    ap.add_argument("--rounds", type=int, default=3, choices=[1, 2, 3])
    ap.add_argument("--runs-dir", default=None)
    ap.add_argument("--state-dir", default=None)
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    r = room(a.me, top=a.top, seed=a.seed)
    if a.json:
        import json
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(f"room for {r['me']} (seed {r['seed']}, {r['pool_size']} candidates; {r['method']})")
        for k, c in enumerate(r["candidates"], 1):
            print(f"  {k}. {c['id']:<8} {c['score']:>3} {c['verdict']:<9} covers my needs: "
                  f"{', '.join(c['covers_my_needs']) or '-'}; I cover theirs: "
                  f"{', '.join(c['i_cover_their_needs']) or '-'}; shared: {', '.join(c['overlap_topics']) or '-'}")
    if a.negotiate > 0:
        from .orchestrator import _result_line, run_negotiation
        for c in r["candidates"][:a.negotiate]:
            res = run_negotiation(a.me, c["id"], backend=a.backend, model=a.model, rounds=a.rounds,
                                  runs_dir=a.runs_dir, state_dir=a.state_dir, quiet=True, audit=a.audit,
                                  source=f"cb room --negotiate (C3), backend {a.backend}")
            print(f"  negotiated {res['run_id']}: {_result_line(res)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
