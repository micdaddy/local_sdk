"""Unit tests for tools/visual_critique.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import visual_critique as vc  # noqa: E402


def _make_fake_webdev(tmp_path: Path) -> Path:
    root = tmp_path / "qwen4-35b-a3b-bf16-portable"
    (root / "webdev").mkdir(parents=True)
    (root / "webdev" / "screenshot.mjs").write_text("// stub", encoding="utf-8")
    node_dir = root / "bin" / "webdev-tools" / "node-v22.0.0-win-x64"
    node_dir.mkdir(parents=True)
    (node_dir / "node.exe").write_text("", encoding="utf-8")
    bin_dir = node_dir / "bin"
    bin_dir.mkdir()
    (bin_dir / "node").write_text("", encoding="utf-8")
    (root / "bin" / "ms-playwright").mkdir(parents=True)
    return root


def test_find_webdev_root_and_resolve_node(tmp_path: Path) -> None:
    root = _make_fake_webdev(tmp_path)
    found = vc.find_webdev_root(root)
    assert found == root
    node_bin, env = vc.resolve_node_env(found)
    assert "node-v22.0.0" in node_bin
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == str(root / "bin" / "ms-playwright")


def test_find_webdev_root_missing_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEBDEV_ROOT", raising=False)
    monkeypatch.setattr(vc.string, "ascii_uppercase", "")
    monkeypatch.setattr(vc.Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(FileNotFoundError):
        vc.find_webdev_root(tmp_path / "does_not_exist")


def test_capture_screenshots_parses_playwright_json(tmp_path: Path) -> None:
    root = _make_fake_webdev(tmp_path)
    prefix = tmp_path / "shots" / "preview"
    fake_stdout = json.dumps(
        {
            "engine": "chromium",
            "desktop": f"{prefix}-desktop.png",
            "mobile": f"{prefix}-mobile.png",
        }
    )
    fake_proc = SimpleNamespace(stdout=f"warning line\n{fake_stdout}\n", returncode=0)
    with patch("subprocess.run", return_value=fake_proc) as mock_run:
        res = vc.capture_screenshots(
            "http://127.0.0.1:8090", out_prefix=prefix, webdev_root=root, use_brave=True
        )
    assert res.engine == "chromium"
    assert res.desktop.endswith("preview-desktop.png")
    assert res.mobile.endswith("preview-mobile.png")
    cmd = mock_run.call_args[0][0]
    assert "--brave" in cmd


def test_critique_ui_and_tool_wrapper(tmp_path: Path) -> None:
    root = _make_fake_webdev(tmp_path)
    calls: list[tuple[str, str, str]] = []

    class FakeClient:
        def vision(self, prompt: str, image_path: str, *, model: str = "gemma4"):
            calls.append((prompt, image_path, model))
            return SimpleNamespace(content=f"Looks clean for {Path(image_path).name}")

    fake_shots = vc.ScreenshotResult(
        engine="chromium",
        desktop=str(tmp_path / "d.png"),
        mobile=str(tmp_path / "m.png"),
    )
    with patch.object(vc, "capture_screenshots", return_value=fake_shots):
        tool_fn = vc.build_visual_critique_tool(client=FakeClient(), webdev_root=root)
        raw = tool_fn("http://127.0.0.1:8090", focus="contrast", viewport="both")

    data = json.loads(raw)
    assert len(calls) == 2
    assert calls[0][2] == "gemma4"
    assert "d.png" in data["desktop_critique"]
    assert "m.png" in data["mobile_critique"]


def test_capture_screenshots_passes_device_preset(tmp_path: Path) -> None:
    root = _make_fake_webdev(tmp_path)
    prefix = tmp_path / "shots" / "pixel"
    fake_stdout = json.dumps(
        {
            "engine": "chromium",
            "device": "pixel-8",
            "desktop": f"{prefix}-desktop.png",
            "mobile": f"{prefix}-mobile.png",
        }
    )
    fake_proc = SimpleNamespace(stdout=f"{fake_stdout}\n", returncode=0)
    with patch("subprocess.run", return_value=fake_proc) as mock_run:
        vc.capture_screenshots(
            "http://127.0.0.1:8090", out_prefix=prefix, webdev_root=root, device="pixel-8"
        )
    cmd = mock_run.call_args[0][0]
    assert "--device" in cmd and "pixel-8" in cmd
