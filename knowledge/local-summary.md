---
title: Local summary
description: On-device summarization of a local STT transcript via llama.cpp.
type: concept
tags: [summary, local-ai]
---

# Local summary

On-device summarization of a local STT transcript via an optional system `llama.cpp` (`llama-cli` on `PATH` or `ALCHEMUX_LLAMA_BIN`). Alchemux does not download, pin, or execute legacy `<app_data>/runtimes/llama/` binaries; `alchemux setup` stays non-blocking (saving `auto_summarize = true` and printing the OS-specific install/upgrade command at the end of setup when `llama-cli` is missing or incompatible), and `alchemux doctor` probes `llama-cli --help` for required flags (`--jinja`, `--reasoning`), prints dynamic OS-specific install/upgrade commands inline and in the issue summary, and flags unused legacy `runtimes/llama/` directories for optional TTY cleanup (suppressed when `product.dev_mode = true`). Setup offers local summary default-off (`N/y`) on every machine. When Bolt does not fit detected hardware, the prompt notes that summary is optional and not recommended.

The only summary model is NVIDIA Nemotron 3.5 Bolt E4B (`UD-Q4_K_XL`). Output length uses a summary max tokens preset (`2048` / `4096` / `6144`); setup writes a hardware-suggested preset when summary is enabled, and `alchemux config` can change it. Context stays `-c 8192`; chunk/merge passes cap at `2048` tokens and omit the full chapter outline on multi-chunk partial/intermediate passes. Empty or placeholder chapter bodies soft-fail product summary while preserving Transcript and captions. The digest is Title, Overview, thematic sections, and Key takeaways — the word-correction list is dropped. Transcript text is wrapped in `<transcript_data>` delimiters and treated strictly as untrusted data against prompt injection. When yt-dlp chapters exist, chunking best-effort aligns them to transcript timestamps (falling back to speaker-turn boundaries) with recursive merging when partial digests exceed `-c 8192`. See [CONTEXT.md](../CONTEXT.md) and [PRD 0003](../docs/prd/0003-PRD-audiocpp-stt-vad-diarization.md).
