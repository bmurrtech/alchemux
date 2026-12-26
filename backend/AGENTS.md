# Alchemux CLI agent instructions

Canonical public copy: https://github.com/bmurrtech/alchemux/blob/main/backend/AGENTS.md

This file is for AI agents that run the Alchemux CLI for a human. It is not the codebase ops manual. Repo contributors use the root [AGENTS.md](../AGENTS.md).

`alchemux` and `amx` are interchangeable after install. These instructions use `amx`.

## Intent

Map the user's request to deterministic, non-TTY commands. Prefer product defaults. Add flags only when the user asks for something else.

Worked examples:

| User says | Agent does |
|-----------|------------|
| "Download this YouTube link" | `amx --plain -- "URL"` (audio FLAC, no video) |
| "Save the video too" / "I want the MP4" | add `--video` |
| "Grab this podcast episode" | same default audio run; quote the URL |
| "Convert this local MP4" | `amx --plain ./talk.mp4` (original file stays unchanged) |
| "Make it 16 kHz FLAC for transcription" | add `--flac` |
| "Put the files in ./media" | add `--download-dir ./media` |
| "Transcribe this" | add `--transcribe`; return transcript path in `.info.md` |
| "Give me subtitles" / "I need SRT and VTT" | add `--transcribe`; return `.srt` and `.vtt` paths |
| "Label the speakers" | add `--transcribe` (diarization is on by default) |
| "Transcript only, no summary" | add `--transcribe --no-summarize` |
| "Summarize this talk" | add `--transcribe` after the hardware bar; summary also needs `llama-cli` |
| "Don't transcribe this run" | add `--no-transcribe` |
| "The audio is Spanish" | add `--transcribe --language es` |
| "Translate the speech to English" | add `--transcribe --translate-to en` only if 30B is configured |
| "Use the second audio track" | add `--audio-track 2` |
| "Overwrite the old files" | add `--overwrite` |
| "Here are 12 URLs" / "process this playlist" | expand or read the list, then run the root command once per URL |
| "What's in this file?" | `amx scry --plain --json ./file.flac` |
| "Is Alchemux set up correctly?" | `amx doctor --plain` |
| "Downloads started failing" | `amx update`, then retry audio-only |
| "What can Alchemux do?" | return the capability blurb, tied to the user's current task |
| "Try it without touching my config" | `amx --plain --no-config --download-dir ./media -- "URL"` only when they do not need local AI or cloud |

**Done when:** the command matches the user's intent, required prereqs were checked, and the user has output paths or a clear next action.

## Boundaries

- Do not run `amx setup` or `amx config`. Those wizards need a TTY and are for humans.
- Do not run `amx batch`. Batch requires an interactive terminal (`E-USE-NO-TTY`). Process many URLs one at a time with the root command.
- Do not use `-p` / `--clipboard`. Headless sessions often have no clipboard (`E-ENV-CLIPBOARD`).
- Do not pass `--no-config` when the user wants transcription, captions, diarization, or summary. Ephemeral mode skips local AI and never downloads models.
- Do not invent YAML config. Alchemux uses `config.toml` and `.env`.
- Do not ask for, log, or paste secrets, cookies, tokens, or `.env` values.
- Do not install `llama.cpp` when the machine is below the summarization hardware bar. Tell the user and offer the GitHub feature-request path below.
- Do not create or post a GitHub issue unless the user approved the draft.
- Never treat Ctrl+C / exit 130 as a product bug.
- Do not modify the user's original local media file.

## Prerequisites

Check these before the first media run. Recover missing required tools, then re-check.

| Check | Command | Required for |
|-------|---------|--------------|
| CLI | `amx --version` | every run |
| uv | `uv --version` | install / upgrade |
| FFmpeg | `ffmpeg -version` and `ffprobe -version` | convert, captions, local media |
| JS runtime | `deno --version` (Node 22+ also works) | YouTube on current yt-dlp |
| llama.cpp | `llama-cli --help` | summarization only |

