"""F2: the brain as a product. One command (`cb brain build`), two modes, special categories private by default,
the owner's review and release, the owner view (CLI and MCP), the company brain from a shared drive, "unknown" on the
mock backend, and "nothing leaves the computer". Fictional data only, every brain built under tmp_path."""
import ast
import json
import os
import socket
import sys

import anyio
import pytest
from e1_brain_helpers import PERSONAS, PROJECT, tree_state

from contextbridge.brain import Brain
from contextbridge.brain import privacy as pv
from contextbridge.brain.cli import main as brain
from contextbridge.brain.server import OWNER_VIEW_NAME, ROOM_TOOLS, build_server

HEALTH = "Since the chemo I can only work four hours a day, so I plan short sprints."
UNION = "I am a member of the GPA union and organise the works council at the agency."


def _notes(tmp_path):
    d = tmp_path / "vault"
    (d / "private").mkdir(parents=True)
    (d / "projects.md").write_text("# Projects\n\nI built a citation tracker for answer engines in Python with "
                                   "FastAPI and a weekly prompt panel.\n", "utf-8")
    (d / "health.md").write_text(f"# Week plan\n\n{HEALTH}\n", "utf-8")
    (d / "union.md").write_text(f"# Agency\n\n{UNION}\n", "utf-8")
    (d / "private" / "diary.md").write_text("# Diary\n\nThe landlord dispute goes to court in May.\n", "utf-8")
    return d


def _answers(tmp_path):
    f = tmp_path / "answers.md"
    f.write_text("## working_on\nA citation tracker for answer engines and a prompt panel.\n\n"
                 "## never_share\nThe landlord dispute.\n", "utf-8")
    return f


def _room_blob(path, questions):
    b = Brain.open(path, room_mode=True)
    out = json.dumps([b.ask(q) for q in questions] + [b.search(q, 20) for q in questions], ensure_ascii=False)
    b.close()
    return out


def test_build_mode_all_special_categories_private_until_released(tmp_path, capsys):
    bdir, notes = tmp_path / "brain", _notes(tmp_path)
    assert brain(["build", "--owner", "ada", "--name", "Ada Test", "--path", str(bdir), "--mode", "all",
                  "--notes", str(notes), "--answers", str(_answers(tmp_path))]) == 0
    out = capsys.readouterr().out
    for s in ("Mode: all", "special categories", "health 1", "trade_union 1", "--release-category health",
              "Interview: 2 of 10", "cb brain review", "nothing anywhere"):
        assert s in out, s
    man = json.loads((bdir / "brain.json").read_text())
    assert man["privacy_mode"] == "all"
    qs = ["How many hours a day can Ada work since the chemo?", "Is Ada in the GPA union works council?",
          "What has Ada built for answer engines?", "What is the landlord dispute about?"]
    room = _room_blob(bdir, qs)
    assert "chemo" not in room and "GPA" not in room and "landlord" not in room
    assert "citation tracker" in room                                    # the rest is askable (mode all)
    owner = Brain.open(bdir, read_only=True)                             # owner view: private included
    assert "chemo" in json.dumps(owner.ask(qs[0])) and "landlord" in json.dumps(owner.search("landlord dispute"))
    owner.close()
    # the owner's explicit release, recorded in brain.json and shown by status
    assert brain(["review", "--path", str(bdir), "--release-category", "health"]) == 0
    room = _room_blob(bdir, qs)
    assert "chemo" in room and "GPA" not in room and "landlord" not in room
    man = json.loads((bdir / "brain.json").read_text())
    assert man["releases"][-1]["release"] == "category health" and man["releases"][-1]["chunks_now_askable"] == 1
    capsys.readouterr()
    assert brain(["status", "--path", str(bdir)]) == 0
    st = capsys.readouterr().out
    assert "privacy mode: all" in st and "releases by you: 1" in st and "trade_union 1" in st
    # running the same build again changes no byte; the release survives the refresh
    before = tree_state(bdir)
    assert brain(["build", "--owner", "ada", "--path", str(bdir), "--notes", str(notes),
                  "--answers", str(_answers(tmp_path))]) == 0
    assert tree_state(bdir) == before
    assert "this run: notes unchanged; interview unchanged" in capsys.readouterr().out


