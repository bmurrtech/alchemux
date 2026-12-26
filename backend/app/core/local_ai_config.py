"""Local STT / VAD / diarization / summary preference resolution and store paths."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

DEFAULT_STT_MODEL = "nemotron-3.5-asr-0.6b"
DEFAULT_DIARIZER_MODEL = "nemotron-3-diarization"
DEFAULT_VAD_MODEL = "silero-vad-16k"
DEFAULT_SUMMARY_MODEL = "nemotron-3.5-bolt-e4b"
DEFAULT_LANGUAGE = "auto"
DEFAULT_SPEAKER_MODE = "masked"
DEFAULT_HARDWARE = "auto"

STT_MODELS = (
    "nemotron-3.5-asr-0.6b",
    "nemotron-3.5-transcribe-30b",
)
SUMMARY_MODELS = ("nemotron-3.5-bolt-e4b",)
SUMMARY_MAX_TOKEN_PRESETS = (2048, 4096, 6144)
DEFAULT_SUMMARY_MAX_TOKENS = 4096
LOW_RAM_SUMMARY_MAX_TOKENS = 2048
LOW_RAM_THRESHOLD_BYTES = 8 * 1024 * 1024 * 1024
SPEAKER_MODES = ("masked", "attribution")
HARDWARE_MODES = ("auto", "cpu")

LOCAL_AI_DEFAULTS = {
    "local_ai.auto_transcribe": "false",
    "local_ai.auto_summarize": "false",
    "local_ai.diarize": "true",
    "local_ai.speaker_mode": DEFAULT_SPEAKER_MODE,
    "local_ai.save_speaker_timeline": "true",
    "local_ai.caption_speaker_prefix": "false",
    "local_ai.hardware": DEFAULT_HARDWARE,
    "local_ai.stt_model": DEFAULT_STT_MODEL,
    "local_ai.summary_model": DEFAULT_SUMMARY_MODEL,
    "local_ai.summary_max_tokens": str(DEFAULT_SUMMARY_MAX_TOKENS),
    "local_ai.language": DEFAULT_LANGUAGE,
    "local_ai.translate_to": "",
    "local_ai.model_store": "",
}


def normalize_summary_max_tokens(
    raw: Any, *, default: int = DEFAULT_SUMMARY_MAX_TOKENS
) -> int:
    """Normalize a summary max tokens setting to ``2048``, ``4096``, or ``6144``.

    Non-numeric or empty values fall back to ``default``. Numeric values outside
    the three presets clamp to the nearest preset (tie-breaking to the smaller).
    """
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, (int, float)):
        val = int(raw)
    elif isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return default
        try:
            val = int(float(stripped))
        except ValueError:
            return default
    else:
        return default
    if val in SUMMARY_MAX_TOKEN_PRESETS:
        return val
    return min(
        SUMMARY_MAX_TOKEN_PRESETS, key=lambda preset: (abs(preset - val), preset)
    )


def suggest_summary_max_tokens(hw: Any, summary_model_bytes: int) -> int:
    """Suggest initial ``summary_max_tokens`` preset (never auto-picks 6144)."""
    from app.core.hardware import summary_fits_gpu

    ram_total = int(getattr(hw, "ram_total_bytes", 0) or 0)
    if ram_total <= LOW_RAM_THRESHOLD_BYTES:
        return LOW_RAM_SUMMARY_MAX_TOKENS
    if not summary_fits_gpu(hw, summary_model_bytes):
        return LOW_RAM_SUMMARY_MAX_TOKENS
    return DEFAULT_SUMMARY_MAX_TOKENS


def local_ai_toml_defaults() -> dict[str, Any]:
    """Return typed ``[local_ai]`` TOML defaults derived from ``LOCAL_AI_DEFAULTS``."""
    out: dict[str, Any] = {}
    for dotted_key, raw in LOCAL_AI_DEFAULTS.items():
        short_key = dotted_key.split(".", 1)[1] if "." in dotted_key else dotted_key
        if short_key == "summary_max_tokens":
            out[short_key] = normalize_summary_max_tokens(raw)
        elif raw in ("true", "false"):
            out[short_key] = raw == "true"
        else:
            out[short_key] = raw
    return out


@dataclass(frozen=True)
class LocalAiPrefs:
    run_transcribe: bool
    run_summarize: bool
    stt_model: str
    summary_model: str
    language: str
    diarize: bool = True
    speaker_mode: str = DEFAULT_SPEAKER_MODE
    save_speaker_timeline: bool = True
    caption_speaker_prefix: bool = False
    hardware: str = DEFAULT_HARDWARE
    translate_to: str = ""
    translate_warning: str = ""
    summary_max_tokens: int = DEFAULT_SUMMARY_MAX_TOKENS

    @property
    def save_seglst(self) -> bool:
        """Legacy alias for ``save_speaker_timeline``."""
        return self.save_speaker_timeline


def resolve_local_ai_prefs(
    *,
    auto_transcribe: bool,
    auto_summarize: bool,
    transcribe_flag: bool = False,
    no_transcribe_flag: bool = False,
    no_summarize_flag: bool = False,
    ephemeral: bool = False,
    stt_model: str = DEFAULT_STT_MODEL,
    summary_model: str = DEFAULT_SUMMARY_MODEL,
    language: str = DEFAULT_LANGUAGE,
    language_flag: Optional[str] = None,
    translate_to: str = "",
    translate_to_flag: Optional[str] = None,
    diarize: bool = True,
    speaker_mode: str = DEFAULT_SPEAKER_MODE,
    save_speaker_timeline: bool = True,
    save_seglst: Optional[bool] = None,
    caption_speaker_prefix: bool = False,
    hardware: str = DEFAULT_HARDWARE,
    summary_max_tokens: Any = DEFAULT_SUMMARY_MAX_TOKENS,
) -> LocalAiPrefs:
    """Resolve whether this run transcribes/summarizes and validate overrides.

    Explicit CLI ``--language`` / ``--translate-to`` flags win and raise
    ``ValueError`` immediately on invalid values or 0.6B misuse. An inherited
    ``local_ai.translate_to`` from ``config.toml`` on 0.6B emits a warning and
    is ignored.
    """
    from app.core.model_registry import (
        normalize_model_id,
        validate_language_code,
        validate_translate_to,
    )

    resolved_stt = (
        normalize_model_id(stt_model or DEFAULT_STT_MODEL) or DEFAULT_STT_MODEL
    )
    resolved_summary = (
        normalize_model_id(summary_model or DEFAULT_SUMMARY_MODEL)
        or DEFAULT_SUMMARY_MODEL
    )
    resolved_mode = (speaker_mode or DEFAULT_SPEAKER_MODE).strip().lower()
    if resolved_mode not in SPEAKER_MODES:
        resolved_mode = DEFAULT_SPEAKER_MODE
    resolved_hw = (hardware or DEFAULT_HARDWARE).strip().lower()
    if resolved_hw not in HARDWARE_MODES:
        resolved_hw = DEFAULT_HARDWARE

    resolved_max_tokens = normalize_summary_max_tokens(summary_max_tokens)
    resolved_save_timeline = (
        bool(save_seglst) if save_seglst is not None else bool(save_speaker_timeline)
    )
    if ephemeral:
        return LocalAiPrefs(
            run_transcribe=False,
            run_summarize=False,
            stt_model=resolved_stt,
            summary_model=resolved_summary,
            language=DEFAULT_LANGUAGE,
            diarize=bool(diarize),
            speaker_mode=resolved_mode,
            save_speaker_timeline=resolved_save_timeline,
            caption_speaker_prefix=bool(caption_speaker_prefix),
            hardware=resolved_hw,
            summary_max_tokens=resolved_max_tokens,
        )

    run_transcribe = bool(auto_transcribe)
    if transcribe_flag:
        run_transcribe = True
    if no_transcribe_flag:
        run_transcribe = False

    run_summarize = bool(auto_summarize) and run_transcribe
    if no_summarize_flag or no_transcribe_flag:
        run_summarize = False

    raw_lang = (
        language_flag if language_flag is not None else (language or DEFAULT_LANGUAGE)
    )
    if language_flag is not None:
        resolved_lang = validate_language_code(raw_lang, resolved_stt)
    else:
        try:
            resolved_lang = validate_language_code(raw_lang, resolved_stt)
        except ValueError:
            resolved_lang = DEFAULT_LANGUAGE

    resolved_translate = ""
    translate_warning = ""
    if translate_to_flag is not None and translate_to_flag.strip():
        resolved_translate = validate_translate_to(translate_to_flag, resolved_stt)
    elif (translate_to or "").strip():
        try:
            resolved_translate = validate_translate_to(translate_to, resolved_stt)
        except ValueError as exc:
            translate_warning = f"Ignoring local_ai.translate_to: {exc}"

    return LocalAiPrefs(
        run_transcribe=run_transcribe,
        run_summarize=run_summarize,
        stt_model=resolved_stt,
        summary_model=resolved_summary,
        language=resolved_lang,
        diarize=bool(diarize),
        speaker_mode=resolved_mode,
        save_speaker_timeline=resolved_save_timeline,
        caption_speaker_prefix=bool(caption_speaker_prefix),
        hardware=resolved_hw,
        translate_to=resolved_translate,
        translate_warning=translate_warning,
        summary_max_tokens=resolved_max_tokens,
    )


def read_save_speaker_timeline(config: Any) -> bool:
    """Read ``local_ai.save_speaker_timeline`` with fallback to legacy ``local_ai.save_seglst``."""
    raw_new = config.get("local_ai.save_speaker_timeline", default=None)
    # Check whether config.toml explicitly defines save_speaker_timeline vs returning the default.
    toml_path = getattr(config, "toml_path", None)
    if toml_path is not None:
        from pathlib import Path

        p = Path(toml_path)
        if p.is_file():
            from app.core.toml_config import get_nested_value, read_toml

            toml_data = read_toml(p)
            if isinstance(toml_data, dict):
                if (
                    get_nested_value(toml_data, "local_ai.save_speaker_timeline")
                    is not None
                ):
                    return config.get_bool(
                        "local_ai.save_speaker_timeline", default=True
                    )
                if get_nested_value(toml_data, "local_ai.save_seglst") is not None:
                    return config.get_bool("local_ai.save_seglst", default=True)
    if raw_new is not None:
        return config.get_bool("local_ai.save_speaker_timeline", default=True)
    return config.get_bool("local_ai.save_seglst", default=True)


def prefs_from_config(
    config: Any,
    *,
    transcribe_flag: bool = False,
    no_transcribe_flag: bool = False,
    no_summarize_flag: bool = False,
    ephemeral: bool = False,
    language_flag: Optional[str] = None,
    translate_to_flag: Optional[str] = None,
) -> LocalAiPrefs:
    return resolve_local_ai_prefs(
        auto_transcribe=config.get_bool("local_ai.auto_transcribe", default=False),
        auto_summarize=config.get_bool("local_ai.auto_summarize", default=False),
        transcribe_flag=transcribe_flag,
        no_transcribe_flag=no_transcribe_flag,
        no_summarize_flag=no_summarize_flag,
        ephemeral=ephemeral,
        stt_model=config.get("local_ai.stt_model") or DEFAULT_STT_MODEL,
        summary_model=config.get("local_ai.summary_model") or DEFAULT_SUMMARY_MODEL,
        language=config.get("local_ai.language") or DEFAULT_LANGUAGE,
        language_flag=language_flag,
        translate_to=config.get("local_ai.translate_to") or "",
        translate_to_flag=translate_to_flag,
        diarize=config.get_bool("local_ai.diarize", default=True),
        speaker_mode=config.get("local_ai.speaker_mode") or DEFAULT_SPEAKER_MODE,
        save_speaker_timeline=read_save_speaker_timeline(config),
        caption_speaker_prefix=config.get_bool(
            "local_ai.caption_speaker_prefix", default=False
        ),
        hardware=config.get("local_ai.hardware") or DEFAULT_HARDWARE,
        summary_max_tokens=config.get("local_ai.summary_max_tokens"),
    )


def default_local_ai_root_dir(
    *,
    platform_name: Optional[str] = None,
    home: Optional[Path] = None,
    env: Optional[dict[str, str]] = None,
) -> Path:
    """OS-dynamic Alchemux application data directory (same family as config dir).

    Does not create directories as a read side-effect.
    - macOS: ~/Library/Application Support/Alchemux
    - Linux: ${XDG_CONFIG_HOME:-~/.config}/alchemux
    - Windows: %APPDATA%\\Alchemux
    """
    plat = (platform_name or sys.platform).lower()
    env_map = env if env is not None else os.environ
    user_home = home if home is not None else Path.home()

    if plat == "darwin" or plat.startswith("macos"):
        return user_home / "Library" / "Application Support" / "Alchemux"
    if plat.startswith("win"):
        appdata = (env_map.get("APPDATA") or "").strip()
        if appdata:
            return Path(appdata) / "Alchemux"
        return user_home / "AppData" / "Roaming" / "Alchemux"
    xdg = (env_map.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return Path(xdg) / "alchemux"
    return user_home / ".config" / "alchemux"


def default_models_dir(
    *,
    platform_name: Optional[str] = None,
    home: Optional[Path] = None,
    env: Optional[dict[str, str]] = None,
) -> Path:
    """Default models directory under the OS Alchemux application directory."""
    return (
        default_local_ai_root_dir(platform_name=platform_name, home=home, env=env)
        / "models"
    )


def default_runtimes_dir(
    *,
    platform_name: Optional[str] = None,
    home: Optional[Path] = None,
    env: Optional[dict[str, str]] = None,
) -> Path:
    """Default managed runtimes directory under the OS Alchemux application directory."""
    return (
        default_local_ai_root_dir(platform_name=platform_name, home=home, env=env)
        / "runtimes"
    )


def default_model_store_dir() -> str:
    """OS-dynamic default models directory path string."""
    return str(default_models_dir())


def resolved_model_store(config: Any) -> str:
    """Return custom local_ai.model_store if set, otherwise the OS-dynamic models dir."""
    custom = (config.get("local_ai.model_store") or "").strip()
    if custom:
        return str(Path(custom).expanduser())
    return default_model_store_dir()


def format_byte_size(num_bytes: int) -> str:
    """Format byte counts for human-readable download prompts."""
    if not num_bytes or num_bytes <= 0:
        return "size unknown"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"
