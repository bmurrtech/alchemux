"""SRT and WebVTT caption export from speaker-timeline turns (PRD 0004 FR-4, FR-5).

Builds SRT in pure Python from canonical speaker-timeline turns, converts SRT
to WebVTT via system FFmpeg (never ``-map 0:s:N``), optionally annotates VTT
cue identifiers with ``speaker-N`` without putting visible ``Speaker N:``
prefixes in default cue text, and validates both outputs.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence, Union

from app.core.speaker_timeline import (
    DEFAULT_MIN_SPEAKING_SEC,
    SpeakerTurn,
    filter_ghost_speakers,
    speaker_display_map,
    speaker_timeline_path_for,
    write_speaker_timeline_json,
)
from app.utils.subprocess_utils import run_cancellable

PathLike = Union[str, Path]
Runner = Callable[[list[str]], None]

DEFAULT_MAX_LINE_CHARS = 42
DEFAULT_MAX_LINES = 2
_SRT_TIME_RE = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})"
)
_VTT_TIME_RE = re.compile(
    r"^(?:(\d{2,}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{2,}):)?(\d{2}):(\d{2})\.(\d{3})"
)


class CaptionExportError(RuntimeError):
    """Raised when caption conversion or validation fails."""


@dataclass(frozen=True)
class CaptionCue:
    """One rendered caption cue with integer millisecond bounds."""

    index: int
    start_ms: int
    end_ms: int
    lines: tuple[str, ...]
    speaker_id: str = ""
    speaker_num: Optional[int] = None

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def format_srt_timestamp(ms: int) -> str:
    """Format integer milliseconds as ``HH:MM:SS,mmm``."""
    total = max(0, int(ms))
    hours, rem = divmod(total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _wrap_words_to_lines(text: str, max_line_chars: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        if len(cur) + 1 + len(word) <= max_line_chars:
            cur = f"{cur} {word}"
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def _split_lines_into_cues(lines: list[str], max_lines: int) -> list[tuple[str, ...]]:
    if not lines:
        return []
    step = max(1, max_lines)
    return [tuple(lines[i : i + step]) for i in range(0, len(lines), step)]


def build_caption_cues(
    entries: Sequence[SpeakerTurn],
    *,
    diarized: bool = True,
    speaker_prefix: bool = False,
    max_line_chars: int = DEFAULT_MAX_LINE_CHARS,
    max_lines: int = DEFAULT_MAX_LINES,
    min_speaking_sec: float = DEFAULT_MIN_SPEAKING_SEC,
    max_duration_sec: Optional[float] = None,
) -> list[CaptionCue]:
    """Convert speaker-timeline turns into sorted, clamped, wrapped caption cues."""
    cleaned = [e for e in entries if (e.words or "").strip()]
    if not cleaned:
        return []
    cleaned.sort(key=lambda e: (e.start_time, e.end_time))

    filtered = (
        filter_ghost_speakers(cleaned, min_speaking_sec=min_speaking_sec)
        if diarized
        else list(cleaned)
    )
    if not filtered:
        return []

    active_speakers = {e.speaker for e in filtered}
    is_multi_speaker = diarized and len(active_speakers) >= 2
    spk_map = speaker_display_map(filtered) if is_multi_speaker else {}
    spk_num_map = {
        spk: idx for idx, spk in enumerate(spk_map.keys(), start=1)
    }

    raw_cues: list[tuple[int, int, tuple[str, ...], str, Optional[int]]] = []
    for entry in filtered:
        words = " ".join(entry.words.split())
        if not words:
            continue
        spk_num = spk_num_map.get(entry.speaker) if is_multi_speaker else None
        if speaker_prefix and is_multi_speaker and spk_num is not None:
            cue_text = f"Speaker {spk_num}: {words}"
        else:
            cue_text = words

        wrapped = _wrap_words_to_lines(cue_text, max_line_chars=max_line_chars)
        cue_blocks = _split_lines_into_cues(wrapped, max_lines=max_lines)
        if not cue_blocks:
            continue

        start_ms = max(0, int(round(entry.start_time * 1000)))
        end_ms = max(0, int(round(entry.end_time * 1000)))
        if end_ms <= start_ms:
            est_ms = max(1000, min(5000, len(words) * 60))
            end_ms = start_ms + est_ms
        total_dur = max(len(cue_blocks), end_ms - start_ms)

        lengths = [max(1, len(" ".join(block))) for block in cue_blocks]
        total_chars = sum(lengths)
        cursor = start_ms
        for idx, (block, char_len) in enumerate(zip(cue_blocks, lengths)):
            remaining_blocks = len(cue_blocks) - idx - 1
            if idx == len(cue_blocks) - 1:
                block_end = start_ms + total_dur
            else:
                share = max(1, int(round(total_dur * (char_len / total_chars))))
                max_allowed_end = start_ms + total_dur - remaining_blocks
                block_end = min(max_allowed_end, cursor + share)
            if block_end <= cursor:
                block_end = cursor + 1
            raw_cues.append((cursor, block_end, block, entry.speaker, spk_num))
            cursor = block_end

    if not raw_cues:
        return []

    raw_cues.sort(key=lambda item: (item[0], item[1]))
    # Clamp overlaps so turn starts stay as faithful as possible while keeping end > start.
    clamped: list[list] = []
    for start_ms, end_ms, block, spk_id, spk_num in raw_cues:
        if clamped:
            prev = clamped[-1]
            if start_ms < prev[1]:
                if start_ms > prev[0]:
                    prev[1] = start_ms
                else:
                    start_ms = prev[1]
            if end_ms <= start_ms:
                end_ms = start_ms + 1
        clamped.append([start_ms, end_ms, block, spk_id, spk_num])

    if max_duration_sec is not None and max_duration_sec > 0:
        max_ms = int(round(float(max_duration_sec) * 1000))
        if max_ms > 0 and clamped:
            # Clamp any cue end exceeding sealed-audio duration while keeping
            # cues strictly increasing and positive-duration (end_ms > start_ms).
            for idx in range(len(clamped) - 1, -1, -1):
                remaining = len(clamped) - 1 - idx
                allowed_end = max(1, max_ms - remaining)
                if clamped[idx][1] > allowed_end:
                    clamped[idx][1] = allowed_end
                if clamped[idx][0] >= clamped[idx][1]:
                    clamped[idx][0] = max(0, clamped[idx][1] - 1)
                if idx > 0 and clamped[idx][0] < clamped[idx - 1][1]:
                    clamped[idx - 1][1] = clamped[idx][0]
            # Drop any cues that collapsed completely when sealed audio is tiny.
            clamped = [c for c in clamped if c[1] > c[0] and c[1] <= max_ms]
            # Ensure strictly increasing start times after clamping.
            rebuilt: list[list] = []
            for item in clamped:
                if rebuilt and item[0] <= rebuilt[-1][0]:
                    new_start = rebuilt[-1][0] + 1
                    if new_start >= item[1]:
                        continue
                    item[0] = new_start
                    if rebuilt[-1][1] > item[0]:
                        rebuilt[-1][1] = item[0]
                if item[1] > item[0]:
                    rebuilt.append(item)
            clamped = rebuilt

    return [
        CaptionCue(
            index=idx,
            start_ms=item[0],
            end_ms=item[1],
            lines=item[2],
            speaker_id=item[3],
            speaker_num=item[4],
        )
        for idx, item in enumerate(clamped, start=1)
    ]


def render_srt(cues: Sequence[CaptionCue]) -> str:
    """Render caption cues to UTF-8 LF SRT text."""
    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        stamp = f"{format_srt_timestamp(cue.start_ms)} --> {format_srt_timestamp(cue.end_ms)}"
        body = "\n".join(cue.lines)
        blocks.append(f"{idx}\n{stamp}\n{body}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def _hms_to_ms(hours: Optional[str], minutes: str, seconds: str, millis: str) -> int:
    h = int(hours) if hours is not None else 0
    return h * 3_600_000 + int(minutes) * 60_000 + int(seconds) * 1000 + int(millis)


def parse_srt(text: str) -> list[tuple[int, int, str]]:
    """Parse SRT text into ``(start_ms, end_ms, cue_text)`` tuples."""
    cleaned = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []
    cues: list[tuple[int, int, str]] = []
    for block in re.split(r"\n{2,}", cleaned):
        lines = block.splitlines()
        if not lines:
            continue
        time_idx = 1 if len(lines) > 1 and lines[0].strip().isdigit() else 0
        if time_idx >= len(lines):
            continue
        match = _SRT_TIME_RE.match(lines[time_idx].strip())
        if not match:
            continue
        start_ms = _hms_to_ms(*match.groups()[:4])
        end_ms = _hms_to_ms(*match.groups()[4:])
        body = " ".join(ln.strip() for ln in lines[time_idx + 1 :] if ln.strip())
        cues.append((start_ms, end_ms, body))
    return cues


def parse_vtt(text: str) -> list[tuple[int, int, str, str]]:
    """Parse WebVTT text into ``(start_ms, end_ms, cue_text, cue_id)`` tuples."""
    cleaned = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []
    blocks = re.split(r"\n{2,}", cleaned)
    cues: list[tuple[int, int, str, str]] = []
    for idx, block in enumerate(blocks):
        lines = block.splitlines()
        if not lines:
            continue
        if idx == 0 and lines[0].strip().startswith("WEBVTT"):
            continue
        if lines[0].strip().startswith(("NOTE", "STYLE", "REGION")):
            continue
        cue_id = ""
        time_idx = 0
        match = _VTT_TIME_RE.match(lines[0].strip())
        if not match and len(lines) > 1:
            cue_id = lines[0].strip()
            time_idx = 1
            match = _VTT_TIME_RE.match(lines[1].strip())
        if not match:
            continue
        start_ms = _hms_to_ms(*match.groups()[:4])
        end_ms = _hms_to_ms(*match.groups()[4:])
        body = " ".join(ln.strip() for ln in lines[time_idx + 1 :] if ln.strip())
        cues.append((start_ms, end_ms, body, cue_id))
    return cues


def _annotate_vtt_speaker_ids(vtt_path: Path, cues: Sequence[CaptionCue]) -> None:
    """Attach ``speaker-N-<idx>`` cue IDs without changing visible cue text."""
    speaker_nums = {c.speaker_num for c in cues if c.speaker_num is not None}
    if len(speaker_nums) < 2:
        return
    raw = vtt_path.read_text(encoding="utf-8").lstrip("\ufeff")
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = re.split(r"\n{2,}", normalized)
    if not blocks or not blocks[0].startswith("WEBVTT"):
        return

    out_blocks: list[str] = [blocks[0]]
    cue_idx = 0
    for block in blocks[1:]:
        lines = block.splitlines()
        if not lines:
            continue
        first_is_time = _VTT_TIME_RE.match(lines[0].strip()) is not None
        if first_is_time and cue_idx < len(cues):
            spk_num = cues[cue_idx].speaker_num
            cue_idx += 1
            if spk_num is not None:
                out_blocks.append(f"speaker-{spk_num}-{cue_idx}\n" + "\n".join(lines))
                continue
        elif len(lines) > 1 and _VTT_TIME_RE.match(lines[1].strip()) is not None:
            cue_idx += 1
        out_blocks.append("\n".join(lines))
    vtt_path.write_text("\n\n".join(out_blocks) + "\n", encoding="utf-8", newline="\n")


def _default_ffmpeg_runner(args: list[str]) -> None:
    result = run_cancellable(
        args,
        check=False,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(err[:300] or f"ffmpeg exited {result.returncode}")


def convert_srt_to_vtt(
    srt_path: PathLike,
    vtt_path: PathLike,
    *,
    cues: Optional[Sequence[CaptionCue]] = None,
    ffmpeg_bin: Optional[str] = None,
    runner: Optional[Runner] = None,
) -> Path:
    """Convert an SRT file to WebVTT via FFmpeg argument list (never ``-map 0:s:N``)."""
    srt = Path(srt_path)
    vtt = Path(vtt_path)
    if not srt.is_file() or srt.stat().st_size == 0:
        raise CaptionExportError(f"SRT file is missing or empty: {srt}")
    exe = ffmpeg_bin or shutil.which("ffmpeg")
    if not exe:
        raise CaptionExportError("ffmpeg not found on PATH for caption conversion")
    vtt.parent.mkdir(parents=True, exist_ok=True)
    args = [exe, "-y", "-i", str(srt), "-c:s", "webvtt", str(vtt)]
    run = runner or _default_ffmpeg_runner
    try:
        run(args)
    except CaptionExportError:
        raise
    except Exception as exc:
        raise CaptionExportError(f"FFmpeg SRT->VTT conversion failed: {exc}") from exc
    if not vtt.is_file() or vtt.stat().st_size == 0:
        raise CaptionExportError(f"FFmpeg did not produce VTT output: {vtt}")
    # Ensure LF line endings consistently across platforms.
    content = vtt.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    vtt.write_text(content, encoding="utf-8", newline="\n")
    if cues:
        _annotate_vtt_speaker_ids(vtt, cues)
    return vtt


def validate_captions(srt_path: PathLike, vtt_path: PathLike) -> tuple[int, int]:
    """Validate SRT/VTT pair: non-empty, WEBVTT header, matching counts, monotonic times."""
    srt = Path(srt_path)
    vtt = Path(vtt_path)
    if not srt.is_file() or srt.stat().st_size == 0:
        raise CaptionExportError(f"SRT file is missing or empty: {srt}")
    if not vtt.is_file() or vtt.stat().st_size == 0:
        raise CaptionExportError(f"VTT file is missing or empty: {vtt}")

    vtt_text = vtt.read_text(encoding="utf-8").lstrip("\ufeff")
    if not vtt_text.startswith("WEBVTT"):
        raise CaptionExportError("VTT output is missing required WEBVTT header")
    srt_text = srt.read_text(encoding="utf-8")

    srt_cues = parse_srt(srt_text)
    vtt_cues = parse_vtt(vtt_text)
    if not srt_cues:
        raise CaptionExportError("SRT contains zero caption cues")
    if len(srt_cues) != len(vtt_cues):
        raise CaptionExportError(
            f"Caption cue count mismatch: SRT has {len(srt_cues)}, VTT has {len(vtt_cues)}"
        )

    for label, seq in (
        ("SRT", [(s, e) for s, e, _t in srt_cues]),
        ("VTT", [(s, e) for s, e, _t, _cid in vtt_cues]),
    ):
        prev_start = -1
        prev_end = -1
        for idx, (start_ms, end_ms) in enumerate(seq, start=1):
            if end_ms <= start_ms:
                raise CaptionExportError(
                    f"{label} cue {idx} has non-positive duration ({start_ms} >= {end_ms})"
                )
            if idx > 1:
                if start_ms <= prev_start:
                    raise CaptionExportError(
                        f"{label} cue {idx} timestamps are not strictly increasing"
                    )
                if start_ms < prev_end:
                    raise CaptionExportError(
                        f"{label} cue {idx} overlaps previous cue ({start_ms} < {prev_end})"
                    )
            prev_start = start_ms
            prev_end = end_ms
    return len(srt_cues), len(vtt_cues)


def export_captions(
    media_path: PathLike,
    entries: Sequence[SpeakerTurn],
    *,
    diarized: bool = True,
    speaker_prefix: bool = False,
    save_speaker_timeline: bool = True,
    ffmpeg_bin: Optional[str] = None,
    runner: Optional[Runner] = None,
    max_duration_sec: Optional[float] = None,
) -> tuple[Path, Path, Optional[Path]]:
    """Write ``<stem>.srt``, ``<stem>.vtt``, and optionally ``<stem>.speaker-timeline.json``."""
    cues = build_caption_cues(
        entries,
        diarized=diarized,
        speaker_prefix=speaker_prefix,
        max_duration_sec=max_duration_sec,
    )
    if not cues:
        raise CaptionExportError("No non-empty speaker turns available for captions")

    media = Path(media_path)
    srt_path = media.with_name(f"{media.stem}.srt")
    vtt_path = media.with_name(f"{media.stem}.vtt")
    timeline_path = speaker_timeline_path_for(media)

    srt_path.write_text(render_srt(cues), encoding="utf-8", newline="\n")
    try:
        convert_srt_to_vtt(
            srt_path, vtt_path, cues=cues, ffmpeg_bin=ffmpeg_bin, runner=runner
        )
        validate_captions(srt_path, vtt_path)
    except BaseException:
        for partial in (srt_path, vtt_path):
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    if save_speaker_timeline:
        write_speaker_timeline_json(entries, timeline_path)
        return srt_path, vtt_path, timeline_path
    return srt_path, vtt_path, None
