from __future__ import annotations

import json
import subprocess
from pathlib import Path

VOICES_DIR = Path("voices")


def extract_voice_ref(
    source_video: str | Path,
    preset_name: str,
    start_sec: float | str,
    end_sec: float | str,
    voices_dir: str | Path = VOICES_DIR,
) -> Path:
    src = Path(source_video)
    if not src.exists():
        raise FileNotFoundError(f"Source media not found: {src}")
    out_dir = Path(voices_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_wav = out_dir / f"{preset_name}.wav"
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(start_sec),
        "-to",
        str(end_sec),
        "-i",
        str(src),
        "-vn",
        "-af",
        "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar",
        "24000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    reg = out_dir / "presets.json"
    data = json.loads(reg.read_text(encoding="utf-8")) if reg.exists() else {}
    data[preset_name] = str(out_wav.as_posix())
    reg.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return out_wav

def resolve_voice_preset(voice: str, voices_dir: str | Path = VOICES_DIR) -> str:
    reg = Path(voices_dir) / 'presets.json'
    if reg.exists():
        data = json.loads(reg.read_text(encoding="utf-8"))
        if voice in data:
            return data[voice]
    return voice

def main() -> int:
    import argparse

    p = argparse.ArgumentParser(description="Extract a normalized 24kHz voice preset WAV.")
    p.add_argument("--source", required=True, help="Source video or audio file path.")
    p.add_argument("--name", required=True, help="Preset speaker name (e.g., narrator).")
    p.add_argument("--start", required=True, help="Start timestamp or seconds (e.g., 00:00:05).")
    p.add_argument("--end", required=True, help="End timestamp or seconds (e.g., 00:00:15).")
    args = p.parse_args()
    out = extract_voice_ref(args.source, args.name, args.start, args.end)
    print(f"Saved voice preset '{args.name}' -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
