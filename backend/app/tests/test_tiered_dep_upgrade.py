"""Unit tests for scripts/tiered_dep_upgrade.py cascading 3-pass upgrade runner."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "tiered_dep_upgrade.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("tiered_dep_upgrade", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _lock(pkgs: dict[str, str]) -> str:
    blocks = ["version = 1\n"]
    for name in sorted(pkgs):
        blocks.append(f'[[package]]\nname = "{name}"\nversion = "{pkgs[name]}"\n')
    return "\n".join(blocks)


def test_cascading_pass1_pass_pass2_fail_reverts_only_pass2_pass3_pass(
    tmp_path: Path,
) -> None:
    mod = _load_module()
    lock_path = tmp_path / "uv.lock"
    state = {"yt-dlp": "1.0", "typer": "1.0", "boto3": "1.0"}
    lock_path.write_text(_lock(state), encoding="utf-8")
    calls: list[list[str]] = []

    def fake_runner(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[:2] == ["uv", "lock"]:
            current = mod.parse_lock_versions((cwd / "uv.lock").read_text("utf-8"))
            if "boto3" in cmd or "--upgrade" in cmd:
                current["boto3"] = "2.0"
            elif "yt-dlp" in cmd:
                current["yt-dlp"] = "2.0"
            elif "typer" in cmd:
                current["typer"] = "2.0"
            (cwd / "uv.lock").write_text(_lock(current), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if "pytest" in cmd:
            current = mod.parse_lock_versions((cwd / "uv.lock").read_text("utf-8"))
            if current.get("typer") == "2.0":
                return subprocess.CompletedProcess(
                    cmd, 1, "FAILED test_cli.py::test_help\n", ""
                )
            return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    report = mod.run_tiered_upgrades(
        tmp_path, runner=fake_runner, prek_cmd_fn=lambda: ["prek", "run", "--all-files"]
    )
    assert report.changed is True
    assert report.any_failed is True
    assert [p.status for p in report.passes] == ["passed", "failed", "passed"]
    assert report.passes[0].deltas == ["yt-dlp: 1.0 -> 2.0"]
    assert report.passes[1].failed_step == "pytest"
    assert "test_cli.py" in report.passes[1].error_tail
    assert report.passes[2].deltas == ["boto3: 1.0 -> 2.0"]
    # Because pass2 failed, pass3 must scope to explicit packages instead of bare --upgrade.
    lock_cmds = [c for c in calls if c[:2] == ["uv", "lock"]]
    assert "--upgrade" not in lock_cmds[2]
    assert "boto3" in lock_cmds[2]

    final_versions = mod.parse_lock_versions(lock_path.read_text("utf-8"))
    assert final_versions == {"yt-dlp": "2.0", "typer": "1.0", "boto3": "2.0"}

    md = mod.render_markdown_report(report)
    assert "`pass1_critical_security`" in md and "**passed**" in md
    assert "`pass2_core_cli_media`" in md and "**failed**" in md
    assert "`pass3_cloud_dev`" in md and "**passed**" in md
    assert "yt-dlp: 1.0 -> 2.0" in md
    assert "Reverted (failed at `pytest`)" in md


def test_all_up_to_date_skips_tests_and_reports_no_change(tmp_path: Path) -> None:
    mod = _load_module()
    (tmp_path / "uv.lock").write_text(_lock({"yt-dlp": "1.0"}), encoding="utf-8")
    seen_pytest = False

    def fake_runner(cmd: list[str], _cwd: Path) -> subprocess.CompletedProcess[str]:
        nonlocal seen_pytest
        if "pytest" in cmd:
            seen_pytest = True
        return subprocess.CompletedProcess(cmd, 0, "", "")

    report = mod.run_tiered_upgrades(tmp_path, runner=fake_runner)
    assert report.changed is False
    assert report.any_failed is False
    assert seen_pytest is False
    assert [p.status for p in report.passes] == [
        "up-to-date",
        "up-to-date",
        "up-to-date",
    ]


def test_pass1_fail_still_allows_pass2_and_writes_json_md_reports(
    tmp_path: Path,
) -> None:
    mod = _load_module()
    lock_path = tmp_path / "uv.lock"
    lock_path.write_text(_lock({"yt-dlp": "1.0", "mutagen": "1.0"}), encoding="utf-8")

    def fake_runner(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["uv", "lock"]:
            current = mod.parse_lock_versions((cwd / "uv.lock").read_text("utf-8"))
            if "yt-dlp" in cmd:
                current["yt-dlp"] = "2.0"
            elif "mutagen" in cmd:
                current["mutagen"] = "2.0"
            (cwd / "uv.lock").write_text(_lock(current), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if "prek" in cmd:
            current = mod.parse_lock_versions((cwd / "uv.lock").read_text("utf-8"))
            if current.get("yt-dlp") == "2.0":
                return subprocess.CompletedProcess(cmd, 1, "ruff error\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    report = mod.run_tiered_upgrades(
        tmp_path, runner=fake_runner, prek_cmd_fn=lambda: ["prek", "run", "--all-files"]
    )
    assert report.changed is True
    assert report.any_failed is True
    assert [p.status for p in report.passes] == ["failed", "passed", "up-to-date"]
    assert mod.parse_lock_versions(lock_path.read_text("utf-8")) == {
        "yt-dlp": "1.0",
        "mutagen": "2.0",
    }

    json_out = tmp_path / "out" / "report.json"
    md_out = tmp_path / "out" / "report.md"
    json_out.parent.mkdir()
    json_out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    md_out.write_text(mod.render_markdown_report(report), encoding="utf-8")
    loaded = json.loads(json_out.read_text("utf-8"))
    assert loaded["changed"] is True and loaded["any_failed"] is True
    assert "mutagen: 1.0 -> 2.0" in md_out.read_text("utf-8")


def test_cooldown_flags_apply_per_tier_and_cve_mode_bypasses_pass1() -> None:
    from datetime import datetime, timezone

    mod = _load_module()
    fixed_now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
    pass1, pass2, pass3 = mod.DEFAULT_TIERS

    cmd1 = mod._lock_upgrade_cmd(pass1, apply_cooldowns=True, now=fixed_now)
    assert "--exclude-newer" not in cmd1
    assert "yt-dlp=2026-12-27T12:00:00Z" in cmd1

    cmd1_cve = mod._lock_upgrade_cmd(
        pass1, apply_cooldowns=True, cve_mode=True, now=fixed_now
    )
    assert "--exclude-newer" not in cmd1_cve
    assert "--exclude-newer-package" not in cmd1_cve

    cmd2 = mod._lock_upgrade_cmd(pass2, apply_cooldowns=True, now=fixed_now)
    assert "--exclude-newer" not in cmd2
    assert "typer=2026-12-23T12:00:00Z" in cmd2

    cmd3 = mod._lock_upgrade_cmd(
        pass3, apply_cooldowns=True, cve_mode=True, now=fixed_now
    )
    assert cmd3[cmd3.index("--exclude-newer") + 1] == "2026-12-21T12:00:00Z"
    assert "yt-dlp=false" in cmd3
    assert "typer=2026-12-23T12:00:00Z" in cmd3
