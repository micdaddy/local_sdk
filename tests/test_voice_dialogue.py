from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from local_sdk.__main__ import main as sdk_main

pytest.importorskip("numpy")

from local_sdk.dialogue import main_cli, parse_script  # noqa: E402
from local_sdk.eq_spinner import ThinkingEqualizer
from local_sdk.voice_ref import resolve_voice_preset


def test_parse_script_skips_blanks_and_comments() -> None:
    text = """
    # Opening scene
    unc: Look at this vertical screen!

    nephew: And that equalizer?
    """
    assert parse_script(text) == [
        ("unc", "Look at this vertical screen!"),
        ("nephew", "And that equalizer?"),
    ]


def test_resolve_voice_preset_from_registry(tmp_path: Path) -> None:
    wav = tmp_path / "unc.wav"
    wav.write_bytes(b"RIFF")
    reg = tmp_path / "presets.json"
    reg.write_text(json.dumps({"unc": str(wav.as_posix())}), encoding="utf-8")
    assert resolve_voice_preset("unc", voices_dir=tmp_path) == str(wav.as_posix())


def test_dialogue_main_cli_script_and_speaker(tmp_path: Path) -> None:
    out_wav = tmp_path / "out.wav"
    with patch("local_sdk.dialogue.say_dialogue", return_value=out_wav) as mock_say:
        res = main_cli(speaker="unc", text="Hello", out=str(out_wav), exaggeration=0.8)
        assert res == out_wav
        mock_say.assert_called_once_with([("unc", "Hello")], out_wav=str(out_wav), exaggeration=0.8)

        script = tmp_path / "skit.txt"
        script.write_text("unc: Hey\nnephew: Yo\n", encoding="utf-8")
        res2 = main_cli(script=str(script), out=str(out_wav))
        assert res2 == out_wav
        mock_say.assert_called_with(
            [("unc", "Hey"), ("nephew", "Yo")], out_wav=str(out_wav), exaggeration=0.75
        )


def test_sdk_say_positional_and_play(tmp_path: Path) -> None:
    out_wav = tmp_path / "out.wav"
    with patch("local_sdk.rta_exec.run_with_rta", return_value=0) as mock_run:
        rc = sdk_main(["say", "unc", "No flags needed!", "--out", str(out_wav)])
        assert rc == 0
        cmd = mock_run.call_args[0][0]
        assert "--speaker" in cmd and "unc" in cmd
        assert "--text" in cmd and "No flags needed!" in cmd


def test_thinking_equalizer_step_and_pulse() -> None:
    eq = ThinkingEqualizer(label="THINKING", bands=8)
    eq.pulse(tokens=10, mode="CODING")
    frame = eq._step(1.0)
    assert "CODING" in frame
    assert "tok/s" in frame or "t/s" in frame


def test_hardware_rta_hourglass_and_eta() -> None:
    from local_sdk.rta_exec import HardwareRTA

    rta = HardwareRTA(label="TEST", bands=8, est_total=20.0)
    rta.update_progress_from_line("Generating 2/4 [nephew]...")
    frame = rta.render(1.0)
    assert "TEST" in frame
    assert "ETA" in frame
    assert "MB/s" in frame


def test_audio_mix_dialogue_turns_and_fallback(tmp_path: Path) -> None:
    import wave
    from unittest.mock import patch

    import numpy as np

    from local_sdk.audio_mix import master_turn, mix_dialogue_turns

    p1, p2 = tmp_path / "t1.wav", tmp_path / "t2.wav"
    tone = (np.sin(np.linspace(0, 40, 4800)) * 12000).astype(np.int16)
    for p in (p1, p2):
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(tone.tobytes())
    with patch("shutil.which", return_value=None):
        import pytest

        with pytest.raises(FileNotFoundError):
            master_turn(p1, "charmander")
    out = mix_dialogue_turns([p1, p2], tmp_path / "mixed.wav", gap_ms=45)
    assert out.exists()
    with wave.open(str(out), "rb") as wf:
        assert wf.getnchannels() == 1 and wf.getframerate() == 24000 and wf.getnframes() > 9600


def test_run_tool_loop_three_strike_duplicate_breaker() -> None:
    import pytest

    from local_sdk.tools import ToolLimitExceeded, ToolRegistry, run_tool_loop

    class _LoopClient:
        def chat(self, *_a, **_kw):
            return {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"id": "1", "function": {"name": "ping", "arguments": "{}"}}
                            ]
                        }
                    }
                ]
            }

    def ping() -> str:
        return "ok"

    reg = ToolRegistry([ping])
    with pytest.raises(ToolLimitExceeded, match="aborted repeated duplicate tool call"):
        run_tool_loop(_LoopClient(), "loop", reg, max_steps=10)


def test_workspace_registry_includes_run_ruff(tmp_path: Path) -> None:
    from local_sdk.agent import build_workspace_registry

    reg = build_workspace_registry(tmp_path)
    assert "run_ruff" in reg
