from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from local_sdk.agent import _ensure_engine_monitor, run_agent_gui


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_get_json(url: str) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=1.0) as r:
        assert int(r.status) == 200
        return json.loads(r.read().decode("utf-8"))


def test_ensure_engine_monitor_spawns_detached(monkeypatch) -> None:
    calls: list[list[str]] = []
    mon_port = _free_port()
    monkeypatch.setenv("LOCAL_SDK_MONITOR_PORT", str(mon_port))
    monkeypatch.setenv("LOCAL_SDK_NO_BROWSER", "1")
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda cmd, **_kw: calls.append(list(cmd)),
    )
    _ensure_engine_monitor()
    assert len(calls) == 1
    assert calls[0][1].endswith("engine_monitor.py")
    assert "--port" in calls[0] and str(mon_port) in calls[0]
    assert "--no-browser" in calls[0]


def test_agent_spins_up_with_engine_monitor(monkeypatch) -> None:
    if sys.platform == "darwin":
        ag_port = _free_port()
        monkeypatch.setenv("LOCAL_SDK_NO_BROWSER", "1")
        monkeypatch.setenv("LOCAL_SDK_AGENT_PORT", str(ag_port))
        monkeypatch.setattr("local_sdk.agent._ensure_engine_monitor", lambda: None)
        t = threading.Thread(
            target=run_agent_gui,
            kwargs={"port": ag_port, "no_browser": True},
            daemon=True,
        )
        t.start()
        deadline = time.time() + 10.0
        status = None
        while time.time() < deadline:
            try:
                status = _http_get_json(f"http://127.0.0.1:{ag_port}/api/status")
                break
            except Exception:
                time.sleep(0.1)
        assert status is not None and status.get("status") == "READY"
        return

    root = Path(__file__).resolve().parent.parent
    ag_port = _free_port()
    mon_port = _free_port()
    env = {
        **os.environ,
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
                try:
                    st = _http_get_json(f"http://127.0.0.1:{ag_port}/api/status")
                    ag_ok = st.get("status") == "READY"
                except Exception:
                    pass
            if not mon_ok:
                try:
                    _http_get_json(f"http://127.0.0.1:{mon_port}/api/state")
                    mon_ok = True
                except Exception:
                    pass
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
