"""Connectors: folder, chat_export, github, x_grok, expertise_map (DESIGN section 4)."""
from .base import Connector, Evidence, get_connector, make_evidence

__all__ = ["Connector", "Evidence", "get_connector", "make_evidence"]
