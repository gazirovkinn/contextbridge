"""Generate the machine-formatted part of the persona corpora (deterministic).

Writes, for every persona: sources/chats/claude_export.json, sources/chats/chatgpt_export.json,
sources/github.json, sources/x_search.json, one PDF in sources/notes/, and for leila
sources/expertise_map/{graph.json,evaluations.json}. Notes (*.md) are hand-written and not touched.

Run: uv run python personas/_gen/make_sources.py
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from content import CHATS, GITHUB, PDFS, X_POSTS  # noqa: E402

PERSONAS = HERE.parent
NS = uuid.UUID("6f1c2a52-8d0e-4f43-9a51-6b1d3c2e7a10")


def _uuid(*parts: str) -> str:
    return str(uuid.uuid5(NS, "|".join(parts)))


def _epoch(iso: str, plus: float = 0.0) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() + plus


def _iso_plus(iso: str, seconds: int) -> str:
    dt = datetime.fromtimestamp(_epoch(iso, seconds), tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def _dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- chat exports

def claude_export(pid: str, convs) -> list:
    """Shape of Claude's data export conversations.json (list of conversations with chat_messages)."""
    out = []
    account = _uuid(pid, "account")
    for title, ts, turns in convs:
        cid = _uuid(pid, "claude", title)
        msgs = []
        for i, (who, text) in enumerate(turns):
            t = _iso_plus(ts, 40 * i)
            msgs.append({
                "uuid": _uuid(cid, str(i)), "text": text,
                "content": [{"type": "text", "text": text, "start_timestamp": t, "stop_timestamp": t, "citations": []}],
                "sender": "human" if who == "h" else "assistant",
                "created_at": t, "updated_at": t, "attachments": [], "files": [],
            })
        out.append({"uuid": cid, "name": title, "summary": "", "created_at": _iso_plus(ts, 0),
                    "updated_at": _iso_plus(ts, 40 * len(turns)), "account": {"uuid": account},
                    "chat_messages": msgs})
    return out


def chatgpt_export(pid: str, convs) -> list:
    """Shape of ChatGPT's data export conversations.json (mapping tree with parent/children)."""
    out = []
    for title, ts, turns in convs:
        cid = _uuid(pid, "chatgpt", title)
        root = _uuid(cid, "root")
        sysid = _uuid(cid, "system")
        mapping = {
            root: {"id": root, "message": None, "parent": None, "children": [sysid]},
            sysid: {"id": sysid, "message": {
                "id": sysid, "author": {"role": "system", "name": None, "metadata": {}}, "create_time": None,
                "update_time": None, "content": {"content_type": "text", "parts": [""]}, "status": "finished_successfully",
                "end_turn": True, "weight": 0.0, "metadata": {"is_visually_hidden_from_conversation": True},
                "recipient": "all"}, "parent": root, "children": []},
        }
        prev = sysid
        for i, (who, text) in enumerate(turns):
            mid = _uuid(cid, str(i))
            role = "user" if who == "h" else "assistant"
            mapping[mid] = {"id": mid, "message": {
                "id": mid, "author": {"role": role, "name": None, "metadata": {}},
                "create_time": _epoch(ts, 40 * i), "update_time": None,
                "content": {"content_type": "text", "parts": [text]}, "status": "finished_successfully",
                "end_turn": role == "assistant", "weight": 1.0,
                "metadata": {"model_slug": "gpt-4o"} if role == "assistant" else {}, "recipient": "all"},
                "parent": prev, "children": []}
            mapping[prev]["children"].append(mid)
            prev = mid
        out.append({"title": title, "create_time": _epoch(ts), "update_time": _epoch(ts, 40 * len(turns)),
                    "mapping": mapping, "moderation_results": [], "current_node": prev, "plugin_ids": None,
                    "conversation_id": cid, "conversation_template_id": None, "gizmo_id": None,
                    "is_archived": False, "safe_urls": [], "default_model_slug": "gpt-4o", "id": cid})
    return out


# ---------------------------------------------------------------- github

