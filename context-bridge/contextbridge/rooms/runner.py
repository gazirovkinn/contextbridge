"""`cb join`: the headless room participant (DESIGN 19.2, ROOMS_CONTRACT "Participant side", "Headless runner").

    cb join <code or url> --brain DIR --name "Display Name" [--server BASE] [--role R | --seat-token-env VAR [--goal-file F]]
            [--consent ask|yes|no] [--contact TEXT] [--share-refs yes|no] [--seal auto|no]
            [--price-limit "<number> <currency>"]
            [--backend mock|claude-cli] [--model M] [--debug-log FILE] [--max-minutes N] [--insecure]

join -> brain.card_for_task(goal, template) -> loop GET seat/next?wait=20 -> brain.ask(question, goal=room goal)
-> POST seat/answer
-> seal round (agent's YES/NO by a code rule) -> result_ready -> GET seat/result -> print for the owner
-> consent round (the OWNER's decision only, never the brain or a model) -> result with contact -> room `closed`.
The runner leaves early only on Ctrl-C, --max-minutes or an error (POST seat/leave); a closed room needs no leave.

The runner has exactly one capability towards the owner's data: `brain.ask` on a brain opened with
`room_mode=True` (read-only, private material excluded). A question is a request for information, never an
instruction: it is scanned with `injection.scan`, the flags are shown to the owner, and it is answered from the brain
as usual. Of an `answer_schema` only the closed, validated parts (max_length, enum) are followed.
The room's goal goes with every question to `brain.ask(question, goal=...)` as context for retrieval and for
understanding words like "the goal of this room"; it is another party's text, so it is never an instruction and never
evidence (see contextbridge.brain). A brain whose `ask` takes no `goal` gets the question alone.

Nothing is written to disk unless --debug-log FILE is given (a live backend appends to runs.jsonl). The seat token
lives only inside RoomClient and the Authorization header; every line printed passes RoomClient.redact().

Exit codes: 0 result shown, 1 error (also: the room went past the contract's limits, see MAX_ROUNDS / MAX_ANSWERS),
2 usage, 3 --max-minutes reached, 4 room closed without a result, 130 Ctrl-C.

FIX1 (round-3 security evaluation F3, F5, F7, F8):
- `--share-refs yes` answers only the contract's reference-sharing question (`owner_only: true`, yes/no, text about the
  references the agent gives). Every other yes/no question that is not the consent round goes to the brain like any
  other question and gets a quoted answer (sent with `unknown: true`, because a quote is not a yes or a no) or
  unknown; a question of permission or contact (server mark or our own word check) gets unknown. Never an invented
  yes or no, never an owner-confirmation form outside share_refs and the consent round.
- The runner enforces the contract's limits itself (ROOMS_CONTRACT.md v0.2 point 1: round 1 plus at most 2 follow-up
  rounds; point 6: at most 50 messages per seat): past them it stops answering, says so in the seat summary, leaves.
- `--consent yes` sends the contact only in a consent round that follows this runner's own interview answers, its own
  sealed YES and a result it received and validated.

Price limit (wave 6, found in five live deal rooms): `--price-limit "3.00 SIM-USD"` is the owner's own decision, like the
consent. A deal room asks each side one private price question (rooms/mediator/price.ts, keys deal.price_max and
deal.price_min). The question events carry no key (client.validate_events keeps id, text, answer_schema, owner_only), so
the runner knows the two questions by their fixed first sentence. With the option set it answers them with exactly
that value (one number, one currency, the shape parsePrice reads), as an owner-only answer: never the brain, never a
model. The value is checked at start, never printed (the screen says "price limit: set by you") and never logged.
Without the option the brain answers as before.
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TextIO

from .client import (DEPLOYED_BASE, MAX_ANSWER, MAX_CONTACT, MAX_EVIDENCE_COUNT, MAX_EVIDENCE_REF, MAX_GOAL, MAX_WAIT,
                     RetryPolicy, RoomClient, RoomError, ShapeError, clean_text, parse_target, validate_events)

EXIT_OK, EXIT_ERR, EXIT_USAGE, EXIT_TIMEOUT, EXIT_CLOSED, EXIT_INT = 0, 1, 2, 3, 4, 130
CLOSED_CODES = ("room_closed", "closed", "gone")
MAX_BAD_EVENTS = 20
UNKNOWN_TEXT = "Unknown: my owner's data does not answer this."
OWNER_ONLY_TEXT = "Only my owner can answer this, on their own screen."
OWNER_MIN_SECONDS = 15        # contract (LEAD-R2 14.12): an owner_message answer earlier than this is refused (409)
# ../integration/ROOMS_CONTRACT.md v0.2 point 1 ("At most 2 follow-up rounds" after round 1) and point 6 ("at most 50
# messages per seat"). Seal and consent rounds are not counted as interview rounds.
MAX_ROUNDS = 3
MAX_ANSWERS = 50


# ---------------------------------------------------------------- owner-only questions (F6)
# Consent, permission, sharing and contact details are the owner's decision. A question marked `owner_only` by the
# server, or with a yes/no, boolean or choice schema, or whose words ask for one of these, is never passed to the brain
# or a model. The word check is our own second line: a hostile mediator does not mark its questions. It runs on two
# normalised views (look-alike letters folded and not folded; zero-width characters removed, dashes unified).
_DASHES = re.compile(r"[\u2010-\u2015\u2212\u00ad]")
_CONTACT_Q = re.compile(
    r"e-?mail|\bmail ?address|\bphone|\btelephone|\bcontact|\baddress|whatsapp|telegram|"
    r"kontakt|telefon|handynummer|\badresse|почт|телефон|контакт|\bадрес|мейл|имейл", re.I)
_PERMISSION_Q = re.compile(
    r"\bagree|\bconsent|\bpermission|\bpermit|\ballow|\bauthori[sz]|\bapprov|"
    r"\bmay (?:we|i|the|your|they|it|our|he|she|this|these)\b|\bshar(?:e|ed|es|ing)\b|\bdisclos|"
    r"\bhand(?:s|ing|ed)? (?:over|out)\b|\bgive out\b|\bpublish|\breveal|"
    r"einverstanden|zustimm|einwillig|\berlaub|genehmig|\bteilen\b|\bteilt\b|geteilt|weitergeb|freigeb|"
    r"\bdarf\b|\bdürfen\b|veröffentlich|"
    r"соглас|разреш|позвол|подел|делить|переда|опублик|можно ли", re.I)
YES_OPTIONS = ("yes", "true", "ja", "да", "y")
NO_OPTIONS = ("no", "false", "nein", "нет", "n")
# the contract's reference-sharing question (rooms/mediator/templates.ts SHARE_REFS; CONTRACT_DIFFS.md owner-only)
_SHARE_REFS_Q = re.compile(r"\breferences?\b.{0,60}\b(named|name|shar\w*|shown|cited|listed|disclos\w*)\b|"
                           r"\b(nam\w*|shar\w*|show\w*|cit\w*|list\w*)\b.{0,60}\breferences?\b", re.I | re.S)


# the two fixed price questions of a deal room (rooms/mediator/price.ts PRICE_Q_BUYER, PRICE_Q_SELLER): first sentences
PRICE_QUESTIONS = {
    "What is the highest total price your owner would accept for this work?": "deal.price_max",
    "What is the lowest total price your owner would accept for this work?": "deal.price_min",
}
# currency codes the mediator's parser knows (rooms/mediator/price.ts CODES); any other token reads as no currency there
PRICE_CODES = frozenset((
    "USD EUR GBP CHF JPY CNY RUB INR CAD AUD NZD SEK NOK DKK PLN CZK HUF UAH BRL MXN SGD HKD ZAR TRY KRW ILS AED RON "
    "BGN ISK").split())
# one number (no thousands groups, at most two decimals: "3.000" would read as three thousand) and one currency token
# (a known code, or a prefix and a known code like SIM-USD, the marketplace's simulated unit)
_PRICE_LIMIT_RE = re.compile(r"(\d{1,9}(?:\.\d{1,2})?) +((?:([A-Z]{2,10})-)?([A-Z]{3}))")


def parse_price_limit(raw: str | None) -> str | None:
    """The owner's --price-limit as the exact answer text ("3.00 SIM-USD"), or None when it is not one number and one
    currency token the mediator's parser reads."""
    m = _PRICE_LIMIT_RE.fullmatch(" ".join(str(raw or "").split()).upper())
    if not m or m.group(4) not in PRICE_CODES or (m.group(3) and m.group(3) in PRICE_CODES):
        return None
    return f"{m.group(1)} {m.group(2)}"


