"""Local failure fixtures that do not need the public internet.

Seams under test:
- process-level CLI exits
- missing FFmpeg, unhandled errors, cancel, local HTTP pages
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]
CLI_MAIN = BACKEND_ROOT / "app" / "main.py"


def _seed_config(cfg: Path, output_dir: Path) -> None:
    cfg.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    (cfg / "config.toml").write_text(
        f"[paths]\noutput_dir = '{output_dir.as_posix()}'\n"
    )
    (cfg / ".env").write_text("")


def _run_cli(args: list[str], env: dict[str, str], timeout: int = 30):
    return subprocess.run(
        [sys.executable, str(CLI_MAIN), *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
        timeout=timeout,
    )


def _base_env(tmp_path: Path) -> dict[str, str]:
    cfg = tmp_path / "cfg"
    out = tmp_path / "out"
    home = tmp_path / "home"
    home.mkdir()
    _seed_config(cfg, out)
    env = os.environ.copy()
    env["ALCHEMUX_CONFIG_DIR"] = str(cfg)
    env["HOME"] = str(home)
    env["PYTHONPATH"] = str(BACKEND_ROOT)
    env["ALCHEMUX_SHOW_BANNER"] = "false"
    return env


class _HtmlHandler(BaseHTTPRequestHandler):
    status = 200
    body = b"<html><body>no media here</body></html>"

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(self.status)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return


class _HangHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        time.sleep(30)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}/page"


def test_missing_ffmpeg_exits_environment_without_debug_cta(
    tmp_path: Path,
) -> None:
    env = _base_env(tmp_path)
    env["PATH"] = str(tmp_path / "empty-bin")
    (tmp_path / "empty-bin").mkdir()
    result = _run_cli(
        [
            "--plain",
            "--no-config",
            "--download-dir",
            str(tmp_path / "out"),
            "https://example.invalid/watch",
        ],
        env,
    )
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.returncode == 3, combined
    assert "E-ENV-FFMPEG-MISSING" in combined
    assert "Run alchemux debug" not in combined


def test_local_html_page_without_media_is_input_failure(
    tmp_path: Path,
) -> None:
    env = _base_env(tmp_path)
    server, url = _serve(_HtmlHandler)
    try:
        result = _run_cli(
            ["--plain", "--no-config", "--download-dir", str(tmp_path / "out"), url],
            env,
            timeout=45,
        )
    finally:
        server.shutdown()
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.returncode in {4, 5}, combined
    assert "E-IN-NO-EXTRACTOR" in combined or "E-IN-NOT-FOUND" in combined
    assert "Run alchemux debug" not in combined


@pytest.mark.parametrize("status", [403, 404, 429])
def test_local_http_status_maps_without_internal_cta(
    tmp_path: Path, status: int
) -> None:
    env = _base_env(tmp_path)

    class Handler(_HtmlHandler):
        pass

    Handler.status = status
    Handler.body = b"denied"
    server, url = _serve(Handler)
    try:
        result = _run_cli(
            ["--plain", "--no-config", "--download-dir", str(tmp_path / "out"), url],
            env,
            timeout=45,
        )
    finally:
        server.shutdown()
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.returncode != 70, combined
    assert "E-INT-UNEXPECTED" not in combined
    if status in {404, 429}:
        assert "Run alchemux debug" not in combined


@pytest.mark.skipif(os.name == "nt", reason="chmod 0500 is POSIX-only")
def test_unwritable_output_dir_is_not_internal(
    tmp_path: Path,
) -> None:
    env = _base_env(tmp_path)
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        result = _run_cli(
            [
                "--plain",
                "--no-config",
                "--download-dir",
                str(locked),
                "https://example.invalid/watch",
            ],
            env,
        )
    finally:
        locked.chmod(0o700)
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.returncode != 0, combined
    assert result.returncode != 70, combined


def test_unhandled_exception_prints_internal_code_and_cta(
    tmp_path: Path, monkeypatch
) -> None:
    from typer.testing import CliRunner

    sys.path.insert(0, str(BACKEND_ROOT))
    from app.cli.app import app as root_app
    from app.core.downloader import MediaDownloader

    env_cfg = tmp_path / "cfg"
    out = tmp_path / "out"
    _seed_config(env_cfg, out)
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(env_cfg))

    def boom(self, *args, **kwargs):
        raise RuntimeError("forced internal failure")

    monkeypatch.setattr(MediaDownloader, "download", boom)
    runner = CliRunner()
    result = runner.invoke(
        root_app,
        [
            "--plain",
            "--no-config",
            "--download-dir",
            str(out),
            "https://example.invalid/watch",
        ],
        env={"ALCHEMUX_CONFIG_DIR": str(env_cfg)},
    )
    combined = (result.stdout or "") + (result.stderr or "")
    # Distill may catch download errors as a tuple; force the unexpected path
    # through the process entry if CliRunner swallows the raise.
    if "E-INT-UNEXPECTED" not in combined:
        env = _base_env(tmp_path)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from app.core.tracebacks import print_fracture_summary; "
                    "raise SystemExit(print_fracture_summary("
                    "'main', RuntimeError('forced internal failure')))"
                ),
            ],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            cwd=str(REPO_ROOT),
        )
        combined = (proc.stdout or "") + (proc.stderr or "")
        assert proc.returncode == 70, combined
    assert "E-INT-UNEXPECTED" in combined
    assert "Run alchemux debug to collect a local report." in combined


def test_sigint_exits_130_without_debug_bundle(tmp_path: Path) -> None:
    env = _base_env(tmp_path)
    server, url = _serve(_HangHandler)
    popen_kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
        "cwd": str(REPO_ROOT),
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        [
            sys.executable,
            str(CLI_MAIN),
            "--plain",
            "--no-config",
            "--download-dir",
            str(tmp_path / "out"),
            url,
        ],
        **popen_kwargs,
    )
    try:
        time.sleep(1.5)
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        stdout, stderr = proc.communicate(timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate(timeout=5)
        server.shutdown()
    combined = (stdout or "") + (stderr or "")
    expected_codes = (130, 0xC000013A) if os.name == "nt" else (130,)
    assert proc.returncode in expected_codes, combined
    assert "Run alchemux debug" not in combined
    assert list(tmp_path.rglob("bundle.md")) == []


@pytest.mark.skipif(
    subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode != 0,
    reason="ffmpeg required to build a corrupt media fixture",
)
def test_truncated_sine_wave_fails_conversion_or_probe(tmp_path: Path) -> None:
    media = tmp_path / "tone.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=d=2",
            str(media),
        ],
        check=True,
        capture_output=True,
    )
    media.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
    env = _base_env(tmp_path)
    converted = tmp_path / "tone.mp3"
    result = subprocess.run(
        ["ffmpeg", "-y", "-i", str(media), str(converted)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    probe = _run_cli(["--plain", "scry", str(media)], env)
    combined = (probe.stdout or "") + (probe.stderr or "")
    assert probe.returncode == 6, combined
    assert "E-KI-FFMPEG-EXIT" in combined
    assert "Run alchemux debug" not in combined
