#!/usr/bin/env python3
"""Generate pinned audio.cpp manifest entries from a GitHub release tag.

Usage:
    python scripts/generate_audiocpp_manifest.py v0.9.9
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from typing import Any

REPO = "0xShug0/audio.cpp"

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


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: generate_audiocpp_manifest.py <tag>", file=sys.stderr)
        return 2
    tag = argv[1].strip()
    release = fetch_release(tag)
    entries = build_entries(release, tag)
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
