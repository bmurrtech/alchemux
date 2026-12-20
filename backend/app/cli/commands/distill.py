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
    sanitize_filename,
    detect_source_type,
    open_folder,
)
from app.utils.info_file import maybe_write_companion_info_file
from app.utils.metadata import enrich_sealed_metadata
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

    # Initialize console: arcane_terms from config (product.arcane_terms) then env fallback
    arcane_terms_str = (
        config.get("product.arcane_terms") or config.get("ARCANE_TERMS") or "true"
    ).lower()
    arcane_terms = arcane_terms_str in ("1", "true", "yes")
    console = ArcaneConsole(plain=plain, arcane_terms=arcane_terms)

    # Set up logging with RichHandler (pass console for clean output)
    if debug:
        os.environ["LOG_LEVEL"] = "debug"
        os.environ["ALCHEMUX_DEBUG"] = "true"

    # Initialize logger with console for RichHandler (suppresses logs in default mode)
    global logger
    logger = setup_logger(__name__, console=console.console, verbose=debug)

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
            console.err_console.print(
                f"⚠️  Missing required configuration: {', '.join(missing)}"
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

    # Validate URL
    if not is_valid_url(url):
        from app.core.fracture_runtime import emit_fracture

        code = emit_fracture(
            stage="scribe",
            message="invalid URL format",
            code="E-USE-INVALID-URL",
        )
        raise typer.Exit(code=code)

    # Initial process divider
    console.print_phase_header("⟁ SCRYING")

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
        console.console.print(
            "[yellow]⚠[/yellow]  Video download is disabled in config (`media.video.enabled=false`), ignoring --video-format."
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
            console.console.print(
                "[yellow]⚠[/yellow]  S3 not configured, skipping S3 upload"
            )
        if "gcp" in flags_set and not config.is_gcp_configured():
            all_configured = False
            console.console.print(
                "[yellow]⚠[/yellow]  GCP not configured, skipping GCP upload"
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
            console.console.print(
                f"[yellow]⚠[/yellow]  S3 not configured, falling back to: {fallback}"
            )
            storage_dest = fallback if fallback != "error" else "local"
        elif storage_dest == "gcp" and not config.is_gcp_configured():
            fallback = config.get("storage.fallback", "local")
            console.console.print(
                f"[yellow]⚠[/yellow]  GCP not configured, falling back to: {fallback}"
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
            console.console.print(
                f"[yellow]⚠[/yellow]  S3 not configured, falling back to: {fallback}"
            )
            storage_dest = fallback if fallback != "error" else "local"
        elif storage_dest == "gcp" and not config.is_gcp_configured():
            fallback = config.get("storage.fallback", "local")
            console.console.print(
                f"[yellow]⚠[/yellow]  GCP not configured, falling back to: {fallback}"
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
            console.err_console.print("⚠️  GCP not configured. Running setup wizard...")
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
            console.err_console.print("⚠️  S3 not configured. Running setup wizard...")
            from app.core.setup_wizard import interactive_s3_setup

            if interactive_s3_setup(config):
                console.print_success("setup", "S3 configuration complete")
                s3_uploader = S3Uploader(config)
            else:
                console.print_fracture("setup", "S3 setup failed")
                raise typer.Exit(code=1)

    seal_items = []  # [(ext, path_or_url), ...] for successful saves only
    fractured_entries = []  # [(ext, cause), ...] for failed saves
    first_file_path = None
    base_title = os.path.splitext(sanitize_filename(title))[0]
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

        with console.stage_status("vessel", f"preparing {filename}..."):
            pass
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
                console.console.print(
                    "[yellow]⚠[/yellow]  Video download failed, attempting audio-only extraction..."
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

        with console.stage_status("attune", "locating output..."):
            pass
        console.stage_ok("attune", "attunement complete")
        if not first_file_path and file_path:
            first_file_path = file_path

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
            else:
                console.print_fracture("evaporate", up_res or "upload failed")
                if this_display is None:
                    this_display = file_path
        if this_display is None and file_path:
            this_display = file_path

        # Companion info file (ADR 0008 / FR-10): after evaporate so cloud URL
        # can be included; soft-fail; seal success is the pass metric.
        if file_path:
            info_path = maybe_write_companion_info_file(
                config,
                file_path,
                url,
                info=metadata,
                cloud_object_url=cloud_object_url,
            )
            if info_path is None:
                logger.debug(
                    "Companion info file skipped or incomplete (continuing anyway)"
                )
            else:
                logger.debug(f"Companion info file written: {info_path}")

        if this_display:
            seal_items.append((ext.lstrip(".") or fmt or "file", this_display))

    with console.stage_status("purge", "purging residues..."):
        pass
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