def github_fixture(pid: str, g: dict) -> dict:
    u = g["user"]
    login = u["login"]
    uid = int(hashlib.sha256(login.encode()).hexdigest()[:7], 16)
    user = {"login": login, "id": uid, "node_id": "U_" + hashlib.sha256(login.encode()).hexdigest()[:12],
            "avatar_url": f"https://avatars.githubusercontent.com/u/{uid}?v=4",
            "url": f"https://api.github.com/users/{login}", "html_url": f"https://github.com/{login}",
            "repos_url": f"https://api.github.com/users/{login}/repos", "type": u["type"], "site_admin": False,
            "name": u["name"], "company": None, "blog": u["blog"], "location": u["location"], "email": None,
            "hireable": None, "bio": u["bio"], "twitter_username": None,
            "public_repos": len(g["repos"]), "public_gists": 0, "followers": 20 + uid % 90, "following": 10 + uid % 30,
            "created_at": u["created_at"], "updated_at": "2026-12-10T09:00:00Z"}
    repos, readmes = [], {}
    for i, r in enumerate(g["repos"]):
        full = f"{login}/{r['name']}"
        repos.append({
            "id": uid * 100 + i, "node_id": "R_" + hashlib.sha256(full.encode()).hexdigest()[:12],
            "name": r["name"], "full_name": full, "private": False,
            "owner": {"login": login, "id": uid, "type": u["type"], "html_url": f"https://github.com/{login}"},
            "html_url": f"https://github.com/{full}", "description": r["description"], "fork": r["fork"],
            "url": f"https://api.github.com/repos/{full}", "created_at": r["created_at"],
            "updated_at": r["pushed_at"], "pushed_at": r["pushed_at"], "homepage": r["homepage"],
            "size": 120 + 37 * i, "stargazers_count": r["stargazers_count"], "watchers_count": r["stargazers_count"],
            "language": r["language"], "forks_count": r["stargazers_count"] // 9, "archived": False,
            "disabled": False, "open_issues_count": i % 4,
            "license": {"key": "mit", "name": "MIT License", "spdx_id": "MIT"} if not r["fork"] else None,
            "topics": r["topics"], "visibility": "public", "default_branch": "main"})
        if r["readme"]:
            readmes[r["name"]] = {"name": "README.md", "path": "README.md", "type": "file", "encoding": "base64",
                                  "content": base64.b64encode(r["readme"].encode("utf-8")).decode("ascii"),
                                  "html_url": f"https://github.com/{full}/blob/main/README.md"}
    return {"_comment": "Offline fixture shaped like GitHub REST v3 responses: GET /users/{login}, "
                        "GET /users/{login}/repos, GET /repos/{owner}/{repo}/readme. Fictional data.",
            "fetched_at": "2026-12-10T09:00:00Z", "user": user, "repos": repos, "readmes": readmes}


# ---------------------------------------------------------------- x_search

def x_fixture(pid: str, handle: str, posts) -> dict:
    items = []
    for ts, text in posts:
        sid = str(int(hashlib.sha256((handle + ts).encode()).hexdigest()[:15], 16))
        items.append({"id": sid, "url": f"https://x.com/{handle}/status/{sid}", "author_handle": handle,
                      "created_at": ts, "text": text})
    data = {"handle": handle, "posts": items}
    return {
        "_comment": "ASSUMED SHAPE, NOT VERIFIED: a recorded response of a Grok model call with the xAI x_search "
                    "tool, asked to return the handle's recent posts as JSON. Fields of the real xAI response "
                    "(citations, tool-call records) may differ. Fictional data.",
        "request": {"task": "x_search", "handle": handle, "max_posts": 20, "tools": [{"type": "x_search"}]},
        "response": {"ok": True, "engine": "xai-api", "model": "grok-recorded-fixture",
                     "text": json.dumps(data, ensure_ascii=False), "data": data,
                     "citations": [p["url"] for p in items]},
    }


# ---------------------------------------------------------------- pdf

def make_pdf(path: Path, title: str, date: str, lines: list[str]) -> None:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_creation_date(datetime.fromisoformat(date + "T12:00:00+00:00"))
    pdf.set_title(title)
    pdf.set_author("ContextBridge demo persona")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(0, 9, lines[0])
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 11)
    for ln in lines[1:]:
        pdf.multi_cell(0, 6, ln)
        pdf.ln(3)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))


# ---------------------------------------------------------------- expertise map (leila)

