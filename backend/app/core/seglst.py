"""Compatibility shim for legacy ``app.core.seglst`` imports.

Canonical module is ``app.core.speaker_timeline``.
"""

from app.core.speaker_timeline import (
    DEFAULT_MIN_SPEAKING_SEC,
    DIARIZER_SPEAKER_CAP,
    SPEAKER_CAP_NOTE,
    SegLstEntry,
    SpeakerTurn,
    _merge_consecutive_speaker_entries,
    _speaker_display_map,
    filter_ghost_speakers,
    format_hhmmss,
    parse_speaker_timeline_json as parse_seglst_json,
    render_speaker_timeline_transcript as render_seglst_transcript,
    write_speaker_timeline_json as write_seglst_json,
)

__all__ = [
    "DEFAULT_MIN_SPEAKING_SEC",
    "DIARIZER_SPEAKER_CAP",
    "SPEAKER_CAP_NOTE",
    "SegLstEntry",
    "SpeakerTurn",
    "_merge_consecutive_speaker_entries",
    "_speaker_display_map",
    "filter_ghost_speakers",
    "format_hhmmss",
    "parse_seglst_json",
    "render_seglst_transcript",
    "write_seglst_json",
]
