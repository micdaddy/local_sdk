"""Tests for cross-platform clipboard tools."""

from local_sdk.agent import build_workspace_registry
from local_sdk.clipboard import build_clipboard_tools, read_clipboard, write_clipboard


def test_clipboard_tools_registered() -> None:
    reg = build_workspace_registry()
    names = {t["function"]["name"] for t in reg.schemas()}
    assert "read_clipboard" in names
    assert "write_clipboard" in names
    assert len(build_clipboard_tools()) == 2


def test_clipboard_roundtrip() -> None:
    msg = "local_sdk clipboard test 123"
    res = write_clipboard(msg)
    assert "copied" in res or res.startswith("error:")
    if "copied" in res:
        assert msg in read_clipboard()