def leila_expertise_map() -> tuple[dict, dict]:
    def kp(id_, label, contents, learned, apps=(), insight=()):
        return {"id": id_, "type": "KnowledgePoint", "label": label,
                "data": {"applications": list(apps), "insight": list(insight), "comments": [],
                         "contents": list(contents), "learnedFrom": list(learned), "summary": None}}

    nodes = [
        {"id": "Research_Methods", "type": "Field", "label": "Research Methods", "level": 61, "level_source": "computed"},
        {"id": "Statistics", "type": "Field", "label": "Statistics", "level": 58, "level_source": "computed"},
        {"id": "Experimental design", "type": "Skill", "label": "Experimental design", "level": 72,
         "level_source": "ai_evaluated", "description": "Designing A/B tests and field experiments: randomisation unit, primary metric, sample size."},
        {"id": "JTBD interviewing", "type": "Skill", "label": "JTBD interviewing", "level": 66,
         "level_source": "ai_evaluated", "description": "Switch interviews with timeline and forces of progress."},
        {"id": "Survey design", "type": "Skill", "label": "Survey design", "level": 55,
         "level_source": "ai_evaluated", "description": "Questionnaire construction, pretesting, pilot studies."},
        {"id": "Bayesian statistics", "type": "Skill", "label": "Bayesian statistics", "level": 41,
         "level_source": "ai_evaluated", "description": None},
        {"id": "R", "type": "Skill", "label": "R", "level": 70, "level_source": "computed",
         "description": "tidyverse, mixed models, simulation."},
        {"id": "Causal inference", "type": "Skill", "label": "Causal inference", "level": 30,
         "level_source": "ai_evaluated", "description": None},
        kp("kp_power_sim", "Power by simulation", ["simulate data under the effect", "share of significant results"],
           ["Course: Experimental Design for Product Teams"], ["sample size for A/B tests"]),
        kp("kp_peeking", "Peeking and sequential tests", ["O'Brien-Fleming boundary", "alpha spending"],
           ["Course: Experimental Design for Product Teams"], ["reviewing stopped tests"],
           ["most failed tests are design problems"]),
        kp("kp_unit", "Randomisation unit", ["user vs device vs account"], [], ["fixing double counting"]),
        kp("kp_switch", "Switch timeline", ["first thought", "passive looking", "active looking", "deciding", "first use"],
           ["Workshop: JTBD Switch Interviews"], ["thesis interviews"]),
        kp("kp_forces", "Forces of progress", ["push", "pull", "anxiety", "habit"], ["Workshop: JTBD Switch Interviews"]),
        kp("kp_pretest", "Cognitive pretesting", ["think-aloud", "pilot with 30 respondents"], ["Book: Survey Methodology"]),
        kp("kp_mixed", "Mixed models for repeated runs", ["random effect per prompt", "binomial GLMM"],
           ["Course: Bayesian Data Analysis"], ["variance of language model answers"]),
        kp("kp_priors", "Weakly informative priors", [], ["Course: Bayesian Data Analysis"]),
        kp("kp_dag", "Causal diagrams", [], ["Course: Causal Inference Basics"]),
        {"id": "Course: Experimental Design for Product Teams", "type": "Source", "label": "Course: Experimental Design for Product Teams",
         "kind": "course", "contents": ["randomisation", "power analysis", "sequential testing", "metric choice"]},
        {"id": "Workshop: JTBD Switch Interviews", "type": "Source", "label": "Workshop: JTBD Switch Interviews",
         "kind": "other", "contents": ["switch timeline", "forces of progress", "interview guide"]},
        {"id": "Course: Bayesian Data Analysis", "type": "Source", "label": "Course: Bayesian Data Analysis",
         "kind": "course", "contents": ["hierarchical models", "posterior predictive checks", "priors"]},
        {"id": "Book: Survey Methodology", "type": "Source", "label": "Book: Survey Methodology", "kind": "book", "contents": []},
        {"id": "Course: Causal Inference Basics", "type": "Source", "label": "Course: Causal Inference Basics",
         "kind": "course", "contents": []},
        {"id": "f_review_tests", "type": "Function", "label": "Reviewing A/B tests for startups"},
    ]
    edges = [
        {"s": "Research_Methods", "p": "hasSkill", "o": "Experimental design"},
        {"s": "Research_Methods", "p": "hasSkill", "o": "JTBD interviewing"},
        {"s": "Research_Methods", "p": "hasSkill", "o": "Survey design"},
        {"s": "Statistics", "p": "hasSkill", "o": "Bayesian statistics"},
        {"s": "Statistics", "p": "hasSkill", "o": "R"},
        {"s": "Statistics", "p": "hasSkill", "o": "Causal inference"},
        {"s": "Experimental design", "p": "source", "o": "Course: Experimental Design for Product Teams"},
        {"s": "JTBD interviewing", "p": "source", "o": "Workshop: JTBD Switch Interviews"},
        {"s": "Survey design", "p": "source", "o": "Book: Survey Methodology"},
        {"s": "Bayesian statistics", "p": "source", "o": "Course: Bayesian Data Analysis"},
        {"s": "Causal inference", "p": "source", "o": "Course: Causal Inference Basics"},
        {"s": "Experimental design", "p": "hasKP", "o": "kp_power_sim"},
        {"s": "Experimental design", "p": "hasKP", "o": "kp_peeking"},
        {"s": "Experimental design", "p": "hasKP", "o": "kp_unit"},
        {"s": "JTBD interviewing", "p": "hasKP", "o": "kp_switch"},
        {"s": "JTBD interviewing", "p": "hasKP", "o": "kp_forces"},
        {"s": "Survey design", "p": "hasKP", "o": "kp_pretest"},
        {"s": "Bayesian statistics", "p": "hasKP", "o": "kp_mixed"},
        {"s": "Bayesian statistics", "p": "hasKP", "o": "kp_priors"},
        {"s": "Causal inference", "p": "hasKP", "o": "kp_dag"},
        {"s": "R", "p": "hasTool", "o": "tidyverse"},
        {"s": "R", "p": "hasTool", "o": "lme4"},
        {"s": "kp_power_sim", "p": "learnedFrom", "o": "Course: Experimental Design for Product Teams"},
        {"s": "kp_peeking", "p": "learnedFrom", "o": "Course: Experimental Design for Product Teams"},
        {"s": "kp_switch", "p": "learnedFrom", "o": "Workshop: JTBD Switch Interviews"},
        {"s": "kp_forces", "p": "learnedFrom", "o": "Workshop: JTBD Switch Interviews"},
        {"s": "kp_pretest", "p": "learnedFrom", "o": "Book: Survey Methodology"},
        {"s": "kp_mixed", "p": "learnedFrom", "o": "Course: Bayesian Data Analysis"},
        {"s": "kp_priors", "p": "learnedFrom", "o": "Course: Bayesian Data Analysis"},
        {"s": "kp_dag", "p": "learnedFrom", "o": "Course: Causal Inference Basics"},
        {"s": "f_review_tests", "p": "usesSkill", "o": "Experimental design"},
        {"s": "f_review_tests", "p": "usesTool", "o": "R"},
        {"s": "kp_power_sim", "p": "relatedTo", "o": "kp_mixed", "score": 0.71, "status": "embedding"},
        {"s": "kp_peeking", "p": "relatedTo", "o": "kp_power_sim", "score": 0.66, "status": "approved"},
    ]
    graph = {"generated_at": "2026-11-30 21:00", "nodes": nodes, "edges": edges}

    def ev(level, band, rationale, strengths, gaps, block):
        return {"state_hash": hashlib.sha256((rationale + band).encode()).hexdigest()[:16],
                "evaluated_at": "2026-11-30T21:05:00", "model": "demo-model", "web_used": False,
                "result": {"level_percent": level, "band": band, "rationale": rationale,
                           "covered_strengths": strengths, "gaps": gaps,
                           "level_rubric": {"beginner_25": ["knows what randomisation is"],
                                            "intermediate_50": ["sizes a simple test"],
                                            "advanced_80": ["designs sequential and clustered tests"],
                                            "professional_100": ["sets experimentation standards for an organisation"]},
                           "next_learning_block": {"title": block, "items": [block], "estimated_boost_percent": 6}}}

    evaluations = {
        "Experimental design": ev(72, "advanced", "Power by simulation and sequential testing are documented with sources and an applied review.",
                                  ["power analysis", "sequential testing"], ["multi-armed bandits"], "Bandit experiments"),
        "JTBD interviewing": ev(66, "intermediate", "Switch timeline and forces documented from a workshop and applied in thesis interviews.",
                                ["switch timeline", "forces of progress"], ["quantitative validation of jobs"], "Job surveys"),
        "Bayesian statistics": ev(41, "beginner", "Hierarchical models covered in one course; no applied project recorded.",
                                  ["mixed models"], ["prior elicitation", "model comparison"], "Applied Bayesian project"),
        "Causal inference": ev(30, "beginner", "Only a course with unknown contents is recorded, which is not usable as evidence.",
                               [], ["causal diagrams in practice"], "Causal diagrams workshop"),
    }
    return graph, evaluations


def main() -> int:
    for pid, convs in CHATS.items():
        src = PERSONAS / pid / "sources"
        _dump(src / "chats" / "claude_export.json", claude_export(pid, convs["claude"]))
        _dump(src / "chats" / "chatgpt_export.json", chatgpt_export(pid, convs["chatgpt"]))
        _dump(src / "github.json", github_fixture(pid, GITHUB[pid]))
        handle, posts = X_POSTS[pid]
        _dump(src / "x_search.json", x_fixture(pid, handle, posts))
        rel, title, date, lines = PDFS[pid]
        make_pdf(src / "notes" / Path(rel).name, title, date, lines)
    graph, evaluations = leila_expertise_map()
    _dump(PERSONAS / "leila" / "sources" / "expertise_map" / "graph.json", graph)
    _dump(PERSONAS / "leila" / "sources" / "expertise_map" / "evaluations.json", evaluations)
    print("sources generated for", ", ".join(CHATS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
