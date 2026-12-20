"""Local debug reporting behavior specs.

Seams under test:
- fracture registry classify / CTA policy
- ``alchemux debug`` artifact writer
- ``alchemux doctor`` report CTA
"""

from __future__ import annotations

import sys
from pathlib import Path

from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.cli.app import app as root_app  # noqa: E402
from app.core.debug_bundle import (  # noqa: E402
    BundleEmitError,
    build_bundle_text,
    scan_public_text,
)
from app.core.fracture_registry import classify_failure, get_spec  # noqa: E402
from app.core.fracture_runtime import (  # noqa: E402
    emit_fracture,
    should_show_debug_cta,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
KNOWN_ISSUES = REPO_ROOT / "docs" / "known-issues.md"


def test_http_403_maps_to_known_issue_code_without_debug_cta_on_first_hit(
    tmp_path: Path, capsys
) -> None:
    code, discriminator = classify_failure(
        "ERROR: unable to download video data: HTTP Error 403: Forbidden"
    )
    assert code == "E-KI-HTTP-403"
    assert discriminator == "http_403"
    exit_code = emit_fracture(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code=code,
        discriminator=discriminator,
        work_dir=tmp_path,
    )
    captured = capsys.readouterr()
    assert exit_code == 6
    assert "E-KI-HTTP-403" in captured.err
    assert "Run alchemux debug" not in captured.err


def test_unexpected_failure_prints_internal_code_and_debug_cta(
    tmp_path: Path, capsys
) -> None:
    exit_code = emit_fracture(
        stage="main",
        message="something exploded",
        work_dir=tmp_path,
        frame_name="invoke",
    )
    captured = capsys.readouterr()
    assert exit_code == 70
    assert "E-INT-UNEXPECTED" in captured.err
    assert "Run alchemux debug to collect a local report." in captured.err
    stub = tmp_path / "debug" / "last-fracture.json"
    assert stub.is_file()
    text = stub.read_text(encoding="utf-8")
    assert "correlation_id" in text
    assert "something exploded" not in text


def test_ffmpeg_missing_does_not_cta_until_doctor_passes_and_repeats() -> None:
    assert (
        should_show_debug_cta(
            code="E-ENV-FFMPEG-MISSING",
            repeat_count=1,
            doctor_passes=False,
        )
        is False
    )
    assert (
        should_show_debug_cta(
            code="E-ENV-FFMPEG-MISSING",
            repeat_count=2,
            doctor_passes=True,
        )
        is True
    )


def test_debug_bundle_omits_home_paths_and_secret_values(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    text = build_bundle_text(tmp_path)
    assert str(Path.home()) not in text
    assert "S3_SECRET_KEY=" not in text
    scan_public_text(text)


def test_secret_scan_refuses_canary_email() -> None:
    try:
        scan_public_text("contact me at canary.user@example.com")
    except BundleEmitError:
        return
    raise AssertionError("scan should refuse canary email")


def test_debug_command_writes_bundle_and_prints_url(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "config.toml").write_text("[paths]\noutput_dir = './downloads'\n")
    (cfg / ".env").write_text("")
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))
    runner = CliRunner()
    result = runner.invoke(root_app, ["debug"])
    assert result.exit_code == 0
    assert "Are you an AI? Read: docs/debug.md" in result.stdout
    assert "issues/new" in result.stdout
    bundle = cfg / ".temp" / "debug" / "bundle.md"
    issue = cfg / ".temp" / "debug" / "issue.md"
    # work dir may resolve via config; accept either layout
    if not bundle.exists():
        artifacts = list(tmp_path.rglob("bundle.md"))
        assert artifacts, result.stdout
        bundle = artifacts[0]
        issue = bundle.with_name("issue.md")
    assert bundle.is_file()
    assert issue.is_file()
    issue_text = issue.read_text(encoding="utf-8")
    assert str(Path.home()) not in issue_text


def test_debug_plain_after_command_is_accepted(tmp_path: Path, monkeypatch) -> None:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "config.toml").write_text("[paths]\noutput_dir = './downloads'\n")
    (cfg / ".env").write_text("")
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))
    runner = CliRunner()
    from app.cli.argv_normalize import normalize_argv

    assert normalize_argv(["alchemux", "debug", "--plain"]) == [
        "alchemux",
        "--plain",
        "debug",
    ]
    result = runner.invoke(
        root_app,
        ["debug"],
        env={"ALCHEMUX_CONFIG_DIR": str(cfg)},
    )
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.exit_code == 0
    assert "Are you an AI? Read: docs/debug.md" in combined


def test_doctor_prints_debug_cta(tmp_path: Path, monkeypatch) -> None:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "config.toml").write_text("[paths]\noutput_dir = './out'\n")
    (cfg / ".env").write_text("")
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))
    runner = CliRunner()
    result = runner.invoke(
        root_app,
        ["doctor"],
        env={"ALCHEMUX_CONFIG_DIR": str(cfg)},
        input="n\n",
    )
    combined = (result.stdout or "") + (result.stderr or "")
    assert result.exit_code == 0
    assert "alchemux debug" in combined


def test_registry_known_issue_ids_exist_in_known_issues_doc() -> None:
    text = KNOWN_ISSUES.read_text(encoding="utf-8")
    from app.core.fracture_registry import REGISTRY

    for spec in REGISTRY.values():
        if spec.known_issue:
            assert spec.known_issue in text


def test_unavailable_youtube_video_maps_to_input_not_found() -> None:
    code, _ = classify_failure("ERROR: [youtube] thisid: This video is unavailable")
    assert code == "E-IN-NOT-FOUND"


def test_usage_invalid_url_never_shows_debug_cta() -> None:
    spec = get_spec("E-USE-INVALID-URL")
    assert spec.fracture_class == "usage"
    assert (
        should_show_debug_cta(code=spec.code, repeat_count=3, doctor_passes=True)
        is False
    )
