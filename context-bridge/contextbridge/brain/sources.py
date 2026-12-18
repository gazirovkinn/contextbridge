"""Source readers of the brain. Each returns (docs, report); `report` says what was read and what was skipped.

- notes folder (Obsidian vault or any folder): .md/.markdown/.txt (front matter, wiki links kept as text), .pdf.
  Hidden folders and `.obsidian/` are skipped; symlinks are never followed (not files, not folders).
  Explicit owner marks in the source become privacy marks on the document: front matter `cb_access: private`,
  `private: true` or a `private` tag (front matter `tags`, or an inline Obsidian `#private`), a folder whose name
  starts with "private" / "privat" (`private/`, `Private Notes/`, `privat/`) on the path, and a file whose name says
  it holds credentials (`passwords.txt`, `Zugangsdaten.md`, ...) (FIX1 point 6).
- drive (local copy / export of Google Drive): the notes reader plus .docx, .html/.htm, .csv (stdlib only).
- Claude data export (zip or folder): conversations.json (via the chat_export connector), projects.json
  (project docs -> kind note), memories.json (Claude's memory about the person -> kind note). Zip members are
  read in memory; an archive with an absolute or `..` member name is refused; size limits apply.
- memory export answer (via the memory_export connector), persona corpora (via the existing connectors).
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from ..evidence import parse_frontmatter
from .store import Doc
from .text import MAX_CHUNK_CHARS, chunk_markdown, chunk_plain, wiki_links_to_text

NOTE_SUFFIXES = {".md", ".markdown", ".txt"}
DRIVE_EXTRA = {".docx", ".html", ".htm", ".csv"}
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ZIP_MEMBER_BYTES = 512 * 1024 * 1024


def _humanize(stem: str) -> str:
    return re.sub(r"[-_]+", " ", stem).strip().capitalize() or stem


def _mdate(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).date().isoformat()


def _walk(root: Path, report: dict):
    """Files under root: no symlinks followed, hidden entries and .obsidian skipped. Sorted, deterministic."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        d = Path(dirpath)
        keep = []
        for name in sorted(dirnames):
            full = d / name
            if name.startswith("."):
                report["skipped_hidden"] += 1
            elif full.is_symlink():
                report["skipped_symlinks"] += 1
            else:
                keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = d / name
            if name.startswith("."):
                report["skipped_hidden"] += 1
                continue
            if full.is_symlink():
                report["skipped_symlinks"] += 1
                continue
            yield full


def _new_report() -> dict:
    return {"files_read": 0, "skipped_hidden": 0, "skipped_symlinks": 0, "skipped_too_large": 0,
            "not_read_by_suffix": {}, "errors": []}


_PRIVATE_DIR = re.compile(r"^(private|privat|privé|приват)", re.I)
_CREDENTIAL_FILE = re.compile(r"passw(or)?d|passwort|kennw[oö]rt|zugangsdaten|credential|logins?\b|secrets?\b|"
                              r"парол|\bpins?\b|api[ _-]?keys?|tokens?\b", re.I)
_INLINE_PRIVATE_TAG = re.compile(r"(?<![\w#/])#private\b", re.I)


def private_dir_of(rel: str) -> bool:
    """True when a folder on the path is named like a private folder (private/, Private Notes/, privat/ ...)."""
    return any(_PRIVATE_DIR.match(part.strip().lstrip("_-. ")) for part in PurePosixPath(rel).parts[:-1])


def credential_file(rel: str) -> bool:
    return bool(_CREDENTIAL_FILE.search(PurePosixPath(rel).stem.replace("_", " ").replace("-", " ")))


def _fm_private(fm: dict, body: str) -> bool:
    tags = fm.get("tags") or fm.get("tag") or []
    tags = [tags] if isinstance(tags, str) else tags
    tags = [t.strip().lstrip("#").lower() for x in tags for t in str(x).replace(",", " ").split()]
    block = body.split("\n---", 1)[0] if body.startswith("---") else ""     # YAML block list: "tags:\n  - private"
    return ("private" in tags or str(fm.get("private") or "").strip().lower() in ("true", "yes", "1")
            or bool(re.search(r"(?mi)^\s*-\s*['\"]?#?private['\"]?\s*$", block))
            or bool(_INLINE_PRIVATE_TAG.search(body)))


