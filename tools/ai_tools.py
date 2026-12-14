import os
import platform
import shutil
import socket
import string
import subprocess
import sys

IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"


def run_cmd(cmd):
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True).strip()
    except Exception:
        return ""


def get_gpu_info():
    if shutil.which("nvidia-smi"):
        out = run_cmd(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ]
        )
        if out:
            lines = []
            for line in out.splitlines():
                p = [x.strip() for x in line.split(",")]
                if len(p) >= 4:
                    lines.append(f"  {p[0]} : {p[1]} MB / {p[2]} MB VRAM ({p[3]}% GPU load)")
            if lines:
                return "\n".join(lines)
    if shutil.which("rocm-smi"):
        if run_cmd(["rocm-smi", "--showmeminfo", "vram", "--csv"]):
            return "  AMD ROCm GPU detected (see rocm-smi for detailed VRAM)"
    if IS_MAC:
        chip = run_cmd(["sysctl", "-n", "machdep.cpu.brand_string"]) or "Apple Silicon"
        return f"  {chip} (Unified Memory shared with System RAM)"
    if IS_WIN:
        ps = run_cmd(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
            ]
        )
        if ps:
            return "\n".join(
                f"  {g.strip()} (Shared/System VRAM)" for g in ps.splitlines() if g.strip()
            )
    return "  No dedicated GPU telemetry tool found (CPU/Unified mode)"


def get_ram_info():
    if IS_WIN:
        out = run_cmd(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                '$o=Get-CimInstance Win32_OperatingSystem; Write-Output "$($o.TotalVisibleMemorySize) $($o.FreePhysicalMemory)"',  # noqa: E501
            ]
        )
        if out:
            tot_kb, free_kb = map(float, out.split())
            tot, free = round(tot_kb / 1048576, 1), round(free_kb / 1048576, 1)
            return f"  Used: {round(tot - free, 1)} GB / {tot} GB  (Free: {free} GB)"
    elif IS_MAC:
        tot_b = float(run_cmd(["sysctl", "-n", "hw.memsize"]) or 0)
        vm = run_cmd(["vm_stat"])
        free_pages = sum(
            int("".join(ch for ch in line.split(":")[1] if ch.isdigit()) or 0)
            for line in vm.splitlines()
            if any(k in line for k in ("Pages free:", "Pages inactive:", "Pages speculative:"))
        )
        tot, free = round(tot_b / (1024**3), 1), round((free_pages * 16384) / (1024**3), 1)
        return f"  Used: {round(max(tot - free, 0), 1)} GB / {tot} GB  (Free: {free} GB)"
    else:
        try:
            mem = {
                line.split(":")[0]: float(line.split(":")[1].strip().split()[0])
                for line in open("/proc/meminfo")
            }
            tot, free = (
                round(mem["MemTotal"] / 1048576, 1),
                round(mem.get("MemAvailable", mem.get("MemFree", 0)) / 1048576, 1),
            )
            return f"  Used: {round(tot - free, 1)} GB / {tot} GB  (Free: {free} GB)"
        except Exception:
            pass
    return "  RAM info unavailable"


def list_ai_procs():
    results = []
    if IS_WIN:
        cmd = 'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId)|$($_.Name)|$([math]::Round($_.WorkingSetSize/1MB,1))|$($_.CommandLine)" }'  # noqa: E501
        for line in run_cmd(["powershell", "-NoProfile", "-Command", cmd]).splitlines():
            parts = line.split("|", 3)
            if len(parts) < 4:
                continue
            pid, name, ram, cl = parts
            nl, cll = name.lower(), cl.lower()
            if nl in (
                "llama-swap.exe",
                "llama-server.exe",
                "llama-cli.exe",
                "ollama.exe",
                "aider.exe",
                "autohotkey64.exe",
            ) or (
                nl == "python.exe"
                and any(
                    k in cll
                    for k in (
                        "mix_router.py",
                        "router.py",
                        "llama",
                        "server",
                        "8080",
                        "aider",
                        "local_sdk",
                        "orchestra",
                        "agent",
                    )
                )
            ):
                results.append((pid, name, ram, cl[:75]))
    else:
        for line in run_cmd(["ps", "-eo", "pid,rss,comm,args"]).splitlines()[1:]:
            parts = line.strip().split(None, 3)
            if len(parts) < 4 or int(parts[0]) == os.getpid():
                continue
            pid, rss_kb, comm, args = parts
            if any(
                k in args.lower()
                for k in (
                    "llama-server",
                    "llama-cli",
                    "ollama",
                    "aider",
                    "mix_router.py",
                    "router.py",
                    "local_sdk",
                    "orchestra",
                )
            ):
                results.append(
                    (pid, os.path.basename(comm), f"{round(float(rss_kb) / 1024, 1)}", args[:75])
                )
    return results


