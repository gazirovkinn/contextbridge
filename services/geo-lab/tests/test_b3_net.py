"""B3: polite fetch and robots.txt parsing. No network: a fake opener is injected."""
import unittest
from pathlib import Path

from geolab.net import AGENT_TOKEN, USER_AGENT, Fetcher, RobotsTxt, decode_body, same_site

FIX = Path(__file__).parent / "fixtures" / "b3"


class FakeOpener:
    def __init__(self, routes):
        self.routes = routes  # url -> (status, body_text | bytes, headers)
        self.calls = []

    def __call__(self, url, timeout, headers):
        self.calls.append((url, dict(headers)))
        if url not in self.routes:
            return 404, url, {}, b"not found", []
        st, body, hdrs = self.routes[url]
        if isinstance(body, str):
            body = body.encode("utf-8")
        return st, url, hdrs or {"content-type": "text/html; charset=utf-8"}, body, []


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class RobotsTests(unittest.TestCase):
    def setUp(self):
        self.rb = RobotsTxt((FIX / "robots_mixed.txt").read_text())

    def test_group_with_two_user_agents(self):
        self.assertFalse(self.rb.can_fetch("GPTBot", "/"))
        self.assertFalse(self.rb.can_fetch("CCBot", "/events"))

    def test_wildcard_group_applies_to_unnamed_agents(self):
        self.assertTrue(self.rb.can_fetch("OAI-SearchBot", "/"))
        self.assertFalse(self.rb.can_fetch("OAI-SearchBot", "/private/x"))
        self.assertEqual(self.rb.decision("OAI-SearchBot", "/")["group"], "*")

    def test_dollar_anchor_and_longest_match(self):
        self.assertTrue(self.rb.can_fetch("Bingbot", "/private/public-page"))
        self.assertFalse(self.rb.can_fetch("Bingbot", "/private/public-page/more"))
        self.assertTrue(self.rb.can_fetch("PerplexityBot", "/events/hackathon"))   # Allow /events/ longer
        self.assertFalse(self.rb.can_fetch("PerplexityBot", "/events"))

    def test_star_in_path(self):
        self.assertFalse(self.rb.can_fetch("ClaudeBot", "/files/report.pdf"))
        self.assertTrue(self.rb.can_fetch("ClaudeBot", "/files/report.pdf?x=1"))
        self.assertTrue(self.rb.can_fetch("ClaudeBot", "/"))

    def test_named_group_does_not_inherit_star(self):
        rb = RobotsTxt((FIX / "robots_star_block.txt").read_text())
        self.assertTrue(rb.can_fetch("Googlebot", "/x"))
        self.assertFalse(rb.can_fetch("GPTBot", "/x"))

    def test_case_insensitive_and_version_suffix(self):
        rb = RobotsTxt("User-agent: gptbot/1.2\nDisallow: /a\n")
        self.assertFalse(rb.can_fetch("GPTBot", "/a/b"))

    def test_sitemaps_collected(self):
        self.assertEqual(self.rb.sitemaps, ["https://naic.example/sitemap.xml"])

    def test_empty_disallow_allows(self):
        rb = RobotsTxt("User-agent: *\nDisallow:\n")
        self.assertTrue(rb.can_fetch("x", "/anything"))


class FetcherTests(unittest.TestCase):
    def make(self, routes, **kw):
        clock = Clock()
        op = FakeOpener(routes)
        f = Fetcher(opener=op, delay=kw.pop("delay", 2.0), clock=clock.now, sleep=clock.sleep, **kw)
        return f, op, clock

    def test_honest_user_agent(self):
        f, op, _ = self.make({"https://a.example/robots.txt": (404, "", None), "https://a.example/": (200, "<p>hi</p>", None)})
        f.fetch("https://a.example/")
        uas = {h["User-Agent"] for _u, h in op.calls}
        self.assertEqual(uas, {USER_AGENT})
        self.assertIn("GeoLab-research", USER_AGENT)
        for bad in ("Mozilla", "GPTBot", "ClaudeBot", "Chrome", "Safari"):
            self.assertNotIn(bad, USER_AGENT)

    def test_robots_respected_for_own_agent(self):
        robots = f"User-agent: {AGENT_TOKEN}\nDisallow: /secret\n"
        f, op, _ = self.make({"https://a.example/robots.txt": (200, robots, {"content-type": "text/plain"}),
                              "https://a.example/secret": (200, "x", None), "https://a.example/ok": (200, "ok", None)})
        r = f.fetch("https://a.example/secret")
        self.assertEqual(r["status"], 0)
        self.assertIn("robots_disallowed", r["error"])
        self.assertNotIn("https://a.example/secret", [u for u, _ in op.calls])
        self.assertEqual(f.fetch("https://a.example/ok")["status"], 200)

    def test_unreachable_robots_means_disallow(self):
        f, op, _ = self.make({"https://a.example/robots.txt": (503, "down", None), "https://a.example/": (200, "x", None)})
        r = f.fetch("https://a.example/")
        self.assertEqual(r["status"], 0)
        self.assertIn("robots", r["error"])

    def test_page_limit_and_cache(self):
        routes = {"https://a.example/robots.txt": (404, "", None)}
        for i in range(10):
            routes[f"https://a.example/p{i}"] = (200, f"page {i}", None)
        f, op, _ = self.make(routes, max_pages=6)
        results = [f.fetch(f"https://a.example/p{i}") for i in range(8)]
        self.assertEqual([r["status"] for r in results], [200] * 6 + [0, 0])
        self.assertIn("page_limit", results[6]["error"])
        n_calls = len(op.calls)
        f.fetch("https://a.example/p0")  # cached, no new request
        self.assertEqual(len(op.calls), n_calls)
        self.assertEqual(f.pages_fetched(), 6)

    def test_pause_between_requests_to_one_host(self):
        f, op, clock = self.make({"https://a.example/robots.txt": (404, "", None), "https://a.example/1": (200, "1", None),
                                  "https://a.example/2": (200, "2", None)}, delay=2.0)
        f.fetch("https://a.example/1")
        f.fetch("https://a.example/2")
        self.assertGreaterEqual(sum(clock.slept), 4.0 - 1e-9)  # robots->1 and 1->2

    def test_network_error_becomes_status_zero(self):
        def boom(url, timeout, headers):
            raise TimeoutError("slow")
        f = Fetcher(opener=boom, delay=0)
        r = f.fetch("https://b.example/")
        self.assertEqual(r["status"], 0)
        self.assertTrue(r["error"])

    def test_decode(self):
        self.assertEqual(decode_body("Wien €".encode("latin-1", "replace"), {"content-type": "text/html; charset=iso-8859-1"}), "Wien ?")
        self.assertEqual(decode_body('<meta charset="utf-8"><p>Öl</p>'.encode(), {}), '<meta charset="utf-8"><p>Öl</p>')

    def test_same_site(self):
        self.assertTrue(same_site("https://www.saii.at/a", "https://saii.at/"))
        self.assertFalse(same_site("https://instagram.com/saii", "https://saii.at/"))


if __name__ == "__main__":
    unittest.main()
