"""Behavior specs for dot-safe title stem and filename sanitization."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yt_dlp
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.cli.app import app  # noqa: E402
from app.core.config_manager import ConfigManager, EphemeralConfig  # noqa: E402
from app.core.downloader import MediaDownloader  # noqa: E402
from app.utils.file_utils import (  # noqa: E402
    DEFAULT_STEM_MAX_BYTES,
    DEFAULT_STEM_MAX_LENGTH,
    resolve_restrict_filenames,
    sanitize_filename,
    sanitize_title_stem,
)


@pytest.mark.parametrize(
    ("raw", "expected_restricted", "expected_unrestricted"),
    [
        (
            "My Video 2.0 Full Walkthrough",
            "My_Video_2.0_Full_Walkthrough",
            "My Video 2.0 Full Walkthrough",
        ),
        ("Title 2.0", "Title_2.0", "Title 2.0"),
        (
            "Episode 1.2.3 - The End",
            "Episode_1.2.3_-_The_End",
            "Episode 1.2.3 - The End",
        ),
        ("Demo (v2.0) — live!", "Demo_v2.0_live", "Demo (v2.0) — live!"),
        (
            "C# 101: .NET 8.0 & Friends",
            "C_101_.NET_8.0_Friends",
            "C# 101_ .NET 8.0 & Friends",
        ),
        (".hidden 2.0 title", "hidden_2.0_title", "hidden 2.0 title"),
        ("trailing.dot.", "trailing.dot", "trailing.dot"),
    ],
)
def test_title_stem_preserves_internal_dots(
    raw: str, expected_restricted: str, expected_unrestricted: str
) -> None:
    """Internal dots survive sanitization in both restricted and readable modes."""
    assert sanitize_title_stem(raw, restricted=True) == expected_restricted
    assert sanitize_title_stem(raw, restricted=False) == expected_unrestricted


def test_title_stem_accents_emojis_cjk_and_fallbacks() -> None:
    """Restricted mode folds accents and strips emojis; empty results use fallback."""
    assert (
        sanitize_title_stem("Café & Crème — 2.0", restricted=True) == "Cafe_Creme_2.0"
    )
    assert (
        sanitize_title_stem("Café & Crème — 2.0", restricted=False)
        == "Café & Crème — 2.0"
    )
    assert (
        sanitize_title_stem("50% Faster Build 🚀🔥", restricted=True)
        == "50_Faster_Build"
    )
    assert (
        sanitize_title_stem("50% Faster Build 🚀🔥", restricted=False)
        == "50% Faster Build 🚀🔥"
    )
    # Compound emoji keeps U+200D ZWJ intact in unrestricted mode.
    family = "Team 👨‍👩‍👧‍👦 2.0"
    assert "\u200d" in sanitize_title_stem(family, restricted=False)
    assert (
        sanitize_title_stem("日本語 タイトル 2.0", restricted=False)
        == "日本語 タイトル 2.0"
    )
    assert sanitize_title_stem("日本語 タイトル 2.0", restricted=True) == "2.0"

    assert sanitize_title_stem("", restricted=True) == "untitled"
    assert sanitize_title_stem("...", restricted=True) == "untitled"
    assert sanitize_title_stem("...", restricted=False) == "untitled"
    assert sanitize_title_stem("🚀🔥✨", restricted=True) == "untitled"
    assert (
        sanitize_title_stem("🚀🔥✨", restricted=True, fallback="youtube_abc123")
        == "youtube_abc123"
    )
    assert sanitize_title_stem("-leading-flag", restricted=True) == "_-leading-flag"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CON", "_CON"),
        ("con", "_con"),
        ("NUL", "_NUL"),
        ("PRN", "_PRN"),
        ("AUX", "_AUX"),
        ("COM1", "_COM1"),
        ("COM9", "_COM9"),
        ("LPT1", "_LPT1"),
        ("LPT9", "_LPT9"),
        ("NUL.2.0", "_NUL.2.0"),
        ("con.walkthrough", "_con.walkthrough"),
        ("CONCEPT", "CONCEPT"),
        ("NULLED", "NULLED"),
    ],
)
def test_title_stem_prefixes_windows_reserved_names(raw: str, expected: str) -> None:
    """Windows device names (including dotted stems) get prefixed; similar words do not."""
    assert sanitize_title_stem(raw, restricted=True) == expected
    assert sanitize_title_stem(raw, restricted=False) == expected


def test_title_stem_strips_control_and_invisible_bidi_chars() -> None:
    """Control chars, BOM/ZWSP, and bidi overrides are removed; whitespace controls become spaces."""
    dirty = "A\x00B\x1fC\x7fD\u200bE\u202eF\ufeffG\tH\nI\rJ"
    assert sanitize_title_stem(dirty, restricted=False) == "ABCDEFG H I J"
    assert sanitize_title_stem(dirty, restricted=True) == "ABCDEFG_H_I_J"


def test_title_stem_enforces_char_and_byte_caps_without_middle_slicing() -> None:
    """Long dotted titles truncate from the end and re-strip trailing dots/spaces."""
    long_dotted = "a" * 95 + " 2.0 " + "b" * 30
    res_unrestricted = sanitize_title_stem(long_dotted, restricted=False)
    assert len(res_unrestricted) <= DEFAULT_STEM_MAX_LENGTH
    assert res_unrestricted.startswith("a" * 95 + " 2.0")
    assert not res_unrestricted.endswith((".", " "))

    # Truncating right on a trailing dot must strip the trailing dot cleanly.
    dot_edge = "a" * 99 + ".bbb"
    assert sanitize_title_stem(dot_edge, restricted=True) == "a" * 99

    # Multi-byte UTF-8 caps at 180 bytes even when character count < 100.
    cjk_long = "日" * 80  # 80 chars, 240 UTF-8 bytes
    res_cjk = sanitize_title_stem(cjk_long, restricted=False)
    assert len(res_cjk.encode("utf-8")) <= DEFAULT_STEM_MAX_BYTES
    assert res_cjk == "日" * 60

    # Windows reserved name prefix still respects max_length.
    con_long = "CON." + "a" * 100
    res_con = sanitize_title_stem(con_long, restricted=True)
    assert res_con.startswith("_CON.")
    assert len(res_con) <= DEFAULT_STEM_MAX_LENGTH


def test_sanitize_filename_backward_compat_fixes() -> None:
    """Real extensions stay intact; fake dotted long titles never middle-slice."""
    assert sanitize_filename("CON.mp3") == "_CON.mp3"
    assert sanitize_filename("...") == "untitled"
    assert sanitize_filename("clip 2.0.flac") == "clip 2.0.flac"
    assert sanitize_filename("clip 2.0.flac", restricted=True) == "clip_2.0.flac"

    long_fake_ext = "a" * 190 + " 2.0 " + "b" * 30
    sanitized = sanitize_filename(long_fake_ext, max_length=200)
    assert len(sanitized) <= 200
    assert sanitized.startswith("a" * 190 + " 2.0 ")
    assert "b" * 10 not in sanitized  # tail truncated, middle preserved


def test_resolve_restrict_filenames_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Env override > config.toml media.video.restrict_filenames > EphemeralConfig/default True."""
    monkeypatch.delenv("RESTRICT_FILENAMES", raising=False)

    assert resolve_restrict_filenames(EphemeralConfig(str(tmp_path))) is True

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / ".env").write_text("", encoding="utf-8")
    (cfg_dir / "config.toml").write_text(
        "[media.video]\nrestrict_filenames = false\n", encoding="utf-8"
    )
    cfg = ConfigManager(env_path=str(cfg_dir / ".env"))
    assert resolve_restrict_filenames(cfg) is False

    monkeypatch.setenv("RESTRICT_FILENAMES", "true")
    assert resolve_restrict_filenames(cfg) is True

    monkeypatch.setenv("RESTRICT_FILENAMES", "false")
    assert resolve_restrict_filenames(EphemeralConfig(str(tmp_path))) is False


