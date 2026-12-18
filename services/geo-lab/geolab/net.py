"""Polite page fetching (owner: B3).

`fetch(url, timeout=15)` returns {"status", "final_url", "headers", "text", "redirects", "error"}.

Rules this module enforces:
- an honest User-Agent that names the tool (never a browser, never an AI crawler);
- robots.txt is respected for that agent (RFC 9309 groups, wildcards, longest match);
- a pause between two requests to the same host;
- at most MAX_PAGES_PER_HOST pages per host per run (robots.txt itself is not counted,
  repeated URLs are served from the in-run cache and not counted twice);
- timeouts, a size cap and text decoding from the Content-Type header or the meta charset.

Never raises for HTTP errors: a 404 comes back as {"status": 404, ...}. Network errors,
robots refusals and the page limit come back with status 0 and an "error" string.
Tests inject `opener`; no test touches the network.

SSRF guard (E1, 13.12, finding 2 of evals/EXPERT_SECURITY.md):
- `check_public_url(url, resolve=True) -> (ok, reason)`: schemes http/https only, ports 80/443
  only, no user info, no loopback/private/link-local/multicast/reserved/unspecified/shared
  address (IPv4 and IPv6, IPv4-mapped/6to4/Teredo/NAT64 IPv6, legacy literals such as
  `2130706433`, `127.1`, `0x7f.1`), no `localhost`-style or single-label names; with
  `resolve=True` every address the name resolves to must be public. The reason never
  contains fetched content.
- The default opener (`safe_opener`) follows redirects itself: every hop is checked again
  before it is requested, and the TCP connection goes to the address that was checked
  (one resolution per hop, no second lookup between check and connect; TLS still verifies
  the certificate against the host name). A total deadline (`timeout`) covers connect,
  headers and the whole body, so a slow-drip server cannot hold the fetcher.
- Refusals come back as status 0 with `error: "blocked: <reason>"`.
"""
from __future__ import annotations

import http.client
import ipaddress
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "GeoLab-research/0.1 (student project; polite; contact via site owner)"
AGENT_TOKEN = "GeoLab-research"
MAX_PAGES_PER_HOST = 6
DEFAULT_DELAY = 2.0
MAX_BYTES = 3_000_000


# ---------------------------------------------------------------- robots.txt (RFC 9309)

def _agent_token(value: str) -> str:
    """Product token of a user-agent line: 'GPTBot/1.1' -> 'gptbot'."""
    v = value.strip().lower()
    v = re.split(r"[/\s]", v, maxsplit=1)[0] if v else v
    return v


class RobotsTxt:
    """Parsed robots.txt. Groups are lists of user-agent tokens with rules.

    Group selection: all groups whose user-agent token equals the crawler's product token
    (case-insensitive) are merged; if none, the '*' groups are merged; if none, all allowed.
    Rule selection: longest matching path wins; on a tie allow wins; '*' and '$' supported.
    """

    def __init__(self, text: str = ""):
        self.groups: list[dict] = []   # {"agents": [token], "rules": [(allow:bool, pattern)]}
        self.sitemaps: list[str] = []
        self.raw = text or ""
        self._parse(self.raw)

    def _parse(self, text: str) -> None:
        current = None
        last_was_agent = False
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                if current is None or not last_was_agent:
                    current = {"agents": [], "rules": []}
                    self.groups.append(current)
                current["agents"].append(_agent_token(value) or "*")
                last_was_agent = True
            elif key in ("allow", "disallow"):
                last_was_agent = False
                if current is None:
                    continue  # rule before any user-agent line: ignored per RFC 9309
                if key == "disallow" and value == "":
                    continue  # empty disallow = allow everything, adds no rule
                current["rules"].append((key == "allow", value))
            elif key == "sitemap":
                self.sitemaps.append(value)
            else:
                last_was_agent = False

    def group_for(self, token: str) -> tuple[str, list]:
        """Return (matched_agent_label, merged_rules) for a crawler token."""
        tok = token.lower()
        exact = [g for g in self.groups if tok in g["agents"]]
        if exact:
            return tok, [r for g in exact for r in g["rules"]]
        star = [g for g in self.groups if "*" in g["agents"]]
        if star:
            return "*", [r for g in star for r in g["rules"]]
        return "none", []

    @staticmethod
    def _pattern_regex(pattern: str):
        anchored = pattern.endswith("$")
        if anchored:
            pattern = pattern[:-1]
        parts = [re.escape(p) for p in pattern.split("*")]
        rx = ".*".join(parts)
        return re.compile("^" + rx + ("$" if anchored else ""))

    def can_fetch(self, token: str, url_or_path: str) -> bool:
        return self.decision(token, url_or_path)["allowed"]

    def decision(self, token: str, url_or_path: str) -> dict:
        if url_or_path.startswith(("http://", "https://")):
            parsed = urllib.parse.urlsplit(url_or_path)
            path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
        else:
            path = url_or_path or "/"
        path = urllib.parse.unquote(path)
        label, rules = self.group_for(token)
        best = None  # (length, allow, pattern)
        for allow, pattern in rules:
            pat = urllib.parse.unquote(pattern)
            if not pat:
                continue
            if self._pattern_regex(pat).match(path):
                length = len(pat.replace("*", "").rstrip("$"))
                if best is None or length > best[0] or (length == best[0] and allow and not best[1]):
                    best = (length, allow, pattern)
        if path == "/robots.txt":
            return {"allowed": True, "group": label, "rule": None}
        if best is None:
            return {"allowed": True, "group": label, "rule": None}
        return {"allowed": best[1], "group": label,
                "rule": ("Allow: " if best[1] else "Disallow: ") + best[2]}


