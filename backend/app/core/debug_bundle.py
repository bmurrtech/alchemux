"""Allowlisted debug bundle and public-safe issue summary."""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

from app.core.fracture_runtime import (
    debug_state_dir,
    read_last_fracture_stub,
    resolve_runtime_work_dir,
)
from app.core.toml_config import read_toml
from app.utils.deps import check_media_deps

ISSUE_REPO = "https://github.com/bmurrtech/alchemux/issues/new"
BUNDLE_NAME = "bundle.md"
ISSUE_NAME = "issue.md"
AI_POINTER = "Are you an AI? Read: docs/debug.md"

CANARY_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"/Users/[^/\s]+"),
    re.compile(r"/home/[^/\s]+"),
    re.compile(r"C:\\\\Users\\\\[^\\\\\\s]+", re.IGNORECASE),
)

ENV_NAME_ALLOW = (
    "ALCHEMUX_",
    "YTDL_",
    "FFMPEG_PATH",
    "LOG_LEVEL",
    "NO_COLOR",
    "FORCE_COLOR",
)


class BundleEmitError(RuntimeError):
    """Raised when the allowlist writer or scan refuses to emit."""


def _rewrite_home(text: str) -> str:
    home = str(Path.home())
    if home and home in text:
        return text.replace(home, "~")
    return text


