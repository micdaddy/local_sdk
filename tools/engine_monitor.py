#!/usr/bin/env python3
import argparse
import ctypes
import json
import os
import pathlib
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from monitor_art import PAL, STAGES, arena_rgba  # noqa: E402
from nes_cameos import CAMEOS, DUCK_FRAMES, PRINCESS_SHREK  # noqa: E402

from local_sdk.ports import get_port, pick_port, register_port  # noqa: E402

HTML_PATH = ROOT / "tools" / "monitor_32.html"
BG_DIR = ROOT / "assets" / "backgrounds"
BRAVE_CANDIDATES = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
]
RE_PROG = re.compile(r"progress\s*=\s*([01](?:\.\d+)?)")
RE_TPS = re.compile(r"([\d.]+)\s*tokens per second")
RE_MOD = re.compile(r"<([^>]+)>")
STATE = {
    "gpu_util": 0,
    "vram_pct": 0,
    "vram_gb": "0.0/8GB",
    "temp": 0,
    "power": 0.0,
    "tok_s": 0.0,
    "peak": 60.0,
    "prog": 0.0,
    "xp": 0,
    "flow": "IDLE :8080",
    "agent": "none",
    "last_tok_ts": 0.0,
    "model": "none",
    "logs": [],
}
LOGS = deque(maxlen=4)
LOCK = threading.Lock()


def _hex_pal() -> dict[str, str]:
    out = {}
    for k, v in PAL.items():
        if v:
            hc = f"#{v[0]:02x}{v[1]:02x}{v[2]:02x}"
            out[k] = hc
            if k.startswith("N_"):
                out[k[2:]] = hc
    return out


SPRITES_JSON = json.dumps(
    {
        "pal": _hex_pal(),
        "stages": [{"title": s[0], "left": s[1], "right": s[2]} for s in STAGES],
        "cameos": [{"name": c[0], "f1": c[1], "f2": c[2]} for c in CAMEOS],
        "ducks": DUCK_FRAMES,
        "shrek": PRINCESS_SHREK,
    }
).encode("utf-8")


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_cli_agent_hb() -> tuple[bool, str]:
    try:
        hb = Path.home() / ".local_sdk" / "agent_state.json"
        if not hb.exists():
            return False, ""
        d = json.loads(hb.read_text(encoding="utf-8"))
        st = str(d.get("status", "READY")).upper()
        fresh = (time.time() - float(d.get("ts", 0.0))) <= 30.0
        if st not in ("READY", "IDLE", "") and fresh and _pid_alive(int(d.get("pid", 0))):
            return True, str(d.get("activity", st))
    except Exception:
        pass
    if os.name == "nt":
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", "IMAGENAME eq python.exe", "/V", "/FO", "CSV"],
                timeout=1.5,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            if "Aider-Agent" in out:
                return True, "Aider-Agent"
        except Exception:
            pass
    return False, ""


def _pretty_activity(raw: str) -> str:
    clean = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not clean:
        return "WORKING"
    return clean[:42] + ("..." if len(clean) > 42 else "")


