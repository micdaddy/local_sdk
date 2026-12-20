"""Mobile HUD server with /api proxy to Start-Router (:8080) and token-protected --lan mode."""

from __future__ import annotations

import argparse
import hmac
import secrets
import socket
import sys
import urllib.parse
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1]))
from tools.mobile_qr import build_mobile_url, encode_qr_matrix, render_qr_terminal  # noqa: E402

HUD_TOKEN = ""


class MobileHudHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def _authorized(self) -> bool:
        if self.client_address[0] in ("127.0.0.1", "::1") or not HUD_TOKEN:
            return True
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("token", [""])[0]
        auth = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        hdr = self.headers.get("X-HUD-Token") or auth
        return hmac.compare_digest(q or hdr, HUD_TOKEN)

    def _proxy(self) -> None:
        if not self._authorized():
            return self.send_error(401, "Invalid or missing HUD token")
        clean_path = urllib.parse.urlsplit(self.path).path.removeprefix("/api")
        target = "http://127.0.0.1:8080" + clean_path
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(target, data=body, method=self.command)
        if self.headers.get("Content-Type"):
            req.add_header("Content-Type", self.headers["Content-Type"])
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read()
                ctype = resp.headers.get("Content-Type", "application/json")
                self.send_response(resp.status)
                self.send_header("Content-Type", ctype)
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
    global HUD_TOKEN
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8085)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--lan", action="store_true", help="Bind LAN IP with bearer token auth")
    args = ap.parse_args()
    host = socket.gethostbyname(socket.gethostname()) if args.lan else args.host
    HUD_TOKEN = secrets.token_urlsafe(16) if host not in ("127.0.0.1", "::1") else ""
    url = build_mobile_url(port=args.port) + (f"?token={HUD_TOKEN}" if HUD_TOKEN else "")
    print(f"Mobile HUD ({host}): {url}\n{render_qr_terminal(encode_qr_matrix(url))}")
    ThreadingHTTPServer((host, args.port), MobileHudHandler).serve_forever()


if __name__ == "__main__":
    main()