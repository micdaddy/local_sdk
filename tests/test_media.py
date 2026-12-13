import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from local_sdk.media import (
    FrameCaption,
    blueprint_to_file,
    describe_frames,
    extract_frames,
    fetch_media,
    format_timestamp,
    index_media,
    probe_media,
    transcribe_audio,
    video_to_blueprint,
)


def test_format_timestamp():
    assert format_timestamp(0) == "00:00:00"
    assert format_timestamp(3661) == "01:01:01"


def test_fetch_media_local_and_missing(tmp_path: Path):
    vid = tmp_path / "sample.mp4"
    vid.write_bytes(b"mp4")
    assert fetch_media(str(vid), out_dir=tmp_path / "dl") == vid.resolve()
    with pytest.raises(FileNotFoundError):
        fetch_media(str(tmp_path / "missing.mp4"))


def test_probe_media(tmp_path: Path):
    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"123")
    payload = {
        "format": {"duration": "42.5"},
        "streams": [
            {"codec_type": "video", "width": 1280, "height": 720, "codec_name": "h264"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    }
    proc = SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
    with patch("shutil.which", return_value="ffprobe"), patch("subprocess.run", return_value=proc):
        meta = probe_media(vid)
    assert meta["duration_sec"] == 42.5 and meta["has_audio"] is True


def test_extract_and_describe_frames(tmp_path: Path):
    vid = tmp_path / "demo.mp4"
    vid.write_bytes(b"video")

    def fake_run(cmd, **_kw):
        p = Path(cmd[-1]).parent
        p.mkdir(parents=True, exist_ok=True)
        (p / "frame_0001.jpg").write_bytes(b"jpg1")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch("shutil.which", return_value="ffmpeg"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        frames = extract_frames(vid, out_dir=tmp_path / "frames", interval_sec=10.0)
    assert len(frames) == 1 and frames[0].timestamp_str == "00:00:00"
    cli = MagicMock()
    cli.chat.return_value = SimpleNamespace(content="Terminal output.")
    describe_frames(frames, client=cli, vision_model="gemma4")
    assert frames[0].caption == "Terminal output."


def test_index_media_end_to_end(tmp_path: Path):
    vid, img, idx_file = tmp_path / "talk.mp4", tmp_path / "f1.jpg", tmp_path / "idx.json"
    vid.write_bytes(b"mp4")
    img.write_bytes(b"jpg")
    cli = MagicMock()
    cli.chat.side_effect = [
        SimpleNamespace(content="Diagram shown."),
        SimpleNamespace(content="Summary."),
    ]
    cli.embed.return_value = SimpleNamespace(embeddings=[[0.1, 0.2], [0.3, 0.4]])
    f = [FrameCaption(0, 0.0, "00:00:00", str(img))]
    with (
        patch(
            "local_sdk.media.probe_media",
            return_value={"duration_sec": 10.0, "width": 1280, "height": 720, "has_audio": True},
        ),
        patch("local_sdk.media.extract_frames", return_value=f),
    ):
        res = index_media(str(vid), work_dir=tmp_path / "w", index_path=idx_file, client=cli)
    assert res.summary == "Summary." and idx_file.exists()


def test_probe_media_falls_back_to_ffmpeg_on_oserror(tmp_path: Path):
    vid = tmp_path / "blocked.mp4"
    vid.write_bytes(b"123")
    stderr = "Duration: 00:00:03.00\nStream #0:0: Video: h264, yuv420p, 640x360, 1 fps"

    def fake_run(cmd, **_kw):
        if "ffprobe" in str(cmd[0]):
            raise OSError(4551, "Blocked by policy")
        return SimpleNamespace(returncode=1, stdout="", stderr=stderr)

    with (
        patch("shutil.which", side_effect=lambda name: f"C:/tools/{name}.exe"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        meta = probe_media(vid)
    assert (
        meta["duration_sec"] == 3.0
        and meta["width"] == 640
        and meta["height"] == 360
        and meta["video_codec"] == "h264"
    )


def test_transcribe_audio_missing_whisper(tmp_path: Path) -> None:
    vid = tmp_path / "audio.mp3"
    vid.write_bytes(b"mp3")

    def fake_run(cmd, **_kw):
        proc = SimpleNamespace(returncode=0, stdout="", stderr="")
        return proc

    with (
        patch("shutil.which", side_effect=lambda name: f"C:/tools/{name}.exe"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = transcribe_audio(str(vid), work_dir=tmp_path)
    assert result == ""


def test_transcribe_audio_ffmpeg_failure(tmp_path: Path) -> None:
    vid = tmp_path / "audio.mp3"
    vid.write_bytes(b"mp3")

    def fake_run(cmd, **_kw):
        proc = SimpleNamespace(returncode=1, stdout="", stderr="")
        return proc

    with (
        patch("shutil.which", side_effect=lambda name: f"C:/tools/{name}.exe"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = transcribe_audio(str(vid), work_dir=tmp_path)
    assert result == ""


def test_transcribe_audio_success(tmp_path: Path) -> None:
    vid = tmp_path / "audio.mp3"
    vid.write_bytes(b"mp3")

    out_dir = tmp_path / "audio"
    out_dir.mkdir(parents=True, exist_ok=True)

    def fake_run(cmd, **_kw):
        if "ffmpeg" in str(cmd[0]):
            # ffmpeg creates wav_path as out_dir / f"{src_path.stem}.wav"
            proc = SimpleNamespace(returncode=0, stdout="", stderr="")
            Path(cmd[-1]).write_bytes(b"RIFF")
        elif "whisper" in str(cmd[0]):
            # whisper creates txt_file as out_dir / f"{wav_path.stem}.txt"
            # Note: whisper passes --output_dir which is out_dir
            # cmd is a list, e.g. [whisper_exe, wav_path, "--model", "...",
            #                          "--output_dir", str(out_dir)]
            output_dir = out_dir  # default to out_dir
            for i, arg in enumerate(cmd):
                if arg == "--output_dir" and i + 1 < len(cmd):
                    output_dir = Path(cmd[i + 1])
                    break
            txt_file = output_dir / "audio.txt"
            txt_file.write_text("Hello world.")
            proc = SimpleNamespace(returncode=0, stdout="", stderr="")
        else:
            proc = SimpleNamespace(returncode=0, stdout="", stderr="")
        return proc

    with (
        patch("shutil.which", side_effect=lambda name: f"C:/tools/{name}.exe"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = transcribe_audio(str(vid), work_dir=tmp_path)
    assert result == "Hello world."


def test_blueprint_to_file_end_to_end(tmp_path: Path):
    vid = tmp_path / "sample.mp4"
    vid.write_bytes(b"mp4")
    cli = MagicMock()
    cli.chat.side_effect = [
        SimpleNamespace(content="Visual breakdown 1."),
        SimpleNamespace(content="Visual breakdown 2."),
        SimpleNamespace(content="Architectural blueprint."),
    ]
    cli.embed.return_value = SimpleNamespace(embeddings=[[0.1, 0.2], [0.3, 0.4]])
    f = [FrameCaption(0, 0.0, "00:00:00", str(vid))]
    with (
        patch(
            "local_sdk.media.probe_media",
            return_value={"duration_sec": 10.0, "width": 1280, "height": 720, "has_audio": True},
        ),
        patch("local_sdk.media.extract_frames", return_value=f),
    ):
        result_path = blueprint_to_file(
            source=str(vid),
            output_path=tmp_path / "bp.md",
            work_dir=tmp_path / "w",
            client=cli,
            vision_model="gemma4",
            summary_model="qwen4",
            interval_sec=10.0,
            max_frames=1,
            on_progress=lambda msg: print(msg, flush=True),
        )
    assert result_path.exists()
    assert result_path.name == "bp.md"


def test_video_to_blueprint_end_to_end(tmp_path: Path):
    vid = tmp_path / "sample.mp4"
    vid.write_bytes(b"mp4")
    cli = MagicMock()
    cli.chat.side_effect = [
        SimpleNamespace(content="Visual breakdown 1."),
        SimpleNamespace(content="Visual breakdown 2."),
        SimpleNamespace(content="Architectural blueprint."),
    ]
    cli.embed.return_value = SimpleNamespace(embeddings=[[0.1, 0.2], [0.3, 0.4]])
    f = [FrameCaption(0, 0.0, "00:00:00", str(vid))]
    with (
        patch(
            "local_sdk.media.probe_media",
            return_value={"duration_sec": 10.0, "width": 1280, "height": 720, "has_audio": True},
        ),
        patch("local_sdk.media.extract_frames", return_value=f),
    ):
        result_path = video_to_blueprint(
            source=str(vid),
            output_path=tmp_path / "bp.md",
            work_dir=tmp_path / "w",
            client=cli,
            vision_model="gemma4",
            summary_model="qwen4",
            interval_sec=10.0,
            max_frames=1,
            on_progress=lambda msg: print(msg, flush=True),
        )
    assert result_path.exists()
    assert result_path.name == "bp.md"
