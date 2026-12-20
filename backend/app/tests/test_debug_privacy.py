"""Privacy and fail-closed contracts for local debug reporting.

Seams under test:
- alchemux debug artifact writer
- secret scan tripwire
- issue URL budget
"""

from __future__ import annotations

import sys
from pathlib import Path

from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.cli.app import app as root_app  # noqa: E402
from app.core.debug_bundle import (  # noqa: E402
    BundleEmitError,
    issue_url,
    write_debug_artifacts,
)
from app.core.fracture_runtime import emit_fracture  # noqa: E402

CANARIES = (
    "ghp_" + ("A" * 36),
    "Authorization: Bearer super-secret-token",
    "canary.user@example.com",
    "signed=1&X-Amz-Signature=deadbeef",
)


def _seed_config(cfg: Path) -> None:
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "config.toml").write_text(
        "[paths]\noutput_dir = './downloads'\n"
        f"# planted {CANARIES[0]}\n"
    )
    (cfg / ".env").write_text(
        f"S3_SECRET_KEY={CANARIES[0]}\n"
        f"NOTE={CANARIES[1]}\n"
    )


def test_debug_report_omits_planted_canaries(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    cfg = tmp_path / "cfg"
    home = tmp_path / "home" / "canary-user"
    _seed_config(cfg)
    home.mkdir(parents=True)
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GITHUB_TOKEN", CANARIES[0])
    work = cfg / ".temp"
    work.mkdir(parents=True)
    emit_fracture(
        stage="main",
        message=" ".join(CANARIES) + f" {home}",
        work_dir=work,
        frame_name="invoke",
    )
    capsys.readouterr()
    runner = CliRunner()
    result = runner.invoke(
        root_app,
        ["--plain", "debug"],
        env={"ALCHEMUX_CONFIG_DIR": str(cfg), "HOME": str(home)},
    )
    combined = (result.stdout or "") + (result.stderr or "")
    artifacts = list(cfg.rglob("issue.md")) + list(cfg.rglob("bundle.md"))
    texts = [combined] + [path.read_text(encoding="utf-8") for path in artifacts]
    blob = "\n".join(texts)
    for canary in CANARIES:
        assert canary not in blob
    assert str(home) not in blob
    assert "canary-user" not in blob


def test_secret_scan_hit_leaves_no_debug_artifacts(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = tmp_path / "cfg"
    _seed_config(cfg)
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))

    def boom(_text: str) -> None:
        raise BundleEmitError("secret scan refused to emit debug output")

    monkeypatch.setattr("app.core.debug_bundle.scan_public_text", boom)
    runner = CliRunner()
    result = runner.invoke(
        root_app,
        ["--plain", "debug"],
        env={"ALCHEMUX_CONFIG_DIR": str(cfg)},
    )
    assert result.exit_code == 70
    assert list(cfg.rglob("bundle.md")) == []
    assert list(cfg.rglob("issue.md")) == []


def test_partial_write_unlinks_debug_artifacts(
    tmp_path: Path, monkeypatch
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    original = Path.write_text

    def flaky(self: Path, *args, **kwargs):
        if self.name == "issue.md":
            raise OSError("disk full")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", flaky)
    try:
        write_debug_artifacts(work)
    except BundleEmitError:
        pass
    else:
        raise AssertionError("partial write should fail closed")
    folder = work / "debug"
    assert not (folder / "bundle.md").exists()
    assert not (folder / "issue.md").exists()


def test_issue_url_stays_within_budget_and_truncates_stably() -> None:
    long_issue = (
        "Title: " + ("VeryLongTitle" * 40) + "\n"
        "Fracture: E-INT-UNEXPECTED\n"
        "Summary: " + ("error " * 80) + "\n"
    )
    first = issue_url(long_issue)
    second = issue_url(long_issue)
    assert first == second
    assert len(first) <= 2000


def test_second_debug_run_overwrites_first_bundle(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = tmp_path / "cfg"
    _seed_config(cfg)
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg))
    runner = CliRunner()
    first = runner.invoke(
        root_app,
        ["--plain", "debug"],
        env={"ALCHEMUX_CONFIG_DIR": str(cfg)},
    )
    assert first.exit_code == 0
    bundles = list(cfg.rglob("bundle.md"))
    assert bundles
    bundle = bundles[0]
    bundle.write_text("STALE-FIRST-RUN\n", encoding="utf-8")
    second = runner.invoke(
        root_app,
        ["--plain", "debug"],
        env={"ALCHEMUX_CONFIG_DIR": str(cfg)},
    )
    assert second.exit_code == 0
    text = bundle.read_text(encoding="utf-8")
    assert "STALE-FIRST-RUN" not in text
    assert "Alchemux debug bundle" in text
