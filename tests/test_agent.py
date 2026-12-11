"""Tests for :func:`local_sdk.agent.build_workspace_registry`."""

import subprocess
import sys

import pytest

from local_sdk.agent import build_workspace_registry


def _norm(text: str) -> str:
    """Normalize Windows path separators for platform-independent assertions."""
    return text.replace("\\", "/")


@pytest.fixture()
def workspace(tmp_path):
    """A small workspace with a couple of Python files."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text(
        "import os\n\n\nclass Widget:\n    pass\n\n\ndef helper(x):\n"
        "    return x + 1\n\n\nasync def ahelper(x):\n    return x\n",
        encoding="utf-8",
    )
    (tmp_path / "notes.txt").write_text("hello workspace\n", encoding="utf-8")
    return tmp_path


def test_repo_map_lists_files_and_symbols(workspace):
    reg = build_workspace_registry(workspace)
    out = _norm(reg.dispatch("repo_map"))
    assert "notes.txt" in out
    assert "pkg/mod.py (class Widget, def helper, def ahelper)" in out


def test_repo_map_without_symbols_lists_plain_paths(workspace):
    reg = build_workspace_registry(workspace)
    out = _norm(reg.dispatch("repo_map", {"subpath": "pkg", "include_symbols": False}))
    assert out == "pkg/mod.py"


def test_repo_map_rejects_invalid_path(workspace):
    reg = build_workspace_registry(workspace)
    out = reg.dispatch("repo_map", {"subpath": "does_not_exist"})
    assert out.startswith("error: invalid path")


def test_read_symbol_extracts_function_lines(workspace):
    reg = build_workspace_registry(workspace)
    out = reg.dispatch("read_symbol", {"path": "pkg/mod.py", "symbol": "helper"})
    assert out.startswith("8: def helper(x):")
    assert "9:     return x + 1" in out


def test_read_symbol_reports_missing_symbol(workspace):
    reg = build_workspace_registry(workspace)
    out = reg.dispatch("read_symbol", {"path": "pkg/mod.py", "symbol": "nope"})
    assert "symbol 'nope' not found" in out


def test_read_symbol_reports_missing_file(workspace):
    reg = build_workspace_registry(workspace)
    out = reg.dispatch("read_symbol", {"path": "missing.py", "symbol": "helper"})
    assert out == "error: missing.py not found"


def test_path_traversal_is_blocked(workspace):
    reg = build_workspace_registry(workspace)
    secret = workspace.parent / "secret.txt"
    secret.write_text("top secret\n", encoding="utf-8")
    try:
        assert reg.dispatch("read_file", {"path": "../secret.txt"}).startswith("error:")
        assert reg.dispatch("repo_map", {"subpath": ".."}).startswith("error: invalid path")
        assert reg.dispatch("read_symbol", {"path": "../secret.txt", "symbol": "x"}).startswith(
            "error:"
        )
    finally:
        secret.unlink(missing_ok=True)


def test_edit_file_absent_when_allow_edit_false(workspace):
    reg = build_workspace_registry(workspace)
    assert "edit_file" not in reg
    assert "write_file" not in reg


def test_edit_file_replaces_text_when_allowed(workspace):
    reg = build_workspace_registry(workspace, allow_edit=True)
    assert "edit_file" in reg
    out = reg.dispatch("edit_file", {"path": "notes.txt", "old_text": "hello", "new_text": "hi"})
    assert out == "updated notes.txt"
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "hi workspace\n"


def test_edit_file_reports_missing_old_text(workspace):
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = reg.dispatch("edit_file", {"path": "notes.txt", "old_text": "nope", "new_text": "x"})
    assert out == "error: old_text not found"


def test_edit_file_blocks_path_traversal(workspace):
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = reg.dispatch("edit_file", {"path": "../evil.txt", "old_text": "a", "new_text": "b"})
    assert out == "error: ../evil.txt not found"


class _FakeProc:
    """Minimal stand-in for :class:`subprocess.CompletedProcess`."""

    def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_edit_file_surfaces_ruff_diagnostics(workspace, monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _FakeProc(1, stdout="pkg/bad.py:1:8: F401 `os` imported but unused\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = _norm(
        reg.dispatch(
            "edit_file", {"path": "pkg/mod.py", "old_text": "import os", "new_text": "import sys"}
        )
    )
    assert out.startswith("updated pkg/mod.py")
    assert "ruff diagnostics:" in out
    assert "F401" in out
    assert calls and calls[0][:4] == [sys.executable, "-m", "ruff", "check"]
    assert _norm(calls[0][-1]) == "pkg/mod.py"


def test_write_file_surfaces_ruff_diagnostics(workspace, monkeypatch):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kwargs: _FakeProc(1, stdout="bad.py:1:1: E902 bad file\n", stderr=""),
    )
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = _norm(reg.dispatch("write_file", {"path": "bad.py", "content": "x = 1\n"}))
    assert out.startswith("wrote bad.py")
    assert "ruff diagnostics:" in out
    assert "E902" in out


def test_edit_file_stays_clean_when_ruff_passes(workspace, monkeypatch):
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kwargs: _FakeProc(0, stdout="All checks passed!\n")
    )
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = reg.dispatch("edit_file", {"path": "pkg/mod.py", "old_text": "import os", "new_text": ""})
    assert out == "updated pkg/mod.py"


def test_write_file_stays_clean_when_ruff_passes(workspace, monkeypatch):
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kwargs: _FakeProc(0, stdout="All checks passed!\n")
    )
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = reg.dispatch("write_file", {"path": "pkg/clean.py", "content": "x = 1\n"})
    assert out == "wrote pkg/clean.py (6 chars)"


def test_edit_file_handles_missing_ruff_module(workspace, monkeypatch):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kwargs: _FakeProc(1, stderr="No module named ruff"),
    )
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = reg.dispatch("edit_file", {"path": "pkg/mod.py", "old_text": "import os", "new_text": ""})
    assert out == "updated pkg/mod.py"


def test_write_file_handles_missing_ruff_binary(workspace, monkeypatch):
    def boom(cmd, **kwargs):
        raise FileNotFoundError("ruff not installed")

    monkeypatch.setattr(subprocess, "run", boom)
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = reg.dispatch("write_file", {"path": "pkg/new.py", "content": "x = 1\n"})
    assert out == "wrote pkg/new.py (6 chars)"


def test_edit_file_skips_lint_for_non_python(workspace, monkeypatch):
    def boom(cmd, **kwargs):
        raise AssertionError("lint should not run for non-.py files")

    monkeypatch.setattr(subprocess, "run", boom)
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = reg.dispatch("edit_file", {"path": "notes.txt", "old_text": "hello", "new_text": "hi"})
    assert out == "updated notes.txt"
