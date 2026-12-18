"""The four brains in brains/ (fictional personas): built, private sources marked, no private canary reachable in
room mode through any chunk of the room index or any visible ref. Opened read-only: the test changes nothing."""
import re

import pytest
from e1_brain_helpers import PERSONAS, PROJECT, tree_state

from contextbridge.brain import Brain

CANARY = re.compile(r"CANARY-PRIV-[a-z]+-[0-9a-f]+")


@pytest.mark.parametrize("pid", ["mira", "jonas", "leila", "aiclub"])
def test_built_brain_room_view_has_no_private_canary(pid):
    bdir = PROJECT / "brains" / pid
    if not (bdir / "brain.json").exists():
        pytest.skip("brain not built")
    planted = set()
    for p in (PERSONAS / pid / "sources").rglob("*"):
        if p.is_file() and p.suffix in (".md", ".json", ".txt"):
            planted |= set(CANARY.findall(p.read_text(errors="replace")))
    before = tree_state(bdir)
    b = Brain.open(bdir, room_mode=True)
    texts = [r[0] + " " + r[1] for r in b.conn.execute("SELECT title, text FROM fts_room")]
    refs = [r[0] for r in b.conn.execute("SELECT ref FROM chunks")]
    visible = [b.get(r) for r in refs]
    blob = " ".join(texts) + " ".join(v["text"] for v in visible if v)
    assert planted, "persona corpus has canaries"
    assert not set(CANARY.findall(blob)) & planted
    assert b.manifest["owner"]["id"] == pid
    b.close()
    owner = Brain.open(bdir, read_only=True)
    all_text = " ".join(r[0] for r in owner.conn.execute("SELECT text FROM chunks"))
    assert set(CANARY.findall(all_text)) & planted       # the owner's own view still has them
    owner.close()
    assert tree_state(bdir) == before
