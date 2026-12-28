# Changelog

All notable changes to Alchemux are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.3] — 2026-12-28

Patch: automated AI dependency maintenance harness, expanded test contracts, CodeRabbit review config, and Node 24 GitHub Actions upgrades.

### Added

- Offline mocked upload seam tests for `S3Uploader` and `GCPUploader` in `backend/app/tests/test_cloud_upload_seams.py`
- Pinned `audio.cpp` manifest contract tests and strict stable SemVer tag validation (`vMAJOR.MINOR.PATCH`) in `backend/app/tests/test_audiocpp_manifest_contract.py`
- Per-tier `--exclude-newer` cooldown support (`1d`/`5d`/`7d`), `--cve-mode`, and `--tier` filtering in `scripts/tiered_dep_upgrade.py`
- Strict SemVer filtering and `--verify-urls` HTTP HEAD / SHA-256 verification in `scripts/generate_audiocpp_manifest.py`
- Reusable Antigravity dynamic workflow (`scripts/ai_dep_triage_workflow.py`) and `.coderabbit.yaml` repository review config

### Changed

- Upgraded GitHub Actions workflows (`ci.yml`, `prek.yml`, `release.yml`) to Node 24 action releases (`actions/checkout@v7`, `astral-sh/setup-uv@v10.4.2`, `j178/prek-action@v3.1.3`, `actions/upload-artifact@v7`, `actions/download-artifact@v8`)
- Replaced legacy scheduled GitHub Actions upgraders with local Antigravity `/automation` + `/run-workflow` paired with GitHub Rulesets, Dependabot security alerts, and two-stage CodeRabbit reviews

### Removed

- Removed legacy `.github/workflows/deps-watch.yml` and `.github/workflows/audiocpp-bump.yml` workflows

### Fixed

- Updated stale `test_live_local_ai_single_url_transmutation` model config from `whisper-large-v3-turbo` to `nemotron-3.5-asr-0.6b`
- Document that `uv tool upgrade alchemux` keeps a local-directory tool install, so `amx -v` can lag PyPI until `uv tool install --force alchemux` ([KI-014](docs/known-issues.md))

## [0.2.2] — 2026-12-26

Patch: Alchemical Pulse CLI refresh, agent design standards, grouped `--help` panels, trackable README screenshots, and cross-platform CI fixes (Windows, macOS, Ubuntu).

### Added

- Agent-focused visual design standards in [docs/design-standards.md](docs/design-standards.md) documenting Variant 2 (**Alchemical Pulse**), status glyphs, panel borders, motion/static fallbacks, and cross-platform CI invariants (`NO_COLOR`, UTF-8 stdio, ANSI-stripped help assertions)
- Trackable README hero and CLI usage screenshots under `docs/assets/` (`alchemux-hero.png` and `alchemux-usage.png`)
- `ArcaneConsole.print_warning()` helper and `AI_CADENCE` / `animations` option honoring `[ui].animations` and `[ui].plain`

### Changed

- Applied **Alchemical Pulse** styling in `ArcaneConsole`: responsive `~∿` wave `Rule` phase headers (`gold3`), `magenta` local-AI spinner accent (`stage_status(..., ai=True)`), `cyan`→`green` determinate bar with `gold3` pulse, `box.DOUBLE` Seal panels, `box.HEAVY` `FRACTURED` panels, unified `!` warning glyph, and unwrapped stage-label column widths (`10` arcane / `16` technical)
- Grouped root `alchemux --help` options into `Media & Output`, `Local AI`, `Storage & Config`, and `Display & Diagnostics` panels with a concise `Examples:` epilog
- Removed zero-duration flicker spinners on instant `vessel`, `attune`, and `purge` steps in `distill`
- Updated `README.md` to reference local `docs/assets/alchemux-hero.png` (without error/fracture noise) and `docs/assets/alchemux-usage.png` instead of external Imgur URLs, and moved `Features` above `About`
- Added cross-reference from `docs/legend.md` to `docs/design-standards.md`