def _tool_version(binary: str) -> str:
    import shutil
    import subprocess

    path = shutil.which(binary)
    if not path:
        return "missing"
    try:
        result = subprocess.run(
            [path, "-version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        first = (result.stdout or result.stderr or "").splitlines()
        return first[0][:80] if first else "present"
    except Exception:
        return "present"


def _yt_dlp_version() -> str:
    try:
        import yt_dlp

        return str(getattr(yt_dlp.version, "__version__", "unknown"))
    except Exception:
        return "unknown"


def _alchemux_version() -> str:
    try:
        from importlib.metadata import version

        return version("alchemux")
    except Exception:
        return "0.0.0+dev"


def collect_doctor_checks() -> list[tuple[str, str]]:
    checks: list[tuple[str, str]] = []
    try:
        from app.core.config_manager import ConfigManager, get_pointer_file_path

        config = ConfigManager()
        config_dir = config.env_path.parent
        checks.append(("config_dir", "pass" if config_dir.exists() else "fail"))
        if config.toml_path.exists():
            try:
                data = read_toml(config.toml_path)
                checks.append(("config_toml", "pass" if data else "fail"))
            except Exception:
                checks.append(("config_toml", "fail"))
        else:
            checks.append(("config_toml", "fail"))
        checks.append(("env_file", "pass" if config.env_path.exists() else "fail"))
        output_dir = Path(str(config.get("paths.output_dir") or "")).expanduser()
        writable = output_dir.exists() and os.access(output_dir, os.W_OK)
        checks.append(("output_dir", "pass" if writable else "fail"))
        pointer = get_pointer_file_path()
        if pointer.exists():
            target = pointer.read_text(encoding="utf-8").strip()
            checks.append(("pointer", "pass" if Path(target).exists() else "fail"))
        else:
            checks.append(("pointer", "absent"))
    except Exception:
        checks.append(("config", "fail"))
    ffmpeg_st, ffprobe_st = check_media_deps()
    checks.append(("ffmpeg", "pass" if ffmpeg_st.found else "fail"))
    checks.append(("ffprobe", "pass" if ffprobe_st.found else "fail"))
    try:
        from app.core.hardware import probe_hardware_preinstall
        from app.core.local_ai_config import (
            DEFAULT_DIARIZER_MODEL,
            DEFAULT_HARDWARE,
            DEFAULT_STT_MODEL,
            DEFAULT_SUMMARY_MODEL,
            default_local_ai_root_dir,
            default_models_dir,
        )
        from app.core.model_registry import get_model, is_30b_stt_model
        from app.core.model_store import resolve_model_file
        from app.core.runtime_manager import (
            describe_runtime_status,
            preferred_backend_for_hardware,
        )

        rt_root = default_local_ai_root_dir()
        models_dir = default_models_dir()
        custom_store = (config.get("local_ai.model_store") or "").strip()
        hw = probe_hardware_preinstall(
            config.get("local_ai.hardware") or DEFAULT_HARDWARE
        )
        backend = preferred_backend_for_hardware(hw.backend)
        audiocpp_st = describe_runtime_status(rt_root, "audiocpp", backend=backend)
        llama_st = describe_runtime_status(rt_root, "llama", backend=backend)
        checks.append(
            (
                "local_ai_audiocpp_runtime",
                "outdated"
                if audiocpp_st.outdated
                else ("pass" if audiocpp_st.binary is not None else "absent"),
            )
        )
        checks.append(
            (
                "local_ai_llama_runtime",
                "pass"
                if (llama_st.binary is not None and llama_st.compatible)
                else (
                    "incompatible" if llama_st.source == "incompatible" else "absent"
                ),
            )
        )
        checks.append(("local_ai_backend", backend))
        stt_id = config.get("local_ai.stt_model") or DEFAULT_STT_MODEL
        stt_spec = get_model(stt_id)
        sum_spec = get_model(
            config.get("local_ai.summary_model") or DEFAULT_SUMMARY_MODEL
        )
        stt_ready = resolve_model_file(
            filename=stt_spec["filename"],
            expected_size=int(stt_spec.get("size") or 0),
            expected_sha256=str(stt_spec.get("sha256") or ""),
            models_dir=models_dir,
            custom_store=custom_store or None,
        ) is not None and all(
            resolve_model_file(
                filename=sc["filename"],
                expected_size=int(sc.get("size") or 0),
                expected_sha256=str(sc.get("sha256") or ""),
                models_dir=models_dir,
                custom_store=custom_store or None,
            )
            is not None
            for sc in stt_spec.get("sidecars") or []
        )
        sum_ready = (
            resolve_model_file(
                filename=sum_spec["filename"],
                expected_size=int(sum_spec.get("size") or 0),
                expected_sha256=str(sum_spec.get("sha256") or ""),
                models_dir=models_dir,
                custom_store=custom_store or None,
            )
            is not None
        )
        diarize_on = config.get_bool("local_ai.diarize", default=True)
        diar_status = "disabled"
        if diarize_on and is_30b_stt_model(stt_id):
            diar_status = "builtin"
        elif diarize_on:
            diar_spec = get_model(DEFAULT_DIARIZER_MODEL)
            diar_ready = (
                resolve_model_file(
                    filename=diar_spec["filename"],
                    expected_size=int(diar_spec.get("size") or 0),
                    expected_sha256=str(diar_spec.get("sha256") or ""),
                    models_dir=models_dir,
                    custom_store=custom_store or None,
                )
                is not None
            )
            diar_status = "ready" if diar_ready else "missing"
        checks.append(("local_ai_stt_model", "ready" if stt_ready else "missing"))
        checks.append(("local_ai_summary_model", "ready" if sum_ready else "missing"))
        checks.append(("local_ai_diarize", diar_status))
        auto_stt = config.get_bool("local_ai.auto_transcribe", default=False)
        auto_sum = config.get_bool("local_ai.auto_summarize", default=False)
        checks.append(("local_ai_auto_transcribe", "on" if auto_stt else "off"))
        checks.append(("local_ai_auto_summarize", "on" if auto_sum else "off"))
    except Exception:
        checks.append(("local_ai", "fail"))
    return checks


def _env_names() -> list[str]:
    names = []
    for key in sorted(os.environ):
        if key == "FFMPEG_PATH" or key.startswith(ENV_NAME_ALLOW):
            names.append(key)
    return names


def scan_public_text(text: str) -> None:
    for pattern in CANARY_PATTERNS:
        if pattern.search(text):
            raise BundleEmitError("secret scan refused to emit debug output")
    home = str(Path.home())
    if home and home in text:
        raise BundleEmitError("home path refused to emit debug output")


def build_bundle_text(work_dir: Optional[Path] = None) -> str:
    work = work_dir or resolve_runtime_work_dir()
    stub = read_last_fracture_stub(work) or {}
    ffmpeg_st, ffprobe_st = check_media_deps()
    lines = [
        "# Alchemux debug bundle",
        f"alchemux_version: {_alchemux_version()}",
        f"os: {platform.system()}",
        f"arch: {platform.machine()}",
        f"python: {platform.python_version()}",
        f"ffmpeg_found: {'yes' if ffmpeg_st.found else 'no'}",
        f"ffmpeg_version: {_tool_version('ffmpeg')}",
        f"ffprobe_found: {'yes' if ffprobe_st.found else 'no'}",
        f"ffprobe_version: {_tool_version('ffprobe')}",
        f"yt_dlp_version: {_yt_dlp_version()}",
        "doctor_checks:",
    ]
    for check_id, status in collect_doctor_checks():
        lines.append(f"  - {check_id}: {status}")
    lines.append("env_names:")
    for name in _env_names():
        lines.append(f"  - {name}")
    if stub:
        lines.append(f"fracture_code: {stub.get('code', '')}")
        lines.append(f"correlation_id: {stub.get('correlation_id', '')}")
        lines.append(f"fingerprint: {stub.get('fingerprint', '')}")
    text = _rewrite_home("\n".join(lines) + "\n")
    scan_public_text(text)
    return text


def build_issue_text(work_dir: Optional[Path] = None) -> str:
    work = work_dir or resolve_runtime_work_dir()
    stub = read_last_fracture_stub(work) or {}
    code = str(stub.get("code") or "E-INT-UNEXPECTED")
    correlation = str(stub.get("correlation_id") or "none")
    fingerprint = str(stub.get("fingerprint") or f"{code}:unknown")
    known = ""
    try:
        from app.core.fracture_registry import get_spec

        known = get_spec(code).known_issue or ""
    except Exception:
        known = ""
    title_bits = [code, f"alchemux {_alchemux_version()}", platform.system()]
    if known:
        title_bits.insert(0, known)
    lines = [
        f"Title: {' '.join(title_bits)}",
        f"Alchemux: {_alchemux_version()}",
        f"OS: {platform.system()} {platform.machine()}",
        f"Fracture: {code}",
        f"Correlation: {correlation}",
        f"Fingerprint: {fingerprint}",
        "Summary: Unexpected failure; local debug bundle reviewed separately.",
        "Attach the local bundle only after review.",
    ]
    if known:
        lines.append(f"Known issue: {known}")
    text = "\n".join(lines) + "\n"
    scan_public_text(text)
    return text


def issue_url(issue_text: str) -> str:
    title = "Alchemux debug report"
    for line in issue_text.splitlines():
        if line.startswith("Title: "):
            title = line[len("Title: ") :][:80]
            break
    fields = {
        "template": "bug.yml",
        "title": title,
        "labels": "bug",
        "version": _alchemux_version(),
        "os": f"{platform.system()} {platform.machine()}",
    }
    for line in issue_text.splitlines():
        if line.startswith("Fracture: "):
            fields["fracture_code"] = line[len("Fracture: ") :]
        if line.startswith("Summary: "):
            fields["summary"] = line[len("Summary: ") :][:120]
    query = urlencode(fields)
    url = f"{ISSUE_REPO}?{query}"
    if len(url) > 2000:
        url = f"{ISSUE_REPO}?template=bug.yml&labels=bug"
    return url


def write_debug_artifacts(work_dir: Optional[Path] = None) -> tuple[Path, Path, str]:
    work = work_dir or resolve_runtime_work_dir()
    folder = debug_state_dir(work)
    bundle_text = build_bundle_text(work)
    issue_text = build_issue_text(work)
    bundle_path = folder / BUNDLE_NAME
    issue_path = folder / ISSUE_NAME
    try:
        bundle_path.write_text(bundle_text, encoding="utf-8")
        issue_path.write_text(issue_text, encoding="utf-8")
        os.chmod(bundle_path, 0o600)
        os.chmod(issue_path, 0o600)
    except Exception as exc:
        for path in (bundle_path, issue_path):
            try:
                if path.exists():
                    path.unlink()
            except Exception:
                pass
        raise BundleEmitError("failed to write debug artifacts") from exc
    return bundle_path, issue_path, issue_url(issue_text)
