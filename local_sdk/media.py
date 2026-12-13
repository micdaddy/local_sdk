from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import urlparse

from .client import Client
from .index import LocalIndex

DEFAULT_VISION_MODEL = "Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_P"
DEFAULT_SUMMARY_MODEL = "Qwen4"
DEFAULT_EMBED_MODEL = "nomic-embed-text-v1.5.Q8_0"


@dataclass
class FrameCaption:
    index: int
    timestamp_sec: float
    timestamp_str: str
    image_path: str
    caption: str = ""


@dataclass
class MediaIngestResult:
    source: str
    local_path: str
    duration_sec: float
    width: int = 0
    height: int = 0
    has_audio: bool = False
    frames: List[FrameCaption] = field(default_factory=list)
    summary: str = ""
    transcript: str = ""
    index_path: Optional[str] = None


def format_timestamp(seconds: float) -> str:
    hrs, rem = divmod(max(0, int(round(seconds))), 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def _require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"Required media binary '{name}' not found on PATH.")
    return path


def fetch_media(source: str, out_dir: str | Path = ".local_sdk_media") -> Path:
    if urlparse(source).scheme not in ("http", "https"):
        p = Path(source).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Media file not found: {p}")
        return p
    yt_dlp = _require_tool("yt-dlp")
    target = Path(out_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    cmd = [
        yt_dlp,
        "--no-playlist",
        "--no-progress",
        "--print",
        "after_move:filepath",
        "-f",
        "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
        "--merge-output-format",
        "mp4",
        "-o",
        str(target / "%(id)s.%(ext)s"),
        source,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp failed ({proc.returncode}): {proc.stderr.strip()}")
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return Path(lines[-1]).resolve()


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_VIDEO_STREAM_RE = re.compile(
    r"Stream #\d+[:.]\d+(?:\[[^\]]*\])?(?:\([^)]*\))?: "
    r"Video: (?:(?P<codec>[A-Za-z0-9_]+)[^,]*, )?"
    r"[^,]*(?P<width>\d{2,5})x(?P<height>\d{2,5})"
)


def _probe_via_ffmpeg(media_path: Path) -> Dict[str, Any]:
    ffmpeg = _require_tool("ffmpeg")
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(media_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    info = proc.stderr or ""
    dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    dur = (
        int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + float(dur_m.group(3))
        if dur_m
        else 0.0
    )
    res_m = re.search(r"Video:\s*([a-zA-Z0-9_]+)[^\n]*?,\s*(\d{2,5})x(\d{2,5})", info)
    return {
        "duration_sec": dur,
        "width": int(res_m.group(2)) if res_m else 0,
        "height": int(res_m.group(3)) if res_m else 0,
        "video_codec": res_m.group(1) if res_m else "",
        "has_audio": bool(re.search(r"Stream #[^\n]*Audio:", info)),
    }


def probe_media(media_path: str | Path) -> Dict[str, Any]:
    ffprobe = _require_tool("ffprobe")
    p = Path(media_path).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"Media file not found: {p}")
    cmd = [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(p)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError:
        meta = _probe_via_ffmpeg(p)
        meta["path"] = str(p)
        return meta
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed ({proc.returncode}): {proc.stderr.strip()}")
    raw = json.loads(proc.stdout or "{}")
    fmt, streams = raw.get("format", {}), raw.get("streams", [])
    vid = next((s for s in streams if s.get("codec_type") == "video"), {})
    aud = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "path": str(p),
        "duration_sec": float(fmt.get("duration") or vid.get("duration") or 0.0),
        "width": int(vid.get("width") or 0),
        "height": int(vid.get("height") or 0),
        "video_codec": vid.get("codec_name", ""),
        "has_audio": aud is not None,
    }


def extract_frames(
    media_path: str | Path,
    out_dir: str | Path = ".local_sdk_media/frames",
    *,
    interval_sec: float = 10.0,
    max_frames: int = 24,
    width: int = 768,
) -> List[FrameCaption]:
    ffmpeg = _require_tool("ffmpeg")
    src = Path(media_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Media file not found: {src}")
    fdir = Path(out_dir).expanduser().resolve() / src.stem
    fdir.mkdir(parents=True, exist_ok=True)
    for old in fdir.glob("frame_*.jpg"):
        old.unlink()
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vf",
        f"fps=1/{interval_sec:g},scale={width}:-1",
        "-frames:v",
        str(max_frames),
        "-q:v",
        "4",
        str(fdir / "frame_%04d.jpg"),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr.strip()}")
    return [
        FrameCaption(i, i * interval_sec, format_timestamp(i * interval_sec), str(fp))
        for i, fp in enumerate(sorted(fdir.glob("frame_*.jpg")))
    ]


def describe_frames(
    frames: Sequence[FrameCaption],
    *,
    client: Optional[Client] = None,
    vision_model: str = DEFAULT_VISION_MODEL,
    prompt: str = "Describe what is visible in this video frame concisely and factually.",
    max_tokens: int = 256,
    on_progress: Optional[Callable[[str], None]] = None,
) -> List[FrameCaption]:
    cli = client or Client()
    total = len(frames)
    for idx, f in enumerate(frames, 1):
        if on_progress:
            on_progress(f"[2/4] Frame {idx}/{total} ({f.timestamp_str}) -> {vision_model}")
        b64 = base64.b64encode(Path(f.image_path).read_bytes()).decode("ascii")
        msg: List[Dict[str, Any]] = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"[{f.timestamp_str}] {prompt}"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }
        ]
        resp = cli.chat(msg, model=vision_model, max_tokens=1024, temperature=0.2)
        f.caption = (resp.content or resp.reasoning or "").strip()
    return list(frames)


