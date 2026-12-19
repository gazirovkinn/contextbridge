"""Website reader for the brain snapshot (stage 0; docs/BRAIN_SNAPSHOT.md). Standard library only.

It lives in connectors/, not in brain/: the brain package itself never imports a network module
(tests/brain/test_f2_product.py); only this reader, called by `cb brain snapshot --site`, makes HTTP requests.

    pages, report = crawl("https://example.org", max_pages=25, delay=1.0)
    docs, report = website_docs(pages, report)        # -> Store.ingest("website", "website", ...)

Crawl rules
- same origin only (scheme, host and port of the start URL); a redirect that leaves the origin is not read;
- robots.txt is obeyed (our user agent, then `*`); a robots.txt that answers 401/403, 5xx or not at all stops the crawl
  (nothing is read); a missing robots.txt (404) allows everything, as the robots.txt standard says;
  a Crawl-delay in robots.txt raises the delay (at most MAX_DELAY seconds);
- at most `max_pages` page requests (default 25; robots.txt not counted), `delay` seconds between requests (default 1.0);
- at most `max_bytes` per page (default 1 MB): a longer page is cut there and marked `truncated`;
- only text/html, application/xhtml+xml and text/plain are read; binary files (PDF, images, archives, fonts ...) are
  skipped by suffix before any request and by Content-Type after it.

Website text is untrusted
- script, style, template, svg, iframe, nav and footer, and elements marked hidden (`hidden`, `aria-hidden="true"`,
  inline `display:none` / `visibility:hidden`) are not read: text a visitor does not see does not enter the brain;
- every sentence goes through `injection.sanitize_sentences`: a sentence that reads like an instruction to an agent is
  dropped and listed in the report (what was left out); the privacy pass of the brain (special categories, contacts)
  runs on what is left, inside the same ingest as every other source;
- a paragraph seen on an earlier page (menus, cookie banners, footers) is kept once only.

Every chunk records the page it came from: the document key is the page URL, the locator is `<url>#L<line>`, and
`meta.url` holds the URL as fetched.
"""
from __future__ import annotations

import hashlib
import re
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from ..brain.store import Doc
from ..brain.text import chunk_markdown
from ..injection import sanitize_sentences

USER_AGENT = "ContextBridge-brain-snapshot/0.1"
DEFAULT_MAX_PAGES = 25
DEFAULT_DELAY = 1.0
DEFAULT_MAX_BYTES = 1024 * 1024
DEFAULT_TIMEOUT = 15.0
MAX_DELAY = 10.0
MAX_PAGES_LIMIT = 500
ROBOTS_MAX_BYTES = 512 * 1024
TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
BINARY_SUFFIXES = {
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp", ".tif", ".tiff", ".avif", ".heic",
    ".zip", ".gz", ".tgz", ".tar", ".rar", ".7z", ".bz2", ".xz", ".mp3", ".wav", ".ogg", ".m4a", ".mp4", ".mov",
    ".avi", ".webm", ".mkv", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".css", ".js", ".mjs", ".map", ".json",
    ".xml", ".rss", ".atom", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".exe",
    ".dmg", ".iso", ".apk", ".bin", ".csv", ".ics", ".vcf", ".epub",
}
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "iframe", "nav", "footer", "canvas", "object",
             "select", "button"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
BLOCK_TAGS = {"p", "div", "section", "article", "main", "header", "aside", "ul", "ol", "li", "table", "tr", "td", "th",
              "dl", "dt", "dd", "blockquote", "pre", "address", "figure", "figcaption", "form", "fieldset", "details",
              "summary"}
INLINE_SPACED = {"span", "a", "time", "label", "small", "strong", "b", "em", "i", "code", "sup", "sub", "abbr", "mark"}
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


class CrawlError(RuntimeError):
    pass


@dataclass
class Page:
    url: str
    title: str
    text: str                      # markdown-like: '# h1', '## h2', paragraphs separated by blank lines
    truncated: bool = False
    last_modified: str | None = None
    links: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- HTML to text

