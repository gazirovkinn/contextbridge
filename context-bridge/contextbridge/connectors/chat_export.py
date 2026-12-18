"""Chat export connector: Claude and ChatGPT `conversations.json`, format detected automatically.

Rules (DESIGN section 4): a person's message that asks something and got an answer = `asked`; a long
explanatory message by the person = `wrote`. Assistant messages are never the person's knowledge.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .base import Evidence, make_evidence

WROTE_MIN_WORDS = 60          # a message this long that is not mostly questions is an explanation
MIN_WORDS = 4                 # "thanks", "ok" and similar are skipped


def detect_format(data) -> str:
    convs = data.get("conversations", data) if isinstance(data, dict) else data
    if not isinstance(convs, list) or not convs:
        raise ValueError("chat export: expected a non-empty list of conversations")
    first = convs[0]
    if "chat_messages" in first:
        return "claude"
    if "mapping" in first:
        return "chatgpt"
    raise ValueError("chat export: unknown format (neither Claude chat_messages nor ChatGPT mapping)")


def _date_from_iso(s: str | None) -> str | None:
    return s[:10] if s else None


def _date_from_epoch(t) -> str | None:
    if t is None:
        return None
    return datetime.fromtimestamp(float(t), tz=timezone.utc).date().isoformat()


def _claude_turns(conv: dict) -> list[tuple[str, str, str | None]]:
    turns = []
    for m in conv.get("chat_messages", []):
        text = m.get("text") or "\n".join(c.get("text", "") for c in m.get("content", []) if c.get("type") == "text")
        role = "user" if m.get("sender") == "human" else "assistant"
        turns.append((role, text.strip(), _date_from_iso(m.get("created_at"))))
    return turns


def _chatgpt_turns(conv: dict) -> list[tuple[str, str, str | None]]:
    mapping = conv.get("mapping", {})
    chain, node = [], conv.get("current_node")
    seen = set()
    while node and node in mapping and node not in seen:       # active branch: walk parents from current_node
        seen.add(node)
        chain.append(mapping[node])
        node = mapping[node].get("parent")
    if not chain:                                              # fallback: all messages by time
        chain = sorted(mapping.values(), key=lambda n: ((n.get("message") or {}).get("create_time") or 0))
    else:
        chain.reverse()
    turns = []
    for n in chain:
        msg = n.get("message")
        if not msg:
            continue
        role = (msg.get("author") or {}).get("role")
        if role not in ("user", "assistant"):
            continue
        parts = (msg.get("content") or {}).get("parts") or []
        text = "\n".join(p for p in parts if isinstance(p, str)).strip()
        if text:
            turns.append((role, text, _date_from_epoch(msg.get("create_time"))))
    return turns


def classify(text: str, answered: bool) -> str | None:
    words = len(text.split())
    if words < MIN_WORDS:
        return None
    questions = text.count("?")
    if words >= WROTE_MIN_WORDS and questions <= 1:
        return "wrote"
    return "asked" if answered else None


class ChatExportConnector:
    name = "chat_export"

    def collect(self, source: str, **opts) -> list[Evidence]:
        data = json.loads(Path(source).read_text("utf-8"))
        fmt = detect_format(data)
        convs = data.get("conversations", data) if isinstance(data, dict) else data
        out: list[Evidence] = []
        for conv in convs:
            if fmt == "claude":
                cid, title, turns = conv.get("uuid", ""), conv.get("name") or "Untitled chat", _claude_turns(conv)
            else:
                cid = conv.get("conversation_id") or conv.get("id", "")
                title, turns = conv.get("title") or "Untitled chat", _chatgpt_turns(conv)
            for i, (role, text, date) in enumerate(turns):
                if role != "user":
                    continue
                answered = any(r == "assistant" and t for r, t, _ in turns[i + 1:i + 2])
                kind = classify(text, answered)
                if not kind:
                    continue
                meta = {"format": fmt, "conversation": cid, "conversation_title": title, "message_index": i,
                        "answered": answered}
                out.append(make_evidence("chat_export", kind, f"{fmt}:{cid}#m{i}", title, text, date, False, meta))
        return out
