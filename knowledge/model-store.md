---
title: Model store
description: Where Alchemux keeps or reuses local STT, VAD, diarization, and summary weights and managed runtimes.
type: concept
tags: [models, local-ai]
---

# Model store

Default weights live under the OS-dynamic Alchemux application directory (`models/` — STT, Silero VAD fallback, diarizer, and summary weights), with the managed `audio.cpp` binary in the sibling `runtimes/` directory (`llama.cpp` is an optional system prerequisite on `PATH` / `ALCHEMUX_LLAMA_BIN`, never stored or downloaded into `runtimes/`):

- macOS: `~/Library/Application Support/Alchemux/{models,runtimes}`
- Linux: `${XDG_CONFIG_HOME:-~/.config}/alchemux/{models,runtimes}`
- Windows: `%APPDATA%\Alchemux\{models,runtimes}`

Runtimes and models are pinned under **separate manifests** with immutable revisions, byte sizes, and SHA-256 digests. Runtimes are never silently swapped mid-run: pin mismatches keep running the installed binary with a `doctor` upgrade hint (hard-failing only if `--list-loaders` lacks a required family), and `doctor` performs TTY-gated atomic upgrades.

Users may point `local_ai.model_store` at compatible weights matched by filename, byte size, and SHA-256; runtimes never execute from a custom store. Clearing Alchemux’s store removes only its own `models/` and `runtimes/`, and `doctor` can interactively purge unused weights (including an unused diarizer) from Alchemux’s `models/` without touching a custom external path. When **dev mode** is on, `doctor` may list unused files but must not purge them. See [CONTEXT.md](../CONTEXT.md) and [PRD 0003](../docs/prd/0003-PRD-audiocpp-stt-vad-diarization.md).
