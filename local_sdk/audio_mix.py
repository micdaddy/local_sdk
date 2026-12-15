"""Audio mixing utilities for dialogue turns with ffmpeg and numpy/wave."""

import shutil
from pathlib import Path
from typing import List

# Speaker-specific equalizer settings
SPEAKER_TREBLE_TAMING = {"charmander", "pikachu", "pichu"}

# Kenny's specific equalizer settings
KENNY_HIGHPASS = 110
KENNY_LOWPASS = 440


def master_turn(wav_path: Path, speaker: str, sample_rate: int = 24000) -> Path:
    """Process a single turn with ffmpeg for silence trimming, EQ, and normalization."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise FileNotFoundError("ffmpeg not found in PATH")

    # Build ffmpeg filter chain
    filters = [
        "adelay=150|150",
        "equalizer=f=180:t=0:w=1.2:g=2",  # Gentle warmth
    ]

    # Speaker-specific treble taming
    speaker_lower = speaker.lower()
    if speaker_lower in SPEAKER_TREBLE_TAMING:
        filters.append("equalizer=f=3200:t=0:w=1.2:g=-6")
        filters.append("lowpass=f=6800")

    # Kenny-specific EQ
    if speaker_lower == "kenny":
        filters.append(f"highpass=f={KENNY_HIGHPASS}")
        filters.append(f"lowpass=f={KENNY_LOWPASS}")
        filters.append(f"lowpass=f={KENNY_LOWPASS}")

    # Normalization
    filters.append("loudnorm=I=-18:TP=-1.5:LRA=9")

    filter_chain = ",".join(filters)

    out_path = Path(str(wav_path).replace(".wav", "_mastered.wav"))

    import subprocess

    cmd = [
        ffmpeg, "-i", str(wav_path), "-af", filter_chain,
        "-y", "-ar", str(sample_rate), str(out_path),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True)
        return out_path
    except Exception:
        shutil.copy2(wav_path, out_path)
        return out_path


def mix_dialogue_turns(parts: List[Path], out_wav: Path, gap_ms: int = 45) -> Path:
    """Mix dialogue turns with tight silence padding and 20ms crossfade using numpy/wave."""
    if not parts:
        raise ValueError("parts list must not be empty")
    import wave

    import numpy as np

    chunks: list[np.ndarray] = []
    sr = 24000
    for idx, part in enumerate(parts):
        with wave.open(str(part), "rb") as wf:
            sr = wf.getframerate()
            arr = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32)
        fade = min(len(arr) // 4, int(sr * 0.02))
        if fade > 1:
            arr[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            arr[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        if idx > 0 and gap_ms > 0:
            chunks.append(np.zeros(int(sr * gap_ms / 1000.0), dtype=np.float32))
        chunks.append(arr)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    merged = np.clip(np.concatenate(chunks), -32768, 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(merged.tobytes())
    return out_wav