def _gpu_worker() -> None:
    cmd = [
        "nvidia-smi",
        "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
        "--format=csv,noheader,nounits",
    ]
    pass
    while True:
        try:
            raw = subprocess.check_output(cmd, timeout=2, stderr=subprocess.DEVNULL, text=True)
            p = [x.strip() for x in raw.strip().splitlines()[0].split(",")]
            u, used, tot = int(float(p[0])), int(float(p[1])), max(1, int(float(p[2])))
            with LOCK:
                STATE.update(
                    {
                        "gpu_util": u,
                        "vram_pct": int(used * 100 / tot),
                        "vram_gb": f"{used / 1024:.1f}/{tot / 1024:.1f}GB",
                        "temp": int(float(p[3])),
                        "power": float(p[4]),
                    }
                )
        except Exception:
            pass
        r_port = get_port("router", 8080)
        a_port = get_port("agent", 8092)
        STATE["router_port"] = r_port
        STATE["agent_port"] = a_port
        try:
            url_r = f"http://127.0.0.1:{r_port}/running"
            with urllib.request.urlopen(url_r, timeout=1.2) as r:
                rn = json.loads(r.read().decode()).get("running", [])
            if rn:
                it = rn[0]
                raw_m = str(it.get("model", it) if isinstance(it, dict) else it)
                short_m = re.sub(r"-Uncensored.*$|-UD-Q.*$|-Q\d+_K.*$", "", raw_m, flags=re.I)
                with LOCK:
                    STATE.update({"model": short_m, "flow": short_m})
            else:
                with LOCK:
                    STATE.update({"model": "none", "flow": "COLD (:8080)"})
        except Exception:
            pass
        try:
            url_a = f"http://127.0.0.1:{a_port}/api/status"
            with urllib.request.urlopen(url_a, timeout=1.0) as r:
                info = json.loads(r.read().decode())
                st = str(info.get("status", "READY")).upper()
                act_txt = str(info.get("activity", "")).strip()
                busy = (
                    (st not in ("READY", "IDLE", ""))
                    or (act_txt.lower() not in ("", "ready", "idle"))
                    or (float(info.get("tps", 0.0) or 0.0) > 0.1)
                )
                with LOCK:
                    STATE["working"] = busy
                    if busy:
                        tps = float(info.get("tps", 0.0) or 0.0)
                        if tps > 0:
                            STATE["tok_s"] = tps
                            STATE["peak"] = max(float(STATE.get("peak", 60.0)), tps)
                            STATE["last_tok_ts"] = time.time()
                            spd_ln = f"[SPEED] {tps:5.1f} tok/s"
                            if not LOGS or not LOGS[-1].startswith("[SPEED]"):
                                LOGS.append(spd_ln)
                            else:
                                LOGS[-1] = spd_ln
                        label = _pretty_activity(act_txt or st)
                        STATE["agent"] = f"Aider-Agent (:8092) - {label}"
                        STATE["flow"] = label
                        if not LOGS or LOGS[-1] != label:
                            LOGS.append(label)
                            STATE["xp"] += 1
                            STATE["logs"] = list(LOGS)
                    else:
                        STATE["agent"] = "Aider-Agent (:8092) - READY"
                        if LOGS:
                            LOGS.clear()
                            STATE["logs"] = []
                        if time.time() - float(STATE.get("last_tok_ts", 0.0)) > 2.5:
                            STATE["tok_s"] = 0.0
                            STATE["prog"] = 0.0
                            STATE["flow"] = f"8080 -> {STATE.get('model', 'ready')}"
        except Exception:
            hb_busy, hb_act = _read_cli_agent_hb()
            with LOCK:
                STATE["working"] = hb_busy
                if hb_busy:
                    lbl = _pretty_activity(hb_act or "WORKING")
                    STATE["agent"] = f"Agent (CLI) - {lbl}"
                    STATE["flow"] = lbl
                else:
                    STATE["agent"] = "Aider-Agent - READY"
        time.sleep(0.5)


