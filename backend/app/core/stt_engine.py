"""audio.cpp speech-to-text, Silero VAD, and Nemotron diarization adapter."""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Union

from app.core.model_registry import is_30b_stt_model, resolve_engine_language
from app.core.runtime_manager import AUDIOCPP_X64_CPU_BACKEND_IMPL
from app.core.speaker_timeline import (
    SpeakerTurn as SegLstEntry,
    parse_speaker_timeline_json as parse_seglst_json,
    render_speaker_timeline_transcript as render_seglst_transcript,
)
from app.core.vad_gate import (
    SpeechRegion,
    chunk_wav_for_30b_hour_limit,
    gate_wav_silence,
    get_wav_info,
    merge_and_pad_regions,
    parse_vad_segments_json,
    slice_wav_at_vad_gaps,
)
from app.utils.subprocess_utils import run_cancellable

EXTRACT_WAV_TIMEOUT_SEC = 3600

PathLike = Union[str, Path]
Runner = Callable[[list[str]], str]

DEFAULT_PRE_ENCODE_BLOCK_FRAMES = 100
_TERMINATION_RE = re.compile(r'"termination"\s*:\s*"([^"]+)"')


@dataclass
class SttResult:
    text: str = ""
    entries: list[SegLstEntry] = field(default_factory=list)
    speaker_count: int = 0
    translated_from: str = ""
    termination: str = ""
    warning: str = ""
    hit_speaker_cap: bool = False


