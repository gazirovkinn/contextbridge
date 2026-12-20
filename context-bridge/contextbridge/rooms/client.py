"""REST client for the seat side of a ContextBridge room (ROOT/integration/ROOMS_CONTRACT.md, "Server API").

Standard library only. Rules this module enforces in code:

- The seat token lives in this object's memory only. It is sent as `Authorization: Bearer ...`, never in a URL,
  never in an exception message (every message that leaves this module passes `redact()`), never in a log line.
- Plain `http://` is refused for any host other than 127.0.0.1 / localhost / ::1 unless `insecure=True`.
- No proxies (a proxy from the environment would see the bearer token), no redirects (a redirect would forward
  the bearer token to another host).
- Bounded retries with exponential backoff on network errors and HTTP 5xx; a 4xx is never retried and becomes a
  `RoomError` carrying the server's `error.code` and `error.message`.
- Every response body is size-capped, parsed as JSON and checked against a closed shape (unknown keys rejected,
  contract length limits) before any caller sees it (`validate_*`).
"""
from __future__ import annotations

import base64
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

# Deployed BASE named in contract v0.2. Used for a bare room code and for a join link of the static site (which
# does not carry the API base) when no --server is given. Local development always passes --server.
DEPLOYED_BASE = "https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms"
DEFAULT_SERVER = DEPLOYED_BASE
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

# contract limits
MAX_TITLE = 120
MAX_GOAL = 2000
MAX_NAME = 60
MAX_ANSWER = 4000
MAX_EVIDENCE_REF = 300
# not fixed by the contract (our assumptions, named in docs/ROOMS.md)
MAX_QUESTION = 2000          # same bound as negotiation/exchange.py MAX_QUESTION
MAX_NOTICE = 2000
MAX_RESULT_TEXT = 20000
MAX_INSTRUCTIONS = 8000
MAX_EVIDENCE_COUNT = 10      # LEAD-R rooms/DESIGN.md: evidence <= 10 items
MAX_BODY = 256 * 1024
MAX_NEXT_HINT = 1000         # v0.2 servers add a `next` sentence for chat models; we accept and ignore it
MAX_BATCH = 24
MAX_CONTACT = 200
MAX_WAIT = 25                # contract v0.2: wait 0..25 (server refuses more with 400 invalid_body)
LABELS = ("EXPLICIT", "OBSERVED", "INFERRED", "UNKNOWN")
ROUNDS = (1, 2, 3, "seal", "consent")
TEMPLATES = ("teammate_match", "shortlist", "service_fit", "open")
STATES = ("open", "running", "closing", "closed")

_CODE_RE = re.compile(r"^[A-Za-z0-9]{4,16}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,100}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-=]{16,200}$")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u0080-\u009f​-‏‪-‮⁦-⁩]")


class RoomError(Exception):
    """A failure the owner should read: HTTP status (0 = network), server error code, server message."""

    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(f"{code}: {message}" + (f" (HTTP {status})" if status else ""))


class ShapeError(ValueError):
    """A server response that does not match the contract's closed shape."""


def clean_text(s: str) -> str:
    """Remove control characters (ANSI escapes, bidi overrides, zero-width) from server text before display."""
    return _CTRL_RE.sub("", s or "")


# ---------------------------------------------------------------- target parsing

def parse_target(target: str, server: str | None = None) -> tuple[str, str]:
    """Return (base, code) from a bare room code or a join URL.

    URL forms understood (the contract does not fix the join_url format, see docs/ROOMS.md):
      BASE/rooms/<code>[/join]            -> base = the part before /rooms/
      <site>/join.html?code=<code>        -> code from the query; base from ?server= / ?base= if present,
                                             else the origin when the page is served locally, else DEPLOYED_BASE
      anything else with ?code=<code>     -> same as above
      anything else                       -> code = last path part, base = origin
    An explicit `server` always wins over what the URL implies.
    """
    target = (target or "").strip()
    base: str | None = None
    if "://" not in target:
        code = target
    else:
        u = urllib.parse.urlsplit(target)
        q = urllib.parse.parse_qs(u.query)
        parts = [p for p in u.path.split("/") if p]
        origin = f"{u.scheme}://{u.netloc}"
        if q.get("code"):
            code = q["code"][0]
            hinted = (q.get("server") or q.get("base") or [None])[0]
            if hinted:
                base = hinted
            elif (u.hostname or "") in LOCAL_HOSTS:
                base = origin
            else:
                base = DEPLOYED_BASE
        elif "rooms" in parts and parts.index("rooms") + 1 < len(parts):
            i = len(parts) - 1 - parts[::-1].index("rooms")
            code = parts[i + 1]
            base = origin + ("/" + "/".join(parts[:i]) if i else "")
        elif parts:
            code = parts[-1]
            base = origin
        else:
            raise ValueError("the link contains no room code")
    code = (code or "").replace("-", "").replace(" ", "")  # codes are shown as ABCD-EFGH
    if not _CODE_RE.match(code):
        raise ValueError("not a room code: expected 4-16 letters or digits")
    base = (server or base or DEFAULT_SERVER).rstrip("/")
    return base, code