def _sse_worker() -> None:
    url_s = ":".join(["http://127.0.0.1", "8080/logs/stream"])
    while True:
        try:
            req = urllib.request.Request(url_s, headers={"Accept": "text/event-stream"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                for raw in resp:
                    ln = raw.decode("utf-8", errors="replace").strip().removeprefix("data:").strip()
                    if not ln or "periodic check" in ln or "running monitors" in ln:
                        continue
                    with LOCK:
                        if m := RE_PROG.search(ln):
                            v = float(m.group(1))
                            STATE["prog"] = v
                            if v >= 0.999:
                                STATE["xp"] += 1
                                LOGS.append("[DONE] Prompt 1.00")
                        elif m := RE_TPS.search(ln):
                            t = float(m.group(1))
                            STATE["last_tok_ts"] = time.time()
                            STATE["tok_s"], STATE["xp"], STATE["peak"] = (
                                t,
                                STATE["xp"] + 1,
                                max(STATE["peak"], t),
                            )
                            LOGS.append(f"[SPEED] {t:5.1f} tok/s")
                        elif m := RE_MOD.search(ln):
                            STATE["model"] = m.group(1)
                        STATE["logs"] = list(LOGS)
        except Exception:
            time.sleep(1.0)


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
            with LOCK:
                body = json.dumps(STATE).encode("utf-8")
            _send(self, 200, "application/json", body)
        elif path == "/api/frame":
            with LOCK:
                recent = (time.time() - float(STATE.get("last_tok_ts", 0.0))) <= 2.5
                act = bool(STATE.get("working") or recent)
                evo = min(2, int(STATE.get("xp", 0)) // 4)
            w, h, raw, meta = arena_rgba(
                int(time.time() * 14), act, evo_stage=evo, cols=96, art_rows=24
            )
            h_b = json.dumps(meta).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Meta", h_b.decode("utf-8"))
            self.end_headers()
            self.wfile.write(raw)
        elif path == "/api/sprites":
            _send(self, 200, "application/json", SPRITES_JSON)
        elif path.startswith("/sprite/"):
            fn = pathlib.Path(path.removeprefix("/sprite/")).name
            sp_file = ROOT / "assets" / "sprites" / fn
            if sp_file.is_file():
                ext = sp_file.suffix.lstrip(".").lower()
                ctype = "application/json" if ext == "json" else f"image/{ext}"
                _send(self, 200, ctype, sp_file.read_bytes())
            else:
                _send(self, 404, "text/plain", b"not found")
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


def _snap_brave_portrait(title_sub: str, bottom: bool = False) -> None:
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    dwm = ctypes.windll.dwmapi
    try:
        u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    mons: list[tuple[int, int, int, int]] = []
    cb_t = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def _cb(hm, hdc, lprect, lp):
        r = lprect.contents
        if (r.bottom - r.top) > (r.right - r.left):
            mons.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    u32.EnumDisplayMonitors(0, 0, cb_t(_cb), 0)
    if not mons:
        return
    mx, my, mw, mh = mons[0]
    ty = my + (mh // 2 if bottom else 0)
    th = (mh - (mh // 2)) if bottom else (mh // 2)
    w_cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    for _ in range(40):
        found = []

        def _wcb(hwnd, lp):
            if u32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(256)
                u32.GetWindowTextW(hwnd, buf, 256)
                if title_sub.lower() in buf.value.lower():
                    pid = wintypes.DWORD()
                    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    hproc = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
                    is_brave = False
                    if hproc:
                        exe = ctypes.create_unicode_buffer(260)
                        sz = wintypes.DWORD(260)
                        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(
                            hproc, 0, exe, ctypes.byref(sz)
                        )
                        if ok:
                            is_brave = exe.value.lower().endswith("brave.exe")
                        ctypes.windll.kernel32.CloseHandle(hproc)
                    if is_brave:
                        found.append(hwnd)
            return True

        u32.EnumWindows(w_cb_t(_wcb), 0)
        if found:
            for delay in (0.05, 0.45, 1.1):
                time.sleep(delay)
                for h in found:
                    if u32.IsIconic(h):
                        u32.ShowWindow(h, 4)
                    u32.SetWindowPos(h, 0, mx, ty, mw, th, 0x0054)
                    wr, fr = wintypes.RECT(), wintypes.RECT()
                    if (
                        u32.GetWindowRect(h, ctypes.byref(wr))
                        and dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(fr), ctypes.sizeof(fr))
                        == 0
                    ):
                        ax = mx - (fr.left - wr.left)
                        ay = ty - (fr.top - wr.top)
                        aw = mw + (fr.left - wr.left) + (wr.right - fr.right)
                        ah = th + (fr.top - wr.top) + (wr.bottom - fr.bottom)
                        u32.SetWindowPos(h, 0, ax, ay, aw, ah, 0x0054)

                    class _FW(ctypes.Structure):
                        _fields_ = [
                            ("cbSize", wintypes.UINT),
                            ("hwnd", wintypes.HWND),
                            ("dwFlags", wintypes.DWORD),
                            ("uCount", wintypes.UINT),
                            ("dwTimeout", wintypes.DWORD),
                        ]

                    fw = _FW(ctypes.sizeof(_FW), h, 0, 0, 0)
                    u32.FlashWindowEx(ctypes.byref(fw))
            return
        time.sleep(0.15)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    threading.Thread(target=_gpu_worker, daemon=True).start()
    threading.Thread(target=_sse_worker, daemon=True).start()
    bound = pick_port(args.port, env_var="LOCAL_SDK_MONITOR_PORT")
    register_port("monitor", bound)
    srv = ThreadingHTTPServer(("127.0.0.1", bound), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{bound}"
    if not args.no_browser:
        brave = next((p for p in BRAVE_CANDIDATES if os.path.exists(p)), shutil.which("brave"))
        if brave:
            ud = os.path.join(os.environ.get("TEMP", "."), "brave-hud-monitor")
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 4
            subprocess.Popen(
                [brave, f"--user-data-dir={ud}", "--new-window", "--no-first-run", f"--app={url}"],
                startupinfo=si,
            )
    threading.Thread(
        target=_snap_brave_portrait, args=("Engine-Monitor", True), daemon=True
    ).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
