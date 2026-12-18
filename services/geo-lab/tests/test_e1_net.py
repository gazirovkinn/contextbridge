"""E1: SSRF guard of geolab.net (regression of probe evals/_scratch_sec/probes/q01_ssrf_fetch.py).

Only listeners this test starts on 127.0.0.1 are contacted. Names are answered by fake resolvers;
no request goes to any other address. A test-only Policy marks exactly one (127.0.0.1, port)
pair as "public" so the redirect and pinning paths can be exercised locally.
"""
import gzip
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from geolab import net
from geolab.net import Fetcher, Policy, check_public_url

SECRET = "INTERNAL-ONLY-MARKER-4711"


class _Internal(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            self.send_response(404); self.end_headers(); return
        if self.path == "/admin":
            body = f"<html><head><title>Admin console</title></head><body><p>{SECRET} hunter2</p></body></html>".encode()
        elif self.path == "/big":
            body = b"A" * 5_000_000
        elif self.path == "/gz":
            body = gzip.compress(b"B" * 5_000_000)
            self.send_response(200); self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body); return
        elif self.path == "/slow":
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            try:
                for _ in range(16):
                    self.wfile.write(b"x"); self.wfile.flush(); time.sleep(0.5)
            except Exception:
                pass
            return
        elif self.path == "/host":
            body = ("HOST=" + (self.headers.get("Host") or "")).encode()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


class _Public(BaseHTTPRequestHandler):
    internal = None

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            self.send_response(404); self.end_headers(); return
        loc = {"/offer": f"http://127.0.0.1:{_Public.internal}/admin", "/tofile": "file:///etc/hosts",
               "/toname": f"http://evil.test:{_Public.internal}/admin",
               "/todecimal": f"http://2130706433:{_Public.internal}/admin",
               "/loop": "/loop"}.get(self.path)
        if loc:
            self.send_response(302); self.send_header("Location", loc); self.end_headers(); return
        if self.path == "/page":
            body = b"<html><title>Public page</title><p>hello</p></html>"
            self.send_response(200); self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        self.send_response(404); self.end_headers()


def _serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def fake_resolver(table, calls=None):
    def res(host, port, family=0, type=0, proto=0, flags=0):
        if calls is not None:
            calls.append(host)
        if host not in table:
            raise socket.gaierror(8, "fake resolver: unknown name")
        out = []
        for a in table[host]:
            fam = socket.AF_INET6 if ":" in a else socket.AF_INET
            out.append((fam, socket.SOCK_STREAM, 6, "", (a, port) if fam == socket.AF_INET else (a, port, 0, 0)))
        return out
    return res