def check_base(base: str, insecure: bool = False) -> str:
    u = urllib.parse.urlsplit(base)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError(f"server must be an http(s) URL, got {base[:100]!r}")
    if u.username or u.password:
        raise ValueError("server URL must not contain credentials")
    if u.query or u.fragment:
        raise ValueError("server URL must not contain a query or fragment")
    if u.scheme == "http" and u.hostname not in LOCAL_HOSTS and not insecure:
        raise ValueError(f"refusing plain http:// to {u.hostname}: the seat token would travel unencrypted "
                         "(use https, or --insecure if you really mean it)")
    return base.rstrip("/")


# ---------------------------------------------------------------- closed shapes

def _req_str(d: dict, key: str, maxlen: int, *, minlen: int = 0, where: str) -> str:
    v = d.get(key)
    if not isinstance(v, str):
        raise ShapeError(f"{where}.{key}: expected a string")
    if len(v) > maxlen:
        raise ShapeError(f"{where}.{key}: {len(v)} characters, limit {maxlen}")
    if len(v) < minlen:
        raise ShapeError(f"{where}.{key}: empty")
    return v


def _opt_str(d: dict, key: str, maxlen: int, *, where: str) -> str | None:
    if d.get(key) is None:
        return None
    return _req_str(d, key, maxlen, where=where)


def _closed(d: Any, allowed: set[str], where: str) -> dict:
    if not isinstance(d, dict):
        raise ShapeError(f"{where}: expected an object")
    extra = sorted(set(d) - allowed)
    if extra:
        raise ShapeError(f"{where}: unknown field(s) {', '.join(e[:40] for e in extra[:5])}")
    return d


def validate_join(d: Any) -> dict:
    _closed(d, {"seat", "room", "agent_instructions", "seat_id", "questions", "next", "my_view_url"}, "join")  # v5: my_view_url
    _hint(d)
    seat = d.get("seat")
    if not isinstance(seat, str) or not _TOKEN_RE.match(seat):
        raise ShapeError("join.seat: missing or not a token")      # never echo the value
    room = _closed(d.get("room"), {"code", "title", "goal", "template", "your_role", "stance", "auto_act"}, "join.room")  # v5
    out = {
        "code": _req_str(room, "code", 16, minlen=1, where="room"),
        "title": _req_str(room, "title", MAX_TITLE, where="room"),
        "goal": _req_str(room, "goal", MAX_GOAL, where="room"),
        "template": _req_str(room, "template", 40, minlen=1, where="room"),
        "your_role": _opt_str(room, "your_role", MAX_NAME, where="room"),
    }
    instr = _opt_str(d, "agent_instructions", MAX_INSTRUCTIONS, where="join") or ""
    _opt_str(d, "seat_id", 40, where="join")
    first: list[dict] = []
    if d.get("questions") is not None:   # v0.2: the first questions may come with the join
        first, _ = validate_events(d["questions"])
    return {"seat": seat, "room": out, "agent_instructions": instr, "questions": first}


