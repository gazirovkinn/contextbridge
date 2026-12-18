"""Negotiation orchestrator: `cb negotiate`, `cb demo`, `run_negotiation(...)`, `record_consent(...)`.

Writes runs/<run_id>/{transcript.jsonl, result.json, meta.json} (validated against B1's schemas) and, after
both parties confirmed a match, runs/<run_id>/reveal.json. Prints a compact play-by-play to the terminal.
"""
from __future__ import annotations

import argparse
import json
import re
import secrets
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ..backends import get_backend
from ..card import PROJECT_DIR, atomic_write_text, find_persona_card, load_card, schema_errors
from ..policy import guard_outbound
from . import matchmaker  # noqa: F401  (registers mock tasks)
from .endpoints import _backend_opts, make_party

RUNS_DIR = PROJECT_DIR / "runs"
STATE_DIR = PROJECT_DIR / "state"
PERSONAS = ("mira", "jonas", "leila", "tomas", "aiclub")
SCENARIOS = {"teammate_match": "teammate_match", "teammate": "teammate_match",
             "service_request": "service_request", "service": "service_request"}
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_CONSENT_LOCK = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id(a: str, b: str) -> str:
    return f"run-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{a}-{b}-{secrets.token_hex(2)}"


def safe_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id) or ".." in run_id:
        raise ValueError(f"invalid run id {run_id!r}")
    return run_id


