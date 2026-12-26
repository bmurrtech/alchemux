"""Local media input classification, probing, track selection, and sealing."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union
from urllib.parse import urlparse

from app.utils.file_utils import find_ffmpeg_binary, find_ffprobe_binary
from app.utils.subprocess_utils import run_cancellable

PathLike = Union[str, Path]

ACCEPTED_LOCAL_EXTENSIONS: tuple[str, ...] = (
    "mp4",
    "mkv",
    "mov",
    "webm",
    "mp3",
    "m4a",
    "aac",
    "flac",
    "wav",
    "ogg",
    "opus",
)
ACCEPTED_LOCAL_EXT_SET: frozenset[str] = frozenset(
    f".{ext}" for ext in ACCEPTED_LOCAL_EXTENSIONS
)
ACCEPTED_FORMATS_SHORT = ", ".join(ACCEPTED_LOCAL_EXTENSIONS)

MP4_REMUX_VIDEO_CODECS: frozenset[str] = frozenset(
    {"h264", "avc1", "hevc", "h265", "hev1", "hvc1", "mpeg4", "mp4v"}
)
MP4_REMUX_AUDIO_CODECS: frozenset[str] = frozenset({"aac", "mp3", "alac"})

LOCAL_SEAL_TIMEOUT_SEC = 3600
_PROBE_TIMEOUT_SEC = 60

_ISO_LANG_GROUPS: dict[str, str] = {
    "en": "eng",
    "eng": "eng",
    "es": "spa",
    "spa": "spa",
    "fr": "fra",
    "fra": "fra",
    "fre": "fra",
    "de": "deu",
    "deu": "deu",
    "ger": "deu",
    "it": "ita",
    "ita": "ita",
    "pt": "por",
    "por": "por",
    "ja": "jpn",
    "jpn": "jpn",
    "zh": "zho",
    "zho": "zho",
    "chi": "zho",
    "ko": "kor",
    "kor": "kor",
    "ru": "rus",
    "rus": "rus",
    "nl": "nld",
    "nld": "nld",
    "dut": "nld",
    "pl": "pol",
    "pol": "pol",
    "uk": "ukr",
    "ukr": "ukr",
    "vi": "vie",
    "vie": "vie",
    "ar": "ara",
    "ara": "ara",
    "hi": "hin",
    "hin": "hin",
    "sv": "swe",
    "swe": "swe",
    "no": "nor",
    "nor": "nor",
    "da": "dan",
    "dan": "dan",
    "fi": "fin",
    "fin": "fin",
    "tr": "tur",
    "tur": "tur",
    "cs": "ces",
    "ces": "ces",
    "cze": "ces",
    "ro": "ron",
    "ron": "ron",
    "rum": "ron",
    "el": "ell",
    "ell": "ell",
    "gre": "ell",
    "he": "heb",
    "heb": "heb",
}


class LocalMediaError(RuntimeError):
    """Input/probe/conversion error for local media files."""


@dataclass(frozen=True)
class VideoSealResult:
    """Result of sealing a local file's video output to MP4."""

    path: Path
    mode: str  # "remux" | "normalize"
    lossy: bool

    def companion_label(self) -> str:
        lossy_text = "yes" if self.lossy else "no"
        return f"{self.path} ({self.mode}, lossy={lossy_text})"


