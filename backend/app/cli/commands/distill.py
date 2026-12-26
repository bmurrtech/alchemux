"""
Distill command - Downloads and converts media from URLs.
"""

import os
import re
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import typer

from app.cli.output import ArcaneConsole
from app.core.config_manager import (
    ConfigManager,
    EphemeralConfig,
    get_default_output_dir,
)
from app.core.logger import setup_logger
from app.core.downloader import MediaDownloader
from app.services.gcp_upload import GCPUploader
from app.services.s3_upload import S3Uploader
from app.utils.file_utils import (
    get_download_path,
    resolve_restrict_filenames,
    sanitize_title_stem,
    detect_source_type,
    open_folder,
)
from app.utils.info_file import (
    companion_path_for,
    maybe_write_companion_info_file,
    read_companion_sections,
    resolve_info_file_format,
)
from app.utils.metadata import enrich_sealed_metadata
from app.utils.subprocess_utils import terminate_all_active_processes
from app.utils.deps import (
    media_deps_ok,
    format_missing_ffmpeg_message,
    detect_ffmpeg_install_command,
)
from app.utils.rate_limit import get_rate_limit_advice

# Logger will be re-initialized with console after console is created
logger = None


def is_valid_url(url: str) -> bool:
    """Validate URL format."""
    try:
        result = urlparse(url)
        return all([result.scheme, result.netloc])
    except Exception:
        return False


def _normalize_fracture_cause(msg: Optional[str]) -> str:
    """Map common error text to readable cause for FRACTURED box; else shortened text."""
    if not msg:
        return "unknown"
    # Strip ANSI color codes from yt-dlp / Rich-wrapped messages
    cleaned = re.sub(r"\x1b\[[0-9;]*m", "", msg)
    cleaned = re.sub(r"\[0;?\d*m", "", cleaned)
    m = cleaned.lower()
    rate_limit_advice = get_rate_limit_advice(cleaned)
    if rate_limit_advice:
        return rate_limit_advice
    if "ffmpeg" in m and ("not found" in m or "is not" in m or "no such" in m):
        return "ffmpeg not found on PATH — see docs/install.md"
    if "ffprobe" in m and ("not found" in m or "is not" in m or "no such" in m):
        return "ffprobe not found on PATH — see docs/install.md"
    if "403" in m or "forbidden" in m:
        # yt-dlp says "video data" for audio-only too (YouTube result_type=video).
        # Often player_client / stale yt-dlp — not necessarily residential CDN block.
        if "video data" in m or "unable to download" in m:
            return (
                "HTTP 403 (stream/client) — try `alchemux update` "
                "or set YTDL_PLAYER_CLIENT"
            )
        return "HTTP 403 Forbidden"
    if "network" in m or "connection" in m or "timeout" in m or "unreachable" in m:
        return "network error"
    if "not found" in m or "404" in m:
        return "not found (HTTP 404)"
    if "download failed" in m:
        rest = m.replace("download failed:", "").replace("download failed", "").strip()
        if "403" in rest or "forbidden" in rest:
            return "HTTP 403 Forbidden"
        if rest:
            # Prefer human-readable slice without ERROR: prefix noise
            rest = re.sub(r"^error:\s*", "", rest).strip()
            return rest[:80]
        return "download failed"
    # Fallback: short cleaned message instead of opaque "unknown"
    short = re.sub(r"^error:\s*", "", cleaned, flags=re.IGNORECASE).strip()
    return short[:80] if short else "unknown"


def _existing_sidecar_paths(media_path: Path) -> list[Path]:
    """Return existing sibling caption and speaker-timeline sidecar paths."""
    candidates = [
        media_path.with_name(f"{media_path.stem}.srt"),
        media_path.with_name(f"{media_path.stem}.vtt"),
        media_path.with_name(f"{media_path.stem}.speaker-timeline.json"),
    ]
    return [c for c in candidates if c.is_file()]


def _existing_output_paths(
    output_path: Path, extra_stems: Optional[list[str]] = None
) -> list[Path]:
    """Return existing sealed media, companion, caption, or timeline paths.

    Checks both the title-folder layout (``<dir>/<stem>/<stem>.<ext>``) used by
    yt-dlp/local seals and the flat layout (``<dir>/<stem>.<ext>``), for the
    primary stem plus any ``extra_stems`` (or whitespace-underscored fallback).
    """
    stem = output_path.stem
    ext = output_path.suffix
    parent = output_path.parent
    stems: list[str] = [stem]
    for extra in extra_stems or []:
        if extra and extra not in stems:
            stems.append(extra)
    underscore_stem = re.sub(r"\s+", "_", stem)
    if underscore_stem and underscore_stem not in stems:
        stems.append(underscore_stem)

    candidates: list[Path] = []
    for candidate_stem in stems:
        titled_dir = parent / candidate_stem
        for base_dir in (titled_dir, parent):
            candidates.extend(
                [
                    base_dir / f"{candidate_stem}{ext}",
                    base_dir / f"{candidate_stem}.info.md",
                    base_dir / f"{candidate_stem}.info.txt",
                    base_dir / f"{candidate_stem}.srt",
                    base_dir / f"{candidate_stem}.vtt",
                    base_dir / f"{candidate_stem}.speaker-timeline.json",
                ]
            )

    found: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate.is_file() and candidate not in seen:
            seen.add(candidate)
            found.append(candidate)
    return found


def _find_existing_seal_and_companion(
    existing_paths: list[Path], expected_ext: str, fmt: str
) -> tuple[Optional[Path], Optional[Path]]:
    """Locate an existing sealed media file and companion file from ``existing_paths``."""
    ext_low = expected_ext.lower()
    media_match: Optional[Path] = None
    companion_match: Optional[Path] = None
    preferred_suffix = f".info.{resolve_info_file_format(fmt)}"

    for p in existing_paths:
        low_name = p.name.lower()
        if (
            media_match is None
            and low_name.endswith(ext_low)
            and not (low_name.endswith(".info.md") or low_name.endswith(".info.txt"))
        ):
            media_match = p
        if low_name.endswith(preferred_suffix):
            companion_match = p
        elif companion_match is None and (
            low_name.endswith(".info.md") or low_name.endswith(".info.txt")
        ):
            companion_match = p

    if media_match is not None and companion_match is None:
        candidate = companion_path_for(media_match, fmt)
        if candidate.is_file():
            companion_match = candidate
    return media_match, companion_match


def inspect_seal_state(
    media_path: Optional[Path],
    companion_path: Optional[Path],
    *,
    run_transcribe: bool,
    run_summarize: bool,
    translate_to: str = "",
) -> tuple[str, dict[str, str]]:
    """Classify an existing output as ``fresh``, ``resume_stt``, ``resume_summary``, or ``complete``.

    Optional ``.speaker-timeline.json`` alone never forces a resume when captions
    are already present.
    """
    if media_path is None or not media_path.is_file():
        return "fresh", {}

    sections = (
        read_companion_sections(companion_path)
        if companion_path is not None and companion_path.is_file()
        else {
            "summary": "",
            "transcript": "",
            "translated_from": "",
            "cloud_object_url": "",
            "video_seal_info": "",
        }
    )
    if not run_transcribe:
        return "complete", sections

    has_transcript = bool(sections.get("transcript", "").strip())
    captions_expected = not bool((translate_to or "").strip())
    has_captions = (not captions_expected) or (
        media_path.with_name(f"{media_path.stem}.srt").is_file()
        and media_path.with_name(f"{media_path.stem}.vtt").is_file()
    )
    has_summary = (not run_summarize) or bool(sections.get("summary", "").strip())

    if not has_transcript or not has_captions:
        return "resume_stt", sections
    if not has_summary:
        return "resume_summary", sections
    return "complete", sections


