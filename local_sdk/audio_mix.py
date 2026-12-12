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
        "silenceremove=start_periods=1:start_duration=0.5:start_threshold=-60dB:stop_periods=-1",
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

    cmd = (
        f"{ffmpeg} -i '{wav_path}' -af {filter_chain} -af:a 'loudnorm=I=-18:TP=-1.5:LRA=9' "
        f"-y -ar {sample_rate} '{out_path}'"
    )

    import subprocess

    subprocess.run(cmd, shell=True, check=True)

    return out_path


def mix_dialogue_turns(parts: List[Path], out_wav: Path, gap_ms: int = 45) -> Path:
    """Mix dialogue turns with tight silence padding and crossfade using numpy/wave."""
    if not parts:
        raise ValueError("parts list must not be empty")

    if len(parts) == 1:
        # Single part: just copy it
        import shutil

        shutil.copy2(parts[0], out_wav)
        return out_wav

    # Generate silence for gap
    def make_silence(duration_s: float, sr: int) -> bytes:
        n_samples = int(sr * duration_s)
        if n_samples == 0:
            n_samples = 1
        return bytes([0] * n_samples)

    # Read and concatenate parts with gaps and crossfades
    import wave

    # First, determine sample rate from first file
    import numpy as np

    with wave.open(str(parts[0]), "rb") as w:
        sr = w.getframerate()

    # Read all audio segments
    segments = []
    for part in parts:
        with wave.open(str(part), "rb") as w:
            frames = w.readframes(w.getnframes())
            segments.append(frames)

    # Create a master buffer
    total_frames = sum(len(s) for s in segments) + (len(parts) - 1) * int(sr * gap_ms / 1000.0)
    total_frames += (len(parts) - 1) * 2  # crossfade frames
    if total_frames == 0:
        total_frames = 1

    master_buffer = np.frombuffer(bytes(total_frames * 2), dtype=np.int16)

    pos = 0
    for i, frames in enumerate(segments):
        # Add gap before (except first)
        if i > 0:
            gap_frames = int(sr * gap_ms / 1000.0)
            master_buffer[pos : pos + gap_frames] = 0
            pos += gap_frames

        # Crossfade tail of previous segment
        if i > 0:
            fade_frames = 20
            prev_end = pos - fade_frames
            if prev_end >= 0:
                # Fade out previous
                prev_segment = segments[i - 1]
                if len(prev_segment) >= fade_frames:
                    fade_out = prev_segment[-fade_frames:]
                else:
                    fade_out = prev_segment
                fade_out = fade_out * np.linspace(1.0, 0.0, fade_frames)
                master_buffer[pos - fade_frames : pos] = fade_out

        # Copy current segment
        master_buffer[pos : pos + len(frames)] = np.frombuffer(frames, dtype=np.int16)
        pos += len(frames)

        # Crossfade start of next segment
        if i < len(parts) - 1:
            next_segment = segments[i + 1]
            fade_frames = 20
            if len(next_segment) >= fade_frames:
                fade_in = next_segment[:fade_frames]
            else:
                fade_in = next_segment
            fade_in = fade_in * np.linspace(0.0, 1.0, fade_frames)
            master_buffer[pos : pos + fade_frames] = fade_in
            pos += fade_frames

    # Trim to actual length
    master_buffer = master_buffer[:pos]

    # Write output
    with wave.open(str(out_wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(master_buffer.tobytes())

    return out_wav


if __name__ == "__main__":
    # Simple sanity check
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f1:
        f1.write(b"dummy")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f2:
        f2.write(b"dummy")

    try:
        # Test master_turn (will fail without ffmpeg but shows structure)
        # master_turn(Path(f1.name), "charmander")

        # Test mix_dialogue_turns
        out = mix_dialogue_turns([Path(f1.name), Path(f2.name)], Path("out.wav"))
        print(f"Output: {out}")
    finally:
        import os

        os.unlink(f1.name)
        os.unlink(f2.name)
