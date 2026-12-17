"""Dynamic port allocation and runtime service discovery for local_sdk."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Dict, Optional

DEFAULTS: Dict[str, int] = {
    "router": 8080,
    "dashboard": 8090,
    "monitor": 8091,
    "agent": 8092,
    "lsl": 8095,
}


def _registry_path() -> Path:
    d = Path.home() / ".local_sdk"
    d.mkdir(parents=True, exist_ok=True)
    return d / "ports.json"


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


def is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def pick_port(
    preferred: int,
    host: str = "127.0.0.1",
    env_var: Optional[str] = None,
    span: int = 60,
) -> int:
    """Return *env_var* or *preferred* if open, else scan upward for a free port."""
    base = preferred
    if env_var and os.environ.get(env_var, "").strip().isdigit():
        base = int(os.environ[env_var].strip())
    for cand in range(base, base + max(1, span)):
        if is_port_free(cand, host):
            return cand
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def register_port(service: str, port: int, pid: Optional[int] = None) -> None:
    path = _registry_path()
    data: Dict[str, dict] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data[service] = {"port": int(port), "pid": int(pid or os.getpid())}
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def get_port(service: str, default: Optional[int] = None) -> int:
    fallback = default if default is not None else DEFAULTS.get(service, 8080)
    env_key = f"LOCAL_SDK_{service.upper()}_PORT"
    if os.environ.get(env_key, "").strip().isdigit():
        return int(os.environ[env_key].strip())
    path = _registry_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            entry = data.get(service)
            if isinstance(entry, dict) and _pid_alive(int(entry.get("pid", 0))):
                return int(entry["port"])
        except Exception:
            pass
    return fallback


def all_ports() -> Dict[str, int]:
    return {k: get_port(k, v) for k, v in DEFAULTS.items()}


def router_url(path: str = "/v1") -> str:
    return f"http://127.0.0.1:{get_port('router', 8080)}{path}"