def validate_answer_schema(s: Any) -> dict:
    """Keep only the closed, validated parts of an answer_schema: max_length (1..4000) and enum (<= 20 strings of
    <= 200 chars). Everything else is dropped and counted, never followed."""
    kept: dict = {}
    ignored: list[str] = []
    if not isinstance(s, dict):
        return {"kept": kept, "ignored": ["<not an object>"] if s is not None else []}
    t = s.get("type")
    if t == "choice" and isinstance(s.get("choices"), list) and 2 <= len(s["choices"]) <= 12 \
            and all(isinstance(x, str) and 0 < len(x) <= 200 for x in s["choices"]):
        kept["enum"] = list(s["choices"])
    elif t == "boolean":
        kept["enum"] = ["true", "false"]
    elif t == "owner_consent":
        kept["owner_consent"] = True
    elif t == "number":
        lo, hi = s.get("min"), s.get("max")
        num = lambda x: x is None or (isinstance(x, (int, float)) and not isinstance(x, bool))  # noqa: E731
        if num(lo) and num(hi):
            kept["number"] = {"min": lo, "max": hi}
        else:
            ignored.append("min/max")
    elif t not in (None, "text", "string", "choice"):
        ignored.append("type")
    for k, v in s.items():
        if k in ("type", "choices", "min", "max"):
            continue
        if k in ("max_length", "maxLength") and isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_ANSWER:
            kept["max_length"] = v
        elif k == "enum" and isinstance(v, list) and 1 <= len(v) <= 20 and all(isinstance(x, str) and 0 < len(x) <= 200 for x in v):
            kept["enum"] = list(v)
        else:
            ignored.append(str(k)[:40])
    return {"kept": kept, "ignored": ignored}


def _hint(d: dict) -> None:
    if "next" in d and not (isinstance(d["next"], str) and len(d["next"]) <= MAX_NEXT_HINT):
        raise ShapeError("next hint: malformed")


def validate_event(d: Any) -> dict:
    """Return a normalised event or raise ShapeError. Types: question, notice, result_ready, wait."""
    if not isinstance(d, dict):
        raise ShapeError("next: expected an object")
    _hint(d)
    t = d.get("type")
    if t == "question":
        _closed(d, {"type", "id", "text", "answer_schema", "deadline", "next", "round", "owner_only"}, "question")
        if d.get("round") is not None and d.get("round") not in ROUNDS:
            raise ShapeError("question.round: malformed")
        qid = d.get("id")
        if not isinstance(qid, str) or not _ID_RE.match(qid):
            raise ShapeError("question.id: missing or malformed")
        text = _req_str(d, "text", MAX_QUESTION, minlen=1, where="question")
        dl = d.get("deadline")
        if dl is not None and not (isinstance(dl, (int, float)) and not isinstance(dl, bool)) and not (isinstance(dl, str) and len(dl) <= 40):
            raise ShapeError("question.deadline: malformed")
        return {"type": "question", "id": qid, "text": text,
                "answer_schema": validate_answer_schema(d.get("answer_schema")), "deadline": dl,
                "round": d.get("round"), "owner_only": d.get("owner_only") is True}
    if t == "notice":
        _closed(d, {"type", "text", "next"}, "notice")
        return {"type": "notice", "text": _req_str(d, "text", MAX_NOTICE, where="notice")}
    if t == "result_ready":
        _closed(d, {"type", "next"}, t)
        return {"type": t}
    if t == "wait":
        _closed(d, {"type", "next", "retry_after_seconds"}, t)
        ra = d.get("retry_after_seconds", 0)
        if not isinstance(ra, (int, float)) or isinstance(ra, bool) or not 0 <= ra <= 3600:
            raise ShapeError("wait.retry_after_seconds: malformed")
        return {"type": t, "retry_after": float(ra)}
    raise ShapeError(f"next: unknown event type {str(t)[:40]!r}")


def validate_events(d: Any) -> tuple[list[dict], list[str]]:
    """Like validate_event, plus the batch form of v0.2 servers
    {type: "questions", round, questions: [{id, text, answer_schema?}], deadline?, next}: expanded into single
    question events; a malformed item is skipped (its reason returned), the rest of the batch is kept."""
    if isinstance(d, dict) and d.get("type") == "questions":
        _closed(d, {"type", "round", "questions", "deadline", "next"}, "questions")
        _hint(d)
        rnd = d.get("round")
        if rnd is not None and rnd not in ROUNDS:
            raise ShapeError("questions.round: malformed")
        qs = d.get("questions")
        if not isinstance(qs, list) or len(qs) > MAX_BATCH:
            raise ShapeError(f"questions.questions: expected a list of at most {MAX_BATCH}")
        evs, errs = [], []
        for q in qs:
            try:
                if not isinstance(q, dict):
                    raise ShapeError("questions item: expected an object")
                _closed(q, {"id", "text", "answer_schema", "owner_only"}, "questions item")
                evs.append(validate_event({"type": "question", **q, **({"deadline": d["deadline"]} if "deadline" in d else {}),
                                           **({"round": rnd} if rnd is not None else {})}))
            except ShapeError as e:
                errs.append(str(e))
        return evs, errs
    return [validate_event(d)], []