def _md_doc(rel: str, raw: str, date_fallback: str | None, private_dir: bool) -> Doc | None:
    fm, body, start = parse_frontmatter(raw)
    body = wiki_links_to_text(body)
    title = fm.get("title")
    for ln in body.splitlines():
        if ln.startswith("# "):
            title = title or ln[2:].strip()
            break
    title = str(title or _humanize(PurePosixPath(rel).stem))
    chunks = []
    for heading, line_no, text in chunk_markdown(body, start):
        if text.strip() == f"# {title}":
            continue
        text = re.sub(rf"^#\s+{re.escape(title)}\s*\n+", "", text) if text.startswith("# ") else text
        if not text.strip():
            continue
        chunks.append((f"{rel}#L{line_no}", f"{title} / {heading}" if heading else title, text.strip()))
    if not chunks:
        return None
    access = str(fm.get("cb_access") or "").lower()
    reason = "front matter cb_access: private" if access == "private" else (
        "inside a private/ folder" if private_dir else
        "private tag or private: true" if _fm_private(fm, raw) else
        "file name says credentials" if credential_file(rel) else None)
    date = str(fm["date"]) if fm.get("date") else date_fallback
    return Doc(doc=rel, title=title, kind="wrote", date=date, chunks=chunks, private_reason=reason,
               meta={"format": "markdown", "tags": fm.get("tags") or []})


def _plain_doc(rel: str, text: str, title: str, date: str | None, private_dir: bool, fmt: str,
               kind: str = "wrote") -> Doc | None:
    chunks = [(f"{rel}#L{ln}", title, t) for ln, t in chunk_plain(text)]
    if not chunks:
        return None
    reason = ("inside a private/ folder" if private_dir else
              "file name says credentials" if credential_file(rel) else
              "private tag" if _INLINE_PRIVATE_TAG.search(text) else None)
    return Doc(doc=rel, title=title, kind=kind, date=date, chunks=chunks, private_reason=reason, meta={"format": fmt})


def _pdf_text(path: Path) -> tuple[str, str | None]:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    lines = []
    for page in reader.pages:
        lines.extend((page.extract_text() or "").splitlines())
    paras, cur = [], []
    for ln in (x.strip() for x in lines):
        if not ln:
            continue
        cur.append(ln)
        if ln.endswith((".", "!", "?", ":")):
            paras.append(" ".join(cur))
            cur = []
    if cur:
        paras.append(" ".join(cur))
    md = reader.metadata
    title = md.title if md and md.title else None
    return "\n\n".join(paras), title


def _docx_text(path: Path) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_FILE_BYTES:
            raise ValueError("document.xml too large")
        root = ElementTree.fromstring(z.read(info))
    paras = []
    for p in root.iter(f"{ns}p"):
        t = "".join(x.text or "" for x in p.iter(f"{ns}t")).strip()
        if t:
            paras.append(t)
    return "\n\n".join(paras)


