"""
Invoke command - Orchestrates the full pipeline: scribe → scry → profile → distill → mux → seal.
"""

import os
from typing import Optional

import typer

from app.cli.commands.distill import distill


def invoke(
    url: str = typer.Argument(..., help="Source URL or local media path to transmute"),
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
    verbose: bool = typer.Option(False, "--verbose", help="Enable verbose logging"),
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
    Invoke the full transmutation ritual.

    This rite orchestrates the complete pipeline: scribing, scrying, profiling,
    distillation, muxing, and sealing. It is the primary invocation for transforming
    a source URL into a purified media vessel.
    """
    # Set logging override for this run
    if debug:
        os.environ["LOG_LEVEL"] = "debug"
        os.environ["ALCHEMUX_DEBUG"] = "true"
    elif verbose:
        os.environ["LOG_LEVEL"] = "verbose"
        os.environ["VERBOSE"] = "true"

    # Invoke distill which handles the full pipeline
    distill(
        url=url,
        audio_format=audio_format,
        video_format=video_format,
        flac=flac,
        video=video,
        save_path=save_path,
        local=local,
        s3=s3,
        gcp=gcp,
        debug=debug,
        plain=plain,
        no_config=no_config,
        download_dir_override=download_dir_override,
        transcribe=transcribe,
        no_transcribe=no_transcribe,
        no_summarize=no_summarize,
        overwrite=overwrite,
        language=language if isinstance(language, str) else None,
        translate_to=translate_to if isinstance(translate_to, str) else None,
        audio_track=audio_track
        if isinstance(audio_track, int) and not isinstance(audio_track, bool)
        else None,
    )
