"""Canonical speaker timeline parsing, ghost-speaker filtering, and companion rendering."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence, Union

PathLike = Union[str, Path]

SPEAKER_TIMELINE_SUFFIX = ".speaker-timeline.json"
LEGACY_SEGLST_SUFFIX = ".seglst.json"
DEFAULT_MIN_SPEAKING_SEC = 2.0
DIARIZER_SPEAKER_CAP = 8
SPEAKER_CAP_NOTE = (
    "Note: Speaker diarization reached the 8-speaker limit; "
    "additional voices may be merged into existing speaker labels."
)


@dataclass(frozen=True)
class SpeakerTurn:
    """One timed speaker turn on the original media clock."""

    speaker: str
    start_time: float
    end_time: float
    words: str
    session_id: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.end_time - self.start_time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "speaker": self.speaker,
            "start_time": round(self.start_time, 3),
            "end_time": round(self.end_time, 3),
            "words": self.words,
        }


# Legacy alias kept for internal compatibility.
SegLstEntry = SpeakerTurn


def _float_val(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_speaker_timeline_json(
    raw_or_path: Union[str, Path, dict[str, Any], list[Any]],
    *,
    offset_sec: float = 0.0,
) -> list[SpeakerTurn]:
    """Tolerantly parse speaker-timeline JSON, legacy ``seglst.json``, or ``--turns-out`` artifacts."""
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

    items: Any = data
    if isinstance(data, dict):
        for key in ("speaker_timeline", "speaker_turns", "seglst", "segments", "turns"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        else:
            items = []

    if not isinstance(items, list):
        return []

    entries: list[SpeakerTurn] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        words = str(item.get("words") or item.get("text") or "").strip()
        if not words:
            continue
        speaker = str(item.get("speaker") or "speaker_0").strip() or "speaker_0"
        if isinstance(item.get("timestamp"), list) and len(item["timestamp"]) == 2:
            start = _float_val(item["timestamp"][0])
            end = _float_val(item["timestamp"][1], start)
        else:
            start = _float_val(item.get("start_time", item.get("start", 0.0)))
            end = _float_val(item.get("end_time", item.get("end", start)), start)
        entries.append(
            SpeakerTurn(
                speaker=speaker,
                start_time=max(0.0, start + offset_sec),
                end_time=max(0.0, max(start, end) + offset_sec),
                words=words,
                session_id=str(item.get("session_id") or ""),
            )
        )
    entries.sort(key=lambda e: (e.start_time, e.end_time))
    return entries


def speaker_timeline_path_for(media_path: PathLike) -> Path:
    """Return canonical ``<stem>.speaker-timeline.json`` sibling path for ``media_path``."""
    media = Path(media_path)
    return media.with_name(f"{media.stem}{SPEAKER_TIMELINE_SUFFIX}")


def find_speaker_timeline_path(media_path: PathLike) -> Optional[Path]:
    """Locate ``<stem>.speaker-timeline.json``, falling back to legacy ``<stem>.seglst.json``."""
    media = Path(media_path)
    preferred = speaker_timeline_path_for(media)
    if preferred.is_file():
        return preferred
    legacy = media.with_name(f"{media.stem}{LEGACY_SEGLST_SUFFIX}")
    if legacy.is_file():
        return legacy
    return None


def load_speaker_timeline(
    path_or_media: PathLike, *, offset_sec: float = 0.0
) -> list[SpeakerTurn]:
    """Load turns from a JSON file path or sibling sidecar (new suffix, then legacy)."""
    candidate = Path(path_or_media)
    if candidate.is_file() and candidate.suffix.lower() == ".json":
        return parse_speaker_timeline_json(candidate, offset_sec=offset_sec)
    found = find_speaker_timeline_path(candidate)
    if found is None:
        return []
    return parse_speaker_timeline_json(found, offset_sec=offset_sec)


def filter_ghost_speakers(
    entries: Sequence[SpeakerTurn],
    *,
    min_speaking_sec: float = DEFAULT_MIN_SPEAKING_SEC,
) -> list[SpeakerTurn]:
    """Drop speakers with total duration below ``min_speaking_sec``.

    If every speaker falls below the threshold, keep the speaker with the
    highest total speaking time so real short clips are never emptied.
    """
    if not entries:
        return []
    totals: dict[str, float] = {}
    for entry in entries:
        totals[entry.speaker] = totals.get(entry.speaker, 0.0) + entry.duration
    if len(totals) <= 1:
        return list(entries)

    kept = {spk for spk, dur in totals.items() if dur >= min_speaking_sec}
    if not kept:
        top_spk = max(totals.items(), key=lambda kv: kv[1])[0]
        kept = {top_spk}
    return [e for e in entries if e.speaker in kept]


def format_hhmmss(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def speaker_display_map(entries: Iterable[SpeakerTurn]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for entry in entries:
        if entry.speaker not in mapping:
            mapping[entry.speaker] = f"Speaker {len(mapping) + 1}"
    return mapping


def _speaker_display_map(entries: Iterable[SpeakerTurn]) -> dict[str, str]:
    return speaker_display_map(entries)


def merge_consecutive_speaker_entries(
    entries: Sequence[SpeakerTurn],
) -> list[SpeakerTurn]:
    if not entries:
        return []
    merged: list[SpeakerTurn] = [entries[0]]
    for cur in entries[1:]:
        prev = merged[-1]
        if cur.speaker == prev.speaker and cur.session_id == prev.session_id:
            merged[-1] = SpeakerTurn(
                speaker=prev.speaker,
                start_time=prev.start_time,
                end_time=max(prev.end_time, cur.end_time),
                words=f"{prev.words} {cur.words}".strip(),
                session_id=prev.session_id,
            )
        else:
            merged.append(cur)
    return merged


def _merge_consecutive_speaker_entries(
    entries: Sequence[SpeakerTurn],
) -> list[SpeakerTurn]:
    return merge_consecutive_speaker_entries(entries)


def render_speaker_timeline_transcript(
    entries: Sequence[SpeakerTurn],
    *,
    diarized: bool = True,
    part_offsets: Optional[Sequence[float]] = None,
    min_speaking_sec: float = DEFAULT_MIN_SPEAKING_SEC,
) -> tuple[str, int, bool]:
    """Render canonical speaker-timeline entries to companion Transcript text.

    Returns ``(rendered_text, speaker_count, hit_speaker_cap)``.
    - One speaker (after ghost-speaker filtering) or ``diarized=False`` collapses
      to plain prose without timestamps or speaker labels.
    - Two or more speakers render ``[hh:mm:ss] Speaker N: text``.
    - Multi-part 30B runs insert ``Part k — speaker IDs reset`` headers.
    """
    if not entries:
        return "", 0, False

    raw_speakers = {e.speaker for e in entries}
    hit_cap = diarized and len(raw_speakers) >= DIARIZER_SPEAKER_CAP

    filtered = (
        filter_ghost_speakers(entries, min_speaking_sec=min_speaking_sec)
        if diarized
        else list(entries)
    )
    active_speakers = {e.speaker for e in filtered}
    speaker_count = len(active_speakers) if diarized else 1

    multi_part = bool(part_offsets and len(part_offsets) > 1)
    if (not diarized or speaker_count <= 1) and not multi_part:
        prose = " ".join(e.words for e in filtered).strip()
        prose = re.sub(r"\s+", " ", prose)
        return prose, speaker_count, False

    if multi_part and part_offsets:
        lines: list[str] = []
        boundaries = list(part_offsets)
        for part_idx, p_start in enumerate(boundaries):
            p_end = (
                boundaries[part_idx + 1]
                if part_idx + 1 < len(boundaries)
                else float("inf")
            )
            part_entries = [e for e in filtered if p_start <= e.start_time < p_end]
            if not part_entries:
                continue
            lines.append(f"## Part {part_idx + 1} — speaker IDs reset")
            part_map = speaker_display_map(part_entries)
            if diarized and len(part_map) >= 2:
                for entry in merge_consecutive_speaker_entries(part_entries):
                    stamp = format_hhmmss(entry.start_time)
                    lines.append(
                        f"[{stamp}] {part_map[entry.speaker]}: {entry.words}"
                    )
            else:
                lines.append(
                    re.sub(
                        r"\s+",
                        " ",
                        " ".join(e.words for e in part_entries).strip(),
                    )
                )
        if hit_cap:
            lines.append("")
            lines.append(SPEAKER_CAP_NOTE)
        return "\n".join(lines).strip(), speaker_count, hit_cap

    spk_map = speaker_display_map(filtered)
    lines = []
    for entry in merge_consecutive_speaker_entries(filtered):
        stamp = format_hhmmss(entry.start_time)
        lines.append(f"[{stamp}] {spk_map[entry.speaker]}: {entry.words}")
    if hit_cap:
        lines.append("")
        lines.append(SPEAKER_CAP_NOTE)
    return "\n".join(lines).strip(), speaker_count, hit_cap


def write_speaker_timeline_json(entries: Sequence[SpeakerTurn], dest: PathLike) -> Path:
    """Persist canonical speaker-timeline JSON array to ``dest``."""
    out = Path(dest)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = [e.to_dict() for e in entries]
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out
