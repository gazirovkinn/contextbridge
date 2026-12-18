import json

import pytest

from contextbridge.connectors.base import get_connector, Connector
from contextbridge.connectors.chat_export import detect_format
from contextbridge.connectors.x_grok import XSearchAdapter, parse_response
from contextbridge.backends.base import ModelResult, extract_context
from cb_cards_support import PERSONAS_DIR

SRC = PERSONAS_DIR / "mira" / "sources"


def test_all_connectors_follow_protocol():
    for name in ("folder", "chat_export", "github", "x", "expertise_map"):
        assert isinstance(get_connector(name), Connector)


def test_folder_sections_frontmatter_private_and_pdf():
    evs = get_connector("folder").collect(str(SRC / "notes"))
    assert evs and all(e.connector == "folder" and e.kind == "wrote" and not e.public for e in evs)
    panel = [e for e in evs if e.meta["file"].endswith("citation-panel.md")]
    assert [e.meta["heading"] for e in panel] == ["", "Setup", "What I learned so far", "Pain"]
    assert panel[1].locator.startswith("notes/citation-panel.md#L") and panel[0].date == "2026-11-28"
    assert "project" in panel[0].meta["tags"]
    playbook = [e for e in evs if e.meta["file"].endswith("content-playbook-b2b.md")]
    assert {e.meta["cb_access"] for e in playbook} == {"public"}
    priv = [e for e in evs if e.meta["private_dir"]]
    assert {e.meta["file"] for e in priv} == {"notes/private/health.md", "notes/private/money-2026.md"}
    pdf = [e for e in evs if e.meta["format"] == "pdf"]
    assert len(pdf) == 1 and pdf[0].title == "What answer engines cite: meetup handout"
    assert "Third-party comparison pages" in pdf[0].text and pdf[0].date == "2026-11-04"


def test_evidence_ids_are_opaque_hashes():
    evs = get_connector("folder").collect(str(SRC / "notes"))
    assert all(e.id.startswith("ev_") and len(e.id) == 11 for e in evs)
    assert len({e.id for e in evs}) == len(evs)


@pytest.mark.parametrize("fname,fmt", [("claude_export.json", "claude"), ("chatgpt_export.json", "chatgpt")])
def test_chat_export_formats(fname, fmt):
    path = SRC / "chats" / fname
    assert detect_format(json.loads(path.read_text())) == fmt
    evs = get_connector("chat_export").collect(str(path))
    assert evs and all(e.meta["format"] == fmt for e in evs)
    kinds = {e.kind for e in evs}
    assert kinds == {"asked", "wrote"}
    # assistant text is never evidence of the person's knowledge
    assert not any("Wilson interval behaves well" in e.text for e in evs)
    assert not any("Use cron" in e.text for e in evs)
    wrote = [e for e in evs if e.kind == "wrote"]
    assert all(len(e.text.split()) >= 60 for e in wrote)


def test_chatgpt_follows_active_branch():
    path = SRC / "chats" / "chatgpt_export.json"
    data = json.loads(path.read_text())
    conv = data[0]
    root = next(k for k, v in conv["mapping"].items() if v["parent"] is None)
    sysid = conv["mapping"][root]["children"][0]
    # add an abandoned sibling branch that must be ignored
    conv["mapping"]["dead"] = {"id": "dead", "parent": sysid, "children": [], "message": {
        "id": "dead", "author": {"role": "user"}, "create_time": 1.0,
        "content": {"content_type": "text", "parts": ["Abandoned draft question that was edited away?"]}}}
    conv["mapping"][sysid]["children"].append("dead")
    from contextbridge.connectors.chat_export import _chatgpt_turns
    texts = [t for _, t, _ in _chatgpt_turns(conv)]
    assert not any("Abandoned draft" in t for t in texts)


