"""FIX1 (round-3 security evaluation, findings F1, F2 and the cheap part of F4). Fictional data only, every brain
under tmp_path, no model call.

Point 1: privacy holds at every moment of a build: a chunk is classified inside the transaction that writes it, so a
         room reader during a build and a build that aborts never expose what the finished build keeps private.
Point 2: the step-by-step route (`init` + `ingest`, `interview`, MCP `brain_ingest`) sets a mode (default careful)
         and runs the special-category pass exactly like `cb brain build`.
Point 6: a special-category hit covers every chunk of its note; private folder names, Obsidian private tags,
         credential file names and login-like strings are private."""
import json

import anyio

from contextbridge.brain import Brain
from contextbridge.brain import privacy as pv
from contextbridge.brain import sources as src
from contextbridge.brain.cli import main as brain
from contextbridge.brain.server import build_server
from contextbridge.brain.store import Store

DIAG = "I was diagnosed with epilepsy at the Sonnwend clinic."


def _vault(tmp_path, name="vault"):
    d = tmp_path / name
    d.mkdir(parents=True)
    (d / "arm.md").write_text("# Arm\n\nI built a gripper test rig for the robot arm.\n", "utf-8")
    (d / "clinic.md").write_text(f"# Clinic\n\n{DIAG}\n", "utf-8")
    return d


def _room_sees(bdir, needle: str) -> bool:
    b = Brain.open(bdir, room_mode=True)
    try:
        hits = b.search(needle, 20)
        return any(needle in ((b.get(h["ref"]) or {}).get("text") or "") for h in hits)
    finally:
        b.close()


def _askable(bdir) -> int:
    b = Brain.open(bdir, room_mode=True)
    try:
        return b.manifest["counts"]["chunks"]
    finally:
        b.close()


# ------------------------------------------------------------------ point 1

def test_reader_during_build_never_sees_an_unclassified_chunk(tmp_path, monkeypatch):
    """Spy on the moment right after every committed write of the build (the manifest update that follows each
    ingest): a room reader opened there must see neither the diagnosis nor, in mode careful, any note at all."""
    bdir = tmp_path / "brain"
    seen = []
    orig = Store._write_manifest

    def spy(self, touched):
        orig(self, touched)
        if (self.path / "brain.sqlite").exists():
            seen.append((_room_sees(self.path, "Sonnwend"), _room_sees(self.path, "gripper")))

    monkeypatch.setattr(Store, "_write_manifest", spy)
    assert brain(["build", "--owner", "vera", "--name", "Vera", "--path", str(bdir), "--mode", "careful",
                  "--notes", str(_vault(tmp_path)), "--drive", str(_vault(tmp_path, "drive"))]) == 0
    assert seen, "the spy never ran"
    assert not any(diag for diag, _ in seen), seen          # before FIX1: True right after the first ingest
    assert not any(note for _, note in seen), seen          # careful: notes wait for review at every moment


def test_aborted_build_with_a_typo_leaves_nothing_askable(tmp_path, capsys):
    """The evaluator's p1b (a2): a mode-all brain, a new note with a diagnosis, a refresh with a mistyped path."""
    bdir, v = tmp_path / "brain", tmp_path / "vault"
    v.mkdir()
    (v / "arm.md").write_text("# Arm\n\nI built a gripper test rig.\n", "utf-8")
    assert brain(["build", "--owner", "vera", "--name", "Vera", "--path", str(bdir), "--mode", "all",
                  "--notes", str(v)]) == 0
    (v / "clinic.md").write_text(f"# Clinic\n\n{DIAG} My salary is 4150.\n", "utf-8")
    assert brain(["build", "--owner", "vera", "--path", str(bdir), "--notes", str(v),
                  "--drive", str(tmp_path / "Drvie")]) == 2
    assert "not found" in capsys.readouterr().err
    assert not _room_sees(bdir, "Sonnwend")


