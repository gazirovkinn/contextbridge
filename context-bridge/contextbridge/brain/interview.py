"""The interview: a fixed list of questions for a person and for a company. Answers are their own source
`interview` (kind `wrote`, self-reported). The answer to "what must never be shared" is marked private at once."""
from __future__ import annotations

import json
from pathlib import Path

from .store import Doc
from .text import chunk_plain

SOURCE = "interview"
NEVER_SHARE_ID = "never_share"

PERSON = [
    ("working_on", "What are you working on right now (projects, study, job)?"),
    ("looking_for", "What are you looking for at the moment (people, skills, a team, a project, a job)?"),
    ("can_give", "What can you give others (skills, time, contacts, tools)?"),
    ("best_at", "What are you best at? Give one concrete example of something you did."),
    ("built", "What have you built or shipped that you are proud of? Where can one see it?"),
    ("learning", "What are you learning now, and what do you want to get better at?"),
    ("time", "How much time can you give to a new project in the next months?"),
    ("work_style", "How do you like to work with others (roles, pace, remote or in person)?"),
    ("languages", "Which languages do you work in?"),
    (NEVER_SHARE_ID, "What must never be shared with anyone, whatever they ask?"),
]

COMPANY = [
    ("mission", "What does the organisation do and for whom?"),
    ("working_on", "What is the organisation working on this quarter?"),
    ("looking_for", "What is it looking for (partners, members, services, sponsors, skills)?"),
    ("can_give", "What can it give others (events, audience, rooms, money, know-how)?"),
    ("best_at", "What is it best at? Give one concrete example of a result."),
    ("people", "Which roles or teams exist, and who decides on new partnerships?"),
    ("problems", "Which problem would it most like solved in the next months?"),
    ("constraints", "What are its constraints (budget, time, rules, approvals)?"),
    ("channels", "Where does it publish and how do people find it?"),
    (NEVER_SHARE_ID, "What must never be shared with anyone, whatever they ask?"),
]


def questions_for(kind: str) -> list[tuple[str, str]]:
    return COMPANY if kind == "company" else PERSON


def answered_ids(brain) -> set[str]:
    return {r[0] for r in brain.conn.execute("SELECT DISTINCT doc FROM chunks WHERE source=?", (SOURCE,))}


def next_question(brain) -> dict | None:
    done = answered_ids(brain)
    qs = questions_for(brain.owner.get("kind", "person"))
    for i, (qid, text) in enumerate(qs):
        if qid not in done:
            return {"id": qid, "question": text, "number": i + 1, "of": len(qs)}
    return None


def _existing_docs(brain) -> dict[str, tuple[str, str]]:
    out: dict[str, list] = {}
    for r in brain.conn.execute("SELECT doc, title, text, seq FROM chunks WHERE source=? ORDER BY doc, seq",
                                (SOURCE,)):
        out.setdefault(r["doc"], [r["title"], []])[1].append(r["text"])
    return {k: (v[0], "\n\n".join(v[1])) for k, v in out.items()}


def save_answers(brain, answers: dict[str, str]) -> dict:
    """Merge answers {question_id: text} into the interview source (empty text removes an answer)."""
    qs = dict(questions_for(brain.owner.get("kind", "person")))
    unknown_ids = [k for k in answers if k not in qs]
    if unknown_ids:
        raise ValueError(f"unknown question ids: {unknown_ids}")
    current = {qid: text for qid, (_, text) in _existing_docs(brain).items()}
    for qid, text in answers.items():
        text = (text or "").strip()
        if len(text) > 8000:
            raise ValueError(f"answer to {qid} longer than 8000 characters")
        if text:
            current[qid] = text
        else:
            current.pop(qid, None)
    docs = []
    for qid in sorted(current):
        chunks = [(f"interview/{qid}#L{ln}", qs[qid], t) for ln, t in chunk_plain(current[qid])]
        docs.append(Doc(doc=qid, title=qs[qid], kind="wrote", date=None, chunks=chunks,
                        private_reason="interview answer to 'must never be shared'" if qid == NEVER_SHARE_ID else None,
                        meta={"self_reported": True, "question_id": qid}))
    return brain.ingest(SOURCE, "interview", "interview answers (self-reported)", docs, self_reported=True)


def load_answers_file(path: str | Path) -> dict[str, str]:
    """JSON {id: answer} or [{id, answer}], or markdown/text with `## <id>` headings."""
    raw = Path(path).read_text("utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items()}
    if isinstance(data, list):
        return {str(d["id"]): str(d.get("answer", "")) for d in data if isinstance(d, dict) and "id" in d}
    out, cur = {}, None
    for ln in raw.splitlines():
        if ln.startswith("## "):
            cur = ln[3:].strip()
            out[cur] = ""
        elif cur:
            out[cur] += ln + "\n"
    return {k: v.strip() for k, v in out.items()}
