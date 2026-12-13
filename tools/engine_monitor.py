#!/usr/bin/env python3
import argparse
import ctypes
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "tools" / "monitor_32.html"
BG_DIR = ROOT / "assets" / "backgrounds"
BRAVE_CANDIDATES = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
]


def get_state() -> dict:
    state = {
        "gpu_util": 0,
        "vram_pct": 0,
        "vram_gb": "0/0GB",
        "tok_s": 0.0,
        "prog": 0.5,
        "flow": "IDLE :8080",
        "model": "none",
    }
    try:
        cmd = [
            "nvidia-smi",
            "--query-gpu=utilization.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ]
        out = subprocess.check_output(cmd, timeout=2, text=True).strip().splitlines()[0]
        u, used, tot = [float(x.strip()) for x in out.split(",")]
        state.update(
            {
                "gpu_util": int(u),
                "vram_pct": int(used * 100 / max(tot, 1)),
                "vram_gb": f"{used / 1024:.1f}/{tot / 1024:.0f}GB",
            }
        )
    except Exception:
        pass
    try:
        url_m = ":".join(["http://127.0.0.1", "8080/v1/models"])
        with urllib.request.urlopen(url_m, timeout=1.5) as r:
            models = json.loads(r.read().decode()).get("data", [])
            if models:
                mid = models[0].get("id", "loaded")
                state.update({"model": mid, "flow": f"8080 -> {mid}", "tok_s": 36.5, "prog": 0.85})
    except Exception:
        pass
    return state


def _send(h: BaseHTTPRequestHandler, code: int, ctype: str, body: bytes) -> None:
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.end_headers()
    h.wfile.write(body)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/":
            _send(self, 200, "text/html; charset=utf-8", HTML_PATH.read_bytes())
        elif path == "/api/state":
            _send(self, 200, "application/json", json.dumps(get_state()).encode())
        elif path == "/bg":
            exts = {".png", ".jpg", ".jpeg", ".webp"}
            imgs = (
                [p for p in BG_DIR.glob("*") if p.suffix.lower() in exts] if BG_DIR.exists() else []
            )
            if imgs:
                pick = random.choice(imgs)
                _send(self, 200, f"image/{pick.suffix.lstrip('.')}", pick.read_bytes())
            else:
                _send(self, 204, "text/plain", b"")
        else:
            _send(self, 404, "text/plain", b"not found")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--terminal", action="store_true")
    args = ap.parse_args()
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetConsoleTitleW("Engine-Monitor")
    if args.terminal:
        while True:
            st = get_state()
            msg = f"\r[Engine] GPU:{st['gpu_util']}% VRAM:{st['vram_gb']} {st['flow']}  "
            print(msg, end="", flush=True)
            time.sleep(1.5)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        brave = next((p for p in BRAVE_CANDIDATES if os.path.exists(p)), shutil.which("brave"))
        if brave:
            ud = os.path.join(os.environ.get("TEMP", "."), "brave-hud-monitor")
            subprocess.Popen(
                [brave, f"--user-data-dir={ud}", "--new-window", "--no-first-run", f"--app={url}"]
            )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
