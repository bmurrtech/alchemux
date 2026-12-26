"""Runtime source of truth for fracture codes, classes, and CTA policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


CLASS_USAGE = "usage"
CLASS_ENVIRONMENT = "environment"
CLASS_INPUT = "input"
CLASS_EXTERNAL = "external"
CLASS_KNOWN_ISSUE = "known_issue"
CLASS_INTERNAL = "internal"

CLASS_EXIT = {
    CLASS_USAGE: 2,
    CLASS_ENVIRONMENT: 3,
    CLASS_INPUT: 4,
    CLASS_EXTERNAL: 5,
    CLASS_KNOWN_ISSUE: 6,
    CLASS_INTERNAL: 70,
}

PARTIAL_BATCH_EXIT = 7
CANCEL_EXIT = 130

DEBUG_CTA = "Run alchemux debug to collect a local report."
REPEAT_HINT = (
    "This happened before. If you've applied the fix, run alchemux doctor, "
    "then alchemux debug."
)


@dataclass(frozen=True)
class FractureSpec:
    code: str
    fracture_class: str
    cause: str
    next_action: str
    known_issue: Optional[str] = None
    track_repeat: bool = True
    multi_cause: bool = False
    escalate_only_if_doctor_passes: bool = False
    fixed_in: Optional[str] = None
    workaround: Optional[str] = None


REGISTRY: dict[str, FractureSpec] = {
    "E-USE-INVALID-URL": FractureSpec(
        code="E-USE-INVALID-URL",
        fracture_class=CLASS_USAGE,
        cause="The URL or local media path is missing or invalid.",
        next_action=(
            "Pass a quoted http(s) URL or an existing media file "
            "(mp4, mkv, mov, webm, mp3, m4a, aac, flac, wav, ogg, opus)."
        ),
        track_repeat=False,
    ),
    "E-USE-NO-TTY": FractureSpec(
        code="E-USE-NO-TTY",
        fracture_class=CLASS_USAGE,
        cause="This command needs an interactive terminal.",
        next_action="Pass the URL on the command line and use flags instead of prompts.",
        known_issue="KI-008",
        track_repeat=False,
    ),
    "E-ENV-FFMPEG-MISSING": FractureSpec(
        code="E-ENV-FFMPEG-MISSING",
        fracture_class=CLASS_ENVIRONMENT,
        cause="ffmpeg or ffprobe was not found on PATH.",
        next_action="Install system FFmpeg and re-run. See docs/install.md.",
        known_issue="KI-004",
        multi_cause=True,
        escalate_only_if_doctor_passes=True,
        workaround="Install ffmpeg and ffprobe, then run alchemux doctor.",
    ),
    "E-ENV-CLIPBOARD": FractureSpec(
        code="E-ENV-CLIPBOARD",
        fracture_class=CLASS_ENVIRONMENT,
        cause="The clipboard is unavailable or empty.",
        next_action='Pass the URL as an argument: alchemux "https://…"',
        known_issue="KI-009",
        track_repeat=False,
    ),
    "E-ENV-OPEN-FOLDER": FractureSpec(
        code="E-ENV-OPEN-FOLDER",
        fracture_class=CLASS_ENVIRONMENT,
        cause="The download folder could not be opened automatically.",
        next_action="Open the printed output path manually.",
        known_issue="KI-010",
        track_repeat=False,
    ),
    "E-ENV-PERMISSION": FractureSpec(
        code="E-ENV-PERMISSION",
        fracture_class=CLASS_ENVIRONMENT,
        cause="A required path is not writable or readable.",
        next_action="Fix permissions on the output or config directory, then retry.",
        track_repeat=False,
    ),
    "E-ENV-CONFIG": FractureSpec(
        code="E-ENV-CONFIG",
        fracture_class=CLASS_ENVIRONMENT,
        cause="Required configuration is missing or invalid.",
        next_action="Run alchemux setup or alchemux doctor.",
        escalate_only_if_doctor_passes=True,
    ),
    "E-ENV-S3": FractureSpec(
        code="E-ENV-S3",
        fracture_class=CLASS_ENVIRONMENT,
        cause="S3 upload is not configured or failed.",
        next_action="Run alchemux doctor and check S3 settings.",
        known_issue="KI-012",
        multi_cause=True,
        escalate_only_if_doctor_passes=True,
    ),
    "E-ENV-GCP": FractureSpec(
        code="E-ENV-GCP",
        fracture_class=CLASS_ENVIRONMENT,
        cause="GCP upload is not configured or failed.",
        next_action="Run alchemux doctor and check GCP settings.",
        known_issue="KI-012",
        multi_cause=True,
        escalate_only_if_doctor_passes=True,
    ),
    "E-IN-NO-EXTRACTOR": FractureSpec(
        code="E-IN-NO-EXTRACTOR",
        fracture_class=CLASS_INPUT,
        cause="No media extractor matched this URL.",
        next_action="Check the URL or try a supported media page.",
        track_repeat=False,
    ),
    "E-IN-NOT-FOUND": FractureSpec(
        code="E-IN-NOT-FOUND",
        fracture_class=CLASS_INPUT,
        cause="The media item was not found.",
        next_action="Confirm the video or track still exists.",
        track_repeat=False,
    ),
    "E-IN-AUTH-GATED": FractureSpec(
        code="E-IN-AUTH-GATED",
        fracture_class=CLASS_INPUT,
        cause="The media is password-protected or otherwise gated.",
        next_action="Use a public URL, or supply access the source allows.",
        track_repeat=False,
    ),
    "E-IN-WSL-PATH": FractureSpec(
        code="E-IN-WSL-PATH",
        fracture_class=CLASS_INPUT,
        cause="A Windows-style path was used under WSL.",
        next_action="Use a /mnt/c/… or Linux path. See docs/known-issues.md KI-011.",
        known_issue="KI-011",
        multi_cause=True,
        track_repeat=True,
    ),
    "E-IN-LOCAL-MEDIA": FractureSpec(
        code="E-IN-LOCAL-MEDIA",
        fracture_class=CLASS_INPUT,
        cause="The local media file could not be ingested.",
        next_action=(
            "Provide a readable file with an audio stream "
            "(accepted: mp4, mkv, mov, webm, mp3, m4a, aac, flac, wav, ogg, opus)."
        ),
        track_repeat=False,
    ),
    "E-EXT-NETWORK": FractureSpec(
        code="E-EXT-NETWORK",
        fracture_class=CLASS_EXTERNAL,
        cause="The network or remote site request failed.",
        next_action="Retry later, or run alchemux update if the site changed.",
        known_issue="KI-005",
    ),
    "E-EXT-RATE-LIMIT": FractureSpec(
        code="E-EXT-RATE-LIMIT",
        fracture_class=CLASS_EXTERNAL,
        cause="The source rate-limited this request.",
        next_action="Wait and retry with a smaller batch. See KI-007.",
        known_issue="KI-007",
        multi_cause=True,
    ),
    "E-KI-HTTP-403": FractureSpec(
        code="E-KI-HTTP-403",
        fracture_class=CLASS_KNOWN_ISSUE,
        cause="The source returned HTTP 403 or forbade the download.",
        next_action="Run alchemux update, then retry audio-only. See KI-003.",
        known_issue="KI-003",
        multi_cause=True,
        workaround="Run alchemux update --force and retry audio-only.",
    ),
    "E-KI-FORMAT-UNAVAILABLE": FractureSpec(
        code="E-KI-FORMAT-UNAVAILABLE",
        fracture_class=CLASS_KNOWN_ISSUE,
        cause="The requested format is not available.",
        next_action="Retry audio-only or run alchemux update. See KI-003.",
        known_issue="KI-003",
        multi_cause=True,
        workaround="Use default audio format selection and update yt-dlp.",
    ),
    "E-KI-FFMPEG-EXIT": FractureSpec(
        code="E-KI-FFMPEG-EXIT",
        fracture_class=CLASS_KNOWN_ISSUE,
        cause="FFmpeg conversion failed.",
        next_action="Confirm ffmpeg works, then retry. See KI-004.",
        known_issue="KI-004",
        multi_cause=True,
        workaround="Keep system FFmpeg current and retry.",
    ),
    "E-INT-UNEXPECTED": FractureSpec(
        code="E-INT-UNEXPECTED",
        fracture_class=CLASS_INTERNAL,
        cause="An unexpected internal error occurred.",
        next_action=DEBUG_CTA,
        track_repeat=False,
    ),
}


# Every KI row is either coded or has an explicit no_code_reason.
KI_COVERAGE: dict[str, dict[str, str]] = {
    "KI-001": {
        "no_code_reason": "Pre-release product status is not a runtime fracture."
    },
    "KI-002": {"code": "E-KI-HTTP-403"},
    "KI-003": {"code": "E-KI-HTTP-403"},
    "KI-004": {"code": "E-ENV-FFMPEG-MISSING"},
    "KI-005": {"code": "E-EXT-NETWORK"},
    "KI-006": {"no_code_reason": "Audio-only default is by design, not a failure."},
    "KI-007": {"code": "E-EXT-RATE-LIMIT"},
    "KI-008": {"code": "E-USE-NO-TTY"},
    "KI-009": {"code": "E-ENV-CLIPBOARD"},
    "KI-010": {"code": "E-ENV-OPEN-FOLDER"},
    "KI-011": {"code": "E-IN-WSL-PATH"},
    "KI-012": {"code": "E-ENV-S3"},
    "KI-013": {
        "no_code_reason": "Site terms and access policy are not an Alchemux bug."
    },
}


DISCRIMINATORS = frozenset(
    {
        "http_403",
        "format_unavailable",
        "missing",
        "nonzero_exit",
        "rate_limited",
        "item_failed",
        "s3",
        "gcp",
        "path",
        "permission",
    }
)


def get_spec(code: str) -> FractureSpec:
    return REGISTRY.get(code, REGISTRY["E-INT-UNEXPECTED"])


@dataclass(frozen=True)
class ClassifiedFailure:
    code: str
    discriminator: Optional[str]
    matched_by: str


def classify_failure(message: str) -> tuple[str, Optional[str]]:
    """Map a failure message to a registry code and optional discriminator."""
    classified = classify_text(message)
    return classified.code, classified.discriminator


def classify_text(message: str) -> ClassifiedFailure:
    """Last-resort text classifier. Prefer classify_exception at boundaries."""
    text = (message or "").lower()
    if "invalid url" in text or "not a valid" in text:
        return ClassifiedFailure("E-USE-INVALID-URL", None, "text")
    if "ffmpeg" in text and (
        "not found" in text or "no such" in text or "is not" in text
    ):
        return ClassifiedFailure("E-ENV-FFMPEG-MISSING", "missing", "text")
    if "ffprobe" in text and (
        "not found" in text or "no such" in text or "is not" in text
    ):
        return ClassifiedFailure("E-ENV-FFMPEG-MISSING", "missing", "text")
    if "requested format is not available" in text:
        return ClassifiedFailure(
            "E-KI-FORMAT-UNAVAILABLE", "format_unavailable", "text"
        )
    if "http error 403" in text or "403: forbidden" in text or "forbidden" in text:
        return ClassifiedFailure("E-KI-HTTP-403", "http_403", "text")
    if "http error 429" in text or "http error 402" in text or "rate limit" in text:
        return ClassifiedFailure("E-EXT-RATE-LIMIT", "rate_limited", "text")
    if "unsupported url" in text or "no extractor" in text:
        return ClassifiedFailure("E-IN-NO-EXTRACTOR", None, "text")
    if (
        "http error 404" in text
        or "video unavailable" in text
        or "video is unavailable" in text
        or "this video is unavailable" in text
        or "not found" in text
    ):
        return ClassifiedFailure("E-IN-NOT-FOUND", None, "text")
    if "password" in text or "private video" in text or "login required" in text:
        return ClassifiedFailure("E-IN-AUTH-GATED", None, "text")
    if ("ffmpeg" in text or "ffprobe" in text) and (
        "error" in text or "failed" in text or "exit" in text
    ):
        return ClassifiedFailure("E-KI-FFMPEG-EXIT", "nonzero_exit", "text")
    if "network" in text or "timed out" in text or "temporary failure" in text:
        return ClassifiedFailure("E-EXT-NETWORK", None, "text")
    return ClassifiedFailure("E-INT-UNEXPECTED", None, "default")


def _iter_exceptions(exc: BaseException):
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        nested = getattr(current, "exc_info", None)
        if isinstance(nested, tuple) and len(nested) >= 2:
            inner = nested[1]
            if isinstance(inner, BaseException):
                stack.append(inner)
        if current.__cause__ is not None:
            stack.append(current.__cause__)
        if current.__context__ is not None:
            stack.append(current.__context__)


def _http_status(exc: BaseException) -> Optional[int]:
    for current in _iter_exceptions(exc):
        for attr in ("code", "status", "status_code"):
            value = getattr(current, attr, None)
            if isinstance(value, int):
                return value
    return None


def classify_exception(exc: BaseException) -> ClassifiedFailure:
    """Classify a boundary exception. Text matching is last resort."""
    status = _http_status(exc)
    if status == 403:
        return ClassifiedFailure("E-KI-HTTP-403", "http_403", "http")
    if status == 404:
        return ClassifiedFailure("E-IN-NOT-FOUND", None, "http")
    if status in {402, 429}:
        return ClassifiedFailure("E-EXT-RATE-LIMIT", "rate_limited", "http")

    import subprocess

    for current in _iter_exceptions(exc):
        type_name = type(current).__name__
        if type_name == "UnsupportedError":
            return ClassifiedFailure("E-IN-NO-EXTRACTOR", None, "extractor")
        if type_name == "UnavailableVideoError":
            return ClassifiedFailure("E-IN-NOT-FOUND", None, "extractor")
        if type_name == "GeoRestrictedError":
            return ClassifiedFailure("E-IN-AUTH-GATED", None, "extractor")
        if isinstance(current, FileNotFoundError):
            text = str(current).lower()
            filename = str(getattr(current, "filename", "") or "").lower()
            if "ffmpeg" in text or "ffprobe" in text or "ffmpeg" in filename:
                return ClassifiedFailure("E-ENV-FFMPEG-MISSING", "missing", "type")
        if isinstance(current, PermissionError):
            return ClassifiedFailure("E-ENV-PERMISSION", "permission", "type")
        if isinstance(current, subprocess.CalledProcessError):
            cmd = " ".join(str(part) for part in (current.cmd or []))
            if "ffmpeg" in cmd or "ffprobe" in cmd:
                return ClassifiedFailure("E-KI-FFMPEG-EXIT", "nonzero_exit", "type")

    text_hit = classify_text(str(exc))
    if text_hit.matched_by == "text":
        return text_hit
    return ClassifiedFailure("E-INT-UNEXPECTED", None, "default")
