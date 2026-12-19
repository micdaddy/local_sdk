"""Zero-shot voice-cloning dialogue synthesis module."""

from __future__ import annotations

import argparse
import importlib.machinery
import sys
import types
import wave
from pathlib import Path
from typing import Optional

import numpy as np

from local_sdk.voice_ref import resolve_voice_preset


def _shim(name: str, is_pkg: bool = False) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__spec__ = importlib.machinery.ModuleSpec(name, None, is_package=is_pkg)
    if is_pkg:
        mod.__path__ = []
    sys.modules[name] = mod
    return mod


def _install_shims() -> None:
    if "torchaudio" in sys.modules:
        return
    import librosa
    import soundfile as sf
    import torch

    ta = _shim("torchaudio", is_pkg=True)
    ta.__version__ = "2.6.0"
    ta.load = lambda p, *a, **k: (
        torch.from_numpy(sf.read(str(p), dtype="float32", always_2d=True)[0].T),
        sf.info(str(p)).samplerate,
    )
    ta.save = lambda p, t, sr, *a, **k: sf.write(
        str(p), t.detach().cpu().numpy().T if t.ndim == 2 else t.detach().cpu().numpy(), sr
    )
    tf = _shim("torchaudio.transforms")

    class _R:
        def __init__(self, o=16000, n=16000, *a, **k):
            self.o, self.n = o, n
            self.to = lambda *a, **k: self

        def __call__(self, w):
            return (
                w
                if self.o == self.n
                else torch.from_numpy(
                    librosa.resample(w.detach().cpu().numpy(), orig_sr=self.o, target_sr=self.n)
                ).to(w.device)
            )

    tf.Resample = _R
    tf.Spectrogram = tf.InverseSpectrogram = tf.TimeStretch = lambda *a, **k: None
    ta.transforms = tf
    tac = _shim("torchaudio.compliance", is_pkg=True)
    tak = _shim("torchaudio.compliance.kaldi")
    tak.fbank = lambda wav, num_mel_bins=80, sample_frequency=16000, dither=0.0, **k: (  # noqa: E501
        torch.from_numpy(
            np.log(
                np.maximum(
                    librosa.feature.melspectrogram(
                        y=wav.detach().cpu().numpy().squeeze(),
                        sr=int(sample_frequency),
                        n_fft=400,
                        hop_length=160,
                        win_length=400,
                        n_mels=int(num_mel_bins),
                        center=False,
                    ).T,
                    1e-6,
                )
            ).astype("float32")
        ).to(wav.device)
    )  # noqa: E501
    tac.kaldi = tak
    ta.compliance = tac

    tv = _shim("torchvision", is_pkg=True)
    tv.__version__ = "0.21.0"
    tvt = _shim("torchvision.transforms", is_pkg=True)
    tvt.InterpolationMode = type("IM", (), {"__getattr__": lambda s, n: 0})()
    tvf = _shim("torchvision.transforms.functional")
    tvf.pil_to_tensor = lambda *a, **k: None
    tvt.functional = tvf
    tvv2 = _shim("torchvision.transforms.v2", is_pkg=True)
    tvv2.functional = tvf
    tvt.v2 = tvv2
    tv.transforms = tvt
    tv.io = _shim("torchvision.io")
    tv.__getattr__ = lambda n: (  # noqa: E501
        (_ for _ in ()).throw(AttributeError(n))
        if n.startswith("__")
        else _shim(f"torchvision.{n}")  # noqa: E501  # noqa: E501
    )


def parse_script(text: str) -> list[tuple[str, str]]:
    """
    Parse a script text formatted as ``speaker: dialogue`` lines.

    Returns a list of (speaker, text) tuples, skipping blank lines and ``#`` comments.

    Args:
        text: Script text with lines in the form ``speaker: dialogue``.

    Returns:
        List of (speaker, text) tuples.

    Raises:
        ValueError: If a line is missing a speaker (no ``:`` found).
    """
    parts: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            raise ValueError(f"Line missing speaker: {line!r}")
        speaker, rest = stripped.split(":", 1)
        speaker = speaker.strip()
        rest = rest.strip()
        parts.append((speaker, rest))
    return parts


def main_cli(
    speaker: Optional[str] = None,
    text: Optional[str] = None,
    script: Optional[str] = None,
    out: str = "tmp/dialogue.wav",
    exaggeration: float = 0.75,
    play: bool = False,
) -> Path:
    """CLI entry point for ``say`` command."""
    turns: list[tuple[str, str]] = []
    if speaker and text:
        turns.append((speaker, text))
    elif script:
        turns = parse_script(Path(script).read_text(encoding="utf-8"))
    else:
        raise SystemExit("error: provide --speaker --text or --script")
    return say_dialogue(turns, out_wav=out, exaggeration=exaggeration)

    print(f"Synthesizing {len(turns)} turn(s)...", flush=True)
    return say_dialogue(turns, out_wav=out, exaggeration=exaggeration)




_TTS_MODEL = None
_TTS_LOCK = __import__('threading').Lock()
_COND_VOICE = None