class RunContext:
    def __init__(self, *, run_id, run_dir: Path, scenario, rounds, backend_name, model, mm_backend,
                 policy_mode, consent_timeout, on_event=None, quiet=True, guard=None, auto_policy=False):
        self.run_id, self.run_dir, self.scenario, self.rounds = run_id, run_dir, scenario, rounds
        self.backend_name, self.model, self.mm_backend = backend_name, model, mm_backend
        self.policy_mode, self.consent_timeout = policy_mode, consent_timeout
        self.on_event, self.quiet = on_event, quiet
        self.auto_policy = bool(auto_policy)
        self.seq, self.model_calls, self.tokens_in, self.tokens_out = 0, 0, None, None
        self.disclosure_requests, self.guard_violations = 0, 0
        self.flags = 0                 # injection flags on messages received in this run (DESIGN 16.3)
        self.mm_stats: dict = {}       # sanitize_context: sanitized_sentences, removed
        self.names = {}
        self._lock = threading.Lock()
        self.transcript_path = run_dir / "transcript.jsonl"
        self.guard = guard or (lambda payload: (payload, 0))

    # ------------------------------------------------------------ events
    def emit(self, round_no, phase, frm, to, typ, text, data=None, refs=None, call=None) -> dict:
        with self._lock:
            ev = {"seq": self.seq, "ts": now_iso(), "run_id": self.run_id, "round": int(round_no), "phase": phase,
                  "from": frm, "to": to, "type": typ, "text": str(text or "")[:4000], "data": data or {},
                  "refs": list(refs or []), "call": call}
            self.seq += 1
            with open(self.transcript_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if not self.quiet:
            line = f"[r{ev['round']} {phase:<7}] {frm} -> {to} {typ}: {ev['text']}".replace("\n", " ")
            print(line[:200] + ("..." if len(line) > 200 else ""), flush=True)
        if self.on_event:
            try:
                self.on_event(ev)
            except Exception:
                pass
        return ev

    # ------------------------------------------------------------ accounting
    def _usage(self, usage: dict | None):
        usage = usage or {}
        for k, attr in (("tokens_in", "tokens_in"), ("tokens_out", "tokens_out")):
            v = usage.get(k)
            if isinstance(v, int):
                setattr(self, attr, (getattr(self, attr) or 0) + v)

    def count(self, res) -> None:
        with self._lock:
            self.model_calls += 1
            self._usage(getattr(res, "usage", None))

    def count_basis(self, obj: dict, local: bool = False) -> None:
        """Statistics only (DESIGN 18.4): the sender's basis never drives a decision. Runs before validation,
        so it accepts nothing but plain non-negative ints from it."""
        basis = (obj or {}).get("basis") if isinstance(obj, dict) else None
        if isinstance(basis, dict) and basis:
            with self._lock:
                self.model_calls += 1
                self._usage(basis.get("usage") if isinstance(basis.get("usage"), dict) else None)
                # guard counters of a received answer are not read (S-A3: they no longer cross the boundary);
                # an owner's own question carries them in its local basis
                gv = basis.get("guard_violations") if local else None
                if isinstance(gv, int) and not isinstance(gv, bool) and 0 <= gv <= 100000:
                    self.guard_violations += gv

    def owner_local(self, P) -> dict | None:
        """Guard bookkeeping of the ANSWERING owner's own runtime (S-A3): read from that owner's local agent (in
        process) or its local guard log (the `cb serve` process writes it into the same state dir). Recorded in the
        transcript as data.owner_local for the owner; never taken from the received Answer."""
        from ..agent import read_guard_log
        if getattr(P.endpoint, "transport", "") == "inprocess":
            e = getattr(P.local, "last_local", None)
        else:
            es = read_guard_log(P.local.store.dir.parent, P.id, self.run_id)
            e = es[-1] if es else None
        if not e:
            return None
        return {k: e.get(k) for k in ("guard_violations", "dropped_claims", "answer_replaced")}

    @staticmethod
    def call_of(res) -> dict:
        return {"engine": res.engine, "model": res.model, "seconds": round(float(res.seconds or 0), 3)}

    @staticmethod
    def call_of_basis(obj: dict) -> dict | None:
        b = (obj or {}).get("basis") or {}
        if not b:
            return None
        return {"engine": b.get("engine") or "unknown", "model": b.get("model") or "unknown",
                "seconds": round(float(b.get("seconds") or 0), 3)}

    # ------------------------------------------------------------ consent waiting
    def wait_disclosure(self, owner_party, request_id: str, requester: str) -> dict:
        st = owner_party.endpoint.disclosure_status(request_id, requester)
        if st["status"] == "pending" and self.policy_mode == "web" and self.consent_timeout > 0:
            self.emit(2, "gaps", "system", f"owner:{owner_party.id}", "note",
                      f"Waiting up to {int(self.consent_timeout)} s for {owner_party.id}'s decision on {request_id}",
                      data={"request_id": request_id, "waiting_seconds": self.consent_timeout})
            deadline = time.time() + self.consent_timeout
            while st["status"] == "pending" and time.time() < deadline:
                time.sleep(0.4)
                st = owner_party.endpoint.disclosure_status(request_id, requester)
        if st["status"] == "pending":  # owner-side bookkeeping by the owner's own local runtime
            owner_party.local.store.decide(request_id, "expired", "timeout")
            st = owner_party.endpoint.disclosure_status(request_id, requester)
        return st


def _guard_with(parties) -> callable:
    """Outbound guard over matchmaker output, per owner: hidden = everything not in that owner's view for the
    other party. Run by each owner's own local agent."""
    def guard(payload):
        total = 0
        for P, other in parties:
            view = P.local.view_for(other.agent_id)
            payload, viol = guard_outbound(payload, P.local._card, view)
            total += len(viol)
        return payload, total
    return guard


def run_negotiation(a: str, b: str, *, scenario: str = "teammate_match", backend: str = "mock",
                    model: str | None = None, rounds: int = 3, transport: str = "inprocess",
                    run_id: str | None = None, runs_dir: str | Path | None = None,
                    state_dir: str | Path | None = None, policy_mode: str = "batch", consent_timeout: float = 30.0,
                    on_event=None, quiet: bool = True, kept: bool = False, source: str | None = None,
                    audit: bool = False, auto_policy: bool = False, consent_label: str | None = None) -> dict:
    """`audit=True` (DESIGN 16.8) wraps the backends of both agents and of the matchmaker in AuditBackend and
    writes every model input to runs/<id>/model_inputs.jsonl (roles: matchmaker, agent:<a>, agent:<b>).
    `auto_policy` (DESIGN 18.1, default False): approve rules of the owners' consent policies are applied only when
    True; otherwise every on_request item waits for the owner (batch mode: the request expires, nothing is
    disclosed). `consent_label` names the mode in meta.json and the transcript (cb demo: "auto_policy (demo
    recording)")."""
    auto_policy = bool(auto_policy)
    consent_mode = consent_label or ("auto_policy" if auto_policy else "owner only (auto_policy off)")
    scenario = SCENARIOS.get(scenario, scenario)
    if scenario not in ("teammate_match", "service_request"):
        raise ValueError(f"unknown scenario {scenario!r}")
    from . import setting
    rounds_max = max(1, min(3, int(setting("rounds_max", 3))))
    rounds = max(1, min(rounds_max, int(rounds)))   # hard cap in code (DESIGN 16.4)
    run_id = safe_run_id(run_id or new_run_id(a, b))
    run_dir = Path(runs_dir or RUNS_DIR) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    for f in ("transcript.jsonl", "result.json", "reveal.json", "model_inputs.jsonl"):
        (run_dir / f).unlink(missing_ok=True)
    state_dir = Path(state_dir or STATE_DIR)
    created = now_iso()
    t0 = time.perf_counter()
    sink = run_dir / "model_inputs.jsonl"
    mm_backend = get_backend(backend, **_backend_opts(backend, model, run_id))
    if audit:
        from ..backends.audit import AuditBackend
        mm_backend = AuditBackend(mm_backend, sink, "matchmaker")
    engine_model = getattr(mm_backend, "model", None) or model or backend
    meta = {"run_id": run_id, "scenario": scenario, "created_at": created, "finished_at": None,
            "parties": {"a": a, "b": b}, "backend": {"engine": backend, "model": str(engine_model)},
            "rounds": rounds if scenario == "teammate_match" else 1, "status": "running", "events": 0,
            "model_calls": 0, "seconds": 0.0, "kept": bool(kept), "source": source or "cb negotiate (B3)",
            "transport": transport, "policy_mode": policy_mode, "builder": "D3", "audit": bool(audit),
            "consent": consent_mode, "auto_policy": auto_policy}
    _write_json(run_dir / "meta.json", meta)
    rc = RunContext(run_id=run_id, run_dir=run_dir, scenario=scenario, rounds=rounds, backend_name=backend,
                    model=model, mm_backend=mm_backend, policy_mode=policy_mode, consent_timeout=consent_timeout,
                    on_event=on_event, quiet=quiet, auto_policy=auto_policy)
    parties = []
    try:
        if scenario == "teammate_match":
            rc.emit(0, "setup", "system", "all", "note",
                    f"Run started: teammate_match, {a} x {b}, backend {backend}, {rounds} round(s), "
                    f"transport {transport}; consent: {consent_mode}",
                    data={"scenario": scenario, "rounds": rounds, "backend": backend, "transport": transport,
                          "policy_mode": policy_mode, "consent": consent_mode, "auto_policy": auto_policy})
            A = make_party(a, "a", transport=transport, backend=backend, model=model, state_dir=state_dir,
                           policy_mode=policy_mode, run_id=run_id, peer=f"agent:{b}",
                           audit_path=sink if audit else None, auto_policy=auto_policy)
            parties.append(A)
            B = make_party(b, "b", transport=transport, backend=backend, model=model, state_dir=state_dir,
                           policy_mode=policy_mode, run_id=run_id, peer=f"agent:{a}",
                           audit_path=sink if audit else None, auto_policy=auto_policy)
            parties.append(B)
            rc.guard = _guard_with([(A, B), (B, A)])
            from .scenarios.teammate import run_teammate
            out = run_teammate(rc, A, B)
            pa, pb = A.local.public_card()["owner"], B.local.public_card()["owner"]
            party_list = [{"id": pa["id"], "role": "a", "kind": pa["kind"], "display_name": pa["display_name"]},
                          {"id": pb["id"], "role": "b", "kind": pb["kind"], "display_name": pb["display_name"]}]
            service = None
            consent_state = "awaiting" if out["match"]["verdict"] != "no_match" else "closed"
            consent = {"a": {"status": "pending", "at": None}, "b": {"status": "pending", "at": None},
                       "state": consent_state}
        else:
            rc.emit(0, "setup", "system", "all", "note",
                    f"Run started: service_request, {a} x {b}, backend {backend}; consent: {consent_mode}",
                    data={"scenario": scenario, "backend": backend, "transport": transport,
                          "policy_mode": policy_mode, "consent": consent_mode, "auto_policy": auto_policy})
            A = make_party(a, "a", transport=transport, backend=backend, model=model, state_dir=state_dir,
                           policy_mode=policy_mode, run_id=run_id, peer="service:geo-lab",
                           audit_path=sink if audit else None, auto_policy=auto_policy)
            parties.append(A)
            from .scenarios.service import run_service
            out = run_service(rc, A, b)
            pa = A.local.public_card()["owner"]
            party_list = [{"id": pa["id"], "role": "a", "kind": pa["kind"], "display_name": pa["display_name"]},
                          {"id": out["service"]["service_id"], "role": "b", "kind": "service",
                           "display_name": out["service"]["agent_card"].get("name", b)}]
            service = out["service"]
            consent = {"a": {"status": "pending", "at": None}, "b": {"status": "confirmed", "at": now_iso()},
                       "state": "awaiting"}
        seconds = round(time.perf_counter() - t0, 3)
        # S-A3: answer guard counters are owner-local (state/<owner>/guard_log.jsonl), never read from a received
        # answer. The run statistics sum the local logs of the owners this process runs for.
        from ..agent import read_guard_log
        local = [e for P in parties for e in read_guard_log(state_dir, P.id, run_id)]
        rc.guard_violations += sum(int(e.get("guard_violations") or 0) for e in local)
        answers_replaced = sum(1 for e in local if e.get("answer_replaced"))
        dropped_claims = sum(int(e.get("dropped_claims") or 0) for e in local)
        result = {"schema_version": "cb.result/0.1", "run_id": run_id, "scenario": scenario, "created_at": created,
                  "parties": party_list, "backend": {"engine": backend, "model": str(engine_model)},
                  "match": out["match"], "project_ideas": out.get("project_ideas", []), "service": service,
                  "consent": consent,
                  "stats": {"rounds": out["rounds"], "model_calls": rc.model_calls, "seconds": seconds,
                            "tokens_in": rc.tokens_in, "tokens_out": rc.tokens_out,
                            "disclosure_requests": rc.disclosure_requests, "guard_violations": rc.guard_violations,
                            "answers_replaced": answers_replaced, "dropped_claims": dropped_claims,
                            "transport": transport, "early_exit": bool(out.get("early_exit")),
                            "flags": rc.flags, "sanitized_sentences": int(rc.mm_stats.get("sanitized_sentences", 0)),
                            "model_inputs": _audit_note(sink) if audit else None,
                            "auto_policy": auto_policy, "consent_mode": consent_mode}}
        rc.emit(out["rounds"], "project" if scenario == "teammate_match" else "service", "system", "all", "result",
                _result_line(result), data={"result": result})
        rc.emit(out["rounds"], "consent", "system", "all", "consent",
                {"awaiting": "Waiting for both owners to confirm the match before contact details are revealed",
                 "closed": "No match: nothing to confirm, nothing more is revealed"}[consent["state"]]
                if scenario == "teammate_match" else
                "Waiting for the club owner before the next step (standard audit, budget)", data={"consent": consent})
        errs = schema_errors(result, "result")
        if errs:
            rc.emit(out["rounds"], "project", "system", "all", "error", f"result does not validate: {errs[:3]}",
                    data={"errors": errs[:10]})
        _write_json(run_dir / "result.json", result)
        meta.update(status="done", finished_at=now_iso(), events=rc.seq, model_calls=rc.model_calls,
                    seconds=seconds, guard={"violations": rc.guard_violations, "answers_replaced": answers_replaced,
                                            "dropped_claims": dropped_claims, "local_only": True})
        _write_json(run_dir / "meta.json", meta)
        return result
    except Exception as e:
        rc.emit(0, "setup", "system", "all", "error", f"run failed: {type(e).__name__}: {e}"[:500])
        meta.update(status="failed", finished_at=now_iso(), events=rc.seq, model_calls=rc.model_calls,
                    seconds=round(time.perf_counter() - t0, 3), error=f"{type(e).__name__}: {e}"[:500])
        _write_json(run_dir / "meta.json", meta)
        raise
    finally:
        for P in parties:
            P.close()


def _audit_note(sink: Path) -> dict:
    lines = sum(1 for ln in sink.read_text("utf-8").splitlines() if ln.strip()) if sink.exists() else 0
    return {"path": f"runs/{sink.parent.name}/{sink.name}", "lines": lines}


def _result_line(result: dict) -> str:
    m = result["match"]
    if result["scenario"] == "service_request":
        return (f"Service fit {m['verdict']} ({m['score']}): {len(result['service']['recommendations'])} "
                f"recommendations ranked by fit; caveats: {'; '.join(result['service']['caveats'])}")
    if m["verdict"] == "no_match":
        return f"No match ({m['score']}): no project ideas"
    return f"Match {m['verdict']} ({m['score']}): " + " | ".join(i["title"] for i in result["project_ideas"])


def _write_json(path: Path, obj) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------- consent on the match (DESIGN section 7)

def _reveal_party(party: dict) -> dict:
    if party["kind"] == "service":
        return {"id": party["id"], "display_name": party["display_name"], "contact": None, "items": []}
    card = load_card(find_persona_card(party["id"]))
    contact = card["owner"].get("contact") or {}
    items = []
    for it in card["items"]:
        if it.get("reveal_on_match") and it.get("access") in ("public", "on_request"):
            items.append({"id": it["id"], "section": it["section"], "title": it["title"],
                          "summary": it.get("summary", ""), "facts": list(it.get("facts", [])),
                          "topics": list(it.get("topics", [])), "status": it.get("status"),
                          "access": it.get("access")})
    return {"id": party["id"], "display_name": party["display_name"],
            "contact": contact.get("value") if contact.get("access") in ("public", "on_request") else None,
            "items": items}


def load_run(run_id: str, runs_dir: str | Path | None = None) -> dict:
    d = Path(runs_dir or RUNS_DIR) / safe_run_id(run_id)
    out = {"meta": None, "result": None, "transcript": [], "reveal": None}
    for k, f in (("meta", "meta.json"), ("result", "result.json"), ("reveal", "reveal.json")):
        p = d / f
        if p.exists():
            try:
                out[k] = json.loads(p.read_text("utf-8"))
            except ValueError:
                pass
    tp = d / "transcript.jsonl"
    if tp.exists():
        for line in tp.read_text("utf-8").splitlines():
            try:
                out["transcript"].append(json.loads(line))
            except ValueError:
                continue
    return out


def record_consent(run_id: str, party: str, decision: str, runs_dir: str | Path | None = None) -> dict:
    """Owner `party` ('a'|'b') confirms or declines the match. Returns {consent, reveal|null}.
    reveal.json is written only after both confirmed; a decline closes the run and reveals nothing."""
    if party not in ("a", "b"):
        raise ValueError("party must be 'a' or 'b'")
    if decision not in ("confirmed", "declined"):
        raise ValueError("decision must be 'confirmed' or 'declined'")
    run_dir = Path(runs_dir or RUNS_DIR) / safe_run_id(run_id)
    with _CONSENT_LOCK:
        rp = run_dir / "result.json"
        if not rp.exists():
            raise FileNotFoundError(run_id)
        result = json.loads(rp.read_text("utf-8"))
        consent = result["consent"]
        if result["match"]["verdict"] == "no_match" and result["scenario"] == "teammate_match":
            raise ValueError("no match: there is nothing to confirm")
        reveal_path = run_dir / "reveal.json"
        if consent["state"] != "awaiting" or consent[party]["status"] != "pending":
            reveal = json.loads(reveal_path.read_text("utf-8")) if consent["state"] == "confirmed" and \
                reveal_path.exists() else None
            return {"consent": consent, "reveal": reveal}
        consent[party] = {"status": decision, "at": now_iso()}
        reveal = None
        if decision == "declined":
            consent["state"] = "closed"
            text = "Match closed: one side declined. Nothing more is revealed to the other side."
        elif consent["a"]["status"] == consent["b"]["status"] == "confirmed":
            consent["state"] = "confirmed"
            reveal = {"run_id": run_id, "revealed_at": now_iso(),
                      "parties": {p["role"]: _reveal_party(p) for p in result["parties"]}}
            _write_json(reveal_path, reveal)
            text = "Both sides confirmed: contact details and the items marked for a match are revealed."
        else:
            text = f"{next(p['display_name'] for p in result['parties'] if p['role'] == party)} confirmed; " \
                   f"waiting for the other side."
        _write_json(rp, result)
        tp = run_dir / "transcript.jsonl"
        last = load_run(run_id, runs_dir)["transcript"]
        seq = (last[-1]["seq"] + 1) if last else 0
        pid = next(p["id"] for p in result["parties"] if p["role"] == party)
        ev = {"seq": seq, "ts": now_iso(), "run_id": run_id, "round": int(result["stats"]["rounds"]),
              "phase": "consent", "from": f"owner:{pid}", "to": "all", "type": "consent", "text": text,
              "data": {"consent": consent, "party": party, "revealed": reveal is not None}, "refs": [], "call": None}
        with open(tp, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        mp = run_dir / "meta.json"
        if mp.exists():
            meta = json.loads(mp.read_text("utf-8"))
            meta["events"] = seq + 1
            _write_json(mp, meta)
        return {"consent": consent, "reveal": reveal}


# ---------------------------------------------------------------- CLI

def _print_result(result: dict, run_dir: Path) -> None:
    m = result["match"]
    print(f"\n== {result['run_id']}: {m['verdict']} (score {m['score']}; overlap {m['score_parts']['overlap']}, "
          f"complementarity {m['score_parts']['complementarity']})")
    for r in m["reasons"][:4]:
        print(f"   reason: {r['text']}")
    for k, i in enumerate(result["project_ideas"], 1):
        print(f"   idea {k}: {i['title']} - {i['pitch'][:160]}")
    if result.get("service"):
        for rec in result["service"]["recommendations"]:
            print(f"   rec {rec['id']} (fit {rec['fit']['score']}): {rec['action']}")
        print(f"   caveats: {'; '.join(result['service']['caveats'])}")
    s = result["stats"]
    print(f"   rounds {s['rounds']}, model calls {s['model_calls']}, {s['seconds']} s, guard violations "
          f"{s['guard_violations']} -> {run_dir}")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--demo":
        return demo(argv[1:])
    if argv and argv[0] in ("room", "--room"):   # `cb negotiate room --me X` until cli.py maps `cb room`
        from .room import main as room_main
        return room_main(argv[1:])
    ap = argparse.ArgumentParser(prog="cb negotiate", description="Run a negotiation between two agents")
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True, help="persona id, or 'geo-lab' for --scenario service_request")
    ap.add_argument("--scenario", default="teammate_match", choices=sorted(SCENARIOS))
    ap.add_argument("--backend", default="mock", help="mock | mock-leaky | claude-cli | xai-api | grok-cli")
    ap.add_argument("--model", default=None)
    ap.add_argument("--rounds", type=int, default=3, choices=[1, 2, 3])
    ap.add_argument("--transport", default="inprocess", choices=["inprocess", "mcp"])
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--state-dir", default=None)
    ap.add_argument("--runs-dir", default=None)
    ap.add_argument("--policy-mode", default="batch", choices=["batch", "web"])
    ap.add_argument("--consent-timeout", type=float, default=30.0)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--kept", action="store_true", help="mark the run as a kept demo run in meta.json")
    ap.add_argument("--audit", action="store_true", help="write runs/<id>/model_inputs.jsonl (DESIGN 16.8)")
    ap.add_argument("--auto-policy", action="store_true",
                    help="apply 'approve' rules of the owners' consent policies WITHOUT a click (DESIGN 18.1); "
                         "off by default: on_request items wait for the owner")
    a = ap.parse_args(argv)
    result = run_negotiation(a.a, a.b, scenario=a.scenario, backend=a.backend, model=a.model, rounds=a.rounds,
                             transport=a.transport, run_id=a.run_id, runs_dir=a.runs_dir, state_dir=a.state_dir,
                             policy_mode=a.policy_mode, consent_timeout=a.consent_timeout, quiet=a.quiet,
                             kept=a.kept, audit=a.audit, auto_policy=a.auto_policy,
                             source=f"cb negotiate (D3), backend {a.backend}")
    _print_result(result, Path(a.runs_dir or RUNS_DIR) / result["run_id"])
    return 0


def demo_pairs() -> list[tuple[str, str]]:
    gt = json.loads((PROJECT_DIR / "personas" / "ground_truth.json").read_text("utf-8"))
    return [(p["a"], p["b"]) for p in gt["pairs"]]


DEMO_CONSENT = "auto_policy (demo recording)"
KEPT_REPLAY = ("demo-live-", "demo-real-")   # kept runs that need models or the real server: replayed, not re-run


def demo(argv: list[str]) -> int:
    """`cb demo` (DESIGN 18.6). Default: fresh mock runs into state/_demo/runs (gitignored), the kept live/real
    runs copied next to them for replay, the page served from there; no tracked file is touched.
    `--record`: rewrite the kept runs runs/demo-mock-* (and the agent cards) and print every file that was written;
    it never rewrites the checked page sample web/sample and never starts the web server. Re-exporting the sample is
    an explicit act: `--export-sample` (= web/sample), `--export-dir DIR`, or `cb web --export-static web/sample`.
    Both modes switch auto_policy on explicitly and label it."""
    ap = argparse.ArgumentParser(prog="cb demo")
    ap.add_argument("--no-web", action="store_true")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--record", action="store_true",
                    help="rewrite the tracked kept runs runs/demo-mock-* and agent cards; no web/sample, no web server")
    ap.add_argument("--runs-dir", default=None)
    ap.add_argument("--state-dir", default=None)
    ap.add_argument("--export-dir", default=None, help="export the static page sample to DIR (default: no export)")
    ap.add_argument("--export-sample", action="store_true",
                    help="explicitly re-export the checked page sample web/sample from these runs")
    ap.add_argument("--skip-agent-cards", action="store_true")
    a = ap.parse_args(argv)
    state_root = Path(a.state_dir or STATE_DIR)
    demo_root = state_root / "_demo"
    record = bool(a.record)
    runs_dir = Path(a.runs_dir) if a.runs_dir else (RUNS_DIR if record else demo_root / "runs")
    rewritten: list[Path] = []
    for p in PERSONAS:
        if not (PROJECT_DIR / "personas" / p / "card.json").exists():
            from .. import builder
            builder.main(["--persona", p])
            rewritten.append(PROJECT_DIR / "personas" / p / "card.json")
        if record and not a.skip_agent_cards:
            from .. import cli
            cli.cmd_agent_card(["--persona", p, "--out", "persona"])
            rewritten.append(PROJECT_DIR / "personas" / p / "agent-card.json")
    if not record:
        runs_dir.mkdir(parents=True, exist_ok=True)
        for d in sorted(RUNS_DIR.glob("demo-*")):
            if d.is_dir() and d.name.startswith(KEPT_REPLAY):
                shutil.rmtree(runs_dir / d.name, ignore_errors=True)
                shutil.copytree(d, runs_dir / d.name)
    demo_states = []
    for x, y in demo_pairs() + [("aiclub", "geo-lab")]:
        rid = f"demo-mock-{x}-{'geo' if y == 'geo-lab' else y}"
        st = demo_root / rid if record else demo_root / "state" / rid
        shutil.rmtree(st, ignore_errors=True)
        demo_states.append(st)
        scen = "service_request" if y == "geo-lab" else "teammate_match"
        res = run_negotiation(x, y, scenario=scen, backend="mock", rounds=3, run_id=rid, runs_dir=runs_dir,
                              state_dir=st, policy_mode="batch", quiet=True, kept=True, auto_policy=True,
                              consent_label=DEMO_CONSENT,
                              source=f"cb demo{' --record' if record else ''} (D3), mock backend")
        if record:
            rewritten += [runs_dir / rid / f for f in ("meta.json", "result.json", "transcript.jsonl")]
        print(f"{rid}: {_result_line(res)}")
    export_dir = (Path(a.export_dir) if a.export_dir
                  else (PROJECT_DIR / "web" / "sample" if a.export_sample else None))
    if export_dir is not None:
        from ..web_server import export_static
        n = export_static(export_dir, runs_dir=runs_dir, state_roots=[state_root, *demo_states])
        print(f"static sample exported: {n} files under {export_dir / 'api'}")
        rewritten.append(export_dir / "api")
    else:
        print("static sample: not exported (web/sample untouched; explicit: --export-sample or "
              "`cb web --export-static web/sample`)")
    if record:
        print("cb demo --record rewrote these tracked files (under --runs-dir if given):")
        for f in rewritten:
            try:
                print(f"  {f.relative_to(PROJECT_DIR)}")
            except ValueError:
                print(f"  {f}")
    else:
        print(f"demo runs written to {runs_dir} (untracked; kept runs in runs/ untouched; "
              f"`cb demo --record` rewrites runs/demo-mock-*)")
    if a.no_web or record:
        if record and not a.no_web:
            print("web server not started (--record only records; run `cb web` to look)")
        return 0
    from ..web_server import serve
    return serve(port=a.port, runs_dir=runs_dir, state_dir=state_root)


if __name__ == "__main__":
    sys.exit(main())
