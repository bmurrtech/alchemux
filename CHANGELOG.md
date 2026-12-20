# Changelog

All notable changes to Alchemux are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/bmurrtech/alchemux/compare/v0.1.8...HEAD
[0.1.8]: https://github.com/bmurrtech/alchemux/compare/v0.1.7...v0.1.8
[0.1.7]: https://github.com/bmurrtech/alchemux/compare/v0.1.6...v0.1.7
[0.1.6]: https://github.com/bmurrtech/alchemux/compare/v0.1.4...v0.1.6
[0.1.4]: https://github.com/bmurrtech/alchemux/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/bmurrtech/alchemux/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/bmurrtech/alchemux/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/bmurrtech/alchemux/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/bmurrtech/alchemux/releases/tag/v0.1.0