def _make_local_ai_status_handler(console: ArcaneConsole, *, interactive: bool):
    """Build a stage + elapsed reporter for both TTY spinners and non-TTY/--plain."""
    import time as _time

    labels = {
        "preparing audio": ("vessel", "preparing audio..."),
        "detecting speech": ("scry", "detecting speech..."),
        "diarizing": ("scry", "identifying speakers..."),
        "transcribing": ("scry", "transcribing..."),
        "summarizing": ("profile", "summarizing..."),
    }
    stage_started = {"at": _time.monotonic(), "name": ""}
    live_status = {"cm": None}
    use_spinner = bool(interactive and console._use_motion())

    def _close_status() -> None:
        cm = live_status["cm"]
        if cm is not None:
            cm.__exit__(None, None, None)
            live_status["cm"] = None

    def _handler(stage: str, detail: str = "") -> None:
        if stage == "summarizing" and detail.endswith("t/s"):
            _close_status()
            elapsed = _time.monotonic() - stage_started["at"]
            console.stage_ok(
                "profile",
                f"summary complete | {detail}",
                duration=f"{elapsed:.1f}s",
            )
            stage_started["name"] = ""
            return
        if stage == "summarizing" and detail.startswith("summarizing"):
            message = detail
        elif stage in labels:
            message = labels[stage][1]
        else:
            return
        if stage_started["name"] and stage_started["name"] != stage:
            _close_status()
            elapsed = _time.monotonic() - stage_started["at"]
            done_stage = labels.get(stage_started["name"], ("scry", ""))[0]
            done_label = (
                "identifying speakers"
                if stage_started["name"] == "diarizing"
                else stage_started["name"]
            )
            console.stage_ok(
                done_stage,
                f"{done_label} complete",
                duration=f"{elapsed:.1f}s",
            )
        if live_status["cm"] is None or stage_started["name"] != stage:
            _close_status()
            stage_name = labels.get(stage, ("profile", message))[0]
            if use_spinner:
                live_status["cm"] = console.stage_status(stage_name, message, ai=True)
                live_status["cm"].__enter__()
            else:
                console.print_stage(stage_name, message)
            stage_started["at"] = _time.monotonic()
            stage_started["name"] = stage
        elif detail.startswith("summarizing part"):
            _close_status()
            if use_spinner:
                live_status["cm"] = console.stage_status("profile", detail, ai=True)
                live_status["cm"].__enter__()
            else:
                console.print_stage("profile", detail)

    def _finish() -> None:
        if stage_started["name"]:
            _close_status()
            elapsed = _time.monotonic() - stage_started["at"]
            done_stage = "profile" if stage_started["name"] == "summarizing" else "scry"
            done_label = (
                "identifying speakers"
                if stage_started["name"] == "diarizing"
                else stage_started["name"]
            )
            console.stage_ok(
                done_stage,
                f"{done_label} complete",
                duration=f"{elapsed:.1f}s",
            )
            stage_started["name"] = ""

    return _handler, _close_status, _finish