def test_downloader_wires_restrict_filenames_and_escapes_percent_in_outtmpl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Downloader respects media.video.restrict_filenames and prevents %(title)s expansion."""
    monkeypatch.delenv("RESTRICT_FILENAMES", raising=False)
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    cfg_dir.mkdir()
    out_dir.mkdir()
    (cfg_dir / ".env").write_text("", encoding="utf-8")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\ntemp_dir = ".temp"\n'
        "[media.video]\nrestrict_filenames = false\n",
        encoding="utf-8",
    )
    dl = MediaDownloader(ConfigManager(env_path=str(cfg_dir / ".env")))

    opts_tmpl = dl._build_ydl_opts("Save %(title)s here", audio_format="mp3")
    assert opts_tmpl["restrictfilenames"] is False
    assert opts_tmpl["outtmpl"] == "Save %%(title)s here/Save %%(title)s here.%(ext)s"
    with yt_dlp.YoutubeDL({**opts_tmpl, "quiet": True}) as ydl:
        fn = ydl.prepare_filename({"title": "WRONG_TITLE", "ext": "mp3", "id": "1"})
    assert "WRONG_TITLE" not in fn
    assert fn.replace("\\", "/").endswith("Save %(title)s here/Save %(title)s here.mp3")

    opts_pct = dl._build_ydl_opts("50% Faster Build", audio_format="mp3")
    with yt_dlp.YoutubeDL({**opts_pct, "quiet": True}) as ydl:
        fn_pct = ydl.prepare_filename({"title": "WRONG", "ext": "mp3", "id": "2"})
    assert fn_pct.replace("\\", "/").endswith("50% Faster Build/50% Faster Build.mp3")

    abs_base = out_dir / "50% Abs"
    opts_abs = dl._build_ydl_opts(str(abs_base), audio_format="mp3")
    assert opts_abs["outtmpl"] == "50%% Abs/50%% Abs.%(ext)s"


def _seed_distill_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    restrict_filenames: bool,
) -> tuple[Path, Path]:
    home = tmp_path / "home"
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    for d in (home, cfg_dir, out_dir):
        d.mkdir(parents=True, exist_ok=True)
    (cfg_dir / ".env").write_text("", encoding="utf-8")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\ntemp_dir = ".temp"\n'
        "[ui]\nauto_open = false\n"
        '[download]\ninfo_file = true\ninfo_file_format = "md"\n'
        '[media.audio]\nformat = "flac"\nenabled_formats = ["flac"]\n'
        f"[media.video]\nrestrict_filenames = {'true' if restrict_filenames else 'false'}\n"
        "[local_ai]\nauto_transcribe = false\nauto_summarize = false\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("RESTRICT_FILENAMES", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("app.cli.commands.distill.media_deps_ok", lambda: True)
    monkeypatch.setattr(
        "app.cli.commands.distill.enrich_sealed_metadata", lambda *_a, **_kw: True
    )
    return cfg_dir, out_dir


def test_distill_dotted_title_restricted_seals_and_overwrite_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default restrict_filenames=true keeps 2.0 intact, seals <stem>/<stem>.flac, and guards reruns."""
    _, out_dir = _seed_distill_env(tmp_path, monkeypatch, restrict_filenames=True)
    calls: list[str] = []

    def fake_extract(self, _url: str):
        return {
            "title": "My Video 2.0 Full Walkthrough",
            "id": "vid123",
            "channel": "Fixture",
            "duration": 1,
        }

    def fake_download(self, _url: str, base_path: str, **_kwargs):
        calls.append(base_path)
        stem = Path(base_path).name
        target_dir = Path(base_path).parent / stem
        target_dir.mkdir(parents=True, exist_ok=True)
        media = target_dir / f"{stem}.flac"
        media.write_bytes(b"flac-bytes")
        return True, str(media), None

    monkeypatch.setattr(MediaDownloader, "extract_metadata", fake_extract)
    monkeypatch.setattr(MediaDownloader, "download", fake_download)

    r1 = CliRunner().invoke(app, ["--plain", "https://example.invalid/dot"])
    assert r1.exit_code == 0, r1.stdout
    expected_stem = "My_Video_2.0_Full_Walkthrough"
    sealed = out_dir / "alchemux" / expected_stem / f"{expected_stem}.flac"
    info_md = out_dir / "alchemux" / expected_stem / f"{expected_stem}.info.md"
    assert sealed.is_file()
    assert info_md.is_file()
    assert len(calls) == 1

    r2 = CliRunner().invoke(app, ["--plain", "https://example.invalid/dot"])
    assert r2.exit_code == 0, r2.stdout
    assert "Output already exists" in r2.stdout
    assert len(calls) == 1


