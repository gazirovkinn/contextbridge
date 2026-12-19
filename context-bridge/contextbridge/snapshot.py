"""`cb brain snapshot`: a company brain in one step (stage 0; docs/BRAIN_SNAPSHOT.md).

    snapshot(out, site="https://example.org", docs=["./shared"], file="company_brain.md")

Sources, any combination (at least one):
- `site`: the company's public website (connectors/website.py: same origin, robots.txt, page cap, delay, size cap);
  source `website`, type `website`: published by the owner, askable in rooms at once (privacy.PUBLISHED_TYPES);
- `docs`: folders of the company's documents, read by the existing Drive reader (`sources.read_folder(drive=True)`);
  in mode careful they wait for the owner's review like every folder;
- `file`: a company brain file written by the company's own assistant with docs/COMPANY_BRAIN_PROMPT.md, checked by
  `company_file.check`; source `company-file`, self-reported.
Everything else is the existing pipeline: `Brain.create` (kind company), `privacy.apply` before and after,
`Store.ingest` (privacy pass inside each ingest). The crawl report (what was read, what was left out and why) is written
next to the brain as `snapshot_report.json`. Building sends nothing anywhere except the HTTP requests of the crawl.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .brain import Brain
from .brain import company_file as cf
from .brain import privacy as pv
from .brain import sources as src
from .connectors import website as web

REPORT_NAME = "snapshot_report.json"


def owner_id_for(site: str | None, name: str | None) -> str:
    base = urlsplit(site if site and "://" in site else f"https://{site}").netloc if site else (name or "company")
    base = re.sub(r"^www\.", "", base.lower())
    oid = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:40]
    return oid or "company"


def snapshot(out, *, site: str | None = None, docs: list[str] | None = None, file: str | None = None,
             owner: str | None = None, name: str | None = None, mode: str | None = None,
             max_pages: int = web.DEFAULT_MAX_PAGES, delay: float = web.DEFAULT_DELAY,
             max_bytes: int = web.DEFAULT_MAX_BYTES, timeout: float = web.DEFAULT_TIMEOUT, fetch=None,
             sleep=None, progress=None) -> dict:
    """Build or refresh a company brain in `out`. -> {path, report, results, manifest, privacy}."""
    if not (site or docs or file):
        raise ValueError("give at least one of --site URL, --docs DIR, --file FILE")
    if mode is not None and mode not in pv.MODES:
        raise ValueError(f"mode must be one of {pv.MODES}")
    for d in docs or []:
        if not Path(d).expanduser().is_dir():
            raise FileNotFoundError(f"--docs: folder not found: {d}")
    file_text = None
    if file:
        fp = Path(file).expanduser()
        if not fp.is_file():
            raise FileNotFoundError(f"--file: not found: {file}")
        file_text = fp.read_text("utf-8", errors="replace")
        chk = cf.check(file_text)
        if not chk["ok"]:
            raise ValueError("--file does not pass `cb brain check`: " + "; ".join(chk["errors"][:5]))
    # crawl first: nothing is written when the site cannot be read at all
    pages, report = [], {}
    if site:
        kw = {"fetch": fetch} if fetch else {}
        if sleep is not None:
            kw["sleep"] = sleep
        pages, report = web.crawl(site, max_pages=max_pages, delay=delay, max_bytes=max_bytes, timeout=timeout,
                                  progress=progress, **kw)
        if not pages and not (docs or file):
            why = report.get("stopped") or "no page could be read"
            raise ValueError(f"nothing built: {why}; left out: "
                             + "; ".join(f"{x['url']} ({x['why']})" for x in report.get("left_out", [])[:5]))
    path = Path(out).expanduser()
    oid = owner or owner_id_for(site, name)
    Brain.create(path, oid, "company", name or (urlsplit(report.get("start", "")).netloc if site else oid))
    b = Brain.open(path)
    try:
        mode = mode or pv.mode_of(b) or pv.DEFAULT_MODE
        pv.apply(b, mode)
        results: list = []
        if site:
            wdocs, report = web.website_docs(pages, report)
            results.append(b.ingest("website", "website", f"website {report['origin']}", wdocs))
        if file_text is not None:
            results.append(b.ingest("company-file", "company_file", f"company brain file '{Path(file).name}'",
                                    cf.docs_of(file_text), self_reported=True))
        multi = len(docs or []) > 1
        for d in docs or []:
            ddocs, rep = src.read_folder(d, drive=True)
            r = b.ingest(f"docs-{Path(d).name}" if multi else "docs", "drive", f"documents folder '{Path(d).name}'",
                         ddocs)
            r["report"] = rep
            results.append(r)
        pv.apply(b, mode)
        if site:
            (path / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
        return {"path": str(path), "report": report, "results": results, "manifest": b.manifest,
                "privacy": pv.inventory(b), "items": items(b)}
    finally:
        b.close()


def items(b) -> list[dict]:
    """Every chunk of the brain with its title, its source and the page or file line it came from (owner view)."""
    rows = b.conn.execute("SELECT ref, source, doc, title, locator FROM chunks ORDER BY source, doc, seq").fetchall()
    return [{"ref": r["ref"], "source": r["source"], "title": r["title"], "from": r["locator"]} for r in rows]


def report_lines(res: dict) -> list[str]:
    """The crawl part of the summary: pages read, what was left out and why, sentences dropped as instructions."""
    rep = res.get("report") or {}
    if not rep:
        return []
    out = [f"Website {rep.get('origin')}: {rep.get('robots')}"]
    if rep.get("stopped"):
        out.append(f"  stopped: {rep['stopped']}")
    pages = rep.get("pages") or []
    out.append(f"  read {len(pages)} page(s) (cap {rep.get('max_pages')}, {rep.get('delay')} s between requests):")
    for p in pages:
        out.append(f"    {p['url']}  '{p['title'][:60]}'  {p['chunks']} chunk(s)" + ("  [cut at size cap]" if p.get("truncated") else ""))
    left = rep.get("left_out") or []
    if left:
        out.append(f"  left out {len(left)}:")
        for x in left[:40]:
            out.append(f"    {x['url']}  ({x['why']})")
        if len(left) > 40:
            out.append(f"    ... {len(left) - 40} more in {REPORT_NAME}")
    if rep.get("not_visited"):
        out.append(f"  not visited (page cap reached): {rep['not_visited']} link(s)")
    dropped = rep.get("dropped_sentences") or []
    if dropped:
        out.append(f"  dropped {len(dropped)} sentence(s) that read like instructions to an agent:")
        for d in dropped[:10]:
            out.append(f"    {d['url']}: \"{d['sentence'][:120]}\"")
    if rep.get("repeated_paragraphs"):
        out.append(f"  {rep['repeated_paragraphs']} paragraph(s) repeated from earlier pages (menus, banners) kept once")
    return out
