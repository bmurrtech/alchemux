# AGENTS.md

Ops manual for agents working in this repo. Glossary: [CONTEXT.md](CONTEXT.md). ADRs: [docs/adr/](docs/adr/) ([index](docs/adr/index.md)). CLI-agent install/run guidance (not codebase ops): [backend/AGENTS.md](backend/AGENTS.md).

## Overview

Alchemux is a terminal-first media CLI (Python 3.12+) wrapping yt-dlp and system FFmpeg, with optional S3/GCP upload. Package root is `backend/` (`app` package); PyPI entrypoints `alchemux` / `amx`.

## Layout

- `backend/app/` — CLI, distill/seal pipeline, cloud, config
- `backend/app/tests/` — pytest suite
- `scripts/` — dev-only maintenance helpers (`generate_audiocpp_manifest.py` for pinned `audio.cpp` release manifests with strict SemVer & URL verification; `tiered_dep_upgrade.py` for cascading 3-pass `uv.lock` upgrades with per-tier cooldowns; `ai_dep_triage_workflow.py` for Antigravity `/run-workflow` dependency triage; `changelog_release_notes.py` to wrap editorial GitHub Release notes)
- `docs/` — install, commands, configs, design standards, legend, known issues, debug reporting, README screenshots under `docs/assets/`, editorial release notes under `docs/releases/`
- `docs/adr/` — architecture decision records (catalog stub in `docs/adr/index.md`)
- `knowledge/` — OKF index; glossary lives in CONTEXT.md
- `.scratch/` — local untracked agent dumps only (`visuals/`, `adr-optics/`; gitignored)
- `local_tests/` — optional local-only benchmark media and regression harness (gitignored)
- `CHANGELOG.md` — Keep a Changelog; keep `## [Unreleased]` current after implement/review
- `.github/workflows/` — `ci.yml`, `prek.yml`, `release.yml`

## Setup

```bash
uv sync --group dev
prek install --install-hooks
```

Alternate (editable without sync): `uv pip install -e .` then install pytest / use `uv run --group dev …`.

System FFmpeg (`ffmpeg` + `ffprobe` on PATH) required for real runs. YouTube on current yt-dlp also needs `yt-dlp-ejs` (declared dependency) and a JS runtime on PATH (Deno recommended). Optional local summarization requires system `llama.cpp` (`llama-cli` on `PATH` or `ALCHEMUX_LLAMA_BIN`); `audio.cpp` (local STT/VAD/diarization) remains Alchemux-managed. See [docs/install.md](docs/install.md), [CONTRIBUTING.md](CONTRIBUTING.md).

## Validation

```bash
uv run --group dev python -m pytest backend/app/tests -q
prek run --all-files
uv lock --check
```

CI (push/PR to `main`): [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs prek hygiene and pytest + uv smoke on Ubuntu/Windows/macOS as independent jobs (pytest still runs if prek fails). [`.github/workflows/prek.yml`](.github/workflows/prek.yml) is the same hygiene check on PRs and `main`. Dependency maintenance runs via local Antigravity `/automation` + `scripts/ai_dep_triage_workflow.py` paired with GitHub Rulesets, Dependabot security alerts, and `.coderabbit.yaml`. Release on `v*` tags: [`.github/workflows/release.yml`](.github/workflows/release.yml) gates on tag/version match, `uv lock --check`, pytest, `uv build`, and uvx smoke — not prek. Maintainer notes in [CONTRIBUTING.md](CONTRIBUTING.md).

Ruff (lint + format) via prek (`prek.toml` + `[tool.ruff]` in `pyproject.toml`). Target: py312, line-length 88.

## Style

- Prefer domain terms from [CONTEXT.md](CONTEXT.md) in seams, tests, and UX copy.
- No secrets in source; use env / `config.toml` (both ignored when local).
- Keep changes scoped; do not invent commands or flags.

## Git / PR

- Follow [CONTRIBUTING.md](CONTRIBUTING.md) and [AI-POLICY.md](AI-POLICY.md).
- Do not commit `.scratch/`, `/local_tests/`, `/pm/`, `/docs/prd/`, or harness dirs (`.agents/`, `.claude/`, `.cursor/`).
- Do not commit, push, tag, release, or open a PR unless requested.

## Release cut

When cutting a version (authorized `version` + channel; tag `v<version>`):

1. **Bump** `[project].version` in [`pyproject.toml`](pyproject.toml) to match the authorized SemVer (release workflow validates tag ≡ this field).
2. **Upkeep release-cut:** promote `CHANGELOG.md` `## [Unreleased]` → dated `## [X.Y.Z]` and leave a fresh empty Unreleased.
3. **CONTEXT (if applicable):** if the cut resolves or changes domain terms (deps, install contract, decode path, etc.), update [CONTEXT.md](CONTEXT.md) / `knowledge/` via the **context** skill — do not leave glossary drift.
4. Commit on the release SHA, then publish only via annotated tag `vX.Y.Z` (see [`.github/workflows/release.yml`](.github/workflows/release.yml)). Do not invent SemVer without authorization.

## Boundaries

- Do not put exploratory dumps in tracked `docs/` — use `.scratch/`.
- Do not redefine glossary terms in this file; link CONTEXT. Do not edit `CONTEXT.md` or `knowledge/` from **upkeep** — use the **context** skill.
- Project skills (if added) live only under `skills/`; do not invent skill paths elsewhere.
- After **implement** or **code-review**, run **upkeep** then **context**. After a **release cut**, ensure pyproject version + CHANGELOG dated section match the tag.
- Interactive wizards (`alchemux setup`, `alchemux config`) are human-only when operating the shipped CLI; use flags for agent-driven runs (see backend/AGENTS.md).
- `backend/AGENTS.md` is CLI-agent guidance (not codebase ops). No docx tooling in this repo.

## Security

- Never hardcode credentials, tokens, or cloud keys.
- Mask secrets in logs and error output.
- Dependency / Oct 2026 Brotli triage: [docs/known-issues.md — Dependency security](docs/known-issues.md#dependency-security-oct-2026). Default install is `yt-dlp` + `yt-dlp-ejs` and omits optional Brotli; keep system FFmpeg current. Tiered dependency maintenance runs via local Antigravity `/automation` + `scripts/ai_dep_triage_workflow.py` paired with GitHub Dependabot security alerts, GitHub Rulesets, and CodeRabbit reviews.

## Testing

### Test index (OKF)

- [Local AI tests](knowledge/local-ai-tests.md) — `uv run --group dev python -m pytest backend/app/tests/test_local_ai.py backend/app/tests/test_cancel_resume.py backend/app/tests/test_local_media.py -q`
- Optional local STT regression (only if `local_tests/` exists) — `uv run --group dev python -m pytest local_tests -q`; see `local_tests/README.md`

## References

- [README.md](README.md)
- [CHANGELOG.md](CHANGELOG.md)
- [docs/commands.md](docs/commands.md)
- [docs/design-standards.md](docs/design-standards.md) — read when adding a CLI command/stage, changing progress/spinner/warning/seal/fracture output, or updating `--help` panels or README screenshots
- [docs/legend.md](docs/legend.md)
- [docs/debug.md](docs/debug.md)
- [docs/known-issues.md](docs/known-issues.md)
- [knowledge/index.md](knowledge/index.md)
- [AI-POLICY.md](AI-POLICY.md)