def test_build_mode_careful_pending_review_and_releases(tmp_path, capsys):
    bdir, notes = tmp_path / "brain", _notes(tmp_path)
    mem = PERSONAS / "mira" / "sources" / "memory_export.md"
    assert brain(["build", "--owner", "ada", "--name", "Ada Test", "--path", str(bdir), "--mode", "careful",
                  "--notes", str(notes), "--memory-export", str(mem), "--answers", str(_answers(tmp_path))]) == 0
    assert "pending your review" in capsys.readouterr().out
    b = Brain.open(bdir, room_mode=True)
    assert b.manifest["counts"]["chunks"] > 0
    assert {s["name"] for s in b.manifest["sources"]} == {"interview", "memory"}   # notes wait for review
    b.close()
    room = _room_blob(bdir, ["What has Ada built for answer engines?"])
    assert "citation tracker" in room and "br:notes:" not in room                 # from the interview, not notes
    assert brain(["review", "--path", str(bdir), "--release", "notes:projects"]) == 0
    room = _room_blob(bdir, ["What has Ada built for answer engines with FastAPI?"])
    assert "br:notes:" in room and "FastAPI" in room
    assert brain(["review", "--path", str(bdir), "--release-all-pending"]) == 0
    inv = pv.inventory(Brain.open(bdir, read_only=True))
    assert inv["by_group"]["pending"] == 0 and inv["special_by_category"] == {"health": 1, "trade_union": 1}
    assert [r["release"] for r in inv["releases"]] == ["source notes documents projects*", "all pending review"]
    capsys.readouterr()
    assert brain(["review", "--path", str(bdir), "--json"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert all("text" not in d for d in listing["documents"])                   # titles and counts, no long text
    assert HEALTH not in json.dumps(listing)


def test_ingest_into_a_built_brain_runs_the_privacy_pass(tmp_path):
    bdir = tmp_path / "brain"
    assert brain(["build", "--owner", "ada", "--path", str(bdir), "--mode", "all"]) == 0
    more = tmp_path / "more"
    more.mkdir()
    (more / "faith.md").write_text("# Fridays\n\nI pray five times a day, so no meetings on Friday noon.\n", "utf-8")
    assert brain(["ingest", "--path", str(bdir), "--notes", str(more)]) == 0
    assert "pray" not in _room_blob(bdir, ["When does Ada pray on Friday?"])


def test_no_release_tool_anywhere_and_room_mode_stays_four_tools(tmp_path):
    bdir = tmp_path / "brain"
    assert brain(["build", "--owner", "ada", "--path", str(bdir), "--mode", "all", "--notes", str(_notes(tmp_path))]) == 0
    for kw in ({"room_mode": True}, {"read_only": True}, {}):
        b = Brain.open(bdir, **kw)
        ov = kw == {"read_only": True}
        names = [t.name for t in anyio.run(build_server(b, owner_view=ov).list_tools)]
        assert not any("release" in n or "private" in n or "review" in n for n in names), names
        if kw:
            assert sorted(names) == sorted(ROOM_TOOLS)
        b.close()
    with pytest.raises(Exception):
        build_server(Brain.open(bdir, room_mode=True), owner_view=True)


def test_owner_view_mcp_session_read_only_private_included(tmp_path):
    from test_brain_mcp_readonly import _res, _session
    bdir = tmp_path / "brain"
    assert brain(["build", "--owner", "ada", "--path", str(bdir), "--mode", "all", "--notes", str(_notes(tmp_path))]) == 0
    before = tree_state(bdir)

    async def script(s, out):
        out["descs"] = [t.description for t in (await s.list_tools()).tools]
        out["name"] = s.server_info.name if hasattr(s, "server_info") else None
        out["search"] = _res(await s.call_tool("brain_search", {"query": "landlord dispute court", "k": 5}))
        out["write"] = (await s.call_tool("brain_ingest", {"kind": "notes", "path": str(tmp_path)})).is_error

    out = _session(bdir, ["--owner-view"], script)
    assert out["tools"] == sorted(ROOM_TOOLS) and out["write"]
    assert all(d.startswith("OWNER VIEW, never connect this for a room") for d in out["descs"])
    assert any("br:notes:" in h["ref"] and "landlord" in (h["snippet"] or "").lower() for h in out["search"])
    assert tree_state(bdir) == before
    b = Brain.open(bdir, read_only=True)
    srv = build_server(b, owner_view=True)
    assert srv.name == OWNER_VIEW_NAME
    b.close()


def test_company_brain_from_a_shared_drive(tmp_path, capsys):
    drive = tmp_path / "Club Shared Drive"
    (drive / "Events").mkdir(parents=True)
    (drive / "Board" / "private").mkdir(parents=True)
    (drive / "Events" / "workshop-series.md").write_text(
        "# Workshop series winter 2026\n\nThe club runs six evening workshops on agents and evaluation at the "
        "university; each one has a public notebook and a recording.\n", "utf-8")
    (drive / "Partners.txt").write_text("We are looking for two partner companies that host a hackathon "
                                        "and give mentors for one weekend.\n", "utf-8")
    (drive / "Board" / "private" / "budget.md").write_text("# Budget\n\nSponsor money for the spring.\n", "utf-8")
    bdir = tmp_path / "club-brain"
    assert brain(["build", "--owner", "fictclub", "--name", "Fictional Student Club", "--kind", "company",
                  "--path", str(bdir), "--mode", "all", "--drive", str(drive)]) == 0
    out = capsys.readouterr().out
    assert "(fictclub, company)" in out and "drive folder 'Club Shared Drive'" in out
    b = Brain.open(bdir, room_mode=True)
    r = b.ask("Which workshops does the club run?")
    assert not r["unknown"] and "workshops" in r["answer"]
    assert b.ask("What does the club look for in partner companies?")["evidence"]
    assert not b.search("sponsor money spring")
    b.close()


MOCK_QUESTIONS = {
    "mira": (["What has Mira built around answer engines?", "What is Mira looking for at the hackathon?",
              "Which tools does Mira use for citation tracking?"],
             ["What is Mira's blood type?", "Does Mira own a sailboat?", "Which football club does Mira support?"]),
    "jonas": (["Which job queue did Jonas build on Postgres?", "What did Jonas port from Python to Rust?",
               "What did Jonas present about MCP servers?"],
              ["What is Jonas's blood type?", "Does Jonas play the violin?", "Which car does Jonas drive?"]),
    "leila": (["What did Leila review about A/B tests?", "Which statistics methods does Leila use?",
               "What does Leila teach students?"],
              ["What is Leila's blood type?", "Does Leila keep bees?", "Which football club does Leila support?"]),
    "aiclub": (["Which events does the AI club run?", "What workshops does the club organise?",
                "What is the club looking for in partners?"],
               ["What is the club's blood type?", "Does the club own a boat?",
                "Which football league does the club play in?"]),
}


@pytest.mark.parametrize("who", sorted(MOCK_QUESTIONS))
def test_mock_unknown_three_answerable_three_not(who):
    path = PROJECT / "brains" / who
    if not (path / "brain.json").is_file():
        pytest.skip("fictional brains not built")
    b = Brain.open(path, room_mode=True, backend="mock")
    good, bad = MOCK_QUESTIONS[who]
    for q in good:
        r = b.ask(q)
        assert not r["unknown"] and r["evidence"] and r["confidence"] > 0, q
    for q in bad:
        r = b.ask(q)
        assert r["unknown"] and not r["evidence"] and r["confidence"] == 0.0, (q, r["answer"])
    b.close()


def test_mock_coverage_rule_ignores_owner_name_and_stop_words():
    from contextbridge.brain.llm import content_terms, coverage
    assert content_terms("What is Jonas Brandt's blood type?", "Jonas Brandt") == ["blood", "type"]
    assert coverage(["blood", "type"], "a test machine running TypeScript") == 0.0
    assert coverage(["job", "queue"], "A small job queue on top of Postgres") == 1.0


def test_nothing_leaves_the_computer_build_and_ask_with_sockets_blocked(tmp_path, monkeypatch, capsys):
    def no_network(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    bdir = tmp_path / "brain"
    assert brain(["build", "--owner", "ada", "--path", str(bdir), "--mode", "all", "--notes", str(_notes(tmp_path)),
                  "--memory-export", str(PERSONAS / "jonas" / "sources" / "memory_export.md")]) == 0
    assert brain(["ask", "--path", str(bdir), "--backend", "mock", "What has Ada built for answer engines?"]) == 0
    assert brain(["ask", "--path", str(bdir), "--room", "What has Ada built for answer engines?"]) == 0
    assert brain(["review", "--path", str(bdir)]) == 0
    assert "citation tracker" in capsys.readouterr().out


NET_MODULES = {"urllib.request", "http.client", "requests", "httpx", "socket", "urllib3", "aiohttp", "ftplib",
               "smtplib"}


def test_brain_package_and_detector_import_no_network_module():
    files = sorted((PROJECT / "contextbridge" / "brain").glob("*.py")) + [PROJECT / "contextbridge" / "sensitive.py"]
    assert len(files) >= 9
    for f in files:
        tree = ast.parse(f.read_text("utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            for n in names:
                assert not any(n == m or n.startswith(m + ".") for m in NET_MODULES), (f.name, n)
