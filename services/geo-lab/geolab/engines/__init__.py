"""Engines behind one interface: get_engine(name, **opts) -> Engine; Engine.ask(prompt_text, **ctx) -> dict."""
from __future__ import annotations

from .base import Engine, EngineError, LiveDisabled, make_result

ENGINE_NAMES = ("mock", "mock-b", "claude-cli", "gemini", "xai", "openai", "chatgpt-search", "google-aio")


def get_engine(name: str, **opts) -> Engine:
    if name in ("mock", "mock-b") or name.startswith("mock-"):
        from .mock import MockEngine
        return MockEngine(name=name, **opts)
    if name in ("claude-cli", "claude"):
        from .claude_cli import ClaudeCliEngine
        return ClaudeCliEngine(**opts)
    if name in ("gemini", "gemini-agy", "agy"):
        from .gemini_agy import GeminiAgyEngine
        return GeminiAgyEngine(**opts)
    if name in ("xai", "grok"):
        from .xai import XaiEngine
        return XaiEngine(**opts)
    if name in ("chatgpt-search", "google-aio"):  # Fedor's consumer surfaces via Apify (fixture / dry_run only)
        from .apify_surfaces import ApifySurfaceEngine
        return ApifySurfaceEngine(name, **opts)
    if name == "openai":
        from .openai_adapter import OpenAIEngine
        return OpenAIEngine(**opts)
    raise KeyError(f"unknown engine {name!r}; known: {', '.join(ENGINE_NAMES)}")


__all__ = ["get_engine", "Engine", "EngineError", "LiveDisabled", "make_result", "ENGINE_NAMES"]
