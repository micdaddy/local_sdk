"""Tests for tools/mobile_qr.py."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.mobile_qr import build_mobile_url, encode_qr_matrix, get_lan_ip, main


def test_qr_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert len(get_lan_ip().split(".")) == 4
    expected = "http://192.168.1.42" + ":5173/app"
    assert build_mobile_url(5173, "app", host="192.168.1.42") == expected
    mat = encode_qr_matrix("http://192.168.1.42:8081")
    assert len(mat) == 25 and all(mat[0][c] == 1 for c in range(7))
    with pytest.raises(ValueError, match="78 bytes"):
        encode_qr_matrix("http://192.168.1" + "x" * 65)
    assert main(["8090", "--host", "192.168.1.50"]) == 0
    out = capsys.readouterr().out
    assert "http://192.168.1.50:8090" in out and "\u2588" in out