def _default_runner(args: list[str]) -> str:
    exe_path = Path(args[0])
    cwd = str(exe_path.parent) if exe_path.is_file() else None
    result = run_cancellable(
        args,
        check=False,
        text=True,
        timeout=7200,
        cwd=cwd,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(err[:300] or "audio.cpp failed")
    return result.stdout or ""


def _extract_wav_16k_mono(media_path: Path, out_wav: Path) -> Optional[Path]:
    """Convert media to a 16 kHz mono PCM16 WAV for audio.cpp."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None
    try:
        run_cancellable(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(media_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(out_wav),
            ],
            check=True,
            text=False,
            timeout=EXTRACT_WAV_TIMEOUT_SEC,
        )
        if out_wav.is_file() and out_wav.stat().st_size > 44:
            return out_wav
    except KeyboardInterrupt:
        raise
    except Exception:
        pass
    return None


def _backend_args(backend: str, device_index: Optional[int]) -> list[str]:
    args = ["--backend", backend]
    if backend == "cuda" and device_index is not None:
        args.extend(["--device", str(device_index)])
    if (
        backend == "cpu"
        and AUDIOCPP_X64_CPU_BACKEND_IMPL
        and platform.machine().lower() in ("x86_64", "amd64")
    ):
        args.extend(["--backend-impl", AUDIOCPP_X64_CPU_BACKEND_IMPL])
    return args


def _extract_termination(raw: str) -> str:
    match = _TERMINATION_RE.search(raw or "")
    return match.group(1) if match else ""


def _run_silero_vad(
    exe: str,
    wav_path: Path,
    vad_model_path: Path,
    work_dir: Path,
    backend_cli: list[str],
    run: Runner,
) -> list[SpeechRegion]:
    segments_json = work_dir / "vad_segments.json"
    args = [
        exe,
        "--task",
        "vad",
        "--family",
        "silero_vad",
        "--model",
        str(vad_model_path),
        *backend_cli,
        "--audio",
        str(wav_path),
        "--segments-out",
        str(segments_json),
    ]
    stdout = run(args)
    if segments_json.is_file():
        return parse_vad_segments_json(segments_json)
    if stdout.lstrip().startswith(("[", "{")):
        return parse_vad_segments_json(stdout)
    return []


_CUSTOM_SCHEMA_RE = re.compile(r"^custom_schema_output=(.+)$", re.MULTILINE)
_TEXT_OUTPUT_RE = re.compile(r"^text_output=(.+)$", re.MULTILINE)
_SPK_TAG_RE = re.compile(r"<spk:(\d+)>")


def _parse_30b_custom_schema_output(
    stdout: str, offset_sec: float
) -> list[SegLstEntry]:
    """Parse ``nemotron_transcribe.result.v1`` word list into speaker turns."""
    match = _CUSTOM_SCHEMA_RE.search(stdout or "")
    if not match:
        return []
    try:
        payload = json.loads(match.group(1))
    except (TypeError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    words = data.get("words")
    if not isinstance(words, list) or not words:
        return []

    entries: list[SegLstEntry] = []
    cur_spk: Optional[str] = None
    cur_start = 0.0
    cur_end = 0.0
    cur_parts: list[str] = []

    def _flush() -> None:
        if cur_spk is None or not cur_parts:
            return
        entries.append(
            SegLstEntry(
                speaker=cur_spk,
                start_time=round(offset_sec + cur_start, 3),
                end_time=round(offset_sec + cur_end, 3),
                words="".join(cur_parts).strip(),
            )
        )

    for item in words:
        if not isinstance(item, dict):
            continue
        token = str(item.get("display") or item.get("word") or "").strip()
        if not token:
            continue
        spk = str(item.get("speaker_id") or "speaker_0")
        start = float(item.get("start") or 0.0)
        end = float(item.get("end") or start)
        joins_prev = bool(item.get("joins_previous"))
        if cur_spk is None or spk != cur_spk:
            _flush()
            cur_spk = spk
            cur_start = start
            cur_end = end
            cur_parts = [token]
        else:
            cur_end = max(cur_end, end)
            cur_parts.append(token if joins_prev else f" {token}")
    _flush()
    return entries


def _parse_spk_tagged_text(text: str, offset_sec: float) -> list[SegLstEntry]:
    """Fallback parser for ``<spk:0> ... <spk:1> ...`` text output."""
    if not _SPK_TAG_RE.search(text or ""):
        return []
    parts = _SPK_TAG_RE.split(text)
    entries: list[SegLstEntry] = []
    # parts alternates: [preamble, spk_num, words, spk_num, words, ...]
    for i in range(1, len(parts) - 1, 2):
        spk_num = parts[i]
        words = " ".join(parts[i + 1].split())
        if not words:
            continue
        entries.append(
            SegLstEntry(
                speaker=f"speaker_{spk_num}",
                start_time=offset_sec,
                end_time=offset_sec,
                words=words,
            )
        )
    return entries


def _extract_text_output(stdout: str) -> str:
    match = _TEXT_OUTPUT_RE.search(stdout or "")
    if match:
        return match.group(1).strip()
    return ""


def _read_final_seglst(
    out_dir: Path, stdout_fallback: str, offset_sec: float
) -> list[SegLstEntry]:
    """Always read final ``seglst.json`` or 30B ``custom_schema_output``; never streamed deltas."""
    seglst_path = out_dir / "seglst.json"
    if seglst_path.is_file():
        entries = parse_seglst_json(seglst_path, offset_sec=offset_sec)
        if entries:
            return entries
    schema_entries = _parse_30b_custom_schema_output(stdout_fallback, offset_sec)
    if schema_entries:
        return schema_entries
    turns_path = out_dir / "turns.json"
    if turns_path.is_file():
        entries = parse_seglst_json(turns_path, offset_sec=offset_sec)
        if entries:
            return entries
    text_path = out_dir / "transcript.txt"
    text = ""
    if text_path.is_file():
        text = text_path.read_text(encoding="utf-8", errors="replace").strip()
    elif stdout_fallback.strip():
        text = _extract_text_output(stdout_fallback) or " ".join(
            stdout_fallback.split()
        )
    if text:
        tagged = _parse_spk_tagged_text(text, offset_sec)
        if tagged:
            return tagged
        return [
            SegLstEntry(
                speaker="speaker_0",
                start_time=offset_sec,
                end_time=offset_sec,
                words=text,
            )
        ]
    return []


def _is_16k_mono_pcm16_wav(path: Path) -> bool:
    if path.suffix.lower() != ".wav" or not path.is_file():
        return False
    try:
        import wave

        with wave.open(str(path), "rb") as wf:
            return (
                wf.getframerate() == 16000
                and wf.getnchannels() == 1
                and wf.getsampwidth() == 2
            )
    except Exception:
        return False


def transcribe_media(
    media_path: PathLike,
    model_path: PathLike,
    *,
    stt_model: str = "nemotron-3.5-asr-0.6b",
    diarizer_model_path: Optional[PathLike] = None,
    vad_model_path: Optional[PathLike] = None,
    language: str = "auto",
    translate_to: str = "",
    diarize: bool = True,
    speaker_mode: str = "masked",
    backend: str = "cpu",
    device_index: Optional[int] = None,
    tier: str = "C_small_pair",
    runner: Optional[Runner] = None,
    binary: Optional[PathLike] = None,
    convert_audio: bool = True,
    on_stage: Optional[Callable[[str], None]] = None,
) -> SttResult:
    """Run local speech-to-text via ``audiocpp_cli`` and return ``SttResult``."""
    media = Path(media_path)
    exe = str(binary or "audiocpp_cli")
    run = runner or _default_runner
    engine_lang = resolve_engine_language(language, stt_model)
    backend_cli = _backend_args(backend, device_index)
    use_30b = is_30b_stt_model(stt_model)

    def _stage(name: str) -> None:
        if on_stage is not None:
            on_stage(name)

    with tempfile.TemporaryDirectory(prefix="alchemux-audiocpp-") as tmp_str:
        work_dir = Path(tmp_str)
        wav_input = media
        if convert_audio and runner is None and not _is_16k_mono_pcm16_wav(media):
            _stage("preparing audio")
            extracted = _extract_wav_16k_mono(media, work_dir / "input_16k.wav")
            if extracted is None:
                raise RuntimeError(
                    "FFmpeg failed to convert media to 16 kHz mono PCM16 WAV for audio.cpp"
                )
            wav_input = extracted

        raw_regions: list[SpeechRegion] = []
        duration_sec = 0.0
        can_inspect_wav = wav_input.suffix.lower() == ".wav" and wav_input.is_file()
        if can_inspect_wav:
            try:
                sr, _ch, n_frames = get_wav_info(wav_input)
                duration_sec = n_frames / float(sr) if sr > 0 else 0.0
            except Exception:
                can_inspect_wav = False

        if vad_model_path is not None and Path(vad_model_path).is_file():
            _stage("detecting speech")
            raw_regions = _run_silero_vad(
                exe,
                wav_input,
                Path(vad_model_path),
                work_dir,
                backend_cli,
                run,
            )
            if can_inspect_wav and duration_sec > 0:
                padded = merge_and_pad_regions(raw_regions, duration_sec)
                if not padded:
                    return SttResult(text="", entries=[], speaker_count=0)
            else:
                padded = raw_regions
        else:
            padded = []

        # --- Optional 30B offline path ---
        if use_30b:
            _stage("transcribing")
            parts: list[tuple[Path, float]]
            if can_inspect_wav and duration_sec > 3600.0:
                parts = chunk_wav_for_30b_hour_limit(
                    wav_input, work_dir / "parts", padded
                )
            else:
                parts = [(wav_input, 0.0)]

            all_entries: list[SegLstEntry] = []
            terminations: list[str] = []
            translated_texts: list[str] = []
            part_offsets = [off for _, off in parts]

            for idx, (part_wav, offset_sec) in enumerate(parts):
                part_out = work_dir / f"out_30b_{idx}"
                part_out.mkdir(parents=True, exist_ok=True)
                args = [
                    exe,
                    "--task",
                    "asr",
                    "--family",
                    "nemotron_transcribe",
                    "--model",
                    str(model_path),
                    *backend_cli,
                    "--audio",
                    str(part_wav),
                    "--out-dir",
                    str(part_out),
                    "--text-out",
                    str(part_out / "transcript.txt"),
                    "--request-option",
                    "do_sample=false",
                    "--request-option",
                    "repetition_guard=false",
                ]
                if tier == "B_30B_offload":
                    args.extend(
                        ["--session-option", "nemotron_transcribe.disk_experts=true"]
                    )

                if translate_to:
                    args.extend(
                        [
                            "--request-option",
                            "template_name=translation",
                            "--request-option",
                            "target_language=English",
                        ]
                    )
                else:
                    if engine_lang != "auto":
                        args.extend(["--request-option", f"language={engine_lang}"])
                    args.extend(
                        [
                            "--request-option",
                            "return_timestamps=true",
                            "--request-option",
                            f"diarization={'true' if diarize else 'false'}",
                        ]
                    )

                stdout = run(args)
                term = _extract_termination(stdout)
                if term:
                    terminations.append(term)

                if translate_to:
                    txt_path = part_out / "transcript.txt"
                    raw_txt = (
                        txt_path.read_text(encoding="utf-8", errors="replace").strip()
                        if txt_path.is_file()
                        else (
                            _extract_text_output(stdout)
                            or " ".join(stdout.split())
                        )
                    )
                    if raw_txt:
                        translated_texts.append(raw_txt)
                else:
                    all_entries.extend(
                        _read_final_seglst(part_out, stdout, offset_sec)
                    )

            term_str = ",".join(terminations)
            if translate_to:
                return SttResult(
                    text="\n\n".join(translated_texts).strip(),
                    entries=[],
                    speaker_count=0,
                    translated_from=language if language != "auto" else "source audio",
                    termination=term_str,
                )

            rendered, spk_count, hit_cap = render_seglst_transcript(
                all_entries,
                diarized=diarize,
                part_offsets=part_offsets if len(parts) > 1 else None,
            )
            return SttResult(
                text=rendered,
                entries=all_entries,
                speaker_count=spk_count,
                termination=term_str,
                hit_speaker_cap=hit_cap,
            )

        # --- Default 0.6B streaming path ---
        want_diar = bool(diarize) and diarizer_model_path is not None and Path(
            diarizer_model_path
        ).is_file()
        warning = ""
        if diarize and not want_diar:
            warning = "Diarizer model missing; continuing without speaker labels."

        if want_diar:
            asr_audio = wav_input
            if padded and can_inspect_wav:
                gated_wav = work_dir / "gated_16k.wav"
                ratio = gate_wav_silence(wav_input, gated_wav, padded)
                if ratio <= 0.0:
                    return SttResult(text="", entries=[], speaker_count=0)
                asr_audio = gated_wav

            _stage("diarizing")
            diar_out = work_dir / "diar"
            diar_out.mkdir(parents=True, exist_ok=True)
            diar_args = [
                exe,
                "--task",
                "diar",
                "--mode",
                "streaming",
                "--family",
                "nemotron_3_diar",
                "--model",
                str(diarizer_model_path),
                *backend_cli,
                "--audio",
                str(asr_audio),
                "--session-option",
                "nemotron_3_diar.latency_profile=asr_la13",
                "--session-option",
                f"nemotron_3_diar.pre_encode_block_frames={DEFAULT_PRE_ENCODE_BLOCK_FRAMES}",
                "--request-option",
                "return_frame_probabilities=true",
                "--out-dir",
                str(diar_out),
            ]
            run(diar_args)
            probs_path = diar_out / "speaker_probabilities.safetensors"
            if not probs_path.is_file():
                warning = (
                    "Diarizer did not produce speaker probabilities; "
                    "continuing without speaker labels."
                )
                want_diar = False
            else:
                _stage("transcribing")
                asr_out = work_dir / "asr"
                asr_out.mkdir(parents=True, exist_ok=True)
                mode = (
                    speaker_mode
                    if speaker_mode in ("masked", "attribution")
                    else "masked"
                )
                asr_args = [
                    exe,
                    "--task",
                    "asr",
                    "--mode",
                    "streaming",
                    "--family",
                    "nemotron_asr",
                    "--model",
                    str(model_path),
                    *backend_cli,
                    "--audio",
                    str(asr_audio),
                    "--language",
                    engine_lang,
                    "--request-option",
                    f"speaker_probabilities={probs_path}",
                    "--request-option",
                    f"speaker_mode={mode}",
                    "--turns-out",
                    str(asr_out / "turns.json"),
                    "--out-dir",
                    str(asr_out),
                ]
                stdout = run(asr_args)
                entries = _read_final_seglst(asr_out, stdout, offset_sec=0.0)
                rendered, spk_count, hit_cap = render_seglst_transcript(
                    entries, diarized=True
                )
                return SttResult(
                    text=rendered,
                    entries=entries,
                    speaker_count=spk_count,
                    warning=warning,
                    hit_speaker_cap=hit_cap,
                )

        # Non-diarized 0.6B path: slice at VAD gaps (30 s target, 45 s hard cap).
        _stage("transcribing")
        if can_inspect_wav and duration_sec > 45.0:
            slices = slice_wav_at_vad_gaps(wav_input, work_dir / "slices", padded)
        else:
            slices = [(wav_input, 0.0)]

        all_entries = []
        for idx, (slice_wav, offset_sec) in enumerate(slices):
            slice_out = work_dir / f"asr_slice_{idx}"
            slice_out.mkdir(parents=True, exist_ok=True)
            args = [
                exe,
                "--task",
                "asr",
                "--mode",
                "streaming",
                "--family",
                "nemotron_asr",
                "--model",
                str(model_path),
                *backend_cli,
                "--audio",
                str(slice_wav),
                "--language",
                engine_lang,
                "--out-dir",
                str(slice_out),
            ]
            stdout = run(args)
            all_entries.extend(_read_final_seglst(slice_out, stdout, offset_sec))

        rendered, spk_count, _hit_cap = render_seglst_transcript(
            all_entries, diarized=False
        )
        return SttResult(
            text=rendered,
            entries=all_entries,
            speaker_count=spk_count,
            warning=warning,
        )
