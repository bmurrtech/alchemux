"""Companion info file writer (ADR 0008 / PRD 012 FR-9).

Human-readable ``<stem>.info.md`` / ``.info.txt`` beside sealed media.
Built from in-memory extract info + distill URL — no extra network.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Union

from app.core.logger import normalize_log_level, setup_logger
from app.utils.metadata import sanitize_description_text
from typing import Sequence

logger = setup_logger(__name__)

PathLike = Union[str, Path]

CLOUD_OBJECT_URL_LABEL = "Cloud Object URL"


def _log_info_file_issue(message: str) -> None:
    """Surface companion-file issues only at verbose/debug (like Layer-2)."""
    level = normalize_log_level(os.getenv("LOG_LEVEL", "warning"))
    if level in ("verbose", "debug"):
        logger.warning(message)
    else:
        logger.debug(message)


def _alchemux_version() -> str:
    try:
        from importlib.metadata import version

        return version("alchemux")
    except Exception:
        return "0.0.0+dev"


def resolve_info_file_format(raw: Optional[str]) -> str:
    """Return ``md`` or ``txt``; invalid/empty values fall back to ``md``."""
    if not raw:
        return "md"
    value = str(raw).strip().lower()
    if value in ("md", "txt"):
        return value
    _log_info_file_issue(
        f"Invalid download.info_file_format={raw!r}; falling back to md"
    )
    return "md"


def _artist_from_info(info: Optional[Mapping[str, Any]]) -> str:
    if not info:
        return ""
    for key in ("channel", "uploader", "artist", "creator"):
        value = info.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _title_from_info(info: Optional[Mapping[str, Any]]) -> str:
    if not info:
        return ""
    value = info.get("title")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def _date_from_info(info: Optional[Mapping[str, Any]]) -> str:
    if not info:
        return ""
    raw = info.get("upload_date")
    if not isinstance(raw, str) or not raw.strip():
        return ""
    digits = raw.strip()
    if len(digits) == 8 and digits.isdigit():
        return f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}"
    return digits


def format_duration(seconds: Any) -> str:
    """Format duration seconds as HH:MM:SS, or MM:SS when under one hour."""
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    if total < 0:
        return ""
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_chapter_lines(chapters: Any) -> list[str]:
    """One ``HH:MM:SS — title`` line per chapter with title + parseable start_time."""
    if not isinstance(chapters, list):
        return []
    lines: list[str] = []
    for chapter in chapters:
        if not isinstance(chapter, Mapping):
            continue
        title = chapter.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        if "start_time" not in chapter:
            continue
        stamp = format_duration(chapter.get("start_time"))
        if not stamp:
            continue
        # Prefer HH:MM:SS for chapter lists (zero-pad hours) for stable grepping.
        if stamp.count(":") == 1:
            stamp = f"00:{stamp}"
        lines.append(f"{stamp} — {title.strip()}")
    return lines


def _downloaded_stamp(when: Optional[datetime] = None) -> str:
    dt = when or datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc).astimezone()
    return dt.isoformat(timespec="seconds")


def parse_cloud_object_url(text: str) -> str:
    """Extract Cloud Object URL from companion ``.info.md`` / ``.info.txt`` body.

    Only scans structured header fields (before Description / Chapters / footer).
    Returns empty string when the field is absent or blank. Does not invent URLs.
    """
    if not text:
        return ""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        lower = line.lower()
        # Do not scan free-text Description / Chapters / footer (forged provenance).
        if (
            lower in ("---", "description:", "chapters:")
            or lower.startswith("## description")
            or lower.startswith("# description")
            or lower.startswith("## chapters")
            or lower.startswith("# chapters")
        ):
            break
        # Markdown heading form: ## Cloud Object URL
        if lower in (
            f"## {CLOUD_OBJECT_URL_LABEL.lower()}",
            f"# {CLOUD_OBJECT_URL_LABEL.lower()}",
        ):
            i += 1
            while i < len(lines) and not lines[i].strip():
                i += 1
            if i < len(lines):
                value = lines[i].strip()
                if value and not value.startswith("#"):
                    return value
            return ""
        # Plain-text label form: Cloud Object URL: <url>
        prefix = f"{CLOUD_OBJECT_URL_LABEL}:"
        if lower.startswith(prefix.lower()):
            return line[len(prefix) :].strip()
        i += 1
    return ""


def companion_path_for(media_path: PathLike, fmt: str = "md") -> Path:
    """Return the companion info path beside ``media_path`` for ``fmt``."""
    media = Path(media_path)
    return media.with_name(f"{media.stem}.info.{resolve_info_file_format(fmt)}")


def read_companion_sections(path: PathLike) -> dict[str, str]:
    """Read structured Summary, Transcript, Translated from, and Cloud URL from a companion file.

    Supports both Markdown (``.info.md``) and plain-text (``.info.txt``) layouts.
    Missing or unreadable files return empty strings.
    """
    empty = {
        "summary": "",
        "transcript": "",
        "translated_from": "",
        "cloud_object_url": "",
        "video_seal_info": "",
    }
    p = Path(path)
    if not p.is_file():
        return empty
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return empty

    cloud_url = parse_cloud_object_url(text)
    translated_from = ""
    video_seal_info = ""
    summary = ""
    transcript = ""

    is_txt = p.suffix.lower() == ".txt"
    lines = text.splitlines()
    in_header = True
    if is_txt:
        idx = 0
        while idx < len(lines):
            stripped = lines[idx].strip()
            low = stripped.lower()
            if low.startswith("description:") or low in ("chapters:", "sidecars:"):
                in_header = False
            elif in_header and low.startswith("translated from:"):
                translated_from = stripped.split(":", 1)[1].strip()
            elif in_header and low.startswith("video output:"):
                video_seal_info = stripped.split(":", 1)[1].strip()
            elif low == "summary:":
                in_header = False
                summary_lines: list[str] = []
                idx += 1
                while idx < len(lines) and lines[idx].strip().lower() != "transcript:":
                    summary_lines.append(lines[idx])
                    idx += 1
                summary = "\n".join(summary_lines).strip()
                continue
            elif low == "transcript:":
                transcript = "\n".join(lines[idx + 1 :]).strip()
                break
            idx += 1
    else:
        idx = 0
        while idx < len(lines):
            stripped = lines[idx].strip()
            low = stripped.lower()
            if low in ("## description", "## chapters", "## sidecars") or (
                low.startswith("# ") and low not in ("# summary", "# transcript")
            ):
                in_header = False
            elif in_header and low == "## translated from":
                idx += 1
                while idx < len(lines) and not lines[idx].strip():
                    idx += 1
                if idx < len(lines) and not lines[idx].strip().startswith("#"):
                    translated_from = lines[idx].strip()
            elif in_header and low == "## video output":
                idx += 1
                while idx < len(lines) and not lines[idx].strip():
                    idx += 1
                if idx < len(lines) and not lines[idx].strip().startswith("#"):
                    video_seal_info = lines[idx].strip()
            elif low == "# summary":
                in_header = False
                summary_lines = []
                idx += 1
                while idx < len(lines) and lines[idx].strip().lower() != "# transcript":
                    summary_lines.append(lines[idx])
                    idx += 1
                summary = "\n".join(summary_lines).strip()
                continue
            elif low == "# transcript":
                transcript = "\n".join(lines[idx + 1 :]).strip()
                break
            idx += 1

    return {
        "summary": summary,
        "transcript": transcript,
        "translated_from": translated_from,
        "cloud_object_url": cloud_url,
        "video_seal_info": video_seal_info,
    }


def _render_markdown(
    fields: Mapping[str, str],
    chapter_lines: list[str],
    *,
    source_label: str = "Source URL",
    sidecar_list: Optional[Sequence[str]] = None,
) -> str:
    parts: list[str] = []
    order = (
        ("Title", "title"),
        ("Creator / Channel", "creator"),
        ("Published", "published"),
        (source_label, "source"),
        (CLOUD_OBJECT_URL_LABEL, "cloud"),
        ("Duration", "duration"),
        ("Source SHA-256", "source_sha256"),
        ("Audio Start Offset", "audio_start_offset"),
        ("Audio Track", "audio_track"),
        ("Video Output", "video_seal_info"),
        ("Translated from", "translated_from"),
        ("Downloaded", "downloaded"),
    )
    for heading, key in order:
        value = fields.get(key, "")
        if not value:
            continue
        parts.append(f"## {heading}\n\n{value}\n")

    if sidecar_list:
        sidecar_body = "\n".join(f"- {item}" for item in sidecar_list)
        parts.append(f"## Sidecars\n\n{sidecar_body}\n")

    description = fields.get("description", "")
    if description:
        parts.append(f"## Description\n\n{description}\n")

    if chapter_lines:
        body = "\n".join(f"- {line}" for line in chapter_lines)
        parts.append(f"## Chapters\n\n{body}\n")

    footer = fields.get("footer", "")
    if footer:
        parts.append(f"---\n\n{footer}\n")

    summary = fields.get("summary", "")
    transcript = fields.get("transcript", "")
    if summary or transcript:
        parts.append("---\n")
    if summary:
        parts.append(f"# Summary\n\n{summary.rstrip()}\n")
    if transcript:
        parts.append(f"# Transcript\n\n{transcript.rstrip()}\n")
    return "\n".join(parts).rstrip() + "\n"


def _render_txt(
    fields: Mapping[str, str],
    chapter_lines: list[str],
    *,
    source_label: str = "Source URL",
    sidecar_list: Optional[Sequence[str]] = None,
) -> str:
    lines: list[str] = []
    labels = (
        ("Title", "title"),
        ("Creator / Channel", "creator"),
        ("Published", "published"),
        (source_label, "source"),
        (CLOUD_OBJECT_URL_LABEL, "cloud"),
        ("Duration", "duration"),
        ("Source SHA-256", "source_sha256"),
        ("Audio Start Offset", "audio_start_offset"),
        ("Audio Track", "audio_track"),
        ("Video Output", "video_seal_info"),
        ("Translated from", "translated_from"),
        ("Downloaded", "downloaded"),
    )
    for label, key in labels:
        value = fields.get(key, "")
        if value:
            lines.append(f"{label}: {value}")

    if sidecar_list:
        lines.append("")
        lines.append("Sidecars:")
        for item in sidecar_list:
            lines.append(f"- {item}")

    description = fields.get("description", "")
    if description:
        lines.append("")
        lines.append("Description:")
        lines.append(description)

    if chapter_lines:
        lines.append("")
        lines.append("Chapters:")
        lines.extend(chapter_lines)

    footer = fields.get("footer", "")
    if footer:
        lines.append("")
        lines.append(footer)

    summary = fields.get("summary", "")
    transcript = fields.get("transcript", "")
    if summary:
        lines.append("")
        lines.append("Summary:")
        lines.append(summary.rstrip())
    if transcript:
        lines.append("")
        lines.append("Transcript:")
        lines.append(transcript.rstrip())
    return "\n".join(lines).rstrip() + "\n"


def write_companion_info_file(
    media_path: PathLike,
    source_url: str,
    info: Optional[Mapping[str, Any]] = None,
    *,
    fmt: str = "md",
    downloaded_at: Optional[datetime] = None,
    cloud_object_url: Optional[str] = None,
    summary: Optional[str] = None,
    transcript: Optional[str] = None,
    translated_from: Optional[str] = None,
    source_label: str = "Source URL",
    source_sha256: Optional[str] = None,
    audio_start_offset: Optional[str] = None,
    audio_track: Optional[str] = None,
    video_seal_info: Optional[str] = None,
    sidecar_paths: Optional[Sequence[PathLike]] = None,
) -> Optional[Path]:
    """
    Write ``<stem>.info.md`` or ``.info.txt`` beside the sealed media file.

    Soft-fail: returns None on failure; never raises to callers.
    ``cloud_object_url`` is omitted when blank (never invent URLs).
    """
    try:
        media = Path(media_path)
        if not media.exists():
            _log_info_file_issue(f"Companion info skipped; media missing: {media}")
            return None

        resolved = resolve_info_file_format(fmt)
        out_path = media.with_name(f"{media.stem}.info.{resolved}")

        title = _title_from_info(info)
        creator = _artist_from_info(info)
        published = _date_from_info(info)
        duration = ""
        if info and info.get("duration") is not None:
            duration = format_duration(info.get("duration"))
        description = ""
        if info:
            raw_desc = info.get("description")
            if isinstance(raw_desc, str) and raw_desc.strip():
                description = sanitize_description_text(raw_desc)
        chapter_lines = format_chapter_lines((info or {}).get("chapters"))
        cloud = (cloud_object_url or "").strip()
        sidecar_list: list[str] = []
        seen_sidecars: set[str] = set()
        for sc in sidecar_paths or ():
            if sc is None:
                continue
            sc_str = str(sc).strip()
            if sc_str and sc_str not in seen_sidecars:
                seen_sidecars.add(sc_str)
                sidecar_list.append(sc_str)

        fields = {
            "title": title,
            "creator": creator,
            "published": published,
            "source": (source_url or "").strip(),
            "cloud": cloud,
            "duration": duration,
            "source_sha256": (source_sha256 or "").strip(),
            "audio_start_offset": (audio_start_offset or "").strip(),
            "audio_track": (audio_track or "").strip(),
            "video_seal_info": (video_seal_info or "").strip(),
            "downloaded": _downloaded_stamp(downloaded_at),
            "description": description,
            "footer": f"Downloaded with Alchemux v{_alchemux_version()}",
            "summary": (summary or "").strip(),
            "transcript": (transcript or "").strip(),
            "translated_from": (translated_from or "").strip(),
        }

        if resolved == "txt":
            body = _render_txt(
                fields,
                chapter_lines,
                source_label=source_label,
                sidecar_list=sidecar_list,
            )
        else:
            body = _render_markdown(
                fields,
                chapter_lines,
                source_label=source_label,
                sidecar_list=sidecar_list,
            )

        out_path.write_text(body, encoding="utf-8")
        return out_path
    except Exception as e:
        _log_info_file_issue(f"Companion info write failed for {media_path}: {e}")
        return None


def maybe_write_companion_info_file(
    config: Any,
    media_path: PathLike,
    source_url: str,
    info: Optional[Mapping[str, Any]] = None,
    *,
    cloud_object_url: Optional[str] = None,
    summary: Optional[str] = None,
    transcript: Optional[str] = None,
    translated_from: Optional[str] = None,
    source_label: str = "Source URL",
    source_sha256: Optional[str] = None,
    audio_start_offset: Optional[str] = None,
    audio_track: Optional[str] = None,
    video_seal_info: Optional[str] = None,
    sidecar_paths: Optional[Sequence[PathLike]] = None,
) -> Optional[Path]:
    """
    Honor ``download.info_file`` / ``info_file_format`` then write, or skip.

    Soft-fail: returns None when disabled or on write failure.
    When local STT produced text, write the companion even if info_file is off
    so Summary / Transcript still have a home.
    """
    has_local_ai = bool((summary or "").strip() or (transcript or "").strip())
    if not config.get_bool("download.info_file", default=True) and not has_local_ai:
        return None
    fmt = resolve_info_file_format(config.get("download.info_file_format") or "md")
    return write_companion_info_file(
        media_path,
        source_url,
        info=info,
        fmt=fmt,
        cloud_object_url=cloud_object_url,
        summary=summary,
        transcript=transcript,
        translated_from=translated_from,
        source_label=source_label,
        source_sha256=source_sha256,
        audio_start_offset=audio_start_offset,
        audio_track=audio_track,
        video_seal_info=video_seal_info,
        sidecar_paths=sidecar_paths,
    )
