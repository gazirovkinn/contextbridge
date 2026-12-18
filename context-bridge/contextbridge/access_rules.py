"""Access labelling, conservative by default (DESIGN section 3).

Order of rules for an item:
 1. explicit owner decision in access_overrides.json (matched by section + title / title_prefix / primary topic);
 2. explicit label in the source: `cb_access:` frontmatter or a `private/` folder (private wins over everything below);
 3. sensitive patterns (money, health, family, credentials, legal status, third parties) -> private;
 4. connector default: only public sources (github, x) or sources labelled `cb_access: public` -> public;
    everything else (folder, chat_export, expertise_map) -> on_request.
Nothing from personal sources becomes public without an explicit action of the owner.
"""
from __future__ import annotations

import json
from pathlib import Path

from .card import is_self_reported
from .connectors.base import Evidence
from .evidence import sensitive_categories, topic_label

SECTION_NOUN = {"skill": "Skill", "project": "Project", "working_on": "Current work", "looking_for": "Request",
                "can_give": "Offer", "note": "Notes"}
ACCESS = ("public", "on_request", "private")


def source_label(ev: Evidence) -> str | None:
    meta = ev.meta or {}
    if meta.get("private_dir"):
        return "private"
    lab = (meta.get("cb_access") or "")
    lab = str(lab).strip().lower().replace("-", "_") if lab else ""
    return lab if lab in ACCESS else None


def is_restricted(ev: Evidence) -> bool:
    """Evidence that may only ever feed private items: labelled private or containing sensitive patterns."""
    return source_label(ev) == "private" or bool(sensitive_categories(ev.title + "\n" + ev.text))


def load_overrides(path: str | Path | None) -> list[dict]:
    if not path or not Path(path).exists():
        return []
    data = json.loads(Path(path).read_text("utf-8"))
    return list(data.get("overrides", [])) if isinstance(data, dict) else list(data)


def matches(item: dict, ov: dict) -> bool:
    m = ov.get("match") or {}
    if not m:
        return False
    if "section" in m and item.get("section") != m["section"]:
        return False
    if "title" in m and item.get("title", "").strip().lower() != str(m["title"]).strip().lower():
        return False
    if "title_prefix" in m and not item.get("title", "").lower().startswith(str(m["title_prefix"]).lower()):
        return False
    if "topic" in m and (not item.get("topics") or item["topics"][0] != m["topic"]):
        return False
    return True


def auto_teaser(item: dict) -> str:
    labels = [topic_label(t) for t in item.get("topics", [])[:2]]
    about = " and ".join(labels) if labels else "a topic of the owner"
    return f"{SECTION_NOUN.get(item.get('section'), 'Item')} on {about}. Details on request."[:200]


def label(item: dict, evidence: list[Evidence], overrides: list[dict] | None = None) -> dict:
    """Return {access, teaser, reveal_on_match (or None), reason}."""
    ov = next((o for o in overrides or [] if matches(item, o)), None)
    labels = [source_label(e) for e in evidence]
    if ov and ov.get("access") in ACCESS:
        access, reason = ov["access"], "owner override" + (f": {ov['reason']}" if ov.get("reason") else "")
    elif "private" in labels:
        access, reason = "private", "source label (private folder or cb_access: private)"
    else:
        text = " ".join([item.get("title", ""), item.get("summary", "")] + list(item.get("facts", [])))
        indep = [e for e in evidence if not is_self_reported(e)]
        cats = sorted(set(sensitive_categories(text)) | {c for e in evidence for c in sensitive_categories(e.text)})
        if cats:
            access, reason = "private", "sensitive pattern: " + ", ".join(cats)
        elif indep and all(e.public or source_label(e) == "public" for e in indep):
            # self-reported evidence (memory_export) is never quoted in items that also rest on other sources, so
            # it neither makes an item public nor takes public away from one; alone it is never public
            access, reason = "public", ("public source" if all(e.public for e in indep) else "source label cb_access: public")
        elif any(lab == "on_request" for lab in labels):
            access, reason = "on_request", "source label cb_access: on_request"
        else:
            access, reason = "on_request", "conservative default for personal sources"
    teaser = None
    if access == "on_request":
        teaser = (ov or {}).get("teaser") or auto_teaser(item)
    reveal = ov.get("reveal_on_match") if ov and "reveal_on_match" in ov else None
    return {"access": access, "teaser": teaser, "reveal_on_match": reveal, "reason": reason}
