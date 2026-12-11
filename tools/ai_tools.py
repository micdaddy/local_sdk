import os, sys, platform, subprocess, socket, string, shutil

IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"

def run_cmd(cmd):
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True).strip()
    except Exception:
        return ""

def get_gpu_info():
    if shutil.which("nvidia-smi"):
        out = run_cmd(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"])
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
        ps = run_cmd(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name"])
        if ps:
            return "\n".join(f"  {g.strip()} (Shared/System VRAM)" for g in ps.splitlines() if g.strip())
    return "  No dedicated GPU telemetry tool found (CPU/Unified mode)"

def get_ram_info():
    if IS_WIN:
        out = run_cmd(["powershell", "-NoProfile", "-Command", "$o=Get-CimInstance Win32_OperatingSystem; Write-Output \"$($o.TotalVisibleMemorySize) $($o.FreePhysicalMemory)\""])
        if out:
            tot_kb, free_kb = map(float, out.split())
            tot, free = round(tot_kb / 1048576, 1), round(free_kb / 1048576, 1)
            return f"  Used: {round(tot - free, 1)} GB / {tot} GB  (Free: {free} GB)"
    elif IS_MAC:
        tot_b = float(run_cmd(["sysctl", "-n", "hw.memsize"]) or 0)
        vm = run_cmd(["vm_stat"])
        free_pages = sum(int("".join(ch for ch in line.split(":")[1] if ch.isdigit()) or 0) for line in vm.splitlines() if any(k in line for k in ("Pages free:", "Pages inactive:", "Pages speculative:")))
        tot, free = round(tot_b / (1024**3), 1), round((free_pages * 16384) / (1024**3), 1)
        return f"  Used: {round(max(tot - free, 0), 1)} GB / {tot} GB  (Free: {free} GB)"
    else:
        try:
            mem = {line.split(":")[0]: float(line.split(":")[1].strip().split()[0]) for line in open("/proc/meminfo")}
            tot, free = round(mem["MemTotal"] / 1048576, 1), round(mem.get("MemAvailable", mem.get("MemFree", 0)) / 1048576, 1)
            return f"  Used: {round(tot - free, 1)} GB / {tot} GB  (Free: {free} GB)"
        except Exception:
            pass
    return "  RAM info unavailable"

def list_ai_procs():
    results = []
    if IS_WIN:
        cmd = 'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId)|$($_.Name)|$([math]::Round($_.WorkingSetSize/1MB,1))|$($_.CommandLine)" }'
        for line in run_cmd(["powershell", "-NoProfile", "-Command", cmd]).splitlines():
            parts = line.split("|", 3)
            if len(parts) < 4: continue
            pid, name, ram, cl = parts
            nl, cll = name.lower(), cl.lower()
            if nl in ("llama-server.exe", "llama-cli.exe", "ollama.exe", "aider.exe", "autohotkey64.exe") or (nl == "python.exe" and any(k in cll for k in ("router.py", "llama", "server", "8080", "aider", "local_sdk", "orchestra", "agent"))):
                results.append((pid, name, ram, cl[:75]))
    else:
        for line in run_cmd(["ps", "-eo", "pid,rss,comm,args"]).splitlines()[1:]:
            parts = line.strip().split(None, 3)
            if len(parts) < 4 or int(parts[0]) == os.getpid(): continue
            pid, rss_kb, comm, args = parts
            if any(k in args.lower() for k in ("llama-server", "llama-cli", "ollama", "aider", "router.py", "local_sdk", "orchestra")):
                results.append((pid, os.path.basename(comm), f"{round(float(rss_kb)/1024, 1)}", args[:75]))
    return results

def check_port(port=8080):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0

def cmd_sts():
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
        if "autohotkey" in nl: continue
        if any(k in nl or k in cll for k in ("llama", "ollama", "router.py", "server", "8080", "local_sdk")):
            try:
                if IS_WIN: subprocess.run(["taskkill", "/F", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else: os.kill(int(pid), 9)
                killed += 1
            except Exception: pass
    if IS_WIN:
        ps_close = 'Get-Process -Name "powershell","pwsh" -EA 0 | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -match "(router|llama-server|8080|backend|Start-Router)" } | Stop-Process -Force -EA 0'
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_close], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"Spun down {killed} engine/router process(es) (VRAM + CPU spillover released)." if killed else "No active engine or router processes found.")
    print(get_ram_info())

def cmd_find_sdk():
    candidates = []
    if IS_WIN:
        for d in string.ascii_uppercase:
            if os.path.exists(f"{d}:\\"):
                candidates.extend([f"{d}:\\_LOCAL_AI_SDK", f"{d}:\\LOCAL_AI_SDK"])
    home = os.path.expanduser("~")
    candidates.extend([os.path.join(home, "_LOCAL_AI_SDK"), os.path.join(home, "LOCAL_AI_SDK"), os.path.join(home, "dev", "_LOCAL_AI_SDK"), "/opt/_LOCAL_AI_SDK"])
    for mount_root in ("/mnt", "/media", "/Volumes"):
        if os.path.isdir(mount_root):
            for entry in os.listdir(mount_root):
                candidates.append(os.path.join(mount_root, entry, "_LOCAL_AI_SDK"))
    for c in candidates:
        if os.path.isdir(c):
            print(c); return
    print(home)

if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "sts"
    if action == "sts": cmd_sts()
    elif action == "rst": cmd_rst()
    elif action == "sdk": cmd_find_sdk()
