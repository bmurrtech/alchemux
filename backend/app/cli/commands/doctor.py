"""
Doctor command - Run configuration diagnostics and guided repairs.

Standalone command for diagnosing and fixing configuration issues.
"""

import os
from pathlib import Path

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

    for repair_id in selected_repairs:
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

    # Summary
    console.print()
    if issues:
        console.print(f"[bold yellow]Found {len(issues)} issue(s):[/bold yellow]")
        for issue_id, issue_msg in issues:
            console.print(f"  [yellow]-[/yellow] {issue_msg}")

        # Offer repair menu (PRD7 FR-4)
        console.print()
        if repair_options:
            repair_now = confirm("Repair issues now?", default=True)
            if repair_now:
                _run_repair_menu(config, repair_options, issues)
        else:
            console.print(
                "[dim]No automatic repairs available. Please fix issues manually.[/dim]"
            )
    else:
        console.print("[bold green]All checks passed![/bold green]")

    console.print()
    console.print("If you need to report a problem, run [cyan]alchemux debug[/cyan].")
    console.print()  # Extra spacing