def test_distill_dotted_title_unrestricted_preserves_spaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With restrict_filenames=false, readable spaces and internal dots survive."""
    _, out_dir = _seed_distill_env(tmp_path, monkeypatch, restrict_filenames=False)

    def fake_extract(self, _url: str):
        return {
            "title": "My Video 2.0 Full Walkthrough",
            "id": "vid123",
            "channel": "Fixture",
            "duration": 1,
        }

    def fake_download(self, _url: str, base_path: str, **_kwargs):
        stem = Path(base_path).name
        target_dir = Path(base_path).parent / stem
        target_dir.mkdir(parents=True, exist_ok=True)
        media = target_dir / f"{stem}.flac"
        media.write_bytes(b"flac-bytes")
        return True, str(media), None

    monkeypatch.setattr(MediaDownloader, "extract_metadata", fake_extract)
    monkeypatch.setattr(MediaDownloader, "download", fake_download)

    r = CliRunner().invoke(app, ["--plain", "https://example.invalid/dot-free"])
    assert r.exit_code == 0, r.stdout
    expected_stem = "My Video 2.0 Full Walkthrough"
    assert (out_dir / "alchemux" / expected_stem / f"{expected_stem}.flac").is_file()
    assert (out_dir / "alchemux" / expected_stem / f"{expected_stem}.info.md").is_file()


def test_distill_emoji_only_title_uses_source_id_fallback_when_restricted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Emoji-only titles fall back to <source>_<id> under restrict_filenames=true."""
    _, out_dir = _seed_distill_env(tmp_path, monkeypatch, restrict_filenames=True)

    def fake_extract(self, _url: str):
        return {
            "title": "🚀🔥✨",
            "id": "abc123",
            "channel": "Fixture",
            "duration": 1,
        }

    def fake_download(self, _url: str, base_path: str, **_kwargs):
        stem = Path(base_path).name
        target_dir = Path(base_path).parent / stem
        target_dir.mkdir(parents=True, exist_ok=True)
        media = target_dir / f"{stem}.flac"
        media.write_bytes(b"flac-bytes")
        return True, str(media), None

    monkeypatch.setattr(MediaDownloader, "extract_metadata", fake_extract)
    monkeypatch.setattr(MediaDownloader, "download", fake_download)

    r = CliRunner().invoke(app, ["--plain", "https://youtu.be/abc123"])
    assert r.exit_code == 0, r.stdout
    expected_stem = "youtube_abc123"
    assert (out_dir / "alchemux" / expected_stem / f"{expected_stem}.flac").is_file()
    assert (out_dir / "alchemux" / expected_stem / f"{expected_stem}.info.md").is_file()
