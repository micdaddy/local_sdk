"""Tests for dynamic port allocation and runtime service discovery."""

from __future__ import annotations

import os
import socket
from pathlib import Path

from local_sdk import ports


def test_pick_port_skips_occupied_port() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        busy = int(s.getsockname()[1])
        chosen = ports.pick_port(busy, span=10)
        assert chosen != busy
        assert ports.is_port_free(chosen)


def test_register_and_get_port_roundtrip(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ports, "_registry_path", lambda: tmp_path / "ports.json")
    ports.register_port("agent", 9123, pid=os.getpid())
    assert ports.get_port("agent", 8092) == 9123


def test_get_port_ignores_dead_pid(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ports, "_registry_path", lambda: tmp_path / "ports.json")
    ports.register_port("monitor", 9124, pid=99999999)
    assert ports.get_port("monitor", 8091) == 8091


def test_env_override_wins(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ports, "_registry_path", lambda: tmp_path / "ports.json")
    ports.register_port("router", 9125, pid=os.getpid())
    monkeypatch.setenv("LOCAL_SDK_ROUTER_PORT", "9199")
    assert ports.get_port("router", 8080) == 9199
