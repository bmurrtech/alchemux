"""
Doctor command - Run configuration diagnostics and guided repairs.

Standalone command for diagnosing and fixing configuration issues.
"""

import os
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel

from app.cli.output import ArcaneConsole
from app.cli.prompts import confirm, checkbox, filepath
from app.core.config_manager import (
    ConfigManager,
    get_default_output_dir,
    get_user_config_dir,
    write_config_pointer,
)
from app.utils.file_utils import validate_output_path as validate_path
from app.core.toml_config import read_toml
from app.utils.deps import (
    check_media_deps,
    INSTALL_FFMPEG_URL,
    detect_ffmpeg_install_command,
)

console = Console()

POINTER_REPAIR_OS = "fix_pointer_os"
POINTER_REPAIR_CUSTOM = "fix_pointer_custom"
POINTER_REPAIR_CURRENT = "fix_pointer_current"
POINTER_REPAIR_IDS = {
    POINTER_REPAIR_OS,
    POINTER_REPAIR_CUSTOM,
    POINTER_REPAIR_CURRENT,
}


def pointer_repair_options() -> list[tuple[str, str]]:
    """Pointer repair choices: OS config dir (default), custom path, current dir."""
    os_dir = get_user_config_dir()
    return [
        (
            POINTER_REPAIR_OS,
            f"Update pointer to OS config directory [{os_dir}]",
        ),
        (
            POINTER_REPAIR_CUSTOM,
            "Update pointer to a custom directory",
        ),
        (
            POINTER_REPAIR_CURRENT,
            "Update pointer to current config directory",
        ),
    ]


def default_repair_selection(repair_options: list) -> list[str]:
    """Preselect repairs, leaving non-default pointer choices unchecked."""
    skip = {POINTER_REPAIR_CUSTOM, POINTER_REPAIR_CURRENT}
    return [opt_id for opt_id, _ in repair_options if opt_id not in skip]


def resolve_pointer_repair_target(
    selected_repairs: list, config: ConfigManager
) -> Path | None:
    """Pick one pointer target. Custom path wins, then OS dir, then current dir."""
    selected = set(selected_repairs)
    if POINTER_REPAIR_CUSTOM in selected:
        entered = filepath(
            message="Enter config directory for the pointer",
            default=str(get_user_config_dir()),
            only_directories=True,
            mandatory=False,
        )
        if not entered or not str(entered).strip():
            console.print("[yellow]No custom pointer path entered.[/yellow]")
            return None
        is_valid, error = validate_path(str(entered))
        if not is_valid:
            console.print(f"[red]✗[/red] {error}")
            return None
        target = Path(os.path.abspath(os.path.expanduser(str(entered).strip())))
        if not target.exists():
            if confirm(f"Create directory {target}?", default=True) is not True:
                console.print("[yellow]Pointer repair cancelled.[/yellow]")
                return None
            target.mkdir(parents=True, exist_ok=True)
        return target
    if POINTER_REPAIR_OS in selected:
        return get_user_config_dir()
    if POINTER_REPAIR_CURRENT in selected:
        return config.env_path.parent
    return None


