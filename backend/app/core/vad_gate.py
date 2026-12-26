"""Pure-stdlib Silero VAD segment parsing, silence gating, and WAV slicing."""

from __future__ import annotations

import array
import json
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence, Union

PathLike = Union[str, Path]

DEFAULT_PAD_SEC = 0.3
DEFAULT_MERGE_GAP_SEC = 1.0
DEFAULT_SLICE_TARGET_SEC = 30.0
DEFAULT_SLICE_MAX_SEC = 45.0
DEFAULT_30B_LIMIT_SEC = 3600.0
DEFAULT_30B_TARGET_SEC = 3000.0


@dataclass(frozen=True)
class SpeechRegion:
    """Speech interval in seconds on the original media clock."""

    start_sec: float
    end_sec: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end_sec - self.start_sec)


def _float_or_none(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_vad_segments_json(
    raw_or_path: Union[str, Path, dict[str, Any], list[Any]],
    *,
    sample_rate: int = 16000,
) -> list[SpeechRegion]:
    """Tolerantly parse ``audiocpp_cli --task vad --segments-out`` JSON output."""
    data: Any
    if isinstance(raw_or_path, (dict, list)):
        data = raw_or_path
    elif isinstance(raw_or_path, Path):
        data = json.loads(raw_or_path.read_text(encoding="utf-8"))
    else:
        text = str(raw_or_path).strip()
        if not text:
            return []
        maybe_path = Path(text)
        if not text.startswith(("{", "[")) and maybe_path.is_file():
            data = json.loads(maybe_path.read_text(encoding="utf-8"))
        else:
            data = json.loads(text)

    items = data.get("segments", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []

    regions: list[SpeechRegion] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        start = _float_or_none(item.get("start_sec"))
        end = _float_or_none(item.get("end_sec"))
        if start is None or end is None:
            start = _float_or_none(item.get("start"))
            end = _float_or_none(item.get("end"))
        if start is None or end is None:
            s_ms = _float_or_none(item.get("start_ms"))
            e_ms = _float_or_none(item.get("end_ms"))
            if s_ms is not None and e_ms is not None:
                start, end = s_ms / 1000.0, e_ms / 1000.0
        if start is None or end is None:
            s_smp = _float_or_none(item.get("start_sample"))
            e_smp = _float_or_none(item.get("end_sample"))
            if s_smp is not None and e_smp is not None and sample_rate > 0:
                start, end = s_smp / sample_rate, e_smp / sample_rate
        if start is None or end is None:
            continue
        if end > start:
            regions.append(SpeechRegion(max(0.0, start), max(0.0, end)))
    regions.sort(key=lambda r: (r.start_sec, r.end_sec))
    return regions


def merge_and_pad_regions(
    regions: Sequence[SpeechRegion],
    duration_sec: float,
    *,
    pad_sec: float = DEFAULT_PAD_SEC,
    merge_gap_sec: float = DEFAULT_MERGE_GAP_SEC,
) -> list[SpeechRegion]:
    """Pad speech intervals and merge gaps shorter than ``merge_gap_sec``."""
    if not regions or duration_sec <= 0:
        return []
    padded: list[SpeechRegion] = []
    for r in regions:
        s = max(0.0, r.start_sec - max(0.0, pad_sec))
        e = min(duration_sec, r.end_sec + max(0.0, pad_sec))
        if e > s:
            padded.append(SpeechRegion(s, e))
    if not padded:
        return []
    padded.sort(key=lambda r: (r.start_sec, r.end_sec))

    merged: list[SpeechRegion] = [padded[0]]
    for cur in padded[1:]:
        prev = merged[-1]
        if cur.start_sec - prev.end_sec <= max(0.0, merge_gap_sec):
            merged[-1] = SpeechRegion(prev.start_sec, max(prev.end_sec, cur.end_sec))
        else:
            merged.append(cur)
    return merged


def get_wav_info(wav_path: PathLike) -> tuple[int, int, int]:
    """Return ``(sample_rate, channels, total_frames)`` for a WAV file."""
    with wave.open(str(wav_path), "rb") as wf:
        return wf.getframerate(), wf.getnchannels(), wf.getnframes()


def gate_wav_silence(
    src_wav: PathLike,
    dst_wav: PathLike,
    regions: Sequence[SpeechRegion],
) -> float:
    """Zero PCM16 samples outside ``regions`` while preserving exact frame count.

    Returns the active speech ratio (0.0 .. 1.0).
    """
    src = Path(src_wav)
    dst = Path(dst_wav)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(src), "rb") as wf:
        params = wf.getparams()
        if params.sampwidth != 2:
            raise ValueError(f"Expected 16-bit PCM WAV, got {params.sampwidth * 8}-bit")
        raw = wf.readframes(params.nframes)

    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()

    n_frames = params.nframes
    ch = params.nchannels
    sr = params.framerate
    if n_frames == 0 or ch == 0 or sr <= 0:
        with wave.open(str(dst), "wb") as out:
            out.setparams(params)
            out.writeframes(b"")
        return 0.0

    # Build boolean mask of sample frames to keep.
    keep_intervals: list[tuple[int, int]] = []
    for r in regions:
        s_idx = max(0, min(n_frames, int(r.start_sec * sr)))
        e_idx = max(0, min(n_frames, int(round(r.end_sec * sr))))
        if e_idx > s_idx:
            keep_intervals.append((s_idx, e_idx))
    keep_intervals.sort()

    # Merge overlapping intervals so zeroing walks monotonically in O(N).
    merged_idx: list[tuple[int, int]] = []
    for s_idx, e_idx in keep_intervals:
        if merged_idx and s_idx <= merged_idx[-1][1]:
            merged_idx[-1] = (merged_idx[-1][0], max(merged_idx[-1][1], e_idx))
        else:
            merged_idx.append((s_idx, e_idx))

    active_frames = 0
    cursor = 0
    for s_idx, e_idx in merged_idx:
        if s_idx > cursor:
            zero_start = cursor * ch
            zero_end = s_idx * ch
            zero_len = zero_end - zero_start
            zero_arr = array.array("h")
            zero_arr.frombytes(bytes(zero_len * 2))
            samples[zero_start:zero_end] = zero_arr
        active_frames += e_idx - s_idx
        cursor = e_idx
    if cursor < n_frames:
        zero_start = cursor * ch
        zero_end = n_frames * ch
        zero_len = zero_end - zero_start
        zero_arr = array.array("h")
        zero_arr.frombytes(bytes(zero_len * 2))
        samples[zero_start:zero_end] = zero_arr

    if sys.byteorder != "little":
        samples.byteswap()
    with wave.open(str(dst), "wb") as out:
        out.setparams(params)
        out.writeframes(samples.tobytes())
    return active_frames / float(n_frames)


def _find_best_cut(
    regions: Sequence[SpeechRegion],
    start_sec: float,
    target_sec: float,
    max_sec: float,
) -> float:
    """Pick the midpoint of the longest internal silence gap in [start, start+max]."""
    win_start = start_sec
    win_end = start_sec + max_sec
    gaps: list[tuple[float, float]] = []
    # Collect gaps between consecutive speech regions within window.
    prev_end = win_start
    for r in regions:
        if r.end_sec <= win_start:
            continue
        if r.start_sec >= win_end:
            break
        if r.start_sec > prev_end:
            g_start = max(win_start, prev_end)
            g_end = min(win_end, r.start_sec)
            if g_end > g_start:
                gaps.append((g_end - g_start, (g_start + g_end) / 2.0))
        prev_end = max(prev_end, r.end_sec)

    if not gaps:
        return min(win_end, start_sec + target_sec)

    # Prefer longest gap reasonably past half the target window.
    preferred = [g for g in gaps if g[1] >= start_sec + target_sec * 0.5]
    chosen = max(preferred or gaps, key=lambda g: g[0])
    return chosen[1]


def _write_wav_slice(
    src: Path,
    dst: Path,
    start_frame: int,
    end_frame: int,
) -> None:
    with wave.open(str(src), "rb") as wf:
        params = wf.getparams()
        wf.setpos(max(0, min(params.nframes, start_frame)))
        data = wf.readframes(max(0, end_frame - start_frame))
    with wave.open(str(dst), "wb") as out:
        out.setparams(params)
        out.writeframes(data)


def slice_wav_at_vad_gaps(
    src_wav: PathLike,
    out_dir: PathLike,
    regions: Sequence[SpeechRegion],
    *,
    target_sec: float = DEFAULT_SLICE_TARGET_SEC,
    max_sec: float = DEFAULT_SLICE_MAX_SEC,
    prefix: str = "slice",
) -> list[tuple[Path, float]]:
    """Split WAV into chunks targeting ``target_sec`` (hard cap ``max_sec``)."""
    src = Path(src_wav)
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    sr, _ch, n_frames = get_wav_info(src)
    duration_sec = n_frames / float(sr) if sr > 0 else 0.0
    if duration_sec <= max_sec or n_frames == 0:
        return [(src, 0.0)]

    cuts: list[float] = [0.0]
    cur = 0.0
    while duration_sec - cur > max_sec:
        nxt = _find_best_cut(regions, cur, target_sec, max_sec)
        if nxt <= cur + 0.5:
            nxt = min(duration_sec, cur + target_sec)
        cuts.append(nxt)
        cur = nxt
    cuts.append(duration_sec)

    slices: list[tuple[Path, float]] = []
    for idx in range(len(cuts) - 1):
        s_sec, e_sec = cuts[idx], cuts[idx + 1]
        s_frame = int(round(s_sec * sr))
        e_frame = int(round(e_sec * sr))
        if e_frame <= s_frame:
            continue
        out_path = target_dir / f"{prefix}-{idx:04d}.wav"
        _write_wav_slice(src, out_path, s_frame, e_frame)
        slices.append((out_path, s_sec))
    return slices


def chunk_wav_for_30b_hour_limit(
    src_wav: PathLike,
    out_dir: PathLike,
    regions: Sequence[SpeechRegion],
    *,
    limit_sec: float = DEFAULT_30B_LIMIT_SEC,
    target_sec: float = DEFAULT_30B_TARGET_SEC,
) -> list[tuple[Path, float]]:
    """Split >1h audio at a VAD gap near 50 min for 30B offline requests."""
    src = Path(src_wav)
    sr, _ch, n_frames = get_wav_info(src)
    duration_sec = n_frames / float(sr) if sr > 0 else 0.0
    if duration_sec <= limit_sec:
        return [(src, 0.0)]
    return slice_wav_at_vad_gaps(
        src,
        out_dir,
        regions,
        target_sec=target_sec,
        max_sec=limit_sec - 60.0,
        prefix="part",
    )
