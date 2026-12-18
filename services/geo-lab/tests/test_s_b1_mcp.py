"""SEC / S-B1 rest (EXPERT_SECURITY finding 2, probe q04b): the MCP input validation refuses a URL argument that
points at loopback, private or link-local space, uses a port other than 80/443 or a scheme other than http/https,
with the server's structured invalid_input error. No network: name resolution is injected."""
import os
import socket
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "mcp"))
import validate as V  # noqa: E402

SCHEMA = {"type": "object", "required": ["url"], "additionalProperties": False,
          "properties": {"url": {"type": "string", "minLength": 4, "maxLength": 2048,
                                 "pattern": r"^https?://[^\s/$.?#][^\s]*$"}}}

BAD = ["http://127.0.0.1:8765/card", "http://localhost/", "http://169.254.169.254/latest/meta-data/",
       "http://2130706433/", "http://127.1/", "http://0x7f.1/", "http://10.0.0.5/", "http://192.168.1.1/",
       "http://[::1]/", "http://[::ffff:127.0.0.1]/", "https://example.org:8080/", "http://example.org:22/",
       "http://user:pw@example.org/", "http://intranet/", "http://printer.local/"]
GOOD = ["https://example.org/", "http://example.org/page?x=1", "https://saii.at/events", "https://example.org:443/"]


def fake_resolver(table):
    def r(host, port, *a, **k):
        ip = table.get(host, "93.184.216.34")
        fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(fam, socket.SOCK_STREAM, 6, "", (ip, port))]
    return r


class TestValidateUrl(unittest.TestCase):
    def setUp(self):
        self._old = V.URL_RESOLVER
        V.URL_RESOLVER = fake_resolver({"rebind.example.org": "127.0.0.1", "meta.example.org": "169.254.169.254",
                                        "lan.example.org": "192.168.0.10"})

    def tearDown(self):
        V.URL_RESOLVER = self._old

    def test_bad_literals_refused(self):
        for u in BAD:
            errs = V.validate(SCHEMA, {"url": u})
            self.assertTrue(errs, u)
            self.assertEqual(errs[0][0], "$.url", u)
            self.assertIn("not allowed", errs[0][1], u)

    def test_names_resolving_inside_refused(self):
        for u in ("http://rebind.example.org/", "https://meta.example.org/x", "http://lan.example.org/"):
            errs = V.validate(SCHEMA, {"url": u})
            self.assertTrue(errs, u)

    def test_public_urls_pass(self):
        for u in GOOD:
            self.assertEqual(V.validate(SCHEMA, {"url": u}), [], u)

    def test_message_does_not_echo_url(self):
        errs = V.validate(SCHEMA, {"url": "http://127.0.0.1:8765/secret-path-xyz"})
        self.assertNotIn("secret-path-xyz", errs[0][1])

    def test_non_url_fields_untouched(self):
        s = {"type": "object", "properties": {"market": {"type": "string"}}}
        self.assertEqual(V.validate(s, {"market": "http://127.0.0.1/"}), [])


from tests.test_b1_core import B1Env  # noqa: E402
from tests.test_b1_report_mcp import McpClient  # noqa: E402


class TestServerRefuses(B1Env):
    """End to end through the stdio server: structured invalid_input error."""

    def test_geo_audit_loopback_refused(self):
        c = McpClient(dict(os.environ))
        try:
            c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "0"}})
            c.send("notifications/initialized", notify=True)
            for u in ("http://127.0.0.1:8765/owner", "http://169.254.169.254/latest/meta-data/",
                      "http://2130706433/", "https://example.org:8080/"):
                res, payload = c.call("geo_audit", {"url": u})
                self.assertTrue(res.get("isError"), u)
                self.assertEqual(payload["error"]["code"], "invalid_input", u)
        finally:
            c.p.kill()
            c.p.wait()
            for s in (c.p.stdin, c.p.stdout, c.p.stderr):
                s.close()


if __name__ == "__main__":
    unittest.main()