def _run_repair_menu(config: ConfigManager, repair_options: list, issues: list) -> None:
    """
    Run interactive repair menu.

    Args:
        config: ConfigManager instance
        repair_options: List of (repair_id, description) tuples
        issues: List of (issue_id, message) tuples
    """
    if not repair_options:
        console.print("[dim]No repairs available.[/dim]")
        return

    console.print()
    console.print("[bold]Available Repairs:[/bold]")

    # Present repair options as checkbox list
    selected_repairs = checkbox(
        message="Select repairs to apply:",
        choices=[(opt_id, desc) for opt_id, desc in repair_options],
        default_selected=default_repair_selection(repair_options),
    )

    if not selected_repairs:
        console.print("[yellow]No repairs selected.[/yellow]")
        return

    # Create backup before repairs
    console.print()
    console.print("[dim]Creating backup before repairs...[/dim]")
    backup_path = config.create_backup()
    if backup_path:
        console.print(f"[green]✓[/green] Backup created: {backup_path}")
    else:
        console.print(
            "[yellow]![/yellow]  Could not create backup, proceeding anyway..."
        )

    # Apply selected repairs
    repair_success = True
    pointer_target = resolve_pointer_repair_target(selected_repairs, config)
    if any(repair_id in POINTER_REPAIR_IDS for repair_id in selected_repairs):
        if pointer_target is None:
            repair_success = False
        else:
            try:
                write_config_pointer(pointer_target)
                console.print(
                    f"[green]✓[/green] Updated pointer file to {pointer_target}"
                )
            except Exception as e:
                console.print(f"[red]✗[/red] Repair 'fix_pointer' failed: {e}")
                repair_success = False

    # Ensure repairs execute in safe order: migrate config -> upgrade runtime -> download assets -> purge unused.
    _repair_order = {
        "migrate_stt_model": 8,
        "migrate_summary_model": 10,
        "upgrade_audiocpp_runtime": 15,
        "repair_local_ai": 20,
        "purge_legacy_llama_runtime": 85,
        "purge_unused_models": 90,
    }
    ordered_repairs = sorted(
        selected_repairs, key=lambda rid: _repair_order.get(rid, 50)
    )

    for repair_id in ordered_repairs:
        if repair_id in POINTER_REPAIR_IDS:
            continue
        try:
            if repair_id == "create_config_dir":
                config_dir = config.env_path.parent
                config_dir.mkdir(parents=True, exist_ok=True)
                console.print(
                    f"[green]✓[/green] Created config directory: {config_dir}"
                )

            elif repair_id == "recreate_toml":
                config._create_toml_from_example()
                console.print("[green]✓[/green] Recreated config.toml from example")

            elif repair_id == "restore_toml":
                if config.has_backup():
                    if config.restore_from_backup():
                        console.print(
                            "[green]✓[/green] Restored config.toml from backup"
                        )
                    else:
                        console.print("[red]✗[/red] Restore from backup failed")
                        repair_success = False
                else:
                    console.print("[yellow]![/yellow]  No backup available for restore")

            elif repair_id == "fix_output_path":
                default_path = str(get_default_output_dir())
                config.set("paths.output_dir", default_path)
                console.print(
                    f"[green]✓[/green] Set output directory to default: {default_path}"
                )

            elif repair_id == "migrate_stt_model":
                from app.core.local_ai_config import DEFAULT_STT_MODEL
                from app.core.model_registry import normalize_model_id

                raw_stt = config.get("local_ai.stt_model") or DEFAULT_STT_MODEL
                target_stt = normalize_model_id(raw_stt)
                config.set("local_ai.stt_model", target_stt)
                console.print(
                    f"[green]✓[/green] Updated local_ai.stt_model: "
                    f"{raw_stt} -> {target_stt}"
                )

            elif repair_id == "migrate_summary_model":
                from app.core.local_ai_config import DEFAULT_SUMMARY_MODEL
                from app.core.model_registry import normalize_model_id

                raw_sum = config.get("local_ai.summary_model") or DEFAULT_SUMMARY_MODEL
                target_sum = normalize_model_id(raw_sum)
                config.set("local_ai.summary_model", target_sum)
                console.print(
                    f"[green]✓[/green] Updated local_ai.summary_model: "
                    f"{raw_sum} -> {target_sum}"
                )

            elif repair_id == "upgrade_audiocpp_runtime":
                from app.core.hardware import probe_hardware_preinstall
                from app.core.local_ai_config import (
                    DEFAULT_HARDWARE,
                    default_local_ai_root_dir,
                )
                from app.core.runtime_manager import (
                    preferred_backend_for_hardware,
                    upgrade_runtime_binary,
                )

                hw = probe_hardware_preinstall(
                    config.get("local_ai.hardware") or DEFAULT_HARDWARE
                )
                backend = preferred_backend_for_hardware(hw.backend)
                binary = upgrade_runtime_binary(
                    default_local_ai_root_dir(),
                    "audiocpp",
                    backend=backend,
                )
                console.print(f"[green]✓[/green] Upgraded audio.cpp runtime: {binary}")

            elif repair_id == "repair_local_ai":
                from app.core.local_ai_config import (
                    DEFAULT_HARDWARE,
                    DEFAULT_STT_MODEL,
                    DEFAULT_SUMMARY_MODEL,
                )
                from app.core.model_registry import normalize_model_id
                from app.core.setup_wizard import _download_selected_local_ai_assets

                stt_model = normalize_model_id(
                    config.get("local_ai.stt_model") or DEFAULT_STT_MODEL
                )
                auto_sum = config.get_bool("local_ai.auto_summarize", default=False)
                diarize = config.get_bool("local_ai.diarize", default=True)
                hardware = config.get("local_ai.hardware") or DEFAULT_HARDWARE
                summary_model = (
                    normalize_model_id(
                        config.get("local_ai.summary_model") or DEFAULT_SUMMARY_MODEL
                    )
                    if auto_sum
                    else ""
                )
                ok = _download_selected_local_ai_assets(
                    stt_model=stt_model,
                    summary_model=summary_model,
                    diarize=diarize,
                    hardware=hardware,
                    custom_store=(config.get("local_ai.model_store") or "").strip(),
                )
                if not ok:
                    repair_success = False

            elif repair_id == "purge_legacy_llama_runtime":
                _prompt_and_purge_legacy_llama_runtime(config)

            elif repair_id == "purge_unused_models":
                _prompt_and_purge_unused_models(config)

            else:
                console.print(f"[yellow]![/yellow]  Unknown repair: {repair_id}")

        except Exception as e:
            console.print(f"[red]✗[/red] Repair '{repair_id}' failed: {e}")
            repair_success = False

    # If repairs failed, offer restore
    if not repair_success and backup_path:
        console.print()
        restore = confirm("Some repairs failed. Restore from backup?", default=True)
        if restore:
            if config.restore_from_backup():
                console.print("[green]✓[/green] Configuration restored from backup")
            else:
                console.print("[red]✗[/red] Restore failed")


