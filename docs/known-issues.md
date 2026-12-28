# Known issues

Curated list of **documented, recurring limitations** in Alchemux. This page helps you self-diagnose before opening a GitHub issue — it does **not** replace the [issue tracker](https://github.com/bmurrtech/alchemux/issues).

**Before opening an issue:** skim the table below, try the workaround, run `alchemux doctor`, and check [commands.md](commands.md) / [install.md](install.md). If your report is already listed here, only open an issue if the workaround fails or you have new reproduction details. To collect a local report, run `alchemux debug` and follow [debug.md](debug.md).

---

## Status legend

| Status | Meaning |
|--------|---------|
| **Active** | Ongoing in current releases; no full fix yet |
| **Mitigated** | Default behavior or docs reduce impact; may still occur |
| **Upstream** | Root cause in yt-dlp, FFmpeg, or the source site — track upstream |
| **By design** | Intentional product choice, not a bug |

---

## Known issues

| ID | Area | Symptom | Workaround / mitigation | Status |
|----|------|---------|-------------------------|--------|
| **KI-001** | Release | Pre-release software; rough edges and behavior changes between versions | Expect instability; pin a version with `uv tool install alchemux==…` if you need consistency | **Active** |
| **KI-002** | YouTube | HTTP **403** or failed **video** download | Video is **off by default**. Try audio-only first. For one run: `--video`. Same stream/client class of failure as KI-003 (not “move to residential IP”). Run `alchemux update`; see [CHANGELOG 0.1.6](../CHANGELOG.md#016---2026-08-22) | **Upstream** |
| **KI-003** | YouTube | HTTP **403** or **Requested format is not available** | **Cause:** player-client / SABR stream selection, or current yt-dlp missing EJS challenge solving (not residential CDN). Forcing `android,web` + `best` can now return storyboard-only formats. Default is yt-dlp stock clients + `ba/b`. Alchemux installs `yt-dlp-ejs`; YouTube also needs a JS runtime on PATH (**Deno** recommended). Override: `YTDL_PLAYER_CLIENT`. Run `alchemux update --force` if yt-dlp is stale. Optional advanced: `YTDL_IMPERSONATE`, `YTDL_FORCE_IPV4`, or cookies-from-browser via `alchemux config` / setup after enabling video (**at your own risk** — [configs.md](configs.md#cookies-from-browser-optional-at-your-own-risk)) | **Mitigated** |
| **KI-004** | Dependencies | `ffmpeg not found` / conversion fails | Install **system** FFmpeg (`ffmpeg` + `ffprobe` on PATH). Not bundled. See [install.md § FFmpeg](install.md#2-install-ffmpeg-required). Optional: `FFMPEG_PATH` in `.env` | **By design** |
| **KI-005** | yt-dlp | Extraction errors after a site or yt-dlp change | `alchemux update` (or `--force`). Throttled to once per day by default | **Upstream** |
| **KI-006** | Media defaults | Output has audio but no video | Expected: video disabled in defaults. Use `--video` for one run or enable in `config.toml` / `alchemux config` | **By design** |
| **KI-007** | Batch | Some URLs in a batch fail; rate limits | Built-in delay between items; reduce batch size; retry failed URLs. See [commands.md — batch](commands.md). For HTTP **429/402**, follow [configs.md — Rate limited](configs.md#rate-limited-http-429--402) (CAPTCHA + optional cookies at your own risk) | **Mitigated** |
| **KI-008** | CLI / TTY | Interactive prompts hang or exit in CI, SSH, or pipes (`E-USE-NO-TTY`) | Pass URL on the command line; use flags instead of wizards; batch needs a TTY for interactive source selection | **Active** |
| **KI-009** | Clipboard | `-p` / `--clipboard` fails or empty (`E-ENV-CLIPBOARD`) | Paste URL as an argument: `alchemux "https://…"`. Clipboard often unavailable over SSH or headless sessions | **Active** |
| **KI-010** | Linux UI | Download folder does not auto-open (`E-ENV-OPEN-FOLDER`; download still succeeds) | Install `xdg-utils` on Linux, or open the folder path shown in output manually ([install.md](install.md)) | **Active** |
| **KI-011** | Paths (WSL) | Permission or path errors on config/output | Common with mixed Windows/WSL paths — see [configs.md — WSL](configs.md) | **Active** |
| **KI-012** | Cloud | S3/GCP upload fails after download | Run `alchemux doctor`; verify credentials and bucket settings in `alchemux config` ([commands.md](commands.md)) | **Active** |
| **KI-013** | Legal / ToS | Site blocks download or account action | Ensure you have rights to the content and comply with the **source site’s terms**. Alchemux does not bypass DRM or access controls | **By design** |
| **KI-014** | Install | `uvx alchemux@latest --version` shows the latest PyPI release, but `amx -v` / `alchemux -v` still report an older version after `uv tool upgrade alchemux` | **Cause:** the persistent tool was installed from a local directory (`uv tool install .` or `--from /path/to/alchemux`), so upgrade rebuilds that checkout and does not fetch PyPI. Confirm with `uv tool list`. Remedy: `uv tool install --force alchemux` (or uninstall, then `uv tool install alchemux`), then re-check `amx -v`. To keep a checkout install, `git pull` in that tree first. See [README — Upgrade / uninstall](../README.md#3-upgrade--uninstall) | **Active** |

---

## Dependency security (Oct 2026)

Alchemux is a **Python + system FFmpeg** CLI. It does **not** ship Node, PHP, or a Brotli decoder.

| Advisory | Alchemux stance |
|----------|-----------------|
| **CVE-2026-111497** (Node2Shell / HTTP2Shell / Brotli OOB write) | Default `uv`/`pip` install of Alchemux uses `yt-dlp` + `yt-dlp-ejs` **without** `brotli` / `brotlicffi`. Confirm with `uv run yt-dlp --verbose --simulate -- URL` → Optional libraries must not list a vulnerable Brotli. If you install `yt-dlp[default]` or Homebrew yt-dlp extras, require **Brotli ≥ 1.2.1** (or 1.1.1 / 1.0.10 on older branches). |
| **PHP2Shell** (CVE-2026-109618 / 109619) | Not applicable to this repo (no PHP web runtime). |
| **Node runtime** | Not a project dependency. Patch host Node separately if you use it for other tools (fixed lines: 22.23.4+, 24.22.1+, 26.12.1+). |

Residual (by design, not Oct CVEs): untrusted media still flows through **system FFmpeg** and **mutagen** — keep FFmpeg OS packages current; treat download URLs as a trust boundary.

---

## Quick checks

```bash
alchemux doctor          # config, FFmpeg, paths
alchemux debug           # local allowlisted report bundle
alchemux update          # refresh yt-dlp
alchemux update --force  # bypass daily throttle
alchemux -h              # flags and non-interactive usage
# Optional: confirm no vulnerable Brotli in the Alchemux env
uv run yt-dlp --verbose --simulate -- "https://www.youtube.com/watch?v=jNQXAC9IVRw"
# Drop stale known-issue repeat state (config work dir):
# rm "<config-dir>/.temp/debug/repeat-state.json"
```

---

## Reporting something new

1. Confirm it is **not** already covered in the table above.
2. Note **ID** if related (e.g. “KI-003, workaround failed after update”).
3. Run `alchemux debug`, review the bundle, then open the printed GitHub URL or **[GitHub Issues](https://github.com/bmurrtech/alchemux/issues/new/choose)** with: Alchemux version, OS, fracture code, and the reviewed bundle (no secrets). See [debug.md](debug.md).

Maintainers may add rows here when a limitation is understood and recurring; use the issue tracker for individual reports and discussion.