class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.buf: list[str] = []
        self.links: list[str] = []
        self.title = ""
        self._in_title = False
        self._skip_tag: str | None = None
        self._skip_level = 0
        self._heading: int | None = None

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        text = re.sub(r" ([.,;:!?)])", r"\1", re.sub(r"\( ", "(", text))
        self.buf = []
        if not text:
            return
        if self._heading:
            self.lines += ["", "#" * self._heading + " " + text, ""]
        else:
            self.lines += [text, ""]

    @staticmethod
    def _hidden(attrs: dict) -> bool:
        return ("hidden" in attrs or (attrs.get("aria-hidden") or "").strip().lower() == "true"
                or bool(_HIDDEN_STYLE.search(attrs.get("style") or "")))

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "a" and a.get("href") and self._skip_tag in (None, "nav", "footer"):
            self.links.append(a["href"])       # menus are not read as text, but their links are followed
        if self._skip_tag:
            if tag == self._skip_tag and tag not in VOID_TAGS:
                self._skip_level += 1
            return
        if tag == "title":
            self._in_title = True
            return
        if tag in VOID_TAGS:
            if tag == "br":
                self.buf.append("\n")
            return
        if tag in SKIP_TAGS or self._hidden(a):
            self._skip_tag, self._skip_level = tag, 1
            return
        if tag in HEADINGS:
            self._flush()
            self._heading = HEADINGS[tag]
        elif tag in BLOCK_TAGS:
            self._flush()
        elif tag in INLINE_SPACED:
            self.buf.append(" ")         # "<span>90 minutes</span><span>Workshop</span>" must not read "minutesWorkshop"

    def handle_endtag(self, tag):
        if self._skip_tag:
            if tag == self._skip_tag:
                self._skip_level -= 1
                if self._skip_level <= 0:
                    self._skip_tag, self._skip_level = None, 0
            return
        if tag == "title":
            self._in_title = False
            return
        if tag in HEADINGS:
            self._flush()
            self._heading = None
        elif tag in BLOCK_TAGS:
            self._flush()
        elif tag in INLINE_SPACED:
            self.buf.append(" ")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if not self._skip_tag:
            self.buf.append(data)

    def result(self) -> str:
        self._flush()
        text = "\n".join(self.lines)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def html_to_text(raw: str) -> tuple[str, str, list[str]]:
    """-> (markdown-like text, <title>, raw hrefs). Hidden and non-content elements are left out."""
    p = _PageParser()
    try:
        p.feed(raw)
        p.close()
    except Exception:  # noqa: BLE001 - broken HTML: keep what was parsed
        pass
    return p.result(), re.sub(r"\s+", " ", p.title).strip(), p.links


# ---------------------------------------------------------------- URLs and fetching

def normalize_url(url: str) -> str:
    url, _ = urldefrag(url.strip())
    s = urlsplit(url)
    path = s.path or "/"
    return urlunsplit((s.scheme.lower(), s.netloc.lower(), path, s.query, ""))


def origin_of(url: str) -> tuple[str, str]:
    s = urlsplit(url)
    return s.scheme.lower(), s.netloc.lower()


def _suffix(url: str) -> str:
    path = urlsplit(url).path
    last = path.rsplit("/", 1)[-1]
    return ("." + last.rsplit(".", 1)[-1].lower()) if "." in last else ""


@dataclass
class Response:
    status: int
    url: str
    content_type: str
    body: bytes
    truncated: bool = False
    charset: str | None = None
    last_modified: str | None = None