def _active_model_filenames(config: ConfigManager) -> list[str]:
    """Return active filenames in Alchemux's models dir (excludes unused diarizer)."""
    from app.core.local_ai_config import (
        DEFAULT_DIARIZER_MODEL,
        DEFAULT_STT_MODEL,
        DEFAULT_SUMMARY_MODEL,
        DEFAULT_VAD_MODEL,
    )
    from app.core.model_registry import get_model, is_30b_stt_model, normalize_model_id

    stt_id = normalize_model_id(config.get("local_ai.stt_model") or DEFAULT_STT_MODEL)
    sum_id = normalize_model_id(
        config.get("local_ai.summary_model") or DEFAULT_SUMMARY_MODEL
    )
    diarize = config.get_bool("local_ai.diarize", default=True)
    stt_spec = get_model(stt_id)
    sum_spec = get_model(sum_id)
    vad_spec = get_model(DEFAULT_VAD_MODEL)
    keep = [stt_spec["filename"], sum_spec["filename"], vad_spec["filename"]]
    for sc in stt_spec.get("sidecars") or []:
        keep.append(sc["filename"])
    if diarize and not is_30b_stt_model(stt_id):
        keep.append(get_model(DEFAULT_DIARIZER_MODEL)["filename"])
    return keep


def _detect_unused_local_ai_models(
    config: ConfigManager,
) -> tuple[Path, list[Path], int, bool]:
    """Return ``(models_dir, unused_files, total_bytes, active_models_ready)``."""
    from app.core.local_ai_config import (
        DEFAULT_STT_MODEL,
        DEFAULT_SUMMARY_MODEL,
        default_models_dir,
    )
    from app.core.model_registry import get_model, normalize_model_id
    from app.core.model_store import find_unused_models, resolve_model_file

    models_dir = default_models_dir()
    custom_store = (config.get("local_ai.model_store") or "").strip()
    auto_stt = config.get_bool("local_ai.auto_transcribe", default=False)
    auto_sum = auto_stt and config.get_bool("local_ai.auto_summarize", default=False)
    stt_id = normalize_model_id(config.get("local_ai.stt_model") or DEFAULT_STT_MODEL)
    sum_id = normalize_model_id(
        config.get("local_ai.summary_model") or DEFAULT_SUMMARY_MODEL
    )
    stt_spec = get_model(stt_id)
    sum_spec = get_model(sum_id)

    unused = find_unused_models(
        models_dir,
        active_filenames=_active_model_filenames(config),
    )
    total_bytes = sum(p.stat().st_size for p in unused if p.is_file())

    stt_ready = (
        resolve_model_file(
            filename=stt_spec["filename"],
            expected_size=int(stt_spec.get("size") or 0),
            expected_sha256=str(stt_spec.get("sha256") or ""),
            models_dir=models_dir,
            custom_store=custom_store or None,
        )
        is not None
    )
    sum_ready = (
        resolve_model_file(
            filename=sum_spec["filename"],
            expected_size=int(sum_spec.get("size") or 0),
            expected_sha256=str(sum_spec.get("sha256") or ""),
            models_dir=models_dir,
            custom_store=custom_store or None,
        )
        is not None
    )
    active_ready = (not auto_stt or stt_ready) and (not auto_sum or sum_ready)
    return models_dir, unused, total_bytes, active_ready


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            try:
                total += child.stat().st_size
            except OSError:
                pass
    return total


def _prompt_and_purge_legacy_llama_runtime(config: ConfigManager) -> int:
    """Interactively confirm and delete leftover ``<app_data>/runtimes/llama``."""
    if config.get_bool("product.dev_mode", default=False):
        console.print(
            "[dim]Dev mode enabled: keeping legacy runtimes/llama directory.[/dim]"
        )
        return 0
    import shutil

    from app.core.local_ai_config import default_local_ai_root_dir, format_byte_size
    from app.core.runtime_manager import find_legacy_llama_runtime_dir

    legacy_dir = find_legacy_llama_runtime_dir(default_local_ai_root_dir())
    if legacy_dir is None:
        return 0
    size_bytes = _dir_size_bytes(legacy_dir)
    answer = confirm(
        f"Remove unused legacy llama.cpp directory {legacy_dir} "
        f"({format_byte_size(size_bytes)})?",
        default=True,
    )
    if answer is not True:
        console.print("[dim]Kept legacy runtimes/llama directory.[/dim]")
        return 0
    shutil.rmtree(legacy_dir, ignore_errors=True)
    console.print(
        f"[green]✓[/green] Removed legacy runtimes/llama directory "
        f"({format_byte_size(size_bytes)} reclaimed)"
    )
    return size_bytes


