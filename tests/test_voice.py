
"""Unit tests for local_sdk.voice."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_sdk.voice import build_voice_tool, list_voices, synthesize_speech


def test_list_voices_reads_presets_and_wavs(tmp_path: Path) -> None:
    voices = tmp_path / "voices"
    voices.mkdir()
    pika = voices / "pikachu.wav"
    pika.write_bytes(b"RIFF")
    extra = voices / "custom.wav"
    extra.write_bytes(b"RIFF")
    (voices / "presets.json").write_text(
        json.dumps({"pikachu": "voices/pikachu.wav"}), encoding="utf-8"
    )

    found = list_voices(voices)
    assert Path(found["pikachu"]) == pika.resolve()
    assert Path(found["custom"]) == extra.resolve()


def test_synthesize_speech_http_backend(tmp_path: Path) -> None:
    voices = tmp_path / "voices"
    voices.mkdir()
    pika = voices / "pikachu.wav"
    pika.write_bytes(b"RIFF")
    (voices / "presets.json").write_text(
        json.dumps({"pikachu": "voices/pikachu.wav"}), encoding="utf-8"
    )
    out_wav = tmp_path / "out.wav"

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return b"RIFF_SYNTH_DATA"

    with patch("urllib.request.urlopen", return_value=FakeResp()):
        res = synthesize_speech(
            "Hello world",
            voice="pikachu",
            out_path=out_wav,
            voices_dir=voices,
            tts_url="http://127.0.0",
        )
    assert res.backend == "http"
    assert out_wav.read_bytes() == b"RIFF_SYNTH_DATA"
    assert Path(res.reference_wav) == pika.resolve()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only path test")
def test_synthesize_speech_falls_back_to_windows_sapi(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("local_sdk.voice.os.name", "nt")
    out_wav = tmp_path / "sapi.wav"

    def fake_run(cmd, env=None, **_kw):
        Path(env["SDK_TTS_OUT"]).write_bytes(b"RIFF_SAPI")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch("urllib.request.urlopen", side_effect=OSError("connection refused")),
        patch("subprocess.run", side_effect=fake_run),
    ):
        res = synthesize_speech("Offline test", voice="jensen", out_path=out_wav)
    assert res.backend == "windows-sapi"
    assert out_wav.read_bytes() == b"RIFF_SAPI"


def test_synthesize_speech_rejects_empty_text() -> None:
    with pytest.raises(ValueError, match="text is required"):
        synthesize_speech("   ")


def test_build_voice_tool_returns_json(tmp_path: Path) -> None:
    out_wav = tmp_path / "tool.wav"
    with patch(
        "local_sdk.voice._synthesize_http",
        side_effect=lambda *a: out_wav.write_bytes(b"1") > 0,
    ):
        tool = build_voice_tool(tmp_path)
        payload = json.loads(tool("Ready", voice="unc", play=False))
    assert payload["voice"] == "unc"
    assert payload["backend"] == "http"
