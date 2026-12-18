"""GitHub connector: public profile and repositories. A repository = `built`, `public: True`.

Two sources behind one interface:
- fixture (default): a JSON file shaped like GitHub REST v3 responses ({user, repos, readmes}); used by tests and demo;
- live: `GitHubRestClient` (unauthenticated REST, 60 requests/hour). Written, never called by tests or by the build
  unless `live=True` is passed explicitly.
"""
from __future__ import annotations

import base64
import json
import urllib.request
from pathlib import Path

from .base import Evidence, make_evidence

API = "https://api.github.com"


class GitHubRestClient:
    """Minimal unauthenticated client. Returns the same {user, repos, readmes} shape as the fixture."""

    def __init__(self, timeout: int = 20, opener=None):
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen

    def _get(self, url: str):
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "contextbridge-card-builder"})
        with self._open(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def fetch(self, login: str, max_repos: int = 30) -> dict:
        user = self._get(f"{API}/users/{login}")
        repos = self._get(f"{API}/users/{login}/repos?per_page={max_repos}&sort=pushed")
        readmes = {}
        for r in repos:
            if r.get("fork"):
                continue
            try:
                readmes[r["name"]] = self._get(f"{API}/repos/{login}/{r['name']}/readme")
            except Exception:       # a repository without README is normal
                continue
        return {"user": user, "repos": repos, "readmes": readmes}


def _readme_text(entry: dict | None) -> str:
    if not entry or not entry.get("content"):
        return ""
    if entry.get("encoding") == "base64":
        return base64.b64decode(entry["content"]).decode("utf-8", errors="replace")
    return str(entry["content"])


class GitHubConnector:
    name = "github"

    def __init__(self, live: bool = False, client: GitHubRestClient | None = None):
        self.live = live
        self.client = client

    def collect(self, source: str, **opts) -> list[Evidence]:
        """`source`: path to a fixture JSON, or a login when live=True."""
        if self.live:
            data = (self.client or GitHubRestClient()).fetch(source)
        else:
            data = json.loads(Path(source).read_text("utf-8"))
        return self.from_payload(data)

    def from_payload(self, data: dict) -> list[Evidence]:
        user = data.get("user") or {}
        out: list[Evidence] = []
        if user.get("bio"):
            url = user.get("html_url") or f"https://github.com/{user.get('login', '')}"
            out.append(make_evidence("github", "wrote", url, f"GitHub profile of {user.get('login', '')}",
                                     user["bio"], (user.get("updated_at") or "")[:10] or None, True,
                                     {"public_url": url, "profile": True, "login": user.get("login"),
                                      "name": user.get("name"), "blog": user.get("blog") or None,
                                      "location": user.get("location")}))
        readmes = data.get("readmes") or {}
        for r in sorted(data.get("repos") or [], key=lambda r: r.get("name", "")):
            if r.get("fork") or r.get("private") or r.get("archived"):
                continue
            readme = _readme_text(readmes.get(r["name"]))
            text = "\n\n".join(t for t in (r.get("description") or "", readme) if t)
            meta = {"public_url": r.get("html_url"), "repo": r["name"], "language": r.get("language"),
                    "topics": list(r.get("topics") or []), "stars": r.get("stargazers_count", 0),
                    "homepage": r.get("homepage") or None, "description": r.get("description") or "",
                    "created_at": r.get("created_at"), "pushed_at": r.get("pushed_at")}
            out.append(make_evidence("github", "built", r.get("html_url") or r["full_name"], r["name"], text,
                                     (r.get("pushed_at") or "")[:10] or None, True, meta))
        return out