class _HTMLText(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.title, self._in_title = [], 0, None, False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.out.append("\n\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self.out.append("\n\n")

    def handle_data(self, data):
        if self._in_title:
            self.title = (self.title or "") + data.strip()
            return
        if not self.skip:
            self.out.append(data)


def _html_text(raw: str) -> tuple[str, str | None]:
    p = _HTMLText()
    p.feed(raw)
    text = re.sub(r"[ \t]+", " ", "".join(p.out))
    text = re.sub(r"\n\s*\n\s*", "\n\n", text).strip()
    return text, p.title


def _csv_text(raw: str) -> str:
    rows = list(csv.reader(io.StringIO(raw)))
    if not rows:
        return ""
    header, lines = rows[0], []
    for r in rows[1:]:
        cells = [f"{h}: {v}" for h, v in zip(header, r) if v.strip()]
        if cells:
            lines.append("; ".join(cells))
    return "\n\n".join(lines) if lines else "; ".join(header)


def read_folder(root: str | Path, *, drive: bool = False) -> tuple[list[Doc], dict]:
    root = Path(root).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"folder not found: {root}")
    if root.is_symlink():
        raise ValueError("the folder itself is a symlink; give the real path")
    report = _new_report()
    docs: list[Doc] = []
    suffixes = NOTE_SUFFIXES | {".pdf"} | (DRIVE_EXTRA if drive else set())
    real_root = root.resolve()
    for path in _walk(root, report):
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        if suffix not in suffixes:
            report["not_read_by_suffix"][suffix or "(none)"] = report["not_read_by_suffix"].get(suffix or "(none)", 0) + 1
            continue
        try:
            if not path.resolve().is_relative_to(real_root):
                report["skipped_symlinks"] += 1
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                report["skipped_too_large"] += 1
                continue
            private_dir = private_dir_of(rel)
            date = _mdate(path)
            title = _humanize(path.stem)
            doc = None
            if suffix in (".md", ".markdown"):
                doc = _md_doc(rel, path.read_text("utf-8", errors="replace"), date, private_dir)
            elif suffix == ".txt":
                doc = _plain_doc(rel, wiki_links_to_text(path.read_text("utf-8", errors="replace")), title, date,
                                 private_dir, "text")
            elif suffix == ".pdf":
                text, t = _pdf_text(path)
                doc = _plain_doc(rel, text, t or title, date, private_dir, "pdf")
            elif suffix == ".docx":
                doc = _plain_doc(rel, _docx_text(path), title, date, private_dir, "docx")
            elif suffix in (".html", ".htm"):
                text, t = _html_text(path.read_text("utf-8", errors="replace"))
                doc = _plain_doc(rel, text, t or title, date, private_dir, "html")
            elif suffix == ".csv":
                doc = _plain_doc(rel, _csv_text(path.read_text("utf-8", errors="replace")), title, date,
                                 private_dir, "csv")
            if doc:
                docs.append(doc)
                report["files_read"] += 1
        except Exception as e:  # one unreadable file must not stop the whole ingest
            report["errors"].append(f"{rel}: {type(e).__name__}: {str(e)[:120]}")
    return docs, report


# ---------------------------------------------------------------- evidence-based connectors -> docs

def evidence_docs(evidence, *, doc_of=None, kind_map=None, private_reason=None) -> list[Doc]:
    """Turn connector Evidence into docs; long evidence text is cut into chunks on paragraphs."""
    docs = []
    for ev in evidence:
        kind = (kind_map or {}).get(ev.kind, ev.kind)
        doc_key = doc_of(ev) if doc_of else ev.locator
        pieces = chunk_plain(ev.text, MAX_CHUNK_CHARS)
        chunks = [(ev.locator if i == 0 else f"{ev.locator}~{i + 1}", ev.title, t) for i, (_, t) in enumerate(pieces)]
        if not chunks:
            continue
        meta = {k: v for k, v in (ev.meta or {}).items() if isinstance(v, (str, int, float, bool)) or v is None}
        meta["connector"] = ev.connector
        if ev.public:
            meta["public"] = True
        docs.append(Doc(doc=doc_key, title=ev.title, kind=kind, date=ev.date, chunks=chunks,
                        private_reason=private_reason, meta=meta))
    return docs


_SENT_END = re.compile(r"(?<=[.!?…])\s+")


def chat_kind(text: str) -> str | None:
    """The brain's own rule for one message of the person (F5; the card connector keeps its stricter rule):
    - fewer than MIN_WORDS words ("ok thanks")              -> skipped;
    - at least half of its sentences are questions          -> `asked`, answered or not (what the person wants to know);
    - WROTE_MIN_WORDS+ words and at most one question mark  -> `wrote` (a written explanation, as on the card);
    - any other statement                                   -> `note`.
    Why `note` and not `wrote` for a short statement: a few sentences typed into a chat are the owner's own words and
    quotable evidence, but weaker than a document the owner wrote and kept, so they rank below `wrote` and above
    `asked` in the confidence rule (docs/BRAIN.md)."""
    from ..connectors.chat_export import MIN_WORDS, WROTE_MIN_WORDS
    words = len(text.split())
    if words < MIN_WORDS:
        return None
    sents = [s for s in _SENT_END.split(text.strip()) if s.strip()]
    questions = sum(1 for s in sents if s.rstrip().endswith("?"))
    if sents and questions * 2 >= len(sents):
        return "asked"
    if words >= WROTE_MIN_WORDS and text.count("?") <= 1:
        return "wrote"
    return "note"


def read_chat_file(path: str | Path) -> list[Doc]:
    """Every message of the person with MIN_WORDS+ words (kind by `chat_kind`); assistant messages are never read
    as the person's knowledge. Locators and document keys are the card connector's (`<fmt>:<conv>#m<i>`)."""
    from ..connectors.chat_export import _chatgpt_turns, _claude_turns, detect_format
    data = json.loads(Path(path).read_text("utf-8"))
    fmt = detect_format(data)
    convs = data.get("conversations", data) if isinstance(data, dict) else data
    docs: list[Doc] = []
    for conv in convs:
        if fmt == "claude":
            cid, title, turns = conv.get("uuid", ""), conv.get("name") or "Untitled chat", _claude_turns(conv)
        else:
            cid = conv.get("conversation_id") or conv.get("id", "")
            title, turns = conv.get("title") or "Untitled chat", _chatgpt_turns(conv)
        for i, (role, text, date) in enumerate(turns):
            if role != "user":
                continue
            kind = chat_kind(text)
            if not kind:
                continue
            answered = any(r == "assistant" and t for r, t, _ in turns[i + 1:i + 2])
            loc = f"{fmt}:{cid}#m{i}"
            pieces = chunk_plain(text, MAX_CHUNK_CHARS)
            chunks = [(loc if j == 0 else f"{loc}~{j + 1}", title, t) for j, (_, t) in enumerate(pieces)]
            if chunks:
                docs.append(Doc(doc=f"{fmt}:{cid}", title=title, kind=kind, date=date, chunks=chunks, meta={
                    "format": fmt, "conversation": cid, "conversation_title": title, "message_index": i,
                    "answered": answered, "connector": "chat_export"}))
    return docs


def read_memory_export(path: str | Path) -> list[Doc]:
    from ..connectors.memory_export import MemoryExportConnector
    return evidence_docs(MemoryExportConnector().collect(str(path)))


# ---------------------------------------------------------------- Claude data export

WANTED = ("conversations.json", "projects.json", "memories.json", "users.json")


def _safe_member(name: str) -> bool:
    p = PurePosixPath(name.replace("\\", "/"))
    return not (p.is_absolute() or ".." in p.parts or re.match(r"^[A-Za-z]:", name))


def _export_files(src: Path, tmp: Path) -> dict[str, Path]:
    """Locate the export's JSON files (root or one folder deep). Zip members are copied into `tmp` only."""
    found: dict[str, Path] = {}
    if src.is_dir():
        for name in WANTED:
            for cand in [src / name, *sorted(src.glob(f"*/{name}"))]:
                if cand.is_file() and not cand.is_symlink():
                    found[name] = cand
                    break
        return found
    if not zipfile.is_zipfile(src):
        raise ValueError(f"{src} is neither a folder nor a zip archive")
    with zipfile.ZipFile(src) as z:
        bad = [i.filename for i in z.infolist() if not _safe_member(i.filename)]
        if bad:
            raise ValueError(f"refused: archive member names leave the archive (path traversal): {bad[:3]}")
        for info in z.infolist():
            base = PurePosixPath(info.filename).name
            depth = len(PurePosixPath(info.filename).parts)
            if base in WANTED and depth <= 2 and base not in found and not info.is_dir():
                if info.file_size > MAX_ZIP_MEMBER_BYTES:
                    raise ValueError(f"{info.filename} is larger than {MAX_ZIP_MEMBER_BYTES} bytes")
                out = tmp / base                       # flat name in our own temp folder, never the member path
                with z.open(info) as fh, open(out, "wb") as w:
                    w.write(fh.read(MAX_ZIP_MEMBER_BYTES + 1)[:MAX_ZIP_MEMBER_BYTES])
                found[base] = out
    return found


def _strings(obj, path=""):
    """(key_path, string) pairs of a JSON value, for tolerant reading of memories.json."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k in sorted(obj):
            yield from _strings(obj[k], f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _strings(v, f"{path}[{i}]")


def read_claude_export(src: str | Path) -> tuple[dict[str, list[Doc]], dict]:
    """-> ({source_suffix: docs}, report). Suffixes: chats, projects, memories."""
    src = Path(src).expanduser()
    out: dict[str, list[Doc]] = {}
    report = {"read": [], "not_read": []}
    with tempfile.TemporaryDirectory(prefix="cb-brain-export-") as td:
        files = _export_files(src, Path(td))
        if "conversations.json" in files:
            out["chats"] = read_chat_file(files["conversations.json"])
            report["read"].append("conversations.json")
        if "projects.json" in files:
            data = json.loads(files["projects.json"].read_text("utf-8"))
            docs = []
            for proj in data if isinstance(data, list) else []:
                pname = str(proj.get("name") or "Project")
                pid = str(proj.get("uuid") or pname)
                # field names checked against basic-memory's importer (AGPL, read as a format reference only):
                # project uuid, name, prompt_template, docs[uuid, filename, content, created_at], created_at
                for field in ("description", "prompt_template"):
                    if isinstance(proj.get(field), str) and proj[field].strip():
                        d = _plain_doc(f"{pid}/{field}", proj[field], f"Claude project: {pname}",
                                       (proj.get("created_at") or "")[:10] or None, False, "claude-project", "wrote")
                        if d:
                            docs.append(d)
                for doc in proj.get("docs") or []:
                    d = _plain_doc(f"{pid}/{doc.get('uuid') or doc.get('filename')}", str(doc.get("content") or ""),
                                   f"{pname} / {doc.get('filename') or 'doc'}",
                                   (doc.get("created_at") or "")[:10] or None, False, "claude-project-doc", "note")
                    if d:
                        docs.append(d)
            out["projects"] = docs
            report["read"].append("projects.json")
        if "memories.json" in files:
            data = json.loads(files["memories.json"].read_text("utf-8"))
            docs = []
            for key, s in _strings(data):
                if len(s.split()) < 5:
                    continue
                d = _plain_doc(f"memories/{key}", s, "Claude memory about the owner", None, False, "claude-memory",
                               "note")
                if d:
                    docs.append(d)
            out["memories"] = docs
            report["read"].append("memories.json (format assumed: any JSON; every text field of 5+ words)")
        if "users.json" in files:
            report["not_read"].append("users.json (account data: name, email; deliberately not stored)")
    if not out:
        raise ValueError("no conversations.json, projects.json or memories.json found in the export")
    report["not_read"].append("attachments and files inside conversations (only message text is read)")
    return out, report


# ---------------------------------------------------------------- persona corpora (fictional only)

def read_persona(sources_dir: str | Path) -> tuple[list[tuple[str, str, str, list[Doc], bool]], dict]:
    """-> [(source_name, type, path_label, docs, self_reported)], report. Reads CB/personas/<id>/sources/ as is."""
    s = Path(sources_dir)
    out = []
    report: dict = {}
    if (s / "notes").is_dir():
        docs, rep = read_folder(s / "notes")
        out.append(("notes", "notes", "notes/", docs, False))
        report["notes"] = rep
    for fname, name in (("claude_export.json", "claude"), ("chatgpt_export.json", "chatgpt")):
        if (s / "chats" / fname).is_file():
            out.append((name, "chat_export", f"chats/{fname}", read_chat_file(s / "chats" / fname), False))
    if (s / "memory_export.md").is_file():
        out.append(("memory", "memory_export", "memory_export.md", read_memory_export(s / "memory_export.md"), True))
    if (s / "github.json").is_file():
        from ..connectors.github import GitHubConnector
        out.append(("github", "github", "github.json (fixture)",
                    evidence_docs(GitHubConnector().collect(str(s / "github.json"))), False))
    if (s / "x_search.json").is_file():
        from ..connectors.x_grok import XGrokConnector
        out.append(("x", "x", "x_search.json (fixture)",
                    evidence_docs(XGrokConnector().collect(str(s / "x_search.json"))), False))
    if (s / "expertise_map").is_dir():
        from ..connectors.expertise_map import ExpertiseMapConnector
        out.append(("expertise-map", "expertise_map", "expertise_map/",
                    evidence_docs(ExpertiseMapConnector().collect(str(s / "expertise_map"))), False))
    return out, report
