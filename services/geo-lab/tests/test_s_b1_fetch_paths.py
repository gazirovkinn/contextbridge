"""SEC / S-B1 rest: every place in geolab/ and mcp/ that can open a URL goes through the SSRF guard
(geolab.net: check_public_url + safe_opener) or cannot take outside input.

1. Static inventory (AST): any new urlopen / build_opener / HTTP(S)Connection / create_connection / raw socket /
   curl or wget subprocess outside the known list fails this test, so a bypass cannot be added silently.
2. Dynamic: the real callers (recognise, readiness, gaps, alternatives) run with their default fetch against
   loopback, link-local, decimal-literal and rebinding URLs, and against a public name whose server answers with a
   302 to loopback. The TCP layer is replaced by a fake that records every address; no real connection is made.
   Pass = no connection to a non-public address, ever; the redirect is refused at the redirect."""
import ast
import ipaddress
import socket
import unittest
from pathlib import Path
from unittest import mock

from geolab import net

PROJECT = Path(__file__).resolve().parents[1]
NET_CALLS = {"urlopen", "build_opener", "HTTPConnection", "HTTPSConnection", "create_connection", "socket",
             "urllib_opener", "OpenerDirector", "getaddrinfo"}
# file -> why it is allowed. Engines post to a fixed vendor API URL held in a module constant (no outside input).
ALLOWED = {
    "geolab/net.py": "the guard itself (safe_opener pins the checked address; urllib_opener kept, no caller)",
    "geolab/engines/apify_surfaces.py": "POST to the constant APIFY_RUN_SYNC (https://api.apify.com/...)",
    "geolab/engines/openai_adapter.py": "POST to the constant OPENAI_URL",
    "geolab/engines/xai.py": "POST to the constant XAI_URL",
}
FIXED_API = {"geolab/engines/apify_surfaces.py": "APIFY_RUN_SYNC", "geolab/engines/openai_adapter.py": "OPENAI_URL",
             "geolab/engines/xai.py": "XAI_URL"}


def _net_sites(path: Path) -> list:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if name in NET_CALLS:
                out.append((node.lineno, name))
            if name in ("run", "Popen", "check_output", "call", "system"):
                for a in ast.walk(node):
                    if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.split("/")[-1] in ("curl", "wget"):
                        out.append((node.lineno, "subprocess " + a.value))
    return out


class TestInventory(unittest.TestCase):
    def test_no_unguarded_network_call_sites(self):
        found = {}
        for d in ("geolab", "mcp"):
            for p in sorted((PROJECT / d).rglob("*.py")):
                rel = p.relative_to(PROJECT).as_posix()
                sites = _net_sites(p)
                if sites and rel not in ALLOWED:
                    found[rel] = sites
        self.assertEqual(found, {}, "network call sites outside the guard; route them through geolab.net.fetch")

    def test_engine_api_urls_are_fixed_https_constants(self):
        import importlib
        for rel, const in FIXED_API.items():
            mod = importlib.import_module(rel[:-3].replace("/", "."))
            url = getattr(mod, const)
            self.assertTrue(url.startswith("https://api."), rel)

    def test_legacy_unguarded_opener_has_no_caller(self):
        for d in ("geolab", "mcp"):
            for p in (PROJECT / d).rglob("*.py"):
                if p.name != "net.py":
                    self.assertNotIn("urllib_opener", p.read_text(encoding="utf-8"), p)

    def test_callers_default_to_the_guarded_fetch(self):
        self.assertTrue(net.Fetcher().guarded)
        for rel in ("geolab/recognise.py", "geolab/readiness.py", "geolab/gaps.py", "geolab/alternatives.py"):
            src = (PROJECT / rel).read_text(encoding="utf-8")
            self.assertTrue("from .net import fetch" in src or "net.fetch" in src, rel)


# ------------------------------------------------------------------------------ dynamic proof
PUBLIC_IP = "93.184.216.34"


