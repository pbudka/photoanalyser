"""Tiny local server for the report: serves the HTML pages and stores stage marks in the cache database.

Bound to 127.0.0.1 only. Only the generated .html pages and two API endpoints are exposed (never the
database itself). Writes require a JSON content type, a matching Host and (if sent) a matching Origin,
so other websites open in the same browser cannot change your marks.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .cache import Cache

KEY_RE = re.compile(r"^.{1,500}\|(pruned|processed|generated|selected)$", re.S)
MAX_BODY = 4096


class _Handler(BaseHTTPRequestHandler):
    server_version = "photoanalyser"

    def log_message(self, *args) -> None:  # keep the terminal quiet
        pass

    # --- helpers
    def _allowed_hosts(self) -> set[str]:
        port = self.server.server_address[1]
        return {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _send(self, code: int, body: bytes, ctype: str, nostore: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if nostore:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json", nostore=True)

    # --- routes
    def do_GET(self) -> None:
        if self.headers.get("Host") not in self._allowed_hosts():
            return self._json(403, {"error": "bad host"})
        path = urlparse(self.path).path
        if path == "/api/marks":
            cache = Cache(self.server.db_path)
            try:
                return self._json(200, {k: True for k in cache.marks()})
            finally:
                cache.close()
        name = "index.html" if path in ("", "/") else path.lstrip("/")
        f = self.server.out_dir / name
        if "/" in name or "\\" in name or not name.endswith(".html") or not f.is_file():
            return self._json(404, {"error": "not found"})
        self._send(200, f.read_bytes(), "text/html; charset=utf-8", nostore=True)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/mark":
            return self._json(404, {"error": "not found"})
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        if host not in self._allowed_hosts() or (origin is not None and origin != f"http://{host}"):
            return self._json(403, {"error": "forbidden origin"})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._json(415, {"error": "JSON required"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= MAX_BODY:
                raise ValueError
            data = json.loads(self.rfile.read(n))
            key, done = data["key"], data["done"]
            if not (isinstance(key, str) and KEY_RE.match(key) and isinstance(done, bool)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self._json(400, {"error": "bad request"})
        cache = Cache(self.server.db_path)
        try:
            cache.set_mark(key, done)
            cache.commit()
        finally:
            cache.close()
        self._json(200, {"ok": True})


def make_server(out_dir: Path, db_path: Path, port: int = 0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    server.out_dir = Path(out_dir).resolve()
    server.db_path = Path(db_path)
    return server


def serve_main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="photoanalyser serve",
                                 description="Serve the report locally so stage ticks can be saved.")
    ap.add_argument("--out", required=True, type=Path, help="report directory produced by an analysis run")
    ap.add_argument("--cache", type=Path, help="database holding the marks (default: <out>/cache.sqlite)")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    if not (a.out / "index.html").is_file():
        print(f"no report in {a.out}; run the analysis first", file=sys.stderr)
        return 2
    server = make_server(a.out, a.cache or a.out / "cache.sqlite", a.port)
    print(f"report at http://127.0.0.1:{server.server_address[1]}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
