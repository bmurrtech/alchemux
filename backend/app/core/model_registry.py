"""Curated local STT, diarization, VAD, and summary model registry (PRD 0003).

Separate from the runtime manifest (``runtime_manager.py``). Every active
default model is pinned to an immutable commit revision with verified byte sizes
and SHA-256 checksums. Public URLs only; no Hugging Face token required.
"""

from __future__ import annotations

import math
from typing import Any

LEGACY_MODEL_ALIASES: dict[str, str] = {
    "whisper-large-v3-turbo": "nemotron-3.5-asr-0.6b",
    "parakeet-tdt-0.6b-v3": "nemotron-3.5-asr-0.6b",
    "gemma-3-4b": "nemotron-3.5-bolt-e4b",
    "gemma-4-e4b": "nemotron-3.5-bolt-e4b",
    "qwen-3.5-4b": "nemotron-3.5-bolt-e4b",
    "inkling-2-mini": "nemotron-3.5-bolt-e4b",
}

RETIRED_MODEL_FILENAMES: dict[str, str] = {
    "whisper-large-v3-turbo": "ggml-large-v3-turbo.bin",
    "parakeet-tdt-0.6b-v3": "ggml-parakeet-tdt-0.6b-v3.bin",
}

# Canonical language table matching audio.cpp nemotron_transcribe/session.cpp (41 entries incl. Filipino/fil).
SUPPORTED_30B_LANGUAGES: dict[str, str] = {
    "en": "English",
    "zh": "Chinese",
    "ja": "Japanese",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ko": "Korean",
    "ru": "Russian",
    "ar": "Arabic",
    "hi": "Hindi",
    "nl": "Dutch",
    "pl": "Polish",
    "uk": "Ukrainian",
    "vi": "Vietnamese",
    "th": "Thai",
    "id": "Indonesian",
    "tr": "Turkish",
    "fa": "Persian",
    "hy": "Armenian",
    "no": "Norwegian",
    "bg": "Bulgarian",
    "hr": "Croatian",
    "cs": "Czech",
    "da": "Danish",
    "et": "Estonian",
    "fi": "Finnish",
    "el": "Greek",
    "he": "Hebrew",
    "hu": "Hungarian",
    "lv": "Latvian",
    "lt": "Lithuanian",
    "mt": "Maltese",
    "ta": "Tamil",
    "bn": "Bengali",
    "ro": "Romanian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sv": "Swedish",
    "fil": "Filipino",
}

_LANGUAGE_ALIASES: dict[str, str] = {
    "tl": "fil",
    "nb": "no",
    "nn": "no",
}

# Short code -> nemotron_asr prompt_dictionary locale tag.
NEMOTRON_ASR_LOCALE_MAP: dict[str, str] = {
    "en": "en-US",
    "da": "da-DK",
    "de": "de-DE",
    "es": "es-ES",
    "fr": "fr-FR",
    "it": "it-IT",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "nl": "nl-NL",
    "pl": "pl-PL",
    "pt": "pt-BR",
    "ru": "ru-RU",
    "zh": "zh-CN",
    "uk": "uk-UA",
    "vi": "vi-VN",
    "th": "th-TH",
    "id": "id-ID",
    "tr": "tr-TR",
    "ar": "ar-SA",
    "hi": "hi-IN",
    "bg": "bg-BG",
    "hr": "hr-HR",
    "cs": "cs-CZ",
    "et": "et-EE",
    "fi": "fi-FI",
    "el": "el-GR",
    "he": "he-IL",
    "hu": "hu-HU",
    "lv": "lv-LV",
    "lt": "lt-LT",
    "mt": "mt-MT",
    "ro": "ro-RO",
    "sk": "sk-SK",
    "sl": "sl-SI",
    "sv": "sv-SE",
    "no": "nb-NO",
    "fa": "fa-IR",
    "hy": "hy-AM",
    "ta": "ta-IN",
    "bn": "bn-IN",
    "fil": "fil-PH",
}

# v1 translation supports English target only on 30B.
TRANSLATE_TARGETS_V1: dict[str, str] = {
    "en": "English",
    "english": "English",
}

