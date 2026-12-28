#!/usr/bin/env python3
"""Programmatic 3-pass cascading dependency upgrade runner for Alchemux.

Runs three ordered upgrade passes against ``uv.lock`` so a breaking change in a
lower-priority tier never blocks critical or security upgrades:

1. ``pass1_critical_security``: yt-dlp, yt-dlp-ejs, cryptography, urllib3, requests, certifi
2. ``pass2_core_cli_media``: typer, rich, InquirerPy, mutagen, platformdirs, pyperclip, python-dotenv, tomli-w, tomlkit
3. ``pass3_cloud_dev``: boto3, google-cloud-storage, pytest (runs full ``uv lock --upgrade`` to cover transitives)

For each pass, if ``uv.lock`` changes, the runner syncs and executes pytest +
prek. Passing tiers stay stacked in ``uv.lock``; failing tiers are reverted
independently while keeping earlier passing tiers intact.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence

CommandRunner = Callable[[list[str], Path], subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class TierSpec:
    name: str
    description: str
    packages: tuple[str, ...]
    upgrade_all: bool = False
    cooldown_days: int = 0


DEFAULT_TIERS: tuple[TierSpec, ...] = (
    TierSpec(
        name="pass1_critical_security",
        description="Critical / Security (yt-dlp, TLS, crypto, HTTP)",
        packages=(
            "yt-dlp",
            "yt-dlp-ejs",
            "cryptography",
            "urllib3",
            "requests",
            "certifi",
        ),
        cooldown_days=1,
    ),
    TierSpec(
        name="pass2_core_cli_media",
        description="Core CLI & Metadata (typer, rich, mutagen, config)",
        packages=(
            "typer",
            "rich",
            "InquirerPy",
            "mutagen",
            "platformdirs",
            "pyperclip",
            "python-dotenv",
            "tomli-w",
            "tomlkit",
        ),
        cooldown_days=5,
    ),
    TierSpec(
        name="pass3_cloud_dev",
        description="Cloud SDKs, Dev & Remaining Transitives",
        packages=("boto3", "google-cloud-storage", "pytest"),
        upgrade_all=True,
        cooldown_days=7,
    ),
)


@dataclass
class PassResult:
    name: str
    description: str
    status: str  # "up-to-date" | "passed" | "failed"
    deltas: list[str] = field(default_factory=list)
    failed_step: str = ""
    error_tail: str = ""


@dataclass
class UpgradeReport:
    changed: bool
    any_failed: bool
    passes: list[PassResult]

    def to_dict(self) -> dict:
        return {
            "changed": self.changed,
            "any_failed": self.any_failed,
            "passes": [asdict(p) for p in self.passes],
        }


def _default_runner(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        check=False,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )


def _tail_lines(text: str, limit: int = 40) -> str:
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    return "\n".join(lines[-limit:])


def parse_lock_versions(lock_text: str) -> dict[str, str]:
    """Return ``{package_name: version}`` from a ``uv.lock`` TOML string."""
    if not lock_text.strip():
        return {}
    data = tomllib.loads(lock_text)
    versions: dict[str, str] = {}
    for pkg in data.get("package") or []:
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or "").strip()
        version = str(pkg.get("version") or "").strip()
        if name and version:
            versions[name] = version
    return versions


def compute_lock_deltas(before_text: str, after_text: str) -> list[str]:
    """Format sorted package additions, removals, and version bumps between two lockfiles."""
    before = parse_lock_versions(before_text)
    after = parse_lock_versions(after_text)
    deltas: list[str] = []
    for name in sorted(set(before) | set(after)):
        old = before.get(name)
        new = after.get(name)
        if old == new:
            continue
        if old is None:
            deltas.append(f"{name}: added {new}")
        elif new is None:
            deltas.append(f"{name}: removed {old}")
        else:
            deltas.append(f"{name}: {old} -> {new}")
    return deltas


def _exclude_newer_cutoff(
    cooldown_days: int, *, now: Optional[datetime] = None
) -> Optional[str]:
    if cooldown_days <= 0:
        return None
    ref = now or datetime.now(timezone.utc)
    cutoff = ref - timedelta(days=cooldown_days)
    return cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")


def _lock_upgrade_cmd(
    tier: TierSpec,
    *,
    prior_failed: bool = False,
    apply_cooldowns: bool = False,
    cve_mode: bool = False,
    now: Optional[datetime] = None,
    all_tiers: Sequence[TierSpec] = DEFAULT_TIERS,
) -> list[str]:
    if tier.upgrade_all and not prior_failed:
        cmd = ["uv", "lock", "--upgrade"]
    else:
        cmd = ["uv", "lock"]
        for pkg in tier.packages:
            cmd.extend(["--upgrade-package", pkg])
    if apply_cooldowns:
        if tier.upgrade_all and not prior_failed:
            cutoff = _exclude_newer_cutoff(tier.cooldown_days, now=now)
            if cutoff:
                cmd.extend(["--exclude-newer", cutoff])
            # Preserve earlier tiers' shorter/bypassed cooldowns so Pass 3 never
            # downgrades packages already accepted by Pass 1 or Pass 2.
            for other in all_tiers:
                if other.name == tier.name:
                    continue
                other_days = (
                    0
                    if (cve_mode and other.name == "pass1_critical_security")
                    else other.cooldown_days
                )
                other_cutoff = _exclude_newer_cutoff(other_days, now=now) or "false"
                for pkg in other.packages:
                    cmd.extend(["--exclude-newer-package", f"{pkg}={other_cutoff}"])
        else:
            days = (
                0
                if (cve_mode and tier.name == "pass1_critical_security")
                else tier.cooldown_days
            )
            cutoff = _exclude_newer_cutoff(days, now=now)
            if cutoff:
                for pkg in tier.packages:
                    cmd.extend(["--exclude-newer-package", f"{pkg}={cutoff}"])
    return cmd


def _prek_cmd() -> list[str]:
    if shutil.which("prek") is not None:
        return ["prek", "run", "--all-files"]
    return ["uvx", "prek", "run", "--all-files"]


def run_tiered_upgrades(
    repo_root: Path,
    *,
    tiers: Sequence[TierSpec] = DEFAULT_TIERS,
    policy_tiers: Optional[Sequence[TierSpec]] = None,
    skip_prek: bool = False,
    apply_cooldowns: bool = False,
    cve_mode: bool = False,
    now: Optional[datetime] = None,
    runner: CommandRunner = _default_runner,
    prek_cmd_fn: Callable[[], list[str]] = _prek_cmd,
) -> UpgradeReport:
    """Execute cascading tiered upgrades on ``repo_root / 'uv.lock'``."""
    lock_path = repo_root / "uv.lock"
    if not lock_path.is_file():
        raise FileNotFoundError(f"uv.lock not found at {lock_path}")

    initial_lock = lock_path.read_text(encoding="utf-8")
    results: list[PassResult] = []
    cooldown_policy = policy_tiers if policy_tiers is not None else DEFAULT_TIERS

    for tier in tiers:
        prev_lock = lock_path.read_text(encoding="utf-8")
        prior_failed = any(r.status == "failed" for r in results)
        lock_cmd = _lock_upgrade_cmd(
            tier,
            prior_failed=prior_failed,
            apply_cooldowns=apply_cooldowns,
            cve_mode=cve_mode,
            now=now,
            all_tiers=cooldown_policy,
        )
        lock_res = runner(lock_cmd, repo_root)
        if lock_res.returncode != 0:
            lock_path.write_text(prev_lock, encoding="utf-8")
            results.append(
                PassResult(
                    name=tier.name,
                    description=tier.description,
                    status="failed",
                    failed_step="uv lock",
                    error_tail=_tail_lines(
                        f"{lock_res.stdout or ''}\n{lock_res.stderr or ''}"
                    ),
                )
            )
            continue

        after_lock = lock_path.read_text(encoding="utf-8")
        if after_lock == prev_lock:
            results.append(
                PassResult(
                    name=tier.name,
                    description=tier.description,
                    status="up-to-date",
                )
            )
            continue

        deltas = compute_lock_deltas(prev_lock, after_lock)
        checks: list[tuple[str, list[str]]] = [
            ("uv sync", ["uv", "sync", "--group", "dev", "--frozen"]),
            (
                "pytest",
                [
                    "uv",
                    "run",
                    "--group",
                    "dev",
                    "python",
                    "-m",
                    "pytest",
                    "backend/app/tests",
                    "-q",
                ],
            ),
        ]
        if not skip_prek:
            checks.append(("prek", prek_cmd_fn()))

        failed_step = ""
        error_tail = ""
        for step_name, cmd in checks:
            res = runner(cmd, repo_root)
            if res.returncode != 0:
                failed_step = step_name
                error_tail = _tail_lines(f"{res.stdout or ''}\n{res.stderr or ''}")
                break

        if failed_step:
            lock_path.write_text(prev_lock, encoding="utf-8")
            runner(["uv", "sync", "--group", "dev", "--frozen"], repo_root)
            results.append(
                PassResult(
                    name=tier.name,
                    description=tier.description,
                    status="failed",
                    deltas=deltas,
                    failed_step=failed_step,
                    error_tail=error_tail,
                )
            )
        else:
            results.append(
                PassResult(
                    name=tier.name,
                    description=tier.description,
                    status="passed",
                    deltas=deltas,
                )
            )

    final_lock = lock_path.read_text(encoding="utf-8")
    return UpgradeReport(
        changed=(final_lock != initial_lock),
        any_failed=any(r.status == "failed" for r in results),
        passes=results,
    )


def render_markdown_report(report: UpgradeReport) -> str:
    """Render a concise GitHub-flavored Markdown report for PR bodies and job summaries."""
    lines = [
        "## Tiered Dependency Upgrade Report",
        "",
        f"- **uv.lock updated:** {'yes' if report.changed else 'no'}",
        f"- **Any pass failed:** {'yes' if report.any_failed else 'no'}",
        "",
        "| Pass | Scope | Status | Packages |",
        "|------|-------|--------|----------|",
    ]
    for p in report.passes:
        count = f"{len(p.deltas)} change(s)" if p.deltas else "—"
        lines.append(f"| `{p.name}` | {p.description} | **{p.status}** | {count} |")

    for p in report.passes:
        if p.status == "passed" and p.deltas:
            lines.extend(["", f"### `{p.name}` — Applied", ""])
            for delta in p.deltas:
                lines.append(f"- `{delta}`")
        elif p.status == "failed":
            lines.extend(
                [
                    "",
                    f"### `{p.name}` — Reverted (failed at `{p.failed_step}`)",
                    "",
                ]
            )
            if p.deltas:
                lines.append("Attempted changes (reverted):")
                for delta in p.deltas:
                    lines.append(f"- `{delta}`")
                lines.append("")
            if p.error_tail:
                lines.extend(["```text", p.error_tail, "```"])

    return "\n".join(lines).rstrip() + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run cascading 3-pass uv.lock upgrades with automatic per-tier revert."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root containing uv.lock (default: parent of scripts/).",
    )
    parser.add_argument(
        "--skip-prek",
        action="store_true",
        help="Skip prek checks after pytest.",
    )
    parser.add_argument(
        "--tier",
        action="append",
        choices=[t.name for t in DEFAULT_TIERS],
        default=None,
        help="Optional tier name(s) to run (default: all 3 passes in order).",
    )
    parser.add_argument(
        "--apply-cooldowns",
        action="store_true",
        help="Apply per-tier --exclude-newer release soak windows (1d/5d/7d).",
    )
    parser.add_argument(
        "--cve-mode",
        action="store_true",
        help="With --apply-cooldowns, bypass the 1-day soak on pass1_critical_security.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write JSON report.",
    )
    parser.add_argument(
        "--markdown-out",
        type=Path,
        default=None,
        help="Optional path to write Markdown report.",
    )
    args = parser.parse_args(argv)

    selected_tiers = (
        tuple(t for t in DEFAULT_TIERS if t.name in set(args.tier))
        if args.tier
        else DEFAULT_TIERS
    )
    report = run_tiered_upgrades(
        args.repo_root.resolve(),
        tiers=selected_tiers,
        policy_tiers=DEFAULT_TIERS,
        skip_prek=bool(args.skip_prek),
        apply_cooldowns=bool(args.apply_cooldowns),
        cve_mode=bool(args.cve_mode),
    )
    md = render_markdown_report(report)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
    if args.markdown_out is not None:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(md, encoding="utf-8")
    sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
