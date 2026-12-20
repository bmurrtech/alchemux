"""
Regression tests for output-path resolution (public-safe, no network).

Focus: when multiple formats exist in the output dir, the downloader must return
the path for the expected extension (e.g., .flac should not incorrectly return .mp3).
"""

import os
import sys
import tempfile
from pathlib import Path

# Ensure `app.*` imports work when running from repo root
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.core.config_manager import ConfigManager  # noqa: E402
from app.core.downloader import MediaDownloader  # noqa: E402
from app.utils.file_utils import get_download_path, resolve_work_dir  # noqa: E402


def test_find_downloaded_file_prefers_expected_ext() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cfg_dir = Path(tmp) / "cfg"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / ".env").write_text("")
        (cfg_dir / "config.toml").write_text(
            "[paths]\n" f'output_dir = "{cfg_dir.as_posix()}"\n' 'temp_dir = "./tmp"\n'
        )

        # Point ConfigManager to a temp .env so no real user config is touched.
        config = ConfigManager(env_path=str(cfg_dir / ".env"))
        dl = MediaDownloader(config)

        # Create two candidate outputs with different extensions.
        base = cfg_dir / "artifact"
        flac = base.with_suffix(".flac")
        mp3 = base.with_suffix(".mp3")

        # Ensure both exist and are non-empty (>0 bytes).
        flac.write_bytes(b"flac-bytes")
        mp3.write_bytes(b"mp3-bytes")

        # Provide minimal ydl_opts needed by the resolver.
        ydl_opts = {"paths": {"home": str(cfg_dir)}}

        resolved = dl._find_downloaded_file(
            output_path=str(base),
            downloaded_files=[],
            ydl_opts=ydl_opts,
            expected_ext=".flac",
        )

        assert resolved is not None
        assert resolved.endswith(".flac")
        assert os.path.basename(resolved) == "artifact.flac"


def test_download_path_uses_single_alchemux_folder_under_chosen_dir() -> None:
    """Sealed files land in <chosen>/alchemux, not youtube/podcast/other folders."""
    with tempfile.TemporaryDirectory() as tmp:
        chosen = Path(tmp) / "Movies"
        path = get_download_path(str(chosen), "clip.flac")
        assert path == (chosen / "alchemux" / "clip.flac").resolve()
        assert path.parent.is_dir()


def test_legacy_temp_dir_resolves_to_hidden_config_work_dir() -> None:
    """Legacy ./tmp staging resolves to <config-dir>/.temp, not a visible media folder."""
    with tempfile.TemporaryDirectory() as tmp:
        cfg_dir = Path(tmp) / "cfg"
        cfg_dir.mkdir()
        (cfg_dir / ".env").write_text("")
        (cfg_dir / "config.toml").write_text(
            "[paths]\n" f'output_dir = "{cfg_dir.as_posix()}"\n' 'temp_dir = "./tmp"\n'
        )
        config = ConfigManager(env_path=str(cfg_dir / ".env"))
        work = resolve_work_dir(config)
        assert work == (cfg_dir / ".temp").resolve()
        assert work.is_dir()
        opts = MediaDownloader(config)._build_ydl_opts("artifact", audio_format="mp3")
        assert Path(opts["paths"]["temp"]) == work


def test_download_path_does_not_nest_alchemux_twice() -> None:
    """If the chosen output dir is already named alchemux, reuse it."""
    with tempfile.TemporaryDirectory() as tmp:
        chosen = Path(tmp) / "alchemux"
        path = get_download_path(str(chosen), "clip.flac")
        assert path == (chosen / "clip.flac").resolve()
