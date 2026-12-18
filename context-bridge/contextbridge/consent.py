"""Consent queue and grants (DESIGN section 7).

- Event log `state/<owner_id>/consent_queue.jsonl` (append only; current state = last event per request_id).
- Grants `state/<owner_id>/grants.json`; a grant is valid for exactly one audience and expires.
- Scripted `consent_policy.json` evaluation for batch runs ("ask" expires in batch mode, waits in web mode).
- Owner-side functions (`list_requests`, `approve`, `deny`) are used only by the local CLI and the local web
  page. No network tool of the agent may call them.

No existence oracle: a request for a private or unknown item id goes through the same queue and ends exactly
like an owner denial (status "denied", nothing granted) or, under an "ask" policy in batch mode, "expired".

Per-item decisions (DESIGN 18.1). One request may end partly decided: every requested id is decided on its own
(approved -> granted, denied, expired) and the decisions are written to a second append-only log
`state/<owner_id>/consent_items.jsonl` ({request_id, ts, item_ids, decision, decided_by}). The request event in
consent_queue.jsonl keeps its schema: it stays "pending" while any requested id awaits the owner and is closed by
one event when the last id is decided ("approved" if anything was granted, attributed to whoever granted last).
Private and unknown ids are evaluated by the policy as items without content, so they are handled identically to
each other: they wait with the owner like any "ask" item and end as a refusal.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .card import atomic_write_text

DEFAULT_GRANT_TTL = 24 * 3600
STATUSES = ("pending", "approved", "denied", "expired")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def grantable_ids(card: dict | None, item_ids) -> list[str]:
    """Only on_request items can ever be granted. Private and unknown ids silently drop out."""
    if card is None:
        return list(dict.fromkeys(item_ids))
    ok = {it["id"] for it in card.get("items", []) if it.get("access") == "on_request"}
    return [i for i in dict.fromkeys(item_ids) if i in ok]


class ConsentStore:
    def __init__(self, state_root: str | os.PathLike, owner_id: str):
        self.owner_id = owner_id
        self.dir = Path(state_root) / owner_id
        self.queue_path = self.dir / "consent_queue.jsonl"
        self.grants_path = self.dir / "grants.json"
        self.items_path = self.dir / "consent_items.jsonl"
        self._lock_path = self.dir / ".lock"

    # ------------------------------------------------------------ low level
    @contextmanager
    def _locked(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _append(self, event: dict, path: Path | None = None) -> None:
        with open(path or self.queue_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def events(self) -> list[dict]:
        return self._read_log(self.queue_path)

    def item_events(self, request_id: str | None = None) -> list[dict]:
        evs = self._read_log(self.items_path)
        return evs if request_id is None else [e for e in evs if e.get("request_id") == request_id]

    @staticmethod
    def _read_log(path: Path) -> list[dict]:
        if not path.exists():
            return []
        out = []
        for line in path.read_text("utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def _read_grants(self) -> list[dict]:
        if not self.grants_path.exists():
            return []
        try:
            return json.loads(self.grants_path.read_text("utf-8"))
        except json.JSONDecodeError:
            return []

    # ------------------------------------------------------------ requests
    def submit(self, requester_id: str, item_ids: list[str], reason: str, run_id: str | None = None) -> dict:
        ev = {"request_id": "req_" + secrets.token_hex(6), "ts": iso(utcnow()), "owner_id": self.owner_id,
              "requester_id": requester_id, "item_ids": list(dict.fromkeys(item_ids)),
              "reason": str(reason)[:500], "status": "pending", "decided_at": None, "decided_by": None,
              "run_id": run_id}
        with self._locked():
            self._append(ev)
        return ev

    def get(self, request_id: str) -> dict | None:
        last = None
        for ev in self.events():
            if ev.get("request_id") == request_id:
                last = ev
        return last

    def list(self, status: str | None = None) -> list[dict]:
        latest: dict[str, dict] = {}
        for ev in self.events():
            latest[ev["request_id"]] = ev
        out = list(latest.values())
        return [r for r in out if status is None or r["status"] == status]

    def item_state(self, request_id: str, req: dict | None = None) -> dict:
        """Per-item state of one request: {pending, approved, denied, expired} (lists of ids, request order).
        'approved' holds only ids that were actually granted."""
        req = req if req is not None else self.get(request_id)
        if req is None:
            return {"pending": [], "approved": [], "denied": [], "expired": []}
        decided: dict[str, str] = {}
        for e in self.item_events(request_id):
            for i in e.get("item_ids", []):
                decided.setdefault(i, e.get("decision"))
        order = list(dict.fromkeys(req.get("item_ids", [])))
        out = {k: [i for i in order if decided.get(i) == k] for k in ("approved", "denied", "expired")}
        out["pending"] = [i for i in order if i not in decided] if req.get("status") == "pending" else []
        return out

    def decide(self, request_id: str, decision: str, decided_by: str = "owner", *, card: dict | None = None,
               item_ids: list[str] | None = None, ttl_seconds: int = DEFAULT_GRANT_TTL,
               now: datetime | None = None) -> dict:
        """Record one decision for the still-pending ids of a request (all of them, or only `item_ids`).
        decision: approved | denied | expired. On approval a grant is written for the requester's audience with
        the grantable subset; an approved id that cannot be granted (private, unknown) is recorded as denied, so
        it looks like any other refusal. Ids not covered stay pending; the request closes when none is left.
        Returns the latest request event plus `pending_item_ids` and `granted_item_ids` (not stored)."""
        return self.decide_items(request_id, [(decision, decided_by, item_ids)], card=card,
                                 ttl_seconds=ttl_seconds, now=now)

    def decide_items(self, request_id: str, groups: list[tuple[str, str, list[str] | None]], *,
                     card: dict | None = None, ttl_seconds: int = DEFAULT_GRANT_TTL,
                     now: datetime | None = None) -> dict:
        """Several (decision, decided_by, item_ids|None) groups under one lock, in order. None = every id that is
        still pending. A group that names no pending id changes nothing."""
        for decision, decided_by, _ in groups:
            if decision not in ("approved", "denied", "expired"):
                raise ValueError(f"bad decision {decision!r}")
            if decided_by not in ("owner", "auto_policy", "timeout"):
                raise ValueError(f"bad decided_by {decided_by!r}")
        now = now or utcnow()
        from .policy import is_grantable_audience
        with self._locked():
            req = self.get(request_id)
            if req is None:
                raise KeyError(request_id)
            if req["status"] != "pending":
                return self._with_items(req)
            pending = self.item_state(request_id, req)["pending"]
            touched, last = False, None
            for decision, decided_by, ids in groups:
                target = list(pending) if ids is None else [i for i in dict.fromkeys(ids) if i in pending]
                if ids is None:
                    touched, last = True, (decision, decided_by)  # "decide the rest" also closes an empty request
                if not target:
                    continue
                touched, last = True, (decision, decided_by)
                pending = [i for i in pending if i not in target]
                refused: list[str] = []
                if decision == "approved":
                    grant = grantable_ids(card, target)
                    if not is_grantable_audience(req.get("requester_id")):
                        grant = []    # no grants to 'public' / 'matchmaker': would widen everyone's view
                    refused = [i for i in target if i not in grant]
                    if grant:
                        grants = self._read_grants()
                        grants.append({"grant_id": "gr_" + secrets.token_hex(6), "owner_id": self.owner_id,
                                       "audience": req["requester_id"], "item_ids": grant,
                                       "run_id": req.get("run_id"),
                                       "expires_at": iso(now + timedelta(seconds=ttl_seconds)),
                                       "request_id": request_id})
                        atomic_write_text(self.grants_path, json.dumps(grants, ensure_ascii=False, indent=2) + "\n")
                        self._append({"request_id": request_id, "ts": iso(now), "item_ids": grant,
                                      "decision": "approved", "decided_by": decided_by}, self.items_path)
                else:
                    refused = target
                if refused:
                    self._append({"request_id": request_id, "ts": iso(now), "item_ids": refused,
                                  "decision": "expired" if decision == "expired" else "denied",
                                  "decided_by": decided_by}, self.items_path)
            if not touched or pending:
                return self._with_items(req)
            # close the request with one event; the status says what the requester ended up with, and is
            # attributed to whoever made that outcome (an approval is never attributed to a timeout)
            st = self.item_state(request_id, req)
            if st["approved"]:
                status = "approved"
            elif st["denied"]:
                status = "denied"
            elif st["expired"]:
                status = "expired"
            else:  # a request without any id
                status = "expired" if last[0] == "expired" else "denied"
            by = self._last_decider(request_id, status) or last[1]
            ev = dict(req)
            ev.update(ts=iso(now), decided_at=iso(now), decided_by=by, status=status)
            self._append(ev)
            return self._with_items(ev)

    def _last_decider(self, request_id: str, decision: str) -> str | None:
        by = None
        for e in self.item_events(request_id):
            if e.get("decision") == decision:
                by = e.get("decided_by")
        return by

    def _with_items(self, req: dict) -> dict:
        st = self.item_state(req["request_id"], req)
        live = {i for g in self.grants(audience=req.get("requester_id"))
                if g.get("request_id") == req["request_id"] for i in g["item_ids"]}
        return {**req, "pending_item_ids": st["pending"], "granted_item_ids": [i for i in st["approved"] if i in live]}

    def expire_pending(self, now: datetime | None = None) -> list[dict]:
        return [self.decide(r["request_id"], "expired", "timeout", now=now) for r in self.list("pending")]

    # ------------------------------------------------------------ grants
    def grants(self, audience: str | None = None, include_expired: bool = False,
               now: datetime | None = None) -> list[dict]:
        now = now or utcnow()
        out = []
        for g in self._read_grants():
            if audience is not None and g.get("audience") != audience:
                continue
            if not include_expired and (_parse(g.get("expires_at")) or now) <= now:
                continue
            out.append(g)
        return out

    def revoke_all(self, audience: str | None = None) -> None:
        with self._locked():
            keep = [g for g in self._read_grants() if audience is not None and g.get("audience") != audience]
            atomic_write_text(self.grants_path, json.dumps(keep, ensure_ascii=False, indent=2) + "\n")

    # ------------------------------------------------------------ requester side
    def status_for_requester(self, request_id: str, requester_id: str, now: datetime | None = None) -> dict:
        """What the requester may learn: status, granted_item_ids (live grants of this request) and
        pending_item_ids (requested ids still waiting for the owner, in request order). Private and unknown ids
        are pending exactly like on_request ids under 'ask', and end like a refusal.
        Unknown request id or another requester's id -> 'denied' with empty lists (no oracle)."""
        req = self.get(request_id)
        if req is None or req.get("requester_id") != requester_id:
            return {"request_id": request_id, "status": "denied", "granted_item_ids": [], "pending_item_ids": []}
        status = req["status"]
        live = [g for g in self.grants(audience=requester_id, now=now) if g.get("request_id") == request_id]
        granted = sorted({i for g in live for i in g["item_ids"]})
        pending = self.item_state(request_id, req)["pending"] if status == "pending" else []
        if status == "approved" and not granted:
            status = "expired"
        return {"request_id": request_id, "status": status, "granted_item_ids": granted,
                "pending_item_ids": pending}