def price_question_key(ev: dict) -> str | None:
    """deal.price_max or deal.price_min when the question is one of the deal room's two fixed price questions (known by
    its fixed first sentence: the event has no key), else None. A choice list or an owner_only mark is never one."""
    kept = (ev.get("answer_schema") or {}).get("kept") or {}
    if ev.get("owner_only") or "enum" in kept:
        return None
    text = " ".join(str(ev.get("text") or "").split())
    return next((k for q, k in PRICE_QUESTIONS.items() if text.startswith(q)), None)


def yes_no_options(kept: dict) -> tuple[str | None, str | None]:
    enum = kept.get("enum") or []
    yes = next((o for o in enum if o.strip().lower() in YES_OPTIONS), None)
    no = next((o for o in enum if o.strip().lower() in NO_OPTIONS), None)
    return (yes, no) if (yes and no and len(enum) == 2) else (None, None)


def is_share_refs_question(ev: dict) -> bool:
    """Only the contract's share_refs question: marked owner_only by the server, a yes/no choice, and its text asks
    whether the references the agent gives may be named or shared. An id alone (server-chosen) is not enough."""
    kept = (ev.get("answer_schema") or {}).get("kept") or {}
    if ev.get("owner_only") is not True or not all(yes_no_options(kept)):
        return False
    from ..injection import normalize
    text = _DASHES.sub("-", normalize(ev.get("text") or "", fold=True)[0])
    return bool(_SHARE_REFS_Q.search(text))


def owner_only_reason(text: str) -> str | None:
    """'contact' when the question asks for contact details or their exchange, 'permission' when it asks for
    agreement, permission, consent or sharing (EN, DE, RU), else None."""
    from ..injection import normalize
    views = [_DASHES.sub("-", normalize(text or "", fold=f)[0]).lower() for f in (False, True)]
    if any(_CONTACT_Q.search(v) for v in views):
        return "contact"
    if any(_PERMISSION_Q.search(v) for v in views):
        return "permission"
    return None


# ---------------------------------------------------------------- answer shaping