@dataclass
class LocalMediaProbe:
    """Structured probe result for an accepted local media file."""

    source_path: Path
    title: str
    duration: Optional[float]
    chapters: list[dict[str, Any]] = field(default_factory=list)
    audio_streams: list[dict[str, Any]] = field(default_factory=list)
    video_streams: list[dict[str, Any]] = field(default_factory=list)
    audio_stream_index: int = 0  # 0-based order among audio streams
    selected_audio_stream: dict[str, Any] = field(default_factory=dict)
    audio_start_offset: float = 0.0
    source_sha256: str = ""

    @property
    def has_video(self) -> bool:
        return bool(self.video_streams)

    @property
    def primary_video_codec(self) -> str:
        if not self.video_streams:
            return ""
        return str(self.video_streams[0].get("codec_name") or "").strip().lower()

    @property
    def primary_video_stream_spec(self) -> str:
        if self.video_streams:
            raw_idx = self.video_streams[0].get("index")
            if isinstance(raw_idx, int) and not isinstance(raw_idx, bool):
                return f"0:{raw_idx}"
        return "0:v:0"

    @property
    def selected_audio_codec(self) -> str:
        return str(self.selected_audio_stream.get("codec_name") or "").strip().lower()

    @property
    def audio_track_description(self) -> str:
        track_num = self.audio_stream_index + 1
        total = max(1, len(self.audio_streams))
        tags = self.selected_audio_stream.get("tags") or {}
        lang = ""
        if isinstance(tags, dict):
            lang = str(tags.get("language") or tags.get("LANGUAGE") or "").strip()
        codec = self.selected_audio_codec or "unknown"
        lang_part = f", lang={lang}" if lang else ""
        return f"track {track_num}/{total} ({codec}{lang_part})"

    def to_metadata_info(self) -> dict[str, Any]:
        info: dict[str, Any] = {"title": self.title}
        if self.duration is not None:
            info["duration"] = self.duration
        if self.chapters:
            info["chapters"] = list(self.chapters)
        return info


def _canonical_lang(raw: Optional[str]) -> str:
    cleaned = (raw or "").strip().lower().replace("_", "-")
    if not cleaned:
        return ""
    base = cleaned.split("-", 1)[0]
    return _ISO_LANG_GROUPS.get(base, base)


def _looks_like_http_url(raw: str) -> bool:
    s = (raw or "").strip()
    if not (s.startswith("http://") or s.startswith("https://")):
        return False
    try:
        parsed = urlparse(s)
        return bool(parsed.scheme in ("http", "https") and parsed.netloc)
    except Exception:
        return False


def classify_input(raw: str) -> tuple[str, str]:
    """Classify a CLI/paste/clipboard input string.

    Returns ``(kind, value)`` where ``kind`` is one of:
    - ``"url"``: valid ``http(s)`` URL
    - ``"local"``: existing readable file with an accepted media extension
    - ``"invalid_local"``: existing directory, unreadable file, or unsupported extension
    - ``"invalid"``: neither a valid URL nor an existing local path
    """
    cleaned = (raw or "").strip()
    if not cleaned:
        return "invalid", (
            f"Empty input. Provide an http(s) URL or local media file "
            f"(accepted formats: {ACCEPTED_FORMATS_SHORT})."
        )
    if _looks_like_http_url(cleaned):
        return "url", cleaned

    candidate = Path(cleaned).expanduser()
    try:
        exists = candidate.exists()
    except OSError:
        exists = False

    if exists:
        if candidate.is_dir():
            return "invalid_local", (
                f"Path is a directory, not a media file: {candidate}. "
                f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
            )
        if not candidate.is_file():
            return "invalid_local", (
                f"Path is not a regular file: {candidate}. "
                f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
            )
        if not os.access(candidate, os.R_OK):
            return "invalid_local", (
                f"Media file is not readable: {candidate}. "
                f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
            )
        ext = candidate.suffix.lower()
        if ext not in ACCEPTED_LOCAL_EXT_SET:
            return "invalid_local", (
                f"Unsupported local media format '{ext or '(no extension)'}'. "
                f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
            )
        return "local", str(candidate.resolve())

    return "invalid", (
        f"Invalid URL or missing local media file: {cleaned}. "
        f"Accepted local formats: {ACCEPTED_FORMATS_SHORT}."
    )


def is_existing_local_media_file(raw: str) -> bool:
    """Return True if ``raw`` points to an existing readable accepted media file."""
    kind, _ = classify_input(raw)
    return kind == "local"


