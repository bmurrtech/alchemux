---
title: Local STT
description: On-device speech-to-text, Silero VAD, diarization, speaker timeline, and captions for sealed Alchemux media.
type: concept
tags: [stt, vad, diarization, local-ai]
---

# Local STT

On-device speech-to-text of sealed media via managed `audio.cpp`, Silero VAD, and default-on speaker diarization. Default path (Tier C) runs Nemotron 3.5 ASR 0.6B Q8_0 streaming with optional Nemotron 3 Diarization Q8_0 (0.11 GB, downloaded only when diarization is enabled); machines whose Metal unified RAM or CUDA VRAM/RAM can hold the pair (Tiers A/B) may opt into Nemotron 3.5 Transcribe 30B `IQ4_NL` (~22.0 GB with encoder) using built-in `default` or `translation` templates only.

Setup probes hardware (`nvidia-smi` + stdlib RAM pre-install; `audiocpp_cli --list-devices --json` post-install), defaults STT and diarization on (`Y/n`), defaults 30B off (`y/N`) even when the pair fits, and defaults language to Auto with an option to pin English. One-run overrides include `--transcribe`, `--no-transcribe`, `--language`, and `--translate-to` (30B English v1, labeled `"Translated from <lang>"` in companion front matter).

STT reads the sealed audio and writes a temp 16 kHz mono WAV (3600 s timeout). Caption, transcript, and timeline times share that sealed-audio clock; the last caption cue end is clamped to the probed sealed-audio duration. Final speaker-timeline JSON (never accumulated streamed deltas) is persisted beside the seal by default (`local_ai.save_speaker_timeline = true`); setting it to `false` omits `<stem>.speaker-timeline.json` while still writing SRT and VTT captions. Default cue text has no `Speaker N:` prefix. `--translate-to` skips SRT, VTT, and speaker timeline while keeping the translated Transcript and `Translated from <lang>`. Ghost speakers under 2.0 s are filtered; single-speaker output collapses to plain prose without timestamps; the diarizer caps at 8 speakers. Linux/Windows ARM64 report STT unavailable (no Whisper fallback). See [CONTEXT.md](../CONTEXT.md) and [PRD 0003](../docs/prd/0003-PRD-audiocpp-stt-vad-diarization.md).