def _prompt_and_purge_unused_models(config: ConfigManager) -> int:
    """Interactively confirm (Y/n) and delete unused weights from Alchemux models dir."""
    if config.get_bool("product.dev_mode", default=False):
        console.print("[dim]Dev mode enabled: skipping unused model purge.[/dim]")
        return 0
    from app.core.local_ai_config import format_byte_size
    from app.core.model_store import purge_unused_models

    models_dir, unused, total_bytes, active_ready = _detect_unused_local_ai_models(
        config
    )
    if not unused:
        return 0

    if not active_ready:
        console.print(
            "[yellow]![/yellow]  Selected active model(s) are not yet downloaded."
        )
    console.print(f"[bold]Unused model file(s) in {models_dir}:[/bold]")
    for path in unused:
        size_label = format_byte_size(path.stat().st_size)
        console.print(f"  [dim]-[/dim] {path.name} ({size_label})")
    answer = confirm(
        f"Remove {len(unused)} unused model file(s) "
        f"({format_byte_size(total_bytes)})?",
        default=True,
    )
    if answer is not True:
        console.print("[dim]Kept unused model file(s).[/dim]")
        return 0
    deleted, reclaimed = purge_unused_models(unused, allowed_root=models_dir)
    if deleted:
        console.print(
            f"[green]✓[/green] Removed {len(deleted)} unused model file(s) "
            f"({format_byte_size(reclaimed)} reclaimed)"
        )
    return len(deleted)


