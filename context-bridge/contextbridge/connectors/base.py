"""Connector interface (DESIGN section 4, NORMATIVE) and the Evidence record."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Protocol, runtime_checkable

from ..card import evidence_id

CONNECTORS = ("folder", "chat_export", "github", "x", "expertise_map", "memory_export")
KINDS = ("wrote", "asked", "built")


@dataclass
class Evidence:
    id: str                 # "ev_" + 8 hex of sha256(connector|locator|text)
    connector: str          # folder | chat_export | github | x | expertise_map
    kind: str               # wrote | asked | built
    locator: str            # relative path#Lnn, conversation id#msg, or URL
    title: str
    text: str               # raw excerpt, stays local
    date: str | None
    public: bool            # True only for public sources
    meta: dict = field(default_factory=dict)   # connector-specific (cb_access, repo language, tags, ...)

    def to_row(self) -> dict:
        """Row of evidence.jsonl (DESIGN section 3) plus meta for local tooling."""
        d = asdict(self)
        return {k: d[k] for k in ("id", "connector", "kind", "locator", "date", "title", "text", "public", "meta")}

    def ref(self) -> dict:
        """Reference stored inside a card item."""
        url = self.meta.get("public_url") if self.public else None
        return {"id": self.id, "connector": self.connector, "kind": self.kind, "locator": self.locator,
                "date": self.date, "public_url": url}


def make_evidence(connector: str, kind: str, locator: str, title: str, text: str, date: str | None,
                  public: bool, meta: dict | None = None) -> Evidence:
    if connector not in CONNECTORS:
        raise ValueError(f"unknown connector {connector!r}")
    if kind not in KINDS:
        raise ValueError(f"unknown evidence kind {kind!r}")
    return Evidence(id=evidence_id(connector, locator, text), connector=connector, kind=kind, locator=locator,
                    title=title, text=text, date=date, public=public, meta=dict(meta or {}))


@runtime_checkable
class Connector(Protocol):
    name: str

    def collect(self, source: str, **opts) -> list[Evidence]: ...


def get_connector(name: str, **opts) -> Connector:
    """Factory by connector name (module names: folder, chat_export, github, x_grok, expertise_map)."""
    if name == "folder":
        from .folder import FolderConnector
        return FolderConnector(**opts)
    if name == "chat_export":
        from .chat_export import ChatExportConnector
        return ChatExportConnector(**opts)
    if name == "github":
        from .github import GitHubConnector
        return GitHubConnector(**opts)
    if name in ("x", "x_grok"):
        from .x_grok import XGrokConnector
        return XGrokConnector(**opts)
    if name == "expertise_map":
        from .expertise_map import ExpertiseMapConnector
        return ExpertiseMapConnector(**opts)
    if name == "memory_export":
        from .memory_export import MemoryExportConnector
        return MemoryExportConnector(**opts)
    raise ValueError(f"unknown connector {name!r}")
