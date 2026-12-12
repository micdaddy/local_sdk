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
    out = _norm(
        reg.dispatch(
            "edit_file", {"path": "notes.txt", "old_text": "hello", "new_text": "hi"}
        )
    )
    assert out.startswith("updated notes.txt")
    assert "--- a/notes.txt" in out
    assert "+++ b/notes.txt" in out
    assert "@@" in out
    assert "-hello workspace" in out
    assert "+hi workspace" in out
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "hi workspace\n"


def test_edit_file_appends_unified_diff_when_content_changed(workspace):
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = _norm(
        reg.dispatch(
            "edit_file",
            {"path": "pkg/mod.py", "old_text": "return x + 1", "new_text": "return x + 2"},
        )
    )
    assert out.startswith("updated pkg/mod.py")
    assert "--- a/pkg/mod.py" in out
    assert "+++ b/pkg/mod.py" in out
    assert "-    return x + 1" in out
    assert "+    return x + 2" in out


def test_write_file_appends_unified_diff_when_content_changed(workspace):
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = _norm(reg.dispatch("write_file", {"path": "notes.txt", "content": "bye workspace\n"}))
    assert out.startswith("wrote notes.txt")
    assert "--- a/notes.txt" in out
    assert "+++ b/notes.txt" in out
    assert "-hello workspace" in out
    assert "+bye workspace" in out


def test_write_file_omits_diff_for_new_file(workspace):
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = _norm(reg.dispatch("write_file", {"path": "fresh.txt", "content": "new\n"}))
    assert out.startswith("wrote fresh.txt")
    assert "---" not in out


def test_write_file_omits_diff_when_content_unchanged(workspace):
    reg = build_workspace_registry(workspace, allow_edit=True)
    out = _norm(reg.dispatch("write_file", {"path": "notes.txt", "content": "hello workspace\n"}))
    assert out.startswith("wrote notes.txt")
    assert "---" not in out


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
    assert out.startswith("updated pkg/mod.py")
    assert "ruff diagnostics:" not in out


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
    assert out.startswith("updated pkg/mod.py")
    assert "ruff diagnostics:" not in out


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
    assert out.startswith("updated notes.txt")
    assert "ruff diagnostics:" not in out


def test_search_text_skips_binary_extensions(workspace, monkeypatch):
    """Verify search_text skips .gguf files and keeps lines <= 100 chars."""

    # Create a .gguf file (binary) in the workspace
    (workspace / "model.gguf").write_text(
        "gguf binary model data\n" * 100,  # 100 lines
        encoding="utf-8",
    )

    # Create a small .txt file with the query
    (workspace / "query.txt").write_text("hello", encoding="utf-8")

    # Create a large .txt file (> 2MB) with the query
    large_content = "hello\n" * 400000  # ~2.4MB
    (workspace / "large.txt").write_text(large_content, encoding="utf-8")

    # Create a small .txt file with the query
    (workspace / "found.txt").write_text("hello", encoding="utf-8")

    reg = build_workspace_registry(workspace)
    out = reg.dispatch("search_text", {"query": "hello", "path": "."})

    # Should find the match in query.txt and found.txt
    assert "query.txt" in out
    assert "found.txt" in out

    # Should NOT find match in .gguf file
    assert "model.gguf" not in out

    # Should NOT find match in large.txt (it's > 2MB)
    assert "large.txt" not in out


def test_search_text_line_length_limit(workspace, monkeypatch):
    """Verify search_text only keeps lines <= 100 chars in hits."""
    reg = build_workspace_registry(workspace)

    # Create a file with a long line containing the query
    long_line = "hello" + "x" * 150  # 155 chars total
    (workspace / "longline.py").write_text(f"# comment\n{long_line}\n", encoding="utf-8")

    # Create a file with a short line containing the query
    (workspace / "shortline.py").write_text("hello\n", encoding="utf-8")

    out = reg.dispatch("search_text", {"query": "hello", "path": "."})

    # Should find both matches
    assert "longline.py" in out
    assert "shortline.py" in out

    # The longline should be truncated to 100 chars
    assert "hello" in out
    # Check that the truncated line is <= 130 chars (includes prefix
    # 'filename:lineno: ' and suffix '...')
    for line in out.splitlines():
        if "longline.py" in line:
            assert len(line) <= 130 and line.endswith("...")
            assert len(line) <= 130, f"Line {line!r} is {len(line)} chars, expected <= 130"
            break
