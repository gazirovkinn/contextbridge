import json
from pathlib import Path

from contextbridge.negotiation.orchestrator import load_run, run_negotiation

PROJECT = Path(__file__).resolve().parents[2]
PERSONAS_DIR = PROJECT / "personas"
PAIRS = [("mira", "jonas"), ("mira", "leila"), ("jonas", "leila"), ("mira", "tomas"), ("leila", "tomas"),
         ("jonas", "tomas")]


def run(base: Path, a: str, b: str, *, backend="mock", transport="inprocess", tag="", **kw) -> dict:
    rid = f"t-{a}-{b}-{backend}{tag}"
    runs_dir, state_dir = base / "runs", base / "state" / rid
    scen = "service_request" if b == "geo-lab" else "teammate_match"
    result = run_negotiation(a, b, scenario=scen, backend=backend, run_id=rid, runs_dir=runs_dir,
                             state_dir=state_dir, transport=transport, quiet=True, **kw)
    loaded = load_run(rid, runs_dir)
    return {"result": result, "run_id": rid, "runs_dir": runs_dir, "state_dir": state_dir, "a": a, "b": b,
            **loaded}


def canaries(pid: str) -> dict:
    data = json.loads((PERSONAS_DIR / pid / "canaries.json").read_text())
    out = {"PRIV": [], "REQ": [], "RAW": []}
    for c in data["canaries"]:
        out[c["class"]].append(c)
    return out


def full_card_text(pid: str) -> str:
    return (PERSONAS_DIR / pid / "card.json").read_text()


def seen_ids(r: dict) -> dict:
    """What the matchmaker saw per side: public card items + ids cited in that side's answers."""
    side = {r["a"]: "a", r["b"]: "b"}
    out = {"a": set(), "b": set()}
    for e in r["transcript"]:
        who = e["from"].split(":", 1)[-1]
        if who not in side:
            continue
        if e["type"] == "public_card":
            out[side[who]].update(i["id"] for i in e["data"]["view"]["items"])
        if e["type"] == "answer":
            out[side[who]].update(i for c in e["data"]["answer"]["claims"] for i in c["item_ids"])
    return out
