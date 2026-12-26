"""
Debug command - collect a local report bundle for GitHub issue filing.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

import typer
from rich.console import Console

from app.cli.output import is_no_color_env
from app.core.debug_bundle import AI_POINTER, BundleEmitError, write_debug_artifacts


def _console(plain: bool) -> Console:
    force_term = False if plain else None
    return Console(no_color=plain, force_terminal=force_term)


def _gh_authenticated() -> bool:
    gh = shutil.which("gh")
    if not gh:
        return False
    try:
        result = subprocess.run(
            [gh, "auth", "status"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.returncode == 0
    except Exception:
        return False


def debug_command(
    plain: bool = typer.Option(False, "--plain", help="Disable colors and animations"),
) -> None:
    """
    Collect a local debug bundle and print GitHub issue reporting steps.

    Distinct from the --debug one-run traceback override.
    """
    plain = plain or is_no_color_env()
    out = _console(plain)
    try:
        bundle_path, issue_path, url = write_debug_artifacts()
    except BundleEmitError as exc:
        out.print(f"Debug report refused: {exc}")
        raise typer.Exit(code=70) from exc

    issue_text = issue_path.read_text(encoding="utf-8")
    tty = sys.stdout.isatty()
    if tty and _gh_authenticated():
        out.print("Preview of the public issue body:")
        out.print(issue_text)
        confirmed = typer.confirm("Create this GitHub issue now?", default=False)
        if confirmed:
            gh = shutil.which("gh")
            result = subprocess.run(
                [
                    gh,
                    "issue",
                    "create",
                    "--body-file",
                    str(issue_path),
                    "--title",
                    issue_text.splitlines()[0].replace("Title: ", "")[:80],
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                sys.stdout.write((result.stdout or "").strip() + "\n")
            else:
                out.print("gh issue create failed; use the URL below.")

    sys.stdout.write(f"{bundle_path}\n")
    sys.stdout.write(f"{issue_path}\n")
    sys.stdout.write(f"{url}\n")
    out.print("1. Review the bundle and issue.md. Do not share secrets.")
    out.print("2. Open the URL above, or let an agent follow docs/debug.md.")
    out.print("3. Attach the bundle only after you have reviewed it.")
    out.print(AI_POINTER)
