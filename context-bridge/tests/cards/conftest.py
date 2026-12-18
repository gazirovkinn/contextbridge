import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["CB_FORBID_LIVE"] = "1"          # any real model call fails the test run

from cb_cards_support import PERSONA_IDS, PERSONAS_DIR, PROJECT  # noqa: E402,F401


@pytest.fixture
def no_network(monkeypatch):
    import urllib.request

    def boom(*a, **k):
        raise AssertionError("network access attempted in a test")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