def test_build_that_crashes_half_way_keeps_its_mode_and_marks(tmp_path, monkeypatch):
    """The evaluator's p1b (a), made independent of the path check: the second source fails INSIDE the build, after
    the first was ingested. Mode careful must already hold, the diagnosis must be private."""
    bdir = tmp_path / "brain"
    real = src.read_folder
    calls = []

    def flaky(root, *, drive=False):
        calls.append(root)
        if drive:
            raise FileNotFoundError("folder vanished half-way")
        return real(root, drive=drive)

    monkeypatch.setattr(src, "read_folder", flaky)
    assert brain(["build", "--owner", "vera", "--name", "Vera", "--path", str(bdir), "--mode", "careful",
                  "--notes", str(_vault(tmp_path)), "--drive", str(_vault(tmp_path, "drive"))]) == 2
    assert len(calls) == 2
    man = json.loads((bdir / "brain.json").read_text())
    assert man["privacy_mode"] == "careful"
    assert not _room_sees(bdir, "Sonnwend") and not _room_sees(bdir, "gripper")
    assert _askable(bdir) == 0


def test_mode_switch_to_careful_applies_before_the_first_new_chunk(tmp_path, monkeypatch):
    bdir = tmp_path / "brain"
    v = _vault(tmp_path)
    assert brain(["build", "--owner", "vera", "--path", str(bdir), "--mode", "all", "--notes", str(v)]) == 0
    assert _room_sees(bdir, "gripper")
    monkeypatch.setattr(src, "read_folder", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("gone")))
    assert brain(["build", "--owner", "vera", "--path", str(bdir), "--mode", "careful", "--notes", str(v)]) == 2
    assert not _room_sees(bdir, "gripper")        # careful holds although the build never got to its end


# ------------------------------------------------------------------ point 2

def test_init_ingest_without_mode_is_careful_and_runs_the_special_category_pass(tmp_path, capsys):
    bdir = str(tmp_path / "brain")
    assert brain(["init", "--path", bdir, "--owner", "vera", "--kind", "person", "--name", "Vera"]) == 0
    assert "privacy mode: careful" in capsys.readouterr().out
    assert brain(["ingest", "--path", bdir, "--notes", str(_vault(tmp_path))]) == 0
    man = json.loads((tmp_path / "brain" / "brain.json").read_text())
    assert man["privacy_mode"] == "careful"
    assert _askable(bdir) == 0
    b = Brain.open(bdir)
    reasons = {m["reason"] for m in b.marks()}
    b.close()
    assert any(r.startswith(pv.SPECIAL) for r in reasons) and pv.PENDING in reasons
    # releasing the pending review does not open the special category
    assert brain(["review", "--path", bdir, "--release-all-pending"]) == 0
    assert _room_sees(bdir, "gripper") and not _room_sees(bdir, "Sonnwend")


def test_init_mode_all_ingest_still_hides_special_categories(tmp_path):
    bdir = str(tmp_path / "brain")
    assert brain(["init", "--path", bdir, "--owner", "vera", "--name", "Vera", "--mode", "all"]) == 0
    assert brain(["ingest", "--path", bdir, "--notes", str(_vault(tmp_path))]) == 0
    assert _room_sees(bdir, "gripper") and not _room_sees(bdir, "Sonnwend")


def test_ingest_into_an_old_brain_without_mode_sets_careful(tmp_path):
    """A brain made by an older `cb brain init` (no privacy_mode in brain.json)."""
    bdir = tmp_path / "brain"
    Brain.create(bdir, "vera", "person", "Vera")
    assert "privacy_mode" not in json.loads((bdir / "brain.json").read_text())
    assert brain(["ingest", "--path", str(bdir), "--notes", str(_vault(tmp_path))]) == 0
    assert json.loads((bdir / "brain.json").read_text())["privacy_mode"] == "careful"
    assert _askable(bdir) == 0