def check_port(port=8080):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _plain_sts():
    print("\n--- GPU VRAM ---")
    print(get_gpu_info())
    print("\n--- System RAM (CPU Spillover) ---")
    print(get_ram_info())
    print("\n--- Active AI Processes ---")
    procs = list_ai_procs()
    if procs:
        print(f"  {'PID':<8} {'Name':<20} {'RAM_MB':<10} Command")
        for pid, name, ram, cl in procs:
            print(f"  {pid:<8} {name:<20} {ram:<10} {cl}")
    else:
        print("  No AI engines, routers, or agents running.")
    print("\n--- Port 8080 Status ---")
    print("  Router LISTENING on port 8080\n" if check_port(8080) else "  Port 8080 is closed.\n")


def cmd_rst():
    killed = 0
    for pid, name, _, cl in list_ai_procs():
        nl, cll = name.lower(), cl.lower()
        if "autohotkey" in nl:
            continue
        if any(
            k in nl or k in cll
            for k in (
                "llama",
                "ollama",
                "mix_router.py",
                "router.py",
                "server",
                "8080",
                "local_sdk",
            )
        ):
            try:
                if IS_WIN:
                    subprocess.run(
                        ["taskkill", "/F", "/PID", str(pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    os.kill(int(pid), 9)
                killed += 1
            except Exception:
                pass
    if IS_WIN:
        ps_close = 'Get-Process -Name "powershell","pwsh" -EA 0 | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -match "(router|llama-server|8080|backend|Start-Router)" } | Stop-Process -Force -EA 0'  # noqa: E501
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_close],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    print(
        f"Spun down {killed} engine/router process(es) (VRAM + CPU spillover released)."
        if killed
        else "No active engine or router processes found."
    )
    print(get_ram_info())


def cmd_find_sdk():
    candidates = []
    if IS_WIN:
        for d in string.ascii_uppercase:
            if os.path.exists(f"{d}:\\"):
                candidates.extend([f"{d}:\\_LOCAL_AI_SDK", f"{d}:\\LOCAL_AI_SDK"])
    home = os.path.expanduser("~")
    candidates.extend(
        [
            os.path.join(home, "_LOCAL_AI_SDK"),
            os.path.join(home, "LOCAL_AI_SDK"),
            os.path.join(home, "dev", "_LOCAL_AI_SDK"),
            "/opt/_LOCAL_AI_SDK",
        ]
    )
    for mount_root in ("/mnt", "/media", "/Volumes"):
        if os.path.isdir(mount_root):
            for entry in os.listdir(mount_root):
                candidates.append(os.path.join(mount_root, entry, "_LOCAL_AI_SDK"))
    for c in candidates:
        if os.path.isdir(c):
            print(c)
            return
    print(home)


import re as _re  # noqa: E402

if os.name == "nt":
    os.system("")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _bat(pct, w=24):
    stops = [
        (0.0, (0, 229, 255)),
        (0.35, (124, 77, 255)),
        (0.65, (255, 224, 0)),
        (0.85, (255, 109, 0)),
        (1.0, (255, 23, 68)),
    ]

    def c(t):
        t = max(0.0, min(1.0, t))
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]
            t1, c1 = stops[i + 1]
            if t0 <= t <= t1:
                f = (t - t0) / max(1e-6, t1 - t0)
                return tuple(int(c0[k] + (c1[k] - c0[k]) * f) for k in range(3))
        return stops[-1][1]

    n = int(round(max(0.0, min(100.0, pct)) / 100.0 * w))
    bar = "".join(
        f"\x1b[38;2;{r};{g};{b}m\u2588\x1b[0m" if i < n else "\x1b[38;2;55;60;72m\u2591\x1b[0m"
        for i, (r, g, b) in enumerate(c(i / max(1, w - 1)) for i in range(w))
    )
    er, eg, eb = c(pct / 100.0)
    return f"  [{bar}]\x1b[38;2;{er};{eg};{eb}m\u258c\u26a1 {pct:5.1f}%\x1b[0m"


def _poke():
    pal = {
        "Y": (255, 224, 0),
        "K": (24, 24, 30),
        "W": (255, 255, 255),
        "R": (255, 59, 48),
        "O": (255, 115, 0),
        "C": (255, 218, 160),
        "B": (56, 182, 255),
    }

    def half(rows):
        out = []
        for y in range(0, len(rows), 2):
            r1, r2, line = rows[y], rows[y + 1], []
            for a, b in zip(r1, r2):
                if a == " " and b == " ":
                    line.append(" ")
                elif a == b:
                    r, g, bl = pal[a]
                    line.append(f"\x1b[38;2;{r};{g};{bl}m\u2588\x1b[0m")
                elif a == " ":
                    r, g, bl = pal[b]
                    line.append(f"\x1b[38;2;{r};{g};{bl}m\u2584\x1b[0m")
                elif b == " ":
                    r, g, bl = pal[a]
                    line.append(f"\x1b[38;2;{r};{g};{bl}m\u2580\x1b[0m")
                else:
                    r, g, bl = pal[a]
                    fr, fg, fb = pal[b]
                    line.append(f"\x1b[38;2;{r};{g};{bl};48;2;{fr};{fg};{fb}m\u2580\x1b[0m")
            out.append("".join(line))
        return out

    p = half(
        [
            "KK          KK",
            "YYY        YYY",
            " YYY      YYY ",
            "  YYYYYYYYYY  ",
            " YYYYYYYYYYYY ",
            " YKWYYYYYYWKY ",
            " YKKYYYYYYKKY ",
            " RRRYYYYYYRRR ",
            " RRRYYKKYYRRR ",
            "  YYYYYYYYYY  ",
            "   YYYYYYYY   ",
            "   YY    YY   ",
        ]
    )
    m = half(
        [
            "    OOOO      ",
            "   OOOOOO     ",
            "  OOOBOOOO    ",
            "  OOOBOOOO  R ",
            "  OOOOOOOO RY ",
            "   OOOOOO ORY ",
            "  OOCCCCOO OY ",
            "  OOCCCCOO OO ",
            "   OCCCCOOOO  ",
            "    OOOOOO    ",
            "   OO    OO   ",
            "   WW    WW   ",
        ]
    )
    return "\n" + "\n".join(f"   {a}      {b}" for a, b in zip(p, m))


def _friendly_role(name, cl):
    nl, cll = name.lower(), cl.lower()
    if "llama-swap" in nl:
        return "Router (:8080)", "Model swapper & API proxy"
    if "llama-server" in nl:
        m = _re.search(r"([A-Za-z0-9._-]+-\d+[Bb][A-Za-z0-9._-]*)", cl)
        return "LLM Engine", (m.group(1) if m else "llama-server")
    if "autohotkey" in nl:
        return "Portrait-Snap", "Top/Bottom window tiler"
    if "engine_monitor.py" in cll:
        return "Engine-Monitor", "Lower portrait telemetry HUD"
    if "local_sdk" in cll and "agent" in cll:
        return "Aider-Agent", "Qwen coding agent"
    if "ai_tools.py" in cll:
        return None
    return name, cl[:48]


def cmd_sts():
    print(_poke())
    gpu = get_gpu_info()
    m1 = _re.search(r"(\d+)\s*MB\s*/\s*(\d+)\s*MB", gpu)
    ram = get_ram_info()
    m2 = _re.search(r"Used:\s*([\d.]+)\s*GB\s*/\s*([\d.]+)\s*GB", ram)
    print("\n--- GPU VRAM ---")
    print(gpu + ("\n" + _bat(float(m1.group(1)) / float(m1.group(2)) * 100) if m1 else ""))
    print("\n--- System RAM ---")
    print(ram + ("\n" + _bat(float(m2.group(1)) / float(m2.group(2)) * 100) if m2 else ""))
    print("\n--- Active AI Processes ---")
    rows = []
    for pid, name, mb, cl in list_ai_procs():
        info = _friendly_role(name, cl)
        if info:
            role, detail = info
            rows.append(f"  {pid:<7} {role:<16} {mb + ' MB':<10} {detail}")
    if rows:
        print(f"  {'PID':<7} {'Role':<16} {'RAM':<10} Detail")
        print("\n".join(rows))
    else:
        print("  None running.")
    import json
    import urllib.request

    print("\n--- Router & Model Status (:8080 / :8092) ---")
    if not check_port(8080):
        print("  Port 8080 is closed.")
    else:
        try:
            u_m = ":".join(["http://127.0.0.1", "8080/v1/models"])
            with urllib.request.urlopen(u_m, timeout=1.5) as r:
                items = json.loads(r.read().decode("utf-8")).get("data", [])
            active = [cl for _, nm, _, cl in list_ai_procs() if "llama-server" in nm.lower()]
            m_gguf = _re.search(r"([^\\/]+\.gguf)", active[0], _re.I) if active else None
            hot = m_gguf.group(1) if m_gguf else f"{len(items)} catalog models (cold)"
            print(f"  \u26a1 Router HEALTHY on :8080 | Active VRAM: {hot}")
        except Exception as exc:
            print(f"  \u26a0 Router LISTENING on :8080 but UNRESPONSIVE / STUCK ({exc})")
    if check_port(8092):
        try:
            u_a = ":".join(["http://127.0.0.1", "8092/api/status"])
            with urllib.request.urlopen(u_a, timeout=1.0) as r:
                st = json.loads(r.read().decode("utf-8"))
            s_txt = str(st.get("status", "READY")).upper()
            act = str(st.get("activity", "idle"))
            step, toks = st.get("step", 0), st.get("tokens", 0)
            print(f"  Aider-Agent (:8092): {s_txt} ({act}, step {step}, {toks} tok)")
        except Exception:
            print("  Aider-Agent (:8092): LISTENING (status timeout)")
    print()


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "sts"
    if action == "sts":
        cmd_sts()
    elif action == "rst":
        cmd_rst()
    elif action == "sdk":
        cmd_find_sdk()
