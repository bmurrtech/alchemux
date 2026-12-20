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
def test_live_probe_records_outcome(
    name: str, url: str, tmp_path: Path
) -> None:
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
