"""Optional live media probes. Skipped unless ALCHEMUX_LIVE=1.

These hit real sites and must stay out of the default unit suite.
Results are written as JSON under the test temp dir for week-over-week diffs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.live

LIVE_CASES = (
    ("youtube-short", "https://youtube.com/shorts/IMxztbEh8dk"),
    ("soundcloud-track", "https://soundcloud.com/forss/flickermood"),
    (
        "soundcloud-set",
        "https://soundcloud.com/forss/sets/flickermood",
    ),
    ("archive-multiformat", "https://archive.org/details/BigBuckBunny_124"),
    ("missing-id", "https://vimeo.com/1"),
)

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]
CLI_MAIN = BACKEND_ROOT / "app" / "main.py"


def _live_enabled() -> bool:
    return os.getenv("ALCHEMUX_LIVE", "").lower() in {"1", "true", "yes"}


def _yt_dlp_version() -> str:
    try:
        import yt_dlp

        return str(getattr(yt_dlp.version, "__version__", "unknown"))
    except Exception:
        return "unknown"


@pytest.mark.skipif(
    not _live_enabled(), reason="set ALCHEMUX_LIVE=1 to run live probes"
)
@pytest.mark.parametrize(("name", "url"), LIVE_CASES)
def test_live_probe_records_outcome(name: str, url: str, tmp_path: Path) -> None:
    env = os.environ.copy()
    env["ALCHEMUX_CONFIG_DIR"] = str(tmp_path / "cfg")
    env["PYTHONPATH"] = str(BACKEND_ROOT)
    env["ALCHEMUX_SHOW_BANNER"] = "false"
    (tmp_path / "cfg").mkdir()
    result = subprocess.run(
        [
            sys.executable,
            str(CLI_MAIN),
            "--no-config",
            "--download-dir",
            str(tmp_path / "out"),
            "--plain",
            url,
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
        timeout=180,
    )
    combined = (result.stdout or "") + (result.stderr or "")
    record = {
        "name": name,
        "url": url,
        "exit": result.returncode,
        "yt_dlp_version": _yt_dlp_version(),
        "stderr_has_code": "E-" in combined,
    }
    (tmp_path / f"probe-{name}.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    if name == "missing-id":
        assert result.returncode in {4, 5, 6}, combined
        assert "E-INT-UNEXPECTED" not in combined
        return
    assert result.returncode in {0, 4, 5, 6, 7}, combined


LIVE_LOCAL_AI_URL = "https://youtube.com/shorts/IMxztbEh8dk"


def _live_local_ai_enabled() -> bool:
    return os.getenv("ALCHEMUX_LIVE_LOCAL_AI", "").lower() in {"1", "true", "yes"}


@pytest.mark.skipif(
    not _live_local_ai_enabled(),
    reason="set ALCHEMUX_LIVE_LOCAL_AI=1 to run the single-URL local AI integration check",
)
def test_live_local_ai_single_url_transmutation(tmp_path: Path) -> None:
    """Explicit opt-in single-request integration check (never runs in offline CI).

    Preconditions: tester has already confirmed & completed local AI downloads
    under the OS-dynamic store (or set ALCHEMUX_WHISPER_BIN / ALCHEMUX_LLAMA_BIN).
    Makes at most one real network request to LIVE_LOCAL_AI_URL and reports
    network, extraction, media-probe, and local-AI failures distinctly.
    """
    cfg = tmp_path / "cfg"
    out = tmp_path / "out"
    cfg.mkdir()
    out.mkdir()
    (cfg / ".env").write_text("")
    (cfg / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out.as_posix()}"\ntemp_dir = ".temp"\n'
        "[ui]\nauto_open = false\n"
        "[network]\nretries = 0\n"
        '[download]\ninfo_file = true\ninfo_file_format = "md"\n'
        "[local_ai]\nauto_transcribe = true\nauto_summarize = true\n"
        'stt_model = "whisper-large-v3-turbo"\n'
        'summary_model = "nemotron-3.5-bolt-e4b"\n'
        'language = "en"\n'
        'model_store = ""\n'
    )
    env = os.environ.copy()
    env["ALCHEMUX_CONFIG_DIR"] = str(cfg)
    env["PYTHONPATH"] = str(BACKEND_ROOT)
    env["ALCHEMUX_SHOW_BANNER"] = "false"

    result = subprocess.run(
        [sys.executable, str(CLI_MAIN), "--plain", LIVE_LOCAL_AI_URL],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
        timeout=600,
    )
    combined = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        if "429" in combined or "403" in combined or "network" in combined.lower():
            pytest.fail(
                f"NETWORK/RATE-LIMIT failure (exit {result.returncode}): {combined[-600:]}"
            )
        if "E-IN-" in combined or "extractor" in combined.lower():
            pytest.fail(
                f"EXTRACTION failure (exit {result.returncode}): {combined[-600:]}"
            )
        if "ffmpeg" in combined.lower() or "ffprobe" in combined.lower():
            pytest.fail(
                f"MEDIA-PROBE/FFMPEG failure (exit {result.returncode}): {combined[-600:]}"
            )
        pytest.fail(f"CLI failure (exit {result.returncode}): {combined[-600:]}")

    companions = list(out.rglob("*.info.md"))
    assert (
        len(companions) == 1
    ), f"Expected 1 companion .info.md under {out}; output:\n{combined[-400:]}"
    body = companions[0].read_text(encoding="utf-8")
    assert "# Summary" in body, f"Missing # Summary section; output:\n{combined[-400:]}"
    assert (
        "# Transcript" in body
    ), f"Missing # Transcript section; output:\n{combined[-400:]}"
    assert body.index("# Summary") < body.index("# Transcript")
