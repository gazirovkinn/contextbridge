"""FIX1 points 3 and 4 (EXPERT_GEO_R2 B3, B5) on the HTTP server, fixture data, 127.0.0.1, free port.
Before FIX1: `MCP-Protocol-Version: 2025-11-25` got HTTP 400 even on initialize, and a token without the
"Bearer " prefix got 401 (the xAI docs do not say which form their `authorization` field sends)."""
import os
import unittest

os.environ["GEOLAB_NO_LIVE"] = "1"

from tests.test_g1_http import TOKEN, ServerCase, request, rpc  # noqa: E402


class TestFix1Http(ServerCase):
    def test_newer_protocol_header_on_initialize_is_negotiated_not_refused(self):
        init = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}
        status, _, resp = rpc(self.port, "initialize", init, headers={"MCP-Protocol-Version": "2025-11-25"})
        self.assertEqual(status, 200)
        self.assertEqual(resp["result"]["protocolVersion"], "2025-06-18")
        status, _, resp = rpc(self.port, "tools/list", headers={"MCP-Protocol-Version": "2025-11-25"})
        self.assertEqual(status, 200)
        self.assertEqual(len(resp["result"]["tools"]), 5)

    def test_old_or_malformed_protocol_header_still_400(self):
        for bad in ("1999-01-01", "2024-01-01", "latest", "2025-11-25; x"):
            status, _, _ = rpc(self.port, "tools/list", headers={"MCP-Protocol-Version": bad})
            self.assertEqual(status, 400, bad)

    def test_token_with_or_without_bearer_prefix(self):
        status, _, resp = rpc(self.port, "tools/list", token=None, headers={"Authorization": TOKEN})
        self.assertEqual(status, 200)
        self.assertEqual(len(resp["result"]["tools"]), 5)
        status, _, _ = rpc(self.port, "tools/list", token=None, headers={"Authorization": "bearer " + TOKEN})
        self.assertEqual(status, 200)
        for bad in (TOKEN + "x", "Basic " + TOKEN, "Token " + TOKEN, ""):
            status, headers, _ = request(self.port, body={}, token=None, headers={"Authorization": bad})
            self.assertEqual(status, 401, bad)


if __name__ == "__main__":
    unittest.main()
