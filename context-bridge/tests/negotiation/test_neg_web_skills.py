"""E4: checks on the two Claude skill folders (skills/) and the memory-export prompt they share with docs/.

Lives next to the web tests because E4 owns `test_neg_web*.py`; it runs with `-k web`.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
DOC = ROOT / "docs" / "MEMORY_EXPORT_PROMPT.md"
PROMPT_COPY = SKILLS / "contextbridge-profile" / "memory_export_prompt.txt"


def _front_matter(text: str) -> dict:
    assert text.startswith("---\n"), "SKILL.md must start with YAML front matter"
    block = text.split("---\n", 2)[1]
    out = {}
    for line in block.splitlines():
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip()
    return out


@pytest.mark.parametrize("name", ["contextbridge-profile", "contextbridge-room"])
def test_skill_front_matter_and_size(name):
    text = (SKILLS / name / "SKILL.md").read_text("utf-8")
    fm = _front_matter(text)
    assert fm.get("name") == name
    desc = fm.get("description", "")
    assert 200 < len(desc) <= 1024, len(desc)
    assert re.search(r"[а-яё]", desc), "description must carry the Russian trigger phrases"
    assert "Use when" in desc
    assert len(text.splitlines()) <= 150


@pytest.mark.parametrize("name", ["contextbridge-profile", "contextbridge-room"])
def test_skill_reference_files_exist(name):
    text = (SKILLS / name / "SKILL.md").read_text("utf-8")
    for ref in re.findall(r"`([a-z_]+\.(?:md|txt))`", text):
        assert (SKILLS / name / ref).exists(), f"{name}/SKILL.md points to missing {ref}"


def test_memory_export_prompt_copy_is_identical_to_doc():
    doc_block = DOC.read_text("utf-8").split("```text\n", 1)[1].split("```", 1)[0]
    assert PROMPT_COPY.read_text("utf-8") == doc_block


def test_memory_export_prompt_keeps_the_card_format_and_the_people_free_rule():
    from contextbridge.connectors.memory_export import MemoryExportConnector

    p = PROMPT_COPY.read_text("utf-8")
    for s in ("# CONTEXT CARD MEMORY EXPORT v1", "## PROJECTS", "## DECISIONS", "anything about other people",
              "passwords", "health"):
        assert s in p, s
    example = "# CONTEXT CARD" + p.split("# CONTEXT CARD", 1)[1].split("Rules:", 1)[0]
    example = example.replace("<date>", "2026-11").replace("<topics>", "mcp, python")
    sections = [e.meta["memory_section"] for e in MemoryExportConnector().parse(example)]
    # the card reads its six sections; the two brain-only sections are skipped by the card parser
    assert sections == ["built", "wrote", "asked", "working_on", "looking_for", "can_give"]


def test_room_skill_names_every_connector_tool_and_the_secret_seat():
    text = (SKILLS / "contextbridge-room" / "SKILL.md").read_text("utf-8")
    ref = (SKILLS / "contextbridge-room" / "reference.md").read_text("utf-8")
    for tool in ("contextbridge_help", "room_create", "room_join", "room_next", "room_answer", "room_status",
                 "room_result", "room_start", "room_leave"):
        assert tool in text + ref, tool
    for tool in ("brain_card_for_task", "brain_ask", "brain_search", "brain_get"):
        assert tool in text, tool
    assert "unknown: true" in text and "secret" in text and "Read-only" in text


def test_interview_questions_in_the_skill_match_the_package():
    """The skill copies the canonical interview list of the brain package; the package wins if they differ."""
    iv = pytest.importorskip("contextbridge.brain.interview")
    md = (SKILLS / "contextbridge-profile" / "interview.md").read_text("utf-8")
    person, company = md.split("## For a person", 1)[1].split("## For a company", 1)
    rows = lambda block: re.findall(r"^\| `([a-z_]+)` \| (.+?) \|$", block, re.M)
    assert rows(person) == list(iv.PERSON)
    assert rows(company.split("## Format", 1)[0]) == list(iv.COMPANY)


def test_profile_skill_is_the_brain_front_door():
    """F2: the profile skill asks for the mode first, runs the one command, covers the company brain, the owner's
    own query path, review and release, and what stays private by default; it keeps its "do not" section."""
    text = (SKILLS / "contextbridge-profile" / "SKILL.md").read_text("utf-8")
    first_mode = text.index("я разрешаю всё")
    assert first_mode < text.index("cb brain build") and "осторожно" in text[:text.index("cb brain build")]
    for s in ("--mode all", "--mode careful", "cb brain build", "--kind company", "--drive", "спроси мой мозг",
              "--owner-view", "never connect the owner view", "cb brain review", "--release-category",
              "GDPR art. 9", "## Things you do not do", "Do not release a private mark"):
        assert s in text, s
    from contextbridge.brain.cli import build_parser
    sub = build_parser()._subparsers._group_actions[0].choices
    for cmd in ("build", "review", "ask", "serve", "status", "private"):
        assert cmd in sub, cmd
    for flag in ("--release-category", "--release-ref", "--release-all-pending", "--release"):
        assert any(flag in a.option_strings for a in sub["review"]._actions), flag
    assert any("--owner-view" in a.option_strings for a in sub["serve"]._actions)