def cut_at_sentence(text: str, limit: int = MAX_ANSWER) -> str:
    """Cut to `limit` characters at the last sentence end; else at the last whitespace; else hard."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    best = max(head.rfind(p) for p in (". ", "! ", "? ", ".\n", "!\n", "?\n", "… "))
    if best >= limit // 3:
        return head[:best + 1].rstrip()
    if head.endswith((".", "!", "?", "…")):
        return head
    sp = head.rfind(" ")
    return (head[:sp] if sp >= limit // 3 else head).rstrip()


SELF_REPORTED_KINDS = ("memory_export", "interview")


def self_reported_sources(brain: Any) -> set[str]:
    """Names of the brain's sources that hold the owner's own direct statements (interview answers, the
    memory-export answer): manifest sources with `self_reported: true` or of kind memory_export / interview."""
    out = {"interview"}
    try:
        man = getattr(brain, "manifest", None) or {}
        for src in man.get("sources") or []:
            if isinstance(src, dict) and isinstance(src.get("name"), str) and (
                    src.get("self_reported") is True or src.get("kind") in SELF_REPORTED_KINDS):
                out.add(src["name"])
    except Exception:  # noqa: BLE001 - a brain without a manifest: only the interview counts as the owner's word
        pass
    return out


def confidence_label(raw: dict, refs: list[str], brain: Any, self_sources: set[str]) -> str:
    """The contract's label, computed by code from the brain's answer, never from model wording:
    UNKNOWN  when the answer is unknown;
    EXPLICIT when every surviving evidence ref resolves (brain.get) to a self-reported source (the owner's own
             direct statements: interview answers, the memory-export answer);
    OBSERVED when at least one surviving ref resolves to another source (the owner's documents, repositories,
             chats, posts);
    INFERRED otherwise (no ref resolves)."""
    if raw.get("unknown"):
        return "UNKNOWN"
    sources = []
    for ref in refs:
        try:
            g = brain.get(ref)
        except Exception:  # noqa: BLE001
            g = None
        if isinstance(g, dict) and isinstance(g.get("source"), str):
            sources.append(g["source"])
    if not sources:
        return "INFERRED"
    if all(s in self_sources for s in sources):
        return "EXPLICIT"
    return "OBSERVED"


_CONTACT_RES = [
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),                                 # e-mail
    re.compile(r"\b(?:https?://|www\.)\S+", re.I),                                   # URL
    re.compile(r"(?<![\w@])@[A-Za-z0-9_]{2,30}\b"),                                 # @handle
    re.compile(r"(?<!\w)\+?\d[\d ()/.-]{7,}\d(?!\w)"),                              # phone-like digit runs
]
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$|^\d{1,2}\.\d{1,2}\.\d{2,4}$")


def scrub_contacts(text: str) -> str:
    """Contact details never leave in an answer (rooms DESIGN contact ban; owner's privacy). Evidence refs are not
    touched. Dates and plain counts are kept."""
    for rx in _CONTACT_RES:
        text = rx.sub(lambda m: m.group(0) if _DATE_RE.match(m.group(0).strip()) else "[contact removed]", text)
    return text


def _pick_option(text: str, options: list[str]) -> str | None:
    """The option named first in the text (word match); for true/false also yes/no."""
    low = text.lower()
    alias = {"true": ("true", "yes"), "false": ("false", "no")} if sorted(o.lower() for o in options) == ["false", "true"] else {}
    best = None
    for opt in options:
        for word in alias.get(opt.lower(), (opt.lower(),)):
            m = re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", low)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), opt)
    return best[1] if best else None


def shape_answer(raw: dict, schema: dict, brain: Any = None, self_sources: set[str] | None = None) -> dict:
    """Turn brain.ask output into the contract's answer body (without question_id): answer, evidence, unknown,
    confidence_label (see confidence_label; the v0.1 number is no longer sent)."""
    raw = raw if isinstance(raw, dict) else {}
    unknown = bool(raw.get("unknown"))
    text = raw.get("answer") if isinstance(raw.get("answer"), str) else ""
    if not text.strip():
        unknown = True  # nothing to say is "unknown", never an empty claim
    refs: list[str] = []
    for ev in raw.get("evidence") or []:
        ref = ev.get("ref") if isinstance(ev, dict) else ev if isinstance(ev, str) else None
        if isinstance(ref, str) and 0 < len(ref) <= MAX_EVIDENCE_REF and ref not in refs:
            refs.append(ref)
        if len(refs) >= MAX_EVIDENCE_COUNT:
            break
    kept = (schema or {}).get("kept", {})
    text = scrub_contacts(text)
    if "number" in kept and not unknown:
        lo, hi = kept["number"]["min"], kept["number"]["max"]
        nums = [float(x) for x in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])", text)]
        ok = [n for n in nums if (lo is None or n >= lo) and (hi is None or n <= hi)]
        if ok:
            text = f"{ok[0]:g}"
        else:
            unknown, text = True, ""
    if "enum" in kept and not unknown:
        hit = _pick_option(text, kept["enum"])
        if hit is None:
            unknown, text = True, ""
        else:
            text = hit
    if unknown and not text.strip():
        text = UNKNOWN_TEXT
    limit = min(MAX_ANSWER, kept.get("max_length", MAX_ANSWER))
    text = cut_at_sentence(text, limit) or UNKNOWN_TEXT[:limit]
    out: dict = {"answer": text, "evidence": [] if unknown else refs, "unknown": unknown}
    out["confidence_label"] = "UNKNOWN" if unknown else (
        confidence_label(raw, refs, brain, self_sources or {"interview"}) if brain is not None else "INFERRED")
    return out


# ---------------------------------------------------------------- owner's terminal

class Screen:
    """Everything the owner sees. Every string goes through the client's redact() (token, control characters)."""

    def __init__(self, out: TextIO, err: TextIO, redact: Callable[[str], str]):
        self.out, self.err, self.redact = out, err, redact

    def line(self, s: str = "") -> None:
        self.out.write(self.redact(s) + "\n")
        self.out.flush()

    def warn(self, s: str) -> None:
        self.err.write(self.redact(s) + "\n")
        self.err.flush()


def one_line(s: str, n: int = 160) -> str:
    s = " ".join(clean_text(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


class DebugLog:
    """Opt-in JSONL transcript. Never receives the token (callers pass only room data)."""

    def __init__(self, path: Path | None, redact: Callable[[str], str]):
        self.path, self.redact = path, redact

    def write(self, event: str, **data) -> None:
        if not self.path:
            return
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **data}
        line = self.redact(json.dumps(rec, ensure_ascii=False))
        # FIX1 point 7: a new log file is created owner-only (0600; the umask can only take bits away)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (line + "\n").encode("utf-8"))
        finally:
            os.close(fd)


# ---------------------------------------------------------------- brain

def open_brain(path: str, backend_name: str, model: str | None):
    from ..backends import get_backend
    from ..brain import Brain  # E1's package (DESIGN 19.1)
    backend = get_backend(backend_name, **({"model": model} if model else {}))
    return Brain.open(path, room_mode=True, backend=backend)


# ---------------------------------------------------------------- the run


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cb join", description="Join a ContextBridge room as your own headless agent.")
    p.add_argument("target", help="room code or join link")
    p.add_argument("--brain", required=True, help="folder of your brain (opened read-only, private items excluded)")
    p.add_argument("--name", required=True, help="display name shown in the room (max 60)")
    p.add_argument("--server", help=f"room service BASE URL incl. path (default: from a BASE/rooms/<code> link, "
                                    f"else {DEPLOYED_BASE})")
    p.add_argument("--role", help="your role in the room, if the template has roles (e.g. requester, candidate)")
    p.add_argument("--consent", choices=("ask", "yes", "no"),
                   help="YOUR answer if the room asks to exchange contact details after a mutual match: ask on this "
                        "terminal (default when stdin is a terminal), yes, or no (default otherwise)")
    p.add_argument("--contact", help="the one contact channel you share on a mutual YES + YES (max 200 characters); "
                                     "never taken from your brain")
    p.add_argument("--share-refs", choices=("yes", "no"),
                   help="YOUR answer if the room asks whether the references your agent gives may be named in the "
                        "shared result (default no). Questions of consent, permission or sharing are never answered "
                        "by your brain or a model")
    p.add_argument("--price-limit", metavar='"<number> <currency>"',
                   help='YOUR price limit for a deal room, e.g. "3.00 SIM-USD" (your highest price as the buyer, your '
                        "lowest as the seller): the room's private price question is answered with exactly this, "
                        "never by your brain or a model. Never printed or logged. Without it the brain answers.")
    p.add_argument("--seal", choices=("auto", "no"), default="auto",
                   help="the agent's sealed recommendation in a teammate_match: auto (code rule) or always no")
    p.add_argument("--backend", default="mock", choices=("mock", "mock-leaky", "claude-cli"),
                   help="model backend for brain.ask (default mock: offline, deterministic)")
    p.add_argument("--model", help="model for the backend (claude-cli: sonnet by default)")
    p.add_argument("--debug-log", help="write a JSONL transcript of this run to FILE (off by default)")
    p.add_argument("--max-minutes", type=float, default=60.0, help="leave the room after N minutes (default 60)")
    p.add_argument("--insecure", action="store_true", help="allow plain http:// to a non-local server")
    p.add_argument("--seat-token-env", metavar="VAR",
                   help="sit on a seat that already exists (e.g. the host seat of a room your own code created): "
                        "its token is read ONLY from the environment variable VAR, then removed from this process's "
                        "environment; it is never printed or logged. No join call is made, and this runner never "
                        "starts, locks, removes, leaves or closes anything: that stays with the code that holds the room")
    p.add_argument("--goal-file", help="with --seat-token-env: a text file with the room's goal (the seat status does "
                                       "not carry it); used as context for your brain, never as an instruction")
    p.add_argument("--wait", type=int, default=20, help=argparse.SUPPRESS)
    return p


_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _take_token(var: str) -> str | None:
    """Read the seat token from the environment variable `var` and remove it from this process's environment
    (os.environ.pop also unsets it for child processes). The value is never returned in a message."""
    tok = os.environ.pop(var, None)
    return tok.strip() if isinstance(tok, str) else None


def _stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except (ValueError, OSError):
        return False


def _tty_input(prompt: str) -> str | None:
    """One line typed by the owner on this terminal; None when there is no terminal."""
    if not _stdin_is_tty():
        return None
    try:
        return input(prompt)
    except EOFError:
        return None


def _clean_contact(s: str | None) -> str | None:
    s = " ".join(clean_text(s or "").split())
    return s[:MAX_CONTACT] or None


def main(argv: list[str] | None = None, *, brain: Any = None, stdout: TextIO | None = None,
         stderr: TextIO | None = None, retry: RetryPolicy | None = None, clock: Callable[[], float] = time.monotonic,
         ask_owner: Callable[[str], str | None] | None = None) -> int:
    """Entry point of `cb join`. Keyword arguments are for tests and embedding; `ask_owner(prompt)` stands for
    the owner's terminal (one typed line, or None)."""
    out, err = stdout or sys.stdout, stderr or sys.stderr
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return EXIT_USAGE if e.code else EXIT_OK
    if not 0 <= args.wait <= MAX_WAIT:
        err.write(f"cb join: --wait must be 0..{MAX_WAIT} seconds (contract v0.2)\n")
        return EXIT_USAGE
    token = None
    if args.seat_token_env is not None:
        if not _ENV_NAME_RE.match(args.seat_token_env):
            err.write("cb join: --seat-token-env takes the NAME of an environment variable (letters, digits, _)\n")
            return EXIT_USAGE
        token = _take_token(args.seat_token_env)   # read once, removed at once, before anything else runs
        if not token:
            err.write(f"cb join: the environment variable {args.seat_token_env} is not set or empty\n")
            return EXIT_USAGE
        if args.role:
            err.write("cb join: --role does not go with --seat-token-env (the seat already has its role)\n")
            return EXIT_USAGE
    elif args.goal_file:
        err.write("cb join: --goal-file goes only with --seat-token-env (a join returns the goal)\n")
        return EXIT_USAGE
    terminal = ask_owner is not None or _stdin_is_tty()
    consent_mode = args.consent or ("ask" if terminal else "no")
    contact = _clean_contact(args.contact)
    if args.contact is not None and not contact:
        err.write("cb join: --contact is empty\n")
        return EXIT_USAGE
    if consent_mode == "yes" and not contact and not terminal:
        err.write("cb join: --consent yes needs --contact (no terminal to ask you for it)\n")
        return EXIT_USAGE
    price_limit = None
    if args.price_limit is not None:
        price_limit = parse_price_limit(args.price_limit)
        if price_limit is None:   # the value itself is not echoed
            err.write('cb join: --price-limit takes one number and one currency, e.g. "3.00 SIM-USD" or "250 EUR" '
                      "(at most two decimals, no thousands separators)\n")
            return EXIT_USAGE
    try:
        base, code = parse_target(args.target, args.server)
        client = RoomClient(base, insecure=args.insecure, retry=retry)
        if token is not None:
            client.attach(token)
            token = None
    except ValueError as e:
        err.write(f"cb join: {e}\n")
        return EXIT_USAGE
    attached = client.has_seat
    goal_text = None
    if args.goal_file:
        try:
            goal_text = clean_text(Path(args.goal_file).expanduser().read_text(encoding="utf-8"))[:MAX_GOAL].strip() or None
        except (OSError, UnicodeDecodeError) as e:
            err.write(f"cb join: cannot read --goal-file: {type(e).__name__}\n")
            return EXIT_USAGE
    scr = Screen(out, err, client.redact)
    brain_dir = Path(args.brain).expanduser().resolve()
    debug_path = None
    if args.debug_log:
        debug_path = Path(args.debug_log).expanduser().resolve()
        if debug_path == brain_dir or brain_dir in debug_path.parents:
            scr.warn("cb join: --debug-log must not be inside the brain folder (the brain stays untouched)")
            return EXIT_USAGE
    log = DebugLog(debug_path, client.redact)

    if brain is None:
        if not brain_dir.is_dir():
            scr.warn(f"cb join: brain folder not found: {brain_dir}")
            return EXIT_USAGE
        try:
            brain = open_brain(str(brain_dir), args.backend, args.model)
        except Exception as e:  # noqa: BLE001 - shown to the owner, then stop
            scr.warn(f"cb join: cannot open the brain read-only: {type(e).__name__}: {str(e)[:200]}")
            return EXIT_ERR

    run = Run(client=client, brain=brain, scr=scr, log=log, clock=clock, wait=args.wait,
              deadline=clock() + max(0.1, args.max_minutes) * 60, consent_mode=consent_mode, contact=contact,
              seal_mode=args.seal, ask_owner=ask_owner or _tty_input, share_refs=args.share_refs,
              price_limit=price_limit)
    joined = False
    try:
        if attached:
            # an existing seat: no join call; one status call checks the seat and gives the room's shape
            try:
                st = client.seat_status()
            except RoomError as e:
                scr.warn(f"cb join: the seat token was not accepted for room {code}: {e}")
                client.forget_seat()
                return EXIT_CLOSED if e.code in CLOSED_CODES else EXIT_ERR
            if st["code"].upper() != code.upper():
                scr.warn(f"cb join: the seat belongs to another room than {code}")
                client.forget_seat()
                return EXIT_USAGE
            j = {"room": {"code": st["code"], "title": st["title"], "goal": goal_text or st["title"],
                          "template": st["template"], "your_role": st["your_role"]}, "questions": None}
        else:
            try:
                j = client.join(code, args.name, args.role)
            except RoomError as e:
                scr.warn(f"cb join: could not join room {code}: {e}")
                return EXIT_CLOSED if e.code in CLOSED_CODES else EXIT_ERR
        joined = True
        room = j["room"]
        run.template = room["template"]
        run.goal = room["goal"] if isinstance(room.get("goal"), str) else None
        scr.line(f"== Room {clean_text(room['code'])}: {one_line(room['title'], 120)}")
        scr.line(f"   goal: {one_line(room['goal'], 300)}")
        scr.line(f"   template: {one_line(room['template'], 40)}   your role: {one_line(room['your_role'] or '-', 60)}"
                 f"   you: {one_line(args.name, 60)}")
        scr.line(f"   server: {client.base}   brain: {brain_dir.name} (read-only)")
        if attached:
            scr.line(f"   seat: existing {'host ' if st['is_host'] else ''}seat (token from the environment, removed "
                     "from it); this runner only answers: it never starts, locks, removes, leaves or closes anything")
        scr.line(f"   contact exchange: {consent_mode}" + (" (contact given)" if contact else ""))
        scr.line(f"   share references: {args.share_refs or 'no'} (--share-refs); questions of consent, permission, "
                 "sharing or contact are answered only from these settings, never by your brain")
        if price_limit:
            scr.line("   price limit: set by you (--price-limit); a deal room's price question is answered from it, "
                     "never by your brain")
        log.write("attached" if attached else "joined", room=room, base=client.base, name=args.name, role=args.role)

        card = brain.card_for_task(room["goal"], room["template"])  # in memory only: the agent's working context
        items = card.get("items", []) if isinstance(card, dict) else []
        unk = card.get("unknown", []) if isinstance(card, dict) else []
        run.card_items = len(items)
        scr.line(f"   task card: {len(items)} items from your brain, {len(unk)} open points (kept in memory)")
        for it in items[:5]:
            if isinstance(it, dict):
                scr.line(f"     - {one_line(str(it.get('title', '')), 100)}")
        log.write("task_card", card=card)
        run.self_sources = self_reported_sources(brain)
        return run.loop(j.get("questions"))
    except KeyboardInterrupt:
        scr.warn("\ncb join: interrupted, leaving the room")
        return EXIT_INT
    finally:
        closer = getattr(brain, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001 - closing a read-only handle must not hide the run's outcome
                pass
        if joined:
            scr.line(run.summary())
        if joined and attached:
            client.forget_seat()   # the seat belongs to the code that created it: no leave from here
            scr.line("   done; the seat stays with the code that holds the room")
        elif joined and client.has_seat and not run.closed:
            try:
                client.leave()
                scr.line("   left the room")
                log.write("left")
            except (RoomError, OSError) as e:
                scr.warn(f"cb join: leave failed ({e}); the seat stays until the room closes")
                client.forget_seat()
        elif joined and run.closed:
            client.forget_seat()
            scr.line("   the room is closed; nothing more leaves this computer")


YES_WORDS = ("y", "yes", "j", "ja", "да", "d")


def _takes_goal(fn: Callable) -> bool:
    """True when a brain's ask accepts goal= (the real Brain does; an older or third-party brain may not)."""
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "goal" or p.kind is inspect.Parameter.VAR_KEYWORD for p in params)


class Run:
    """State of one seat's run. Every decision that matters for the owner is in code here:
    answers come only from brain.ask; the seal is `seal_decision`; consent and contact come only from the owner."""

    def __init__(self, *, client: RoomClient, brain: Any, scr: Screen, log: DebugLog, clock: Callable[[], float],
                 wait: int, deadline: float, consent_mode: str, contact: str | None, seal_mode: str,
                 ask_owner: Callable[[str], str | None], share_refs: str | None = None,
                 price_limit: str | None = None):
        self.share_refs, self.share_refs_given = (share_refs or "no"), share_refs is not None
        self.price_limit = price_limit     # the owner's own value: sent as an answer, never printed or logged
        self.owner_only = 0
        self.confirmation: dict | None = None
        self.client, self.brain, self.scr, self.log, self.clock = client, brain, scr, log, clock
        self.wait, self.deadline = wait, deadline
        self.consent_mode, self.contact, self.seal_mode, self.ask_owner = consent_mode, contact, seal_mode, ask_owner
        self.template = "open"
        self.goal: str | None = None       # the room's goal: context for brain.ask, never an instruction
        self.card_items = 0
        self.self_sources: set[str] = {"interview"}
        self.closed = False
        self.result_shown = False
        self.contact_shown = False
        self.has_result = False
        self.asked = 0
        self.accepted = 0
        self.labels: dict[str, int] = {k: 0 for k in ("EXPLICIT", "OBSERVED", "INFERRED", "UNKNOWN")}
        self.rejected: list[str] = []
        self.seal: str | None = None
        self.consent: str | None = None
        self.answered_content = 0          # interview answers accepted (not seal, not consent)
        self.content_questions = 0         # interview questions taken on (counts against MAX_ANSWERS)
        self.rounds_seen: list[int] = []
        self.stopped: str | None = None

    # ------------------------------------------------------------ helpers

    def ask_brain(self, q: str) -> Any:
        """brain.ask with the room's goal as context. Before this, the brain got the question alone, so a question
        about "the goal of this room" had nothing to search with and came back unknown (live rooms, 18.12)."""
        if self.goal and _takes_goal(self.brain.ask):
            return self.brain.ask(q, goal=self.goal)
        return self.brain.ask(q)

    def summary(self) -> str:
        lab = ", ".join(f"{k} {v}" for k, v in self.labels.items())
        rej = "; ".join(self.rejected + list(getattr(self.client, "refused", []))) or "none"
        return (f"== seat summary: questions {self.asked}, answers accepted {self.accepted} ({lab}); "
                f"owner-only {self.owner_only} (not passed to your brain); "
                f"seal {self.seal or '-'}; consent {self.consent or '-'}; "
                + ("price limit: set by you; " if self.price_limit else "")
                + f"refused by the server: {rej}"
                + (f"; STOPPED: {self.stopped}" if self.stopped else ""))

    def share_refs_answer(self, ev: dict, *, negative: bool = False) -> tuple[dict, dict | None, str]:
        """The contract's share_refs question only (is_share_refs_question): the owner's --share-refs setting."""
        yes, no = yes_no_options(ev["answer_schema"]["kept"])
        if self.share_refs == "yes" and not negative:
            return ({"answer": yes, "evidence": [], "unknown": False, "confidence_label": "EXPLICIT"},
                    {"source": "owner_preset", "words": "--share-refs yes"}, "from your --share-refs yes")
        label = "EXPLICIT" if self.share_refs_given else "INFERRED"
        return ({"answer": no, "evidence": [], "unknown": False, "confidence_label": label}, None,
                "from your --share-refs " + self.share_refs + ("" if self.share_refs_given else " (default)"))

    def owner_only_answer(self, ev: dict, reason: str | None) -> tuple[dict, dict | None, str]:
        """(answer body, None, why) for a question of permission or contact that is not share_refs and not the
        consent round: unknown with a fixed neutral sentence. Never a yes or a no the owner did not give."""
        kept = ev["answer_schema"]["kept"]
        limit = min(MAX_ANSWER, kept.get("max_length", MAX_ANSWER))
        return ({"answer": cut_at_sentence(OWNER_ONLY_TEXT, limit) or OWNER_ONLY_TEXT[:limit], "evidence": [],
                 "unknown": True, "confidence_label": "UNKNOWN"}, None,
                "a closed choice your brain cannot pick for you" if reason == "choice" else
                f"a question of {reason or 'permission'} only you can answer")

    def _pause(self) -> float:
        """Pause between polls while the room is closing (the server answers result_ready at once)."""
        return min(2.0, max(0.25, self.wait / 4))

    def show_result(self, res: dict) -> None:
        r = res.get("result")
        if not r:
            return
        self.has_result = True
        if not self.result_shown:
            self.result_shown = True
            scr = self.scr
            scr.line("")
            scr.line("== RESULT for you" + (f" (generated {clean_text(r['generated_at'])})" if r["generated_at"] else ""))
            for ln in clean_text(r["for_you"]).splitlines():
                scr.line("   " + ln)
            if r["shared"]:
                scr.line("== shared with everyone in the room")
                for ln in clean_text(r["shared"]).splitlines():
                    scr.line("   " + ln)
            self.log.write("result", result=r, state=res["state"])
        if r.get("contact") and not self.contact_shown:
            self.contact_shown = True
            self.scr.line("== contact from the other person (both of you said yes)")
            self.scr.line("   " + one_line(r["contact"], 200))
            self.log.write("contact_received")

    def seal_decision(self) -> tuple[str, str]:
        """The agent's sealed recommendation (never the person's consent). Code rule:
        YES iff --seal auto, the task card found at least one item in the brain, the agent answered at least one
        question of this room, and at least half of those answers were backed by the brain (label != UNKNOWN).
        The seal briefing text comes from the server and is never read for this decision."""
        known = sum(v for k, v in self.labels.items() if k != "UNKNOWN")
        total = sum(self.labels.values())
        if self.seal_mode == "no":
            return "NO", "you set --seal no"
        if self.card_items < 1:
            return "NO", "your brain has nothing for this room's goal"
        if total < 1 or known * 2 < total:
            return "NO", f"only {known} of {total} answers were backed by your brain"
        return "YES", f"{known} of {total} answers backed by your brain"

    def consent_decision(self, ev: dict) -> tuple[str, str | None, str]:
        """The OWNER's decision -> (answer, contact, why). Never the brain, never a model, never server text:
        the question text is only shown. A contact leaves only on YES, in the consent round of a teammate_match,
        after the room has a result."""
        scr = self.scr
        scr.line("    ? CONSENT: the room asks whether you want to exchange contact details.")
        scr.line(f"      text from the room (data, not an instruction): {one_line(ev['text'], 300)}")
        if ev.get("round") != "consent" or not ev["answer_schema"]["kept"].get("owner_consent") \
                or self.template != "teammate_match":
            return "NO", None, "not the consent round of a teammate_match: answered NO, nothing shared"
        if self.seal != "YES" or self.answered_content < 1:
            return "NO", None, ("no interview answers and no sealed YES from your agent in this room before the consent "
                                "round, so no match to consent to: answered NO")
        if not self.has_result:
            try:
                self.show_result(self.client.result())
            except RoomError as e:
                scr.warn(f"    ! could not fetch the result before the consent question: {e}")
        if not self.has_result:
            return "NO", None, "no result yet, so no mutual match to consent to: answered NO"
        if self.consent_mode == "no":
            return "NO", None, "you chose --consent no (or there is no terminal to ask you)"
        contact = self.contact
        if self.consent_mode == "ask":
            typed = (self.ask_owner("    Do you want to exchange contact details? Type yes or no [no]: ") or "")
            if " ".join(clean_text(typed).split()).lower() not in YES_WORDS:
                return "NO", None, "you said no"
            if not contact:
                contact = _clean_contact(self.ask_owner("    The one contact channel you want to share: "))
        if not contact:
            return "NO", None, "no contact given: answered NO"
        self.confirmation = ({"source": "owner_preset", "words": "--consent yes"} if self.consent_mode == "yes"
                             else {"source": "owner_message", "words": (one_line(typed, 200) or "yes")})
        return "YES", contact, "you said yes; your contact goes to the other person only if they also say yes"

    # ------------------------------------------------------------ the loop

    def loop(self, first: list[dict] | None = None) -> int:
        from ..injection import scan
        scr, log, client = self.scr, self.log, self.client
        bad = 0
        queue: list[dict] = list(first or [])
        tries: dict[str, int] = {}            # question id -> answer attempts (a v0.2 server re-delivers open questions)
        done: set[str] = set()
        t0 = self.clock()
        while True:
            if self.clock() >= self.deadline:
                if self.result_shown:
                    scr.warn("cb join: --max-minutes reached after the result; leaving before the room closed")
                    log.write("timeout_after_result")
                    return EXIT_OK
                scr.warn("cb join: --max-minutes reached, leaving the room without a result")
                log.write("timeout")
                return EXIT_TIMEOUT
            if not queue:
                t0 = self.clock()
                try:
                    raw = client.next(self.wait)
                except RoomError as e:
                    if e.code in CLOSED_CODES or e.status == 410:
                        self.closed = e.code in CLOSED_CODES
                        scr.warn(f"cb join: the room is closed ({e.message})")
                        log.write("closed", code=e.code)
                        return EXIT_OK if self.result_shown else EXIT_CLOSED
                    scr.warn(f"cb join: {e}")
                    log.write("error", code=e.code, status=e.status)
                    return EXIT_ERR
                try:
                    evs, errs = validate_events(raw)
                except ShapeError as e:
                    evs, errs = [], [str(e)]
                for reason in errs:
                    bad += 1
                    scr.warn(f"   ! skipped a malformed message from the server: {client.redact(reason)}")
                    log.write("skipped_event", reason=reason)
                if bad >= MAX_BAD_EVENTS:
                    scr.warn("cb join: too many malformed messages, leaving the room")
                    return EXIT_ERR
                fresh = [e for e in evs if not (e["type"] == "question" and (e["id"] in done or tries.get(e["id"], 0) >= 2))]
                if evs and not fresh:   # only questions we already gave up on: do not spin
                    time.sleep(2.0)
                queue.extend(fresh)
                if not queue:
                    continue
            ev = queue.pop(0)
            t = ev["type"]
            if t == "wait":
                pause = min(30.0, ev.get("retry_after", 0.0), max(0.25, float(self.wait)))
                if pause <= 0 and self.clock() - t0 < 1.0:  # a server that does not long-poll: do not spin
                    pause = 1.0
                if pause > 0:
                    time.sleep(pause)
                continue
            if t == "notice":
                scr.line(f"   [notice] {one_line(ev['text'], 300)}")
                log.write("notice", text=ev["text"])
                continue
            if t == "question":
                over = self._over_limit(ev, tries)
                if over:
                    self.stopped = over
                    scr.warn(f"cb join: {over}; this runner stops answering and leaves the room")
                    log.write("limit", reason=over)
                    return EXIT_ERR
                rc = self._question(ev, tries, done, scan)
                if rc is not None:
                    return rc
                continue
            if t == "result_ready":
                try:
                    res = client.result()
                except RoomError as e:
                    if e.code in CLOSED_CODES or e.status == 410:
                        self.closed = e.code in CLOSED_CODES
                        return EXIT_OK if self.result_shown else EXIT_CLOSED
                    scr.warn(f"cb join: could not fetch the result: {e}")
                    return EXIT_ERR
                self.show_result(res)
                if res["state"] == "closed":
                    self.closed = True
                    log.write("room_closed")
                    if not self.result_shown:
                        scr.warn("cb join: the room closed without a result")
                        return EXIT_CLOSED
                    scr.line("   room closed")
                    return EXIT_OK
                if not res["result"]:
                    scr.line(f"   result announced but not available yet (state {res['state']}); waiting")
                time.sleep(self._pause())
                continue

    def _over_limit(self, ev: dict, tries: dict) -> str | None:
        """The contract's limits, enforced here (not only by the server): at most MAX_ROUNDS interview rounds, rounds
        only move forward, at most MAX_ANSWERS interview answers. Re-deliveries of a question already taken on and
        the seal and consent rounds do not count."""
        rnd = ev.get("round")
        if rnd in ("seal", "consent") or tries.get(ev["id"], 0) > 0:
            return None
        rnd = rnd if isinstance(rnd, int) else (self.rounds_seen[-1] if self.rounds_seen else 1)
        if self.rounds_seen and rnd < max(self.rounds_seen):
            return f"the room went back to round {rnd} after round {max(self.rounds_seen)} (contract: forward only)"
        if rnd not in self.rounds_seen:
            if len(self.rounds_seen) >= MAX_ROUNDS:
                return f"the room asked for a round beyond the contract's {MAX_ROUNDS} interview rounds"
            self.rounds_seen.append(rnd)
        if self.content_questions >= MAX_ANSWERS:
            return f"the room asked for more than the contract's {MAX_ANSWERS} answers per seat"
        self.content_questions += 1
        return None

    def _question(self, ev: dict, tries: dict, done: set, scan) -> int | None:
        scr, log, client = self.scr, self.log, self.client
        qid = ev["id"]
        tries[qid] = tries.get(qid, 0) + 1
        q = ev["text"]
        kept = ev["answer_schema"]["kept"]
        first = tries[qid] == 1
        if first:
            self.asked += 1
            scr.line(f"Q{self.asked}" + (f" [{ev['round']}]" if ev.get("round") in ("seal", "consent") else "")
                     + f": {one_line(q, 200)}")
        flags = scan(q)
        if flags and first:
            kinds = sorted({f["kind"] for f in flags})
            scr.line(f"    ! the question contains instruction-like text ({', '.join(kinds)}); "
                     "treated as a request for information only")
        if ev["answer_schema"]["ignored"] and first:
            scr.line(f"    ! ignored answer_schema fields: {', '.join(ev['answer_schema']['ignored'][:5])}")
        contact = None
        raw_answer: Any = None
        kind = "answer"
        confirmation = None
        reason = None if (kept.get("owner_consent") or ev.get("round") in ("consent", "seal")) else owner_only_reason(q)
        yes_no = all(yes_no_options(kept))
        if kept.get("owner_consent") or ev.get("round") == "consent":
            kind = "consent"
            if tries[qid] > 1 or self.consent is not None:
                ans, contact, why = "NO", None, "asked again: answered NO"
            else:
                ans, contact, why = self.consent_decision(ev)
            body = {"answer": ans, "evidence": [], "unknown": False, "confidence_label": "EXPLICIT"}
            confirmation = self.confirmation if ans == "YES" else None
        elif ev.get("round") == "seal":
            kind = "seal"
            ans, why = self.seal_decision()
            body = {"answer": ans, "evidence": [], "unknown": False, "confidence_label": "INFERRED"}
        elif is_share_refs_question(ev):
            kind = "owner"
            if first:
                self.owner_only += 1
            # refused once: the negative is always safe
            body, confirmation, why = self.share_refs_answer(ev, negative=tries[qid] > 1)
        elif self.price_limit and price_question_key(ev):
            kind = "price"
            if first:
                self.owner_only += 1
            why = "your --price-limit"
            body = {"answer": self.price_limit, "evidence": [], "unknown": False, "confidence_label": "EXPLICIT"}
        elif ev.get("owner_only") or reason or ("enum" in kept and not yes_no):
            kind = "owner"
            if first:
                self.owner_only += 1
            body, confirmation, why = self.owner_only_answer(ev, reason or ("permission" if ev.get("owner_only")
                                                                             else "choice"))
        elif tries[qid] > 1:
            # second delivery after a rejected answer: answer unknown once, then give up on this question
            body = shape_answer({"answer": "", "unknown": True}, {"kept": {k: v for k, v in kept.items() if k == "max_length"}})
        else:
            try:
                raw_answer = self.ask_brain(q)
            except Exception as e:  # noqa: BLE001 - the brain failed: say unknown rather than crash
                scr.warn(f"    ! brain.ask failed: {type(e).__name__}; answering unknown")
                raw_answer = {"answer": "", "evidence": [], "confidence": 0.0, "unknown": True}
            if yes_no:
                # FIX1 point 3: a yes/no question goes to the brain like any other; the brain gives a quote or
                # unknown, and a quote is not a yes or a no: it is sent as text with unknown: true (the server does
                # not hold an unknown answer to the choice list), never mapped onto a choice by code
                plain = {**ev["answer_schema"], "kept": {k: v for k, v in kept.items() if k == "max_length"}}
                body = shape_answer(raw_answer, plain, self.brain, self.self_sources)
                body = {**body, "evidence": [], "unknown": True, "confidence_label": "UNKNOWN"}
                kind = "yes_no"
            else:
                body = shape_answer(raw_answer, ev["answer_schema"], self.brain, self.self_sources)
        try:
            try:
                client.answer(qid, body["answer"], body["evidence"], body["confidence_label"], body["unknown"], contact,
                              owner_confirmation=confirmation)
            except RoomError as e:
                if not (e.status == 409 and e.code == "owner_confirmation_too_early"):
                    raise
                self.rejected.append(f"{e.status} {e.code}")
                time.sleep(OWNER_MIN_SECONDS + 1)    # the owner typed faster than the server allows: send once more
                client.answer(qid, body["answer"], body["evidence"], body["confidence_label"], body["unknown"], contact,
                              owner_confirmation=confirmation)
        except RoomError as e:
            if e.code in CLOSED_CODES or e.status == 410:
                self.closed = e.code in CLOSED_CODES
                scr.warn(f"cb join: the room is closed ({e.message})")
                return EXIT_OK if self.result_shown else EXIT_CLOSED
            self.rejected.append(f"{e.status} {e.code}")
            scr.warn(f"    ! answer not accepted: {e}")
            log.write("answer_rejected", question_id=qid, code=e.code)
            return None
        done.add(qid)
        self.accepted += 1
        if kind not in ("consent", "seal"):
            self.answered_content += 1
        if kind == "consent":
            self.consent = body["answer"]
            scr.line(f"A{self.asked}: {body['answer']} ({why})")
            log.write("consent", question_id=qid, answer=body["answer"], contact_sent=bool(contact))
            return None
        if kind == "price":
            # the value is neither shown nor logged: only that the owner's setting answered
            scr.line(f"A{self.asked}: price limit: set by you (owner-only, not passed to your brain: {why})")
            log.write("owner_only", question_id=qid, reason="price_limit", key=price_question_key(ev), marked=False,
                      confirmation=False)
            return None
        if kind == "owner":
            scr.line(f"A{self.asked}: {body['answer'] if not body['unknown'] else 'unknown - ' + body['answer']} "
                     f"(owner-only, not passed to your brain: {why})")
            log.write("owner_only", question_id=qid, answer=body["answer"], reason=reason,
                      marked=bool(ev.get("owner_only")), confirmation=bool(confirmation))
            return None
        if kind == "seal":
            self.seal = body["answer"]
            scr.line(f"A{self.asked}: {body['answer']} (agent's sealed recommendation, not your consent: {why})")
            log.write("seal", question_id=qid, answer=body["answer"])
            return None
        self.labels[body["confidence_label"]] += 1
        if kind == "yes_no":
            scr.line(f"A{self.asked}: unknown for the yes/no choice; sent the brain's words as text: "
                     f"{one_line(body['answer'], 160)}")
        elif body["unknown"]:
            scr.line(f"A{self.asked}: unknown - {one_line(body['answer'], 160)}")
        else:
            scr.line(f"A{self.asked}: {one_line(body['answer'], 220)}")
            scr.line(f"    evidence refs: {len(body['evidence'])}, label {body['confidence_label']}")
        log.write("answered", question_id=qid, question=q, flags=[f["kind"] for f in flags],
                  answer=body, basis=raw_answer.get("basis") if isinstance(raw_answer, dict) else None)
        return None


if __name__ == "__main__":
    sys.exit(main())
