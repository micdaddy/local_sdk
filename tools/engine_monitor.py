import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from monitor_art import arena_rows, bar_str

if os.name == "nt":
    os.system("")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

RE_PROG, RE_TPS, RE_MOD = (
    re.compile(r"progress\s*=\s*([01](?:\.\d+)?)"),
    re.compile(r"([\d.]+)\s*tokens per second"),
    re.compile(r"<([^>]+)>"),
)
S = {
    "m": "auto-detecting...",
    "p": 0.0,
    "w": False,
    "tps": 0.0,
    "peak": 60.0,
    "xp": 0,
    "act": 0.0,
    "logs": deque(maxlen=3),
    "g": 0,
    "vu": 0,
    "vt": 8151,
    "t": 0,
    "pw": 0.0,
}
L = threading.Lock()


def gpu_loop(cols=64):
    cmd = [
        "nvidia-smi",
        "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
        "--format=csv,noheader,nounits",
    ]
    while True:
        try:
            p = [
                x.strip()
                for x in subprocess.check_output(cmd, timeout=2, stderr=subprocess.DEVNULL)
                .decode()
                .splitlines()[0]
                .split(",")
            ]
            with L:
                S.update(
                    {
                        "g": int(float(p[0])),
                        "vu": int(float(p[1])),
                        "vt": max(1, int(float(p[2]))),
                        "t": int(float(p[3])),
                        "pw": float(p[4]),
                    }
                )
        except Exception:
            pass
        try:
            with urllib.request.urlopen("http://" + "127.0.0.1:8080/v1/models", timeout=1.5) as r:
                if data := json.loads(r.read().decode("utf-8", errors="replace")).get("data", []):
                    with L:
                        S["m"] = str(data[0].get("id", S["m"]))
        except Exception:
            pass
        time.sleep(1.0)


def sse_loop(cols=64):
    while True:
        try:
            req = urllib.request.Request(
                "http://" + "127.0.0.1:8080/logs/stream", headers={"Accept": "text/event-stream"}
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                for raw in resp:
                    ln = raw.decode("utf-8", errors="replace").strip().removeprefix("data:").strip()
                    if not ln or "periodic check" in ln or "running monitors" in ln:
                        continue
                    with L:
                        if m := RE_PROG.search(ln):
                            v = float(m.group(1))
                            S["p"], S["w"], S["act"] = v, v < 0.999, time.time()
                            if v >= 0.999:
                                S["xp"] += 1
                                S["logs"].append("\x1b[38;2;0;255;136m[DONE] Prompt 1.00\x1b[0m")
                        elif m := RE_TPS.search(ln):
                            t = float(m.group(1))
                            S["tps"], S["act"], S["xp"] = t, time.time(), S["xp"] + 1
                            S["peak"] = max(S["peak"], t)
                            S["logs"].append(f"\x1b[1;38;2;0;255;136m[SPEED] {t:5.1f} tok/s\x1b[0m")
                        elif m := RE_MOD.search(ln):
                            S["m"] = m.group(1)
        except Exception:
            time.sleep(1.0)


def main():
    threading.Thread(target=gpu_loop, daemon=True).start()
    threading.Thread(target=sse_loop, daemon=True).start()
    sys.stdout.write("\x1b[?25l\x1b[2J")
    tick = 0
    try:
        while True:
            with L:
                cols, rows = shutil.get_terminal_size((64, 24))
                act = S["w"] or (time.time() - S["act"]) < 2.2 or S["g"] > 35
                art, lbl, (pw_sc, cw_sc), cameo, assist = arena_rows(
                    tick, act, min(2, (S["xp"] + (tick // 64)) // 2), cols
                )
                bw = max(16, cols - 28)
                fr = min(1.0, S["tps"] / max(1.0, S["peak"]))
                tag = (
                    "\x1b[1;38;2;255;23;68m\u26a1 BATTLE\x1b[0m"
                    if act
                    else "\x1b[38;2;0;229;255m\u2726 PATROL\x1b[0m"
                )
                out = (
                    [
                        f"\x1b[1;38;2;255;224;0m\u26a1 {lbl}\x1b[0m  \x1b[1;36m[:8080]\x1b[0m {tag}",  # noqa: E501
                        f"\x1b[90m  Model:\x1b[0m \x1b[1;37m{S['m']}\x1b[0m  \x1b[90mSpeed:\x1b[0m \x1b[1;38;2;0;255;136m{S['tps']:5.1f} tok/s\x1b[0m",  # noqa: E501
                    ]
                    + art
                    + [
                        f"  \x1b[38;2;0;229;255mGPU \x1b[0m [{bar_str(S['g'] / 100, bw)}] {S['g']:3d}% {S['t']}\u00b0C {S['pw']:4.0f}W",  # noqa: E501
                        f"  \x1b[38;2;255;224;0mVRAM\x1b[0m [{bar_str(S['vu'] / S['vt'], bw)}] {S['vu']}/{S['vt']} MB",  # noqa: E501
                        f"  \x1b[38;2;255;109;0mPROG\x1b[0m [{bar_str(S['p'], bw)}] {S['p']:4.2f}",
                        f"  \x1b[38;2;0;255;136mFLOW\x1b[0m [{bar_str(fr, bw)}] {S['tps']:4.1f}/{S['peak']:4.1f} t/s",  # noqa: E501
                    ]
                    + [f"  {x}" for x in S["logs"]]
                )
            sys.stdout.write(
                "\x1b[H"
                + "\n".join(
                    f"{ln}\x1b[K" for ln in (out + [""] * max(27, rows - 1))[: max(27, rows - 1)]
                )
            )
            sys.stdout.flush()
            tick += 1
            time.sleep(0.18)
    finally:
        sys.stdout.write("\x1b[?25h\x1b[0m\n")


if __name__ == "__main__":
    main()
