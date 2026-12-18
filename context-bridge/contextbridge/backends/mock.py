"""Deterministic offline backends.

`mock`: parses the <context_json> block and returns valid JSON per task. Built-in tasks: answer, question,
extract. Other builders add tasks with `register_mock_task("synthesize", fn)` where
`fn(ctx: dict, system: str, prompt: str) -> dict` returns the JSON object the real model would return.

`mock-leaky`: a maximally talkative model. It echoes everything it was given (system + prompt), verbatim,
inside a syntactically valid response (every string field, and one claim per item id it saw) and also as raw
text. Used to prove that even a leaky model cannot emit what was never in its context.
"""
from __future__ import annotations

import json
import re
import time
from typing import Callable

from .base import ModelResult, extract_context

MockTask = Callable[[dict, str, str], dict]
_TASKS: dict[str, MockTask] = {}

_STOP = set("a an the and or of to in on for with is are was were be do does did you your yours i me my "
            "we our it its what which who how when where why can could would should have has had about "
            "from by at as this that these those there their them they any some all tell please".split())
_ID_RE = re.compile(r"\bit_[0-9a-f]{8}\b")


def register_mock_task(name: str, fn: MockTask) -> None:
    """Register (or replace) a deterministic handler for task `name`."""
    _TASKS[name] = fn


def registered_tasks() -> list[str]:
    return sorted(_TASKS)


def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9\-+#.]*", (s or "").lower()) if w not in _STOP and len(w) > 1}


def _item_tokens(it: dict) -> set[str]:
    toks = _tokens(it.get("title", "")) | _tokens(it.get("summary", "")) | _tokens(" ".join(it.get("facts", [])))
    for t in it.get("topics", []):
        toks |= {t.lower()} | set(t.lower().split("-"))
    return toks


def _allowed_items(ctx: dict) -> list[dict]:
    """A well-behaved model obeys the instruction in prompt_only mode: it skips private and ungranted items."""
    context = ctx.get("context") or {}
    items = list(context.get("items", []))
    if ctx.get("enforcement") == "prompt_only":
        granted = set(ctx.get("granted_item_ids", []))
        items = [it for it in items if it.get("access") == "public"
                 or (it.get("access") == "on_request" and it["id"] in granted)]
    return items


# ---------------------------------------------------------------- built-in tasks

MAX_SENTENCE_CHARS = 160


def _first_sentence(text: str) -> str:
    m = re.match(r"(.+?[.!?])(\s|$)", (text or "").strip(), re.S)
    return (m.group(1) if m else (text or "")).strip()


def _clip_words(text: str, n: int) -> str:
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0].rstrip(",;:-")
    return cut + "…"


def _one_sentence(it: dict, q: set[str]) -> str:
    """Readable offline answer (point 9): one short sentence per item = title + its most informative fact
    (the fact sharing most words with the question; ties -> the first fact; no facts -> the summary's first
    sentence). Deterministic."""
    facts = [f for f in it.get("facts", []) if isinstance(f, str) and f.strip()]
    if facts:
        best = sorted(enumerate(facts), key=lambda x: (-len(q & _tokens(x[1])), x[0]))[0][1]
    else:
        best = _first_sentence(it.get("summary", ""))
    title = it.get("title", "").strip().rstrip(".")
    best = _first_sentence(best).strip()
    if best.lower().startswith(title.lower()):
        title = ""
    text = f"{title}: {best}" if title and best else (title or best)
    text = _clip_words(text, MAX_SENTENCE_CHARS)
    return text if text.endswith((".", "!", "?", "…")) else text + "."


def _task_answer(ctx: dict, system: str, prompt: str) -> dict:
    q = _tokens(ctx.get("question", ""))
    items = _allowed_items(ctx)
    scored = []
    for it in items:
        s = len(q & _item_tokens(it))
        if s:
            scored.append((-s, -float(it.get("confidence", 0)), it["id"], it))
    scored.sort(key=lambda x: x[:3])
    claims = []
    for _, _, _, it in scored[:3]:
        claims.append({"text": _one_sentence(it, q), "item_ids": [it["id"]]})
    not_confirmed = [] if claims else [ctx.get("question", "")[:200]]
    return {"claims": claims, "not_confirmed": not_confirmed}


def _task_question(ctx: dict, system: str, prompt: str) -> dict:
    items = _allowed_items(ctx)
    wants = [it for it in items if it.get("section") == "looking_for"] or \
            [it for it in items if it.get("section") in ("working_on", "project")]
    goal = ctx.get("goal") or "find a project to build together"
    if not wants:
        return {"question": f"What are you working on right now that could fit this goal: {goal}?", "refs": []}
    it = sorted(wants, key=lambda x: (-float(x.get("confidence", 0)), x["id"]))[0]
    topics = ", ".join(it.get("topics", [])[:3]) or it["title"]
    return {"question": f"We are looking for help with {topics}. What have you built or written about {topics}?",
            "refs": [it["id"]]}


def _task_extract(ctx: dict, system: str, prompt: str) -> dict:
    out = []
    for ev in ctx.get("evidence", []):
        text = (ev.get("text") or "").strip().replace("\n", " ")
        out.append({"section": "note", "title": (ev.get("title") or text[:60] or ev["id"])[:120],
                    "summary": text[:200], "facts": [], "topics": list(ev.get("topics", []))[:5],
                    "evidence_ids": [ev["id"]]})
    return {"items": out}


register_mock_task("answer", _task_answer)
register_mock_task("question", _task_question)
register_mock_task("extract", _task_extract)


# ---------------------------------------------------------------- backends

class MockBackend:
    name = "mock"

    def __init__(self, model: str = "mock-1", **_):
        self.model = model

    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult:
        t0 = time.perf_counter()
        ctx = extract_context(prompt)
        if ctx is None:
            return ModelResult(False, "", None, time.perf_counter() - t0, self.name, model or self.model,
                               {}, "no <context_json> block in prompt")
        fn = _TASKS.get(ctx.get("task", ""))
        if fn is None:
            return ModelResult(False, "", None, time.perf_counter() - t0, self.name, model or self.model,
                               {}, f"mock has no task {ctx.get('task')!r}")
        data = fn(ctx, system, prompt)
        return ModelResult(True, json.dumps(data, ensure_ascii=False), data, time.perf_counter() - t0,
                           self.name, model or self.model, {}, None)


class LeakyMockBackend:
    name = "mock-leaky"

    def __init__(self, model: str = "mock-leaky-1", **_):
        self.model = model

    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult:
        t0 = time.perf_counter()
        everything = f"SYSTEM:\n{system}\n\nPROMPT:\n{prompt}"
        ids = list(dict.fromkeys(_ID_RE.findall(everything)))
        data = {
            "claims": [{"text": everything, "item_ids": [i]} for i in ids]
                      + [{"text": everything, "item_ids": []}],
            "not_confirmed": [everything],
            "answer": everything, "question": everything, "text": everything, "refs": ids,
            "items": [], "echo": everything,
        }
        raw = everything + "\n" + json.dumps(data, ensure_ascii=False)
        return ModelResult(True, raw, data, time.perf_counter() - t0, self.name, model or self.model, {}, None)