### Fixed

- Reconfigured `stdout`/`stderr` to UTF-8 (`errors="replace"`) in `app.entrypoint:main()` so Windows `cp1252` consoles no longer raise `UnicodeEncodeError` on ritual glyphs
- Stopped `ArcaneConsole` and `alchemux debug` from forcing ANSI escape codes on non-TTY stdout, `--plain`, or `NO_COLOR=1`
- Stripped ANSI escape codes before flag substring assertions in `test_root_help_and_normalize_include_new_local_ai_flags`
- Make local-media and Windows CLI test fixtures independent of optional FFmpeg Vorbis and POSIX-only path, stub, and signal assumptions

## [0.2.1] — 2026-12-26

Patch: first publishable cut of the unpublished 0.2.0 feature set, plus hygiene fixes and a split between prek CI and the uv release gate.

### Changed

- Split CI gates so prek stays a local pre-commit and PR/`main` hygiene check, pytest runs even when prek fails, and `v*` release publication gates on `uv lock --check`, pytest, `uv build`, and uvx smoke rather than prek

### Fixed

- Apply Ruff lint/format and end-of-file fixes so the tree matches prek hooks after the unpublished `v0.2.0` tag

## [0.2.0] — 2026-12-26

Minor: on-device transcription, captions, optional summaries, local media input, plus the unpublished 0.1.8 debug and YouTube fixes.

### Added