def summarize_timeline(
    frames: Sequence[FrameCaption],
    *,
    source_label: str = "media",
    client: Optional[Client] = None,
    summary_model: str = DEFAULT_SUMMARY_MODEL,
    max_tokens: int = 512,
) -> str:
    captioned = [f for f in frames if f.caption]
    if not captioned:
        return ""
    cli = client or Client()
    timeline = "\n".join(f"- [{f.timestamp_str}] {f.caption}" for f in captioned)
    msgs = [
        {
            "role": "system",
            "content": "Summarize timestamped video frame observations into concise chapters.",
        },
        {"role": "user", "content": f"Source: {source_label}\n\nFrame timeline:\n{timeline}"},
    ]
    return (
        cli.chat(msgs, model=summary_model, max_tokens=max_tokens, temperature=0.3).content or ""
    ).strip()


def transcribe_audio(
    media_path: str | Path,
    *,
    work_dir: str | Path = ".local_sdk_media",
    whisper_model: str = "base.en",
) -> str:
    """Extract mono 16kHz WAV with ffmpeg and transcribe via local ``whisper`` CLI if available."""
    src_path = Path(media_path).expanduser().resolve()
    whisper_bin = shutil.which("whisper") or shutil.which("whisper-cli")
    if not whisper_bin:
        return ""
    out_dir = Path(work_dir).expanduser().resolve() / "audio"
    out_dir.mkdir(parents=True, exist_ok=True)
    wav_path = out_dir / f"{src_path.stem}.wav"
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    proc = subprocess.run(
        [ffmpeg_bin, "-y", "-i", str(src_path), "-vn", "-ac", "1", "-ar", "16000", str(wav_path)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not wav_path.exists():
        return ""
    t_proc = subprocess.run(
        [
            whisper_bin,
            str(wav_path),
            "--model",
            whisper_model,
            "--output_format",
            "txt",
            "--output_dir",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
    )
    txt_file = out_dir / f"{wav_path.stem}.txt"
    if t_proc.returncode == 0 and txt_file.exists():
        return txt_file.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def index_media(
    source: str,
    *,
    work_dir: str | Path = ".local_sdk_media",
    index_path: Optional[str | Path] = None,
    client: Optional[Client] = None,
    vision_model: str = DEFAULT_VISION_MODEL,
    summary_model: Optional[str] = DEFAULT_SUMMARY_MODEL,
    embed_model: str = DEFAULT_EMBED_MODEL,
    interval_sec: float = 10.0,
    max_frames: int = 24,
    on_progress: Optional[Callable[[str], None]] = None,
) -> MediaIngestResult:
    cli = client or Client()
    base = Path(work_dir).expanduser().resolve()
    local_path = fetch_media(source, out_dir=base / "downloads")
    if on_progress:
        on_progress(f"[1/4] Probing {local_path.name}...")
    meta = probe_media(local_path)
    frames = extract_frames(
        local_path, out_dir=base / "frames", interval_sec=interval_sec, max_frames=max_frames
    )
    describe_frames(frames, client=cli, vision_model=vision_model, on_progress=on_progress)
    if summary_model and frames and on_progress:
        on_progress(f"[3/4] Summarizing {len(frames)} frames via {summary_model}...")
    summary = (
        summarize_timeline(
            frames, source_label=local_path.name, client=cli, summary_model=summary_model
        )
        if (summary_model and frames)
        else ""
    )
    transcript = ""
    if meta.get("has_audio"):
        if on_progress:
            on_progress(f"[3.5/4] Transcribing audio track from {local_path.name}...")
        transcript = transcribe_audio(local_path, work_dir=base)

    saved_index: Optional[str] = None
    if index_path is not None:
        idx_file = Path(index_path).expanduser().resolve()
        idx = (
            LocalIndex.load(idx_file, client=cli)
            if idx_file.exists()
            else LocalIndex(client=cli, model=embed_model)
        )
        items: List[Dict[str, Any]] = [
            {
                "id": f"{local_path.name}@{f.timestamp_str}",
                "path": str(local_path),
                "start_line": int(f.timestamp_sec),
                "end_line": int(f.timestamp_sec),
                "text": f"[{local_path.name} @ {f.timestamp_str}] {f.caption}",
            }
            for f in frames
            if f.caption
        ]
        if summary:
            items.append(
                {
                    "id": f"{local_path.name}@summary",
                    "path": str(local_path),
                    "text": f"[{local_path.name} SUMMARY] {summary}",
                }
            )
        if transcript:
            items.append(
                {
                    "id": f"{local_path.name}@audio",
                    "path": str(local_path),
                    "text": f"[{local_path.name} AUDIO] {transcript}",
                }
            )
        if items:
            idx.add_texts(items)
            idx.save(idx_file)
            saved_index = str(idx_file)
    return MediaIngestResult(
        source=source,
        local_path=str(local_path),
        duration_sec=meta["duration_sec"],
        width=meta["width"],
        height=meta["height"],
        has_audio=meta["has_audio"],
        frames=frames,
        summary=summary,
        transcript=transcript,
        index_path=saved_index,
    )


def _base64_frames(frames: Sequence[FrameCaption]) -> List[str]:
    """Convert frames to base64 strings for vision model input."""
    return [base64.b64encode(Path(f.image_path).read_bytes()).decode("ascii") for f in frames]


def _build_visual_breakdown(
    frames: Sequence[FrameCaption], client: Client, vision_model: str
) -> str:
    """Send frames to Gemma for visual breakdown and return a structured description."""
    b64_frames = _base64_frames(frames)
    # Build a structured description of all frames
    frame_descriptions = []
    for idx, (f, b64) in enumerate(zip(frames, b64_frames), 1):
        msg: List[Dict[str, Any]] = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            f"[{f.timestamp_str}] Describe this frame's UI/UX, layout, "
                            "typography, and any notable visual elements concisely."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            }
        ]
        resp = client.chat(msg, model=vision_model, max_tokens=512, temperature=0.2)
        desc = (resp.content or resp.reasoning or "").strip()
        frame_descriptions.append(f"## Frame {idx}: [{f.timestamp_str}]\n\n{desc}")
    return "\n\n".join(frame_descriptions)


def _build_architectural_blueprint(
    frames: Sequence[FrameCaption],
    breakdown: str,
    client: Client,
    summary_model: str,
    max_tokens: int = 4096,
) -> str:
    """Send breakdown to Qwen for architectural blueprint and return Markdown."""
    msgs = [
        {
            "role": "system",
            "content": (
                "You are an expert software architect analyzing a video's UI/UX flow. "
                "Based on the visual breakdown below, synthesize a complete, modular Python "
                "architectural blueprint that would implement a prototype operating system with "
                "these 7 chronological frames. Use a State-Driven UI Pattern and Component-Based "
                "Rendering System. Separate Data Layer, Logic Layer, and View Layer. Output as a "
                "clean Markdown file with code blocks, type hints, and docstrings. Max tokens: "
                "4096."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Visual Breakdown:\n{breakdown}\n\nSynthesize a complete, modular "
                "Python architectural blueprint (max 4096 tokens)."
            ),
        },
    ]
    resp = client.chat(msgs, model=summary_model, max_tokens=max_tokens, temperature=0.1)
    return (resp.content or resp.reasoning or "").strip()


def _save_blueprint_blueprint_to_file(blueprint_md: str, output_path: Path) -> None:
    """Write the blueprint Markdown to the output file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(blueprint_md, encoding="utf-8")


def blueprint_to_file(
    source: str,
    output_path: Optional[Path] = None,
    *,
    work_dir: str | Path = ".local_sdk_media",
    client: Optional[Client] = None,
    vision_model: str = DEFAULT_VISION_MODEL,
    summary_model: str = DEFAULT_SUMMARY_MODEL,
    interval_sec: float = 10.0,
    max_frames: int = 24,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Path:
    """
    Zero-dependency video_to_blueprint helper.

    Runs yt-dlp (no browser cookies if source is a URL), extracts keyframes
    via ffmpeg, sends frames to Gemma for visual breakdown, and synthesizes
    sends frames to Gemma for visual breakdown, sends breakdown to Qwen for architectural blueprint
    with max_tokens=4096, and saves Markdown.

    Args:
        source: Local media file path or video URL.
        output_path: Output Markdown file path. Defaults to ``tmp_fb_vid/blueprint.md``.
        work_dir: Staging directory for media.
        client: Optional Client instance.
        vision_model: Vision model for frame description (Gemma).
        summary_model: Summary model for architectural blueprint (Qwen).
        interval_sec: Frame sample interval in seconds.
        max_frames: Max frames to extract.
        on_progress: Optional callback for progress updates.

    Returns:
        Path to the saved Markdown blueprint file.
    """
    cli = client or Client()
    base = Path(work_dir).expanduser().resolve()
    local_path = fetch_media(source, out_dir=base / "downloads")
    if on_progress:
        on_progress(f"[1/4] Probing {local_path.name}...")
    probe_media(local_path)
    frames = extract_frames(
        local_path, out_dir=base / "frames", interval_sec=interval_sec, max_frames=max_frames
    )
    if on_progress:
        on_progress(f"[2/4] Describing {len(frames)} frames via {vision_model}...")
    describe_frames(frames, client=cli, vision_model=vision_model, on_progress=on_progress)
    if on_progress:
        on_progress("[3/4] Building visual breakdown...")
    breakdown = _build_visual_breakdown(frames, client=cli, vision_model=vision_model)
    if on_progress:
        on_progress(f"[4/4] Building Qwen architectural blueprint via {summary_model}...")
    blueprint_md = _build_architectural_blueprint(
        frames, breakdown, client=cli, summary_model=summary_model, max_tokens=4096
    )
    if output_path is None:
        output_path = base / "tmp_fb_vid" / "blueprint.md"
    else:
        output_path = Path(output_path).expanduser().resolve()
    _save_blueprint_blueprint_to_file(blueprint_md, output_path)
    return output_path


def video_to_blueprint(
    source: str,
    output_path: Optional[Path] = None,
    *,
    work_dir: str | Path = ".local_sdk_media",
    client: Optional[Client] = None,
    vision_model: str = DEFAULT_VISION_MODEL,
    summary_model: str = DEFAULT_SUMMARY_MODEL,
    interval_sec: float = 10.0,
    max_frames: int = 24,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Path:
    """
    Zero-dependency video_to_blueprint helper.

    Runs yt-dlp (no browser cookies if source is a URL), extracts keyframes
    via ffmpeg, sends frames to Gemma for visual breakdown, and synthesizes
    sends frames to Gemma for visual breakdown, sends breakdown to Qwen for architectural blueprint
    with max_tokens=4096, and saves Markdown.

    Args:
        source: Local media file path or video URL.
        output_path: Output Markdown file path. Defaults to ``tmp_fb_vid/blueprint.md``.
        work_dir: Staging directory for media.
        client: Optional Client instance.
        vision_model: Vision model for frame description (Gemma).
        summary_model: Summary model for architectural blueprint (Qwen).
        interval_sec: Frame sample interval in seconds.
        max_frames: Max frames to extract.
        on_progress: Optional callback for progress updates.

    Returns:
        Path to the saved Markdown blueprint file.
    """
    return blueprint_to_file(
        source,
        output_path,
        work_dir=work_dir,
        client=client,
        vision_model=vision_model,
        summary_model=summary_model,
        interval_sec=interval_sec,
        max_frames=max_frames,
        on_progress=on_progress,
    )
