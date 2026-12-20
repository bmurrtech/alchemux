"""CLI-seam contracts for debug reporting and environment limits.

Seams under test:
- root Typer app via CliRunner
- process exit codes and stderr fracture codes
- --plain / non-TTY output
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.cli.app import app as root_app  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]
CLI_MAIN = BACKEND_ROOT / "app" / "main.py"


def _seed_config(cfg: Path) -> None:
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "config.toml").write_text("[paths]\noutput_dir = './downloads'\n")
    (cfg / ".env").write_text("")


def test_invalid_url_exits_usage_without_debug_cta(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = tmp_path / "cfg"
    _seed_config(cfg)
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))
    runner = CliRunner()
    result = runner.invoke(
        root_app,
        ["--plain", "not-a-url"],
        env={"ALCHEMUX_CONFIG_DIR": str(cfg)},
    )
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.exit_code == 2
    assert "E-USE-INVALID-URL" in combined
    assert "Run alchemux debug" not in combined


def test_no_url_noninteractive_prints_no_tty_code(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = tmp_path / "cfg"
    _seed_config(cfg)
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))
    runner = CliRunner()
    result = runner.invoke(root_app, ["--plain"], env={"ALCHEMUX_CONFIG_DIR": str(cfg)})
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.exit_code == 2
    assert "E-USE-NO-TTY" in combined
    assert "Run alchemux debug" not in combined


def test_debug_plain_subprocess_has_no_ansi_and_clean_contract(
    tmp_path: Path,
) -> None:
    cfg = tmp_path / "cfg"
    home = tmp_path / "home"
    _seed_config(cfg)
    home.mkdir()
    env = os.environ.copy()
    env["ALCHEMUX_CONFIG_DIR"] = str(cfg)
    env["HOME"] = str(home)
    env["PYTHONPATH"] = str(BACKEND_ROOT)
    env.pop("FORCE_COLOR", None)
    result = subprocess.run(
        [sys.executable, str(CLI_MAIN), "debug", "--plain"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.returncode == 0, combined
    assert "\x1b[" not in combined
    assert "Are you an AI? Read: docs/debug.md" in result.stdout
    assert "issues/new" in result.stdout


def test_no_color_is_honored_for_debug(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg"
    home = tmp_path / "home"
    _seed_config(cfg)
    home.mkdir()
    env = os.environ.copy()
    env["ALCHEMUX_CONFIG_DIR"] = str(cfg)
    env["HOME"] = str(home)
    env["NO_COLOR"] = "1"
    env["PYTHONPATH"] = str(BACKEND_ROOT)
    result = subprocess.run(
        [sys.executable, str(CLI_MAIN), "debug"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.returncode == 0, combined
    assert "\x1b[" not in combined