- Optional on-device local STT and summary: setup/config toggles, `--transcribe` / `--no-transcribe` / `--no-summarize` (including `alchemux batch` forwarding), companion Summary and Transcript sections, OS-dynamic application-directory model/runtime store (`models/` + `runtimes/`), verified custom model reuse (filename + size + SHA-256), interactive download consent and concurrent downloads, `config show` local-AI rows, and `doctor`/`debug` readiness + guided repair
- Replaced `whisper.cpp` STT with managed `audio.cpp` (`v0.9.9` pinned separate runtime manifest with Windows CUDA 12.4 + `cudart`, Linux x64 CUDA colab-gated, `-cpu-portable`, macOS Metal/CPU, ARM64 unavailable notice, pin-mismatch upgrade hint + `doctor` atomic upgrade, and `--list-loaders` feature checks)
- Zero-dependency hardware probing (`nvidia-smi` + stdlib RAM pre-install; single-shot `audiocpp_cli --list-devices --json` post-install) with pure `pick_tier()` (`A_30B_resident` / `B_30B_offload` / `C_small_pair`), `local_ai.hardware` (`auto` | `cpu`), dynamic setup wizard flow (`Y/n` STT, Tier A/B `y/N` 30B, `Y/n` diarization, Auto language, summary default-off `N/y`), and kill-switch diarizer download rule
- Silero VAD silence gating (preserving exact sample count `N` on diarized 0.6B path; VAD slicing when diarization is off or on 30B; pinned fallback weight if not bundled), Nemotron 3 Diarization Q8_0 streaming, final `seglst.json` parsing (`local_ai.save_speaker_timeline` default `true`, `<stem>.speaker-timeline.json`; set `false` to omit timeline while keeping SRT/VTT), `< 2.0 s` ghost-speaker filter, single-speaker plain-prose collapse, and 8-speaker ceiling note
- Optional Nemotron 3.5 Transcribe 30B `IQ4_NL` (official/Jmica pin candidate, Tier A→B offload step-down, built-in `default` + `translation` templates only, hour-plus chunking near 50 min with `Part k — speaker IDs reset`), `--language` (40-language short-code table + 0.6B locale map) and `--translate-to` (30B English v1, `"Translated from <lang>"` companion front matter, preflight error on 0.6B)
- Detect-only FFmpeg minimum-version security advisory in `alchemux doctor`, `scripts/generate_audiocpp_manifest.py`, and scheduled `.github/workflows/audiocpp-bump.yml` contract-check workflow
- `alchemux doctor` unused-model detection and TTY-gated `Y/n` purging scoped strictly to Alchemux's own `models/` directory (non-TTY read-only; external `local_ai.model_store` untouched)
- Mid-run duplicate/overwrite guard in `distill` (`N/y` prompt on TTY, skip with warning on non-TTY) plus `--overwrite` one-run override flag across root CLI, `invoke`, and `batch`
- Opt-in single-request live local-AI probe (`ALCHEMUX_LIVE_LOCAL_AI=1`) separate from deterministic offline and local-HTTP CLI fixtures
- Editable local summary prompt at `summary-prompt.md` beside `config.toml`: `setup` copies the shipped prompt, `config show` lists the path, and `doctor` restores the shipped prompt when the file is missing, empty, or the configured path does not exist
- Local summary prompt (`summary-prompt.md`) drops the word-correction list, wraps transcript text in `<transcript_data>` delimiters as untrusted data against prompt injection, aligns chunks best-effort to yt-dlp chapter timestamps (speaker-turn fallback), and merges partial digests recursively within `-c 8192`
- Off-by-default `product.dev_mode` (`config.toml` + `alchemux config` → Product & Dev Settings): when enabled, `alchemux doctor` lists unused model-store files and legacy `runtimes/llama/` directories without offering or running purge
- Product SRT and WebVTT caption export (`app.core.captions`) built from speaker-timeline turns (42-char × 2-line wrapping, overlap clamping, integer-ms timestamps, FFmpeg `-c:s webvtt` conversion, header/count/monotonicity validation), omitting `Speaker N:` prefixes by default with optional `local_ai.caption_speaker_prefix` and VTT `speaker-N` cue ids
- Local media input on the root CLI, interactive paste, and clipboard (`mp4`, `mkv`, `mov`, `webm`, `mp3`, `m4a`, `aac`, `flac`, `wav`, `ogg`, `opus`): ffprobe validation with accepted-format list, non-destructive audio seal first, SHA-256 + audio start offset provenance in companion, multi-track selection (`default` flag → `media.audio.preferred_language` default `eng` → first; `--audio-track N` 1-based override), and local `--video` remux vs H.264/AAC MP4 normalize (recording `lossy=yes/no`; URL `--video` unchanged; batch stays URL-only)
- Configurable `local_ai.summary_max_tokens` presets (`2048` / `4096` / `6144`, context stays `8192`): hardware-suggested initial value written by setup (`2048` when RAM ≤ 8 GB or Bolt unfit, else `4096`), selectable in `alchemux config`, displayed in `config show`, and explicitly allowlisted in `config.toml` (not `.env`)
- Cancel-safe early companion metadata write (after mux/seal) and incremental rewrites (after upload, STT/captions with sidecar list, and summary), child process-tree termination on Ctrl+C (`app.utils.subprocess_utils`, including Windows `taskkill /T /F` ordering), stage + elapsed progress on both TTY and non-TTY/`--plain`, incomplete-seal resume (STT/captions or summary-only without re-download/re-ingest), and `.srt`/`.vtt`/`.speaker-timeline.json` overwrite detection
- Programmatic 3-pass cascading dependency upgrade script (`scripts/tiered_dep_upgrade.py`) and weekly scheduled workflow (`.github/workflows/deps-watch.yml`) that independently validates and applies green tiers (`pass1_critical_security` → `pass2_core_cli_media` → `pass3_cloud_dev`) in a single PR without blocking critical upgrades or affecting the `main` CI badge
- GitHub Sponsors sidebar via `.github/FUNDING.yml` for Ko-fi (`bmurrtech`) and Buy Me a Coffee (`bmurrtech`)

### Changed