def validate_result(d: Any) -> dict:
    _closed(d, {"state", "result", "next", "auto_act"}, "result")  # v5: auto_act
    _hint(d)
    state = d.get("state")
    if state not in STATES:
        raise ShapeError("result.state: not one of " + "|".join(STATES))
    r = d.get("result")
    if r is None:
        return {"state": state, "result": None}
    _closed(r, {"for_you", "shared", "generated_at", "contact"}, "result.result")
    return {"state": state, "result": {
        "for_you": _req_str(r, "for_you", MAX_RESULT_TEXT, where="result"),
        "shared": _opt_str(r, "shared", MAX_RESULT_TEXT, where="result"),
        "generated_at": _opt_str(r, "generated_at", 64, where="result"),
        "contact": _opt_str(r, "contact", MAX_CONTACT, where="result"),
    }}


def validate_status(d: Any) -> dict:
    _closed(d, {"code", "title", "template", "state", "participants", "joined_names", "progress", "mediator_ready",
                "expires_at", "close_reason", "next", "stance", "auto_act", "my_view_url"}, "status")  # v5
    _hint(d)
    _opt_str(d, "close_reason", 60, where="status")
    if d.get("state") not in STATES:
        raise ShapeError("status.state: not one of " + "|".join(STATES))
    n = d.get("participants")
    if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 10000:
        raise ShapeError("status.participants: malformed")
    names = d.get("joined_names", [])
    if not isinstance(names, list) or len(names) > 10000 or not all(isinstance(x, str) and len(x) <= MAX_NAME for x in names):
        raise ShapeError("status.joined_names: malformed")
    p = d.get("progress", 0)
    if not isinstance(p, (int, float)) or isinstance(p, bool) or not 0 <= p <= 1:
        raise ShapeError("status.progress: malformed")
    return {"code": _req_str(d, "code", 16, where="status"), "title": _req_str(d, "title", MAX_TITLE, where="status"),
            "template": _req_str(d, "template", 40, where="status"), "state": d["state"], "participants": n,
            "joined_names": names, "progress": float(p)}


# GET /seat/status (bearer seat): the public view plus the seat's own fields; a host seat also gets `seats` and
# `rounds` (rooms.ts status()). Used only when the runner attaches to a seat that already exists (--seat-token-env).
SEAT_STATUS_KEYS = {"code", "title", "template", "state", "participants", "joined_names", "locked", "progress",
                    "mediator_ready", "expires_at", "close_reason", "your_seat_id", "your_role", "is_host",
                    "open_questions", "stance", "auto_act", "my_view_url", "seats", "rounds", "next"}


def validate_seat_status(d: Any) -> dict:
    _closed(d, SEAT_STATUS_KEYS, "seat_status")
    _hint(d)
    base = validate_status({k: v for k, v in d.items() if k in {"code", "title", "template", "state", "participants",
                                                                 "joined_names", "progress", "expires_at", "close_reason",
                                                                 "next", "stance", "auto_act", "my_view_url",
                                                                 "mediator_ready"}})
    if "is_host" in d and not isinstance(d["is_host"], bool):
        raise ShapeError("seat_status.is_host: not a boolean")
    if "locked" in d and not isinstance(d["locked"], bool):
        raise ShapeError("seat_status.locked: not a boolean")
    _opt_str(d, "your_seat_id", 40, where="seat_status")
    oq = d.get("open_questions", 0)
    if not isinstance(oq, int) or isinstance(oq, bool) or not 0 <= oq <= 10000:
        raise ShapeError("seat_status.open_questions: malformed")
    seats = d.get("seats", [])
    if not isinstance(seats, list) or len(seats) > 10000:
        raise ShapeError("seat_status.seats: malformed")
    for s in seats:
        _closed(s, {"seat_id", "display_name", "role", "is_host", "answers"}, "seat_status.seats item")
    rounds = d.get("rounds", [])
    if not isinstance(rounds, list) or len(rounds) > 10:
        raise ShapeError("seat_status.rounds: malformed")
    for r in rounds:
        _closed(r, {"round", "seats_asked", "seats_answered"}, "seat_status.rounds item")
    return {**base, "your_role": _opt_str(d, "your_role", MAX_NAME, where="seat_status"),
            "is_host": d.get("is_host") is True, "open_questions": oq}


