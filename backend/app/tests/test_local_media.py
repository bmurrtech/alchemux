"""Behavior specs for PRD 0005 Phase E: local media input, track selection, video remux/normalize, and timeouts."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.cli.app import app  # noqa: E402
from app.cli.argv_normalize import normalize_argv  # noqa: E402
from app.cli.url_input import acquire_url  # noqa: E402
from app.core.captions import build_caption_cues  # noqa: E402
from app.core.local_media import (  # noqa: E402
    ACCEPTED_LOCAL_EXTENSIONS,
    LocalMediaError,
    classify_input,
    codecs_fit_mp4,
    compute_file_sha256,
    select_audio_stream,
)
from app.core.speaker_timeline import SpeakerTurn  # noqa: E402
from app.core.stt_engine import EXTRACT_WAV_TIMEOUT_SEC  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def test_extract_wav_timeout_is_3600_seconds() -> None:
    assert EXTRACT_WAV_TIMEOUT_SEC == 3600


def test_classify_input_accepts_urls_and_all_supported_local_extensions(
    tmp_path: Path,
) -> None:
    assert classify_input("https://example.com/watch?v=1")[0] == "url"
    assert classify_input("http://example.com/file.mp3")[0] == "url"

    for ext in ACCEPTED_LOCAL_EXTENSIONS:
        f = tmp_path / f"sample.{ext}"
        f.write_bytes(b"stub")
        kind, value = classify_input(str(f))
        assert kind == "local", f"expected local for .{ext}"
        assert value == str(f.resolve())

    # Unsupported extension fails fast with short accepted-format list.
    bad_ext = tmp_path / "notes.txt"
    bad_ext.write_text("hi")
    kind, msg = classify_input(str(bad_ext))
    assert kind == "invalid_local"
    assert "mp4" in msg and "flac" in msg

    # Directory fails fast.
    kind_dir, msg_dir = classify_input(str(tmp_path))
    assert kind_dir == "invalid_local"
    assert "directory" in msg_dir.lower()

    # Missing file fails fast with accepted-format list.
    kind_miss, msg_miss = classify_input(str(tmp_path / "missing.mp4"))
    assert kind_miss == "invalid"
    assert "mp4" in msg_miss and "opus" in msg_miss


def test_select_audio_stream_priority_and_override() -> None:
    streams = [
        {
            "index": 0,
            "codec_name": "aac",
            "disposition": {"default": 0},
            "tags": {"language": "jpn"},
        },
        {
            "index": 1,
            "codec_name": "aac",
            "disposition": {"default": 0},
            "tags": {"language": "eng"},
        },
        {
            "index": 2,
            "codec_name": "opus",
            "disposition": {"default": 1},
            "tags": {"language": "spa"},
        },
    ]
    # Default-flagged stream wins over preferred language.
    idx, chosen = select_audio_stream(streams, preferred_language="eng")
    assert idx == 2 and chosen["codec_name"] == "opus"

    # Without default flag, preferred language (ISO 639-1 or 639-2) wins over first stream.
    no_default = [
        {
            "index": 0,
            "codec_name": "aac",
            "disposition": {"default": 0},
            "tags": {"language": "jpn"},
        },
        {
            "index": 1,
            "codec_name": "aac",
            "disposition": {"default": 0},
            "tags": {"language": "en"},
        },
    ]
    idx_pref, _ = select_audio_stream(no_default, preferred_language="eng")
    assert idx_pref == 1

    # Without default or preferred match, first stream wins.
    idx_first, _ = select_audio_stream(no_default, preferred_language="fra")
    assert idx_first == 0

    # Explicit 1-based --audio-track overrides everything.
    idx_ovr, _ = select_audio_stream(streams, preferred_language="eng", audio_track=2)
    assert idx_ovr == 1

    # Out-of-range --audio-track fails fast.
    with pytest.raises(LocalMediaError, match="out of range"):
        select_audio_stream(streams, audio_track=4)
    with pytest.raises(LocalMediaError, match="out of range"):
        select_audio_stream(streams, audio_track=0)


def test_codecs_fit_mp4_matrix() -> None:
    assert codecs_fit_mp4("h264", "aac") is True
    assert codecs_fit_mp4("hevc", "alac") is True
    assert codecs_fit_mp4("vp9", "opus") is False
    assert codecs_fit_mp4("h264", "vorbis") is False


def test_primary_video_stream_spec_skips_attached_pic_and_hevc_sets_hvc1(
    tmp_path: Path, monkeypatch
) -> None:
    import json as _json

    from app.core import local_media

    src = tmp_path / "in.mkv"
    src.write_bytes(b"mkv")
    ffprobe_payload = {
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "disposition": {"attached_pic": 1},
            },
            {
                "index": 1,
                "codec_type": "video",
                "codec_name": "hevc",
                "disposition": {"attached_pic": 0},
            },
            {
                "index": 2,
                "codec_type": "audio",
                "codec_name": "aac",
                "disposition": {"default": 1},
            },
        ],
        "format": {"duration": "2.0"},
        "chapters": [],
    }
    monkeypatch.setattr(
        local_media, "find_ffprobe_binary", lambda: Path("/usr/bin/ffprobe")
    )
    monkeypatch.setattr(
        local_media,
        "run_cancellable",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            args=[], returncode=0, stdout=_json.dumps(ffprobe_payload), stderr=""
        ),
    )
    probe = local_media.probe_local_media(src)
    assert probe.primary_video_stream_spec == "0:1"
    assert probe.primary_video_codec == "hevc"

    captured: list[list[str]] = []

    def fake_atomic(args, out_path: Path):
        captured.append(args)
        out_path.write_bytes(b"mp4")
        return out_path

    monkeypatch.setattr(
        local_media, "find_ffmpeg_binary", lambda: Path("/usr/bin/ffmpeg")
    )
    monkeypatch.setattr(local_media, "_atomic_ffmpeg_write", fake_atomic)
    res = local_media.seal_local_video(
        src,
        tmp_path / "out.mp4",
        audio_stream_index=0,
        video_stream_spec=probe.primary_video_stream_spec,
        video_codec=probe.primary_video_codec,
        audio_codec=probe.selected_audio_codec,
    )
    assert res.mode == "remux" and res.lossy is False
    assert captured
    cmd = captured[0]
    assert "-map" in cmd and "0:1" in cmd
    assert "-tag:v" in cmd and cmd[cmd.index("-tag:v") + 1] == "hvc1"


def test_captions_clamp_last_cue_end_to_sealed_audio_duration() -> None:
    turns = [
        SpeakerTurn("speaker_0", 0.0, 4.0, "First sentence spoken here."),
        SpeakerTurn("speaker_0", 4.0, 12.5, "Second sentence runs past end."),
    ]
    cues = build_caption_cues(turns, diarized=False, max_duration_sec=10.0)
    assert cues
    assert cues[-1].end_ms <= 10_000
    for i in range(1, len(cues)):
        assert cues[i].start_ms > cues[i - 1].start_ms
        assert cues[i].end_ms > cues[i].start_ms


def test_normalize_argv_and_url_input_accept_local_media_files(tmp_path: Path) -> None:
    sample = tmp_path / "talk.mp4"
    sample.write_bytes(b"stub")

    assert normalize_argv(
        ["amx", str(sample), "--audio-track", "2", "--transcribe"]
    ) == ["amx", "--audio-track", "2", "--transcribe", str(sample)]

    with patch("app.cli.url_input._read_clipboard", return_value=(str(sample), None)):
        with patch("app.cli.url_input.inquirer", None):
            value, overrides = acquire_url(
                url_arg=None, use_clipboard=True, is_tty=False
            )
            assert value == str(sample)
            assert overrides == {}

    with patch("app.cli.url_input._check_prerequisites", return_value=True):
        with patch(
            "app.cli.url_input._interactive_url_prompt", return_value=str(sample)
        ):
            with patch(
                "app.cli.url_input._interactive_overrides_prompt", return_value={}
            ):
                value2, _ = acquire_url(url_arg=None, use_clipboard=False, is_tty=True)
                assert value2 == str(sample)


@pytest.mark.skipif(
    not HAS_FFMPEG, reason="ffmpeg/ffprobe required for local media tests"
)
def test_cli_local_audio_seal_provenance_and_video_warn_skip(
    tmp_path: Path, monkeypatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    cfg_dir.mkdir()
    out_dir.mkdir()
    (cfg_dir / ".env").write_text("")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\n'
        "[ui]\nauto_open = false\n"
        "[local_ai]\nauto_transcribe = false\nauto_summarize = false\n"
    )
    src = tmp_path / "my-talk.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            str(src),
        ],
        check=True,
        capture_output=True,
    )
    before_sha = compute_file_sha256(src)
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))

    # Audio-only local file with --video warns and skips video, keeping audio seal.
    res = CliRunner().invoke(app, ["--plain", "--video", str(src)])
    assert res.exit_code == 0, res.stdout
    assert "skipping video" in res.stdout.lower()
    assert compute_file_sha256(src) == before_sha  # Source never modified!

    sealed = list(out_dir.rglob("*.flac"))
    assert len(sealed) == 1
    assert list(out_dir.rglob("*.mp4")) == []
    comps = list(out_dir.rglob("*.info.md"))
    assert len(comps) == 1
    text = comps[0].read_text(encoding="utf-8")
    assert "## Title\n\nmy-talk" in text
    assert str(src.resolve()) in text
    assert before_sha in text
    assert "## Audio Start Offset" in text
    assert "## Audio Track" in text


@pytest.mark.skipif(
    not HAS_FFMPEG, reason="ffmpeg/ffprobe required for local media tests"
)
def test_cli_local_video_remux_and_normalize_and_leading_dash_path(
    tmp_path: Path, monkeypatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    cfg_dir.mkdir()
    out_dir.mkdir()
    (cfg_dir / ".env").write_text("")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\n'
        "[ui]\nauto_open = false\n"
        "[local_ai]\nauto_transcribe = false\nauto_summarize = false\n"
    )
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))

    # 1. H.264/AAC MKV -> lossless remux to MP4 (lossy=no)
    mkv_fit = tmp_path / "clip-fit.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=160x120:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(mkv_fit),
        ],
        check=True,
        capture_output=True,
    )
    res_remux = CliRunner().invoke(app, ["--plain", "--video", str(mkv_fit)])
    assert res_remux.exit_code == 0, res_remux.stdout
    comp_fit = next(out_dir.rglob("clip-fit.info.md")).read_text(encoding="utf-8")
    assert "remux, lossy=no" in comp_fit

    # 2. VP8/Vorbis WebM -> normalize to H.264/AAC MP4 (lossy=yes)
    webm_norm = tmp_path / "clip-norm.webm"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=160x120:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libvpx",
            "-c:a",
            "libvorbis",
            str(webm_norm),
        ],
        check=True,
        capture_output=True,
    )
    res_norm = CliRunner().invoke(app, ["--plain", "--video", str(webm_norm)])
    assert res_norm.exit_code == 0, res_norm.stdout
    comp_norm = next(out_dir.rglob("clip-norm.info.md")).read_text(encoding="utf-8")
    assert "normalize, lossy=yes" in comp_norm

    # 3. Leading-dash filename passed safely after '--' via CLI.
    dash_file = tmp_path / "-dash-clip.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:duration=1",
            str(dash_file),
        ],
        check=True,
        capture_output=True,
    )
    monkeypatch.chdir(tmp_path)
    res_dash = CliRunner().invoke(app, ["--plain", "--", "-dash-clip.wav"])
    assert res_dash.exit_code == 0, res_dash.stdout
    comp_dash = next(out_dir.rglob("*dash-clip.info.md")).read_text(encoding="utf-8")
    assert "-dash-clip" in comp_dash

    # 4. Multi-track MKV: --audio-track 2 selects second stream; out-of-range fails exit 4.
    multi_mkv = tmp_path / "multi-track.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=1",
            "-map",
            "0:a",
            "-map",
            "1:a",
            "-metadata:s:a:0",
            "language=jpn",
            "-metadata:s:a:1",
            "language=spa",
            "-c:a",
            "aac",
            str(multi_mkv),
        ],
        check=True,
        capture_output=True,
    )
    res_tr2 = CliRunner().invoke(app, ["--plain", "--audio-track", "2", str(multi_mkv)])
    assert res_tr2.exit_code == 0, res_tr2.stdout
    comp_tr2 = next(out_dir.rglob("multi-track.info.md")).read_text(encoding="utf-8")
    assert "track 2/2" in comp_tr2
    assert "lang=spa" in comp_tr2

    res_bad_tr = CliRunner().invoke(
        app, ["--plain", "--audio-track", "5", str(multi_mkv)]
    )
    combined_bad_tr = (res_bad_tr.stdout or "") + (res_bad_tr.stderr or "")
    assert res_bad_tr.exit_code == 4, combined_bad_tr
    assert "out of range" in combined_bad_tr.lower()


@pytest.mark.skipif(
    not HAS_FFMPEG, reason="ffmpeg/ffprobe required for local media tests"
)
def test_cli_local_unsupported_and_no_audio_fail_fast(
    tmp_path: Path, monkeypatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    cfg_dir.mkdir()
    out_dir.mkdir()
    (cfg_dir / ".env").write_text("")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\n' "[ui]\nauto_open = false\n"
    )
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))

    # Unsupported extension -> exit 4 with accepted format list.
    bad = tmp_path / "file.txt"
    bad.write_text("hello")
    res_bad = CliRunner().invoke(app, ["--plain", str(bad)])
    combined_bad = (res_bad.stdout or "") + (res_bad.stderr or "")
    assert res_bad.exit_code == 4, combined_bad
    assert "E-IN-LOCAL-MEDIA" in combined_bad
    assert "mp4" in combined_bad and "flac" in combined_bad

    # Video-only MP4 with no audio stream -> exit 4.
    no_audio = tmp_path / "silent-video.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=160x120:rate=15",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(no_audio),
        ],
        check=True,
        capture_output=True,
    )
    res_no_audio = CliRunner().invoke(app, ["--plain", str(no_audio)])
    combined_no_audio = (res_no_audio.stdout or "") + (res_no_audio.stderr or "")
    assert res_no_audio.exit_code == 4, combined_no_audio
    assert "no audio stream" in combined_no_audio.lower()