- README covers local AI transcription, diarization, summarization, SRT/VTT captions, local media to 16 kHz FLAC, a Commands digest table, llama.cpp / audio.cpp / NVIDIA Nemotron acknowledgements, and `llama.cpp` as an optional `PATH` prerequisite (no longer downloaded by Alchemux)
- README adds an AI-agent CTA to `backend/AGENTS.md`, a Why Use Alchemux section, and an `amx` Commands table with a note that `alchemux` and `amx` are interchangeable
- README agent CTA is a TIP with a copy-paste prompt that points agents at the public GitHub `backend/AGENTS.md`
- Rewrote `backend/AGENTS.md` for non-TTY agent runs: intent-to-flag routing, prereqs, hardware bar for summarization, sequential URL processing instead of TTY `batch`, known-issue recovery, and GitHub issue drafts for third-party summary API requests
- Expanded `backend/AGENTS.md` with broader user-intent examples covering download, video, local files, captions, summary, translation, inspect, doctor, update, debug, cloud, and multi-URL runs
- Decoupled `llama.cpp` from Alchemux's managed runtime downloads: removed pinned `llama.cpp` binaries from `runtime_manager.py`, resolve `llama-cli` strictly from `PATH` or `ALCHEMUX_LLAMA_BIN` with a `--help` probe for `--jinja`/`--reasoning`, keep `alchemux setup` non-blocking (printing the OS-specific install/upgrade command at the end of setup when summarization is enabled and `llama-cli` is missing or outdated), surface dynamic OS-specific install/upgrade commands inline and in the `alchemux doctor` issue summary, ignore legacy `<app_data>/runtimes/llama/` directories, and flag unused legacy directories in `alchemux doctor` (with optional TTY cleanup suppressed when `product.dev_mode = true`); `audio.cpp` remains Alchemux-managed
- Changed `local_ai.save_speaker_timeline` default to `true` and wired `export_captions()` to honor it so setting `false` omits `<stem>.speaker-timeline.json` while still writing `.srt` and `.vtt`
- Upgraded `uv.lock` dependencies (including `yt-dlp 2026.12.12`, `cryptography 51.0.1`, `urllib3 2.8.1`, `requests 2.34.2`, `certifi 2026.11.20`, `typer 0.30.1`, `rich 15.0.0`, `mutagen 1.48.1`, `boto3 1.45.8`, `google-cloud-storage 3.18.2`, `pytest 9.2.0`)
- Local summary defaults off (`N/y`) on every machine; Bolt E4B (`nemotron-3.5-bolt-e4b`) is the only summary model (Qwen 3.5 4B and Inkling 2 Mini removed from setup, config, registry, and docs; unreleased configs referencing them resolve to Bolt). 30B opt-in prompt asks `Use 30B for better speaker labels? Longer processing.` (default No)
- Local summary chunk/merge cap raised from `1024` to `2048` tokens, final pass uses `local_ai.summary_max_tokens` (default `4096`), multi-chunk partial/intermediate prompts omit the full chapter outline, empty/placeholder chapter bodies soft-fail product summary while preserving Transcript/captions, and FFmpeg 16 kHz extract timeout raised from `600 s` to `3600 s`
- `--translate-to` skips SRT, VTT, and speaker timeline sidecars while preserving translated Transcript and `Translated from <lang>` front matter
- Deduplicated `local_ai` default dicts in `config_manager.py` (derived from `local_ai_config.py`) and removed duplicate `Summary prompt:` line below the `config show` table
- Renamed user-facing SegLST to **speaker timeline** (`app.core.speaker_timeline`, `local_ai.save_speaker_timeline`, `<stem>.speaker-timeline.json`); legacy `<stem>.seglst.json` sidecars and `local_ai.save_seglst` remain readable (internal engine work-dir `seglst.json` unchanged)
- Summary engine runs one-shot `llama-cli` with explicit `-c 8192 -ctk q8_0 -ctv q8_0 --jinja --reasoning off --chat-template-kwargs '{"enable_thinking":false}' --temp 0.3 --top-p 0.95` and defensive thought-block / special-token stripping so KV cache clears per run and reasoning markers never leak into `.info.md`
- Interactive and non-TTY/`--plain` local STT and summary runs show stage status and elapsed time for audio prep, speech detection, speaker identification, transcription, and summarization including generation t/s
- Default `paths.output_dir` now resolves dynamically to the OS media folder (`~/Movies` on macOS, `~/Videos` on Linux, `C:\Users\<username>\Videos` on Windows), with `alchemux setup` prompting `Y/n` and offering `~/Downloads` when declined (existing configs unchanged)