MODELS: dict[str, dict[str, Any]] = {
    "nemotron-3.5-asr-0.6b": {
        "task": "stt",
        "label": "Nemotron 3.5 ASR 0.6B Q8_0 (default, ~0.87 GB)",
        "filename": "nemotron-3.5-asr-streaming-0.6b-q8_0.gguf",
        "revision": "11e3c47bb075d56ca5ecce2a71efd10a912188a9",
        "url": (
            "https://huggingface.co/audio-cpp/audio.cpp-gguf/resolve/"
            "11e3c47bb075d56ca5ecce2a71efd10a912188a9/"
            "Nemotron-3.5-ASR-Streaming-0.6B-GGUF/"
            "nemotron-3.5-asr-streaming-0.6b-q8_0.gguf"
        ),
        "size": 930625888,
        "sha256": "c58b62c1bdd6c5d7b14b08126c5bd16c1289fee6e0d6ac0761dbd3aa6d714935",
        "engine": "audiocpp",
        "family": "nemotron_asr",
        "license": "OpenMDW-1.1",
    },
    "nemotron-3-diarization": {
        "task": "diar",
        "label": "Nemotron 3 Diarization Q8_0 (~0.10 GB)",
        "filename": "nemotron-3-diarization-q8_0.gguf",
        "revision": "647d39feaa0e91dca5ce355a95403837b76dff56",
        "url": (
            "https://huggingface.co/audio-cpp/Nemotron-3-Diarization-GGUF/resolve/"
            "647d39feaa0e91dca5ce355a95403837b76dff56/"
            "nemotron-3-diarization-q8_0.gguf"
        ),
        "size": 106675136,
        "sha256": "9a737455bd10123bcf1e036d9a0b07b6e8c42e7d0dd1a5ee4141dc386db46d0b",
        "engine": "audiocpp",
        "family": "nemotron_3_diar",
        "license": "OpenMDW-1.1",
    },
    "silero-vad-16k": {
        "task": "vad",
        "label": "Silero VAD 16kHz (~1.2 MB)",
        "filename": "silero_vad_16k.safetensors",
        "revision": "v0.9.9",
        "url": (
            "https://raw.githubusercontent.com/0xShug0/audio.cpp/v0.9.9/"
            "assets/framework/models/silero_vad/silero_vad_16k.safetensors"
        ),
        "size": 1239740,
        "sha256": "d7fb67a5b4de0414a0178270ee81439b9e3067c883c304aa758c247d50ffd79d",
        "engine": "audiocpp",
        "family": "silero_vad",
        "license": "MIT",
    },
    "nemotron-3.5-transcribe-30b": {
        "task": "stt",
        "label": "Nemotron 3.5 Transcribe 30B IQ4_NL (~20.5 GiB w/ encoder, Metal/CUDA)",
        "filename": "nemotron-transcribe-30b-a4b-experts-IQ4_NL.gguf",
        "revision": "d2affa8419718ffe0917cb69dc6bc693084497f5",
        "url": (
            "https://huggingface.co/Jmica/NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-GGUF/resolve/"
            "d2affa8419718ffe0917cb69dc6bc693084497f5/"
            "nemotron-transcribe-30b-a4b-experts-IQ4_NL.gguf"
        ),
        "size": 20370389728,
        "sha256": "81af0d93cd98e778fef906bb350220215396c3bfdf99d6240c0607eba51933ef",
        "sidecars": [
            {
                "filename": "mmproj-NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-Encoder-F16.gguf",
                "revision": "d2affa8419718ffe0917cb69dc6bc693084497f5",
                "url": (
                    "https://huggingface.co/Jmica/NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-GGUF/resolve/"
                    "d2affa8419718ffe0917cb69dc6bc693084497f5/"
                    "mmproj-NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-Encoder-F16.gguf"
                ),
                "size": 1670410080,
                "sha256": "4221029c8a565c4a80c507ffa760c716e595acf663f9f4273ce69910050e7ba2",
            }
        ],
        "engine": "audiocpp",
        "family": "nemotron_transcribe",
        "license": "OpenMDW-1.1",
    },
    "nemotron-3.5-bolt-e4b": {
        "task": "summary",
        "label": "NVIDIA Nemotron 3.5 Bolt E4B UD-Q4_K_XL (default, ~4.71 GB)",
        "filename": "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf",
        "revision": "b738967d6da3441a7d1c71fcec15e49e32e16ecd",
        "url": (
            "https://huggingface.co/unsloth/NVIDIA-Nemotron-3.5-Bolt-E4B-GGUF/resolve/"
            "b738967d6da3441a7d1c71fcec15e49e32e16ecd/"
            "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf"
        ),
        "size": 5060482240,
        "sha256": "84ff34f5834b929043f5ae74799e8d562d4056998f6a5923ceb44831e8ad84d6",
        "engine": "llama",
        "license": "OpenMDW-1.1",
    },
}