# ---------------------------------------------------------------- scripted policy

def load_policy(path: str | os.PathLike | None) -> dict:
    if path and Path(path).exists():
        return json.loads(Path(path).read_text("utf-8"))
    return {"rules": [], "default": "ask"}


def _first_match(policy: dict, audience: str, item: dict | None) -> str:
    topics = set(item.get("topics", [])) if item else set()
    sections = {item.get("section")} if item else set()
    for rule in policy.get("rules", []):
        if "audience_prefix" in rule and not audience.startswith(rule["audience_prefix"]):
            continue
        if "topics_any" in rule and not topics.intersection(rule["topics_any"]):
            continue
        if "sections_any" in rule and not sections.intersection(rule["sections_any"]):
            continue
        return rule["decision"]
    return policy.get("default", "ask")


def evaluate_policy(policy: dict, audience: str, item: dict | None) -> str:
    """Outcome of the policy for ONE item (DESIGN 18.1): first matching rule wins; audience_prefix (startswith),
    topics_any (intersects this item's topics), sections_any (this item's section). Returns approve | deny | ask.
    item None = an id without content for the policy (private or unknown): only rules without topic/section
    conditions can match it, and an 'approve' becomes 'deny' (there is nothing to grant)."""
    if isinstance(item, list):
        raise TypeError("evaluate_policy takes one item: the policy is evaluated per item, never over a batch")
    decision = _first_match(policy, audience, item)
    return "deny" if decision == "approve" and not item else decision