Install recovery:

- uv, macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
- uv, Windows PowerShell: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
- Persistent CLI: `uv tool install alchemux`
- One-off: `uvx alchemux ...` (`uvx --from alchemux amx ...` for the short alias)
- FFmpeg: macOS `brew install ffmpeg`; Ubuntu/Debian `sudo apt update && sudo apt install ffmpeg`; Fedora `sudo dnf install ffmpeg`; Windows `choco install ffmpeg`
- llama.cpp, only if summarization is requested **and** hardware meets the bar below: [llama.app](https://llama.app/), `brew install llama.cpp`, or `winget install ggml.llamacpp`

`audio.cpp` is Alchemux-managed. Do not install it by hand. Linux arm64 and Windows arm64 cannot run local STT; media seal still works.

Help that never needs config: `amx --help`, `amx --version`.

**Done when:** `amx --version`, `ffmpeg`, and `ffprobe` succeed. Deno is present for YouTube. `llama-cli` is present only when summary will run.

## Hardware bar for summarization

Local summary needs system `llama-cli` and enough memory. Use this bar:

- Recommend at least **16 GB RAM**.
- Apple Silicon: 16 GB unified RAM is the Metal summary floor in product checks.
- CPU-only summary is not recommended.
- CUDA: summary needs enough free VRAM for the Bolt model (about 5 GB weights, plus headroom).

If the machine is below that bar:

1. Do not install `llama.cpp`.
2. If the user asked to summarize, say local summary is not a fit on this machine.
3. Offer to draft a GitHub issue requesting third-party API summarization.
4. After the user approves, point them to [GitHub Issues](https://github.com/bmurrtech/alchemux/issues/new/choose) with a short summary of the request and the machine specs: OS, arch, CPU, RAM, GPU/CUDA yes or no, and VRAM if known.

Collect specs with OS tools (`uname -a`, `sysctl -n hw.memsize` or `/proc/meminfo`, `nvidia-smi` when present). Do not attach secrets.

**Done when:** summary either runs on a fit machine, or the user has the hardware explanation and an approved issue draft.

## Defaults

Unless the user asks otherwise:

- Audio only. No `--video`.
- Format: FLAC 16 kHz mono.
- Local output. No S3/GCP.
- Quote every URL: `amx --plain -- "URL"`.
- Always pass `--plain` in agent sessions.
- Output dir: user path if given, else `./media` in the agent workspace (`--download-dir ./media` when using `--no-config`; otherwise the configured `paths.output_dir`).
- Transcription stays off unless config has `local_ai.auto_transcribe = true` or you pass `--transcribe`.
- Summary stays off unless config has `local_ai.auto_summarize = true` and transcription is on. `--no-summarize` keeps the transcript and skips summary.

Successful non-translation transcription writes sibling `.srt` and `.vtt` files. There is no separate captions flag. Speaker timeline JSON is written when `local_ai.save_speaker_timeline` is true (default).

Rerunning an incomplete seal resumes local AI without re-downloading. Complete outputs skip unless `--overwrite` is passed.

**Done when:** the run used defaults, or each deviation matches a user request.

## Intent routing

Read the user's words, then pick flags. Combine flags when they asked for more than one outcome.

| User intent | Command |
|-------------|---------|
| Download / convert audio | `amx --plain -- "URL"` or `amx --plain ./file.mp4` |
| Keep video | add `--video` |
| Force AI-ready FLAC | add `--flac` |
| Choose output folder | add `--download-dir PATH` |
| Force local storage | add `--local` |
| Transcribe, speakers, SRT/VTT | add `--transcribe` |
| Skip transcription this run | add `--no-transcribe` |
| Transcript without summary | add `--transcribe --no-summarize` |
| Source language hint | add `--language en` (or `auto`, `es`, …) |
| Translate speech to English | add `--translate-to en` (30B model only; skips SRT/VTT/timeline) |
| Pick a local audio track | add `--audio-track N` (1-based) |
| Replace existing outputs | add `--overwrite` |
| Local file already on disk | pass the path; original file is never modified |
| Many URLs or a playlist | loop the root command; do not call `amx batch` |
| Inspect a sealed file | `amx scry --plain ./file.flac` or `amx inspect` |
| Machine-readable inspect | `amx scry --plain --json ./file.flac` |
| Raw ffprobe JSON | `amx scry --plain --raw ./file.flac` |
| Full tags and description | `amx scry --plain --verbose ./file.flac` |
| Show current config | `amx config show --plain` |
| Diagnose | `amx doctor --plain` |
| Collect a debug bundle | `amx debug --plain` |
| Refresh yt-dlp | `amx update` |
| Force yt-dlp refresh | `amx update --force` |
| Verbose logs | add `--verbose` |
| Tracebacks | add `--debug` (this is not `amx debug`) |
| Ephemeral download, no local AI | `amx --plain --no-config --download-dir ./media -- "URL"` |
| Upload to S3 / GCP | add `--s3` or `--gcp` only after the human configured credentials |

Accepted local extensions: `mp4`, `mkv`, `mov`, `webm`, `mp3`, `m4a`, `aac`, `flac`, `wav`, `ogg`, `opus`.

Other audio formats (`mp3`, `opus`, …) are persistent `config.toml` settings, not one-run flags. `--flac` is the one-run format override.

### Combined examples

```bash
# Audio + transcript + captions
amx --plain --transcribe -- "https://youtu.be/VIDEO_ID"

# Video + transcript
amx --plain --video --transcribe -- "https://youtu.be/VIDEO_ID"

# Local file, second audio track, overwrite old outputs
amx --plain --transcribe --audio-track 2 --overwrite ./movie.mkv

# Transcript without summary
amx --plain --transcribe --no-summarize -- "https://youtu.be/VIDEO_ID"
```

### Batch without TTY

`amx batch` cannot run in an agent session. For a list, playlist expansion you already resolved, or a TXT/CSV of URLs:

1. Extract quoted URLs. If the user gave a playlist URL, expand it with `uvx yt-dlp --flat-playlist --print url "PLAYLIST_URL"` when that works, or process the playlist URL as one job if expansion fails.
2. Run the root command once per URL, in order, with the same flags.
3. Keep going after a single failure.
4. Report successes and failures at the end.

Example:

```bash
amx --plain --transcribe -- "https://youtu.be/aaa"
amx --plain --transcribe -- "https://youtu.be/bbb"
```

**Done when:** every URL was attempted with the routed flags, and the user has per-item results.

## First-time local AI

Non-TTY runs cannot consent to model or `audio.cpp` downloads. If `--transcribe` fails because a runtime or model is missing:

1. Run `amx doctor --plain`.
2. Ask the human to run `amx setup` or `amx doctor` in a real terminal and accept the download prompt.
3. Retry `--transcribe` after assets exist.

`--no-config` never downloads those assets.

**Done when:** `amx doctor --plain` shows local AI ready, or the user has the TTY setup step.

## Config (`config.toml`)

Read current values with `amx config show --plain`. Prefer one-run flags. If the user wants persistent defaults, give them the keys below or ask them to run `amx config` themselves. Do not write cloud secrets into `.env`.

Alchemux config is TOML, not YAML. Set keys from detected hardware:

```toml
[local_ai]
auto_transcribe = true          # on when the user wants transcripts by default
auto_summarize = false          # on only if summary was requested and hardware fits
diarize = true
stt_model = "nemotron-3.5-asr-0.6b"   # keep default unless 30B fits and the user wants it
summary_model = "nemotron-3.5-bolt-e4b"
summary_max_tokens = 4096       # 2048 if RAM <= 8 GB; 4096 otherwise; 6144 only if asked
language = "auto"
translate_to = ""               # "en" only with the 30B model
hardware = "auto"               # "cpu" to force CPU
save_speaker_timeline = true
caption_speaker_prefix = false  # true only if the user wants "Speaker N:" in cue text
```

30B (`nemotron-3.5-transcribe-30b`) is optional, slower, and needs Metal or CUDA memory for the decoder+encoder pair (~22 GB). Default remains 0.6B + diarizer. `--translate-to` requires 30B.

**Done when:** flags cover this run, or the user has the exact TOML keys for a persistent change.

## What to tell the user Alchemux can do

If the user asks what Alchemux can do, answer in a short blurb. Lead with the jobs that match their recent or current request. Cover the rest in one pass:

Alchemux downloads or converts media from a URL or a local file, writes 16 kHz FLAC by default, and can keep video when asked. On device it can transcribe speech, label speakers, write SRT/VTT captions, and optionally summarize the transcript. It can process many links, embed source metadata, inspect a sealed file, diagnose setup, refresh yt-dlp, and upload to S3 or GCP after the human configures cloud credentials. Local AI needs no hosted speech API.

Then offer the next command for their current task.

**Done when:** the blurb names the matching capability first and ends with a concrete next step.

## Run

1. Check prerequisites.
2. Route intent to flags.
3. Run the command. Wait for it to finish. The CLI already retries some network failures.
4. On success, return absolute paths for the sealed media and any `.info.md`, `.srt`, `.vtt`, `.speaker-timeline.json`, or summary sections.
5. On failure, follow Recover.

**Done when:** output paths exist, or Recover has a user-facing cause and next action.

## Recover

1. Read the fracture code and message.
2. Self-heal once when the fix is local and safe:
   - missing FFmpeg → install FFmpeg, retry
   - YouTube 403 / format errors → `amx update`, retry audio-only
   - missing config → `amx --plain --no-config --download-dir ./media -- "URL"` only if the user does not need local AI or cloud
   - local AI not ready → `amx doctor --plain`, then the TTY download step above
   - incomplete transcript or captions → rerun the same command; Alchemux resumes without re-download
3. If it still fails, open [docs/known-issues.md](../docs/known-issues.md). Match the symptom to a KI row and give the user that workaround.
4. If the known-issue workaround fails, or the failure is new, run `amx debug --plain`. Read the printed paths and `issue.md`. If the bundle contains secrets, stop and tell the user.
5. Offer a GitHub issue only after the user approves. Prefer the printed prefilled URL. Search duplicates with `gh search issues --repo bmurrtech/alchemux "<fracture code>"` when `gh` exists.

Non-TTY `amx doctor` is read-only. Non-TTY `amx debug` prints paths and the issue URL and never creates an issue.

**Done when:** the retry succeeded, or the user has the known-issue workaround or an approved debug/issue path.

## Cloud upload

Cloud needs a configured install. `--no-config` cannot upload.

Do not recommend that an agent handle S3/GCP credentials. Ask the human to run `amx setup` or `amx config` themselves. After credentials exist, `--s3` or `--gcp` is a one-run override. `--local` forces local storage for that run.

## References

Open these only when the step points here:

- Public agent instructions: https://github.com/bmurrtech/alchemux/blob/main/backend/AGENTS.md
- Raw copy for fetch: https://raw.githubusercontent.com/bmurrtech/alchemux/main/backend/AGENTS.md
- [docs/commands.md](../docs/commands.md): full flags, quoting, batch TTY behavior
- [docs/install.md](../docs/install.md): FFmpeg, uv, llama.cpp, local AI store paths
- [docs/configs.md](../docs/configs.md): `config.toml` keys
- [docs/known-issues.md](../docs/known-issues.md): KI rows and workarounds
- [docs/debug.md](../docs/debug.md): debug bundle and issue filing
