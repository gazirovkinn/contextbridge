"""Source readers: notes / Obsidian folder, drive extras, Claude export zip or folder, interview, CLI end to end.
All data here is fictional and written by the test."""
import json
import os
import zipfile

import pytest

from contextbridge.brain import Brain
from contextbridge.brain import cli as bcli
from contextbridge.brain import interview as iv
from contextbridge.brain import sources as src

CONV = [{"uuid": "c-1", "name": "Planning the robot arm", "created_at": "2026-11-02T10:00:00Z", "chat_messages": [
    {"sender": "human", "text": "How do I tune a PID loop for a small robot arm with a cheap servo?",
     "created_at": "2026-11-02T10:00:00Z"},
    {"sender": "assistant", "text": "Start with P only, then add D.", "created_at": "2026-11-02T10:00:05Z"},
    {"sender": "human", "text": ("I built the arm controller myself on an RP2040 and wrote the firmware in Rust. " * 6),
     "created_at": "2026-11-02T10:01:00Z"},
    {"sender": "assistant", "text": "Nice.", "created_at": "2026-11-02T10:01:05Z"}]}]
PROJECTS = [{"uuid": "p-1", "name": "Arm", "description": "Robot arm side project for the maker fair in spring.",
             "created_at": "2026-10-01T00:00:00Z",
             "docs": [{"uuid": "d-1", "filename": "bom.md", "content": "Bill of materials: two servos, one RP2040 board.",
                       "created_at": "2026-10-02T00:00:00Z"}]}]
MEMORIES = [{"conversations_memory": "The user is a robotics student who builds firmware in Rust for small arms.",
             "project_memories": {"p-1": "Works on a robot arm for a maker fair."}}]


