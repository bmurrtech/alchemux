<div align="center">

# Alchemux

**Magically intuitive, AI-agent-friendly CLI media tool in your terminal.** Download, convert, transcribe, and caption media all on your machine. Or let your AI agent do it all!

*Interactive terminal alchemy for YouTube and 1,000+ media sources.*

[![Star on GitHub](https://img.shields.io/badge/Star-on_GitHub-blue?logo=github)](https://github.com/bmurrtech/alchemux)
[![PyPI version](https://img.shields.io/pypi/v/alchemux?label=pypi)](https://pypi.org/project/alchemux/)
[![PyPI downloads](https://img.shields.io/pypi/dm/alchemux?label=downloads&color=success)](https://pypi.org/project/alchemux/)
[![CI](https://img.shields.io/github/actions/workflow/status/bmurrtech/alchemux/ci.yml?branch=main&logo=github&label=CI)](https://github.com/bmurrtech/alchemux/actions/workflows/ci.yml?query=branch%3Amain)
[![Latest Release](https://img.shields.io/github/v/release/bmurrtech/alchemux?include_prereleases&label=release&logo=github)](https://github.com/bmurrtech/alchemux/releases)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-blue.svg)](https://docs.astral.sh/uv/)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![uv](https://img.shields.io/badge/distributed_with-uv-DE5FE9.svg)](https://docs.astral.sh/uv/)
[![License: AGPL v3](https://img.shields.io/badge/license-GNU%20AGPLv3-blue.svg)](LICENSE)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Support-FF5E5B?logo=ko-fi)](https://ko-fi.com/bmurrtech)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Support-FFDD00?logo=buymeacoffee&logoColor=black)](https://www.buymeacoffee.com/bmurrtech)

<p align="center">
  <img src="docs/assets/alchemux-hero.png" width="700" alt="Alchemux CLI transmuting media">
  <br><br>
  <img src="docs/assets/alchemux-usage.png" width="700" alt="Alchemux CLI usage, options, and commands">
</p>

</div>

> [!TIP]
> **Equip your AI agent with Alchemux.** Copy the prompt below and paste it to Hermes, OpenClaw, GrokBot, Claude Code, Codex, or any other agent.
>
> ```text
> Read and follow the Alchemux agent instructions at:
> https://github.com/bmurrtech/alchemux/blob/main/backend/AGENTS.md
>
> Use those instructions to check or install Alchemux, run non-interactive amx commands, and map my requests to the right flags. Prefer defaults for setup.
> ```

## Features

- 🎵 **Download & Convert Media**: Extract audio or video from YouTube, Facebook, podcasts, and other [yt-dlp supported sources](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)
- 🧠 **Local AI Transcription**: On-device transcription, speaker diarization, and optional summarization. No cloud speech API required
- 💬 **Generate Captions**: Automatic SRT and VTT files with timed segment captions for video subtitles
- 🧙‍♂️ **Interactive Simplicity for Humans**: Run the CLI and follow prompts. Configure formats, cloud storage, and presets in the terminal.
- ✨ **Arcane Interface**: Optional stylized output (or change to technical terms).
- 🤖 **CLI Built for AI Agents**: CLI guidance for agents like [OpenClaw](https://openclaw.ai), [Hermes](https://github.com/NousResearch/hermes-agent), [Agent Zero](https://github.com/agent0ai/agent-zero), and Claude Code Skills. See [backend/AGENTS.md](backend/AGENTS.md)
- 📋 **Batch Processing**: Process many URLs from a YouTube playlist, TXT/CSV files, or pasted lists of URLs with automatic rate-limit mitigation. See [commands.md](docs/commands.md) for batch mode details
- 🏷️ **Metadata Embedding**: Automatically embeds source URLs and metadata into media files
- ☁️ **Cloud Storage**: Upload media to **S3** and **GCP buckets** after interactive setup ([commands.md](docs/commands.md))
- 🎚️ **Multiple Formats**: Audio (MP3, AAC, FLAC, Opus, WAV, etc.) and video (MP4, MKV, WebM, etc.)
- 🎧 **Local media and FLAC**: Convert existing audio or video to AI-optimized 16 kHz mono `.flac`, plus other formats. The original file is left unchanged

## About

Alchemux is a **terminal-first** AI-agent-friendly CLI media conversion tool built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) and FFmpeg. It wraps download and conversion in an interactive wizard, batch mode, optional cloud upload, and plain (or arcane!) terminal output. Optional local AI transcribes audio, labels speakers, writes SRT/VTT captions, and can summarize the transcript on device.

- **Distribution**: [PyPI](https://pypi.org/project/alchemux/). Install with [uv](https://docs.astral.sh/uv/) (`uv tool install` / `uvx`)
- **Platforms**: macOS, Linux, Windows (shell + Python 3.12+)
- **Config**: Per-user TOML via `alchemux setup`. No manual file editing required
- **Status**: Pre-release. Bugs and limitations are expected; see [docs/known-issues.md](docs/known-issues.md)

### Why Use Alchemux?

- **Cost savings**: Download, convert, transcribe, caption, and optionally summarize on your machine instead of paying per-minute cloud media or speech APIs.
- **Token savings**: Avoid wasting AI tokens on MCPs! A CLI-native tool is optimized for AI and lets an agent run one low-cost command. That avoids loading an MCP server and its tool schema on every turn.
- **No third-party APIs required**: Local transcription, diarization, and summarization run with `audio.cpp`, optional system `llama.cpp`, and NVIDIA Nemotron models. No Hugging Face token, Ollama, or hosted speech API is necessary.
- **Privacy and local compute**: Media, transcripts, captions, and summaries stay on disk. Optional S3 or GCP upload happens if you configure it.
- **One tool for humans and agents**: Interactive, inutitive wizard for everyday use; non-TTY CLI and instruction for AI.
- **Captions and archive-ready audio**: Successful transcription writes SRT and VTT. Default audio output is 16 kHz mono FLAC, which local STT expects.

## Commands

Digest of the main commands. Full reference: [docs/commands.md](docs/commands.md).

After install, `alchemux` and `amx` are interchangeable. This table uses `amx`.

| Command | What it does |
|---------|--------------|
| `amx` | Download or convert a URL or local media file. Use `--transcribe` to run local speech-to-text |
| `amx setup` | First-run wizard for paths, formats, local AI, and cloud |
| `amx config` | Interactive wizard for formats, cloud credentials, download folder, batch defaults, and more |
| `amx doctor` | Diagnose cloud misconfigurations, missing FFmpeg, permissions, and common failures |
| `amx debug` | Collect a local allowlisted report bundle and print GitHub issue steps. See [docs/debug.md](docs/debug.md) |
| `amx batch` | Process many URLs from a playlist, TXT/CSV file, or pasted list |
| `amx scry` / `inspect` | Inspect a sealed media file (ffprobe, embedded tags, and Metadata Health) |
| `amx update` | Refresh the bundled yt-dlp dependency from the community release channel |

## Quick Start

### Prerequisites

- **Shell**: Terminal (macOS/Linux) or PowerShell (Windows)
- **uv**: [Astral’s uv](https://docs.astral.sh/uv/). One-time install below
- **FFmpeg**: Required (`ffmpeg` + `ffprobe` on PATH). [docs/install.md § Install FFmpeg](docs/install.md#2-install-ffmpeg-required)
- **llama.cpp**: Optional. Needed only for transcript summarization. Minimum 16 GB RAM recommended. Install `llama-cli` on PATH (see [llama.app](https://llama.app/), `brew install llama.cpp`, or `winget install ggml.llamacpp`); Alchemux does not download or bundle `llama.cpp`

### Install from PyPI (recommended)

Installing with **uv** avoids macOS Gatekeeper and Windows SmartScreen prompts that often affect downloaded executables.

#### 1) Install uv (one-time)

**macOS/Linux:**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Windows (PowerShell):**

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Verify: `uv --version`

#### Optional: llama.cpp (summarization only)

Local summarization uses your own **`llama-cli`** installation on `PATH` (like FFmpeg). Alchemux does **not** download `llama.cpp`. You must manualy install it from [llama.app](https://llama.app/) or your package manager (`brew install llama.cpp` on macOS, `winget install ggml.llamacpp` on Windows):

**macOS/Linux:**

```bash
curl -LsSf https://llama.app/install.sh | sh
```

**Windows (PowerShell):**

```powershell
irm https://llama.app/install.ps1 | iex
```

`audio.cpp` (for local speech-to-text, VAD, and diarization) remains Alchemux-managed.

#### 2) Install as a persistent CLI tool

```bash
uv tool install alchemux
alchemux setup
alchemux "https://youtu.be/…"
```

`amx` is a short alias for the same CLI (`amx "https://…"`).

> **Want to try without installing?**
>
> ```bash
> uvx alchemux --help
> uvx alchemux "https://youtu.be/…"
> ```

#### 3) Upgrade / uninstall

```bash
uv tool upgrade alchemux
uv tool uninstall alchemux
```

`uvx alchemux@latest --version` runs the published package. `amx -v` and `alchemux -v` report the persistent `uv tool` install.

> **Tip:** If `uv tool upgrade alchemux` fails or `amx -v` still shows an older version, the tool may be pinned to a local checkout (`uv tool install .` or `uv tool install --from /path/to/alchemux`). Upgrade then rebuilds that directory and does not fetch PyPI. Reinstall from PyPI:
>
> ```bash
> uv tool install --force alchemux
> amx -v
> ```
>
> Or uninstall and install cleanly:
>
> ```bash
> uv tool uninstall alchemux
> uv tool install alchemux
> amx -v
> ```
>
> See [KI-014](docs/known-issues.md).

### Run from source (development)

For unreleased or experimental features:

```bash
git clone https://github.com/bmurrtech/alchemux.git
cd alchemux
uv pip install -e .
uv run alchemux --help
uv run alchemux setup
```

See [docs/install.md](docs/install.md) for platform-specific FFmpeg and config paths.

## Arcane terms

Alchemux can use arcane-themed wording (transmute, distill, seal, etc.). Prefer plain terms? Set `arcane_terms = "false"` in `config.toml` or choose technical mode during `alchemux setup`. Legend: [docs/legend.md](docs/legend.md).

## Known issues

Alchemux is pre-release. Documented limitations, workarounds, and what to check before filing a report: **[docs/known-issues.md](docs/known-issues.md)**. To collect a local report, run `alchemux debug` and follow **[docs/debug.md](docs/debug.md)**.

## Troubleshooting

```bash
amx -h
amx -h         # available after `uv tool install alchemux`
alchemux doctor
alchemux debug
```

| Problem | Solution |
|---------|----------|
| Config not found | Run `alchemux setup` or `alchemux doctor` — paths in [docs/install.md](docs/install.md) |
| Downloads fail | Try audio-only or `--flac`; run `alchemux update`; see [known-issues.md](docs/known-issues.md) (KI-002, KI-003) |
| `ffmpeg not found` | Install system FFmpeg (`brew install ffmpeg`, `apt install ffmpeg`, etc.) — [docs/install.md](docs/install.md) |

## Contributing

Bug reports, feature requests, and feedback are welcome via **[GitHub Issues](https://github.com/bmurrtech/alchemux/issues/new/choose)**. Please read **[docs/known-issues.md](docs/known-issues.md)** first, then run `alchemux debug` and follow **[docs/debug.md](docs/debug.md)** before filing.

How to contribute (including local tooling, tests, CI, and AI-assisted PRs): **[CONTRIBUTING.md](CONTRIBUTING.md)**. AI pull request rules: **[AI-POLICY.md](AI-POLICY.md)**. Release process: **[docs/release.md](docs/release.md)**.

## Support open source

If Alchemux saves you time, consider:

- ⭐ **Starring the repo** — [![Star on GitHub](https://img.shields.io/badge/Star-on_GitHub-blue?logo=github)](https://github.com/bmurrtech/alchemux)
- 🐛 **[Open a GitHub Issue](https://github.com/bmurrtech/alchemux/issues/new/choose)** — bugs, ideas, and feedback
- 📣 **Sharing** with others who download or archive media from the terminal
- ☕ **[Buy Me a Coffee](https://www.buymeacoffee.com/bmurrtech)** or **[Ko-fi](https://ko-fi.com/bmurrtech)**

<p align="center">
  <a href="https://www.buymeacoffee.com/bmurrtech" target="_blank" rel="noopener">
    <img src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Support%20the%20project-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black" alt="Buy Me a Coffee">
  </a>
  <a href="https://ko-fi.com/bmurrtech" target="_blank" rel="noopener">
    <img src="https://img.shields.io/badge/Ko--fi-Support%20the%20project-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white" alt="Ko-fi">
  </a>
</p>

## Acknowledgements

- **[yt-dlp](https://github.com/yt-dlp/yt-dlp)**: core downloader
- **[FFmpeg](https://ffmpeg.org/)**: audio/video conversion (system install)
- **[uv](https://docs.astral.sh/uv/)**: install and run via `uv tool install` / `uvx`
- **[llama.cpp](https://github.com/ggml-org/llama.cpp/)**: LLM inference in C/C++
- **[audio.cpp](https://github.com/0xShug0/audio.cpp)**: An all-in-one, pure C++ inference engine for audio models, powered by ggml. Supports TTS, STT, VAD, voice conversion, music generation, and more, with highly optimized performance. No Python dependency.
- **[NVIDIA Nemotron models](https://developer.nvidia.com/topics/ai/nemotron#section-nvidia-nemotron-models)**: transcription, diarization, and summarization
- **[prek](https://github.com/j178/prek)**: pre-commit hooks in CI and locally
- **[PyPI](https://pypi.org/)**: package distribution
- **[Typer](https://typer.tiangolo.com/)**, **[Rich](https://github.com/Textualize/rich)**, **[InquirerPy](https://github.com/kazhala/InquirerPy)**: CLI UX
- **[pyperclip](https://github.com/pyperclip/pyperclip)**, **[mutagen](https://github.com/quodlibet/mutagen)**, **[python-dotenv](https://github.com/theskumar/python-dotenv)**: clipboard, metadata, env helpers

## License

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](https://www.gnu.org/licenses/agpl-3.0.html)

This repository is licensed under the [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE). The badge links to the official license text; the [`LICENSE`](LICENSE) file in this repo is the binding copy.

### License permissions and restrictions

*Keeping open-source open.*

| Use case | Permitted | Notes / conditions |
|----------|-----------|-------------------|
| Private / internal use | ✅ | No obligation to publish changes if you do not distribute or offer the software as a network service to others. |
| Modify for own private use | ✅ | Obligations attach when you distribute or run modified code as a networked service for users. |
| Share / distribute (unmodified) | ✅ | Include AGPL license and corresponding source (or compliant written offer). |
| Distribute with modifications | ✅ | Modified source must be available under AGPL-3.0 to recipients. |
| Closed / proprietary redistribution | ❌ | Public distribution or SaaS without corresponding source under AGPL is not allowed. |
| Restricting source access for users you serve | ❌ | Network users must be able to get complete corresponding source as AGPL defines. |
| Sublicensing under more restrictive terms | ❌ | AGPL terms must flow through. |

### Commercial / proprietary licensing

Need use **without** AGPL copyleft (closed-source distribution, SaaS without source-offer obligations, etc.)? **Commercial licenses may be available.** Open a [GitHub Issue](https://github.com/bmurrtech/alchemux/issues/new/choose) to discuss licensing and pricing.

---

## Disclaimer

This software is provided **as-is**, without warranty of any kind. The author(s) are **not liable** for damages or losses from use of this project, including data loss, failed downloads, or cloud storage misconfiguration.

By using Alchemux you accept responsibility for:

- Complying with this license and the **terms of service** of sites you download from (e.g. YouTube)
- Ensuring **yt-dlp**, **FFmpeg**, and cloud provider usage comply with their respective licenses and policies
- Securing your own credentials for S3/GCP and local config files