# ---------------------------------------------------------------- SSRF guard (E1, 13.12)

ALLOWED_SCHEMES = ("http", "https")
ALLOWED_PORTS = frozenset({80, 443})
MAX_REDIRECTS = 5
_LOCAL_NAMES = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", "broadcasthost")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".home.arpa", ".lan", ".intranet", ".corp")


class BlockedURL(Exception):
    """A URL the guard refuses. str(e) is the reason (never fetched content)."""


def _legacy_ipv4(host: str):
    """IPv4 literal in any form inet_aton accepts ('127.1', '2130706433', '0x7f.1', '017700000001')."""
    if not host or not re.fullmatch(r"[0-9a-fA-FxX.]+", host) or not re.match(r"^(0[xX][0-9a-fA-F]*|[0-9]+)", host):
        return None
    try:
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except (OSError, ValueError):
        return None


def parse_ip_literal(host: str):
    """ipaddress object if the host is an IP literal in any accepted spelling, else None."""
    h = (host or "").strip().strip("[]").rstrip(".")
    if "%" in h:            # IPv6 zone id: fe80::1%en0
        h = h.split("%", 1)[0]
    try:
        return ipaddress.ip_address(h)
    except ValueError:
        return _legacy_ipv4(h)


def ip_problem(ip) -> str | None:
    """None if the address is public, else a short label of why not."""
    if isinstance(ip, ipaddress.IPv6Address):
        for inner in (ip.ipv4_mapped, ip.sixtofour, (ip.teredo or (None, None))[1]):
            if inner is not None:
                why = ip_problem(inner)
                if why:
                    return why + " (embedded in IPv6)"
        if ip in ipaddress.ip_network("64:ff9b::/96"):   # NAT64 well-known prefix
            why = ip_problem(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
            if why:
                return why + " (NAT64)"
    for attr in ("is_unspecified", "is_loopback", "is_link_local", "is_multicast", "is_private", "is_reserved"):
        if getattr(ip, attr, False):
            return attr[3:].replace("_", "-")
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"):
        return "shared (carrier-grade NAT)"
    if not ip.is_global:
        return "not global"
    return None


class Policy:
    """What the guard allows. Tests may widen it for a local listener (`extra_ok`); production never does."""

    def __init__(self, ports=ALLOWED_PORTS, extra_ok=None):
        self.ports = frozenset(ports)
        self.extra_ok = set(extra_ok or ())   # {(ip_string, port)} treated as public (tests only)

    def ip_reason(self, ip, port: int) -> str | None:
        if (str(ip), port) in self.extra_ok:
            return None
        why = ip_problem(ip)
        return f"address_not_public: {ip} ({why})" if why else None


DEFAULT_POLICY = Policy()


def _split_target(url: str):
    """(scheme, host, port) or raises BlockedURL for the static checks."""
    if not isinstance(url, str) or not url.strip():
        raise BlockedURL("empty_url")
    if any(ord(c) < 33 for c in url.strip()):
        raise BlockedURL("control_or_space_in_url")
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise BlockedURL("malformed_url")
    scheme = (parts.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise BlockedURL(f"scheme_not_allowed: {scheme[:20] or 'none'}")
    if parts.username is not None or parts.password is not None or "@" in (parts.netloc or ""):
        raise BlockedURL("userinfo_not_allowed")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise BlockedURL("no_host")
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def resolve_checked(url: str, resolver=None, policy: "Policy | None" = None, resolve: bool = True):
    """Static checks plus (optionally) resolution. Returns (scheme, host, port, [ip strings]).
    Raises BlockedURL with the reason. The returned addresses are the ones to connect to."""
    policy = policy or DEFAULT_POLICY
    scheme, host, port = _split_target(url)
    if port not in policy.ports:
        raise BlockedURL(f"port_not_allowed: {port}")
    lit = parse_ip_literal(host)
    if lit is not None:
        why = policy.ip_reason(lit, port)
        if why:
            raise BlockedURL(why)
        return scheme, host, port, [str(lit)]
    if host in _LOCAL_NAMES or host.endswith(_LOCAL_SUFFIXES) or "." not in host:
        raise BlockedURL(f"local_name_not_allowed: {host[:80]}")
    if not resolve:
        return scheme, host, port, []
    resolver = resolver or socket.getaddrinfo
    try:
        infos = resolver(host, port, 0, socket.SOCK_STREAM)
    except Exception as e:  # noqa: BLE001
        raise BlockedURL(f"resolve_failed: {type(e).__name__}")
    addrs = []
    for info in infos or []:
        try:
            a = info[4][0]
        except (IndexError, TypeError):
            continue
        if a not in addrs:
            addrs.append(a)
    if not addrs:
        raise BlockedURL("resolve_failed: no address")
    for a in addrs:      # every address must be public (a mixed answer is a rebinding trick)
        ip = parse_ip_literal(a)
        if ip is None:
            raise BlockedURL("resolve_failed: unparsable address")
        why = policy.ip_reason(ip, port)
        if why:
            raise BlockedURL(f"{why} via name {host[:80]}")
    return scheme, host, port, addrs


def check_public_url(url: str, resolve: bool = True, resolver=None, policy: "Policy | None" = None) -> tuple[bool, str]:
    """(ok, reason). Public helper for other modules (MCP input validation).
    resolve=False judges the literal URL only (scheme, port, IP literals, local names)."""
    try:
        resolve_checked(url, resolver=resolver, policy=policy, resolve=resolve)
    except BlockedURL as e:
        return False, str(e)
    return True, "ok" if resolve else "ok (literal check only, not resolved)"


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout, context=None):
        super().__init__(host, port, timeout=timeout, context=context or ssl.create_default_context())
        self._pinned_ip = ip

    def connect(self):
        raw = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class DeadlineExceeded(TimeoutError):
    pass


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise DeadlineExceeded("total deadline exceeded")
    return left


def safe_opener(url: str, timeout: float, headers: dict, resolver=None, policy: "Policy | None" = None,
                max_redirects: int = MAX_REDIRECTS, ssl_context=None):
    """Default network opener with the SSRF guard. Same contract as `urllib_opener`:
    returns (status, final_url, headers_dict, body_bytes, chain); raises BlockedURL or a network error."""
    deadline = time.monotonic() + float(timeout)
    chain: list[dict] = []
    current = url
    for _hop in range(max_redirects + 1):
        scheme, host, port, addrs = resolve_checked(current, resolver=resolver, policy=policy)
        ip = addrs[0]
        parts = urllib.parse.urlsplit(current)
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        default_port = 443 if scheme == "https" else 80
        hh = f"[{host}]" if ":" in host else host
        host_hdr = hh if port == default_port else f"{hh}:{port}"
        t = max(0.05, _remaining(deadline))
        if scheme == "https":
            conn = _PinnedHTTPSConnection(host, port, ip, t, context=ssl_context)
        else:
            conn = _PinnedHTTPConnection(host, port, ip, t)
        try:
            h = dict(headers or {})
            h["Host"] = host_hdr
            h.setdefault("Connection", "close")
            conn.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
            for k, v in h.items():
                conn.putheader(k, v)
            conn.endheaders()
            if conn.sock is not None:
                conn.sock.settimeout(max(0.05, _remaining(deadline)))
            resp = conn.getresponse()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            status = resp.status
            if status in (301, 302, 303, 307, 308) and hdrs.get("location"):
                nxt = urllib.parse.urljoin(current, hdrs["location"].strip())
                chain.append({"status": status, "from": current, "to": nxt})
                resp.close()
                current = nxt
                continue
            body = bytearray()
            while len(body) <= MAX_BYTES:
                left = _remaining(deadline)
                if conn.sock is not None:
                    conn.sock.settimeout(max(0.05, left))
                chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
                if not chunk:
                    break
                body.extend(chunk)
            return status, current, hdrs, bytes(body[:MAX_BYTES]), chain
        finally:
            conn.close()
    raise BlockedURL(f"too_many_redirects: more than {max_redirects}")


# ---------------------------------------------------------------- legacy opener (urllib, unguarded; kept for callers)

class _RecordingRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        super().__init__()
        self.chain: list[dict] = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append({"status": code, "from": req.full_url, "to": newurl})
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_opener(url: str, timeout: float, headers: dict):
    """Real network call. Returns (status, final_url, headers_dict, body_bytes, chain)."""
    rec = _RecordingRedirect()
    opener = urllib.request.build_opener(rec)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(MAX_BYTES + 1)[:MAX_BYTES]
            return resp.status, resp.geturl(), {k.lower(): v for k, v in resp.headers.items()}, body, rec.chain
    except urllib.error.HTTPError as e:
        try:
            body = e.read(MAX_BYTES)
        except Exception:
            body = b""
        return e.code, e.geturl() or url, {k.lower(): v for k, v in (e.headers or {}).items()}, body, rec.chain


def decode_body(body: bytes, headers: dict) -> str:
    ctype = (headers or {}).get("content-type", "")
    m = re.search(r"charset=([\w\-:]+)", ctype, re.I)
    enc = m.group(1) if m else None
    if not enc:
        head = body[:4096].decode("ascii", "ignore")
        m = re.search(r"<meta[^>]+charset=[\"']?([\w\-]+)", head, re.I)
        enc = m.group(1) if m else "utf-8"
    try:
        return body.decode(enc, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- fetcher

class Fetcher:
    def __init__(self, opener=None, delay: float | None = None, max_pages: int = MAX_PAGES_PER_HOST,
                 user_agent: str = USER_AGENT, clock=time.monotonic, sleep=time.sleep,
                 resolver=None, policy: "Policy | None" = None):
        self.resolver = resolver
        self.policy = policy or DEFAULT_POLICY
        # the guarded opener resolves and pins every hop itself; an injected opener (tests, Apify)
        # still gets the literal check before the request and on its reported redirect chain
        self.guarded = opener is None
        if opener is None:
            def opener(url, timeout, headers, _r=resolver, _p=self.policy):
                return safe_opener(url, timeout, headers, resolver=_r, policy=_p)
        self.opener = opener
        if delay is None:
            delay = float(os.environ.get("GEOLAB_FETCH_DELAY", DEFAULT_DELAY))
        self.delay = delay
        self.max_pages = max_pages
        self.user_agent = user_agent
        self.clock = clock
        self.sleep = sleep
        self._last: dict[str, float] = {}
        self._count: dict[str, int] = {}
        self._robots: dict[str, RobotsTxt | None] = {}
        self._robots_raw: dict[str, dict] = {}
        self._cache: dict[str, dict] = {}
        self.log: list[dict] = []   # every network request: {"url","status","host","kind"}

    # -- helpers
    @staticmethod
    def host_of(url: str) -> str:
        return urllib.parse.urlsplit(url).netloc.lower()

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None and self.delay > 0:
            gap = self.clock() - last
            if gap < self.delay:
                self.sleep(self.delay - gap)
        self._last[host] = self.clock()

    def _raw(self, url: str, timeout: float, kind: str) -> dict:
        host = self.host_of(url)
        self._wait(host)
        headers = {"User-Agent": self.user_agent,
                   "Accept": "text/html,application/xhtml+xml,text/plain,application/xml;q=0.9,*/*;q=0.5",
                   "Accept-Language": "de-AT,de;q=0.9,en;q=0.8"}
        try:
            status, final_url, hdrs, body, chain = self.opener(url, timeout, headers)
            bad = None
            for hop in [c.get("to") for c in (chain or []) if isinstance(c, dict)] + [final_url]:
                if hop:
                    ok, why = check_public_url(hop, resolve=False, policy=self.policy)
                    if not ok:
                        bad = why
                        break
            if bad:
                out = {"status": 0, "final_url": url, "headers": {}, "text": "", "redirects": chain or [],
                       "error": f"blocked: {bad}"}
            else:
                text = decode_body(body or b"", hdrs)
                out = {"status": status, "final_url": final_url, "headers": hdrs, "text": text,
                       "redirects": chain or [], "error": None}
        except BlockedURL as e:
            out = {"status": 0, "final_url": url, "headers": {}, "text": "", "redirects": [],
                   "error": f"blocked: {e}"[:300]}
        except Exception as e:  # network error, timeout, TLS
            out = {"status": 0, "final_url": url, "headers": {}, "text": "", "redirects": [],
                   "error": f"{type(e).__name__}: {e}"[:300]}
        self.log.append({"url": url, "status": out["status"], "host": host, "kind": kind})
        return out

    def robots_for(self, url: str, timeout: float = 15) -> dict:
        """Fetch and parse robots.txt for the URL's host once per run.
        Returns {"status", "url", "text", "parsed": RobotsTxt|None, "error"}."""
        parts = urllib.parse.urlsplit(url)
        host = parts.netloc.lower()
        if host not in self._robots_raw:
            rurl = f"{parts.scheme or 'https'}://{parts.netloc}/robots.txt"
            r = self._raw(rurl, timeout, "robots")
            parsed = RobotsTxt(r["text"]) if r["status"] == 200 else None
            self._robots_raw[host] = {"status": r["status"], "url": rurl, "text": r["text"] if r["status"] == 200 else "",
                                      "parsed": parsed, "error": r["error"], "final_url": r["final_url"]}
        return self._robots_raw[host]

    def allowed(self, url: str, timeout: float = 15) -> tuple[bool, str]:
        rob = self.robots_for(url, timeout)
        st = rob["status"]
        if st == 200 and rob["parsed"] is not None:
            d = rob["parsed"].decision(AGENT_TOKEN, url)
            return d["allowed"], d["rule"] or "no matching rule"
        if 400 <= st < 500:
            return True, f"robots.txt {st}: no restrictions"
        if st == 0 or st >= 500:
            # RFC 9309: unreachable robots.txt means assume complete disallow.
            return False, f"robots.txt unreachable ({st or rob['error']}): treated as disallow"
        return True, f"robots.txt status {st}"

    def fetch(self, url: str, timeout: float = 15) -> dict:
        if url in self._cache:
            return self._cache[url]
        host = self.host_of(url)
        safe, reason = check_public_url(url, resolve=self.guarded, resolver=self.resolver, policy=self.policy)
        if not safe:
            out = {"status": 0, "final_url": url, "headers": {}, "text": "", "redirects": [],
                   "error": f"blocked: {reason}"}
            self.log.append({"url": url, "status": 0, "host": host, "kind": "blocked"})
            return out
        ok, why = self.allowed(url, timeout)
        if not ok:
            return {"status": 0, "final_url": url, "headers": {}, "text": "", "redirects": [],
                    "error": f"robots_disallowed: {why}"}
        if self._count.get(host, 0) >= self.max_pages:
            return {"status": 0, "final_url": url, "headers": {}, "text": "", "redirects": [],
                    "error": f"page_limit: {self.max_pages} pages per host per run"}
        self._count[host] = self._count.get(host, 0) + 1
        out = self._raw(url, timeout, "page")
        self._cache[url] = out
        return out

    def pages_fetched(self) -> int:
        return sum(1 for e in self.log if e["kind"] == "page")


_default: Fetcher | None = None


def default_fetcher() -> Fetcher:
    global _default
    if _default is None:
        _default = Fetcher()
    return _default


def reset_default(**kwargs) -> Fetcher:
    """Start a new run (fresh counters and cache)."""
    global _default
    _default = Fetcher(**kwargs)
    return _default


def fetch(url: str, timeout: float = 15) -> dict:
    return default_fetcher().fetch(url, timeout)


def same_site(a: str, b: str) -> bool:
    ha, hb = Fetcher.host_of(a), Fetcher.host_of(b)
    strip = lambda h: h[4:] if h.startswith("www.") else h
    return strip(ha) == strip(hb)
