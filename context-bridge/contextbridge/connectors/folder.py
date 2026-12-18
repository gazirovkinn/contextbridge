"""Folder connector: .md, .txt and .pdf files. A document is `wrote` evidence; frontmatter is read.

One Evidence per heading section (`## ...`) of a markdown/text file, one per PDF. Access hints travel in
`meta`: `cb_access` from frontmatter and `private_dir` when the file sits under a `private/` folder.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..evidence import parse_frontmatter
from .base import Evidence, make_evidence

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}


def _humanize(stem: str) -> str:
    return re.sub(r"[-_]+", " ", stem).strip().capitalize()


class FolderConnector:
    name = "folder"

    def collect(self, source: str, **opts) -> list[Evidence]:
        root = Path(source)
        if not root.is_dir():
            raise FileNotFoundError(f"folder not found: {source}")
        out: list[Evidence] = []
        root_real = root.resolve()
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            rel = path.relative_to(root)
            if any(part.startswith(".") for part in rel.parts):
                continue
            # finding 8: never follow a symlink (file or any directory on the way), and never read outside the folder
            if any((root.joinpath(*rel.parts[:i + 1])).is_symlink() for i in range(len(rel.parts))):
                continue
            if not path.resolve().is_relative_to(root_real):
                continue
            suffix = path.suffix.lower()
            private_dir = "private" in [p.lower() for p in rel.parts[:-1]]
            loc_base = f"{root.name}/{rel.as_posix()}"
            if suffix in TEXT_SUFFIXES:
                out.extend(self._markdown(path, loc_base, private_dir))
            elif suffix == ".pdf":
                ev = self._pdf(path, loc_base, private_dir)
                if ev:
                    out.append(ev)
        return out

    def _markdown(self, path: Path, loc_base: str, private_dir: bool) -> list[Evidence]:
        raw = path.read_text("utf-8")
        fm, body, start = parse_frontmatter(raw)
        lines = body.splitlines()
        h1 = None
        for ln in lines:
            if ln.startswith("# "):
                h1 = ln[2:].strip()
                break
        h1 = h1 or _humanize(path.stem)
        tags = fm.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        # split into sections at level-2 headings; the part before the first one is the preamble
        sections: list[tuple[str, int, list[str]]] = [("", start, [])]
        for i, ln in enumerate(lines):
            if ln.startswith("# ") and ln[2:].strip() == h1 and not sections[-1][2]:
                continue
            if ln.startswith("## "):
                sections.append((ln[3:].strip(), start + i, []))
            else:
                sections[-1][2].append(ln)
        out = []
        date = str(fm.get("date")) if fm.get("date") else None
        for idx, (heading, line_no, sec_lines) in enumerate(sections):
            text = "\n".join(sec_lines).strip()
            if not text and not heading:
                continue
            title = h1 if not heading else f"{h1} / {heading}"
            meta = {"file": loc_base, "h1": h1, "heading": heading, "section_index": idx,
                    "tags": [str(t).lower() for t in tags], "cb_access": fm.get("cb_access"),
                    "private_dir": private_dir, "format": "markdown"}
            out.append(make_evidence("folder", "wrote", f"{loc_base}#L{line_no}", title, text, date, False, meta))
        return out

    def _pdf(self, path: Path, loc_base: str, private_dir: bool) -> Evidence | None:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        lines = []
        for page in reader.pages:
            lines.extend((page.extract_text() or "").splitlines())
        lines = [ln.strip() for ln in lines if ln.strip()]
        if not lines:
            return None
        md = reader.metadata
        title = (md.title if md and md.title else None) or lines[0]
        date = None
        try:
            if md and md.creation_date:
                date = md.creation_date.date().isoformat()
        except Exception:   # malformed PDF dates are common; the date is optional
            date = None
        norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
        body_lines = lines[1:] if norm(lines[0]) in norm(title) or norm(title) in norm(lines[0]) else lines
        # join wrapped lines back into paragraphs: a line that ends a sentence ends a paragraph
        paras, cur = [], []
        for ln in body_lines:
            cur.append(ln)
            if ln.endswith((".", "!", "?", ":")) or ln.startswith(("http://", "https://")):
                paras.append(" ".join(cur))
                cur = []
        if cur:
            paras.append(" ".join(cur))
        text = "\n\n".join(paras)
        meta = {"file": loc_base, "h1": title, "heading": "", "section_index": 0, "tags": [],
                "cb_access": None, "private_dir": private_dir, "format": "pdf", "pages": len(reader.pages)}
        return make_evidence("folder", "wrote", f"{loc_base}#p1", title, text, date, False, meta)