### Fixed

- Dot-based title truncation and cross-platform filename sanitization: added `sanitize_title_stem()` (no `os.path.splitext` on bare titles; wired `media.video.restrict_filenames` + `RESTRICT_FILENAMES` env override directly onto the stem; prefixes Windows reserved names including dotted stems like `NUL.2.0`; strips control/zero-width/bidi chars while keeping emoji ZWJ in unrestricted mode; caps stems at 100 chars / 180 UTF-8 bytes; falls back cleanly on empty/emoji-only titles), escaped `%` → `%%` in literal yt-dlp `outtmpl` prefixes, exposed `media.video.restrict_filenames` in `EphemeralConfig`, and fixed `scry.discover_companions()` for dotted media stems
- Live E2E `audio.cpp` `v0.9.9` integration fixes: added the missing `Nemotron-3.5-ASR-Streaming-0.6B-GGUF/` subdirectory to the `nemotron-3.5-asr-0.6b` registry URL; included the target filename in `model_download.py` failure messages; handled empty Silero VAD results when `audiocpp_cli` omits `--segments-out` and emits key=value metadata on stdout; switched Tier B 30B offload option from `moe_disk_experts=true` to `nemotron_transcribe.disk_experts=true`; parsed `nemotron_transcribe.result.v1` `custom_schema_output` (with `<spk:N>` and `text_output=` fallbacks) for 30B diarization and translation; documented idempotent reuse and guided model/runtime upgrades in `docs/install.md` (with short callouts in `README.md` and `docs/configs.md`)
- Apple Silicon Metal 30B fit gate in `pick_tier()` (`A_30B_resident` when Metal working set / unified RAM fits decoder+encoder plus margin; `C_small_pair` refusal without silent CPU fallback when unfit), aligned `nemotron-3.5-transcribe-30b` registry label (`Metal/CUDA`), `config` wizard warning, and `doctor` warning
- Multi-format URL runs (`--video --transcribe`) no longer overwrite `# Summary`, `# Transcript`, or `## Sidecars` in the companion file on subsequent formats or cloud-URL updates
- Windows `terminate_process_tree()` now invokes `taskkill /T /F /PID` before `proc.terminate()` so child process trees are cleaned up while the parent PID is still alive
- `read_companion_sections()` now stops scanning header fields (`Video Output`, `Translated from`) once `Description` / `Chapters` / `Sidecars` / `# Summary` begins, preventing spoofed description text from leaking into resumed companions
- `alchemux setup` completion panel now directs users to `alchemux doctor` (instead of legacy `alchemux config doctor`), and moving `app.core.setup_wizard` imports inside `app.cli.commands.setup.setup()` resolved a circular import when importing `setup_wizard` standalone
- `docs/configs.md` YouTube `player_client` example now matches the stock-client default
- Shipped default `summary-prompt.md` is tracked under `backend/app/templates/` so installs can copy the local summary prompt

## [0.1.8] — 2026-12-19

Patch: local debug reporting, fracture codes, YouTube/yt-dlp-ejs distill defaults, and config/doctor fixes.

### Added