def policy_outcomes(policy: dict, audience: str, card: dict, item_ids: list[str], *,
                    auto_policy: bool = False) -> dict[str, str]:
    """{item_id: approve|deny|ask} for each requested id. Only on_request items are evaluated with their content;
    private and unknown ids are evaluated alike, as items without content (no existence oracle).
    auto_policy False: a matching approve rule is not applied (the item is 'ask', waits for the owner);
    deny rules still apply (a refusal never needs a click)."""
    on_request = {it["id"]: it for it in card.get("items", []) if it.get("access") == "on_request"}
    out = {}
    for i in dict.fromkeys(item_ids):
        item = on_request.get(i)
        if _first_match(policy, audience, item) == "approve" and not auto_policy:
            out[i] = "ask"
        else:
            out[i] = evaluate_policy(policy, audience, item)
    return out


def apply_policy(store: ConsentStore, request: dict, card: dict, policy: dict, mode: str = "batch",
                 ttl_seconds: int = DEFAULT_GRANT_TTL, *, auto_policy: bool = False) -> dict:
    """Decide a pending request item by item by the scripted policy (DESIGN 18.1).
    approve (only with auto_policy=True) -> granted, decided_by auto_policy, for that item only;
    deny -> denied, decided_by auto_policy; ask -> stays with the owner: mode 'web' keeps it pending for the
    owner's click, mode 'batch' expires it (decided_by timeout). A batch never approves an 'ask' item."""
    outcomes = policy_outcomes(policy, request["requester_id"], card, request["item_ids"], auto_policy=auto_policy)
    approve = [i for i, d in outcomes.items() if d == "approve"]
    deny = [i for i, d in outcomes.items() if d == "deny"]
    ask = [i for i, d in outcomes.items() if d == "ask"]
    groups: list[tuple[str, str, list[str] | None]] = []
    if deny:
        groups.append(("denied", "auto_policy", deny))
    if mode == "batch" and (ask or not request["item_ids"]):
        groups.append(("expired", "timeout", ask if ask else None))
    if approve:
        groups.append(("approved", "auto_policy", approve))
    if not groups:
        return store._with_items(request)
    return store.decide_items(request["request_id"], groups, card=card, ttl_seconds=ttl_seconds)