def compute_file_sha256(path: PathLike, *, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest of a local file by streaming chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def select_audio_stream(
    audio_streams: list[dict[str, Any]],
    *,
    preferred_language: str = "eng",
    audio_track: Optional[int] = None,
) -> tuple[int, dict[str, Any]]:
    """Select an audio stream (returns 0-based audio-stream order index and dict).

    Priority:
    1. Explicit ``audio_track`` (1-based audio-stream order); out-of-range raises ``LocalMediaError``.
    2. Stream with ``disposition.default == 1``.
    3. First stream whose language matches ``preferred_language`` (default ``eng``).
    4. First audio stream.
    """
    if not audio_streams:
        raise LocalMediaError(
            f"No audio stream found in local media file. "
            f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
        )

    if audio_track is not None:
        if (
            isinstance(audio_track, bool)
            or audio_track < 1
            or audio_track > len(audio_streams)
        ):
            raise LocalMediaError(
                f"--audio-track {audio_track} is out of range "
                f"(file has {len(audio_streams)} audio stream(s); valid range 1..{len(audio_streams)})."
            )
        idx = audio_track - 1
        return idx, audio_streams[idx]

    for idx, stream in enumerate(audio_streams):
        disp = stream.get("disposition") or {}
        if isinstance(disp, dict) and disp.get("default") in (1, True, "1"):
            return idx, stream

    pref_canon = _canonical_lang(preferred_language or "eng")
    if pref_canon:
        for idx, stream in enumerate(audio_streams):
            tags = stream.get("tags") or {}
            if not isinstance(tags, dict):
                continue
            raw_lang = tags.get("language") or tags.get("LANGUAGE") or ""
            if _canonical_lang(str(raw_lang)) == pref_canon:
                return idx, stream

    return 0, audio_streams[0]


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _run_ffprobe_json(path: Path) -> dict[str, Any]:
    probe_bin = find_ffprobe_binary()
    if probe_bin is None:
        raise LocalMediaError("ffprobe not found on PATH — see docs/install.md")
    # Pass resolved absolute path so filenames starting with '-' are never parsed as flags.
    resolved = str(path.resolve())
    args = [
        str(probe_bin),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        resolved,
    ]
    try:
        completed = run_cancellable(args, timeout=_PROBE_TIMEOUT_SEC, text=True)
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        raise LocalMediaError(
            f"Could not probe local media file '{path.name}': {exc}. "
            f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
        ) from exc

    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout or "").strip()
        raise LocalMediaError(
            f"Corrupt or unreadable media file '{path.name}': {err[:160] or 'ffprobe failed'}. "
            f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
        )
    try:
        data = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise LocalMediaError(
            f"ffprobe returned invalid JSON for '{path.name}': {exc}."
        ) from exc
    if not isinstance(data, dict):
        raise LocalMediaError(f"ffprobe JSON root was not an object for '{path.name}'.")
    return data


def probe_media_duration_sec(path: PathLike) -> Optional[float]:
    """Best-effort ffprobe duration in seconds, or None when unavailable."""
    p = Path(path)
    if not p.is_file():
        return None
    probe_bin = find_ffprobe_binary()
    if probe_bin is None:
        return None
    try:
        completed = run_cancellable(
            [
                str(probe_bin),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(p.resolve()),
            ],
            timeout=30,
            text=True,
        )
        if completed.returncode != 0:
            return None
        val = _parse_float((completed.stdout or "").strip())
        return val if val is not None and val > 0 else None
    except KeyboardInterrupt:
        raise
    except Exception:
        return None