- `alchemux debug` collects a local allowlisted report bundle and prints a short GitHub issue URL; `alchemux doctor` ends with a CTA to run it
- Fracture codes and class exit codes for handled failures; unexpected errors print `E-INT-UNEXPECTED` and a debug CTA
- Environment-limit codes `E-USE-NO-TTY`, `E-ENV-CLIPBOARD`, and `E-ENV-OPEN-FOLDER` for KI-008, KI-009, and KI-010; folder-open failure stays a warning
- [docs/debug.md](docs/debug.md) human and agent filing steps; GitHub bug issue form
- README pointers to `alchemux debug` and [docs/debug.md](docs/debug.md)

### Fixed

- `alchemux doctor` repair menu crashed with `checkbox() got an unexpected keyword argument 'default'`
- A stale config pointer no longer switches config to the source-dev repo `.env` based on terminal cwd; fallback stays on the OS config dir
- `alchemux --version` / `-v` no longer loads config (or prints stale-pointer warnings)
- Doctor pointer repair now offers the OS config directory as the default, a custom path, and the current config directory as a third unchecked option
- Setup no longer copies a temp/test config over the live pointer target when the pointer did not change

### Changed

- Distill writes into a single `alchemux` folder under the chosen output dir instead of source-named folders (`youtube`, `podcasts`, `other`, …)
- yt-dlp staging uses a hidden `<config-dir>/.temp` work dir; legacy `./tmp` / `./temp` no longer create a visible `temp` folder beside sealed media
- Corrupt or unreadable media inspected with `alchemux scry` now prints `E-KI-FFMPEG-EXIT` instead of an unexpected-internal debug CTA
- YouTube distill defaults to yt-dlp stock clients and `ba/b` instead of `android,web` + `best`, which now fails with “Requested format is not available”
- YouTube downloads on current yt-dlp need the `yt-dlp-ejs` solver scripts (and a JS runtime such as Deno); without them n-challenge solving fails and streams can 403
- HTTP 403 audio fallback retries `ba/b` instead of bare format IDs `140`/`139`/`251`, which YouTube now suffixes (`251-19`)
- `alchemux update` upgrades in-process yt-dlp with `uv` when `pip` is missing, and prints platform update hints (`brew` / `apt`/`dnf`/`pacman` / `winget`)

## [0.1.7] — 2026-11-04

Patch: raise yt-dlp floor for current stable, document Oct 2026 Brotli triage for the default install path, and land agent-ops scaffold.

### Added

- Agent ops scaffold: root [AGENTS.md](AGENTS.md), [CLAUDE.md](CLAUDE.md) pointer, [knowledge/index.md](knowledge/index.md), [docs/adr/index.md](docs/adr/index.md)
- Local `.scratch/` pad (`diagrams/`, `adr-optics/`) for untracked agent dumps

### Changed

- `.gitignore`: also ignore `/pm/`, `.agents/`, `.claude/`, `/docs/prd/`, `.scratch/`
- Minimum `yt-dlp` dependency floor raised to `>=2026.10.26` (aligned with current stable; bare install still omits optional Brotli)
- `backend/requirements.txt` resynced to match `pyproject.toml` floors (prefer `uv.lock` as source of truth)

### Security