def _run_local_ai_with_companions(
    *,
    console: ArcaneConsole,
    config: ConfigManager | EphemeralConfig,
    file_path: str,
    source_value: str,
    metadata: Optional[dict],
    cloud_object_url: Optional[str],
    prefs: object,
    resume_mode: str,
    existing_sections: dict[str, str],
    companion_extra: dict,
    written_this_run: set[Path],
    companion_already_written: bool = False,
) -> Optional[Path]:
    """Run local AI (fresh, resume_stt, or resume_summary) with early/incremental companion writes."""
    import sys

    from app.cli.prompts import confirm as prompt_confirm
    from app.core.local_ai_config import (
        default_local_ai_root_dir,
        default_models_dir,
        format_byte_size,
    )
    from app.core.local_ai_pipeline import LocalAiResult, run_local_ai
    from app.core.summary_prompt import load_summary_prompt

    def _write_companion(
        *,
        summary: str = "",
        transcript: str = "",
        translated_from: str = "",
    ) -> Optional[Path]:
        is_translation = bool(
            (getattr(prefs, "translate_to", "") or "").strip()
            or (translated_from or "").strip()
        )
        sidecars = [] if is_translation else _existing_sidecar_paths(Path(file_path))
        written = maybe_write_companion_info_file(
            config,
            file_path,
            source_value,
            info=metadata,
            cloud_object_url=cloud_object_url,
            summary=summary or None,
            transcript=transcript or None,
            translated_from=translated_from or None,
            sidecar_paths=sidecars or None,
            **companion_extra,
        )
        if written is not None:
            written_this_run.add(Path(written).resolve())
        for sc in sidecars:
            written_this_run.add(sc.resolve())
        return written

    summary_text = (
        existing_sections.get("summary", "") if resume_mode == "resume_summary" else ""
    )
    transcript_text = (
        existing_sections.get("transcript", "")
        if resume_mode == "resume_summary"
        else ""
    )
    translated_from = (
        existing_sections.get("translated_from", "")
        if resume_mode == "resume_summary"
        else ""
    )

    status_handler, close_status, finish_status = _make_local_ai_status_handler(
        console,
        interactive=(
            hasattr(sys.stdin, "isatty")
            and sys.stdin.isatty()
            and hasattr(sys.stdout, "isatty")
            and sys.stdout.isatty()
        ),
    )

    stt_callback_wrote = False
    ai_ran = False
    ai_had_summary = False
    try:
        if getattr(prefs, "run_transcribe", False):
            ai_ran = True
            interactive = (
                hasattr(sys.stdin, "isatty")
                and sys.stdin.isatty()
                and hasattr(sys.stdout, "isatty")
                and sys.stdout.isatty()
            )

            def _consent_download(missing_items: list[dict]) -> bool:
                total_bytes = sum(int(m.get("size") or 0) for m in missing_items)
                console.console.print(
                    "\n[bold]Missing local AI assets required for this run:[/bold]"
                )
                for item in missing_items:
                    size_str = format_byte_size(int(item.get("size") or 0))
                    console.console.print(f"  - {item['label']} ({size_str})")
                if total_bytes > 0:
                    console.console.print(
                        f"  Total download: {format_byte_size(total_bytes)}"
                    )
                return (
                    prompt_confirm(
                        "Download missing local AI assets now?",
                        default=True,
                    )
                    is True
                )

            def _download_progress(label: str, done: int, total: Optional[int]) -> None:
                if total:
                    pct = int(done * 100 / total)
                    console.console.print(f"  Downloading {label}: {pct}%", end="\r")

            def _on_stt_done(partial: LocalAiResult) -> None:
                nonlocal stt_callback_wrote
                _write_companion(
                    transcript=partial.transcript,
                    translated_from=partial.translated_from,
                )
                stt_callback_wrote = True

            if resume_mode == "resume_summary":
                console.console.print(
                    "[dim]Resuming local summary for existing sealed transcript...[/dim]"
                )
            elif resume_mode == "resume_stt":
                console.console.print(
                    "[dim]Resuming local transcription for incomplete seal...[/dim]"
                )

            ai_result = run_local_ai(
                file_path,
                run_transcribe=True,
                run_summarize=bool(getattr(prefs, "run_summarize", False)),
                stt_model=getattr(prefs, "stt_model"),
                summary_model=getattr(prefs, "summary_model"),
                language=getattr(prefs, "language"),
                diarize=bool(getattr(prefs, "diarize", True)),
                speaker_mode=getattr(prefs, "speaker_mode", "masked"),
                save_speaker_timeline=bool(
                    getattr(prefs, "save_speaker_timeline", True)
                ),
                caption_speaker_prefix=bool(
                    getattr(prefs, "caption_speaker_prefix", False)
                ),
                hardware=getattr(prefs, "hardware", "auto"),
                translate_to=getattr(prefs, "translate_to", ""),
                summary_max_tokens=getattr(prefs, "summary_max_tokens", 4096),
                runtime_root=default_local_ai_root_dir(),
                models_dir=default_models_dir(),
                custom_store=(config.get("local_ai.model_store") or "").strip(),
                consent_fn=_consent_download if interactive else None,
                progress_fn=_download_progress if interactive else None,
                prompt_text=load_summary_prompt(
                    config.toml_path.parent,
                    config.get("local_ai.summary_prompt_file") or "",
                ),
                title=str((metadata or {}).get("title") or ""),
                chapters=(metadata or {}).get("chapters"),
                status_fn=status_handler,
                on_stt_complete=_on_stt_done,
                existing_transcript=transcript_text,
                existing_translated_from=translated_from,
                resume_summary_only=(resume_mode == "resume_summary"),
            )
            finish_status()
            transcript_text = ai_result.transcript or transcript_text
            summary_text = ai_result.summary or summary_text
            translated_from = ai_result.translated_from or translated_from
            ai_had_summary = bool(ai_result.summary)
            for sidecar_path in (
                ai_result.srt_path,
                ai_result.vtt_path,
                ai_result.speaker_timeline_path,
            ):
                if sidecar_path is not None:
                    written_this_run.add(Path(sidecar_path).resolve())
            if ai_result.notice:
                console.print_warning("scry", ai_result.notice)
            if ai_result.error:
                console.print_warning(
                    "scry", f"Local AI note (seal preserved): {ai_result.error}"
                )
                if logger is not None:
                    logger.debug(f"Local AI soft-fail: {ai_result.error}")
    except KeyboardInterrupt:
        close_status()
        terminate_all_active_processes()
        console.err_console.print(
            "\n[dim]Cancelled by user. Sealed media and companion metadata were preserved.[/dim]"
        )
        raise typer.Exit(code=130)
    except Exception as local_ai_exc:
        close_status()
        if logger is not None:
            logger.debug(f"Local AI skipped: {local_ai_exc}")
    finally:
        close_status()

    need_final_write = not companion_already_written or (
        ai_ran and (not stt_callback_wrote or ai_had_summary)
    )
    if not need_final_write:
        return None

    info_path = _write_companion(
        summary=summary_text,
        transcript=transcript_text,
        translated_from=translated_from,
    )
    if info_path is None:
        if logger is not None:
            logger.debug(
                "Companion info file skipped or incomplete (continuing anyway)"
            )
    else:
        if logger is not None:
            logger.debug(f"Companion info file written: {info_path}")
    return info_path


