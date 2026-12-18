"""File store for measurements, raw answers, parsed answers and MCP jobs (DESIGN.md section 4).

data/
  measurements/<measurement_id>/{offer,jobs,prompts,plan,...}.json
  measurements/<measurement_id>/answers/<answer_id>.json
  measurements/<measurement_id>/parsed/<answer_id>.json
  jobs/<job_id>.json
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import data_root

_LOCK = threading.Lock()
_ID_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def slugify(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:maxlen].strip("-")) or "offer"


def normalise_domain(value: str) -> str:
    """'https://www.Example.org/x' -> 'example.org'; 'example.org' -> 'example.org'."""
    v = (value or "").strip().lower()
    if not v:
        return ""
    if "://" not in v:
        v = "http://" + v
    host = urlparse(v).hostname or ""
    return host[4:] if host.startswith("www.") else host


def _safe_id(name: str) -> str:
    if not name or _ID_SAFE.search(name) or name in (".", ".."):
        raise ValueError(f"unsafe id {name!r}")
    return name


def atomic_write_json(path: Path, obj) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def read_json_file(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default


# ------------------------------------------------------------------------------ outcome statuses (DESIGN 12.4)

STATUSES = ("answered", "no_ai_block", "collection_error", "links_not_extracted", "not_finished")
OK_STATUSES = ("answered", "links_not_extracted")
FINAL_STATUSES = ("answered", "no_ai_block", "links_not_extracted")  # not asked again on resume
COLLECTOR = {"claude-cli": "claude-cli", "claude": "claude-cli", "gemini": "agy", "gemini-agy": "agy", "agy": "agy",
             "xai": "xai-api", "grok": "xai-api", "openai": "openai-api"}
SURFACE = {"claude-cli": "cli", "claude": "cli", "gemini": "cli", "xai": "api", "grok": "api", "openai": "api"}


def derive_status(a: dict) -> dict:
    """The 12.4 reading of an answer record, in memory (raw files are never rewritten): status (old answers:
    ok -> answered, not ok -> collection_error), set (old answers: base), surface, collector; ok follows status."""
    eng = str(a.get("engine") or "")
    st = a.get("status")
    if st not in STATUSES:
        st = "answered" if a.get("ok") else "collection_error"
    out = dict(a)
    out["status"] = st
    out["ok"] = st in OK_STATUSES
    out.setdefault("set", "base")
    out["set"] = out.get("set") or "base"
    out["surface"] = a.get("surface") or ("mock" if eng.startswith("mock") else SURFACE.get(eng, "cli"))
    out["collector"] = a.get("collector") or ("fixture" if eng.startswith("mock") else COLLECTOR.get(eng, eng or "unknown"))
    out.setdefault("attempt_id", a.get("answer_id"))
    return out


# ------------------------------------------------------------------------------ operator-only details (S-B2)
# engine_meta keys that describe the operator's machine or session (isolation evidence, command lines, plugin
# and MCP lists, stderr tails, local paths). They go to <measurement>/operator_log.jsonl, never into the answer
# record that reports, pages and MCP answers read.
OPERATOR_META_KEYS = ("isolation", "isolation_note", "cmd", "stderr_tail", "plugins", "mcp_servers", "tools",
                      "slash_commands", "skills", "agents", "cwd", "settings", "settings_path", "source_file",
                      "signal", "ulog", "log_path")
OPERATOR_LOG = "operator_log.jsonl"
_LOCAL_PATH_RE = re.compile(r"(/Users/|/home/|/private/|/var/folders/|[A-Za-z]:\\\\)")
# raw engine error phrases (quota, session limits, tool refusals). A value carrying one is operator detail: the
# public record keeps only its category (SEC, S-B2 leftovers 13.12).
ENGINE_ERROR_RE = re.compile(r"hit your|usage limit|out of usage|resets \d|5-hour limit|PERMISSION_DENIED|AGY_SIGNAL|"
                             r"agy-doctor|--yolo|Traceback \(most recent", re.I)

# error category of a failed attempt: the key is English (so keyword readers classify it), the rest is the
# reader's sentence. The raw engine text stays in operator_log.jsonl.
ERROR_KINDS = ("quota", "tool_refused", "timeout", "other")
ERROR_READER = {"quota": "quota: движок упёрся в лимит использования (подписка или квота)",
                "tool_refused": "tool_refused: движок отказал в инструменте (permission denied)",
                "timeout": "timeout: движок не ответил вовремя",
                "other": "other: ответ не получен (ошибка сбора)"}


def error_kind(raw) -> str:
    s = str(raw or "").lower()
    if not s:
        return "other"
    if any(k in s for k in ("limit", "quota", "credits", "429", "hit your")):
        return "quota"
    if any(k in s for k in ("permission", "denied", "refused", "not allowed", "--yolo", "agy-doctor")):
        return "tool_refused"
    if any(k in s for k in ("timeout", "timed out", "rc=none", "rc=-15", "rc=15 ")):
        return "timeout"
    return "other"


def _reader_kind(err):
    return next((k for k, v in ERROR_READER.items() if v == err), None)


def split_operator(answer: dict) -> tuple:
    """(public answer, operator record or None). Public: engine_meta without operator keys and without values
    holding local paths; error replaced by error_kind + reader sentence. Operator: the removed keys and the raw
    error, one line per attempt for operator_log.jsonl."""
    pub = dict(answer)
    op = {}
    meta = answer.get("engine_meta")
    if isinstance(meta, dict):
        clean = {}
        for k, v in meta.items():
            if k in OPERATOR_META_KEYS or (isinstance(v, str) and _LOCAL_PATH_RE.search(v)):
                op[k] = v
            elif isinstance(v, str) and ENGINE_ERROR_RE.search(v):
                op[k] = v
                clean[k] = error_kind(v)      # e.g. no_retry: "tool_refused" (still truthy for the runner)
            else:
                clean[k] = v
        pub["engine_meta"] = clean
    err = answer.get("error")
    if err and _reader_kind(err) is None:
        kind = error_kind(err)
        op["error_raw"] = err
        pub["error"] = ERROR_READER[kind]
        pub["error_kind"] = kind
    elif err:
        pub["error_kind"] = pub.get("error_kind") or _reader_kind(err)
    if "error_raw" in pub:
        op["error_raw"] = pub.pop("error_raw")
    if not answer.get("ok", True) and answer.get("raw_text"):
        # a failed attempt's text is the engine's own message (quota, refusal), not an answer: operator only
        op["raw_text_failed"] = answer.get("raw_text")
        pub["raw_text"] = ""
    if not op:
        return pub, None
    op = {"attempt_id": answer.get("attempt_id") or answer.get("answer_id"), "answer_id": answer.get("answer_id"),
          "engine": answer.get("engine"), "ts": answer.get("ts"), "status": answer.get("status"), **op}
    return pub, op


def public_view(answer):
    """The answer as reports, pages and MCP answers may read it (old files included; nothing is rewritten)."""
    return split_operator(answer)[0] if isinstance(answer, dict) else answer


class Store:
    def __init__(self, root=None):
        self.root = Path(root) if root else data_root()
        self.mroot = self.root / "measurements"
        self.jroot = self.root / "jobs"

    # ---------------------------------------------------------------- measurements
    def new_measurement(self, offer_slug: str) -> str:
        slug = slugify(offer_slug)
        with _LOCK:
            self.mroot.mkdir(parents=True, exist_ok=True)
            while True:
                mid = f"m-{slug}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
                try:
                    (self.mroot / mid).mkdir()
                    break
                except FileExistsError:
                    time.sleep(1.05)  # ids carry seconds: wait for the next second
        (self.mroot / mid / "answers").mkdir(exist_ok=True)
        (self.mroot / mid / "parsed").mkdir(exist_ok=True)
        return mid

    def mdir(self, mid: str) -> Path:
        return self.mroot / _safe_id(mid)

    def exists(self, mid: str) -> bool:
        return self.mdir(mid).is_dir()

    def _name(self, name: str) -> str:
        return name if name.endswith((".json", ".html")) else name + ".json"

    def path(self, mid: str, name: str) -> Path:
        return self.mdir(mid) / self._name(name)

    def write_json(self, mid: str, name: str, obj) -> Path:
        return atomic_write_json(self.path(mid, name), obj)

    def read_json(self, mid: str, name: str, default=None):
        return read_json_file(self.path(mid, name), default)

    def write_text(self, mid: str, name: str, text: str) -> Path:
        p = self.mdir(mid) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    # ---------------------------------------------------------------- answers
    def answer_path(self, mid: str, answer_id: str) -> Path:
        return self.mdir(mid) / "answers" / f"{_safe_id(answer_id)}.json"

    def save_answer(self, mid: str, answer: dict) -> Path:
        """Write the public answer; operator details (isolation, command, plugin lists, raw error) go to
        operator_log.jsonl in the measurement folder, one line per attempt (S-B2)."""
        aid = answer.get("answer_id")
        if not aid:
            raise ValueError("answer without answer_id")
        pub, op = split_operator(answer)
        if op:
            self.append_operator_log(mid, op)
        return atomic_write_json(self.answer_path(mid, aid), pub)

    def append_operator_log(self, mid: str, rec: dict) -> Path:
        p = self.mdir(mid) / OPERATOR_LOG
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = {"logged_at": datetime.now().astimezone().isoformat(timespec="seconds"), **rec}
        with _LOCK:
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return p

    def read_operator_log(self, mid: str) -> list:
        """Operator only (CLI `geolab operator-log`); no report, page or MCP answer calls this."""
        out = []
        try:
            with open(self.mdir(mid) / OPERATOR_LOG, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except FileNotFoundError:
            pass
        return out

    def read_answer(self, mid: str, answer_id: str, raw: bool = False):
        a = read_json_file(self.answer_path(mid, answer_id))
        return a if raw else public_view(a)

    def has_answer(self, mid: str, answer_id: str, ok_only: bool = True) -> bool:
        a = self.read_answer(mid, answer_id)
        return bool(a) and (a.get("ok", False) or not ok_only)

    def iter_answers(self, mid: str, raw: bool = False):
        """Answers as readers may see them (public_view: no operator details, error as category + reader
        sentence); raw=True only for operator tools."""
        d = self.mdir(mid) / "answers"
        if not d.is_dir():
            return
        for p in sorted(d.glob("*.json")):
            obj = read_json_file(p)
            if isinstance(obj, dict):
                yield obj if raw else public_view(obj)

    def iter_answers_status(self, mid: str):
        """iter_answers with the 12.4 derivation applied (status, set, surface, collector, ok)."""
        for a in self.iter_answers(mid):
            yield derive_status(a)

    def save_parsed(self, mid: str, parsed: dict) -> Path:
        aid = parsed.get("answer_id")
        if not aid:
            raise ValueError("parsed without answer_id")
        return atomic_write_json(self.mdir(mid) / "parsed" / f"{_safe_id(aid)}.json", parsed)

    def iter_parsed(self, mid: str):
        d = self.mdir(mid) / "parsed"
        if not d.is_dir():
            return
        for p in sorted(d.glob("*.json")):
            obj = read_json_file(p)
            if isinstance(obj, dict):
                yield obj

    # ---------------------------------------------------------------- listing
    def list_measurements(self) -> list:
        if not self.mroot.is_dir():
            return []
        return sorted(p.name for p in self.mroot.iterdir() if p.is_dir() and p.name.startswith("m-"))

    @staticmethod
    def _stamp(mid: str) -> str:
        m = re.search(r"(\d{8}-\d{6})$", mid)
        return m.group(1) if m else ""

    def is_rerun(self, mid: str) -> bool:
        """Hold-out re-runs (plan.json role "holdout_rerun") stay out of headlines and demo."""
        return ((self.read_json(mid, "plan") or {}).get("role") or "primary") != "primary"

    def latest_for_domain(self, domain: str, require: str | None = None, include_reruns: bool = False):
        """Newest primary measurement whose offer.json domain (or url) matches; optionally require a file."""
        want = normalise_domain(domain)
        if not want:
            return None
        hits = []
        for mid in self.list_measurements():
            offer = self.read_json(mid, "offer") or {}
            dom = normalise_domain(offer.get("domain") or offer.get("final_url") or offer.get("url") or "")
            if dom and dom == want:
                if require and not self.path(mid, require).exists():
                    continue
                if not include_reruns and self.is_rerun(mid):
                    continue
                hits.append(mid)
        if not hits:
            return None
        return max(hits, key=lambda m: (self._stamp(m), m))

    # ---------------------------------------------------------------- MCP jobs
    def job_path(self, job_id: str) -> Path:
        return self.jroot / f"{_safe_id(job_id)}.json"

    def save_job(self, job: dict) -> Path:
        job = dict(job)
        job["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        return atomic_write_json(self.job_path(job["job_id"]), job)

    def read_job(self, job_id: str):
        try:
            return read_json_file(self.job_path(job_id))
        except ValueError:
            return None