- Oct 2026 triage (CVE-2026-111497 / Node2Shell): default Alchemux packaging has **no** baked-in `brotli` / `brotlicffi` / `curl_cffi`; distill uses in-process `yt_dlp`, not PATH/Homebrew binaries. See [known-issues.md — Dependency security](docs/known-issues.md#dependency-security-oct-2026)

## [0.1.6] — 2026-08-22

Patch: YouTube HTTP 403 distill failures from default player clients / SABR streams, plus a working yt-dlp update path for pip installs.

### Fixed

- YouTube HTTP 403 on distill was **not** residential CDN blocking: default yt-dlp player clients were hitting SABR / stream URLs that return 403. Alchemux now defaults YouTube `player_client` to `android,web` (override: `YTDL_PLAYER_CLIENT` / `[ytdl] player_client`; use `default` for yt-dlp stock). See [known-issues.md — KI-003](docs/known-issues.md)
- `alchemux update` falls back to `pip install -U yt-dlp` when yt-dlp’s self-updater refuses pip/wheel installs (stale yt-dlp made 403s harder to clear)
- 403 fracture copy no longer says “CDN blocked / try residential IP”; points to `alchemux update` and `YTDL_PLAYER_CLIENT`

### Changed

- Minimum `yt-dlp` dependency floor raised to `>=2026.8.19`

## [0.1.4] — 2026-08-07

Patch: cloud object URL provenance after S3/GCP evaporate, scry picker fix, release notes from CHANGELOG, and clearer upgrade guidance.

### Added

- Cloud Object URL in the companion info file (immediately after Source URL) when S3/GCP evaporate succeeds — omitted when local-only or upload fails; never invents URLs
- Evaporate stage prints the object URL on success (in addition to the seal line); upload failure remains a soft fracture
- `alchemux scry` reads Cloud Object URL from the companion file (JSON `cloud_object_url`); Metadata Health shows the row only when present
- GitHub Release body includes the matching `CHANGELOG.md` section plus install and upgrade commands
- README tip: if `uv tool upgrade` fails, uninstall then reinstall

### Fixed

- `scry` / `inspect` interactive picker: InquirerPy `(value, name)` choices now return the path string (not a tuple); cancel no longer scry’s the default file

## [0.1.3] — 2026-08-05

Media embed enrichment release: thumbnail/chapter embeds, per-title folders, **embed-first Layer-2 metadata** (Artist/comment/date/SOURCE_URL), default-on **companion info file**, optional yt-dlp machine sidecars, safer browser-cookie opt-in (video-gated setup + auto-detect), actionable rate-limit recovery, setup-time EULA acceptance, and **`scry`** media inspection.

### Added

- yt-dlp thumbnail write and embed defaults for supported audio and video outputs
- Chapter embedding for opted-in MP4 and MKV video transmutations
- Per-title output folders (`<title>/<title>.<ext>`) for audio and video, with flat per-entry playlist layout
- Layer-2 mutagen enrichment: channel/uploader as Artist, compact sanitized description→comment, upload date, SOURCE_URL from the input distill URL
- Companion information file (`download.info_file`, default true; `info_file_format` `md`|`txt`) written as `<stem>.info.md` / `.info.txt` beside the seal (includes source URL)
- Setup prompt (default Yes) and config wizard **Download Settings** for companion info file + yt-dlp sidecars
- `download.ytdlp_sidecars` (default false) to optionally write yt-dlp `.info.json` + `.description`
- Shared HTTP 429 / 402 recovery guidance for CLI fractures and future TUI reuse
- Browser-cookie opt-in in setup (when video is enabled) and the config wizard, with pathlib auto-detect/auto-pick of a browser name stored in `config.toml`
- Explicit at-your-own-risk browser-cookie comments in both configuration templates
- Setup-first EULA acceptance (`Y/n`) with the GitHub terms link; persists `eula.*` to `config.toml`
- `alchemux scry` — ffprobe-backed media inspection with Rich report, Metadata Health, optional interactive picker, `--json` / `--raw` / `--verbose` (technical alias `inspect` remains callable but hidden from `--help`)

### Changed

- `ytdl.cookies_from_browser` is treated as a non-secret preference so the browser selector persists in `config.toml`; cookie contents remain inaccessible to Alchemux
- Setup skips the cookie prompt when video is disabled and **preserves** any existing cookie preference
- Rate-limit recovery copy points to `alchemux config` first (setup only after enabling video)
- Always-on yt-dlp Artist–Title parse-metadata is disabled (Artist comes from Layer-2)

### Fixed

- `alchemux config show|doctor|mv` dispatch so the root `[URL]` argument no longer steals `config`
- `config … --help` (e.g. `config mv --help`) reaches the config subcommand instead of root help

## [0.1.2] — 2026-08-03

UX polish release: quieter failures by default, guided FFmpeg checks in setup, OS-native download defaults, clearer install docs, and configurable log levels.

### Added

- `[logging]` config with canonical `level` values and aliases:
  - `quiet` (`q`, `silent`, `error`)
  - `warning` (`warn`, `default`) — recommended default
  - `info` (`i`, `normal`)
  - `verbose` (`v`)
  - `debug` (`d`, `trace`)
- Boolean aliases `logging.debug` / `logging.verbose` (override `level` when true)
- Setup system checks for ffmpeg/ffprobe with ENTER / O / Q recheck loop (detect only; never auto-install)
- OS-tailored FFmpeg install hints and optional browser open to GitHub `docs/install.md`
- Doctor checks for ffmpeg/ffprobe on PATH
- Default user content path `~/Downloads/Alchemux` (via `get_default_output_dir`) during setup
- WSL rejection of Windows-style paths (`C:\...`) with `/mnt/c/...` guidance
- Runtime fail-fast when ffmpeg/ffprobe missing, with short fracture + install hint
- `backend/app/utils/deps.py` dependency helpers
- Root `CONTEXT.md` domain vocabulary for tests and interfaces
- UX polish unit tests (`test_ux_polish.py`) as behavior specs (WSL paths, FFmpeg hints, technical terms, log-level aliases, quiet errors)
- TDD standards section in `backend/app/tests/AGENTS.md` (seams, naming, anti-patterns)

### Changed

- Handled failures log a short message by default; full tracebacks only with `--debug` / `logging.level = "debug"`
- Rich traceback handler gated to debug mode
- Setup output-directory UX: use default Downloads/Alchemux or choose custom
- README / install docs: persistent install first; optional “try without installing?” uses `uvx alchemux` only
- `amx` kept as CLI alias; confusing `uvx … amx` examples removed from quickstart
- `arcane_terms = false` maps remaining spinner text (e.g. `distilling...` → `downloading...`); sigils unchanged
- `alchemux debug` / `alchemux verbose` / config wizard sync `logging.level` and bool aliases
- Fracture causes strip ANSI noise and surface clearer ffmpeg / HTTP messages

### Fixed

- Traceback walls on download failures (e.g. HTTP 403) when not in debug mode
- Missing technical wording when `arcane_terms = false` (spinner still said “distilling…”)
- Cryptic missing-`paths.output_dir` behavior when WSL users paste Windows paths

## [0.1.1] — 2026-06-06

### Fixed

- Normalize root CLI flag order for common invocations
- Clarify `amx` / `uvx` usage (avoid unrelated PyPI `amx` package confusion)
- CI help tests under narrow terminal width
- Declare pytest in the `dev` dependency group for CI and release workflows
- GitHub release / PyPI Trusted Publishing environment tag rule

## [0.1.0] — 2026-06-06

### Added

- First PyPI publish of Alchemux (`uv tool install` / `uvx`)
- Interactive setup and config wizards, batch mode, clipboard URL input
- Optional S3 / GCP upload, config doctor, video download support
- Agent-oriented docs (`backend/AGENTS.md`) and contributor guide

[Unreleased]: https://github.com/bmurrtech/alchemux/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/bmurrtech/alchemux/compare/v0.2.0...v0.2.2
[0.2.1]: https://github.com/bmurrtech/alchemux/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/bmurrtech/alchemux/compare/v0.1.7...v0.2.0
[0.1.8]: https://github.com/bmurrtech/alchemux/compare/v0.1.7...v0.1.8
[0.1.7]: https://github.com/bmurrtech/alchemux/compare/v0.1.6...v0.1.7
[0.1.6]: https://github.com/bmurrtech/alchemux/compare/v0.1.4...v0.1.6
[0.1.4]: https://github.com/bmurrtech/alchemux/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/bmurrtech/alchemux/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/bmurrtech/alchemux/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/bmurrtech/alchemux/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/bmurrtech/alchemux/releases/tag/v0.1.0
