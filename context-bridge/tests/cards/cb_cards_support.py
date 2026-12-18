"""Shared constants for the tests/cards folder (unique module name, so it never clashes with another folder's conftest)."""
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
PERSONAS_DIR = PROJECT / "personas"
PERSONA_IDS = ["mira", "jonas", "leila", "tomas", "aiclub"]
