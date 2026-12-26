"""Manifest-driven manager for Alchemux's audio.cpp runtime and system llama-cli check.

Design contract:
- Managed ``audio.cpp`` binaries live under ``<app_data>/runtimes/audiocpp/<target>``,
  never inside a custom user ``model_store``.
- Archives are SHA-256 verified before extraction, extracted safely (rejecting
  path traversal and escaping symlinks), and installed atomically while preserving
  sibling shared libraries (.dylib / .so / .dll) and their relative layout.
- Multi-archive CUDA targets extract companion cudart libraries into the same
  staging directory before the atomic swap.
- Explicit env override ``ALCHEMUX_AUDIOCPP_BIN`` is supported for dev/troubleshooting
  (no silent PATH/Homebrew fallback for ``audio.cpp``).
- ``llama.cpp`` (``llama-cli``) is an optional **system prerequisite** resolved from
  ``PATH`` (or explicit ``ALCHEMUX_LLAMA_BIN``). Alchemux never downloads or executes
  legacy ``<app_data>/runtimes/llama/`` binaries.
- Installed managed ``audio.cpp`` binaries are never silently swapped mid-run; pin
  mismatches report ``outdated=True`` for ``doctor`` to upgrade on TTY consent.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Union

PathLike = Union[str, Path]

RUNTIME_VERSION = "0003-1"
AUDIOCPP_RELEASE = "v0.9.9"

AUDIOCPP_BIN_ENV = "ALCHEMUX_AUDIOCPP_BIN"
LLAMA_BIN_ENV = "ALCHEMUX_LLAMA_BIN"

REQUIRED_LLAMA_FLAGS = ("--jinja", "--reasoning")
INSTALL_LLAMA_URL = "https://llama.app/"

# Flip to "optimized_v1" only after Phase A benchmark confirms speed + parity on x86-64 CPU.
AUDIOCPP_X64_CPU_BACKEND_IMPL = ""

REQUIRED_AUDIOCPP_FAMILIES = frozenset(
    {"silero_vad", "nemotron_asr", "nemotron_3_diar", "nemotron_transcribe"}
)

_LINKER_ERROR_MARKERS = (
    "dyld:",
    "library not loaded",
    "cannot open shared object file",
    "error while loading shared libraries",
    "image not found",
)


class RuntimeInstallError(RuntimeError):
    """Actionable failure when locating, downloading, or validating a runtime."""


@dataclass(frozen=True)
class RuntimeStatus:
    engine: str
    target: str
    backend: str
    binary: Optional[Path]
    source: str  # "override" | "managed" | "path" | "incompatible" | "missing" | "invalid-override"
    version: str
    detail: str = ""
    installed_version: str = ""
    outdated: bool = False
    compatible: bool = True


# Pinned runtime manifest (generated from GitHub release digests).
RUNTIME_MANIFEST: dict[tuple[str, str], dict[str, Any]] = {
    ("audiocpp", "macos-arm64-metal"): {
        "version": AUDIOCPP_RELEASE,
        "asset": f"audio-{AUDIOCPP_RELEASE}-bin-macos-arm64-metal.tar.gz",
        "url": (
            f"https://github.com/0xShug0/audio.cpp/releases/download/"
            f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-bin-macos-arm64-metal.tar.gz"
        ),
        "size": 46786811,
        "sha256": "bf02f66333e74a22cf30423e9780e4a00f6de9c61ca3236073895c3ef4098e25",
        "source": "upstream-github",
    },
    ("audiocpp", "macos-x86_64-cpu"): {
        "version": AUDIOCPP_RELEASE,
        "asset": f"audio-{AUDIOCPP_RELEASE}-bin-macos-x64-cpu.tar.gz",
        "url": (
            f"https://github.com/0xShug0/audio.cpp/releases/download/"
            f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-bin-macos-x64-cpu.tar.gz"
        ),
        "size": 49718387,
        "sha256": "41bcd24b96cfc76e8e7fbe3622cbae846008826d15da76f737f89adffda185fc",
        "source": "upstream-github",
    },
    ("audiocpp", "linux-x86_64-cpu"): {
        "version": AUDIOCPP_RELEASE,
        "asset": f"audio-{AUDIOCPP_RELEASE}-bin-ubuntu-x64-cpu-portable.tar.gz",
        "url": (
            f"https://github.com/0xShug0/audio.cpp/releases/download/"
            f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-bin-ubuntu-x64-cpu-portable.tar.gz"
        ),
        "size": 81688095,
        "sha256": "a5bd44b4b24f59fd2ad04f9ae9910c53ed6212cfda90ccdf045bad4fc2ad388f",
        "source": "upstream-github",
    },
    ("audiocpp", "linux-x86_64-cuda"): {
        "version": AUDIOCPP_RELEASE,
        "asset": f"audio-{AUDIOCPP_RELEASE}-bin-ubuntu-x64-cuda12.8-colab.tar.gz",
        "url": (
            f"https://github.com/0xShug0/audio.cpp/releases/download/"
            f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-bin-ubuntu-x64-cuda12.8-colab.tar.gz"
        ),
        "size": 238870287,
        "sha256": "75d16b23bbfa6deca87ce5c9ca3933cf97831f0bbd7b6ea8738feb8b5e078312",
        "source": "upstream-github",
        "colab_gated": True,
        "extra_archives": [
            {
                "asset": f"audio-{AUDIOCPP_RELEASE}-cudart-ubuntu-x64-cuda12.8.tar.gz",
                "url": (
                    f"https://github.com/0xShug0/audio.cpp/releases/download/"
                    f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-cudart-ubuntu-x64-cuda12.8.tar.gz"
                ),
                "size": 787024834,
                "sha256": "b46bc4a875e74e773a216946a80b57f81c669a7181ec65975aae1d5671cbef41",
            }
        ],
    },
    ("audiocpp", "windows-x86_64-cpu"): {
        "version": AUDIOCPP_RELEASE,
        "asset": f"audio-{AUDIOCPP_RELEASE}-bin-windows-x64-cpu-portable.zip",
        "url": (
            f"https://github.com/0xShug0/audio.cpp/releases/download/"
            f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-bin-windows-x64-cpu-portable.zip"
        ),
        "size": 42075187,
        "sha256": "ff5bd6f59d5ab11b765f0b1253df74da63b4edf153845d68064ddfa2decc410f",
        "source": "upstream-github",
    },
    ("audiocpp", "windows-x86_64-cuda"): {
        "version": AUDIOCPP_RELEASE,
        "asset": f"audio-{AUDIOCPP_RELEASE}-bin-windows-x64-cuda12.4.zip",
        "url": (
            f"https://github.com/0xShug0/audio.cpp/releases/download/"
            f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-bin-windows-x64-cuda12.4.zip"
        ),
        "size": 479185945,
        "sha256": "76410953f6097e766d4d2c7898839da9de444da4ce47e0853f9caeca9c512645",
        "source": "upstream-github",
        "extra_archives": [
            {
                "asset": f"audio-{AUDIOCPP_RELEASE}-cudart-windows-x64-cuda12.4.zip",
                "url": (
                    f"https://github.com/0xShug0/audio.cpp/releases/download/"
                    f"{AUDIOCPP_RELEASE}/audio-{AUDIOCPP_RELEASE}-cudart-windows-x64-cuda12.4.zip"
                ),
                "size": 607273675,
                "sha256": "e395a4bbbb25222abc8af420d5cc29f8dedd0795a23ee3bd675c737572338dc4",
            }
        ],
    },
    ("audiocpp", "linux-arm64-cpu"): {
        "version": AUDIOCPP_RELEASE,
        "asset": "",
        "url": "",
        "size": 0,
        "sha256": "",
        "source": "unsupported",
    },
    ("audiocpp", "windows-arm64-cpu"): {
        "version": AUDIOCPP_RELEASE,
        "asset": "",
        "url": "",
        "size": 0,
        "sha256": "",
        "source": "unsupported",
    },
}


def _norm_os(os_name: str) -> str:
    value = os_name.lower()
    if value.startswith("darwin") or value == "macos":
        return "macos"
    if value.startswith("win"):
        return "windows"
    return "linux"


def _norm_arch(arch: str) -> str:
    value = arch.lower()
    if value in ("arm64", "aarch64"):
        return "arm64"
    return "x86_64"


def _binary_name(engine: str, os_key: str) -> str:
    if engine == "audiocpp":
        base = "audiocpp_cli"
    elif engine == "llama":
        base = "llama-cli"
    else:
        base = f"{engine}-cli"
    return f"{base}.exe" if os_key == "windows" else base


def select_runtime_artifact(
    *,
    engine: str,
    os_name: Optional[str] = None,
    arch: Optional[str] = None,
    metal: bool = False,
    backend: Optional[str] = None,
) -> dict[str, Any]:
    os_key = _norm_os(os_name or platform.system())
    arch_key = _norm_arch(arch or platform.machine())
    resolved_backend = "cpu"
    if backend in ("cuda", "metal", "cpu"):
        if backend == "metal" and os_key == "macos" and arch_key == "arm64":
            resolved_backend = "metal"
        elif (
            backend == "cuda"
            and os_key in ("linux", "windows")
            and arch_key == "x86_64"
        ):
            resolved_backend = "cuda"
        else:
            resolved_backend = "cpu"
    elif metal and os_key == "macos" and arch_key == "arm64":
        resolved_backend = "metal"

    target = f"{os_key}-{arch_key}-{resolved_backend}"
    entry = RUNTIME_MANIFEST.get((engine, target), {})
    extras = list(entry.get("extra_archives") or [])
    total_size = int(entry.get("size") or 0) + sum(
        int(e.get("size") or 0) for e in extras
    )
    return {
        "engine": engine,
        "os": os_key,
        "arch": arch_key,
        "backend": resolved_backend,
        "target": target,
        "binary": _binary_name(engine, os_key),
        "version": str(entry.get("version") or RUNTIME_VERSION),
        "asset": str(entry.get("asset") or ""),
        "url": str(entry.get("url") or ""),
        "size": total_size,
        "archive_size": int(entry.get("size") or 0),
        "sha256": str(entry.get("sha256") or ""),
        "extra_archives": extras,
        "source": str(entry.get("source") or "unconfigured"),
        "colab_gated": bool(entry.get("colab_gated", False)),
    }


def runtime_dir(runtime_root: PathLike, artifact: dict[str, Any]) -> Path:
    root = Path(runtime_root)
    if root.name == "runtimes":
        return root / artifact["engine"] / artifact["target"]
    return root / "runtimes" / artifact["engine"] / artifact["target"]


def prefer_metal(
    *,
    os_name: Optional[str] = None,
    arch: Optional[str] = None,
) -> bool:
    artifact = select_runtime_artifact(
        engine="audiocpp", os_name=os_name, arch=arch, metal=True
    )
    return artifact["backend"] == "metal"


def detect_llama_install_command() -> str:
    """Return one tailored install command for optional ``llama.cpp`` (detect-only)."""
    os_key = _norm_os(platform.system())
    if os_key == "macos":
        if shutil.which("brew"):
            return "brew install llama.cpp"
        return "curl -LsSf https://llama.app/install.sh | sh"
    if os_key == "windows":
        if shutil.which("winget"):
            return "winget install ggml.llamacpp"
        return "irm https://llama.app/install.ps1 | iex"
    return "curl -LsSf https://llama.app/install.sh | sh"


def detect_llama_upgrade_command() -> str:
    """Return one tailored upgrade command for optional ``llama.cpp`` (detect-only)."""
    os_key = _norm_os(platform.system())
    if os_key == "macos" and shutil.which("brew"):
        return "brew upgrade llama.cpp"
    if os_key == "windows" and shutil.which("winget"):
        return "winget upgrade ggml.llamacpp"
    return detect_llama_install_command()


def llama_install_hint_lines() -> list[str]:
    """Human-readable install/upgrade hint lines for optional ``llama-cli``."""
    cmd = detect_llama_install_command()
    return [
        "Install or upgrade llama.cpp using the command below:",
        "",
        f"  {cmd}",
        "",
        "More options:",
        f"  {INSTALL_LLAMA_URL}",
    ]


def check_llama_cli_compatibility(
    binary: Path, *, timeout: float = 10.0
) -> tuple[bool, str]:
    """Probe ``llama-cli --help`` for flags required by Alchemux summarization."""
    try:
        help_cmd = [str(binary), "--help"]
        if os.name == "nt" and binary.suffix.lower() in {".bat", ".cmd"}:
            help_cmd = ["cmd.exe", "/c", str(binary), "--help"]
        result = subprocess.run(
            help_cmd,
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            cwd=str(binary.parent),
        )
    except OSError as exc:
        return False, f"llama-cli failed to launch ({binary}): {exc}"
    except subprocess.TimeoutExpired:
        return False, f"llama-cli --help timed out ({binary})."

    combined = f"{result.stdout or ''}\n{result.stderr or ''}"
    missing = [flag for flag in REQUIRED_LLAMA_FLAGS if flag not in combined]
    if missing:
        cmd = detect_llama_upgrade_command()
        return (
            False,
            f"llama-cli ({binary}) is missing required flag(s): {', '.join(missing)}. "
            f"Upgrade llama.cpp (`{cmd}` or {INSTALL_LLAMA_URL}).",
        )
    return True, ""


def find_legacy_llama_runtime_dir(runtime_root: PathLike) -> Optional[Path]:
    """Return legacy ``<app_data>/runtimes/llama`` if it exists and is non-empty."""
    root = Path(runtime_root)
    candidate = (
        root / "llama" if root.name == "runtimes" else root / "runtimes" / "llama"
    )
    if not candidate.is_dir():
        return None
    try:
        if any(candidate.iterdir()):
            return candidate
    except OSError:
        return None
    return None


def preferred_backend_for_hardware(hw_backend: str) -> str:
    if hw_backend == "cuda":
        return "cuda"
    if hw_backend == "metal":
        return "metal"
    return "cpu"


def _override_env_name(engine: str) -> str:
    if engine == "audiocpp":
        return AUDIOCPP_BIN_ENV
    return LLAMA_BIN_ENV


def _resolve_override_binary(engine: str) -> tuple[Optional[Path], str]:
    """Return (path, status_detail) when an explicit override env var is configured."""
    env_name = _override_env_name(engine)
    raw = (os.getenv(env_name) or "").strip()
    if not raw:
        return None, ""
    candidate = Path(raw).expanduser()
    if not candidate.is_file():
        return None, f"{env_name} points to missing file: {candidate}"
    if os.name != "nt" and not os.access(candidate, os.X_OK):
        return None, f"{env_name} is not executable: {candidate}"
    return candidate, f"{env_name} (unsupported custom override)"


def _read_manifest_version(dest_dir: Path) -> str:
    manifest_file = dest_dir / "manifest.json"
    if not manifest_file.is_file():
        return ""
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
        return str(data.get("version") or "").strip()
    except Exception:
        return ""


def _binary_from_installed_dir(dest_dir: Path, binary_name: str) -> Optional[Path]:
    if not dest_dir.is_dir():
        return None
    manifest_file = dest_dir / "manifest.json"
    if manifest_file.is_file():
        try:
            data = json.loads(manifest_file.read_text(encoding="utf-8"))
            rel = str(data.get("binary_relpath") or "").strip()
            if rel:
                dest_resolved = dest_dir.resolve()
                candidate = (dest_dir / rel).resolve()
                try:
                    candidate.relative_to(dest_resolved)
                except ValueError:
                    candidate = None
                if candidate is not None and candidate.is_file():
                    return candidate
        except Exception:
            pass
    direct = dest_dir / binary_name
    if direct.is_file():
        return direct
    return _find_extracted_binary(dest_dir, binary_name)


def find_runtime_binary(
    runtime_root: PathLike,
    engine: str,
    *,
    metal: bool = False,
    backend: Optional[str] = None,
) -> Optional[Path]:
    """Locate ``audiocpp`` (override/managed only) or compatible ``llama-cli`` (override/PATH only)."""
    if engine == "llama":
        status = describe_runtime_status(
            runtime_root, "llama", metal=metal, backend=backend
        )
        return (
            status.binary if (status.binary is not None and status.compatible) else None
        )

    override_path, override_err = _resolve_override_binary(engine)
    if override_path is not None:
        return override_path
    if override_err:
        return None

    artifact = select_runtime_artifact(engine=engine, metal=metal, backend=backend)
    found = _binary_from_installed_dir(
        runtime_dir(runtime_root, artifact), artifact["binary"]
    )
    if found is not None:
        return found

    if artifact["backend"] != "cpu":
        cpu = select_runtime_artifact(engine=engine, backend="cpu")
        cpu_found = _binary_from_installed_dir(
            runtime_dir(runtime_root, cpu), cpu["binary"]
        )
        if cpu_found is not None:
            return cpu_found
    return None


def _describe_llama_status() -> RuntimeStatus:
    """Resolve optional system ``llama-cli`` from ``ALCHEMUX_LLAMA_BIN`` or ``PATH``."""
    override_path, override_detail = _resolve_override_binary("llama")
    if override_detail and override_path is None:
        return RuntimeStatus(
            engine="llama",
            target="system",
            backend="system",
            binary=None,
            source="invalid-override",
            version="system",
            detail=override_detail,
            compatible=False,
        )

    if override_path is not None:
        candidate = override_path
        source = "override"
        detail = override_detail
    else:
        found = shutil.which("llama-cli")
        if not found:
            cmd = detect_llama_install_command()
            return RuntimeStatus(
                engine="llama",
                target="system",
                backend="system",
                binary=None,
                source="missing",
                version="system",
                detail=(
                    f"llama-cli not found on PATH. Install llama.cpp "
                    f"(`{cmd}` or {INSTALL_LLAMA_URL}) or set {LLAMA_BIN_ENV}."
                ),
                compatible=False,
            )
        candidate = Path(found)
        source = "path"
        detail = ""

    ok, compat_err = check_llama_cli_compatibility(candidate)
    if not ok:
        return RuntimeStatus(
            engine="llama",
            target="system",
            backend="system",
            binary=candidate,
            source="incompatible",
            version="system",
            detail=compat_err,
            compatible=False,
        )
    return RuntimeStatus(
        engine="llama",
        target="system",
        backend="system",
        binary=candidate,
        source=source,
        version="system",
        detail=detail,
        compatible=True,
    )


def describe_runtime_status(
    runtime_root: PathLike,
    engine: str,
    *,
    metal: Optional[bool] = None,
    backend: Optional[str] = None,
) -> RuntimeStatus:
    """Return deterministic, diagnosable status for doctor/debug."""
    if engine == "llama":
        return _describe_llama_status()

    if backend is not None:
        artifact = select_runtime_artifact(engine=engine, backend=backend)
    else:
        want_metal = prefer_metal() if metal is None else metal
        artifact = select_runtime_artifact(engine=engine, metal=want_metal)

    override_path, override_detail = _resolve_override_binary(engine)
    if override_path is not None:
        return RuntimeStatus(
            engine=engine,
            target=artifact["target"],
            backend=artifact["backend"],
            binary=override_path,
            source="override",
            version="override",
            detail=override_detail,
        )
    if override_detail:
        return RuntimeStatus(
            engine=engine,
            target=artifact["target"],
            backend=artifact["backend"],
            binary=None,
            source="invalid-override",
            version=artifact["version"],
            detail=override_detail,
        )

    dest = runtime_dir(runtime_root, artifact)
    managed = _binary_from_installed_dir(dest, artifact["binary"])
    if managed is not None:
        installed_ver = _read_manifest_version(dest)
        outdated = bool(installed_ver and installed_ver != artifact["version"])
        detail = (
            f"{engine} update available ({installed_ver} -> {artifact['version']}) — "
            "run `alchemux doctor`"
            if outdated
            else ""
        )
        return RuntimeStatus(
            engine=engine,
            target=artifact["target"],
            backend=artifact["backend"],
            binary=managed,
            source="managed",
            version=artifact["version"],
            detail=detail,
            installed_version=installed_ver,
            outdated=outdated,
        )

    if artifact["backend"] != "cpu":
        cpu = select_runtime_artifact(engine=engine, backend="cpu")
        cpu_dest = runtime_dir(runtime_root, cpu)
        cpu_managed = _binary_from_installed_dir(cpu_dest, cpu["binary"])
        if cpu_managed is not None:
            installed_ver = _read_manifest_version(cpu_dest)
            outdated = bool(installed_ver and installed_ver != cpu["version"])
            detail = (
                f"{engine} update available ({installed_ver} -> {cpu['version']}) — "
                "run `alchemux doctor`"
                if outdated
                else "cpu fallback"
            )
            return RuntimeStatus(
                engine=engine,
                target=cpu["target"],
                backend="cpu",
                binary=cpu_managed,
                source="managed",
                version=cpu["version"],
                detail=detail,
                installed_version=installed_ver,
                outdated=outdated,
            )

    return RuntimeStatus(
        engine=engine,
        target=artifact["target"],
        backend=artifact["backend"],
        binary=None,
        source="missing",
        version=artifact["version"],
        detail=_missing_runtime_hint(engine, artifact),
    )


def _missing_runtime_hint(engine: str, artifact: dict[str, Any]) -> str:
    if engine == "audiocpp" and artifact["source"] == "unsupported":
        return (
            f"Local STT is unavailable on this platform ({artifact['target']}). "
            "Media seals still succeed."
        )
    if not artifact.get("url"):
        return (
            f"No managed {engine} runtime artifact is configured for "
            f"{artifact['target']}."
        )
    return f"Run `alchemux doctor` or `alchemux setup` to download {artifact['asset']}."


def list_audiocpp_loaders(binary: Path, *, timeout: float = 15.0) -> set[str]:
    """Return loader family names advertised by ``audiocpp_cli --list-loaders``."""
    try:
        result = subprocess.run(
            [str(binary), "--list-loaders"],
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            cwd=str(binary.parent),
        )
    except Exception:
        return set()
    if result.returncode != 0:
        return set()
    families: set[str] = set()
    for line in (result.stdout or "").splitlines():
        token = line.strip().split()[0] if line.strip() else ""
        token = token.rstrip(",:")
        if token and token.replace("_", "").isalnum():
            families.add(token)
    return families


def find_bundled_silero_vad(binary: Path) -> Optional[Path]:
    """Locate ``silero_vad_16k.safetensors`` bundled inside an audio.cpp install."""
    candidates = [
        binary.parent
        / "assets"
        / "framework"
        / "models"
        / "silero_vad"
        / "silero_vad_16k.safetensors",
        binary.parent.parent
        / "assets"
        / "framework"
        / "models"
        / "silero_vad"
        / "silero_vad_16k.safetensors",
    ]
    for cand in candidates:
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_runtime_binary(binary: Path) -> None:
    """Smoke-check that an extracted executable loads its shared libraries and runs."""
    if not binary.is_file():
        raise RuntimeInstallError(f"Runtime binary not found: {binary}")
    if os.name != "nt":
        binary.chmod(binary.stat().st_mode | 0o755)
    try:
        result = subprocess.run(
            [str(binary), "--help"],
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=15,
            cwd=str(binary.parent),
        )
    except OSError as exc:
        raise RuntimeInstallError(f"Runtime binary failed to launch: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeInstallError(
            f"Runtime binary timed out during validation: {binary}"
        ) from exc

    combined = f"{result.stdout or ''}\n{result.stderr or ''}".lower()
    for marker in _LINKER_ERROR_MARKERS:
        if marker in combined:
            raise RuntimeInstallError(
                f"Runtime binary missing required shared library ({marker}): {binary}"
            )
    if result.returncode not in (0, 1):
        snippet = (result.stderr or result.stdout or "").strip()[:200]
        raise RuntimeInstallError(
            f"Runtime binary validation exited with {result.returncode}: {snippet}"
        )


def _extract_archive(archive: Path, dest_dir: Path) -> None:
    """Extract .zip or .tar.gz safely, preserving relative symlinks inside dest_dir."""
    dest_resolved = dest_dir.resolve()

    def _within_dest(candidate: Path) -> bool:
        try:
            candidate.resolve().relative_to(dest_resolved)
            return True
        except ValueError:
            return False

    name_lower = archive.name.lower()
    if name_lower.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                target = dest_resolved / info.filename
                if not _within_dest(target):
                    raise ValueError(f"unsafe archive path: {info.filename}")
            zf.extractall(dest_resolved)
        return

    with tarfile.open(archive, "r:*") as tf:
        members = tf.getmembers()
        for member in members:
            if member.isdev() or member.isfifo():
                raise ValueError(f"unsafe special file in archive: {member.name}")
            parts = Path(member.name).parts
            if any(part == ".." for part in parts) or Path(member.name).is_absolute():
                raise ValueError(f"unsafe archive path: {member.name}")
            target = dest_resolved / member.name
            if not _within_dest(target):
                raise ValueError(f"unsafe archive path: {member.name}")
            if member.issym() or member.islnk():
                link_base = target.parent if member.issym() else dest_resolved
                link_target = (link_base / member.linkname).resolve()
                if not _within_dest(link_target):
                    raise ValueError(
                        f"unsafe archive link: {member.name} -> {member.linkname}"
                    )
        tf.extractall(dest_resolved, filter="tar")


def _find_extracted_binary(dest_dir: Path, binary_name: str) -> Optional[Path]:
    direct = dest_dir / binary_name
    if direct.is_file():
        return direct
    for path in sorted(dest_dir.rglob(binary_name)):
        if path.is_file():
            return path
    return None


def install_runtime_archive(
    archive_path: PathLike,
    runtime_root: PathLike,
    *,
    engine: str,
    metal: bool = False,
    backend: Optional[str] = None,
    expected_sha256: str = "",
    extra_archives: Optional[list[tuple[PathLike, str]]] = None,
    version: Optional[str] = None,
    source: str = "archive",
    validator: Optional[Callable[[Path], None]] = None,
) -> Path:
    """Verify, safely extract, validate, and atomically install a runtime archive.

    Preserves sibling shared libraries (.dylib/.so/.dll) and their relative layout.
    """
    if engine == "llama":
        raise RuntimeInstallError(
            "llama.cpp is an optional system prerequisite and is not managed or "
            f"downloaded by Alchemux. Install it via `{detect_llama_install_command()}` "
            f"or {INSTALL_LLAMA_URL}."
        )
    archive = Path(archive_path).expanduser().resolve()
    if not archive.is_file():
        raise RuntimeInstallError(f"Runtime archive not found: {archive}")
    actual_sha = _sha256_file(archive)
    if expected_sha256 and actual_sha != expected_sha256.lower():
        raise RuntimeInstallError(
            f"Runtime archive checksum mismatch for {archive.name}: "
            f"expected {expected_sha256[:12]}..., got {actual_sha[:12]}..."
        )

    artifact = select_runtime_artifact(engine=engine, metal=metal, backend=backend)
    dest_dir = runtime_dir(runtime_root, artifact)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)

    staging_dir = Path(
        tempfile.mkdtemp(prefix=f".{dest_dir.name}-staging-", dir=str(dest_dir.parent))
    )
    backup_dir: Optional[Path] = None
    try:
        _extract_archive(archive, staging_dir)
        for extra_path, extra_sha in extra_archives or []:
            ep = Path(extra_path).expanduser().resolve()
            if not ep.is_file():
                raise RuntimeInstallError(f"Companion runtime archive missing: {ep}")
            got = _sha256_file(ep)
            if extra_sha and got != extra_sha.lower():
                raise RuntimeInstallError(
                    f"Companion runtime archive checksum mismatch for {ep.name}"
                )
            _extract_archive(ep, staging_dir)

        binary = _find_extracted_binary(staging_dir, artifact["binary"])
        if binary is None:
            raise RuntimeInstallError(
                f"Archive {archive.name} did not contain {artifact['binary']}"
            )
        if os.name != "nt":
            binary.chmod(binary.stat().st_mode | 0o755)

        check_fn = validator or validate_runtime_binary
        check_fn(binary)

        rel_binary = binary.resolve().relative_to(staging_dir.resolve()).as_posix()
        manifest_payload = {
            "engine": engine,
            "target": artifact["target"],
            "backend": artifact["backend"],
            "version": version or artifact["version"],
            "binary_relpath": rel_binary,
            "archive": archive.name,
            "sha256": actual_sha,
            "source": source,
        }
        (staging_dir / "manifest.json").write_text(
            json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8"
        )

        # Atomic-ish swap with rollback on failure.
        if dest_dir.exists():
            backup_dir = dest_dir.parent / f".{dest_dir.name}-backup-{os.getpid()}"
            if backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
            os.replace(dest_dir, backup_dir)
        os.replace(staging_dir, dest_dir)
        if backup_dir and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        return (dest_dir / rel_binary).resolve()
    except Exception as exc:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        if backup_dir and backup_dir.exists() and not dest_dir.exists():
            os.replace(backup_dir, dest_dir)
        if isinstance(exc, RuntimeInstallError):
            raise
        raise RuntimeInstallError(f"Runtime install failed: {exc}") from exc


def install_runtime_binary(
    runtime_root: PathLike,
    engine: str,
    *,
    metal: bool = False,
    backend: Optional[str] = None,
    force_upgrade: bool = False,
    progress: Optional[Callable[[int, Optional[int]], None]] = None,
    validator: Optional[Callable[[Path], None]] = None,
) -> Path:
    """Locate or download+verify+install a managed runtime binary, raising on error."""
    if engine == "llama":
        raise RuntimeInstallError(
            "llama.cpp is an optional system prerequisite and is not managed or "
            f"downloaded by Alchemux. Install it via `{detect_llama_install_command()}` "
            f"or {INSTALL_LLAMA_URL}."
        )
    override_path, override_detail = _resolve_override_binary(engine)
    if override_path is not None:
        return override_path
    if override_detail:
        raise RuntimeInstallError(override_detail)

    if not force_upgrade:
        found = find_runtime_binary(runtime_root, engine, metal=metal, backend=backend)
        if found is not None:
            return found

    artifact = select_runtime_artifact(engine=engine, metal=metal, backend=backend)
    if not artifact.get("url") and artifact["backend"] != "cpu":
        cpu_art = select_runtime_artifact(engine=engine, backend="cpu")
        if cpu_art.get("url"):
            artifact = cpu_art

    url = str(artifact.get("url") or "")
    expected_sha = str(artifact.get("sha256") or "")
    asset = str(artifact.get("asset") or "")
    if not url:
        raise RuntimeInstallError(_missing_runtime_hint(engine, artifact))
    if not expected_sha:
        raise RuntimeInstallError(
            f"Refusing to install unverified runtime {asset}: missing pinned SHA-256."
        )

    root_path = Path(runtime_root)
    dest_dir = runtime_dir(root_path, artifact)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    archive = dest_dir.parent / f".download-{asset}"
    extra_downloads: list[tuple[Path, str]] = []
    try:
        from app.core.model_download import download_file

        download_file(
            url,
            archive,
            expected_sha256=expected_sha,
            progress=progress,
        )
        for extra in artifact.get("extra_archives") or []:
            extra_asset = str(extra.get("asset") or "")
            extra_url = str(extra.get("url") or "")
            extra_sha = str(extra.get("sha256") or "")
            if not extra_url or not extra_sha:
                raise RuntimeInstallError(
                    f"Missing pinned companion archive metadata for {extra_asset}"
                )
            extra_dest = dest_dir.parent / f".download-{extra_asset}"
            extra_downloads.append((extra_dest, extra_sha))
            download_file(
                extra_url,
                extra_dest,
                expected_sha256=extra_sha,
                progress=progress,
            )

        return install_runtime_archive(
            archive,
            root_path,
            engine=engine,
            backend=artifact["backend"],
            expected_sha256=expected_sha,
            extra_archives=extra_downloads,
            version=artifact["version"],
            source=artifact["source"],
            validator=validator,
        )
    except RuntimeInstallError:
        raise
    except Exception as exc:
        raise RuntimeInstallError(
            f"Failed to download/install {engine} runtime ({asset}): {exc}"
        ) from exc
    finally:
        if archive.exists():
            try:
                archive.unlink()
            except OSError:
                pass
        for ep, _ in extra_downloads:
            if ep.exists():
                try:
                    ep.unlink()
                except OSError:
                    pass


def upgrade_runtime_binary(
    runtime_root: PathLike,
    engine: str,
    *,
    metal: bool = False,
    backend: Optional[str] = None,
    progress: Optional[Callable[[int, Optional[int]], None]] = None,
    validator: Optional[Callable[[Path], None]] = None,
) -> Path:
    """Atomically replace an outdated managed runtime with the pinned release."""
    return install_runtime_binary(
        runtime_root,
        engine,
        metal=metal,
        backend=backend,
        force_upgrade=True,
        progress=progress,
        validator=validator,
    )


def ensure_runtime_binary(
    runtime_root: PathLike,
    engine: str,
    *,
    metal: bool = False,
    backend: Optional[str] = None,
) -> Optional[Path]:
    """Soft-fail wrapper returning Path or None when runtime is unavailable."""
    try:
        return install_runtime_binary(
            runtime_root, engine, metal=metal, backend=backend
        )
    except RuntimeInstallError:
        return None