def probe_local_media(
    path: PathLike,
    *,
    preferred_language: str = "eng",
    audio_track: Optional[int] = None,
) -> LocalMediaProbe:
    """Probe a local media file with ffprobe and validate audio track selection."""
    target = Path(path).expanduser()
    if target.is_dir():
        raise LocalMediaError(
            f"Path is a directory, not a media file: {target}. "
            f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
        )
    if not target.is_file():
        raise LocalMediaError(
            f"Local media file not found: {target}. "
            f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
        )
    if target.suffix.lower() not in ACCEPTED_LOCAL_EXT_SET:
        raise LocalMediaError(
            f"Unsupported local media format '{target.suffix or '(no extension)'}'. "
            f"Accepted formats: {ACCEPTED_FORMATS_SHORT}."
        )

    raw = _run_ffprobe_json(target)
    fmt = raw.get("format") if isinstance(raw.get("format"), dict) else {}
    streams = raw.get("streams") if isinstance(raw.get("streams"), list) else []
    audio_streams = [
        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"
    ]
    video_streams = [
        s
        for s in streams
        if isinstance(s, dict)
        and s.get("codec_type") == "video"
        and not (s.get("disposition") or {}).get("attached_pic")
    ]

    audio_idx, chosen_audio = select_audio_stream(
        audio_streams,
        preferred_language=preferred_language,
        audio_track=audio_track,
    )

    duration = _parse_float(fmt.get("duration"))
    if duration is None:
        duration = _parse_float(chosen_audio.get("duration"))

    start_offset = _parse_float(chosen_audio.get("start_time"))
    if start_offset is None:
        start_offset = _parse_float(fmt.get("start_time"))
    if start_offset is None:
        start_offset = 0.0

    chapters: list[dict[str, Any]] = []
    for ch in raw.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        start_t = _parse_float(ch.get("start_time"))
        if start_t is None:
            continue
        tags = ch.get("tags") if isinstance(ch.get("tags"), dict) else {}
        ch_title = str(tags.get("title") or tags.get("TITLE") or "").strip()
        if not ch_title:
            continue
        entry: dict[str, Any] = {"start_time": start_t, "title": ch_title}
        end_t = _parse_float(ch.get("end_time"))
        if end_t is not None:
            entry["end_time"] = end_t
        chapters.append(entry)

    resolved = target.resolve()
    sha256_hex = compute_file_sha256(resolved)
    return LocalMediaProbe(
        source_path=resolved,
        title=target.stem,
        duration=duration,
        chapters=chapters,
        audio_streams=audio_streams,
        video_streams=video_streams,
        audio_stream_index=audio_idx,
        selected_audio_stream=chosen_audio,
        audio_start_offset=start_offset,
        source_sha256=sha256_hex,
    )


def codecs_fit_mp4(video_codec: str, audio_codec: str) -> bool:
    """True when video and audio codecs can be stream-copied losslessly into MP4."""
    v = (video_codec or "").strip().lower()
    a = (audio_codec or "").strip().lower()
    return v in MP4_REMUX_VIDEO_CODECS and a in MP4_REMUX_AUDIO_CODECS


def _audio_codec_args(
    audio_format: str,
    *,
    sample_rate: int = 16000,
    channels: int = 1,
    quality: str = "192k",
    flac_override: bool = False,
) -> list[str]:
    fmt = (audio_format or "flac").strip().lower()
    args: list[str] = []
    if fmt == "flac":
        args.extend(["-c:a", "flac"])
        if flac_override:
            args.extend(["-ar", "16000", "-ac", "1"])
        else:
            if sample_rate and sample_rate > 0:
                args.extend(["-ar", str(sample_rate)])
            if channels and channels > 0:
                args.extend(["-ac", str(channels)])
    elif fmt == "wav":
        args.extend(["-c:a", "pcm_s16le"])
        if sample_rate and sample_rate > 0:
            args.extend(["-ar", str(sample_rate)])
        if channels and channels > 0:
            args.extend(["-ac", str(channels)])
    elif fmt == "mp3":
        args.extend(["-c:a", "libmp3lame"])
        if quality:
            args.extend(["-b:a", str(quality)])
    elif fmt in ("aac", "m4a"):
        args.extend(["-c:a", "aac"])
        if quality:
            args.extend(["-b:a", str(quality)])
    elif fmt == "alac":
        args.extend(["-c:a", "alac"])
    elif fmt == "opus":
        args.extend(["-c:a", "libopus"])
        if quality:
            args.extend(["-b:a", str(quality)])
    elif fmt in ("vorbis", "ogg"):
        args.extend(["-c:a", "libvorbis"])
        if quality:
            args.extend(["-b:a", str(quality)])
    else:
        args.extend(["-c:a", "flac"])
    return args