def doctor(
    plain: bool = typer.Option(False, "--plain", help="Disable colors and animations"),
) -> None:
    """
    Run diagnostics on configuration and offer guided repairs.

    Checks for common issues like missing files, invalid TOML, and missing credentials.
    If issues are found, offers interactive repair options with automatic backup.
    """
    config = ConfigManager()
    issues = []
    repair_options = []

    # Initialize console
    arcane_terms_str = config.get("product.arcane_terms") or os.getenv(
        "ARCANE_TERMS", "true"
    )
    arcane_terms = arcane_terms_str.lower() in ("1", "true", "yes")
    _arcane_console = ArcaneConsole(plain=plain, arcane_terms=arcane_terms)

    console.print(Panel("[bold]Configuration Diagnostics[/bold]", border_style="cyan"))
    console.print()

    from app.core.summary_prompt import restore_summary_prompt

    restored_prompt = restore_summary_prompt(config)
    if restored_prompt is not None:
        console.print(f"[green]✓[/green] Restored summary prompt: {restored_prompt}")

    # Check config directory
    config_dir = config.env_path.parent
    if config_dir.exists():
        console.print(f"[green]>[/green] Config directory exists: {config_dir}")
    else:
        console.print(f"[red]x[/red] Config directory missing: {config_dir}")
        issues.append(("config_dir_missing", "Config directory does not exist"))
        repair_options.append(("create_config_dir", "Create config directory"))

    # Check config.toml
    _toml_valid = False
    _toml_corrupted = False
    if config.toml_path.exists():
        try:
            toml_data = read_toml(config.toml_path)
            if toml_data:
                console.print("[green]>[/green] config.toml exists and valid")
                _toml_valid = True
            else:
                console.print("[yellow]![/yellow] config.toml is empty")
                issues.append(("toml_empty", "config.toml is empty"))
                repair_options.append(
                    ("recreate_toml", "Recreate config.toml from example")
                )
        except Exception as e:
            console.print(f"[red]x[/red] config.toml parse error: {e}")
            issues.append(("toml_invalid", f"config.toml invalid: {e}"))
            repair_options.append(
                ("recreate_toml", "Recreate config.toml from example")
            )
            repair_options.append(("restore_toml", "Restore config.toml from backup"))
            _toml_corrupted = True
    else:
        console.print(f"[red]x[/red] config.toml missing: {config.toml_path}")
        issues.append(("toml_missing", "config.toml does not exist"))
        repair_options.append(("recreate_toml", "Create config.toml from example"))

    # Check .env
    if config.env_path.exists():
        console.print("[green]>[/green] .env exists")
    else:
        console.print("[yellow]![/yellow] .env missing (may be created on first use)")

    # Check output directory
    output_dir = config.get("paths.output_dir", str(get_default_output_dir()))
    output_path = Path(output_dir)
    _output_writable = False
    if output_path.exists():
        if os.access(output_path, os.W_OK):
            console.print(f"[green]>[/green] Output directory writable: {output_dir}")
            _output_writable = True
        else:
            console.print(f"[red]x[/red] Output directory not writable: {output_dir}")
            issues.append(
                ("output_not_writable", f"Output directory not writable: {output_dir}")
            )
            repair_options.append(
                ("fix_output_path", "Set output directory to default")
            )
    else:
        try:
            parent = output_path.parent
            if parent.exists() and os.access(parent, os.W_OK):
                console.print(
                    f"[yellow]![/yellow] Output directory does not exist (will be created): {output_dir}"
                )
            else:
                console.print(
                    f"[red]x[/red] Output directory parent not writable: {output_dir}"
                )
                issues.append(
                    (
                        "output_parent_not_writable",
                        f"Output directory parent not writable: {output_dir}",
                    )
                )
                repair_options.append(
                    ("fix_output_path", "Set output directory to default")
                )
        except Exception:
            console.print(f"[red]x[/red] Invalid output directory path: {output_dir}")
            issues.append(
                ("output_invalid", f"Invalid output directory path: {output_dir}")
            )
            repair_options.append(
                ("fix_output_path", "Set output directory to default")
            )

    # Check pointer file
    from app.core.config_manager import get_pointer_file_path

    pointer_file = get_pointer_file_path()
    if pointer_file.exists():
        pointer_target = pointer_file.read_text().strip()
        if Path(pointer_target).exists():
            console.print(f"[green]>[/green] Pointer file valid: {pointer_target}")
        else:
            console.print(
                f"[yellow]![/yellow] Pointer file target missing: {pointer_target}"
            )
            issues.append(
                (
                    "pointer_invalid",
                    f"Pointer file points to non-existent directory: {pointer_target}",
                )
            )
            repair_options.extend(pointer_repair_options())
    else:
        console.print("[dim]-[/dim] No pointer file (using default config location)")

    # FFmpeg / ffprobe (required for conversion)
    console.print()
    console.print("[bold]Media dependencies[/bold]")
    ffmpeg_st, ffprobe_st = check_media_deps()
    if ffmpeg_st.found:
        console.print(f"[green]>[/green] ffmpeg: {ffmpeg_st.path}")
    else:
        console.print("[red]x[/red] ffmpeg not found on PATH")
        issues.append(("ffmpeg_missing", "ffmpeg not found on PATH"))
    if ffprobe_st.found:
        console.print(f"[green]>[/green] ffprobe: {ffprobe_st.path}")
    else:
        console.print("[red]x[/red] ffprobe not found on PATH")
        issues.append(("ffprobe_missing", "ffprobe not found on PATH"))
    if not ffmpeg_st.found or not ffprobe_st.found:
        cmd = detect_ffmpeg_install_command()
        if cmd:
            console.print(f"[dim]  Install: {cmd}[/dim]")
        console.print(f"[dim]  Guide: {INSTALL_FFMPEG_URL}[/dim]")
    else:
        from app.utils.deps import check_ffmpeg_version_advisory

        ffmpeg_advisory = check_ffmpeg_version_advisory()
        if ffmpeg_advisory:
            console.print(f"[yellow]![/yellow] {ffmpeg_advisory}")

    unused_models: list[Path] = []
    unused_bytes = 0
    legacy_llama_dir: Optional[Path] = None
    dev_mode = config.get_bool("product.dev_mode", default=False)
    console.print()
    console.print("[bold]Local AI[/bold]")
    try:
        from app.core.hardware import (
            format_hardware_line,
            pick_tier,
            probe_hardware_preinstall,
        )
        from app.core.local_ai_config import (
            DEFAULT_DIARIZER_MODEL,
            DEFAULT_HARDWARE,
            DEFAULT_SPEAKER_MODE,
            DEFAULT_STT_MODEL,
            DEFAULT_SUMMARY_MODEL,
            DEFAULT_VAD_MODEL,
            default_local_ai_root_dir,
            default_models_dir,
            default_runtimes_dir,
            format_byte_size,
            resolved_model_store,
        )
        from app.core.model_registry import (
            get_model,
            is_30b_stt_model,
            normalize_model_id,
        )
        from app.core.model_store import find_unused_models, resolve_model_file
        from app.core.runtime_manager import (
            INSTALL_LLAMA_URL,
            describe_runtime_status,
            detect_llama_install_command,
            detect_llama_upgrade_command,
            find_bundled_silero_vad,
            find_legacy_llama_runtime_dir,
            preferred_backend_for_hardware,
        )

        rt_root = default_local_ai_root_dir()
        models_dir = default_models_dir()
        custom_store = (config.get("local_ai.model_store") or "").strip()
        auto_stt = config.get_bool("local_ai.auto_transcribe", default=False)
        auto_sum = auto_stt and config.get_bool(
            "local_ai.auto_summarize", default=False
        )
        diarize = config.get_bool("local_ai.diarize", default=True)
        speaker_mode = config.get("local_ai.speaker_mode") or DEFAULT_SPEAKER_MODE
        hw_pref = config.get("local_ai.hardware") or DEFAULT_HARDWARE
        raw_stt_id = config.get("local_ai.stt_model") or DEFAULT_STT_MODEL
        stt_id = normalize_model_id(raw_stt_id)
        raw_sum_id = config.get("local_ai.summary_model") or DEFAULT_SUMMARY_MODEL
        sum_id = normalize_model_id(raw_sum_id)
        hw = probe_hardware_preinstall(hw_pref)
        backend = preferred_backend_for_hardware(hw.backend)
        spec_30b = get_model("nemotron-3.5-transcribe-30b")
        tier = pick_tier(
            hw,
            decoder_bytes=int(spec_30b.get("size") or 0),
            encoder_bytes=sum(
                int(sc.get("size") or 0) for sc in spec_30b.get("sidecars") or []
            ),
        )

        console.print(
            f"[green]>[/green] hardware: {format_hardware_line(hw)} (tier {tier})"
        )
        if is_30b_stt_model(stt_id) and hw_pref != "cpu" and tier == "C_small_pair":
            console.print(
                "[yellow]![/yellow] 30B model does not fit detected hardware "
                "(never auto-degrades to CPU). Switch to `nemotron-3.5-asr-0.6b` "
                'or set `local_ai.hardware = "cpu"`.'
            )
        console.print(
            f"[green]>[/green] automatic transcription: {'on' if auto_stt else 'off'}"
        )
        console.print(
            f"[green]>[/green] automatic summarization: {'on' if auto_sum else 'off'}"
        )
        console.print(
            f"[green]>[/green] diarization: {'on' if diarize else 'off'} ({speaker_mode})"
        )
        console.print(
            f"[green]>[/green] language: {config.get('local_ai.language') or 'auto'}"
        )
        console.print(f"[green]>[/green] model store: {resolved_model_store(config)}")
        console.print(f"[green]>[/green] runtime store: {default_runtimes_dir()}")
        console.print(f"[green]>[/green] preferred backend: {backend}")
        console.print(f"[green]>[/green] dev mode: {'on' if dev_mode else 'off'}")

        if raw_stt_id != stt_id:
            console.print(
                f"[yellow]![/yellow] STT model '{raw_stt_id}' is retired; "
                f"resolving to '{stt_id}'"
            )
            issues.append(
                (
                    "legacy_stt_model",
                    f"STT model '{raw_stt_id}' retired (update config.toml to '{stt_id}')",
                )
            )
            repair_options.append(
                (
                    "migrate_stt_model",
                    f"Update config.toml stt_model from {raw_stt_id} to {stt_id}",
                )
            )

        if raw_sum_id != sum_id:
            console.print(
                f"[yellow]![/yellow] summary model '{raw_sum_id}' is retired; "
                f"resolving to '{sum_id}'"
            )
            issues.append(
                (
                    "legacy_summary_model",
                    f"summary model '{raw_sum_id}' retired (update config.toml to '{sum_id}')",
                )
            )
            repair_options.append(
                (
                    "migrate_summary_model",
                    f"Update config.toml summary_model from {raw_sum_id} to {sum_id}",
                )
            )

        audiocpp_st = describe_runtime_status(rt_root, "audiocpp", backend=backend)
        llama_st = describe_runtime_status(rt_root, "llama", backend=backend)
        needs_local_ai_repair = False

        if audiocpp_st.binary:
            console.print(
                f"[green]>[/green] audio.cpp runtime: {audiocpp_st.binary} "
                f"({audiocpp_st.backend}, {audiocpp_st.source})"
            )
            if audiocpp_st.outdated:
                console.print(f"[yellow]![/yellow] {audiocpp_st.detail}")
                issues.append(("audiocpp_runtime_outdated", audiocpp_st.detail))
                repair_options.append(
                    (
                        "upgrade_audiocpp_runtime",
                        f"Upgrade audio.cpp runtime to pinned {audiocpp_st.version}",
                    )
                )
        else:
            console.print(
                f"[yellow]![/yellow] audio.cpp runtime missing ({audiocpp_st.target})"
            )
            if audiocpp_st.detail:
                console.print(f"[dim]  {audiocpp_st.detail}[/dim]")
            if auto_stt:
                issues.append(("audiocpp_runtime_missing", "audio.cpp runtime missing"))
                needs_local_ai_repair = True

        if llama_st.binary and llama_st.compatible:
            console.print(
                f"[green]>[/green] llama-cli: {llama_st.binary} ({llama_st.source})"
            )
        elif llama_st.source == "incompatible":
            upgrade_cmd = detect_llama_upgrade_command()
            marker = "[red]x[/red]" if auto_sum else "[yellow]![/yellow]"
            console.print(f"{marker} llama-cli incompatible: {llama_st.binary}")
            if llama_st.detail:
                console.print(f"[dim]  {llama_st.detail}[/dim]")
            console.print(
                f"[dim]  Upgrade: {upgrade_cmd} (or {INSTALL_LLAMA_URL})[/dim]"
            )
            if auto_sum:
                issues.append(
                    (
                        "llama_cli_incompatible",
                        f"llama-cli missing required flags — run `{upgrade_cmd}` "
                        f"(or visit {INSTALL_LLAMA_URL})",
                    )
                )
        elif llama_st.source == "invalid-override":
            marker = "[red]x[/red]" if auto_sum else "[yellow]![/yellow]"
            console.print(f"{marker} ALCHEMUX_LLAMA_BIN override invalid")
            if llama_st.detail:
                console.print(f"[dim]  {llama_st.detail}[/dim]")
            if auto_sum:
                issues.append(
                    (
                        "llama_cli_invalid_override",
                        llama_st.detail
                        or "ALCHEMUX_LLAMA_BIN points to a missing or non-executable file",
                    )
                )
        else:
            install_cmd = detect_llama_install_command()
            if auto_sum:
                console.print(
                    "[red]x[/red] llama-cli not found on PATH "
                    "(required for automatic summarization)"
                )
                console.print(f"[dim]  Install: {install_cmd}[/dim]")
                console.print(
                    f"[dim]  Guide: {INSTALL_LLAMA_URL} (or set ALCHEMUX_LLAMA_BIN)[/dim]"
                )
                issues.append(
                    (
                        "llama_cli_missing",
                        f"llama-cli not found on PATH — run `{install_cmd}` "
                        f"(or visit {INSTALL_LLAMA_URL})",
                    )
                )
            else:
                console.print(
                    "[dim]-[/dim] llama-cli not found on PATH "
                    "(optional; needed only for summarization)"
                )
                console.print(
                    f"[dim]  Install: {install_cmd} (or {INSTALL_LLAMA_URL})[/dim]"
                )

        legacy_llama_dir = find_legacy_llama_runtime_dir(rt_root)
        if legacy_llama_dir is not None:
            legacy_bytes = _dir_size_bytes(legacy_llama_dir)
            console.print(
                f"[yellow]![/yellow] unused legacy llama.cpp runtime: {legacy_llama_dir} "
                f"({format_byte_size(legacy_bytes)} reclaimable)"
            )
            if dev_mode:
                console.print(
                    "[dim]  (Dev mode is on; legacy runtime purge is disabled.)[/dim]"
                )
            else:
                repair_options.append(
                    (
                        "purge_legacy_llama_runtime",
                        f"Remove unused legacy runtimes/llama ({format_byte_size(legacy_bytes)})",
                    )
                )

        stt_spec = get_model(stt_id)
        stt_file = resolve_model_file(
            filename=stt_spec["filename"],
            expected_size=int(stt_spec.get("size") or 0),
            expected_sha256=str(stt_spec.get("sha256") or ""),
            models_dir=models_dir,
            custom_store=custom_store or None,
        )
        missing_sidecars = [
            sc["filename"]
            for sc in stt_spec.get("sidecars") or []
            if resolve_model_file(
                filename=sc["filename"],
                expected_size=int(sc.get("size") or 0),
                expected_sha256=str(sc.get("sha256") or ""),
                models_dir=models_dir,
                custom_store=custom_store or None,
            )
            is None
        ]
        if stt_file and not missing_sidecars:
            console.print(f"[green]>[/green] STT model ({stt_id}): ready ({stt_file})")
        elif stt_file and missing_sidecars:
            console.print(
                f"[yellow]![/yellow] STT model ({stt_id}): missing encoder sidecar "
                f"({', '.join(missing_sidecars)})"
            )
            if auto_stt:
                issues.append(
                    (
                        "stt_sidecar_missing",
                        f"STT encoder sidecar missing ({', '.join(missing_sidecars)})",
                    )
                )
                needs_local_ai_repair = True
        else:
            console.print(f"[yellow]![/yellow] STT model ({stt_id}): missing")
            if auto_stt:
                issues.append(("stt_model_missing", f"STT model missing ({stt_id})"))
                needs_local_ai_repair = True

        if diarize and not is_30b_stt_model(stt_id):
            diar_spec = get_model(DEFAULT_DIARIZER_MODEL)
            diar_file = resolve_model_file(
                filename=diar_spec["filename"],
                expected_size=int(diar_spec.get("size") or 0),
                expected_sha256=str(diar_spec.get("sha256") or ""),
                models_dir=models_dir,
                custom_store=custom_store or None,
            )
            if diar_file:
                console.print(f"[green]>[/green] diarizer: ready ({diar_file})")
            else:
                console.print("[yellow]![/yellow] diarization on, diarizer missing")
                if auto_stt:
                    issues.append(
                        ("diarizer_missing", "diarization on, diarizer missing")
                    )
                    needs_local_ai_repair = True

        vad_spec = get_model(DEFAULT_VAD_MODEL)
        vad_bundled = (
            find_bundled_silero_vad(audiocpp_st.binary) if audiocpp_st.binary else None
        )
        vad_file = vad_bundled or resolve_model_file(
            filename=vad_spec["filename"],
            expected_size=int(vad_spec.get("size") or 0),
            expected_sha256=str(vad_spec.get("sha256") or ""),
            models_dir=models_dir,
            custom_store=custom_store or None,
        )
        if vad_file:
            console.print(f"[green]>[/green] Silero VAD: ready ({vad_file})")
        else:
            console.print("[yellow]![/yellow] Silero VAD: missing")
            if auto_stt:
                issues.append(("vad_model_missing", "Silero VAD asset missing"))
                needs_local_ai_repair = True

        sum_spec = get_model(sum_id)
        sum_file = resolve_model_file(
            filename=sum_spec["filename"],
            expected_size=int(sum_spec.get("size") or 0),
            expected_sha256=str(sum_spec.get("sha256") or ""),
            models_dir=models_dir,
            custom_store=custom_store or None,
        )
        if sum_file:
            console.print(
                f"[green]>[/green] summary model ({sum_id}): ready ({sum_file})"
            )
        else:
            console.print(f"[yellow]![/yellow] summary model ({sum_id}): missing")
            if auto_sum:
                issues.append(
                    ("summary_model_missing", f"summary model missing ({sum_id})")
                )
                needs_local_ai_repair = True

        if needs_local_ai_repair:
            repair_options.append(
                ("repair_local_ai", "Download missing audio.cpp runtime and models")
            )

        unused_models = find_unused_models(
            models_dir,
            active_filenames=_active_model_filenames(config),
        )
        if unused_models:
            unused_bytes = sum(p.stat().st_size for p in unused_models if p.is_file())
            console.print(
                f"[yellow]![/yellow] unused models in {models_dir}: "
                f"{len(unused_models)} file(s), "
                f"{format_byte_size(unused_bytes)} reclaimable"
            )
            for unused_path in unused_models:
                size_str = format_byte_size(unused_path.stat().st_size)
                console.print(f"[dim]  - {unused_path.name} ({size_str})[/dim]")
            if custom_store:
                console.print(
                    "[dim]  (Custom external model_store is never modified.)[/dim]"
                )
            if dev_mode:
                console.print(
                    "[dim]  (Dev mode is on; unused model purge is disabled.)[/dim]"
                )
            else:
                repair_options.append(
                    (
                        "purge_unused_models",
                        f"Remove {len(unused_models)} unused model file(s) "
                        f"({format_byte_size(unused_bytes)})",
                    )
                )
    except Exception as exc:
        console.print(f"[yellow]![/yellow] Local AI status unavailable: {exc}")

    # Summary
    console.print()
    import sys

    interactive = (
        hasattr(sys.stdin, "isatty")
        and sys.stdin.isatty()
        and hasattr(sys.stdout, "isatty")
        and sys.stdout.isatty()
    )
    if issues:
        console.print(f"[bold yellow]Found {len(issues)} issue(s):[/bold yellow]")
        for issue_id, issue_msg in issues:
            console.print(f"  [yellow]-[/yellow] {issue_msg}")

        # Offer repair menu (PRD7 FR-4) — interactive TTY only so non-TTY runs
        # never auto-confirm downloads or mutating repairs.
        console.print()
        if repair_options:
            if interactive:
                repair_now = confirm("Repair issues now?", default=True)
                if repair_now is True:
                    _run_repair_menu(config, repair_options, issues)
            else:
                console.print(
                    "[dim]Non-interactive terminal: skipping repair prompt. "
                    "Run `alchemux doctor` in an interactive terminal to apply repairs.[/dim]"
                )
        else:
            console.print(
                "[dim]No automatic repairs available. Please fix issues manually.[/dim]"
            )
    else:
        console.print("[bold green]All checks passed![/bold green]")
        if legacy_llama_dir is not None:
            console.print()
            if dev_mode:
                console.print(
                    "[dim]Dev mode is on: keeping legacy runtimes/llama directory.[/dim]"
                )
            elif interactive:
                _prompt_and_purge_legacy_llama_runtime(config)
            else:
                console.print(
                    "[dim]Non-interactive terminal: skipping legacy runtimes/llama purge. "
                    "Run `alchemux doctor` in an interactive terminal to remove it.[/dim]"
                )
        if unused_models:
            console.print()
            if dev_mode:
                console.print(
                    "[dim]Dev mode is on: keeping unused model file(s).[/dim]"
                )
            elif interactive:
                _prompt_and_purge_unused_models(config)
            else:
                console.print(
                    "[dim]Non-interactive terminal: skipping unused model purge. "
                    "Run `alchemux doctor` in an interactive terminal to remove unused models.[/dim]"
                )

    console.print()
    console.print("If you need to report a problem, run [cyan]alchemux debug[/cyan].")
    console.print()  # Extra spacing