class FakeSock:
    """Socket-like object http.client can read a canned response from."""

    def __init__(self, payload: bytes):
        self._a, self._b = socket.socketpair()
        self._b.sendall(payload)      # peer stays open so the request write does not hit a closed pipe

    def close(self):
        self._a.close()
        self._b.close()

    def __getattr__(self, k):
        return getattr(self._a, k)


class Wire:
    def __init__(self, routes):
        self.routes = routes        # path -> raw HTTP response bytes
        self.connects = []          # (ip, port)
        self.requests = []

    def create_connection(self, addr, timeout=None, *a, **k):
        self.connects.append(addr)
        ip = ipaddress.ip_address(addr[0])
        if net.ip_problem(ip):
            raise AssertionError(f"connection to non-public address {addr}")
        return FakeSock(self.next_payload)

    def resolver(self, host, port, *a, **k):
        table = {"rebind.example.org": "127.0.0.1", "public.example.org": PUBLIC_IP}
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table.get(host, PUBLIC_IP), port))]


def resp(status, headers=None, body=b""):
    h = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
    return f"HTTP/1.1 {status} X\r\n{h}Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body


class TestCallersRefuse(unittest.TestCase):
    HOSTILE = ["http://127.0.0.1:8765/owner", "http://169.254.169.254/latest/meta-data/", "http://2130706433/",
               "http://localhost/", "http://rebind.example.org/", "http://[::1]/", "file:///etc/passwd"]

    def setUp(self):
        self.wire = Wire({})
        self.wire.next_payload = resp(404)
        self._p = [mock.patch.object(net.socket, "create_connection", self.wire.create_connection),
                   mock.patch.object(net.socket, "getaddrinfo", self.wire.resolver)]
        for p in self._p:
            p.start()
        net.reset_default(delay=0)

    def tearDown(self):
        for p in self._p:
            p.stop()
        net.reset_default()

    def test_recognise_refuses(self):
        from geolab.recognise import recognise_with_pages
        for u in self.HOSTILE:
            offer, _ = recognise_with_pages(u, llm=None)
        self.assertEqual(self.wire.connects, [])

    def test_readiness_refuses(self):
        from geolab.readiness import check_site
        for u in self.HOSTILE:
            check_site(u, evidence=[])
        self.assertEqual(self.wire.connects, [])

    def test_gaps_cited_urls_refuse(self):
        from geolab.gaps import check_cited_urls
        out = check_cited_urls([{"url": u, "count": 3} for u in self.HOSTILE], max_urls=20)
        self.assertEqual(self.wire.connects, [])
        self.assertTrue(out)

    def test_alternatives_fetch_page_refuses(self):
        from geolab.alternatives import fetch_page
        for u in self.HOSTILE:
            r = fetch_page(u, net.fetch)
            self.assertNotEqual(r.get("fetch_status"), 200)
        self.assertEqual(self.wire.connects, [])

    def test_redirect_to_loopback_refused_at_the_redirect(self):
        """public.example.org (public address) answers 302 -> http://127.0.0.1/admin. The guard checks the hop
        before connecting: exactly the public connections happen, none to loopback, and the caller sees no text."""
        from geolab.recognise import recognise_with_pages
        payloads = iter([resp(404),                                                   # robots.txt
                         resp(302, {"Location": "http://127.0.0.1/admin"})])          # the page
        orig = self.wire.create_connection

        def cc(addr, timeout=None, *a, **k):
            self.wire.next_payload = next(payloads, resp(500))
            return orig(addr, timeout)
        with mock.patch.object(net.socket, "create_connection", cc):
            offer, pages = recognise_with_pages("http://public.example.org/", llm=None)
        self.assertTrue(self.wire.connects)
        self.assertTrue(all(c[0] == PUBLIC_IP for c in self.wire.connects), self.wire.connects)
        f = net.default_fetcher()
        r = f._cache.get("http://public.example.org/")
        self.assertIsNotNone(r, (list(f._cache), f.log, {k: v.get("error") for k, v in f._robots_raw.items()}))
        self.assertEqual(r["status"], 0)
        self.assertIn("blocked", r["error"])


if __name__ == "__main__":
    unittest.main()
