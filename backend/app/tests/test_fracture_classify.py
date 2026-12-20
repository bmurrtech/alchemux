"""Typed failure classification at the yt-dlp / subprocess boundary.

Seams under test:
- classify_exception structured signals
- classify_text last-resort fallback
- KI coverage map
"""

from __future__ import annotations

import subprocess
import sys
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.core.fracture_registry import (  # noqa: E402
    CLASS_EXIT,
    KI_COVERAGE,
    REGISTRY,
    classify_exception,
    classify_text,
    get_spec,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
KNOWN_ISSUES = REPO_ROOT / "docs" / "known-issues.md"


def _http_error(status: int) -> HTTPError:
    return HTTPError(
        "https://example.invalid/media",
        status,
        "status",
        hdrs=None,
        fp=BytesIO(),
    )


def _download_error_with_status(status: int):
    from yt_dlp.utils import DownloadError

    inner = _http_error(status)
    return DownloadError(f"HTTP Error {status}", exc_info=(type(inner), inner, None))


@pytest.mark.parametrize(
    ("exc", "code", "discriminator", "matched_by"),
    [
        (_download_error_with_status(403), "E-KI-HTTP-403", "http_403", "http"),
        (_download_error_with_status(404), "E-IN-NOT-FOUND", None, "http"),
        (_download_error_with_status(429), "E-EXT-RATE-LIMIT", "rate_limited", "http"),
        (
            FileNotFoundError("ffmpeg not found"),
            "E-ENV-FFMPEG-MISSING",
            "missing",
            "type",
        ),
        (PermissionError("denied"), "E-ENV-PERMISSION", "permission", "type"),
        (
            subprocess.CalledProcessError(1, ["ffmpeg", "-i", "in"]),
            "E-KI-FFMPEG-EXIT",
            "nonzero_exit",
            "type",
        ),
        (RuntimeError("something exploded"), "E-INT-UNEXPECTED", None, "default"),
    ],
)
def test_classify_exception_prefers_structured_signals(
    exc: BaseException,
    code: str,
    discriminator: str | None,
    matched_by: str,
) -> None:
    classified = classify_exception(exc)
    assert classified.code == code
    assert classified.discriminator == discriminator
    assert classified.matched_by == matched_by
    assert CLASS_EXIT[get_spec(code).fracture_class] in {2, 3, 4, 5, 6, 70}


def test_unsupported_url_maps_from_extractor_type() -> None:
    from yt_dlp.utils import UnsupportedError

    classified = classify_exception(UnsupportedError("https://example.invalid/page"))
    assert classified.code == "E-IN-NO-EXTRACTOR"
    assert classified.matched_by == "extractor"


def test_unavailable_video_maps_from_extractor_type() -> None:
    from yt_dlp.utils import UnavailableVideoError

    classified = classify_exception(UnavailableVideoError("gone"))
    assert classified.code == "E-IN-NOT-FOUND"
    assert classified.matched_by == "extractor"


def test_text_fallback_is_tagged_when_types_are_absent() -> None:
    classified = classify_exception(
        RuntimeError("ERROR: [youtube] thisid: This video is unavailable")
    )
    assert classified.code == "E-IN-NOT-FOUND"
    assert classified.matched_by == "text"


def test_http_status_beats_misleading_message_text() -> None:
    from yt_dlp.utils import DownloadError

    inner = _http_error(404)
    exc = DownloadError(
        "HTTP Error 403: Forbidden",
        exc_info=(type(inner), inner, None),
    )
    classified = classify_exception(exc)
    assert classified.code == "E-IN-NOT-FOUND"
    assert classified.matched_by == "http"


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("invalid url", "E-USE-INVALID-URL"),
        ("ffmpeg not found", "E-ENV-FFMPEG-MISSING"),
        ("Requested format is not available", "E-KI-FORMAT-UNAVAILABLE"),
        ("HTTP Error 403: Forbidden", "E-KI-HTTP-403"),
        ("HTTP Error 429", "E-EXT-RATE-LIMIT"),
        ("Unsupported URL", "E-IN-NO-EXTRACTOR"),
        ("This video is unavailable", "E-IN-NOT-FOUND"),
        ("Private video. Login required", "E-IN-AUTH-GATED"),
        ("ffmpeg conversion failed", "E-KI-FFMPEG-EXIT"),
        ("ffprobe exited 1", "E-KI-FFMPEG-EXIT"),
        ("network timed out", "E-EXT-NETWORK"),
        ("something exploded", "E-INT-UNEXPECTED"),
    ],
)
def test_text_classifier_table(message: str, code: str) -> None:
    classified = classify_text(message)
    assert classified.code == code


def test_every_known_issue_row_is_coded_or_explained() -> None:
    text = KNOWN_ISSUES.read_text(encoding="utf-8")
    for ki_id, coverage in KI_COVERAGE.items():
        assert ki_id in text
        code = coverage.get("code")
        reason = coverage.get("no_code_reason")
        assert bool(code) ^ bool(reason)
        if code:
            assert code in REGISTRY
            spec = REGISTRY[code]
            if spec.known_issue:
                assert spec.known_issue == ki_id or ki_id in {"KI-002", "KI-003"}


def test_environment_limit_codes_never_track_repeat() -> None:
    for code in ("E-USE-NO-TTY", "E-ENV-CLIPBOARD", "E-ENV-OPEN-FOLDER"):
        spec = get_spec(code)
        assert spec.track_repeat is False
        assert spec.known_issue in {"KI-008", "KI-009", "KI-010"}
