from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_ok(url: str) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=1.0) as r:
            return int(r.status) == 200
    except Exception:
        return False


def test_agent_spins_up_with_engine_monitor() -> None:
    root = Path(__file__).resolve().parent.parent
    ag_port = _free_port()
    mon_port = _free_port()
    env = {
        **__import__("os").environ,
        "LOCAL_SDK_NO_BROWSER": "1",
        "LOCAL_SDK_AGENT_PORT": str(ag_port),
        "LOCAL_SDK_MONITOR_PORT": str(mon_port),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "local_sdk", "agent", "--gui", "--port", str(ag_port)],
        cwd=str(root),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ag_ok = False
        mon_ok = False
        deadline = time.time() + 30.0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            if not ag_ok:
                ag_ok = _http_ok(f"http://127.0.0.1:{ag_port}/api/status")
            if not mon_ok:
                mon_ok = _http_ok(f"http://127.0.0.1:{mon_port}/api/state")
            if ag_ok and mon_ok:
                break
            time.sleep(0.25)
        err = proc.stderr.read() if proc.stderr and proc.poll() is not None else ""
        assert ag_ok, f"Agent GUI did not come up on :{ag_port} (rc={proc.poll()}): {err}"
        assert mon_ok, f"Engine-Monitor did not auto-launch on :{mon_port}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
