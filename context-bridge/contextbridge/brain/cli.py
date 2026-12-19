"""`cb brain ...` commands (DESIGN 19.1)."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from . import Brain, BrainError, default_brain_dir
from . import interview as iv
from . import privacy as pv
from . import sources as src

PROJECT_DIR = Path(__file__).resolve().parent.parent.parent
COMMANDS = ("build", "snapshot", "check", "review", "init", "ingest", "interview", "status", "private", "search", "ask", "get", "card",
            "serve")


def _out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _path(a) -> Path:
    if a.path:
        return Path(a.path).expanduser()
    if getattr(a, "owner", None):
        return default_brain_dir(a.owner)
    raise SystemExit("cb brain: --path DIR is required")


def status_table(man: dict) -> str:
    o = man.get("owner") or {}
    c = man.get("counts") or {}
    lines = [f"brain of {o.get('display_name')} ({o.get('id')}, {o.get('kind')})   schema {man.get('schema_version')}",
             f"built_at {man.get('built_at')}   sources {c.get('sources', 0)}   documents {c.get('documents', 0)}   "
             f"chunks {c.get('chunks', 0)}" + (f"   private chunks {c['private_chunks']}" if "private_chunks" in c else ""),
             ""]
    hdr = ("source", "kind", "docs", "chunks", "private", "first", "last", "from")
    rows = [hdr]
    for s in man.get("sources") or []:
        priv = "source" if s.get("private") else str(s.get("private_chunks", "-"))
        rows.append((s["name"], s["kind"], str(s["documents"]), str(s["chunks"]), priv, s.get("first_date") or "-",
                     s.get("last_date") or "-", (s.get("path_label") or "") + (" [self-reported]" if s.get("self_reported") else "")))
    w = [max(len(r[i]) for r in rows) for i in range(len(hdr))]
    for i, r in enumerate(rows):
        lines.append("  ".join(x.ljust(w[j]) for j, x in enumerate(r)).rstrip())
        if i == 0:
            lines.append("  ".join("-" * w[j] for j in range(len(hdr))))
    return "\n".join(lines)


def cmd_init(a) -> int:
    p = Brain.create(_path(a), a.owner, a.kind, a.name or a.owner)
    b = Brain.open(p)
    try:
        mode = pv.ensure_mode(b, a.mode)["mode"]     # FIX1 point 2: the step-by-step route has a mode from the start
    finally:
        b.close()
    print(f"brain ready at {p}   privacy mode: {mode}")
    return 0


def ingest_into(b: Brain, *, claude_export=None, memory_export=None, notes=None, drive=None, persona=None,
                name=None) -> list[dict]:
    results = []
    if claude_export:
        parts, rep = src.read_claude_export(claude_export)
        for suffix, docs in parts.items():
            sname = f"{name or 'claude'}-{suffix}" if suffix != "chats" else (name or "claude")
            r = b.ingest(sname, f"claude_export:{suffix}", f"Claude export ({Path(claude_export).name})", docs)
            results.append(r)
        results.append({"claude_export_report": rep})
    if memory_export:
        docs = src.read_memory_export(memory_export)
        results.append(b.ingest(name or "memory", "memory_export", Path(memory_export).name, docs, self_reported=True))
    for folder, is_drive in ((notes, False), (drive, True)):
        if folder:
            docs, rep = src.read_folder(folder, drive=is_drive)
            label = f"{'drive' if is_drive else 'notes'} folder '{Path(folder).name}'"
            r = b.ingest(name or ("drive" if is_drive else "notes"), "drive" if is_drive else "notes", label, docs)
            r["report"] = rep
            results.append(r)
    if persona:
        sdir = PROJECT_DIR / "personas" / persona / "sources"
        if not sdir.is_dir():
            raise BrainError(f"no persona corpus at personas/{persona}/sources")
        parts, rep = src.read_persona(sdir)
        for sname, stype, label, docs, selfrep in parts:
            r = b.ingest(sname, stype, f"persona {persona}: {label}", docs, self_reported=selfrep)
            if sname in rep:
                r["report"] = rep[sname]
            results.append(r)
    return results


def cmd_ingest(a) -> int:
    if not any([a.claude_export, a.memory_export, a.notes, a.drive, a.persona]):
        print("cb brain ingest: give one of --claude-export, --memory-export, --notes, --drive, --persona",
              file=sys.stderr)
        return 2
    b = Brain.open(_path(a))
    try:
        pv.ensure_mode(b)      # FIX1 point 2: a brain without a mode gets careful before anything is ingested
        res = ingest_into(b, claude_export=a.claude_export, memory_export=a.memory_export, notes=a.notes,
                          drive=a.drive, persona=a.persona, name=a.name)
        res.append({"privacy_pass": pv.refresh(b)})
        _out(res)
    finally:
        b.close()
    return 0


def cmd_interview(a) -> int:
    b = Brain.open(_path(a))
    try:
        if not a.list:
            pv.ensure_mode(b)
        if a.answers:
            _out(iv.save_answers(b, iv.load_answers_file(a.answers)))
            pv.refresh(b)
            return 0
        if a.list:
            _out([{"id": q, "question": t} for q, t in iv.questions_for(b.owner.get("kind"))])
            return 0
        while True:
            q = iv.next_question(b)
            if q is None:
                print("interview complete")
                return 0
            print(f"[{q['number']}/{q['of']}] {q['question']}  (empty line = skip, Ctrl-D = stop)")
            try:
                ans = input("> ").strip()
            except EOFError:
                return 0
            if not ans:
                print("skipped (ask again with: cb brain interview)")
                return 0
            iv.save_answers(b, {q["id"]: ans})
            pv.refresh(b)
    finally:
        b.close()


def cmd_status(a) -> int:
    b = Brain.open(_path(a), read_only=True)
    try:
        man = b.manifest
        if a.json:
            _out(man)
        else:
            print(status_table(man))
            print("\n" + privacy_lines(b, a.path or str(_path(a))))
    finally:
        b.close()
    return 0


def cmd_private(a) -> int:
    b = Brain.open(_path(a))
    try:
        if a.undo and a.ref and any(m["target"] == a.ref and pv.is_auto(m["reason"]) for m in b.marks()):
            # an automatic mark (special category / pending review) is lifted by a recorded release, not deleted
            _out(pv.release(b, ref=a.ref))
            return 0
        _out(b.set_private(source=a.source, ref=a.ref, doc=a.doc, undo=a.undo))
    finally:
        b.close()
    return 0


MODE_TEXT = {
    "all": "all (you gave permission for everything): everything is askable in rooms except your own marks and "
           "what the word detector flags as a special category, which stays private until you release it (a "
           "paraphrase without the detector's words is NOT caught: see docs/BRAIN.md)",
    "careful": "careful (the default): only what you wrote for this (interview, your edited memory-export answer, a company "
               "brain file) and your own public website pages are askable at once; chats, notes and Drive wait for "
               "your review",
}
GROUP_TEXT = {"owner": "your own marks (private/ folder, cb_access: private, never-share answer, cb brain private)",
              "special": "special categories (health, beliefs, money, children ...: private by default, GDPR art. 9)",
              "pending": "pending your review (mode careful)"}


def _q(p) -> str:
    s = str(p)
    return f'"{s}"' if (" " in s or not s) else s


def privacy_lines(b, path_label: str) -> str:
    inv = pv.inventory(b)
    P = _q(path_label)
    out = [f"privacy mode: {inv['privacy_mode'] or 'not set (everything askable except your own marks)'}",
           f"askable in rooms: {inv['chunks'] - inv['private']} of {inv['chunks']} chunks; private: {inv['private']}"]
    for g in ("owner", "special", "pending"):
        n = inv["by_group"][g]
        if n:
            extra = ""
            if g == "special":
                extra = "   " + ", ".join(f"{c} {k}" for c, k in inv["special_by_category"].items())
            out.append(f"  {n:4}  {GROUP_TEXT[g]}{extra}")
    if inv["auto_also_owner"]:
        out.append(f"        ({inv['auto_also_owner']} of the automatic ones are also under your own marks: a release "
                   f"does not open those)")
    rel = inv["releases"]
    if rel:
        out.append(f"releases by you: {len(rel)} (last: {rel[-1]['release']} at {rel[-1]['at']})")
    if inv["by_group"]["special"]:
        out.append(f"  see why:   cb brain review --path {P}")
        for c in inv["special_by_category"]:
            out.append(f"  release:   cb brain review --path {P} --release-category {c}")
    if inv["by_group"]["pending"]:
        out.append(f"  release:   cb brain review --path {P} --release SOURCE[:DOC_PREFIX]   "
                   f"(or --release-all-pending)")
    return "\n".join(out)


def build_summary(b, path_label: str, results: list[dict], interview_note: str) -> str:
    man = b.manifest
    o = man["owner"]
    P = _q(path_label)
    inv = pv.inventory(b)
    priv_by_src = Counter()
    for d in inv["documents"]:
        priv_by_src[d["source"]] += d["private"]
    lines = [f"Brain of {o['display_name']} ({o['id']}, {o['kind']}) in {path_label}",
             f"Mode: {MODE_TEXT[man.get('privacy_mode') or pv.DEFAULT_MODE]}", ""]
    rows = [("source", "from", "docs", "chunks", "dates", "in rooms")]
    for s in man["sources"]:
        dates = f"{s.get('first_date') or '?'} .. {s.get('last_date') or '?'}" if s.get("first_date") else "-"
        p = priv_by_src.get(s["name"], 0)
        rows.append((s["name"], s.get("path_label") or "", str(s["documents"]), str(s["chunks"]), dates,
                     f"{s['chunks'] - p} askable" + (f", {p} private" if p else "")))
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for i, r in enumerate(rows):
        lines.append("  " + "  ".join(x.ljust(w[j]) for j, x in enumerate(r)).rstrip())
    changed = [r for r in results if isinstance(r, dict) and "source" in r]
    if changed:
        lines.append("  this run: " + "; ".join(
            f"{r['source']} " + ("unchanged" if r.get("unchanged") else f"+{r['added']} -{r['removed']}")
            for r in changed))
    lines += ["", privacy_lines(b, path_label), "", interview_note, "",
              "Everything stays in this folder on this computer; building it sent nothing anywhere.", "Next:",
              f"  cb brain review --path {P}",
              "      what is private and why, and how to release it",
              f"  cb brain ask --path {P} \"...\"",
              "      ask your own brain (owner view, private included; add --room to see what a room would get)",
              f"  cb brain serve --path {P} --read-only",
              "      connect it to a room (read-only, private excluded)"]
    return "\n".join(lines)


def _check_inputs(a) -> None:
    """Every path is checked before the first byte is written (FIX1 point 1: a typo aborts before anything)."""
    for flag, val, want_dir in (("--claude-export", a.claude_export, None), ("--memory-export", a.memory_export, False),
                                ("--answers", a.answers, False)):
        if val and not Path(val).expanduser().exists():
            raise FileNotFoundError(f"{flag}: not found: {val}")
    for flag, vals in (("--notes", a.notes), ("--drive", a.drive)):
        for v in vals or []:
            if not Path(v).expanduser().is_dir():
                raise FileNotFoundError(f"{flag}: folder not found: {v}")


def cmd_build(a) -> int:
    path = _path(a)
    if a.mode is not None and a.mode not in pv.MODES:
        raise ValueError(f"--mode must be one of {pv.MODES}")
    _check_inputs(a)
    Brain.create(path, a.owner, a.kind, a.name or a.owner)
    b = Brain.open(path)
    try:
        mode = a.mode or pv.mode_of(b) or pv.DEFAULT_MODE
        # FIX1 point 1: the mode is stored and the existing chunks are classified BEFORE the first ingest; every
        # ingest then classifies its own chunks inside its transaction (Store.ingest), so a build that stops half-way
        # leaves nothing askable that the finished build would keep private
        pv.apply(b, mode)
        results: list = []
        multi_notes, multi_drive = len(a.notes or []) > 1, len(a.drive or []) > 1
        if a.claude_export:
            results += ingest_into(b, claude_export=a.claude_export)
        if a.memory_export:
            results += ingest_into(b, memory_export=a.memory_export)
        for folder in a.notes or []:
            results += ingest_into(b, notes=folder, name=f"notes-{Path(folder).name}" if multi_notes else None)
        for folder in a.drive or []:
            results += ingest_into(b, drive=folder, name=f"drive-{Path(folder).name}" if multi_drive else None)
        if a.persona:
            results += ingest_into(b, persona=a.persona)
        if a.answers:
            results.append(iv.save_answers(b, iv.load_answers_file(a.answers)))
        pv.apply(b, mode)
        done = iv.answered_ids(b)
        qs = iv.questions_for(b.owner.get("kind"))
        P = _q(a.path or path)
        note = f"Interview: {sum(1 for q, _ in qs if q in done)} of {len(qs)} questions answered."
        if len(done) < len(qs):
            note += (f" Answer the rest: cb brain interview --path {P}   (one at a time in the terminal), or write "
                     f"them to a file with one '## <id>' heading each (ids: cb brain interview --path {P} --list) "
                     f"and run the build again with --answers FILE.")
        if a.json:
            _out({"path": str(path), "manifest": b.manifest, "privacy": pv.inventory(b), "results": results})
        else:
            print(build_summary(b, str(a.path or path), results, note))
    finally:
        b.close()
    return 0


def cmd_snapshot(a) -> int:
    from .. import snapshot as sn
    progress = None if a.json else (lambda url, status: print(f"  read {status} {url}", file=sys.stderr))
    res = sn.snapshot(a.out, site=a.site, docs=a.docs, file=a.file, owner=a.owner, name=a.name, mode=a.mode,
                      max_pages=a.max_pages, delay=a.delay, max_bytes=a.max_page_kb * 1024, progress=progress)
    if a.json:
        _out(res)
        return 0
    b = Brain.open(Path(res["path"]))
    try:
        done = iv.answered_ids(b)
        qs = iv.questions_for("company")
        P = _q(a.out)
        note = (f"Interview: {sum(1 for q, _ in qs if q in done)} of {len(qs)} company questions answered. The website "
                f"rarely says what the company is looking for; answer: cb brain interview --path {P}")
        lines = sn.report_lines(res)
        if res.get("items"):
            lines += ["", f"Brain items ({len(res['items'])}), each with the page or line it came from:"]
            for it in res["items"][:60]:
                lines.append(f"  [{it['source']}] {it['title'][:70]}  <- {it['from']}")
            if len(res["items"]) > 60:
                lines.append(f"  ... {len(res['items']) - 60} more (cb brain status --path {P})")
        print("\n".join(lines + [""]))
        print(build_summary(b, str(a.out), res["results"], note))
        if res.get("report"):
            print(f"Crawl report: {Path(res['path']) / sn.REPORT_NAME}")
    finally:
        b.close()
    return 0


def cmd_check(a) -> int:
    from . import company_file as cf
    text = Path(a.file).expanduser().read_text("utf-8", errors="replace")
    res = cf.check(text)
    if a.json:
        _out(res)
        return 0 if res["ok"] else 1
    print(("OK" if res["ok"] else "NOT OK") + f": {a.file}   company: {res['company'] or '-'}   facts: {res['facts']}   "
          + ", ".join(f"{k} {v}" for k, v in res["sections"].items()))
    for e in res["errors"]:
        print(f"  error:   {e}")
    for w in res["warnings"]:
        print(f"  warning: {w}")
    if res["left_out"]:
        print("  left out on purpose (not stored): " + "; ".join(res["left_out"][:10]))
    if res["ok"]:
        print(f"next: cb brain snapshot --file {_q(a.file)} --out DIR   (add --site URL to read the website too)")
    return 0 if res["ok"] else 1


def cmd_review(a) -> int:
    path = _path(a)
    releasing = any([a.release, a.release_ref, a.release_category, a.release_all_pending])
    b = Brain.open(path, read_only=not releasing)
    try:
        if releasing:
            res = pv.release(b, source_doc=a.release, ref=a.release_ref, category=a.release_category,
                             all_pending=a.release_all_pending or False)
            if a.json:
                _out(res)
                return 0
            print(f"released: {res['release']}   chunks now askable in rooms: {res['chunks_now_askable']}   "
                  f"still private: {res['private_chunks_now']}")
            for n in res["note"]:
                print(f"  note: {n}")
            print("  recorded in brain.json (releases); cb brain status shows it.")
            return 0
        inv = pv.inventory(b)
        if a.json:
            _out(inv)
            return 0
        print(privacy_lines(b, str(a.path or path)))
        if not inv["documents"]:
            print("\nnothing is private.")
            return 0
        print("\nprivate, per source and document (titles and counts only):")
        cur = None
        for d in sorted(inv["documents"], key=lambda d: (d["source"], d["doc"])):
            if d["source"] != cur:
                cur = d["source"]
                print(f"  [{cur}]")
            why = ", ".join(f"{k} {v}" for k, v in d["reasons"].items())
            print(f"    {d['doc'][:60]:60}  {d['private']}/{d['chunks']} private   {why}")
            if d["refs"] and len(d["refs"]) <= 3:
                print(f"      refs: {' '.join(d['refs'])}")
        P = _q(a.path or path)
        print(f"\nrelease (your explicit decision; recorded in brain.json):\n"
              f"  cb brain review --path {P} --release-category KIND     a whole special category\n"
              f"  cb brain review --path {P} --release-ref REF           one chunk\n"
              f"  cb brain review --path {P} --release SOURCE[:DOC]      pending review of a source or documents\n"
              f"  cb brain review --path {P} --release-all-pending\n"
              f"your own marks: cb brain private --path {P} --source NAME [--doc PREFIX] --undo")
    finally:
        b.close()
    return 0


def _open_query(a) -> Brain:
    from ..backends import get_backend
    backend = get_backend(a.backend, **({"model": a.model} if a.model else {}))
    return Brain.open(_path(a), read_only=True, room_mode=a.room, backend=backend)


def cmd_query(cmd: str, a) -> int:
    b = _open_query(a)
    try:
        if cmd == "search":
            _out(b.search(a.query, a.k))
        elif cmd == "ask":
            _out(b.ask(a.question, k=a.k))
        elif cmd == "get":
            r = b.get(a.ref)
            _out(r)
            return 0 if r else 1
        else:
            _out(b.card_for_task(a.goal, a.template))
    finally:
        b.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cb brain", description="the local second brain")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, help_):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--path", default=None, help="brain folder (default ~/ContextBridge/brain/<owner>)")
        return p

    p = add("build", "one command: create or refresh the brain from every source given, privacy pass, summary")
    p.add_argument("--owner", required=True)
    p.add_argument("--name", default=None, help="display name")
    p.add_argument("--kind", choices=["person", "company"], default="person")
    p.add_argument("--mode", choices=list(pv.MODES), default=None,
                   help="careful = chats, notes, Drive wait for review (default for a new brain) | all = permission "
                        "for everything except your own marks and detected special categories")
    p.add_argument("--claude-export", default=None, metavar="ZIP|DIR")
    p.add_argument("--memory-export", default=None, metavar="FILE")
    p.add_argument("--notes", action="append", default=None, metavar="DIR", help="repeatable")
    p.add_argument("--drive", action="append", default=None, metavar="DIR", help="repeatable (a shared drive for a company)")
    p.add_argument("--answers", default=None, metavar="FILE", help="interview answers (JSON or '## id' markdown)")
    p.add_argument("--persona", default=None, metavar="ID", help=argparse.SUPPRESS)   # fictional demo corpus
    p.add_argument("--json", action="store_true")
    p = sub.add_parser(
        "snapshot", help="a company brain in one step: read the public website (and documents, or a company brain "
                         "file) into a brain",
        description="Build or refresh a company brain in one step. Reads the company's public website (same site "
                    "only, robots.txt obeyed, page cap, polite delay, size cap per page, binary files skipped), "
                    "optionally a folder of its documents and a company brain file written with "
                    "docs/COMPANY_BRAIN_PROMPT.md. Website text is untrusted: sentences that read like instructions to "
                    "an agent are dropped and listed; the privacy pass runs as for every source. Every brain item "
                    "records the page it came from. The brain stays in --out on this computer.")
    p.add_argument("--site", default=None, metavar="URL", help="the company's public website (start page)")
    p.add_argument("--docs", action="append", default=None, metavar="DIR",
                   help="a folder of company documents (repeatable; in mode careful they wait for your review)")
    p.add_argument("--file", default=None, metavar="FILE",
                   help="a company brain file from docs/COMPANY_BRAIN_PROMPT.md (checked first)")
    p.add_argument("--out", required=True, metavar="DIR", help="brain folder (created if missing)")
    p.add_argument("--owner", default=None, help="owner id (default: from the site's host name)")
    p.add_argument("--name", default=None, help="display name of the company (default: the host name)")
    p.add_argument("--mode", choices=list(pv.MODES), default=None,
                   help="careful (default) = website pages and the brain file askable, documents wait for review | "
                        "all = everything askable except special categories")
    p.add_argument("--max-pages", type=int, default=25, metavar="N", help="page cap (default 25)")
    p.add_argument("--delay", type=float, default=1.0, metavar="SECONDS",
                   help="pause between requests (default 1.0; a robots.txt Crawl-delay raises it)")
    p.add_argument("--max-page-kb", type=int, default=1024, metavar="KB",
                   help="size cap per page; a longer page is cut (default 1024)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("check", help="check a company brain file (docs/COMPANY_BRAIN_PROMPT.md) against the format")
    p.add_argument("file", metavar="FILE")
    p.add_argument("--json", action="store_true")
    p = add("review", "what is private and why; release it (the owner's explicit command, never a room's)")
    p.add_argument("--json", action="store_true")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--release", default=None, metavar="SOURCE[:DOC_PREFIX]")
    g.add_argument("--release-ref", default=None, metavar="REF")
    g.add_argument("--release-category", default=None, metavar="KIND")
    g.add_argument("--release-all-pending", action="store_true")
    p = add("init", "create an empty brain")
    p.add_argument("--owner", required=True)
    p.add_argument("--mode", choices=list(pv.MODES), default=None,
                   help="privacy mode (default careful; ingest and interview use the stored mode)")
    p.add_argument("--kind", choices=["person", "company"], default="person")
    p.add_argument("--name", default=None, help="display name")
    p = add("ingest", "add a source (replaces a source of the same name)")
    p.add_argument("--claude-export", default=None, metavar="ZIP|DIR")
    p.add_argument("--memory-export", default=None, metavar="FILE")
    p.add_argument("--notes", default=None, metavar="DIR")
    p.add_argument("--drive", default=None, metavar="DIR")
    p.add_argument("--persona", default=None, metavar="ID", help="fictional persona corpus personas/<id>/sources")
    p.add_argument("--name", default=None, help="source name (default by type)")
    p = add("interview", "answer the fixed interview questions")
    p.add_argument("--answers", default=None, metavar="FILE", help="JSON {id: answer} or markdown with '## id'")
    p.add_argument("--list", action="store_true", help="print the questions with their ids")
    p = add("status", "print the manifest as a table")
    p.add_argument("--json", action="store_true")
    p = add("private", "mark a source, a document or a chunk private (excluded in room mode)")
    p.add_argument("--source", default=None)
    p.add_argument("--doc", default=None, help="with --source: document path prefix, e.g. private/")
    p.add_argument("--ref", default=None)
    p.add_argument("--undo", action="store_true")
    for name in ("search", "ask", "get", "card"):
        p = add(name, f"{name} (JSON out)")
        p.add_argument("--room", action="store_true", help="room mode: read-only, private chunks excluded "
                                                            "(without it: the owner's own view, private included)")
        p.add_argument("--backend", default="mock", help="mock | claude-cli")
        p.add_argument("--model", default=None)
        if name == "search":
            p.add_argument("query")
            p.add_argument("-k", type=int, default=8)
        elif name == "ask":
            p.add_argument("question")
            p.add_argument("-k", type=int, default=8)
        elif name == "get":
            p.add_argument("ref")
        else:
            p.add_argument("goal")
            p.add_argument("--template", default="open",
                           choices=["teammate_match", "shortlist", "service_fit", "open"])
    p = add("serve", "local MCP server contextbridge-brain over stdio")
    p.add_argument("--read-only", action="store_true", help="room mode: only brain_search/ask/get/card_for_task")
    p.add_argument("--owner-view", action="store_true",
                   help="the owner's own read-only view (private included); never connect this for a room")
    p.add_argument("--backend", default="mock")
    p.add_argument("--model", default=None)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "build":
            return cmd_build(a)
        if a.cmd == "snapshot":
            return cmd_snapshot(a)
        if a.cmd == "check":
            return cmd_check(a)
        if a.cmd == "review":
            return cmd_review(a)
        if a.cmd == "init":
            return cmd_init(a)
        if a.cmd == "ingest":
            return cmd_ingest(a)
        if a.cmd == "interview":
            return cmd_interview(a)
        if a.cmd == "status":
            return cmd_status(a)
        if a.cmd == "private":
            return cmd_private(a)
        if a.cmd in ("search", "ask", "get", "card"):
            return cmd_query(a.cmd, a)
        if a.cmd == "serve":
            from .server import main as serve_main
            return serve_main(a)
    except (BrainError, ValueError, FileNotFoundError) as e:
        print(f"cb brain {a.cmd}: {e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