def normalize_model_id(model_id: str) -> str:
    """Resolve retired/legacy model IDs to their active replacement."""
    cleaned = (model_id or "").strip()
    return LEGACY_MODEL_ALIASES.get(cleaned, cleaned)


def get_model(model_id: str) -> dict[str, Any]:
    canonical = normalize_model_id(model_id)
    if canonical not in MODELS:
        raise KeyError(model_id)
    return MODELS[canonical]


def is_30b_stt_model(model_id: str) -> bool:
    return normalize_model_id(model_id) == "nemotron-3.5-transcribe-30b"


def model_total_bytes(model_id: str) -> int:
    """Return total download bytes including required sidecars (e.g. 30B encoder)."""
    spec = get_model(model_id)
    total = int(spec.get("size") or 0)
    for sc in spec.get("sidecars") or []:
        total += int(sc.get("size") or 0)
    return total


def estimated_vram_gb(model_id: str, overhead_factor: float = 1.25) -> float:
    """Return a conservative VRAM estimate in GiB rounded up to 0.5 GB."""
    raw_gb = (model_total_bytes(model_id) * overhead_factor) / (1024.0**3)
    return max(0.5, math.ceil(raw_gb * 2.0) / 2.0)


def normalize_language_code(raw: str) -> str:
    """Normalize a user-supplied language code to canonical short code or ``auto``."""
    cleaned = (raw or "auto").strip().lower().replace("_", "-")
    if not cleaned or cleaned == "auto":
        return "auto"
    base = cleaned.split("-", 1)[0]
    return _LANGUAGE_ALIASES.get(base, base)


def validate_language_code(raw: str, stt_model: str = "nemotron-3.5-asr-0.6b") -> str:
    """Validate language hint against supported model codes; raises ValueError."""
    code = normalize_language_code(raw)
    if code == "auto":
        return "auto"
    if code not in SUPPORTED_30B_LANGUAGES:
        raise ValueError(
            f"Unsupported language code '{raw}'. Use 'auto' or a supported code "
            f"(e.g. en, es, fr, de, ja, zh)."
        )
    if not is_30b_stt_model(stt_model) and code not in NEMOTRON_ASR_LOCALE_MAP:
        raise ValueError(
            f"Language '{code}' is not supported by {normalize_model_id(stt_model)}."
        )
    return code


def resolve_engine_language(code: str, stt_model: str) -> str:
    """Map canonical short code to engine flag (``en-US`` for 0.6B; ``en`` for 30B)."""
    norm = normalize_language_code(code)
    if norm == "auto":
        return "auto"
    if is_30b_stt_model(stt_model):
        return norm
    return NEMOTRON_ASR_LOCALE_MAP.get(norm, norm)


def validate_translate_to(target: str, stt_model: str) -> str:
    """Validate translation target (v1: English only, 30B only); returns canonical code."""
    cleaned = (target or "").strip().lower()
    if not cleaned:
        return ""
    if not is_30b_stt_model(stt_model):
        raise ValueError(
            "--translate-to requires the 30B model (nemotron-3.5-transcribe-30b)."
        )
    if cleaned not in TRANSLATE_TARGETS_V1:
        raise ValueError(
            f"Unsupported translation target '{target}'. "
            "Only English ('en') is supported in v1."
        )
    return "en"