def _vault(tmp_path):
    v = tmp_path / "vault"
    (v / ".obsidian").mkdir(parents=True)
    (v / ".obsidian" / "workspace.json").write_text('{"secret": "obsidian config"}')
    (v / "projects").mkdir()
    (v / "projects" / "arm.md").write_text("---\ndate: 2026-11-05\ntags: [robotics]\n---\n# Robot arm\n\n"
                                           "Linked to [[Firmware notes|my firmware notes]] and [[PID]].\n\n"
                                           "## Status\n\nThe arm lifts 300 g now.\n")
    (v / "diary.md").write_text("---\ncb_access: private\n---\n# Diary\n\nPersonal diary entry about a bad week.\n")
    (v / ".hidden.md").write_text("hidden note")
    (v / "plain.txt").write_text("A plain text note about soldering irons.\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("# Outside\n\nOUTSIDE-SECRET text that must not be read.\n")
    os.symlink(outside / "secret.md", v / "link.md")
    os.symlink(outside, v / "linkdir")
    return v


def test_notes_folder_rules(tmp_path):
    docs, rep = src.read_folder(_vault(tmp_path))
    names = sorted(d.doc for d in docs)
    assert names == ["diary.md", "plain.txt", "projects/arm.md"]
    blob = json.dumps([d.chunks for d in docs])
    assert "OUTSIDE-SECRET" not in blob and "obsidian config" not in blob
    assert "my firmware notes" in blob and "PID" in blob and "[[Firmware" not in blob and "[[PID" not in blob
    assert rep["skipped_symlinks"] == 2 and rep["skipped_hidden"] >= 2
    arm = next(d for d in docs if d.doc == "projects/arm.md")
    assert arm.date == "2026-11-05" and arm.title == "Robot arm"
    assert any(t == "Robot arm / Status" for _, t, _ in arm.chunks)
    assert next(d for d in docs if d.doc == "diary.md").private_reason


def test_drive_extras(tmp_path):
    d = tmp_path / "drive"
    d.mkdir()
    with zipfile.ZipFile(d / "plan.docx", "w") as z:
        z.writestr("word/document.xml",
                   '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   '<w:p><w:r><w:t>Club plan for the summer semester.</w:t></w:r></w:p>'
                   '<w:p><w:r><w:t>Three workshops on agents.</w:t></w:r></w:p></w:body></w:document>')
    (d / "page.html").write_text("<html><head><title>Sponsors</title><script>var x='no'</script></head>"
                                 "<body><p>We look for one sponsor for pizza nights.</p></body></html>")
    (d / "members.csv").write_text("name,role\nAda,treasurer\nBo,events\n")
    (d / "sheet.xlsx").write_bytes(b"PK")
    (d / "doc.gdoc").write_text("{}")
    docs, rep = src.read_folder(d, drive=True)
    blob = json.dumps([x.chunks for x in docs])
    assert "Three workshops on agents." in blob and "pizza nights" in blob and "role: treasurer" in blob
    assert "var x" not in blob
    assert rep["not_read_by_suffix"] == {".gdoc": 1, ".xlsx": 1}


def _export_zip(path, extra=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("data-2026-12-01/conversations.json", json.dumps(CONV))
        z.writestr("data-2026-12-01/projects.json", json.dumps(PROJECTS))
        z.writestr("data-2026-12-01/memories.json", json.dumps(MEMORIES))
        z.writestr("data-2026-12-01/users.json", json.dumps([{"email_address": "x@example.org"}]))
        for name, data in (extra or {}).items():
            z.writestr(name, data)


def test_claude_export_zip_and_folder(tmp_path):
    zp = tmp_path / "export.zip"
    _export_zip(zp)
    parts, rep = src.read_claude_export(zp)
    assert set(parts) == {"chats", "projects", "memories"}
    kinds = {d.kind for d in parts["chats"]}
    assert kinds == {"asked", "wrote"}
    assert all(d.kind == "note" for d in parts["memories"])
    assert any("users.json" in x for x in rep["not_read"])
    folder = tmp_path / "unzipped"
    with zipfile.ZipFile(zp) as z:
        z.extractall(folder)
    parts2, _ = src.read_claude_export(folder)
    assert [d.chunks for d in parts2["chats"]] == [d.chunks for d in parts["chats"]]
    assert sorted(os.listdir(tmp_path)) == ["export.zip", "unzipped"]   # nothing extracted next to the zip


@pytest.mark.parametrize("bad", ["../evil.json", "/abs/conversations.json", "a/../../conversations.json"])
def test_claude_export_zip_traversal_refused(tmp_path, bad):
    zp = tmp_path / "export.zip"
    _export_zip(zp, {bad: "[]"})
    with pytest.raises(ValueError, match="traversal"):
        src.read_claude_export(zp)


def test_interview_answers_and_never_share_is_private(tmp_path):
    b = Brain.init(tmp_path / "b", "demo", "person", "Demo")
    assert len(iv.questions_for("person")) == 10 and len(iv.questions_for("company")) == 10
    ans = tmp_path / "answers.json"
    ans.write_text(json.dumps({"working_on": "A GEO dashboard for small shops.",
                               "never_share": "My landlord dispute in Favoriten."}))
    r = iv.save_answers(b, iv.load_answers_file(ans))
    assert r["chunks"] == 2 and r["private_documents_marked"] == 1
    assert iv.next_question(b)["id"] == "looking_for"
    b.close()
    room = Brain.open(tmp_path / "b", room_mode=True)
    assert room.search("landlord dispute", 5) == []
    assert room.search("GEO dashboard", 5)
    man = room.manifest
    assert man["sources"][0]["self_reported"] is True
    room.close()


def test_cli_end_to_end(tmp_path, capsys):
    bdir = str(tmp_path / "brain")
    # FIX1: init without --mode is careful (nothing from chats or notes askable); this test wants mode all
    assert bcli.main(["init", "--path", bdir, "--owner", "demo", "--kind", "person", "--name", "Demo",
                      "--mode", "all"]) == 0
    zp = tmp_path / "export.zip"
    _export_zip(zp)
    assert bcli.main(["ingest", "--path", bdir, "--claude-export", str(zp)]) == 0
    assert bcli.main(["ingest", "--path", bdir, "--notes", str(_vault(tmp_path))]) == 0
    capsys.readouterr()
    assert bcli.main(["status", "--path", bdir]) == 0
    out = capsys.readouterr().out
    assert "claude-memories" in out and "notes" in out and "private chunks" in out
    assert bcli.main(["ask", "--path", bdir, "--room", "What firmware did they write for the arm?"]) == 0
    ans = json.loads(capsys.readouterr().out)
    assert ans["evidence"] and ans["unknown"] is False
    ref = ans["evidence"][0]["ref"]
    assert bcli.main(["private", "--path", bdir, "--ref", ref]) == 0
    capsys.readouterr()
    assert bcli.main(["get", "--path", bdir, "--room", ref]) == 1
    assert capsys.readouterr().out.strip() == "null"
    assert bcli.main(["card", "--path", bdir, "--room", "--template", "open", "robot arm firmware"]) == 0
    card = json.loads(capsys.readouterr().out)
    assert card["items"] and all(it["evidence"] for it in card["items"])
    assert bcli.main(["search", "--path", bdir, "--room", "nothing-matches-this-zzz"]) == 0