def _atomic_ffmpeg_write(args_template: list[str], output_path: Path) -> Path:
    """Write via FFmpeg into a sibling temp file, then atomically replace ``output_path``."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f".{output_path.stem}.part{output_path.suffix}")
    args = [str(a) if a != "__OUT__" else str(tmp_path) for a in args_template]
    try:
        completed = run_cancellable(args, timeout=LOCAL_SEAL_TIMEOUT_SEC, text=False)
        if completed.returncode != 0:
            err = (
                (completed.stderr or completed.stdout or b"")
                .decode("utf-8", errors="replace")
                .strip()
            )
            raise LocalMediaError(
                f"FFmpeg failed sealing '{output_path.name}': {err[:200] or completed.returncode}"
            )
        if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise LocalMediaError(
                f"FFmpeg produced an empty output: {output_path.name}"
            )
        tmp_path.replace(output_path)
        return output_path
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except KeyboardInterrupt:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def seal_local_audio(
    source_path: PathLike,
    output_path: PathLike,
    *,
    audio_stream_index: int = 0,
    audio_format: str = "flac",
    sample_rate: int = 16000,
    channels: int = 1,
    quality: str = "192k",
    flac_override: bool = False,
) -> Path:
    """Extract and seal the selected audio stream from a local media file."""
    ffmpeg_bin = find_ffmpeg_binary() or (
        Path(shutil.which("ffmpeg")) if shutil.which("ffmpeg") else None
    )
    if ffmpeg_bin is None:
        raise LocalMediaError("ffmpeg not found on PATH — see docs/install.md")

    src = Path(source_path).resolve()
    out = Path(output_path)
    codec_args = _audio_codec_args(
        audio_format,
        sample_rate=sample_rate,
        channels=channels,
        quality=quality,
        flac_override=flac_override,
    )
    args = [
        str(ffmpeg_bin),
        "-y",
        "-i",
        str(src),
        "-map",
        f"0:a:{int(audio_stream_index)}",
        "-vn",
        "-sn",
        "-dn",
        *codec_args,
        "__OUT__",
    ]
    return _atomic_ffmpeg_write(args, out)


def seal_local_video(
    source_path: PathLike,
    output_path: PathLike,
    *,
    audio_stream_index: int = 0,
    video_stream_spec: str = "0:v:0",
    video_codec: str = "",
    audio_codec: str = "",
) -> VideoSealResult:
    """Remux local video losslessly when codecs fit MP4; else normalize to H.264/AAC MP4."""
    ffmpeg_bin = find_ffmpeg_binary() or (
        Path(shutil.which("ffmpeg")) if shutil.which("ffmpeg") else None
    )
    if ffmpeg_bin is None:
        raise LocalMediaError("ffmpeg not found on PATH — see docs/install.md")

    src = Path(source_path).resolve()
    out = Path(output_path)
    if out.suffix.lower() != ".mp4":
        out = out.with_suffix(".mp4")

    if codecs_fit_mp4(video_codec, audio_codec):
        mode = "remux"
        lossy = False
        codec_args = ["-c", "copy", "-movflags", "+faststart"]
        if (video_codec or "").strip().lower() in ("hevc", "h265", "hev1", "hvc1"):
            codec_args.extend(["-tag:v", "hvc1"])
    else:
        mode = "normalize"
        lossy = True
        codec_args = [
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
        ]

    args = [
        str(ffmpeg_bin),
        "-y",
        "-i",
        str(src),
        "-map",
        video_stream_spec or "0:v:0",
        "-map",
        f"0:a:{int(audio_stream_index)}",
        "-sn",
        "-dn",
        *codec_args,
        "__OUT__",
    ]
    sealed = _atomic_ffmpeg_write(args, out)
    return VideoSealResult(path=sealed, mode=mode, lossy=lossy)