def http_fetch(url: str, max_bytes: int, timeout: float, *, text_only: bool = True) -> Response:
    """GET with our user agent. Reads at most max_bytes (+1 to detect a cut). A non-text Content-Type is not read
    when text_only. Errors: HTTP errors come back as a Response with the status; network errors raise CrawlError."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - http(s) only, checked by caller
            ctype = (r.headers.get_content_type() or "").lower()
            final = r.geturl()
            lm = r.headers.get("Last-Modified")
            if text_only and ctype not in TEXT_TYPES:
                return Response(r.status, final, ctype, b"", False, None, lm)
            body = r.read(max_bytes + 1)
            return Response(r.status, final, ctype, body[:max_bytes], len(body) > max_bytes,
                            r.headers.get_content_charset(), lm)
    except urllib.error.HTTPError as e:
        return Response(e.code, url, "", b"")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise CrawlError(f"{type(e).__name__}: {str(e)[:160]}") from None


def _lm_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(value).date().isoformat()
    except Exception:  # noqa: BLE001
        return None


def read_robots(start: str, fetch=http_fetch, timeout: float = DEFAULT_TIMEOUT) -> tuple[RobotFileParser, str, bool]:
    """-> (parser, what happened in words, crawl allowed at all)."""
    scheme, netloc = origin_of(start)
    url = f"{scheme}://{netloc}/robots.txt"
    rp = RobotFileParser(url)
    try:
        r = fetch(url, ROBOTS_MAX_BYTES, timeout, text_only=False)
    except CrawlError as e:
        return rp, f"robots.txt could not be fetched ({e}); nothing was read", False
    if r.status in (401, 403):
        return rp, f"robots.txt answered {r.status}; nothing was read", False
    if r.status >= 500:
        return rp, f"robots.txt answered {r.status}; nothing was read", False
    if r.status >= 400:
        rp.parse([])
        return rp, f"no robots.txt ({r.status}): every page allowed", True
    lines = r.body.decode(r.charset or "utf-8", errors="replace").splitlines()
    rp.parse(lines)
    rules = sum(1 for ln in lines if ln.strip().lower().startswith("disallow:") and ln.split(":", 1)[1].strip())
    return rp, f"robots.txt read: {rules} disallow rule(s)", True


def crawl(start: str, *, max_pages: int = DEFAULT_MAX_PAGES, delay: float = DEFAULT_DELAY,
          max_bytes: int = DEFAULT_MAX_BYTES, timeout: float = DEFAULT_TIMEOUT, fetch=http_fetch,
          sleep=time.sleep, progress=None) -> tuple[list[Page], dict]:
    """Breadth-first crawl of one origin from `start`. -> (pages, report). Deterministic order for a fixed site."""
    start = normalize_url(start if "://" in start else "https://" + start)
    scheme, netloc = origin_of(start)
    if scheme not in ("http", "https") or not netloc:
        raise ValueError(f"not an http(s) URL: {start}")
    max_pages = max(1, min(int(max_pages), MAX_PAGES_LIMIT))
    delay = max(0.0, float(delay))
    report: dict = {"start": start, "origin": f"{scheme}://{netloc}", "max_pages": max_pages, "delay": delay,
                    "max_bytes": max_bytes, "user_agent": USER_AGENT, "robots": "", "pages": [], "left_out": [],
                    "not_visited": 0}
    rp, robots_note, allowed = read_robots(start, fetch, timeout)
    report["robots"] = robots_note
    if not allowed:
        report["stopped"] = robots_note
        return [], report
    cd = rp.crawl_delay(USER_AGENT)
    if cd:
        try:
            delay = min(MAX_DELAY, max(delay, float(cd)))
            report["delay"] = delay
        except (TypeError, ValueError):
            pass
    queue, seen, pages, hashes = deque([start]), {start}, [], set()
    requests = 1          # robots.txt
    while queue and requests - 1 < max_pages:          # the cap counts every page request, read or not
        url = queue.popleft()
        if not rp.can_fetch(USER_AGENT, url):
            report["left_out"].append({"url": url, "why": "robots.txt disallows it"})
            continue
        if delay and requests:
            sleep(delay)
        requests += 1
        try:
            r = fetch(url, max_bytes, timeout)
        except CrawlError as e:
            report["left_out"].append({"url": url, "why": f"not reachable ({e})"})
            continue
        if progress:
            progress(url, r.status)
        if r.status >= 400:
            report["left_out"].append({"url": url, "why": f"HTTP {r.status}"})
            continue
        final = normalize_url(r.url)
        if origin_of(final) != (scheme, netloc):
            report["left_out"].append({"url": url, "why": f"redirects to another site ({report_url(final)})"})
            continue
        if final != url:
            if final in seen and final != start:
                continue
            seen.add(final)
            if not rp.can_fetch(USER_AGENT, final):
                report["left_out"].append({"url": final, "why": "robots.txt disallows it"})
                continue
        if r.content_type not in TEXT_TYPES:
            report["left_out"].append({"url": final, "why": f"not a text page ({r.content_type or 'no type'})"})
            continue
        raw = r.body.decode(r.charset or "utf-8", errors="replace")
        digest = hashlib.sha256(r.body).hexdigest()
        if digest in hashes:
            report["left_out"].append({"url": final, "why": "same content as a page already read"})
            continue
        hashes.add(digest)
        if r.content_type == "text/plain":
            text, title, hrefs = raw.strip(), "", []
        else:
            text, title, hrefs = html_to_text(raw)
        page = Page(url=final, title=title, text=text, truncated=r.truncated,
                    last_modified=_lm_date(r.last_modified))
        for href in hrefs:
            h = href.strip()
            if not h or h.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
                continue
            nxt = normalize_url(urljoin(final, h))
            if origin_of(nxt) != (scheme, netloc):
                continue
            page.links.append(nxt)
            if nxt in seen:
                continue
            seen.add(nxt)
            if _suffix(nxt) in BINARY_SUFFIXES:
                report["left_out"].append({"url": nxt, "why": f"binary or non-page file ({_suffix(nxt)}), not fetched"})
                continue
            queue.append(nxt)
        pages.append(page)
    report["not_visited"] = len(queue)
    return pages, report


def report_url(url: str) -> str:
    return url[:200]


# ---------------------------------------------------------------- pages to brain documents

def _page_title(page: Page) -> str:
    m = re.search(r"(?m)^# (.+)$", page.text)
    t = page.title or (m.group(1) if m else "")
    t = re.sub(r"\s+", " ", t).strip()
    return (t or urlsplit(page.url).path or page.url)[:200]


def website_docs(pages: list[Page], report: dict | None = None) -> tuple[list[Doc], dict]:
    """Pages -> brain documents (one per page, kind `wrote`: text the company published). Instruction-like sentences
    are dropped (listed in report['dropped_sentences']); paragraphs already seen on an earlier page are dropped
    (counted in report['repeated_paragraphs'])."""
    report = report if report is not None else {}
    report.setdefault("dropped_sentences", [])
    report["repeated_paragraphs"] = 0
    seen_paras: set[str] = set()
    docs: list[Doc] = []
    for page in pages:
        title = _page_title(page)
        title_clean, t_removed = sanitize_sentences(title)
        for s in t_removed:
            report["dropped_sentences"].append({"url": page.url, "sentence": s[:300]})
        title = title_clean or urlsplit(page.url).path or page.url
        kept: list[str] = []
        for para in re.split(r"\n\s*\n", page.text):
            para = para.strip()
            if not para:
                continue
            key = re.sub(r"\s+", " ", para).lower()
            if not para.startswith("#"):
                if key in seen_paras:
                    report["repeated_paragraphs"] += 1
                    continue
                seen_paras.add(key)
            prefix = ""
            m = re.match(r"^(#{1,6} )(.*)$", para, re.S)
            if m:
                prefix, para = m.group(1), m.group(2)
            clean, removed = sanitize_sentences(para)
            for s in removed:
                report["dropped_sentences"].append({"url": page.url, "sentence": s[:300]})
            if clean.strip():
                kept.append(prefix + clean.strip())
        body = "\n\n".join(kept)
        chunks = []
        for heading, line_no, text in chunk_markdown(body):
            text = re.sub(r"^#{1,6} .*\n*", "", text).strip() if text.startswith("#") else text.strip()
            if not text:
                continue
            chunks.append((f"{page.url}#L{line_no}", f"{title} / {heading}" if heading else title, text))
        entry = {"url": page.url, "title": title, "chunks": len(chunks), "chars": len(body),
                 "truncated": page.truncated}
        report.setdefault("pages", [])
        for p in report["pages"]:
            if p.get("url") == page.url:
                p.update(entry)
                break
        else:
            report["pages"].append(entry)
        if not chunks:
            why = ("no text in the HTML (the page is probably built by JavaScript in the browser; not run here)"
                   if not page.text.strip() else "no text left after filtering (repeated or instruction-like)")
            report.setdefault("left_out", []).append({"url": page.url, "why": why})
            continue
        docs.append(Doc(doc=page.url, title=title, kind="wrote", date=page.last_modified, chunks=chunks,
                        meta={"url": page.url, "format": "html", "connector": "website", "public": True,
                              "truncated": page.truncated}))
    return docs, report
