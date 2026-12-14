"""Cross-platform zero-dependency clipboard tools for local_sdk agents."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Callable, List


def read_clipboard() -> str:
    """Read and return the current plain-text contents of the system clipboard."""
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            return res.stdout if res.returncode == 0 else f"error: {res.stderr.strip()}"
        if sys.platform == "darwin":
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=5)
            return res.stdout
        for cmd in (
            ["wl-paste", "-n"],
            ["xclip", "-o", "-selection", "clipboard"],
            ["xsel", "-ob"],
        ):
            if shutil.which(cmd[0]):
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                return res.stdout
        return "error: no clipboard utility found"
    except Exception as exc:
        return f"error: {exc}"


def write_clipboard(text: str) -> str:
    """Copy the given plain-text string onto the system clipboard.

    :param text: The text string to place onto the system clipboard.
    """
    try:
        if os.name == "nt":
            res = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    "Set-Clipboard -Value ([Console]::In.ReadToEnd())",
                ],
                input=text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=5,
            )
            if res.returncode != 0:
                return f"error: {res.stderr.strip()}"
            return f"copied {len(text)} chars to clipboard"
        if sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=text, text=True, check=True, timeout=5)
            return f"copied {len(text)} chars to clipboard"
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, input=text, text=True, check=True, timeout=5)
                return f"copied {len(text)} chars to clipboard"
        return "error: no clipboard utility found"
    except Exception as exc:
        return f"error: {exc}"


def build_clipboard_tools() -> List[Callable[..., str]]:
    """Return [read_clipboard, write_clipboard] callables for ToolRegistry."""
    return [read_clipboard, write_clipboard]
