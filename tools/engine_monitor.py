import os
import re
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
SPARKS = "\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"
S = {
    "m": "qwen3.5-9b",
    "p": 0.0,
    "w": False,
    "tps": 0.0,
    "act": 0.0,
    "hist": deque([0.0] * 32, maxlen=32),
    "logs": deque(maxlen=4),
    "g": 0,
    "vu": 0,
    "vt": 8151,
    "t": 0,
    "pw": 0.0,
}
L = threading.Lock()


def gpu_loop():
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
        time.sleep(0.8)


def sse_loop():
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
                                S["logs"].append("\x1b[38;2;0;255;136m[DONE] Prompt 1.00\x1b[0m")
                        elif m := RE_TPS.search(ln):
                            t = float(m.group(1))
                            S["tps"], S["act"] = t, time.time()
                            S["hist"].append(t)
                            S["logs"].append(f"\x1b[1;38;2;0;255;136m[SPEED] {t:5.1f} tok/s\x1b[0m")
                        elif "Health check passed" in ln:
                            if m := RE_MOD.search(ln):
                                S["m"] = m.group(1)
                            S["logs"].append(f"\x1b[38;2;0;229;255m[READY] {S['m']}\x1b[0m")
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
                act = S["w"] or (time.time() - S["act"]) < 2.2 or S["g"] > 35
                mx = max([1.0] + list(S["hist"]))
                spk = "".join(SPARKS[min(7, int((v / mx) * 7.99))] for v in S["hist"])
                tag = (
                    "\x1b[1;38;2;255;23;68m\u26a1 BATTLE\x1b[0m"
                    if act
                    else "\x1b[38;2;0;229;255m\u2726 READY\x1b[0m"
                )
                out = (
                    [
                        f"\x1b[1;38;2;255;224;0m\u26a1 PIKACHU\x1b[0m vs \x1b[1;38;2;255;109;0m\U0001f525 CHARMANDER\x1b[0m  \x1b[1;36m[:8080]\x1b[0m {tag}",  # noqa: E501
                        f"\x1b[90m  Model:\x1b[0m \x1b[1;37m{S['m']}\x1b[0m  \x1b[90mSpeed:\x1b[0m \x1b[1;38;2;0;255;136m{S['tps']:5.1f} tok/s\x1b[0m",  # noqa: E501
                        "",
                    ]
                    + arena_rows(tick, act)
                    + [
                        "",
                        f"  \x1b[38;2;0;229;255mGPU \x1b[0m [{bar_str(S['g'] / 100)}] {S['g']:3d}% {S['t']}\u00b0C {S['pw']:4.0f}W",  # noqa: E501
                        f"  \x1b[38;2;255;224;0mVRAM\x1b[0m [{bar_str(S['vu'] / S['vt'])}] {S['vu']}/{S['vt']} MB",  # noqa: E501
                        f"  \x1b[38;2;255;109;0mPROG\x1b[0m [{bar_str(S['p'])}] {S['p']:4.2f}",
                        f"  \x1b[38;2;0;255;136mFLOW\x1b[0m \x1b[38;2;0;229;255m{spk}\x1b[0m",
                    ]
                    + [f"  {x}" for x in S["logs"]]
                )
            sys.stdout.write("\x1b[H" + "\n".join(f"\x1b[2K{ln}" for ln in (out + [""] * 20)[:20]))
            sys.stdout.flush()
            tick += 1
            time.sleep(0.1)
    finally:
        sys.stdout.write("\x1b[?25h\x1b[0m\n")


if __name__ == "__main__":
    main()
