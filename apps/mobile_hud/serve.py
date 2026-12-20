"""LAN mobile HUD server with /api proxy to Start-Router (:8080) and terminal QR."""

from __future__ import annotations

import argparse
import sys
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1]))
from tools.mobile_qr import build_mobile_url, encode_qr_matrix, render_qr_terminal  # noqa: E402


class MobileHudHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def _proxy(self) -> None:
        target = "http://127.0.0.1:8080" + self.path.removeprefix("/api")
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(target, data=body, method=self.command)
        if self.headers.get("Content-Type"):
            req.add_header("Content-Type", self.headers["Content-Type"])
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read()
                self.send_response(resp.status)
                self.send_header(
                    "Content-Type", resp.headers.get("Content-Type", "application/json")
                )
                self.end_headers()
                self.wfile.write(data)
        except Exception as exc:
            self.send_response(502)
            self.end_headers()
            self.wfile.write(f'{{"error": "{exc}"}}'.encode())

    def do_GET(self):
        return self._proxy() if self.path.startswith("/api/") else super().do_GET()
    def do_POST(self):
        return self._proxy() if self.path.startswith("/api/") else self.send_error(405)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8085)
    args = ap.parse_args()
    url = build_mobile_url(port=args.port)
    print(f"Mobile HUD: {url}\n{render_qr_terminal(encode_qr_matrix(url))}")
    ThreadingHTTPServer(("127.0.0.1", args.port), MobileHudHandler).serve_forever()


if __name__ == "__main__":
    main()
