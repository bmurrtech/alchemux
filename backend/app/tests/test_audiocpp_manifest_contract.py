"""Contract tests for pinned audio.cpp runtime manifest and release tag validation."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

from app.core.runtime_manager import AUDIOCPP_RELEASE, RUNTIME_MANIFEST

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[3] / "scripts" / "generate_audiocpp_manifest.py"
)


def _load_manifest_script():
    spec = importlib.util.spec_from_file_location(
        "generate_audiocpp_manifest", _SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_stable_semver_tag_rejects_nightlies_and_side_branches() -> None:
    mod = _load_manifest_script()
    assert mod.is_stable_semver_tag("v0.9.9") is True
    assert mod.is_stable_semver_tag("v1.0.0") is True
    assert mod.is_stable_semver_tag("v0.9.8-mr3-acemusic") is False
    assert mod.is_stable_semver_tag("v0.9.9-rc1") is False
    assert mod.is_stable_semver_tag("v0.09.9") is False
    assert mod.is_stable_semver_tag("v1\u0662.0.0") is False
    assert mod.is_stable_semver_tag("nightly") is False
    assert mod.is_stable_semver_tag("0.9.9") is False


def test_pinned_runtime_manifest_covers_all_six_targets_with_valid_digests() -> None:
    mod = _load_manifest_script()
    assert mod.is_stable_semver_tag(AUDIOCPP_RELEASE)

    expected_targets = {
        "macos-arm64-metal",
        "macos-x86_64-cpu",
        "linux-x86_64-cpu",
        "linux-x86_64-cuda",
        "windows-x86_64-cpu",
        "windows-x86_64-cuda",
    }
    expected_cuda_companions = {
        "linux-x86_64-cuda": {
            f"audio-{AUDIOCPP_RELEASE}-cudart-ubuntu-x64-cuda12.8.tar.gz"
        },
        "windows-x86_64-cuda": {
            f"audio-{AUDIOCPP_RELEASE}-cudart-windows-x64-cuda12.4.zip"
        },
    }
    manifest_targets = {
        target
        for (engine, target), entry in RUNTIME_MANIFEST.items()
        if engine == "audiocpp" and entry.get("source") != "unsupported"
    }
    assert manifest_targets == expected_targets

    for target in sorted(expected_targets):
        entry = RUNTIME_MANIFEST[("audiocpp", target)]
        assert entry["version"] == AUDIOCPP_RELEASE
        if target in expected_cuda_companions:
            actual_companions = {
                str(extra.get("asset") or "")
                for extra in entry.get("extra_archives", [])
            }
            assert actual_companions == expected_cuda_companions[target]
        archives = [entry, *entry.get("extra_archives", [])]
        for item in archives:
            url = str(item.get("url") or "")
            sha = str(item.get("sha256") or "")
            assert url.startswith("https://github.com/0xShug0/audio.cpp/releases/")
            assert AUDIOCPP_RELEASE in url
            assert len(sha) == 64
            assert all(c in "0123456789abcdefABCDEF" for c in sha)
            assert int(item.get("size") or 0) > 0


@pytest.mark.live
@pytest.mark.skipif(
    os.getenv("ALCHEMUX_LIVE", "").lower() not in {"1", "true", "yes"},
    reason="set ALCHEMUX_LIVE=1 to verify remote audio.cpp release asset URLs",
)
def test_live_pinned_audiocpp_manifest_urls_return_ok() -> None:
    mod = _load_manifest_script()
    entries = {
        target: entry
        for (engine, target), entry in RUNTIME_MANIFEST.items()
        if engine == "audiocpp" and entry.get("source") != "unsupported"
    }
    errors = mod.verify_manifest_urls(entries)
    assert errors == []
