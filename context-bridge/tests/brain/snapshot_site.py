"""A local HTTP server for the fictional fixture site fixtures/snapshot_site (Kesselbrook Bike Works).
Offline: binds 127.0.0.1 on a free port, inside the test. Records every requested path."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SITE = Path(__file__).resolve().parents[2] / "fixtures" / "snapshot_site"
TYPES = {".html": "text/html; charset=utf-8", ".txt": "text/plain; charset=utf-8", ".pdf": "application/pdf"}


class SiteServer:
    """`overrides` maps a path to (status, content_type, body bytes) and wins over the files."""

    def __init__(self, root: Path = SITE, overrides: dict | None = None):
        self.root, self.overrides, self.requests = root, dict(overrides or {}), []
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                srv.requests.append(path)
                if path in srv.overrides:
                    status, ctype, body = srv.overrides[path]
                else:
                    rel = "index.html" if path == "/" else path.lstrip("/")
                    f = (srv.root / rel).resolve()
                    if not f.is_relative_to(srv.root.resolve()) or not f.is_file():
                        status, ctype, body = 404, "text/plain", b"not found"
                    else:
                        status, ctype, body = 200, TYPES.get(f.suffix, "application/octet-stream"), f.read_bytes()
                if status in (301, 302):
                    self.send_response(status)
                    self.send_header("Location", body.decode())
                    self.end_headers()
                    return
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def build(out, site_base: str, **kw) -> dict:
    """Snapshot of the fixture site with no delay (offline test)."""
    from contextbridge.snapshot import snapshot
    kw.setdefault("delay", 0)
    return snapshot(out, site=site_base + "/", name="Kesselbrook Bike Works", **kw)