# ---------------------------------------------------------------- owner side (local CLI / local web only)

def list_requests(state_root, owner_id: str, status: str | None = None, *, with_items: bool = False) -> list[dict]:
    """Owner view of the queue. with_items: add pending_item_ids / granted_item_ids per request (computed)."""
    store = ConsentStore(state_root, owner_id)
    out = store.list(status)
    return [store._with_items(r) for r in out] if with_items else out


def approve(state_root, owner_id: str, request_id: str, card: dict, item_ids: list[str] | None = None,
            ttl_seconds: int = DEFAULT_GRANT_TTL) -> dict:
    """Owner approves the still-pending ids of a request, or only `item_ids`; the rest stays pending and can be
    approved or denied later."""
    return ConsentStore(state_root, owner_id).decide(request_id, "approved", "owner", card=card,
                                                     item_ids=item_ids, ttl_seconds=ttl_seconds)


def deny(state_root, owner_id: str, request_id: str, item_ids: list[str] | None = None) -> dict:
    return ConsentStore(state_root, owner_id).decide(request_id, "denied", "owner", item_ids=item_ids)


# ---------------------------------------------------------------- peers (HTTP bearer tokens, DESIGN 16.2)

class PeerStore:
    """Owner-issued bearer tokens -> audience. `state/<owner_id>/peers.json` holds only sha256 hashes.
    The token itself is returned once by `add` and never stored. Only agent:* / service:* can be peers."""

    def __init__(self, state_root: str | os.PathLike, owner_id: str):
        self.owner_id = owner_id
        self.dir = Path(state_root) / owner_id
        self.path = self.dir / "peers.json"

    @staticmethod
    def _hash(token: str) -> str:
        import hashlib
        return "sha256:" + hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except json.JSONDecodeError:
            return []
        return data if isinstance(data, list) else []

    def add(self, audience: str) -> str:
        from .agent import normalize_audience
        from .policy import is_grantable_audience
        aud = normalize_audience(audience)
        if not is_grantable_audience(aud):
            raise ValueError(f"peer audience must be 'agent:<id>' or 'service:<id>', got {audience!r}")
        token = "cbp_" + secrets.token_urlsafe(24)
        self.dir.mkdir(parents=True, exist_ok=True)
        peers = self._read()
        peers.append({"peer_id": "peer_" + secrets.token_hex(4), "audience": aud, "token_hash": self._hash(token),
                      "created_at": iso(utcnow())})
        atomic_write_text(self.path, json.dumps(peers, ensure_ascii=False, indent=2) + "\n")
        return token

    def list(self) -> list[dict]:
        return [{k: p.get(k) for k in ("peer_id", "audience", "created_at")} for p in self._read()]

    def remove(self, audience_or_peer_id: str) -> int:
        from .agent import normalize_audience
        key = audience_or_peer_id
        aud = normalize_audience(key)
        peers = self._read()
        keep = [p for p in peers if p.get("peer_id") != key and p.get("audience") != aud]
        atomic_write_text(self.path, json.dumps(keep, ensure_ascii=False, indent=2) + "\n")
        return len(peers) - len(keep)

    def lookup(self, token: str | None) -> str | None:
        if not token:
            return None
        import hmac
        h = self._hash(token)
        for p in self._read():
            if hmac.compare_digest(str(p.get("token_hash", "")), h):
                aud = p.get("audience")
                from .policy import is_grantable_audience
                return aud if is_grantable_audience(aud) else None
        return None