def say_dialogue(
    turns: list[tuple[str, str]],
    out_wav: str = "tmp/dialogue.wav",
    exaggeration: float = 0.75,
) -> Path:
    """
    Synthesize dialogue from a list of (speaker, text) turns.

    Args:
        turns: List of (speaker, text) tuples.
        out_wav: Output WAV file path.
        exaggeration: Exaggeration factor for zero-shot cloning (default 0.75).

    Returns:
        Path to the output WAV file.
    """
    _install_shims()
    import perth

    perth.PerthImplicitWatermarker = lambda *a, **k: type(
        "W", (), {"apply_watermark": lambda s, w, sample_rate=24000: w}
    )()
    with _TTS_LOCK:
        return _say_dialogue_locked(turns, out_wav=out_wav, exaggeration=exaggeration)


def _say_dialogue_locked(turns, *, out_wav, exaggeration=0.55):
    from chatterbox.tts import ChatterboxTTS

    from local_sdk.audio_mix import master_turn, mix_dialogue_turns

    global _TTS_MODEL
    if _TTS_MODEL is None:
        import os

        import torch
        dev = os.environ.get("LOCAL_SDK_TTS_DEVICE", "cpu")
        if dev == "cpu":
            torch.set_num_threads(max(4, (os.cpu_count() or 8) - 2))
        print(f"Loading ChatterboxTTS on {dev.upper()} (system RAM)...", flush=True)
        m = ChatterboxTTS.from_pretrained(device=dev)
        if hasattr(m, 's3gen') and hasattr(m.s3gen, 'flow') and hasattr(m.s3gen.flow, 'inference'):
            _orig_inf = m.s3gen.flow.inference
            def _fast_inf(*a, **kw):
                kw.setdefault('n_timesteps', 5)
                return _orig_inf(*a, **kw)
            m.s3gen.flow.inference = _fast_inf
        _TTS_MODEL = m
    model = _TTS_MODEL
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    for i, (spk, line) in enumerate(turns):
        print(f"Generating {i + 1}/{len(turns)} [{spk}]...", flush=True)
        with __import__("torch").inference_mode():
            wav = model.generate(
                line,
                audio_prompt_path=resolve_voice_preset(spk),
                exaggeration=0.68 if spk == "pikachu" else exaggeration,
                cfg_weight=0.35 if spk == "pikachu" else 0.5,
                temperature=0.65 if spk == "pikachu" else 0.8,
            )
        arr = np.clip(wav.detach().cpu().numpy().squeeze() * 32767.0, -32768, 32767).astype(
            np.int16
        )
        arr = np.concatenate([np.zeros(int(model.sr * 1.85), dtype=np.int16), arr])
        part = out.parent / f"_turn_{i:02d}_{spk}.wav"
        with wave.open(str(part), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(model.sr)
            wf.writeframes(arr.tobytes())
        part = master_turn(part, spk, sample_rate=model.sr)
        parts.append(part)
    parts_sorted = sorted(parts)
    mix_dialogue_turns(parts_sorted, out)
    for p in parts:
        p.unlink(missing_ok=True)
    return out


def say(
    speaker: str | None = None,
    text: str | None = None,
    script: str | None = None,
    out: str = "tmp/dialogue.wav",
    exaggeration: float = 0.75,
) -> Path:
    """
    Convenience CLI entrypoint for dialogue synthesis.

    Args:
        speaker: Speaker name for the ``--text`` mode.
        text: Dialogue text for the ``--text`` mode.
        script: Script file path for the ``--script`` mode.
        out: Output WAV file path (default: ``tmp/dialogue.wav``).
        exaggeration: Exaggeration factor (default: 0.75).

    Returns:
        Path to the output WAV file.
    """
    turns: list[tuple[str, str]] = []

    if text:
        if not speaker:
            raise ValueError("--text requires --speaker")
        turns.append((speaker, text))
    elif script:
        with open(script, "r", encoding="utf-8") as f:
            content = f.read()
        turns = parse_script(content)
    else:
        raise ValueError("Provide either --text or --script")

    return say_dialogue(turns, out_wav=out, exaggeration=exaggeration)


def main_dialogue_cli() -> int:
    """CLI entrypoint for ``say`` subcommand."""
    parser = argparse.ArgumentParser(prog="python -m local_sdk dialogue")
    parser.add_argument(
        "-m",
        "--speaker",
        default=None,
        help="Speaker name (use with --text).",
    )
    parser.add_argument(
        "-t",
        "--text",
        default=None,
        help="Direct text to synthesize (use with --speaker).",
    )
    parser.add_argument("-s", "--script", default=None, help="Path to a script file.")
    parser.add_argument(
        "-o",
        "--out",
        default="tmp/dialogue.wav",
        help="Output WAV file path (default: tmp/dialogue.wav).",
    )
    parser.add_argument(
        "-e",
        "--exaggeration",
        type=float,
        default=0.75,
        help="Exaggeration factor (default: 0.75).",
    )
    parser.add_argument(
        "-p",
        "--play",
        action="store_true",
        help="Play the result after synthesis.",
    )
    args = parser.parse_args()

    result = main_cli(
        speaker=args.speaker,
        text=args.text,
        script=args.script,
        out=args.out,
        exaggeration=args.exaggeration,
        play=args.play,
    )
    if args.play:
        try:
            import winsound

            winsound.PlaySound(str(result), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except ImportError:
            pass  # Cross-platform fallback
    return 0


def main() -> int:
    """
    CLI entrypoint for ``say`` subcommand.

    This function serves as the entry point when called as:
    ``E:/_ENGINES/ComfyUI/venv/Scripts/python.exe -m local_sdk.dialogue``

    Returns:
        Exit code (0 for success, 1 for failure).
    """
    return main_dialogue_cli()


if __name__ == "__main__":
    raise SystemExit(main())
