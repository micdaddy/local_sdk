"""Zero-dependency local TTS & voice preset helper backed by voices/presets.json."""

from __future__ import annotations

import json
import os
import string
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass
class VoiceResult:
    text: str
    voice: str
    reference_wav: str
    output_wav: str
    backend: str


def find_voices_dir(explicit: str | Path | None = None) -> Path:
    """Locate the voices/ directory containing presets.json across drives."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_dir = os.environ.get("LOCAL_SDK_VOICES_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    repo_voices = Path(__file__).resolve().parent.parent / "voices"
    candidates.append(repo_voices)
    candidates.append(Path.cwd() / "voices")
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            if drive.exists():
                candidates.append(drive / "_LOCAL_AI_SDK" / "voices")
    for cand in candidates:
        if (cand / "presets.json").is_file() or cand.is_dir():
            return cand
    return repo_voices


def list_voices(voices_dir: str | Path | None = None) -> dict[str, str]:
    """Return a mapping of voice preset name -> resolved .wav path."""
    root = find_voices_dir(voices_dir)
    presets_file = root / "presets.json"
    voices: dict[str, str] = {}
    if presets_file.is_file():
        raw = json.loads(presets_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for name, rel in raw.items():
                p = Path(str(rel))
                resolved = p if p.is_absolute() else (root.parent / p).resolve()
                if not resolved.exists():
                    resolved = (root / p.name).resolve()
                voices[str(name)] = str(resolved)
    if root.is_dir():
        for wav in sorted(root.glob("*.wav")):
            voices.setdefault(wav.stem, str(wav.resolve()))
    return voices


def play_wav(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    try:
        import winsound
        winsound.PlaySound(str(p.resolve()), winsound.SND_FILENAME)
        return True
    except Exception:
        return False


def _synthesize_http(
    text: str,
    voice: str,
    ref_wav: str,
    out_path: Path,
    tts_url: str,
    timeout: float = 60.0,
) -> bool:
    payload: dict[str, Any] = {
        "model": os.environ.get("LOCAL_SDK_TTS_MODEL", "tts-1"),
        "input": text,
        "voice": voice,
        "response_format": "wav",
    }
    if ref_wav:
        payload["reference_audio"] = ref_wav
    req = urllib.request.Request(
        tts_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        if not data:
            return False
        out_path.write_bytes(data)
        return True
    except Exception:
        return False


def _synthesize_windows_sapi(text: str, out_path: Path) -> bool:
    if os.name != "nt":
        return False
    if os.name != "nt":
        return False
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.SetOutputToWaveFile($env:SDK_TTS_OUT); "
        "$s.Speak($env:SDK_TTS_TEXT); "
        "$s.Dispose()"
    )
    env = os.environ.copy()
    env["SDK_TTS_OUT"] = str(out_path)
    env["SDK_TTS_TEXT"] = text
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", script],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0
    except Exception:
        return False


def _synthesize_dialogue(text: str, voice: str, ref_wav: str, out_path: Path) -> bool:
    if not ref_wav or not Path(ref_wav).is_file():
        return False
    try:
        from local_sdk.dialogue import main_cli
        res_path = main_cli(speaker=voice, text=text, out=str(out_path), play=False)
        p_out = Path(res_path) if res_path else out_path
        return p_out.is_file() and p_out.stat().st_size > 0
    except Exception as exc:
        err_log = Path("tmp/voice_err.log")
        err_log.parent.mkdir(parents=True, exist_ok=True)
        err_log.write_text(repr(exc), encoding="utf-8")
        return False


_WAV_CACHE: dict[tuple[str, str], str] = {}


def _cache_wav_path(voice: str, text: str) -> Path:
    import hashlib
    root = Path(__file__).resolve().parents[1] / 'tools/dashboards/voice_cache'
    root.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f'{voice}:{text}'.encode('utf-8')).hexdigest()[:16]
    return root / f'{voice}_{key}.wav'



def synthesize_speech(
    text: str,
    *,
    voice: str = "pikachu",
    out_path: str | Path | None = None,
    voices_dir: str | Path | None = None,
    tts_url: str | None = None,
    play: bool = False,
) -> VoiceResult:
    """Synthesize speech via local /v1/audio/speech endpoint or offline Windows SAPI fallback."""
    clean = str(text or "").strip()
    if not clean:
        raise ValueError("text is required")
    presets = list_voices(voices_dir)
    ref_wav = presets.get(voice, "")
    disk_hit = _cache_wav_path(voice, clean)
    if out_path is None and disk_hit.is_file() and disk_hit.stat().st_size > 0:
        if play:
            play_wav(disk_hit)
        return VoiceResult(
            text=clean, voice=voice, reference_wav=ref_wav,
            output_wav=str(disk_hit), backend="dialogue-cache",
        )
    cached = _WAV_CACHE.get((voice, clean))
    if out_path is None and cached and Path(cached).is_file():
        if play:
            play_wav(cached)
        return VoiceResult(
            text=clean, voice=voice, reference_wav=ref_wav,
            output_wav=cached, backend="dialogue-cache",
        )
    if out_path is None:
        tmp = Path(tempfile.mkdtemp(prefix="local_sdk_voice_"))
        target = tmp / f"{voice}.wav"
    else:
        target = Path(out_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)

    endpoint = (
        tts_url
        or os.environ.get("LOCAL_SDK_TTS_URL")
        or f"{os.environ.get('LOCAL_SDK_BASE_URL', 'http://127.0.0.1:8080').rstrip('/').removesuffix('/v1')}/v1/audio/speech"
    )
    backend = "none"
    if _synthesize_http(clean, voice, ref_wav, target, endpoint):
        backend = "http"
    elif _synthesize_dialogue(clean, voice, ref_wav, target):
        backend = "dialogue"
    elif voice != "pikachu" and _synthesize_windows_sapi(clean, target):
        backend = "windows-sapi"
    else:
        raise RuntimeError(f"No TTS backend succeeded for voice={voice!r} at {endpoint}")

    if backend == "dialogue":
        import shutil
        shutil.copy2(target, disk_hit)
        _WAV_CACHE[(voice, clean)] = str(disk_hit)
    if play:
        play_wav(target)
    return VoiceResult(
        text=clean,
        voice=voice,
        reference_wav=ref_wav,
        output_wav=str(target),
        backend=backend,
    )


def build_voice_tool(voices_dir: str | Path | None = None) -> Callable[..., str]:
    """Return a ToolRegistry-compatible speak_text callable."""

    def speak_text(text: str, voice: str = "pikachu", play: bool = False) -> str:
        """Synthesize spoken audio using a voice preset from voices/presets.json.

        :param text: Text to speak aloud or render to a WAV file
        :param voice: Voice preset name (e.g. pikachu, jensen, unc, charizard)
        :param play: Play the generated WAV file immediately on Windows
        :returns: JSON payload with output_wav path and backend used
        """
        from dataclasses import asdict

        res = synthesize_speech(text, voice=voice, voices_dir=voices_dir, play=play)
        return json.dumps(asdict(res), indent=2)

    return speak_text
