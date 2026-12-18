"""Model backends: mock | mock-leaky | claude-cli | xai-api | grok-cli."""
from .base import (BACKEND_NAMES, BudgetExceeded, LiveCallForbidden, ModelBackend, ModelResult, context_block,
                   extract_context, get_backend, make_prompt, parse_json_loose)
from .audit import AuditBackend, wrap_audit
from .mock import register_mock_task, registered_tasks

__all__ = ["AuditBackend", "wrap_audit", "BACKEND_NAMES", "BudgetExceeded", "LiveCallForbidden", "ModelBackend", "ModelResult", "context_block",
           "extract_context", "get_backend", "make_prompt", "parse_json_loose", "register_mock_task",
           "registered_tasks"]
