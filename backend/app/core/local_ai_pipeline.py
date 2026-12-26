"""Orchestrate local STT, VAD, diarization, speaker timeline, captions, and summary after a seal."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Union

from app.core.hardware import (
    pick_tier,
    probe_hardware_preinstall,
    probe_hardware_runtime,
)
from app.core.local_ai_config import (
    DEFAULT_DIARIZER_MODEL,
    DEFAULT_SUMMARY_MAX_TOKENS,
    DEFAULT_VAD_MODEL,
    default_local_ai_root_dir,
    default_models_dir,
    normalize_summary_max_tokens,
)
from app.core.local_media import probe_media_duration_sec
from app.core.model_download import download_many
from app.core.model_registry import get_model, is_30b_stt_model
from app.core.model_store import resolve_model_file
from app.core.runtime_manager import (
    REQUIRED_AUDIOCPP_FAMILIES,
    RuntimeInstallError,
    describe_runtime_status,
    find_bundled_silero_vad,
    install_runtime_binary,
    list_audiocpp_loaders,
    preferred_backend_for_hardware,
    select_runtime_artifact,
)
from app.core.captions import CaptionExportError, export_captions
from app.core.speaker_timeline import (
    parse_speaker_timeline_json,
    speaker_timeline_path_for,
    write_speaker_timeline_json,
)
from app.core.stt_engine import SttResult, transcribe_media
from app.core.summary_engine import summarize_transcript

PathLike = Union[str, Path]
RuntimeLookup = Callable[..., Optional[Path]]
ConsentFn = Callable[[list[dict[str, Any]]], bool]
ProgressCb = Callable[[str, int, Optional[int]], None]


@dataclass
class LocalAiResult:
    transcript: str = ""
    summary: str = ""
    error: str = ""
    translated_from: str = ""
    speaker_timeline_path: Optional[Path] = None
    srt_path: Optional[Path] = None
    vtt_path: Optional[Path] = None
    caption_error: str = ""
    notice: str = ""

    @property
    def seglst_path(self) -> Optional[Path]:
        """Legacy alias for ``speaker_timeline_path``."""
        return self.speaker_timeline_path


def _default_models_root(
    models_dir: Optional[PathLike], cache_dir: Optional[PathLike]
) -> Path:
    if models_dir is not None:
        return Path(models_dir)
    if cache_dir is not None:
        base = Path(cache_dir)
        return base if base.name == "models" else base / "models"
    return default_models_dir()


def _default_runtime_root(
    runtime_root: Optional[PathLike], cache_dir: Optional[PathLike]
) -> Path:
    if runtime_root is not None:
        return Path(runtime_root)
    if cache_dir is not None:
        return Path(cache_dir)
    return default_local_ai_root_dir()


def _resolve_with_sidecars(
    spec: dict[str, Any],
    mdl_root: Path,
    custom_store: str,
) -> tuple[Optional[Path], list[dict[str, Any]]]:
    """Return (main_path, missing_download_specs) for a model and its sidecars."""
    main_path = resolve_model_file(
        filename=spec["filename"],
        expected_size=int(spec.get("size") or 0),
        expected_sha256=str(spec.get("sha256") or ""),
        models_dir=mdl_root,
        custom_store=custom_store or None,
    )
    missing_sidecars: list[dict[str, Any]] = []
    for sc in spec.get("sidecars") or []:
        sc_path = resolve_model_file(
            filename=sc["filename"],
            expected_size=int(sc.get("size") or 0),
            expected_sha256=str(sc.get("sha256") or ""),
            models_dir=mdl_root,
            custom_store=custom_store or None,
        )
        if sc_path is None:
            missing_sidecars.append(sc)
    return main_path, missing_sidecars


def run_local_ai(
    media_path: PathLike,
    *,
    run_transcribe: bool,
    run_summarize: bool,
    stt_model: str,
    summary_model: str,
    language: str,
    diarize: bool = True,
    speaker_mode: str = "masked",
    save_speaker_timeline: bool = True,
    save_seglst: Optional[bool] = None,
    caption_speaker_prefix: bool = False,
    write_captions: bool = True,
    hardware: str = "auto",
    translate_to: str = "",
    summary_max_tokens: int = DEFAULT_SUMMARY_MAX_TOKENS,
    cache_dir: Optional[PathLike] = None,
    runtime_root: Optional[PathLike] = None,
    models_dir: Optional[PathLike] = None,
    custom_store: str = "",
    runtime_lookup: Optional[RuntimeLookup] = None,
    consent_fn: Optional[ConsentFn] = None,
    progress_fn: Optional[ProgressCb] = None,
    transcribe_fn=transcribe_media,
    summarize_fn=summarize_transcript,
    prompt_text: str = "",
    title: str = "",
    chapters: Optional[list] = None,
    status_fn: Optional[Callable[[str, str], None]] = None,
    on_stt_complete: Optional[Callable[[LocalAiResult], None]] = None,
    existing_transcript: str = "",
    existing_translated_from: str = "",
    resume_summary_only: bool = False,
) -> LocalAiResult:
    """Run on-device STT and optional summary after a seal without ever raising."""
    if not run_transcribe and not (resume_summary_only and run_summarize):
        return LocalAiResult()

    rt_root = _default_runtime_root(runtime_root, cache_dir)
    mdl_root = _default_models_root(models_dir, cache_dir)
    notices: list[str] = []
    resolved_max_tokens = normalize_summary_max_tokens(summary_max_tokens)

    def _status(stage: str, detail: str = "") -> None:
        if status_fn is not None:
            status_fn(stage, detail)

    try:
        pre_hw = probe_hardware_preinstall(hardware)
        pref_backend = preferred_backend_for_hardware(pre_hw.backend)
        media = Path(media_path)

        # Resume summary-only when transcript already exists and only summary is missing.
        if resume_summary_only and existing_transcript.strip() and run_summarize:
            summary_spec = get_model(summary_model)
            llama_error = ""
            if runtime_lookup is not None:
                llama_bin = runtime_lookup("llama")
            else:
                llama_status = describe_runtime_status(
                    rt_root, "llama", backend=pref_backend
                )
                if llama_status.binary is not None and llama_status.compatible:
                    llama_bin = llama_status.binary
                else:
                    llama_bin = None
                    llama_error = llama_status.detail
            summary_model_path = resolve_model_file(
                filename=summary_spec["filename"],
                expected_size=int(summary_spec.get("size") or 0),
                expected_sha256=str(summary_spec.get("sha256") or ""),
                models_dir=mdl_root,
                custom_store=custom_store or None,
            )
            missing_sum: list[dict[str, Any]] = []
            if llama_bin is not None and summary_model_path is None:
                missing_sum.append(
                    {
                        "kind": "model",
                        "role": "summary",
                        "label": summary_spec["label"],
                        "size": int(summary_spec.get("size") or 0),
                        "spec": summary_spec,
                    }
                )
            download_error = ""
            if missing_sum and consent_fn is not None and consent_fn(missing_sum):
                model_dls = [
                    {
                        "role": item["role"],
                        "url": item["spec"]["url"],
                        "dest": mdl_root / item["spec"]["filename"],
                        "sha256": str(item["spec"].get("sha256") or ""),
                        "progress": (
                            (lambda d, t, lbl=item["label"]: progress_fn(lbl, d, t))
                            if progress_fn
                            else None
                        ),
                    }
                    for item in missing_sum
                    if item["kind"] == "model"
                ]
                if model_dls:
                    try:
                        download_many(model_dls)
                    except Exception as exc:
                        download_error = f"model download failed: {exc}"
                    if Path(model_dls[0]["dest"]).is_file():
                        summary_model_path = Path(model_dls[0]["dest"])

            is_translation_resume = bool(
                (translate_to or "").strip() or (existing_translated_from or "").strip()
            )
            if is_translation_resume:
                srt_saved = None
                vtt_saved = None
                timeline_saved = None
                entries = []
            else:
                srt_existing = media.with_name(f"{media.stem}.srt")
                vtt_existing = media.with_name(f"{media.stem}.vtt")
                timeline_existing = speaker_timeline_path_for(media)
                srt_saved = srt_existing if srt_existing.is_file() else None
                vtt_saved = vtt_existing if vtt_existing.is_file() else None
                timeline_saved = (
                    timeline_existing if timeline_existing.is_file() else None
                )
                entries = (
                    parse_speaker_timeline_json(timeline_saved)
                    if timeline_saved is not None
                    else []
                )
            if llama_bin is None:
                return LocalAiResult(
                    transcript=existing_transcript,
                    translated_from=existing_translated_from,
                    speaker_timeline_path=timeline_saved,
                    srt_path=srt_saved,
                    vtt_path=vtt_saved,
                    error=llama_error
                    or "llama-cli not found on PATH (install llama.cpp: https://llama.app/)",
                )
            if summary_model_path is None:
                return LocalAiResult(
                    transcript=existing_transcript,
                    translated_from=existing_translated_from,
                    speaker_timeline_path=timeline_saved,
                    srt_path=srt_saved,
                    vtt_path=vtt_saved,
                    error=download_error
                    or "summary model missing (run `alchemux config` or `alchemux doctor` to download)",
                )
            try:
                summary = summarize_fn(
                    existing_transcript,
                    summary_model_path,
                    binary=llama_bin,
                    prompt_text=prompt_text,
                    title=title,
                    chapters=chapters,
                    entries=entries,
                    force_cpu=(hardware == "cpu"),
                    max_tokens=resolved_max_tokens,
                    on_progress=lambda message: _status("summarizing", message),
                )
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                return LocalAiResult(
                    transcript=existing_transcript,
                    translated_from=existing_translated_from,
                    speaker_timeline_path=timeline_saved,
                    srt_path=srt_saved,
                    vtt_path=vtt_saved,
                    error=f"summary failed: {exc}",
                )
            return LocalAiResult(
                transcript=existing_transcript,
                summary=summary,
                translated_from=existing_translated_from,
                speaker_timeline_path=timeline_saved,
                srt_path=srt_saved,
                vtt_path=vtt_saved,
            )

        stt_spec = get_model(stt_model)
        summary_spec = get_model(summary_model) if run_summarize else None
        use_30b = is_30b_stt_model(stt_model)
        diar_spec = (
            get_model(DEFAULT_DIARIZER_MODEL) if (diarize and not use_30b) else None
        )
        vad_spec = get_model(DEFAULT_VAD_MODEL)

        # Resolve existing runtimes first without network side effects.
        llama_error = ""
        if runtime_lookup is not None:
            audiocpp_bin = runtime_lookup("audiocpp")
            llama_bin = runtime_lookup("llama") if run_summarize else None
            audiocpp_status = None
        else:
            audiocpp_status = describe_runtime_status(
                rt_root, "audiocpp", backend=pref_backend
            )
            audiocpp_bin = audiocpp_status.binary
            if run_summarize:
                llama_status = describe_runtime_status(
                    rt_root, "llama", backend=pref_backend
                )
                if llama_status.binary is not None and llama_status.compatible:
                    llama_bin = llama_status.binary
                else:
                    llama_bin = None
                    llama_error = llama_status.detail
            else:
                llama_bin = None

        # Non-blocking notice when installed managed audio.cpp is behind pin.
        if audiocpp_status is not None and audiocpp_status.outdated:
            notices.append(audiocpp_status.detail)

        # If audio.cpp runtime is absent and unsupported on this target (e.g. ARM64), fail early.
        audiocpp_art = select_runtime_artifact(engine="audiocpp", backend=pref_backend)
        if (
            audiocpp_bin is None
            and runtime_lookup is None
            and not audiocpp_art.get("url")
        ):
            st = describe_runtime_status(rt_root, "audiocpp", backend=pref_backend)
            return LocalAiResult(
                error=st.detail or "Local STT is unavailable on this platform."
            )

        # Resolve existing models (note: diarizer only when enabled on 0.6B).
        stt_model_path, missing_sidecars = _resolve_with_sidecars(
            stt_spec, mdl_root, custom_store
        )
        summary_model_path = (
            resolve_model_file(
                filename=summary_spec["filename"],
                expected_size=int(summary_spec.get("size") or 0),
                expected_sha256=str(summary_spec.get("sha256") or ""),
                models_dir=mdl_root,
                custom_store=custom_store or None,
            )
            if summary_spec is not None
            else None
        )
        diar_model_path = (
            resolve_model_file(
                filename=diar_spec["filename"],
                expected_size=int(diar_spec.get("size") or 0),
                expected_sha256=str(diar_spec.get("sha256") or ""),
                models_dir=mdl_root,
                custom_store=custom_store or None,
            )
            if diar_spec is not None
            else None
        )
        vad_model_path: Optional[Path] = None
        if audiocpp_bin is not None:
            vad_model_path = find_bundled_silero_vad(audiocpp_bin)
        if vad_model_path is None:
            vad_model_path = resolve_model_file(
                filename=vad_spec["filename"],
                expected_size=int(vad_spec.get("size") or 0),
                expected_sha256=str(vad_spec.get("sha256") or ""),
                models_dir=mdl_root,
                custom_store=custom_store or None,
            )

        # Collect missing downloadable assets and ask explicit consent once.
        missing: list[dict[str, Any]] = []
        if audiocpp_bin is None and runtime_lookup is None and audiocpp_art.get("url"):
            missing.append(
                {
                    "kind": "runtime",
                    "engine": "audiocpp",
                    "label": f"audio.cpp runtime ({audiocpp_art['target']})",
                    "size": int(audiocpp_art.get("size") or 0),
                }
            )
        if stt_model_path is None:
            missing.append(
                {
                    "kind": "model",
                    "role": "stt",
                    "label": stt_spec["label"],
                    "size": int(stt_spec.get("size") or 0),
                    "spec": stt_spec,
                }
            )
        for sc in missing_sidecars:
            missing.append(
                {
                    "kind": "model",
                    "role": "sidecar",
                    "label": f"30B encoder ({sc['filename']})",
                    "size": int(sc.get("size") or 0),
                    "spec": sc,
                }
            )
        if diar_spec is not None and diar_model_path is None:
            missing.append(
                {
                    "kind": "model",
                    "role": "diar",
                    "label": diar_spec["label"],
                    "size": int(diar_spec.get("size") or 0),
                    "spec": diar_spec,
                }
            )
        if vad_model_path is None and runtime_lookup is None:
            missing.append(
                {
                    "kind": "model",
                    "role": "vad",
                    "label": vad_spec["label"],
                    "size": int(vad_spec.get("size") or 0),
                    "spec": vad_spec,
                }
            )
        if (
            summary_spec is not None
            and llama_bin is not None
            and summary_model_path is None
        ):
            missing.append(
                {
                    "kind": "model",
                    "role": "summary",
                    "label": summary_spec["label"],
                    "size": int(summary_spec.get("size") or 0),
                    "spec": summary_spec,
                }
            )

        runtime_errors: dict[str, str] = {}
        download_error = ""
        if missing and consent_fn is not None and consent_fn(missing):
            for item in missing:
                if item["kind"] != "runtime":
                    continue
                eng = str(item["engine"])
                try:
                    installed = install_runtime_binary(
                        rt_root,
                        eng,
                        backend=pref_backend,
                        progress=(
                            (lambda d, t, lbl=item["label"]: progress_fn(lbl, d, t))
                            if progress_fn
                            else None
                        ),
                    )
                    if eng == "audiocpp":
                        audiocpp_bin = installed
                        vad_model_path = vad_model_path or find_bundled_silero_vad(
                            installed
                        )
                except RuntimeInstallError as exc:
                    runtime_errors[eng] = str(exc)

            model_downloads: list[dict[str, Any]] = []
            for item in missing:
                if item["kind"] != "model":
                    continue
                spec = item["spec"]
                dest = mdl_root / spec["filename"]
                model_downloads.append(
                    {
                        "role": item["role"],
                        "url": spec["url"],
                        "dest": dest,
                        "sha256": str(spec.get("sha256") or ""),
                        "progress": (
                            (lambda d, t, lbl=item["label"]: progress_fn(lbl, d, t))
                            if progress_fn
                            else None
                        ),
                    }
                )
            if model_downloads:
                try:
                    download_many(model_downloads)
                except Exception as exc:
                    download_error = f"model download failed: {exc}"
                for dl in model_downloads:
                    if not Path(dl["dest"]).is_file():
                        continue
                    if dl["role"] == "stt":
                        stt_model_path = Path(dl["dest"])
                    elif dl["role"] == "diar":
                        diar_model_path = Path(dl["dest"])
                    elif dl["role"] == "vad":
                        vad_model_path = Path(dl["dest"])
                    elif dl["role"] == "sidecar":
                        missing_sidecars = [
                            sc
                            for sc in missing_sidecars
                            if sc["filename"] != Path(dl["dest"]).name
                        ]
                    elif dl["role"] == "summary":
                        summary_model_path = Path(dl["dest"])

        if audiocpp_bin is None:
            return LocalAiResult(
                error=runtime_errors.get("audiocpp")
                or "audio.cpp runtime missing (run `alchemux doctor` to install)"
            )

        # Verify required loader families on real managed binaries (not version checks).
        if (
            runtime_lookup is None
            and audiocpp_status is not None
            and audiocpp_status.outdated
        ):
            loaders = list_audiocpp_loaders(audiocpp_bin)
            if loaders and not REQUIRED_AUDIOCPP_FAMILIES.issubset(loaders):
                missing_fam = ", ".join(sorted(REQUIRED_AUDIOCPP_FAMILIES - loaders))
                return LocalAiResult(
                    error=f"Installed audio.cpp is missing required loader(s): {missing_fam}. Run `alchemux doctor` to upgrade."
                )

        if stt_model_path is None:
            return LocalAiResult(
                error=download_error
                or "stt model missing (run `alchemux config` or `alchemux doctor` to download)"
            )
        if missing_sidecars:
            names = ", ".join(sc["filename"] for sc in missing_sidecars)
            return LocalAiResult(
                error=download_error
                or f"30B encoder sidecar missing ({names}); run `alchemux doctor` to download"
            )

        # Re-check hardware once via single-shot --list-devices --json (if real binary).
        hw = (
            probe_hardware_runtime(audiocpp_bin, hardware)
            if runtime_lookup is None
            else pre_hw
        )
        run_backend = preferred_backend_for_hardware(hw.backend)
        tier = "C_small_pair"
        if use_30b:
            sidecars = stt_spec.get("sidecars") or []
            encoder_bytes = sum(int(sc.get("size") or 0) for sc in sidecars)
            decoder_bytes = int(stt_spec.get("size") or 0)
            if hardware == "cpu":
                notices.append(
                    'Running 30B model on CPU (explicit hardware = "cpu"); expect slow processing.'
                )
                run_backend = "cpu"
            else:
                tier = pick_tier(
                    hw,
                    decoder_bytes=decoder_bytes,
                    encoder_bytes=encoder_bytes,
                )
                if tier == "C_small_pair":
                    return LocalAiResult(
                        error=(
                            "Insufficient GPU VRAM/RAM for 30B model "
                            "(never auto-degrades to CPU). Switch to "
                            '`nemotron-3.5-asr-0.6b` or set `local_ai.hardware = "cpu"`.'
                        )
                    )
                if tier == "B_30B_offload":
                    notices.append(
                        "30B model using expert offload (nemotron_transcribe.disk_experts=true) due to free VRAM."
                    )

        raw_result = transcribe_fn(
            media_path,
            stt_model_path,
            stt_model=stt_model,
            diarizer_model_path=diar_model_path,
            vad_model_path=vad_model_path,
            language=language,
            translate_to=translate_to,
            diarize=diarize,
            speaker_mode=speaker_mode,
            backend=run_backend,
            device_index=hw.device_index if run_backend == "cuda" else None,
            tier=tier,
            binary=audiocpp_bin,
            on_stage=lambda stage: _status(stage),
        )
        if isinstance(raw_result, SttResult):
            transcript = raw_result.text
            entries = raw_result.entries
            translated_from = raw_result.translated_from
            if raw_result.warning:
                notices.append(raw_result.warning)
        else:
            transcript = str(raw_result or "")
            entries = []
            translated_from = ""

        effective_save_timeline = (
            bool(save_seglst)
            if save_seglst is not None
            else bool(save_speaker_timeline)
        )
        # FR-11: --translate-to skips SRT, VTT, and speaker timeline sidecars.
        is_translation = bool((translate_to or "").strip())
        effective_write_captions = bool(write_captions) and not is_translation
        timeline_saved: Optional[Path] = None
        srt_saved: Optional[Path] = None
        vtt_saved: Optional[Path] = None
        caption_err = ""
        media = Path(media_path)

        if effective_write_captions and entries:
            sealed_duration = probe_media_duration_sec(media)
            try:
                srt_saved, vtt_saved, timeline_saved = export_captions(
                    media,
                    entries,
                    diarized=diarize,
                    speaker_prefix=caption_speaker_prefix,
                    save_speaker_timeline=effective_save_timeline,
                    max_duration_sec=sealed_duration,
                )
            except (CaptionExportError, OSError) as exc:
                caption_err = str(exc)
                notices.append(f"Caption export failed: {exc}")

        if (
            not is_translation
            and timeline_saved is None
            and effective_save_timeline
            and entries
        ):
            try:
                timeline_saved = write_speaker_timeline_json(
                    entries, speaker_timeline_path_for(media)
                )
            except OSError as exc:
                notices.append(f"Could not save speaker timeline file: {exc}")

        notice_text = " | ".join(n for n in notices if n)
        if on_stt_complete is not None and transcript:
            try:
                on_stt_complete(
                    LocalAiResult(
                        transcript=transcript,
                        translated_from=translated_from,
                        speaker_timeline_path=timeline_saved,
                        srt_path=srt_saved,
                        vtt_path=vtt_saved,
                        caption_error=caption_err,
                        notice=notice_text,
                    )
                )
            except KeyboardInterrupt:
                raise
            except Exception:
                pass
        summary = ""
        if run_summarize and transcript:
            if llama_bin is None:
                return LocalAiResult(
                    transcript=transcript,
                    translated_from=translated_from,
                    speaker_timeline_path=timeline_saved,
                    srt_path=srt_saved,
                    vtt_path=vtt_saved,
                    caption_error=caption_err,
                    notice=notice_text,
                    error=llama_error
                    or "llama-cli not found on PATH (install llama.cpp: https://llama.app/)",
                )
            if summary_model_path is None:
                return LocalAiResult(
                    transcript=transcript,
                    translated_from=translated_from,
                    speaker_timeline_path=timeline_saved,
                    srt_path=srt_saved,
                    vtt_path=vtt_saved,
                    caption_error=caption_err,
                    notice=notice_text,
                    error=download_error
                    or "summary model missing (run `alchemux config` or `alchemux doctor` to download)",
                )
            try:
                summary = summarize_fn(
                    transcript,
                    summary_model_path,
                    binary=llama_bin,
                    prompt_text=prompt_text,
                    title=title,
                    chapters=chapters,
                    entries=entries,
                    force_cpu=(hardware == "cpu"),
                    max_tokens=resolved_max_tokens,
                    on_progress=lambda message: _status("summarizing", message),
                )
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                return LocalAiResult(
                    transcript=transcript,
                    translated_from=translated_from,
                    speaker_timeline_path=timeline_saved,
                    srt_path=srt_saved,
                    vtt_path=vtt_saved,
                    caption_error=caption_err,
                    notice=notice_text,
                    error=f"summary failed: {exc}",
                )
        return LocalAiResult(
            transcript=transcript,
            summary=summary,
            translated_from=translated_from,
            speaker_timeline_path=timeline_saved,
            srt_path=srt_saved,
            vtt_path=vtt_saved,
            caption_error=caption_err,
            notice=notice_text,
        )
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        return LocalAiResult(error=str(exc))
