"""Emit fractures, persist tiny local state, and decide debug CTAs."""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Optional

from rich.console import Console

from app.core.fracture_registry import (
    CLASS_ENVIRONMENT,
    CLASS_EXIT,
    CLASS_EXTERNAL,
    CLASS_INTERNAL,
    CLASS_KNOWN_ISSUE,
    DEBUG_CTA,
    DISCRIMINATORS,
    REPEAT_HINT,
    classify_exception,
    classify_failure,
    get_spec,
)

REPEAT_TTL_SECONDS = 24 * 60 * 60
STATE_DIRNAME = "debug"
LAST_FRACTURE_NAME = "last-fracture.json"
REPEAT_STATE_NAME = "repeat-state.json"


def debug_state_dir(work_dir: Path) -> Path:
    path = Path(work_dir) / STATE_DIRNAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_json(path: Path) -> Optional[dict]:
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_json(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        os.chmod(path, 0o600)
    except Exception:
        return


def _versions() -> tuple[str, str]:
    try:
        from importlib.metadata import version

        app_version = version("alchemux")
    except Exception:
        app_version = "0.0.0+dev"
    try:
        import yt_dlp

        ytdlp_version = getattr(yt_dlp.version, "__version__", "unknown")
    except Exception:
        ytdlp_version = "unknown"
    return app_version, str(ytdlp_version)


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = []
    for chunk in str(value).split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if digits:
            parts.append(int(digits))
    return tuple(parts) if parts else (0,)


def installed_is_older(fixed_in: Optional[str]) -> bool:
    if not fixed_in:
        return False
    current, _ = _versions()
    return _version_tuple(current) < _version_tuple(fixed_in)


def resolve_runtime_work_dir() -> Path:
    try:
        from app.core.config_manager import ConfigManager
        from app.utils.file_utils import resolve_work_dir

        return resolve_work_dir(ConfigManager())
    except Exception:
        fallback = Path.cwd() / ".temp"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def write_last_fracture_stub(
    work_dir: Path,
    *,
    code: str,
    correlation_id: str,
    fingerprint: str,
) -> None:
    payload = {
        "code": code,
        "correlation_id": correlation_id,
        "fingerprint": fingerprint,
        "timestamp": int(time.time()),
    }
    _write_json(debug_state_dir(work_dir) / LAST_FRACTURE_NAME, payload)


def read_last_fracture_stub(work_dir: Path) -> Optional[dict]:
    data = _read_json(debug_state_dir(work_dir) / LAST_FRACTURE_NAME)
    if not data:
        return None
    allowed = {"code", "correlation_id", "fingerprint", "timestamp"}
    return {key: data[key] for key in allowed if key in data}


def _repeat_path(work_dir: Path) -> Path:
    return debug_state_dir(work_dir) / REPEAT_STATE_NAME


def read_repeat_state(work_dir: Path) -> Optional[dict]:
    data = _read_json(_repeat_path(work_dir))
    if not data:
        return None
    try:
        ts = int(data.get("timestamp", 0))
    except (TypeError, ValueError):
        return None
    if int(time.time()) - ts > REPEAT_TTL_SECONDS:
        return None
    return data


def record_repeat(
    work_dir: Path,
    *,
    code: str,
    discriminator: Optional[str],
) -> dict:
    app_version, ytdlp_version = _versions()
    current = read_repeat_state(work_dir) or {}
    same = (
        current.get("code") == code
        and current.get("discriminator") == discriminator
        and current.get("alchemux_version") == app_version
        and current.get("ytdlp_version") == ytdlp_version
    )
    count = int(current.get("count", 0)) + 1 if same else 1
    payload = {
        "code": code,
        "discriminator": discriminator,
        "alchemux_version": app_version,
        "ytdlp_version": ytdlp_version,
        "count": count,
        "timestamp": int(time.time()),
    }
    _write_json(_repeat_path(work_dir), payload)
    return payload


def clear_repeat_state(work_dir: Optional[Path] = None) -> None:
    try:
        path = _repeat_path(work_dir or resolve_runtime_work_dir())
        if path.exists():
            path.unlink()
    except Exception:
        return


def doctor_precondition_passes(code: str) -> bool:
    if code == "E-ENV-FFMPEG-MISSING":
        from app.utils.deps import media_deps_ok

        return media_deps_ok()
    if code in {"E-ENV-CONFIG", "E-ENV-S3", "E-ENV-GCP"}:
        try:
            from app.core.config_manager import ConfigManager

            config = ConfigManager()
            return config.check_toml_file_exists()
        except Exception:
            return False
    return False


def should_show_debug_cta(
    *,
    code: str,
    repeat_count: int,
    doctor_passes: bool,
) -> bool:
    spec = get_spec(code)
    if spec.fracture_class == CLASS_INTERNAL:
        return True
    if spec.fracture_class in {"usage", "input"}:
        return False
    if installed_is_older(spec.fixed_in):
        return False
    if spec.escalate_only_if_doctor_passes:
        return doctor_passes and repeat_count >= 2
    if spec.fracture_class in {CLASS_KNOWN_ISSUE, CLASS_EXTERNAL, CLASS_ENVIRONMENT}:
        return doctor_passes and repeat_count >= 2
    return False


def fingerprint_for(code: str, frame_name: str = "unknown") -> str:
    safe = "".join(ch for ch in frame_name if ch.isalnum() or ch == "_") or "unknown"
    return f"{code}:{safe}"


def emit_fracture(
    *,
    stage: str,
    message: str,
    code: Optional[str] = None,
    discriminator: Optional[str] = None,
    console: Optional[Console] = None,
    work_dir: Optional[Path] = None,
    frame_name: str = "unknown",
    exc: Optional[BaseException] = None,
) -> int:
    """Print a coded fracture and return the class exit code."""
    if console is None:
        console = Console(stderr=True)
    if code is None and exc is not None:
        classified = classify_exception(exc)
        code = classified.code
        discriminator = discriminator or classified.discriminator
    if code is None:
        code, guessed = classify_failure(message)
        discriminator = discriminator or guessed
    if discriminator and discriminator not in DISCRIMINATORS:
        discriminator = None
    spec = get_spec(code)
    correlation_id = uuid.uuid4().hex[:8]
    work = work_dir or resolve_runtime_work_dir()
    repeat_count = 1
    if spec.track_repeat:
        state = record_repeat(work, code=spec.code, discriminator=discriminator)
        repeat_count = int(state.get("count", 1))
    doctor_passes = doctor_precondition_passes(spec.code)
    show_cta = should_show_debug_cta(
        code=spec.code,
        repeat_count=repeat_count,
        doctor_passes=doctor_passes,
    )
    if spec.fracture_class == CLASS_INTERNAL:
        write_last_fracture_stub(
            work,
            code=spec.code,
            correlation_id=correlation_id,
            fingerprint=fingerprint_for(spec.code, frame_name),
        )

    cause = spec.cause
    console.print(f"{spec.code} | {stage} | fracture detected")
    console.print(f"    cause: {cause}")
    if spec.known_issue:
        console.print(f"    known issue: {spec.known_issue}")
    if installed_is_older(spec.fixed_in):
        console.print(f"    fixed in {spec.fixed_in}; please update Alchemux.")
    else:
        console.print(f"    next: {spec.next_action}")
        if spec.workaround:
            console.print(f"    workaround: {spec.workaround}")
        if repeat_count >= 2 and spec.track_repeat and not show_cta:
            console.print(f"    {REPEAT_HINT}")
        if show_cta:
            console.print(f"    {DEBUG_CTA}")
        if spec.fracture_class == CLASS_INTERNAL:
            console.print(f"    correlation id: {correlation_id}")
    return CLASS_EXIT[spec.fracture_class]
