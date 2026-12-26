"""Zero-dependency hardware probing and tier selection for local AI.

Pre-install probes use ``nvidia-smi`` (short timeout) and OS stdlib RAM calls
(no ``psutil``). Post-install probes prefer a single-shot
``audiocpp_cli --list-devices --json`` call (defensively parsed).
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

DEFAULT_TIER_A_MARGIN_BYTES = 2_000_000_000
DEFAULT_TIER_B_VRAM_FLOOR_BYTES = 8_000_000_000
DEFAULT_TIER_B_RAM_MARGIN_BYTES = 2_000_000_000
DEFAULT_METAL_30B_MARGIN_BYTES = 4_000_000_000
METAL_SUMMARY_MIN_RAM_BYTES = 16 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class HardwareInfo:
    """Immutable snapshot of detected compute and memory."""

    backend: str  # "cuda" | "metal" | "cpu"
    gpu_name: str = ""
    device_index: Optional[int] = None
    vram_total_bytes: int = 0
    vram_free_bytes: Optional[int] = None
    ram_total_bytes: int = 0
    ram_free_bytes: Optional[int] = None
    source: str = "stdlib"


def normalize_hardware_pref(raw: Optional[str]) -> str:
    """Normalize ``local_ai.hardware`` to ``auto`` or ``cpu``."""
    val = (raw or "auto").strip().lower()
    return "cpu" if val == "cpu" else "auto"


def detect_total_ram_bytes() -> int:
    """Return physical RAM in bytes using stdlib only, or 0 if unavailable."""
    try:
        if sys.platform == "win32":

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return int(stat.ullTotalPhys)
            return 0
        page_size = os.sysconf("SC_PAGE_SIZE")
        pages = os.sysconf("SC_PHYS_PAGES")
        if page_size > 0 and pages > 0:
            return int(page_size * pages)
    except Exception:
        return 0
    return 0


def _is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine().lower() in (
        "arm64",
        "aarch64",
    )


def _parse_nvidia_smi_output(raw: str) -> Optional[tuple[int, str, int, int]]:
    """Parse CSV lines from nvidia-smi and pick the GPU with the most free VRAM."""
    best: Optional[tuple[int, str, int, int]] = None
    for line in (raw or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            idx = int(parts[0])
            name = parts[1]
            total_mib = int(float(parts[2]))
            free_mib = int(float(parts[3]))
        except (ValueError, TypeError):
            continue
        total_bytes = total_mib * 1024 * 1024
        free_bytes = free_mib * 1024 * 1024
        if best is None or free_bytes > best[3]:
            best = (idx, name, total_bytes, free_bytes)
    return best


def probe_nvidia_smi(timeout: float = 3.0) -> Optional[tuple[int, str, int, int]]:
    """Return ``(index, name, total_bytes, free_bytes)`` for best NVIDIA GPU or None."""
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except Exception:
        return None
    if result.returncode != 0:
        return None
    return _parse_nvidia_smi_output(result.stdout or "")


def probe_hardware_preinstall(
    hardware_pref: str = "auto",
    *,
    nvidia_probe=probe_nvidia_smi,
    ram_probe=detect_total_ram_bytes,
    apple_silicon: Optional[bool] = None,
) -> HardwareInfo:
    """Zero-dependency pre-install probe to pick runtime archive and setup tier."""
    pref = normalize_hardware_pref(hardware_pref)
    ram_total = max(0, int(ram_probe() or 0))
    if pref == "cpu":
        return HardwareInfo(
            backend="cpu",
            ram_total_bytes=ram_total,
            source="override-cpu",
        )

    gpu = nvidia_probe()
    if gpu is not None:
        idx, name, vram_total, vram_free = gpu
        return HardwareInfo(
            backend="cuda",
            gpu_name=name,
            device_index=idx,
            vram_total_bytes=vram_total,
            vram_free_bytes=vram_free,
            ram_total_bytes=ram_total,
            source="nvidia-smi",
        )

    is_metal = _is_apple_silicon() if apple_silicon is None else bool(apple_silicon)
    if is_metal:
        return HardwareInfo(
            backend="metal",
            gpu_name="Apple Silicon",
            device_index=0,
            vram_total_bytes=ram_total,
            ram_total_bytes=ram_total,
            source="macos-unified",
        )

    return HardwareInfo(
        backend="cpu",
        ram_total_bytes=ram_total,
        source="stdlib-cpu",
    )


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        ival = int(value)
    except (TypeError, ValueError):
        return None
    return ival if ival >= 0 else None


def parse_audiocpp_devices_json(raw: str) -> Optional[HardwareInfo]:
    """Defensively parse ``audiocpp_cli --list-devices --json`` stdout.

    Checks ``schema_version == 1``, ignores unknown fields, treats
    ``memory: null`` as unknown, ignores ``type == "igpu"`` for tier decisions,
    and selects the CUDA/Metal GPU with the most free memory.
    """
    text = (raw or "").strip()
    if not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        return None
    devices = payload.get("devices")
    if not isinstance(devices, list):
        return None

    ram_total = 0
    ram_free: Optional[int] = None
    best_gpu: Optional[dict[str, Any]] = None
    best_gpu_score = -1

    for dev in devices:
        if not isinstance(dev, dict):
            continue
        dev_type = str(dev.get("type") or "").strip().lower()
        backend = str(dev.get("backend") or "").strip().lower()
        mem = dev.get("memory")
        total_b = (
            _int_or_none(mem.get("total_bytes")) if isinstance(mem, dict) else None
        )
        free_b = _int_or_none(mem.get("free_bytes")) if isinstance(mem, dict) else None

        if dev_type == "cpu" or backend == "cpu":
            if total_b is not None:
                ram_total = max(ram_total, total_b)
            if free_b is not None:
                ram_free = free_b if ram_free is None else max(ram_free, free_b)
            continue

        if dev_type == "igpu":
            continue
        if backend not in ("cuda", "metal"):
            continue
        if dev_type and dev_type != "gpu":
            continue

        # Pick highest free_bytes (else total); prefer CUDA over Metal on tie.
        score = free_b if free_b is not None else (total_b or 0)
        if (
            best_gpu is None
            or score > best_gpu_score
            or (
                score == best_gpu_score
                and backend == "cuda"
                and best_gpu["backend"] != "cuda"
            )
        ):
            best_gpu = {
                "backend": backend,
                "name": str(dev.get("description") or dev.get("name") or backend),
                "index": _int_or_none(dev.get("index")),
                "total": total_b or 0,
                "free": free_b,
            }
            best_gpu_score = score

    if best_gpu is not None:
        return HardwareInfo(
            backend=best_gpu["backend"],
            gpu_name=best_gpu["name"],
            device_index=best_gpu["index"],
            vram_total_bytes=best_gpu["total"],
            vram_free_bytes=best_gpu["free"],
            ram_total_bytes=ram_total,
            ram_free_bytes=ram_free,
            source="audiocpp-list-devices",
        )
    return HardwareInfo(
        backend="cpu",
        ram_total_bytes=ram_total,
        ram_free_bytes=ram_free,
        source="audiocpp-list-devices",
    )


def probe_hardware_runtime(
    audiocpp_bin: Optional[Path],
    hardware_pref: str = "auto",
    *,
    timeout: float = 10.0,
) -> HardwareInfo:
    """Probe hardware once via ``audiocpp_cli --list-devices --json`` if installed."""
    pref = normalize_hardware_pref(hardware_pref)
    if pref == "cpu":
        pre = probe_hardware_preinstall("cpu")
        return pre
    if audiocpp_bin is not None and Path(audiocpp_bin).is_file():
        try:
            exe = Path(audiocpp_bin)
            result = subprocess.run(
                [str(exe), "--list-devices", "--json"],
                check=False,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=timeout,
                cwd=str(exe.parent),
            )
            if result.returncode == 0:
                parsed = parse_audiocpp_devices_json(result.stdout or "")
                if parsed is not None:
                    return parsed
        except Exception:
            pass
    return probe_hardware_preinstall(hardware_pref)


def pick_tier(
    hw: HardwareInfo,
    *,
    decoder_bytes: int,
    encoder_bytes: int,
    tier_a_margin_bytes: int = DEFAULT_TIER_A_MARGIN_BYTES,
    tier_b_vram_floor_bytes: int = DEFAULT_TIER_B_VRAM_FLOOR_BYTES,
    tier_b_ram_margin_bytes: int = DEFAULT_TIER_B_RAM_MARGIN_BYTES,
    metal_margin_bytes: int = DEFAULT_METAL_30B_MARGIN_BYTES,
) -> str:
    """Return ``A_30B_resident``, ``B_30B_offload``, or ``C_small_pair``."""
    pair_bytes = max(0, decoder_bytes) + max(0, encoder_bytes)
    if hw.backend == "metal":
        if hw.vram_free_bytes is not None:
            metal_need = pair_bytes + max(0, tier_a_margin_bytes)
            return (
                "A_30B_resident" if hw.vram_free_bytes >= metal_need else "C_small_pair"
            )
        avail_unified = (
            hw.ram_free_bytes
            if hw.ram_free_bytes is not None
            else (hw.ram_total_bytes or hw.vram_total_bytes)
        )
        metal_need = pair_bytes + max(0, metal_margin_bytes)
        return "A_30B_resident" if avail_unified >= metal_need else "C_small_pair"

    if hw.backend != "cuda":
        return "C_small_pair"

    avail_vram = (
        hw.vram_free_bytes if hw.vram_free_bytes is not None else hw.vram_total_bytes
    )
    avail_ram = (
        hw.ram_free_bytes if hw.ram_free_bytes is not None else hw.ram_total_bytes
    )
    resident_need = pair_bytes + max(0, tier_a_margin_bytes)
    if avail_vram >= resident_need:
        return "A_30B_resident"

    offload_ram_need = max(0, decoder_bytes) + max(0, tier_b_ram_margin_bytes)
    if avail_vram >= max(0, tier_b_vram_floor_bytes) and avail_ram >= offload_ram_need:
        return "B_30B_offload"

    return "C_small_pair"


def summary_fits_gpu(hw: HardwareInfo, summary_model_bytes: int) -> bool:
    """True when detected CUDA GPU or Apple Silicon Metal comfortably fits summary model."""
    model_b = max(0, int(summary_model_bytes or 0))
    if hw.backend == "cuda":
        avail_vram = (
            hw.vram_free_bytes
            if hw.vram_free_bytes is not None
            else hw.vram_total_bytes
        )
        return avail_vram >= int(model_b * 1.25)
    if hw.backend == "metal":
        return (
            hw.ram_total_bytes >= METAL_SUMMARY_MIN_RAM_BYTES
            and hw.ram_total_bytes >= model_b * 2
        )
    return False


def _fmt_gb(num_bytes: Optional[int]) -> str:
    if not num_bytes or num_bytes <= 0:
        return "unknown"
    gib = num_bytes / (1024.0**3)
    if gib >= 10:
        return f"{gib:.0f} GB"
    return f"{gib:.1f} GB"


def format_hardware_line(hw: HardwareInfo) -> str:
    """One-line human-readable hardware summary printed before setup prompts."""
    ram_str = _fmt_gb(hw.ram_total_bytes)
    if hw.backend == "cuda":
        vram_str = _fmt_gb(hw.vram_total_bytes)
        name = hw.gpu_name or "NVIDIA GPU"
        if hw.vram_free_bytes is not None and hw.vram_free_bytes != hw.vram_total_bytes:
            return (
                f"Detected: {name}, {vram_str} VRAM "
                f"({_fmt_gb(hw.vram_free_bytes)} free), {ram_str} RAM"
            )
        return f"Detected: {name}, {vram_str} VRAM, {ram_str} RAM"
    if hw.backend == "metal":
        return f"Detected: Apple Silicon (Metal), {ram_str} unified RAM"
    return f"Detected: CPU-only, {ram_str} RAM"
