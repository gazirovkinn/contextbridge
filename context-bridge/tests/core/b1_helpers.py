"""Helpers for B1 core tests (unique module name so it cannot clash with other builders' conftest files)."""
import json
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
MINI = PROJECT / "fixtures" / "mini_cards"
SAMPLE = PROJECT / "fixtures" / "sample_run"


def load_mini(name):
    return json.loads((MINI / f"{name}.json").read_text("utf-8"))


def canaries(owner_id):
    return json.loads((MINI / f"{owner_id}.canaries.json").read_text("utf-8"))


def by_access(card, access):
    return [it for it in card["items"] if it["access"] == access]
