---
title: Local AI tests
description: Test map for PRD 0003 audio.cpp STT, VAD, diarization, speaker timeline, hardware probing, and hardened summary seams.
type: test-map
tags: [tests, local-ai]
---

# Local AI tests

Seams: companion Summary / Transcript / `Translated from` sections (including spoofed-header boundary scan and multi-format URL companion preservation); early metadata write & incremental rewrites (sidecar list, local provenance SHA-256 / audio offset / track / video mode); cancel-safe child process cleanup (`app.utils.subprocess_utils`, including Windows `taskkill /T /F` ordering) and incomplete-seal resume (`inspect_seal_state`, `.info.txt` `Video Output` preservation); local media input classification, multi-track selection (`--audio-track`), `attached_pic` skip & HEVC `-tag:v hvc1`, audio seal clock clamp, and local `--video` remux/normalize; local AI config defaults, `summary_max_tokens` presets & `config.toml` allowlist, & OS-dynamic store paths; ephemeral skip; CLI flags (`--transcribe`, `--no-transcribe`, `--no-summarize`, `--overwrite`, `--language`, `--translate-to`, `--audio-track`) & batch forwarding; hardware probing (stdlib pre-install, defensive `--list-devices --json` parser, `pick_tier` including Metal unified-RAM / working-set 30B fit gate, `summary_fits_gpu`, `local_ai.hardware`); `product.dev_mode` toggle and `doctor` purge suppression (unused models and legacy `runtimes/llama/`); speaker timeline rename (`local_ai.save_speaker_timeline` default `true`, `<stem>.speaker-timeline.json`, honoring `false` while keeping SRT/VTT) and legacy `.seglst.json` / `save_seglst` compatibility; SRT/VTT caption export (`app.core.captions`, 42-char × 2-line wrapping, overlap clamping, sealed-audio duration clamp, FFmpeg `-c:s webvtt` validation, default no `Speaker N:` prefix, optional `local_ai.caption_speaker_prefix`, VTT `speaker-N` cue ids, `--translate-to` caption skip & stale sidecar suppression, soft-fail on caption error); separate pinned `audio.cpp` v0.9.9 runtime manifest (CUDA `cudart` extras, ARM64 unavailable, pin-mismatch outdated notice, upgrade), decoupled `llama-cli` PATH/`ALCHEMUX_LLAMA_BIN` prerequisite & `--help` flag probe, and model registry (`nemotron-3.5-asr-0.6b`, diarizer, Silero VAD, 30B `IQ4_NL`, Bolt-only summary, legacy Whisper/Parakeet/Gemma/Qwen/Inkling aliases, 40-language validation, English translation v1); Silero VAD gating (exact `N` samples, zeroed silence, empty short-circuit, slicing, 30B hour chunking); `< 2.0 s` ghost-speaker filter, single-speaker plain-prose collapse, `>= 2` speaker labels, 8-speaker cap note, `Part k` reset; STT adapter (streaming 0.6B + diarizer, final `seglst.json`, 30B offline & translation, 3600 s extract timeout); hardened summary prompt (`<transcript_data>` delimiters, no word-correction list, chapter alignment, recursive merge, 2048 chunk cap, placeholder soft-fail, `force_cpu`); setup/config/doctor (summary default-off, 30B opt-in prompt, kill-switch diarizer omission & unused purge, FFmpeg version advisory, summary-prompt restore, legacy migration, no duplicate `Summary prompt` row); debug allowlist; and tiered 3-pass dependency upgrade runner (`scripts/tiered_dep_upgrade.py`).

Run offline suite:

```bash
uv run --group dev python -m pytest backend/app/tests/test_local_ai.py backend/app/tests/test_cancel_resume.py backend/app/tests/test_local_media.py -q
```

Opt-in single-URL live integration check (only after human-confirmed model/runtime downloads):

```bash
ALCHEMUX_LIVE_LOCAL_AI=1 uv run --group dev python -m pytest backend/app/tests/test_live_media_probe.py -k test_live_local_ai_single_url_transmutation -q
```

Files: `backend/app/tests/test_local_ai.py`, `backend/app/tests/test_cancel_resume.py`, `backend/app/tests/test_local_media.py`, `backend/app/tests/test_live_media_probe.py`

Optional local-only regression: if `local_tests/` exists, agents may run `uv run --group dev python -m pytest local_tests -q` after STT/VAD/diarization/summary or model changes. See `local_tests/README.md`. Do not commit that directory or copy its media/transcripts into tracked files.

Related: Local STT, Local summary, Model store, Companion info file, Speaker timeline, Captions.
