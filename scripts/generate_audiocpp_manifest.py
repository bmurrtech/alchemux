#!/usr/bin/env python3
"""Generate pinned audio.cpp manifest entries from a GitHub release tag.

Usage:
    python scripts/generate_audiocpp_manifest.py v0.9.9
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from typing import Any

REPO = "0xShug0/audio.cpp"
STABLE_SEMVER_RE = re.compile(
    r"^v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$", re.ASCII
)


def is_stable_semver_tag(tag: str) -> bool:
    """Return True only for strict stable SemVer tags (vMAJOR.MINOR.PATCH)."""
    return bool(STABLE_SEMVER_RE.fullmatch(tag.strip()))


TARGET_ASSETS: dict[str, tuple[str, list[str]]] = {
    "macos-arm64-metal": ("audio-{tag}-bin-macos-arm64-metal.tar.gz", []),
    "macos-x86_64-cpu": ("audio-{tag}-bin-macos-x64-cpu.tar.gz", []),
    "linux-x86_64-cpu": ("audio-{tag}-bin-ubuntu-x64-cpu-portable.tar.gz", []),
    "linux-x86_64-cuda": (
        "audio-{tag}-bin-ubuntu-x64-cuda12.8-colab.tar.gz",
        ["audio-{tag}-cudart-ubuntu-x64-cuda12.8.tar.gz"],
    ),
    "windows-x86_64-cpu": ("audio-{tag}-bin-windows-x64-cpu-portable.zip", []),
    "windows-x86_64-cuda": (
        "audio-{tag}-bin-windows-x64-cuda12.4.zip",
        ["audio-{tag}-cudart-windows-x64-cuda12.4.zip"],
    ),
}


def fetch_release(tag: str) -> dict[str, Any]:
    encoded_tag = urllib.parse.quote(tag, safe="")
    url = f"https://api.github.com/repos/{REPO}/releases/tags/{encoded_tag}"
    req = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "alchemux"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def build_entries(release: dict[str, Any], tag: str) -> dict[str, dict[str, Any]]:
    assets_by_name = {a["name"]: a for a in release.get("assets", [])}
    out: dict[str, dict[str, Any]] = {}
    for target, (primary_tpl, extra_tpls) in TARGET_ASSETS.items():
        primary_name = primary_tpl.format(tag=tag)
        primary = assets_by_name.get(primary_name)
        if not primary:
            continue
        primary_url = str(primary.get("browser_download_url") or "")
        if not primary_url.startswith("https://"):
            raise ValueError(f"Refusing non-HTTPS release asset URL: {primary_url}")
        digest = str(primary.get("digest") or "").removeprefix("sha256:")
        entry: dict[str, Any] = {
            "version": tag,
            "asset": primary_name,
            "url": primary_url,
            "size": int(primary["size"]),
            "sha256": digest,
            "source": "upstream-github",
        }
        extras: list[dict[str, Any]] = []
        for etpl in extra_tpls:
            ename = etpl.format(tag=tag)
            extra = assets_by_name.get(ename)
            if extra:
                extra_url = str(extra.get("browser_download_url") or "")
                if not extra_url.startswith("https://"):
                    raise ValueError(
                        f"Refusing non-HTTPS companion asset URL: {extra_url}"
                    )
                edigest = str(extra.get("digest") or "").removeprefix("sha256:")
                extras.append(
                    {
                        "asset": ename,
                        "url": extra_url,
                        "size": int(extra["size"]),
                        "sha256": edigest,
                    }
                )
        if extras:
            entry["extra_archives"] = extras
        out[target] = entry
    return out


def verify_manifest_urls(
    entries: dict[str, dict[str, Any]], timeout: int = 20
) -> list[str]:
    """Verify all primary and companion archive URLs via HTTP HEAD and non-empty SHA-256."""
    errors: list[str] = []
    missing_targets = sorted(set(TARGET_ASSETS) - set(entries))
    if missing_targets:
        errors.append(f"Missing targets in manifest: {', '.join(missing_targets)}")
    for target, entry in entries.items():
        tag = str(entry.get("version") or "")
        expected_extras = [
            tpl.format(tag=tag) for tpl in TARGET_ASSETS.get(target, ("", []))[1]
        ]
        actual_extras = {
            str(extra.get("asset") or "") for extra in entry.get("extra_archives", [])
        }
        for expected in expected_extras:
            if expected not in actual_extras:
                errors.append(
                    f"{target}: missing configured companion archive {expected}"
                )
        archives = [entry, *entry.get("extra_archives", [])]
        for item in archives:
            url = str(item.get("url") or "")
            sha = str(item.get("sha256") or "")
            if len(sha) != 64 or any(c not in "0123456789abcdefABCDEF" for c in sha):
                errors.append(f"{target}: invalid sha256 for {item.get('asset')}")
            req = urllib.request.Request(
                url, method="HEAD", headers={"User-Agent": "alchemux"}
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status not in (200, 302):
                        errors.append(f"{target}: HTTP {resp.status} for {url}")
            except Exception as exc:
                errors.append(f"{target}: HEAD failed for {url}: {exc}")
    return errors


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Generate pinned audio.cpp manifest entries from a stable SemVer GitHub release tag."
    )
    parser.add_argument("tag", help="GitHub release tag (e.g. v0.9.9)")
    parser.add_argument(
        "--allow-prerelease",
        action="store_true",
        help="Allow non-stable SemVer tags (e.g. rc/side-branch releases).",
    )
    parser.add_argument(
        "--verify-urls",
        action="store_true",
        help="Verify all 6 target URLs via HTTP HEAD and validate SHA-256 digests.",
    )
    args = parser.parse_args(argv[1:])
    tag = args.tag.strip()
    if not args.allow_prerelease and not is_stable_semver_tag(tag):
        print(
            f"Refusing non-stable SemVer tag '{tag}' (expected vMAJOR.MINOR.PATCH).",
            file=sys.stderr,
        )
        return 2
    release = fetch_release(tag)
    if not args.allow_prerelease and (
        release.get("prerelease") or release.get("draft")
    ):
        print(f"Refusing prerelease/draft GitHub release '{tag}'.", file=sys.stderr)
        return 2
    entries = build_entries(release, tag)
    if args.verify_urls:
        errors = verify_manifest_urls(entries)
        if errors:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
    print(
        json.dumps(
            {
                "tag": tag,
                "asset_count": len(release.get("assets", [])),
                "entries": entries,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
