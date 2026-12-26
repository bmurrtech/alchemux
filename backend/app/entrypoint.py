"""
Package-native CLI entry point for Alchemux.

Used by the installed console scripts (alchemux, amx). No sys.path modification.
"""

import os
import sys
import warnings


_ROOT_COMMAND_NAMES = frozenset(
    {
        "setup",
        "config",
        "doctor",
        "update",
        "batch",
        "distill",
        "invoke",
        "mux",
        "seal",
        "inspect",
        "scry",
    }
)


def _first_positional_index(argv: list[str]) -> int | None:
    """Return index of first non-option token, ignoring known root option values."""
    root_value_flags = {
        "--download-dir",
        "--language",
        "--translate-to",
        "--audio-track",
    }
    idx = 1
    while idx < len(argv):
        token = argv[idx]
        if token in root_value_flags and "=" not in token and idx + 1 < len(argv):
            idx += 2
            continue
        if token == "--":
            return None
        if token.startswith("-"):
            idx += 1
            continue
        return idx
    return None


def _likely_flag_after_url_order(argv: list[str]) -> bool:
    """Heuristic for root parse errors caused by URL-before-flags ordering."""
    first_positional_idx = _first_positional_index(argv)
    if first_positional_idx is None:
        return False

    first_positional = argv[first_positional_idx]
    if first_positional in _ROOT_COMMAND_NAMES:
        return False

    return any(token.startswith("-") for token in argv[first_positional_idx + 1 :])


def _only_help_or_version(argv: list[str]) -> bool:
    """True if argv is root-only --help/--version (skip config load).

    When a root command (config, setup, …) is present, return False so
    entrypoint dispatch can handle subcommand help (e.g. config mv --help).
    """
    first_idx = _first_positional_index(argv)
    if first_idx is not None and argv[first_idx] in _ROOT_COMMAND_NAMES:
        return False
    if "--help" in argv or "-h" in argv:
        return True
    if "--version" in argv or "-v" in argv:
        return True
    return False


def _apply_gcp_warning_suppression() -> None:
    """Suppress google.api_core FutureWarning when GCP is not configured."""
    if os.getenv("GCP_STORAGE_BUCKET") or os.getenv("GCP_SA_KEY_BASE64"):
        return
    if "--setup" in sys.argv:
        idx = sys.argv.index("--setup")
        if idx + 1 < len(sys.argv) and sys.argv[idx + 1] == "gcp":
            return
    if "--gcp" in sys.argv or "-gcp" in sys.argv:
        return
    try:
        from app.core.config_manager import get_config_location

        config_path = get_config_location()
        if config_path.exists():
            from dotenv import load_dotenv

            load_dotenv(config_path)
            if os.getenv("GCP_STORAGE_BUCKET") or os.getenv("GCP_SA_KEY_BASE64"):
                return
    except Exception:
        pass
    warnings.filterwarnings("ignore", category=FutureWarning, module="google.api_core")
    import logging

    logging.captureWarnings(True)

    class GCPWarningFilter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            msg = record.getMessage()
            if "google.api_core" in msg or "Python version" in msg:
                return os.getenv("LOG_LEVEL", "").lower() == "debug"
            return True

    warnings_logger = logging.getLogger("py.warnings")
    if not any(isinstance(f, GCPWarningFilter) for f in warnings_logger.filters):
        warnings_logger.addFilter(GCPWarningFilter())


def _is_debug_mode(argv: list[str]) -> bool:
    """Resolve debug mode from CLI flag, env, or config."""
    if "--debug" in argv:
        return True
    from app.core.logger import normalize_log_level, is_debug_logging

    if is_debug_logging():
        return True
    if normalize_log_level(os.getenv("LOG_LEVEL", ""), default="") == "debug":
        return True
    try:
        from app.core.config_manager import ConfigManager
        from app.core.logger import resolve_config_log_level

        config = ConfigManager()
        # Prefer explicit level / aliases from config.toml
        level = resolve_config_log_level(
            level=config.get("logging.level"),
            debug=config.get("logging.debug"),
            verbose=config.get("logging.verbose"),
        )
        return level == "debug"
    except Exception:
        return False