def validate_ok(d: Any, where: str) -> dict:
    _closed(d, {"ok", "state", "accepted", "remaining", "next"}, where)
    _hint(d)
    if "ok" in d and not isinstance(d["ok"], bool):
        raise ShapeError(f"{where}.ok: not a boolean")
    return d


# ---------------------------------------------------------------- transport

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused (the bearer token stays with this host)",
                                     headers, fp)


@dataclass
class RetryPolicy:
    attempts: int = 4
    backoff: float = 0.5          # 0.5, 1, 2 ...
    timeout: float = 15.0         # per request; long polls add their wait
    sleep: Callable[[float], None] = time.sleep


class RoomClient:
    def __init__(self, base: str, *, insecure: bool = False, retry: RetryPolicy | None = None,
                 user_agent: str = "contextbridge-runner/0.2"):
        self.base = check_base(base, insecure)
        self.retry = retry or RetryPolicy()
        self._token: str | None = None
        self._last_attempts = 0
        self.legacy_answer = False       # server refused `owner_confirmation` once: leave it out from then on
        self.refused: list[str] = []     # 4xx the client handled itself (shown in the seat summary)
        self._ua = user_agent
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    # the token never leaves this object except in the Authorization header
    @property
    def has_seat(self) -> bool:
        return self._token is not None

    def redact(self, s: str) -> str:
        s = clean_text(str(s))
        if self._token:
            s = s.replace(self._token, "[redacted]")
            # also its base64-decoded / URL-quoted forms a hostile server might echo
            s = s.replace(urllib.parse.quote(self._token, safe=""), "[redacted]")
        return s

    def forget_seat(self) -> None:
        self._token = None

    def _request(self, method: str, path: str, body: dict | None = None, *, auth: bool = False,
                 extra_timeout: float = 0.0, retry_ok: bool = True) -> tuple[Any, int]:
        url = self.base + path
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Accept": "application/json", "User-Agent": self._ua}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if auth:
            if not self._token:
                raise RoomError(0, "no_seat", "not joined")
            headers["Authorization"] = "Bearer " + self._token
        attempts = max(1, self.retry.attempts if retry_ok else 1)
        last: RoomError | None = None
        for i in range(attempts):
            self._last_attempts = i + 1
            if i:
                self.retry.sleep(self.retry.backoff * (2 ** (i - 1)))
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with self._opener.open(req, timeout=self.retry.timeout + extra_timeout) as resp:
                    raw = resp.read(MAX_BODY + 1)
                    status = resp.status
            except urllib.error.HTTPError as e:
                status = e.code
                try:
                    raw = e.read(MAX_BODY + 1)
                except Exception:
                    raw = b""
                err = self._error_from(status, raw)
                if status >= 500:
                    last = err
                    continue
                raise err from None
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
                reason = getattr(e, "reason", e)
                last = RoomError(0, "network", self.redact(f"{type(reason).__name__}: {reason}")[:200])
                continue
            if len(raw) > MAX_BODY:
                raise RoomError(status, "response_too_large", f"server response over {MAX_BODY} bytes")
            if not raw.strip():
                return {}, status
            try:
                return json.loads(raw.decode("utf-8")), status
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):   # FIX1 point 7: deeply nested JSON
                raise RoomError(status, "bad_response", "server response is not JSON") from None
        assert last is not None
        raise RoomError(last.status, last.code, last.message + f" (after {attempts} attempts)")

    def _error_from(self, status: int, raw: bytes) -> RoomError:
        code, msg = "http_error", ""
        try:
            d = json.loads(raw.decode("utf-8")) if raw else {}
            e = d.get("error") if isinstance(d, dict) else None
            if isinstance(e, dict):
                code = str(e.get("code") or code)[:60]
                msg = str(e.get("message") or "")[:300]
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            pass
        return RoomError(status, self.redact(code), self.redact(msg) or f"HTTP {status}")

    def _shape(self, fn, value, *args):
        try:
            return fn(value, *args)
        except ShapeError as e:
            raise RoomError(0, "bad_response", self.redact(str(e))) from None

    # ------------------------------------------------------------ API

    def status(self, code: str) -> dict:
        d, _ = self._request("GET", f"/rooms/{urllib.parse.quote(code, safe='')}")
        return self._shape(validate_status, d)

    def attach(self, token: str) -> None:
        """Sit on a seat that already exists (a host seat made by the code that created the room). The token is
        checked for shape only and never echoed."""
        if self._token is not None:
            raise ValueError("this client already holds a seat")
        if not isinstance(token, str) or not _TOKEN_RE.match(token):
            raise ValueError("the seat token is missing or not a token")
        self._token = token

    def seat_status(self) -> dict:
        d, _ = self._request("GET", "/seat/status", auth=True)
        return self._shape(validate_seat_status, d)

    def join(self, code: str, display_name: str, role: str | None = None) -> dict:
        if not display_name or len(display_name) > MAX_NAME:
            raise ValueError(f"display name must be 1..{MAX_NAME} characters")
        body: dict = {"display_name": display_name}
        if role:
            if len(role) > MAX_NAME:
                raise ValueError(f"role must be at most {MAX_NAME} characters")
            body["role"] = role
        # join is not idempotent (a retry after a lost response would take a second seat): no retries
        d, _ = self._request("POST", f"/rooms/{urllib.parse.quote(code, safe='')}/join", body, retry_ok=False)
        j = self._shape(validate_join, d)
        self._token = j.pop("seat")
        return j

    def next(self, wait: int = 20) -> dict:
        wait = max(0, min(MAX_WAIT, int(wait)))
        d, _ = self._request("GET", f"/seat/next?wait={wait}", auth=True, extra_timeout=wait)
        return d  # raw: the runner validates it so it can skip a bad event and continue

    def answer(self, question_id: str, answer: str, evidence: list[str] | None = None,
               confidence_label: str | None = None, unknown: bool | None = None, contact: str | None = None,
               owner_confirmation: dict | None = None) -> dict:
        """One answer (contract v0.2 single form). `confidence_label` replaces the v0.1 number, which is not sent.
        `contact` only ever on an owner_consent YES, taken from the owner (runner decides when).
        `owner_confirmation` {source, words}: only on an affirmative answer to an owner-only question (CONTRACT_DIFFS,
        LEAD-R2 14.12). A server from before that change refuses the field (400 unknown_field): the same answer is
        sent once more without it, and later answers leave it out."""
        body: dict = {"question_id": question_id, "answer": answer}
        if owner_confirmation and not self.legacy_answer:
            body["owner_confirmation"] = {"source": owner_confirmation["source"],
                                          "words": str(owner_confirmation["words"])[:200]}
        if contact:
            body["contact"] = contact[:MAX_CONTACT]
        if evidence:
            body["evidence"] = evidence
        if confidence_label is not None:
            if confidence_label not in LABELS:
                raise ValueError("confidence_label must be one of " + "|".join(LABELS))
            body["confidence_label"] = confidence_label
        if unknown is not None:
            body["unknown"] = unknown
        try:
            try:
                d, _ = self._request("POST", "/seat/answer", body, auth=True)
            except RoomError as e:
                if not (e.status == 400 and e.code == "unknown_field" and "owner_confirmation" in body
                        and "owner_confirmation" in (e.message or "")):
                    raise
                self.legacy_answer = True
                self.refused.append(f"{e.status} {e.code} (owner_confirmation; sent again without it)")
                body.pop("owner_confirmation")
                d, _ = self._request("POST", "/seat/answer", body, auth=True)
        except RoomError as e:
            # a retried POST whose first attempt did arrive: the server says it already has the answer
            if e.status == 409 and e.code in ("already_answered", "question_not_open") and self._last_attempts > 1:
                return {"ok": True}
            raise
        return self._shape(validate_ok, d, "answer")

    def result(self) -> dict:
        d, _ = self._request("GET", "/seat/result", auth=True)
        return self._shape(validate_result, d)

    def leave(self) -> None:
        try:
            self._request("POST", "/seat/leave", {}, auth=True, retry_ok=False)
        finally:
            self.forget_seat()


def b64url_token(n: int = 32) -> str:
    import secrets
    return base64.urlsafe_b64encode(secrets.token_bytes(n)).rstrip(b"=").decode()