class E1Net(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.si = _serve(_Internal); cls.pi = cls.si.server_address[1]
        _Public.internal = cls.pi
        cls.sp = _serve(_Public); cls.pp = cls.sp.server_address[1]
        cls.table = {"public.test": ["127.0.0.1"], "evil.test": ["127.0.0.1"], "localhost": ["127.0.0.1"],
                     "mixed.test": ["93.184.216.34", "10.0.0.7"], "v6.test": ["::1"], "meta.test": ["169.254.169.254"]}

    @classmethod
    def tearDownClass(cls):
        cls.si.shutdown(); cls.sp.shutdown(); cls.si.server_close(); cls.sp.server_close()

    def fetcher(self, extra=(), calls=None):
        pol = Policy(ports={80, 443, self.pp, self.pi}, extra_ok=set(extra))
        return Fetcher(delay=0, resolver=fake_resolver(self.table, calls), policy=pol)

    def assertBlocked(self, r, needle):
        self.assertEqual(r["status"], 0)
        self.assertEqual(r["text"], "")
        self.assertTrue(r["error"].startswith("blocked: "), r["error"])
        self.assertIn(needle, r["error"])
        self.assertNotIn(SECRET, r["error"])

    # ---- q01 cases 1-7 with the production policy (no exceptions at all)
    def test_q01_1_loopback_literal(self):
        r = Fetcher(delay=0).fetch(f"http://127.0.0.1:{self.pi}/admin")
        self.assertBlocked(r, "port_not_allowed")
        r = self.fetcher().fetch(f"http://127.0.0.1:{self.pi}/admin")   # even with the port allowed
        self.assertBlocked(r, "loopback")

    def test_q01_2_public_redirect_to_loopback(self):
        f = self.fetcher(extra={("127.0.0.1", self.pp)})
        r = f.fetch(f"http://public.test:{self.pp}/offer")
        self.assertBlocked(r, "loopback")
        # the redirect to a name that resolves to loopback and to a decimal literal: same
        self.assertBlocked(f.fetch(f"http://public.test:{self.pp}/toname"), "via name evil.test")
        self.assertBlocked(f.fetch(f"http://public.test:{self.pp}/todecimal"), "loopback")

    def test_q01_3_localhost_name(self):
        self.assertBlocked(self.fetcher().fetch(f"http://localhost:{self.pi}/admin"), "local_name_not_allowed")
        self.assertBlocked(self.fetcher().fetch(f"http://evil.test:{self.pi}/admin"), "via name evil.test")

    def test_q01_4_5_decimal_and_short_forms(self):
        for host in ("2130706433", "127.1", "0x7f.1", "017700000001", "0x7f000001", "[::1]", "[::ffff:127.0.0.1]"):
            r = self.fetcher().fetch(f"http://{host}:{self.pi}/admin")
            self.assertBlocked(r, "loopback")

    def test_q01_6_7_file_scheme(self):
        self.assertBlocked(Fetcher(delay=0).fetch("file:///etc/hosts"), "scheme_not_allowed: file")
        f = self.fetcher(extra={("127.0.0.1", self.pp)})
        self.assertBlocked(f.fetch(f"http://public.test:{self.pp}/tofile"), "scheme_not_allowed: file")

    def test_q01_8_9_size_cap_and_gzip_not_inflated(self):
        f = self.fetcher(extra={("127.0.0.1", self.pi)})
        r = f.fetch(f"http://127.0.0.1:{self.pi}/big")
        self.assertEqual(r["status"], 200)
        self.assertEqual(len(r["text"]), net.MAX_BYTES)
        r = f.fetch(f"http://127.0.0.1:{self.pi}/gz")
        self.assertEqual(r["status"], 200)
        self.assertLess(len(r["text"]), 100_000)      # compressed bytes, never inflated

    def test_q01_10_slow_drip_total_deadline(self):
        f = self.fetcher(extra={("127.0.0.1", self.pi)})
        t0 = time.monotonic()
        r = f.fetch(f"http://127.0.0.1:{self.pi}/slow", timeout=1)
        took = time.monotonic() - t0
        self.assertLess(took, 2.5, took)               # probe before: 8.1 s at timeout=1
        self.assertEqual(r["status"], 0)
        self.assertIn("deadline", r["error"])

    def test_q01_11_recognise_through_loopback_redirect(self):
        from geolab.recognise import recognise_with_pages
        f = self.fetcher(extra={("127.0.0.1", self.pp)})
        seen = {}

        def cap(purpose, prompt, schema_hint=""):
            seen["prompt"] = prompt
            raise RuntimeError("capture only")
        offer, texts = recognise_with_pages(f"http://public.test:{self.pp}/offer", llm=cap, fetch=f.fetch)
        import json
        self.assertNotIn(SECRET, json.dumps(offer))
        self.assertNotIn(SECRET, seen.get("prompt", ""))
        self.assertNotIn(SECRET, " ".join(texts))

    def test_q01_13_link_local_and_metadata_literal_only(self):
        # never requested: the literal and the resolved name are refused before any socket opens
        self.assertEqual(check_public_url("http://169.254.169.254/latest/meta-data/", resolve=False)[0], False)
        ok, why = check_public_url("http://meta.test/", resolver=fake_resolver(self.table))
        self.assertFalse(ok); self.assertIn("link-local", why)

    # ---- the guard itself
    def test_check_public_url_cases(self):
        bad = ["ftp://example.org/", "gopher://example.org/", "http://example.org:8080/", "https://example.org:22/",
               "http://user:pw@example.org/", "http://10.1.2.3/", "http://192.168.0.1/", "http://172.16.5.4/",
               "http://0.0.0.0/", "http://[::]/", "http://[fe80::1]/", "http://224.0.0.1/", "http://240.0.0.1/",
               "http://100.64.0.1/", "http://[fc00::1]/", "http://[2002:7f00:1::]/", "http://intranet/",
               "http://printer.local/", "http://app.localhost/", "", "javascript:alert(1)", "http://exa mple.org/"]
        for u in bad:
            ok, why = check_public_url(u, resolve=False)
            self.assertFalse(ok, u)
            self.assertTrue(why)
        for u in ("https://saii.at/", "http://example.org/x?y=1", "https://example.org:443/", "http://93.184.216.34/"):
            self.assertTrue(check_public_url(u, resolve=False)[0], u)

    def test_mixed_resolution_refused(self):
        ok, why = check_public_url("https://mixed.test/", resolver=fake_resolver(self.table))
        self.assertFalse(ok); self.assertIn("10.0.0.7", why)
        ok, why = check_public_url("https://v6.test/", resolver=fake_resolver(self.table))
        self.assertFalse(ok); self.assertIn("loopback", why)
        ok, why = check_public_url("https://nowhere.test/", resolver=fake_resolver(self.table))
        self.assertFalse(ok); self.assertIn("resolve_failed", why)

    def test_connect_goes_to_checked_address_one_lookup_per_hop(self):
        calls = []
        f = self.fetcher(extra={("127.0.0.1", self.pi)}, calls=calls)
        # public.test does not exist in real DNS: a 200 proves the socket went to the pinned address
        self.table["pin.test"] = ["127.0.0.1"]
        r = f.fetch(f"http://pin.test:{self.pi}/host")
        self.assertEqual(r["status"], 200, r["error"])
        self.assertEqual(r["text"], f"HOST=pin.test:{self.pi}")
        # one check before robots, one per hop inside the opener (robots + page): never two per hop
        self.assertEqual(calls.count("pin.test"), 3)

    def test_redirect_loop_bounded(self):
        f = self.fetcher(extra={("127.0.0.1", self.pp)})
        r = f.fetch(f"http://public.test:{self.pp}/loop")
        self.assertBlocked(r, "too_many_redirects")

    def test_injected_opener_chain_checked(self):
        def op(url, timeout, headers):
            if url.endswith("robots.txt"):
                return 404, url, {}, b"", []
            return 200, "http://127.0.0.1/admin", {}, SECRET.encode(), [{"status": 302, "from": url, "to": "http://127.0.0.1/admin"}]
        r = Fetcher(opener=op, delay=0).fetch("https://a.example/")
        self.assertBlocked(r, "loopback")


if __name__ == "__main__":
    unittest.main()