def _configure_stdio() -> None:
    """Keep ritual glyphs printable when the host console is not UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main() -> None:
    """Entry point for alchemux/amx console scripts."""
    from app.cli.argv_normalize import normalize_argv

    _configure_stdio()

    original_argv = list(sys.argv)
    sys.argv = normalize_argv(sys.argv)

    # Help/version only: no config load (avoids stale-pointer warnings on -v)
    if _only_help_or_version(sys.argv):
        from app.cli.app import app

        app()
        return

    # Apply config.toml [logging] early unless CLI already set env
    if "--debug" in sys.argv:
        os.environ["LOG_LEVEL"] = "debug"
        os.environ["ALCHEMUX_DEBUG"] = "true"
    elif "--verbose" in sys.argv:
        os.environ.setdefault("LOG_LEVEL", "verbose")
        os.environ["VERBOSE"] = "true"
    else:
        try:
            from app.core.config_manager import ConfigManager
            from app.core.logger import apply_logging_config

            apply_logging_config(ConfigManager())
        except Exception:
            pass

    debug_mode = _is_debug_mode(sys.argv)
    from app.core.tracebacks import install_traceback_handler, print_fracture_summary

    install_traceback_handler(debug=debug_mode)

    # Help/version only: no config or GCP suppression needed
    if _only_help_or_version(sys.argv):
        from app.cli.app import app

        app()
        return

    _apply_gcp_warning_suppression()

    import typer
    from app.cli.app import app
    from app.cli.output import ArcaneConsole

    _banner_shown = False

    try:
        if "config" in sys.argv:
            config_idx = sys.argv.index("config")
            rest = [
                a for a in sys.argv[config_idx + 1 :] if a and not a.startswith("-")
            ]
            config_args = sys.argv[config_idx + 1 :]
            plain_mode = "--plain" in sys.argv or os.getenv("NO_COLOR", "").lower() in (
                "1",
                "true",
                "yes",
            )
            if (
                not _banner_shown
                and os.getenv("ALCHEMUX_SHOW_BANNER", "true").lower() == "true"
            ):
                if not any(arg in sys.argv for arg in ["--version", "-v"]):
                    console = ArcaneConsole(plain=plain_mode)
                    console.print_banner()
                    _banner_shown = True
            if not rest:
                # Bare `config` — interactive wizard (root URL arg steals "config")
                from app.core.config_manager import ConfigManager
                from app.core.config_wizard import interactive_config_wizard

                config_manager = ConfigManager()
                if not config_manager.check_toml_file_exists():
                    ArcaneConsole(plain=plain_mode).print_fracture(
                        "config", "config.toml not found. Run 'alchemux setup' first."
                    )
                    sys.exit(1)
                try:
                    success = interactive_config_wizard(config_manager)
                    sys.exit(0 if success else 1)
                except KeyboardInterrupt:
                    sys.exit(130)
                except Exception as e:
                    exit_code = 1
                    if not debug_mode:
                        exit_code = print_fracture_summary("config", e)
                    sys.exit(exit_code)
            else:
                # `config show|doctor|mv` — dispatch to config Typer sub-app.
                # Root optional [URL] otherwise consumes "config" and looks for
                # "show" as a top-level command (No such command 'show').
                from app.cli.commands import config as config_cmd

                try:
                    config_cmd.app(args=config_args, prog_name="config")
                    sys.exit(0)
                except SystemExit:
                    raise
                except typer.Exit as e:
                    sys.exit(getattr(e, "exit_code", 0))
                except Exception as e:
                    exit_code = 1
                    if not debug_mode:
                        exit_code = print_fracture_summary("config", e)
                    sys.exit(exit_code)

        if "setup" in sys.argv:
            setup_idx = sys.argv.index("setup")
            if setup_idx + 1 < len(sys.argv) and not sys.argv[setup_idx + 1].startswith(
                "-"
            ):
                target = sys.argv[setup_idx + 1]
            else:
                target = None

            from app.cli.commands.setup import setup as setup_cmd

            plain_mode = "--plain" in sys.argv or os.getenv("NO_COLOR", "").lower() in (
                "1",
                "true",
                "yes",
            )
            if (
                not _banner_shown
                and os.getenv("ALCHEMUX_SHOW_BANNER", "true").lower() == "true"
            ):
                if not any(arg in sys.argv for arg in ["--version", "-v"]):
                    console = ArcaneConsole(plain=plain_mode)
                    console.print_banner()
                    _banner_shown = True
            try:
                setup_cmd(target=target, plain=plain_mode, reset=False)
                sys.exit(0)
            except SystemExit:
                raise
            except typer.Exit as e:
                sys.exit(getattr(e, "exit_code", 0))
            except Exception as e:
                exit_code = 1
                if not debug_mode:
                    exit_code = print_fracture_summary("setup", e)
                sys.exit(exit_code)

        # Scry / inspect: early dispatch so root [URL] does not steal the command.
        for _scry_name in ("scry", "inspect"):
            if _scry_name not in sys.argv:
                continue
            scry_idx = sys.argv.index(_scry_name)
            rest = sys.argv[scry_idx + 1 :]
            from app.cli.commands.scry import dispatch_from_argv

            plain_mode = "--plain" in sys.argv or os.getenv("NO_COLOR", "").lower() in (
                "1",
                "true",
                "yes",
            )
            if (
                not _banner_shown
                and os.getenv("ALCHEMUX_SHOW_BANNER", "true").lower() == "true"
            ):
                if not any(arg in sys.argv for arg in ["--version", "-v"]):
                    console = ArcaneConsole(plain=plain_mode)
                    console.print_banner()
                    _banner_shown = True
            try:
                dispatch_from_argv(rest, command=_scry_name)
                sys.exit(0)
            except SystemExit:
                raise
            except typer.Exit as e:
                sys.exit(getattr(e, "exit_code", 0))
            except Exception as e:
                exit_code = 1
                if not debug_mode:
                    exit_code = print_fracture_summary(_scry_name, e)
                sys.exit(exit_code)

        if (
            not _banner_shown
            and os.getenv("ALCHEMUX_SHOW_BANNER", "true").lower() == "true"
        ):
            if not any(arg in sys.argv for arg in ["--version", "-v"]):
                plain_mode = "--plain" in sys.argv or os.getenv(
                    "NO_COLOR", ""
                ).lower() in ("1", "true", "yes")
                console = ArcaneConsole(plain=plain_mode)
                console.print_banner()
                _banner_shown = True

        app()
    except KeyboardInterrupt:
        from rich.console import Console

        Console(stderr=True).print("\n\n[dim]Interrupted by user. Goodbye![/dim]")
        sys.exit(130)
    except SystemExit as e:
        if getattr(e, "code", None) == 2 and _likely_flag_after_url_order(
            original_argv
        ):
            plain_mode = "--plain" in original_argv or os.getenv(
                "NO_COLOR", ""
            ).lower() in (
                "1",
                "true",
                "yes",
            )
            ArcaneConsole(plain=plain_mode).err_console.print(
                "Hint: place flags before URL, e.g. "
                "'alchemux --no-config --download-dir . \"https://...\"'.\n"
                "v0.1.1+ auto-reorders common root flags."
            )
        raise
    except Exception as e:
        exit_code = 1
        if not debug_mode:
            exit_code = print_fracture_summary("main", e)
        if debug_mode:
            raise
        sys.exit(exit_code)