def test_github_fixture(no_network):
    evs = get_connector("github").collect(str(PERSONAS_DIR / "jonas" / "sources" / "github.json"))
    repos = [e for e in evs if not e.meta.get("profile")]
    assert {e.title for e in repos} == {"mcp-pg-readonly", "agent-eval-kit", "tinyqueue", "logtail-rs"}  # fork skipped
    assert all(e.kind == "built" and e.public and e.meta["public_url"].startswith("https://github.com/") for e in repos)
    assert any("read-only transaction" in e.text for e in repos)              # README decoded from base64
    assert all(e.ref()["public_url"] for e in evs)


def test_github_live_client_uses_injected_opener():
    from contextbridge.connectors.github import GitHubRestClient, GitHubConnector
    calls = []

    class Resp:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(self.body).encode()

    def opener(req, timeout):
        calls.append(req.full_url)
        if req.full_url.endswith("/users/someone"):
            return Resp({"login": "someone", "bio": "hi there friend", "html_url": "https://github.com/someone"})
        if "/repos?" in req.full_url:
            return Resp([{"name": "r1", "full_name": "someone/r1", "html_url": "https://github.com/someone/r1",
                          "description": "demo", "fork": False, "language": "Python", "topics": []}])
        raise OSError("no readme")
    evs = GitHubConnector(live=True, client=GitHubRestClient(opener=opener)).collect("someone")
    assert [e.title for e in evs if not e.meta.get("profile")] == ["r1"]
    assert calls[0] == "https://api.github.com/users/someone"


def test_x_fixture_and_adapter_with_fake_backend():
    fx = PERSONAS_DIR / "mira" / "sources" / "x_search.json"
    evs = get_connector("x").collect(str(fx))
    assert len(evs) == 4 and all(e.connector == "x" and e.public and e.kind == "wrote" for e in evs)
    assert "ASSUMED SHAPE" in json.loads(fx.read_text())["_comment"]

    recorded = json.loads(fx.read_text())["response"]
    data = dict(recorded["data"])
    data["posts"] = data["posts"] + [
        {"id": "1", "url": "https://x.com/someone_else/status/1", "author_handle": "someone_else", "text": "not hers"},
        {"id": "2", "url": "https://evil.example/status/2", "author_handle": "mira_cites", "text": "bad url"}]

    class FakeBackend:
        name = "fake"
        def __init__(self): self.calls = []
        def complete(self, *, system, prompt, purpose, json_mode=True, model=None, timeout=180):
            self.calls.append((system, prompt, purpose))
            return ModelResult(True, json.dumps(data), data, 0.0, "fake", "fake", {}, None)

    be = FakeBackend()
    posts = XSearchAdapter(be).fetch("@mira_cites")
    assert len(posts) == 4 and all(p["author_handle"] == "mira_cites" for p in posts)
    system, prompt, purpose = be.calls[0]
    ctx = extract_context(prompt)
    assert ctx["task"] == "x_search" and ctx["handle"] == "mira_cites" and purpose == "x_search"
    assert "x_search" in system
    evs2 = get_connector("x", backend=be).collect("mira_cites")
    assert len(evs2) == 4
    # text-only responses are parsed too
    assert len(parse_response({"text": json.dumps(data)}, "mira_cites")) == 4


def test_expertise_map_source_without_contents_is_not_evidence():
    evs = get_connector("expertise_map").collect(str(PERSONAS_DIR / "leila" / "sources" / "expertise_map"))
    skills = {e.title: e for e in evs if "#Skill:" in e.locator}
    sources = {e.title for e in evs if "#Source:" in e.locator}
    # sources without contents never become evidence
    assert "Book: Survey Methodology" not in sources and "Course: Causal Inference Basics" not in sources
    assert "Course: Experimental Design for Product Teams" in sources
    # a skill whose only material has no contents is skipped entirely
    assert "Causal inference" not in skills
    # survey design stays (its knowledge point has contents) but records the skipped book
    assert "Book: Survey Methodology" in skills["Survey design"].meta["skipped_sources_without_contents"]
    assert skills["Experimental design"].meta["level"] == 72 and skills["Experimental design"].kind == "wrote"
    assert all(e.kind == "asked" for e in evs if "#Source:" in e.locator)
    assert not any(e.public for e in evs)