def test_mcp_brain_ingest_sets_a_mode_and_runs_the_pass(tmp_path):
    bdir = tmp_path / "brain"
    Brain.create(bdir, "vera", "person", "Vera")
    b = Brain.open(bdir)
    server = build_server(b)
    anyio.run(server.call_tool, "brain_ingest", {"kind": "notes", "path": str(_vault(tmp_path))})
    b.close()
    assert json.loads((bdir / "brain.json").read_text())["privacy_mode"] == "careful"
    assert not _room_sees(bdir, "Sonnwend") and not _room_sees(bdir, "gripper")


def test_build_without_mode_on_a_new_brain_is_careful(tmp_path):
    bdir = tmp_path / "brain"
    assert brain(["build", "--owner", "vera", "--path", str(bdir), "--notes", str(_vault(tmp_path))]) == 0
    assert json.loads((bdir / "brain.json").read_text())["privacy_mode"] == "careful"


# ------------------------------------------------------------------ point 6

LONG = "The spring is usually the hard part of the year and I plan my club evenings around it. " * 16


def _cheap_vault(tmp_path):
    d = tmp_path / "vault"
    for sub in ("Health", "Private Notes", "privat", "Journal", "Work"):
        (d / sub).mkdir(parents=True)
    (d / "Health" / "Checkups.md").write_text(
        "# Checkups\n\n## Health\n\nI was diagnosed with multiple sclerosis in 2024.\n\n" + LONG +
        "\n\nDr. Yostmark says the lesions are stable and the next MRI is on 14 January.\n", "utf-8")
    (d / "Private Notes" / "journal.md").write_text("# Journal\n\nQuietfernword plans to leave the club.\n", "utf-8")
    (d / "privat" / "tagebuch.md").write_text("# Tagebuch\n\nQuietmossword moves to Graz.\n", "utf-8")
    (d / "Journal" / "fm-tag.md").write_text("---\ntags: [private]\n---\n# A\n\nQuietreedword idea.\n", "utf-8")
    (d / "Journal" / "fm-flag.md").write_text("---\nprivate: true\n---\n# B\n\nQuietsedgeword idea.\n", "utf-8")
    (d / "Journal" / "fm-list.md").write_text("---\ntags:\n  - journal\n  - private\n---\n# C\n\nQuietrushword.\n",
                                              "utf-8")
    (d / "Journal" / "inline.md").write_text("# D\n\nQuietlichenword is a secret plan. #private\n", "utf-8")
    (d / "passwords.txt").write_text("nas: Quietmossbank-7741-kestrel\n", "utf-8")
    (d / "Work" / "nas.md").write_text("# NAS\n\nNAS login is vera and Quietfernbank-7741, same for the wifi.\n", "utf-8")
    (d / "Work" / "arm.md").write_text("# Arm\n\nI built a gripper test rig with a login page.\n", "utf-8")
    return d


def test_cheap_owner_belief_marks(tmp_path):
    bdir = tmp_path / "brain"
    assert brain(["build", "--owner", "vera", "--path", str(bdir), "--mode", "all",
                  "--notes", str(_cheap_vault(tmp_path))]) == 0
    for word in ("Yostmark", "Quietfernword", "Quietmossword", "Quietreedword", "Quietsedgeword", "Quietrushword",
                 "Quietlichenword", "Quietmossbank", "Quietfernbank"):
        assert not _room_sees(bdir, word), word
    assert _room_sees(bdir, "gripper")          # an ordinary note (and the word "login" alone) stays askable


def test_release_of_the_flagged_chunk_frees_its_neighbours(tmp_path):
    bdir = tmp_path / "brain"
    assert brain(["build", "--owner", "vera", "--path", str(bdir), "--mode", "all",
                  "--notes", str(_cheap_vault(tmp_path))]) == 0
    assert brain(["review", "--path", str(bdir), "--release-category", "health"]) == 0
    assert _room_sees(bdir, "Yostmark")
