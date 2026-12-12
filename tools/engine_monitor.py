import os
import re
import sys
import time
import urllib.request

if os.name == "nt":
    os.system("")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

RE_PROG = re.compile(r"progress\s*=\s*([01](?:\.\d+)?)")
RE_TPS = re.compile(r"([\d.]+)\s*tokens per second")
RE_MODEL = re.compile(r"<([^>]+)>")

STOPS = [
    (0.00, (0, 229, 255)),
    (0.45, (255, 224, 0)),
    (0.80, (255, 109, 0)),
    (0.99, (255, 23, 68)),
    (1.00, (0, 255, 136)),
]

def lerp(t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    for i in range(len(STOPS) - 1):
        t0, c0 = STOPS[i]
        t1, c1 = STOPS[i + 1]
        if t0 <= t <= t1:
            f = (t - t0) / max(1e-6, t1 - t0)
            return (
                int(c0[0] + (c1[0] - c0[0]) * f),
                int(c0[1] + (c1[1] - c0[1]) * f),
                int(c0[2] + (c1[2] - c0[2]) * f),
            )
    return STOPS[-1][1]

def render_progress(val: float, width: int = 24) -> str:
    val = max(0.0, min(1.0, val))
    filled = int(round(val * width))
    cells = []
    for i in range(width):
        r, g, b = lerp(i / max(1, width - 1))
        if i < filled:
            cells.append(f"\x1b[38;2;{r};{g};{b}mÃƒÂ¢Ã¢â‚¬â€œÃ‹â€ \x1b[0m")
        else:
            cells.append("\x1b[38;2;55;60;72mÃƒÂ¢Ã¢â‚¬â€œÃ¢â‚¬Ëœ\x1b[0m")
    er, eg, eb = lerp(val)
    badge = " DONE ÃƒÂ¢Ã…Â¡Ã‚Â¡" if val >= 0.999 else " WORKING"
    return f"\r\x1b[2K  [{''.join(cells)}] \x1b[1;38;2;{er};{eg};{eb}m{val:4.2f}{badge}\x1b[0m"

def banner() -> None:
    print("\x1b[1;38;2;255;224;0m  ÃƒÂ¢Ã…Â¡Ã‚Â¡ PIKACHU\x1b[0m & \x1b[1;38;2;255;109;0mÃƒÂ°Ã…Â¸Ã¢â‚¬ÂÃ‚Â¥ CHARMANDER\x1b[0m \x1b[1;36mENGINE MONITOR (:8080)\x1b[0m")  # noqa: E501
    print("\x1b[90m  Tracking prompt progress (0.00 -> 1.00), tok/s, and model swaps...\x1b[0m\n")

def stream_loop(url: str = "http://" + "127.0.0.1" + ":8080/logs/stream") -> None:
    banner()
    in_prog = False
    while True:
        try:
            req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    if line.startswith("data:"):
                        line = line[5:].strip()
                    if "performance: periodic check" in line or "performance: running monitors" in line:  # noqa: E501
                        continue

                    m_prog = RE_PROG.search(line)
                    if m_prog:
                        val = float(m_prog.group(1))
                        sys.stdout.write(render_progress(val))
                        sys.stdout.flush()
                        in_prog = True
                        if val >= 0.999:
                            sys.stdout.write("\n")
                            sys.stdout.flush()
                            in_prog = False
                        continue

                    if in_prog:
                        sys.stdout.write("\n")
                        sys.stdout.flush()
                        in_prog = False

                    m_tps = RE_TPS.search(line)
                    if m_tps:
                        tps = float(m_tps.group(1))
                        print(f"\x1b[1;38;2;0;255;136m  [SPEED] {tps:5.1f} tok/s\x1b[0m  \x1b[90m{line[-60:]}\x1b[0m")  # noqa: E501
                    elif "Health check passed" in line:
                        m_mod = RE_MODEL.search(line)
                        name = m_mod.group(1) if m_mod else "model"
                        print(f"\x1b[38;2;0;229;255m  [READY] {name}\x1b[0m")
                    elif "[WARN]" in line or "[ERROR]" in line:
                        print(f"\x1b[38;2;255;109;0m  {line}\x1b[0m")
                    elif "listening on" in line or "starting" in line.lower() or "loading" in line.lower():  # noqa: E501
                        print(f"\x1b[38;2;255;224;0m  {line}\x1b[0m")
        except Exception:
            time.sleep(1.0)

if __name__ == "__main__":
    stream_loop()