def distill(
    url: str = typer.Argument(..., help="Source URL to distill"),
    audio_format: Optional[str] = typer.Option(
        None, "--audio-format", "-a", help="Audio codec/format"
    ),
    video_format: Optional[str] = typer.Option(
        None, "--video-format", help="Video container"
    ),
    flac: bool = typer.Option(False, "--flac", help="FLAC 16kHz mono conversion"),
    video: bool = typer.Option(
        False, "--video", help="Enable video download for this run only"
    ),
    save_path: Optional[str] = typer.Option(
        None,
        "--save-path",
        help="Custom output directory for this run (one-time override)",
    ),
    local: bool = typer.Option(
        False, "--local", help="Save to local storage (one-time override)"
    ),
    s3: bool = typer.Option(
        False, "--s3", help="Upload to S3 storage (one-time override)"
    ),
    gcp: bool = typer.Option(
        False, "--gcp", help="Upload to GCP storage (one-time override)"
    ),
    debug: bool = typer.Option(
        False, "--debug", help="Enable debug mode with full tracebacks"
    ),
    plain: bool = typer.Option(False, "--plain", help="Disable colors and animations"),
    no_config: bool = typer.Option(
        False, "--no-config", help="Do not read or write config (ephemeral run)"
    ),
    download_dir_override: Optional[str] = typer.Option(
        None, "--download-dir", help="Output directory (used with --no-config)"
    ),
    transcribe: bool = typer.Option(
        False, "--transcribe", help="Run local STT for this invocation"
    ),
    no_transcribe: bool = typer.Option(
        False, "--no-transcribe", help="Skip local STT and summary for this invocation"
    ),
    no_summarize: bool = typer.Option(
        False, "--no-summarize", help="Skip local summary for this invocation"
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Overwrite existing output files without prompting",
    ),
    language: Optional[str] = typer.Option(
        None,
        "--language",
        help="Source language hint for local STT (one-time override)",
    ),
    translate_to: Optional[str] = typer.Option(
        None,
        "--translate-to",
        help="Translate speech to target language (30B model only, 'en' in v1)",
    ),
    audio_track: Optional[int] = typer.Option(
        None,
        "--audio-track",
        min=1,
        help="1-based audio stream index for local multi-track media files",
    ),
) -> None:
    """
    Distills the bound media into its purified vessel.

    This rite extracts and transmutes media from a source URL, converting it
    into a purified format suitable for further rites. Invoking this without
    a source will fail. The distillation process uses the arcane arts of
    yt-dlp to perform the transmutation.

    The rite performs validation, source detection, metadata extraction,
    download, and conversion in sequence. Optionally, it may also inscribe
    metadata and upload to cloud storage before completion.
    """
    # Ephemeral mode: no config read/write, use download_dir only
    if no_config:
        import tempfile

        output_dir = download_dir_override or tempfile.mkdtemp(prefix="alchemux-")
        config: ConfigManager | EphemeralConfig = EphemeralConfig(output_dir)
    else:
        config = ConfigManager()

    # Initialize console: arcane_terms and [ui] preferences from config, env fallback
    arcane_terms_str = (
        config.get("product.arcane_terms") or config.get("ARCANE_TERMS") or "true"
    ).lower()
    arcane_terms = arcane_terms_str in ("1", "true", "yes")
    plain_cfg = config.get_bool("ui.plain", default=False)
    anim_cfg = config.get_bool("ui.animations", default=True)
    console = ArcaneConsole(
        plain=(plain or plain_cfg),
        arcane_terms=arcane_terms,
        animations=anim_cfg,
    )

    # Set up logging with RichHandler (pass console for clean output)
    if debug:
        os.environ["LOG_LEVEL"] = "debug"
        os.environ["ALCHEMUX_DEBUG"] = "true"

    # Initialize logger with console for RichHandler (suppresses logs in default mode)
    global logger
    logger = setup_logger(__name__, console=console.console, verbose=debug)

    # Normalize Typer OptionInfo when distill() is called directly from Python.
    language_opt = language if isinstance(language, str) else None
    translate_to_opt = translate_to if isinstance(translate_to, str) else None
    audio_track_opt = (
        audio_track
        if isinstance(audio_track, int) and not isinstance(audio_track, bool)
        else None
    )

    # Preflight validate explicit --language / --translate-to before any network work.
    if not no_config and (language_opt is not None or translate_to_opt is not None):
        from app.core.local_ai_config import prefs_from_config

        try:
            prefs_from_config(
                config,
                transcribe_flag=transcribe,
                no_transcribe_flag=no_transcribe,
                no_summarize_flag=no_summarize,
                ephemeral=False,
                language_flag=language_opt,
                translate_to_flag=translate_to_opt,
            )
        except ValueError as pref_exc:
            console.err_console.print(f"[red]x[/red] {pref_exc}")
            raise typer.Exit(code=2)

    if not no_config:
        # Ensure configuration files exist (auto-create from defaults if missing)
        if not config.check_env_file_exists():
            try:
                config._create_env_from_example()
                from dotenv import load_dotenv

                load_dotenv(config.env_path)
            except Exception as e:
                logger.warning(f"Could not create .env: {e}")

        if not config.check_toml_file_exists():
            try:
                config._create_toml_from_example()
            except Exception as e:
                logger.warning(f"Could not create config.toml: {e}")

        required_vars = ["paths.output_dir"]
        is_valid, missing = config.validate_required(required_vars)
        if not is_valid:
            console.print_warning(
                "scribe",
                f"Missing required configuration: {', '.join(missing)}",
                stderr=True,
            )
            console.err_console.print(
                "   Please run 'alchemux setup' to repair configuration.\n"
            )
            raise typer.Exit(code=1)

    # Determine output directory (--save-path override, --download-dir, or config default)
    if save_path:
        output_dir = save_path
        console.print_stage("vessel", "output path override", status=save_path)
    elif not no_config:
        output_dir = config.get("paths.output_dir", str(get_default_output_dir()))

    # Classify input as URL, local media file, or invalid.
    from app.core.local_media import (
        LocalMediaError,
        classify_input,
        probe_local_media,
        seal_local_audio,
        seal_local_video,
    )

    input_kind, input_value = classify_input(url)
    if input_kind == "invalid":
        from app.core.fracture_runtime import emit_fracture

        code = emit_fracture(
            stage="scribe",
            message=input_value,
            code="E-USE-INVALID-URL",
        )
        console.err_console.print(input_value)
        raise typer.Exit(code=code)
    if input_kind == "invalid_local":
        from app.core.fracture_runtime import emit_fracture

        code = emit_fracture(
            stage="scribe",
            message=input_value,
            code="E-IN-LOCAL-MEDIA",
        )
        console.err_console.print(input_value)
        raise typer.Exit(code=code)

    is_local_input = input_kind == "local"
    local_probe = None

    # Initial process divider
    console.print_phase_header("⟁ SCRYING")

    if is_local_input:
        with console.stage_status("scribe", "checking local media path..."):
            pass
        console.stage_ok("scribe", "accepted")
        console.stage_ok("scry", "source: local")

        if not media_deps_ok():
            from app.core.fracture_runtime import emit_fracture

            cause = "ffmpeg/ffprobe not found on PATH"
            cmd = detect_ffmpeg_install_command()
            exit_code = emit_fracture(
                stage="distill",
                message=cause,
                code="E-ENV-FFMPEG-MISSING",
                discriminator="missing",
            )
            console.err_console.print(format_missing_ffmpeg_message())
            if cmd:
                logger.error(f"{cause}. Install: {cmd}")
            else:
                logger.error(cause)
            raise typer.Exit(code=exit_code)

        preferred_lang = (
            config.get("media.audio.preferred_language") or "eng"
        ).strip() or "eng"
        try:
            with console.stage_status("profile", "probing local media..."):
                local_probe = probe_local_media(
                    input_value,
                    preferred_language=preferred_lang,
                    audio_track=audio_track_opt,
                )
        except LocalMediaError as local_exc:
            from app.core.fracture_runtime import emit_fracture

            code = emit_fracture(
                stage="scry",
                message=str(local_exc),
                code="E-IN-LOCAL-MEDIA",
            )
            console.err_console.print(str(local_exc))
            raise typer.Exit(code=code)

        source = "local"
        metadata = local_probe.to_metadata_info()
        title = local_probe.title
        duration_disp = (
            f"{local_probe.duration:.1f}s"
            if local_probe.duration is not None
            else "Unknown"
        )
        console.stage_ok("profile", f'title="{title[:50]}"', duration=duration_disp)
        downloader = None
        source_value = str(local_probe.source_path)
    else:
        # Use status spinner for checking
        with console.stage_status("scribe", "checking URL..."):
            pass  # Validation already done above
        console.stage_ok("scribe", "accepted")

        # Detect source
        with console.stage_status("scry", "detecting source..."):
            source = detect_source_type(url)
        console.stage_ok("scry", f"source: {source}")

        # Initialize downloader
        downloader = MediaDownloader(config)

        # Extract metadata with status spinner
        with console.stage_status("profile", "extracting metadata..."):
            metadata = downloader.extract_metadata(url)

        if metadata:
            title = metadata.get("title", "untitled")
            duration = metadata.get("duration_string", "Unknown")
            console.stage_ok("profile", f'title="{title[:50]}"', duration=duration)
        else:
            title = f"{source}_{int(time.time())}"
            console.stage_ok("profile", "partial metadata recovered")
        source_value = url

    # Formats to produce: --video-format -> one video run (only when enabled for this run);
    # --flac -> flac; --audio-format -> that; otherwise use enabled format lists.
    video_enabled_config = config.get_bool("media.video.enabled", default=False)
    video_enabled = video_enabled_config or video
    video_format_config = (config.get("media.video.format", "") or "").strip().lower()
    configured_video_formats = [
        str(v).strip().lower()
        for v in (config.get_list("media.video.enabled_formats") or [])
        if str(v).strip()
    ]
    if not configured_video_formats:
        configured_video_formats = [video_format_config or "mp4"]

    if video_format and video_enabled:
        formats_to_produce = [video_format.lower()]  # one explicit video run
    elif video_format and not video_enabled:
        console.print_warning(
            "vessel",
            "Video download is disabled in config (`media.video.enabled=false`), ignoring --video-format.",
        )
        enabled = config.get_list("media.audio.enabled_formats")
        formats_to_produce = (
            enabled if enabled else [config.get("media.audio.format", "flac")]
        )
    elif flac:
        formats_to_produce = ["flac"]
    elif audio_format:
        formats_to_produce = [audio_format]
    else:
        # Include configured video formats only when explicitly enabled.
        if video_enabled:
            enabled_audio = config.get_list("media.audio.enabled_formats")
            audio_formats = (
                enabled_audio
                if enabled_audio
                else [config.get("media.audio.format", "flac")]
            )
            formats_to_produce = audio_formats + configured_video_formats
        else:
            # Video disabled - only audio formats
            enabled = config.get_list("media.audio.enabled_formats")
            formats_to_produce = (
                enabled if enabled else [config.get("media.audio.format", "flac")]
            )

    logger.debug(f"Formats to produce: {formats_to_produce}")

    # Determine storage destinations from flags (before loop so we know upload_to_* once)
    # If multiple flags are set AND all are configured, save to all indicated places
    # Otherwise, use priority: flags > config.toml storage.destination > fallback
    flags_set = [
        flag for flag, value in [("local", local), ("s3", s3), ("gcp", gcp)] if value
    ]

    if len(flags_set) > 1:
        # Multiple flags set - check if all are configured
        all_configured = True
        if "s3" in flags_set and not config.is_s3_configured():
            all_configured = False
            console.print_warning("evaporate", "S3 not configured, skipping S3 upload")
        if "gcp" in flags_set and not config.is_gcp_configured():
            all_configured = False
            console.print_warning(
                "evaporate", "GCP not configured, skipping GCP upload"
            )

        if all_configured:
            # All flags set and all configured - save to all indicated places
            _upload_to_local = "local" in flags_set
            upload_to_s3 = "s3" in flags_set
            upload_to_gcp = "gcp" in flags_set
            console.console.print(
                f"[dim]Saving to all specified destinations: {', '.join(flags_set)}[/dim]"
            )
        else:
            # Some not configured - use only configured ones
            _upload_to_local = "local" in flags_set  # Local is always available
            upload_to_s3 = "s3" in flags_set and config.is_s3_configured()
            upload_to_gcp = "gcp" in flags_set and config.is_gcp_configured()
    elif len(flags_set) == 1:
        # Single flag set - use that destination
        storage_dest = flags_set[0]
        if storage_dest == "s3" and not config.is_s3_configured():
            fallback = config.get("storage.fallback", "local")
            console.print_warning(
                "evaporate", f"S3 not configured, falling back to: {fallback}"
            )
            storage_dest = fallback if fallback != "error" else "local"
        elif storage_dest == "gcp" and not config.is_gcp_configured():
            fallback = config.get("storage.fallback", "local")
            console.print_warning(
                "evaporate", f"GCP not configured, falling back to: {fallback}"
            )
            storage_dest = fallback if fallback != "error" else "local"

        _upload_to_local = storage_dest == "local"
        upload_to_s3 = storage_dest == "s3"
        upload_to_gcp = storage_dest == "gcp"
    else:
        # No flags set - use config.toml storage.destination
        storage_dest = config.get_storage_destination()

        # Validate destination and check if configured
        if storage_dest == "s3" and not config.is_s3_configured():
            fallback = config.get("storage.fallback", "local")
            console.print_warning(
                "evaporate", f"S3 not configured, falling back to: {fallback}"
            )
            storage_dest = fallback if fallback != "error" else "local"
        elif storage_dest == "gcp" and not config.is_gcp_configured():
            fallback = config.get("storage.fallback", "local")
            console.print_warning(
                "evaporate", f"GCP not configured, falling back to: {fallback}"
            )
            storage_dest = fallback if fallback != "error" else "local"

        _upload_to_local = storage_dest == "local"
        upload_to_s3 = storage_dest == "s3"
        upload_to_gcp = storage_dest == "gcp"

    _keep_local_copy = config.get("storage.keep_local_copy", "false").lower() == "true"

    # GCP/S3 setup once (so uploaders exist for the per-format loop)
    gcp_uploader = None
    if upload_to_gcp:
        console.print_phase_header("⇮ EVAPORATING")
        gcp_uploader = GCPUploader(config)
        if not gcp_uploader.is_configured():
            console.print_warning(
                "evaporate",
                "GCP not configured. Running setup wizard...",
                stderr=True,
            )
            from app.core.setup_wizard import interactive_gcp_setup

            if interactive_gcp_setup(config):
                console.print_success("setup", "GCP configuration complete")
                gcp_uploader = GCPUploader(config)
            else:
                console.print_fracture("setup", "GCP setup failed")
                raise typer.Exit(code=1)
    s3_uploader = None
    if upload_to_s3:
        if not upload_to_gcp:
            console.print_phase_header("⇮ EVAPORATING")
        s3_uploader = S3Uploader(config)
        if not s3_uploader.is_configured():
            console.print_warning(
                "evaporate",
                "S3 not configured. Running setup wizard...",
                stderr=True,
            )
            from app.core.setup_wizard import interactive_s3_setup

            if interactive_s3_setup(config):
                console.print_success("setup", "S3 configuration complete")
                s3_uploader = S3Uploader(config)
            else:
                console.print_fracture("setup", "S3 setup failed")
                raise typer.Exit(code=1)

    seal_items = []  # [(ext, path_or_url), ...] for successful saves only
    fractured_entries = []  # [(ext, cause), ...] for failed saves
    written_this_run: set[Path] = set()
    first_file_path = None
    restrict_filenames = resolve_restrict_filenames(config)
    fallback_stem = "untitled"
    if metadata and metadata.get("id"):
        fallback_stem = sanitize_title_stem(
            f"{source}_{metadata['id']}",
            restricted=True,
            fallback="untitled",
        )
    base_title = sanitize_title_stem(
        title,
        restricted=restrict_filenames,
        fallback=fallback_stem,
    )
    alt_base_title = sanitize_title_stem(
        title,
        restricted=not restrict_filenames,
        fallback=fallback_stem,
    )
    title_display = base_title
    video_formats_set = {f.lower() for f in configured_video_formats}
    if video_enabled and video_format:
        video_formats_set.add(video_format.lower())
    video_ext_map = {
        "mp4": ".mp4",
        "mkv": ".mkv",
        "webm": ".webm",
        "mov": ".mov",
        "avi": ".avi",
        "flv": ".flv",
        "gif": ".gif",
    }
    audio_ext_map = {
        "aac": ".aac",
        "alac": ".m4a",
        "m4a": ".m4a",
        "opus": ".opus",
        "vorbis": ".ogg",
        "wav": ".wav",
    }

    if not media_deps_ok():
        from app.core.fracture_runtime import emit_fracture

        cause = "ffmpeg/ffprobe not found on PATH"
        cmd = detect_ffmpeg_install_command()
        exit_code = emit_fracture(
            stage="distill",
            message=cause,
            code="E-ENV-FFMPEG-MISSING",
            discriminator="missing",
        )
        console.err_console.print(format_missing_ffmpeg_message())
        if cmd:
            logger.error(f"{cause}. Install: {cmd}")
        else:
            logger.error(cause)
        raise typer.Exit(code=exit_code)

    from app.core.local_ai_config import prefs_from_config

    resolved_prefs = prefs_from_config(
        config,
        transcribe_flag=transcribe,
        no_transcribe_flag=no_transcribe,
        no_summarize_flag=no_summarize,
        ephemeral=bool(no_config),
        language_flag=language_opt,
        translate_to_flag=translate_to_opt,
    )
    if resolved_prefs.translate_warning:
        console.print_warning("scry", resolved_prefs.translate_warning)

    info_fmt = resolve_info_file_format(config.get("download.info_file_format") or "md")
    local_ai_completed = False

    if is_local_input and local_probe is not None:
        audio_fmt = (
            "flac"
            if flac
            else (audio_format or config.get("media.audio.format", "flac") or "flac")
        ).lower()
        audio_ext = (
            ".flac" if audio_fmt == "flac" else audio_ext_map.get(audio_fmt, ".mp3")
        )
        titled_dir = get_download_path(output_dir, base_title)
        audio_out_path = titled_dir / f"{base_title}{audio_ext}"
        video_out_path = titled_dir / f"{base_title}.mp4"

        overwrite_flag = overwrite if isinstance(overwrite, bool) else False
        allow_overwrite = (
            overwrite_flag
            or (config.get("FORCE_OVERWRITES", "false") or "false").lower() == "true"
        )
        existing_paths = [
            p
            for p in _existing_output_paths(
                audio_out_path, extra_stems=[alt_base_title]
            )
            if p.resolve() not in written_this_run
        ]
        resume_mode = "fresh"
        existing_sections: dict[str, str] = {}
        existing_media: Optional[Path] = None
        if existing_paths and not allow_overwrite:
            existing_media, existing_comp = _find_existing_seal_and_companion(
                existing_paths, audio_ext, info_fmt
            )
            resume_mode, existing_sections = inspect_seal_state(
                existing_media,
                existing_comp,
                run_transcribe=resolved_prefs.run_transcribe,
                run_summarize=resolved_prefs.run_summarize,
                translate_to=resolved_prefs.translate_to,
            )
            if resume_mode == "complete" or (resume_mode == "fresh" and existing_paths):
                import sys

                from app.cli.prompts import confirm as prompt_confirm

                existing_display = ", ".join(str(p) for p in existing_paths)
                console.print_warning(
                    "vessel", f"Output already exists: {existing_display}"
                )
                interactive = (
                    hasattr(sys.stdin, "isatty")
                    and sys.stdin.isatty()
                    and hasattr(sys.stdout, "isatty")
                    and sys.stdout.isatty()
                )
                if interactive:
                    proceed = prompt_confirm(
                        "File already exists. Continue and overwrite?",
                        default=False,
                    )
                    if proceed is not True:
                        console.console.print(
                            "[dim]Skipped existing output (no overwrite, no transcription/summary).[/dim]"
                        )
                        return
                    allow_overwrite = True
                    resume_mode = "fresh"
                else:
                    console.console.print(
                        "[dim]Non-interactive terminal: skipping existing output "
                        "(pass --overwrite or set FORCE_OVERWRITES=true to overwrite).[/dim]"
                    )
                    return

        file_path: Optional[str] = None
        video_seal_info = ""
        if (
            resume_mode in ("resume_stt", "resume_summary")
            and existing_media is not None
        ):
            file_path = str(existing_media)
            first_file_path = file_path
            console.stage_ok("attune", f"resuming existing seal: {existing_media.name}")
        else:
            titled_dir.mkdir(parents=True, exist_ok=True)
            console.print_phase_header("⚗ DISTILLING")
            try:
                sample_rate_val = int(config.get("media.audio.sample_rate") or 16000)
            except ValueError:
                sample_rate_val = 16000
            try:
                channels_val = int(config.get("media.audio.channels") or 1)
            except ValueError:
                channels_val = 1
            quality_val = config.get("media.audio.quality") or "192k"
            flac_override_val = bool(flac) or (
                (config.get("FLAC_OVERRIDE", "false") or "false").lower() == "true"
            )
            try:
                with console.stage_status(
                    "distill", f"sealing {audio_out_path.name}..."
                ):
                    sealed_audio = seal_local_audio(
                        local_probe.source_path,
                        audio_out_path,
                        audio_stream_index=local_probe.audio_stream_index,
                        audio_format=audio_fmt,
                        sample_rate=sample_rate_val,
                        channels=channels_val,
                        quality=quality_val,
                        flac_override=flac_override_val,
                    )
                file_path = str(sealed_audio)
                first_file_path = file_path
                written_this_run.add(sealed_audio.resolve())
                console.stage_ok("distill", f"sealed {sealed_audio.name}")
            except KeyboardInterrupt:
                terminate_all_active_processes()
                console.err_console.print("\n[dim]Cancelled by user.[/dim]")
                raise typer.Exit(code=130)
            except LocalMediaError as seal_exc:
                from app.core.fracture_runtime import emit_fracture

                cause = _normalize_fracture_cause(str(seal_exc))
                fractured_entries.append((audio_ext.lstrip(".") or audio_fmt, cause))
                emit_fracture(
                    stage="distill",
                    message=str(seal_exc),
                    code="E-KI-FFMPEG-EXIT",
                )
                console.print_fractured_box(fractured_entries)
                raise typer.Exit(code=6)

            if video_enabled:
                if not local_probe.has_video:
                    console.print_warning(
                        "distill",
                        "No video stream found; skipping video and keeping audio seal.",
                    )
                else:
                    try:
                        with console.stage_status(
                            "distill", f"sealing video {video_out_path.name}..."
                        ):
                            video_res = seal_local_video(
                                local_probe.source_path,
                                video_out_path,
                                audio_stream_index=local_probe.audio_stream_index,
                                video_stream_spec=local_probe.primary_video_stream_spec,
                                video_codec=local_probe.primary_video_codec,
                                audio_codec=local_probe.selected_audio_codec,
                            )
                        written_this_run.add(video_res.path.resolve())
                        video_seal_info = video_res.companion_label()
                        if video_res.lossy:
                            console.print_warning(
                                "distill",
                                f"Video normalized to H.264/AAC MP4 (lossy): {video_res.path}",
                            )
                        else:
                            console.stage_ok(
                                "distill",
                                f"video remuxed (lossless): {video_res.path.name}",
                            )
                        seal_items.append(("mp4", str(video_res.path)))
                    except KeyboardInterrupt:
                        terminate_all_active_processes()
                        console.err_console.print(
                            "\n[dim]Cancelled by user. Sealed audio was preserved.[/dim]"
                        )
                        raise typer.Exit(code=130)
                    except LocalMediaError as vid_exc:
                        console.print_warning(
                            "distill",
                            f"Video seal failed (keeping audio seal): {vid_exc}",
                        )

        preserved_video_info = video_seal_info or (
            existing_sections.get("video_seal_info", "")
            if resume_mode in ("resume_stt", "resume_summary")
            else ""
        )
        companion_extra = {
            "source_label": "Source",
            "source_sha256": local_probe.source_sha256,
            "audio_start_offset": f"{local_probe.audio_start_offset:.3f}s",
            "audio_track": local_probe.audio_track_description,
            "video_seal_info": preserved_video_info or None,
        }

        cloud_object_url = (
            existing_sections.get("cloud_object_url") or None
            if resume_mode in ("resume_stt", "resume_summary")
            else None
        )
        this_display = file_path
        companion_written_early = False

        # FR-4: Write metadata companion early before optional upload / STT
        # (including on resume if a prior run died before writing it).
        if file_path and (
            resume_mode == "fresh"
            or (
                resume_mode == "resume_stt"
                and not companion_path_for(file_path, info_fmt).is_file()
            )
        ):
            early_info = maybe_write_companion_info_file(
                config,
                file_path,
                source_value,
                info=metadata,
                cloud_object_url=cloud_object_url,
                **companion_extra,
            )
            if early_info is not None:
                companion_written_early = True
                written_this_run.add(Path(early_info).resolve())

        if resume_mode == "fresh" and upload_to_gcp and gcp_uploader and file_path:
            with console.stage_status("evaporate", "evaporating artifact..."):
                up_ok, up_res = gcp_uploader.upload(
                    file_path, Path(file_path).name, source
                )
            if up_ok:
                console.stage_ok("evaporate", f"transfer complete — {up_res}")
                this_display = up_res
                cloud_object_url = up_res
                maybe_write_companion_info_file(
                    config,
                    file_path,
                    source_value,
                    info=metadata,
                    cloud_object_url=cloud_object_url,
                    **companion_extra,
                )
            else:
                console.print_fracture("evaporate", up_res or "upload failed")
        if resume_mode == "fresh" and upload_to_s3 and s3_uploader and file_path:
            with console.stage_status("evaporate", "evaporating artifact..."):
                up_ok, up_res = s3_uploader.upload(
                    file_path, Path(file_path).name, source
                )
            if up_ok:
                console.stage_ok("evaporate", f"transfer complete — {up_res}")
                if this_display == file_path:
                    this_display = up_res
                if cloud_object_url is None:
                    cloud_object_url = up_res
                maybe_write_companion_info_file(
                    config,
                    file_path,
                    source_value,
                    info=metadata,
                    cloud_object_url=cloud_object_url,
                    **companion_extra,
                )
            else:
                console.print_fracture("evaporate", up_res or "upload failed")

        if file_path:
            _run_local_ai_with_companions(
                console=console,
                config=config,
                file_path=file_path,
                source_value=source_value,
                metadata=metadata,
                cloud_object_url=cloud_object_url,
                prefs=resolved_prefs,
                resume_mode=resume_mode,
                existing_sections=existing_sections,
                companion_extra=companion_extra,
                written_this_run=written_this_run,
                companion_already_written=companion_written_early,
            )

        if this_display:
            seal_items.insert(0, (audio_ext.lstrip(".") or audio_fmt, this_display))
        formats_to_produce = []

    for fmt in formats_to_produce:
        fmt_l = (fmt or "").lower()
        is_video_run = fmt_l in video_formats_set
        base = base_title
        if is_video_run:
            ext = video_ext_map.get((fmt or "").lower(), ".mp4")
        elif (fmt or "").lower() == "flac":
            ext = ".flac"
        else:
            ext = audio_ext_map.get((fmt or "").lower(), ".mp3")
        filename = base + ext
        output_path = get_download_path(output_dir, filename)

        # Duplicate / existing-path guard: resume incomplete seals without
        # re-downloading; prompt (N/y) or skip complete seals unless --overwrite.
        overwrite_flag = overwrite if isinstance(overwrite, bool) else False
        allow_overwrite = (
            overwrite_flag
            or (config.get("FORCE_OVERWRITES", "false") or "false").lower() == "true"
        )
        existing_paths = [
            p
            for p in _existing_output_paths(output_path, extra_stems=[alt_base_title])
            if p.resolve() not in written_this_run
        ]
        resume_mode = "fresh"
        existing_sections: dict[str, str] = {}
        existing_media: Optional[Path] = None
        if existing_paths and not allow_overwrite:
            existing_media, existing_comp = _find_existing_seal_and_companion(
                existing_paths, ext, info_fmt
            )
            resume_mode, existing_sections = inspect_seal_state(
                existing_media,
                existing_comp,
                run_transcribe=resolved_prefs.run_transcribe,
                run_summarize=resolved_prefs.run_summarize,
                translate_to=resolved_prefs.translate_to,
            )
            if resume_mode == "complete" or (resume_mode == "fresh" and existing_paths):
                import sys

                from app.cli.prompts import confirm as prompt_confirm

                existing_display = ", ".join(str(p) for p in existing_paths)
                console.print_warning(
                    "vessel", f"Output already exists: {existing_display}"
                )
                interactive = (
                    hasattr(sys.stdin, "isatty")
                    and sys.stdin.isatty()
                    and hasattr(sys.stdout, "isatty")
                    and sys.stdout.isatty()
                )
                if interactive:
                    proceed = prompt_confirm(
                        "File already exists. Continue and overwrite?",
                        default=False,
                    )
                    if proceed is not True:
                        console.console.print(
                            "[dim]Skipped existing output (no overwrite, no transcription/summary).[/dim]"
                        )
                        continue
                    allow_overwrite = True
                    resume_mode = "fresh"
                else:
                    console.console.print(
                        "[dim]Non-interactive terminal: skipping existing output "
                        "(pass --overwrite or set FORCE_OVERWRITES=true to overwrite).[/dim]"
                    )
                    continue

        if (
            resume_mode in ("resume_stt", "resume_summary")
            and existing_media is not None
        ):
            file_path = str(existing_media)
            if not first_file_path:
                first_file_path = file_path
            console.stage_ok("attune", f"resuming existing seal: {existing_media.name}")
            cloud_object_url = existing_sections.get("cloud_object_url") or None
            if not local_ai_completed:
                _run_local_ai_with_companions(
                    console=console,
                    config=config,
                    file_path=file_path,
                    source_value=source_value,
                    metadata=metadata,
                    cloud_object_url=cloud_object_url,
                    prefs=resolved_prefs,
                    resume_mode=resume_mode,
                    existing_sections=existing_sections,
                    companion_extra={},
                    written_this_run=written_this_run,
                )
                local_ai_completed = True
            seal_items.append((ext.lstrip(".") or fmt or "file", file_path))
            continue

        console.stage_ok("vessel", "ready")

        console.print_phase_header("⚗ DISTILLING")
        with console.stage_status("distill", "distilling..."):
            success, file_path, error_msg = downloader.download(
                url,
                str(output_path.with_suffix("")),
                audio_format=None if is_video_run else fmt,
                video_format=fmt if is_video_run else None,
                flac_flag=(fmt == "flac"),
                video_enabled_override=(video and is_video_run),
                progress_callback=None,
                overwrite=allow_overwrite,
            )
        if not success:
            # If video download failed, try audio-only fallback
            if is_video_run and (
                "403" in (error_msg or "").lower()
                or "video data" in (error_msg or "").lower()
                or "forbidden" in (error_msg or "").lower()
            ):
                logger.warning(
                    f"Video download failed ({error_msg}), attempting audio-only fallback..."
                )
                console.print_warning(
                    "distill",
                    "Video download failed, attempting audio-only extraction...",
                )
                # Try audio-only extraction
                audio_fmt = config.get("media.audio.format", "flac")
                success, file_path, error_msg = downloader.download(
                    url,
                    str(output_path.with_suffix("")),
                    audio_format=audio_fmt,
                    video_format=None,  # Explicitly disable video
                    flac_flag=(audio_fmt.lower() == "flac"),
                    progress_callback=None,
                    overwrite=allow_overwrite,
                )
                if success:
                    # Update extension for audio file
                    ext = audio_ext_map.get(audio_fmt.lower(), ".mp3")
                    filename = base + ext
                    output_path = get_download_path(output_dir, filename)
                    console.console.print(
                        "[green]✓[/green]  Audio extraction succeeded"
                    )
                else:
                    from app.core.fracture_runtime import emit_fracture

                    cause = _normalize_fracture_cause(error_msg)
                    fractured_entries.append((ext.lstrip(".") or fmt or "file", cause))
                    emit_fracture(
                        stage="distill",
                        message=error_msg
                        or "download failed (video and audio fallback)",
                        exc=getattr(downloader, "last_exception", None),
                    )
                    continue
            else:
                from app.core.fracture_runtime import emit_fracture

                cause = _normalize_fracture_cause(error_msg)
                fractured_entries.append((ext.lstrip(".") or fmt or "file", cause))
                emit_fracture(
                    stage="distill",
                    message=error_msg or "download failed",
                    exc=getattr(downloader, "last_exception", None),
                )
                continue

        console.stage_ok("attune", "attunement complete")
        if not first_file_path and file_path:
            first_file_path = file_path
        if file_path:
            written_this_run.add(Path(file_path).resolve())

        early_info_path: Optional[Path] = None
        if file_path:
            console.print_phase_header("⌘ MUXING")
            with console.stage_status("mux", "inscribing metadata..."):
                metadata_success = enrich_sealed_metadata(file_path, url, info=metadata)
            if metadata_success:
                console.stage_ok("mux", "inscription complete")
                logger.debug("Layer-2 metadata enrichment complete")
            else:
                logger.debug(
                    "Layer-2 metadata enrichment incomplete (continuing anyway)"
                )
            # FR-4: Write metadata companion immediately after mux (soft-fail).
            # On multi-format URL runs sharing <stem>.info.<fmt>, skip bare early
            # rewrite when the companion was already written this run or local AI finished.
            early_comp_path = companion_path_for(file_path, info_fmt).resolve()
            if (not local_ai_completed) and (early_comp_path not in written_this_run):
                early_info_path = maybe_write_companion_info_file(
                    config,
                    file_path,
                    source_value,
                    info=metadata,
                )
                if early_info_path is not None:
                    written_this_run.add(Path(early_info_path).resolve())

        def _update_companion_cloud_url(target_path: str, obj_url: str) -> None:
            comp = companion_path_for(target_path, info_fmt)
            existing = read_companion_sections(comp) if comp.is_file() else {}
            is_translated = bool(
                (getattr(resolved_prefs, "translate_to", "") or "").strip()
                or (existing.get("translated_from") or "").strip()
            )
            sidecars = (
                None
                if is_translated
                else (_existing_sidecar_paths(Path(target_path)) or None)
            )
            written = maybe_write_companion_info_file(
                config,
                target_path,
                source_value,
                info=metadata,
                cloud_object_url=obj_url,
                summary=existing.get("summary") or None,
                transcript=existing.get("transcript") or None,
                translated_from=existing.get("translated_from") or None,
                sidecar_paths=sidecars,
            )
            if written is not None:
                written_this_run.add(Path(written).resolve())

        this_display = None
        cloud_object_url: Optional[str] = None
        if upload_to_gcp and gcp_uploader and file_path:
            with console.stage_status("evaporate", "evaporating artifact..."):
                up_ok, up_res = gcp_uploader.upload(
                    file_path, Path(file_path).name, source
                )
            if up_ok:
                console.stage_ok("evaporate", f"transfer complete — {up_res}")
                this_display = up_res
                cloud_object_url = up_res
                _update_companion_cloud_url(file_path, cloud_object_url)
            else:
                console.print_fracture("evaporate", up_res or "upload failed")
                this_display = file_path
        if upload_to_s3 and s3_uploader and file_path:
            with console.stage_status("evaporate", "evaporating artifact..."):
                up_ok, up_res = s3_uploader.upload(
                    file_path, Path(file_path).name, source
                )
            if up_ok:
                console.stage_ok("evaporate", f"transfer complete — {up_res}")
                if this_display is None:
                    this_display = up_res
                if cloud_object_url is None:
                    cloud_object_url = up_res
                _update_companion_cloud_url(file_path, cloud_object_url)
            else:
                console.print_fracture("evaporate", up_res or "upload failed")
                if this_display is None:
                    this_display = file_path
        if this_display is None and file_path:
            this_display = file_path

        # Run local AI on the sealed audio artifact (or single output) and rewrite companion.
        if (
            file_path
            and (not local_ai_completed)
            and (not is_video_run or len(formats_to_produce) == 1)
        ):
            _run_local_ai_with_companions(
                console=console,
                config=config,
                file_path=file_path,
                source_value=source_value,
                metadata=metadata,
                cloud_object_url=cloud_object_url,
                prefs=resolved_prefs,
                resume_mode="fresh",
                existing_sections={},
                companion_extra={},
                written_this_run=written_this_run,
                companion_already_written=(early_info_path is not None),
            )
            local_ai_completed = True

        if this_display:
            seal_items.append((ext.lstrip(".") or fmt or "file", this_display))

    console.stage_ok("purge", "chamber clear")

    # Seal: title (no ext) + items; FRACTURED box for failed saves
    if seal_items:
        console.print_seal(title_base=title_display, items=seal_items)
    if fractured_entries:
        console.print_fractured_box(fractured_entries)
    if fractured_entries and not seal_items:
        from app.core.fracture_registry import (
            CLASS_EXIT,
            classify_exception,
            classify_failure,
            get_spec,
        )

        last_exc = getattr(downloader, "last_exception", None)
        if last_exc is not None:
            code = classify_exception(last_exc).code
        else:
            code, _ = classify_failure(fractured_entries[0][1])
        raise typer.Exit(code=CLASS_EXIT[get_spec(code).fracture_class])
    if seal_items:
        from app.core.fracture_runtime import clear_repeat_state

        clear_repeat_state()

    # Auto-open folder if enabled
    auto_open_str = config.get("ui.auto_open") or config.get("AUTO_OPEN", "false")
    auto_open = (
        auto_open_str.lower() == "true"
        if isinstance(auto_open_str, str)
        else bool(auto_open_str)
    )
    path_for_open = first_file_path or (seal_items[0][1] if seal_items else None)
    if auto_open and path_for_open and os.path.exists(path_for_open):
        folder_path = Path(path_for_open).parent
        success = open_folder(folder_path)
        if not success:
            from app.core.fracture_registry import get_spec

            spec = get_spec("E-ENV-OPEN-FOLDER")
            logger.warning(
                f"{spec.code}: {spec.cause} {spec.next_action} Path: {folder_path}"
            )
            console.err_console.print(f"{spec.code}: {spec.cause} Path: {folder_path}")
