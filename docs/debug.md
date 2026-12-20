# Debug reporting

Alchemux keeps bug reports local-first. There is no telemetry and no automatic upload.

## Humans

1. Run `alchemux doctor`.
2. If you still need to report a problem, run `alchemux debug`.
3. Review the printed bundle path and `issue.md`.
4. Open the printed GitHub URL, or create the issue with `gh` only after you confirm the preview.
5. Attach the bundle only after review. Do not paste secrets, cookies, or `.env` values.

`--debug` is a one-run traceback override. `alchemux debug` is the report command.

Repeat-state file (safe to delete):

```bash
# path is under the config work dir, typically:
# <config-dir>/.temp/debug/repeat-state.json
```

## What `alchemux debug` collects

Allowlisted fields only:

- Alchemux, Python, OS, and arch
- ffmpeg / ffprobe found yes/no and version strings
- yt-dlp version
- doctor check ids with pass/fail
- names of selected environment variables, never values
- last unexpected fracture code, correlation id, and path-free fingerprint

It does not collect home paths, media titles, raw FFmpeg stderr, config dumps, cookies, tokens, or command lines.

If the allowlist writer or secret scan fails, Alchemux writes nothing.

The built-in scan is a tripwire for known secret shapes and home paths. A green scan is not proof that a bundle is safe to share. Review the files before attaching them.

## Fracture classes and exit codes

| Class | Prefix | Exit |
|-------|--------|------|
| usage | `E-USE` | 2 |
| environment | `E-ENV` | 3 |
| input | `E-IN` | 4 |
| external | `E-EXT` | 5 |
| known issue | `E-KI` | 6 |
| internal | `E-INT` | 70 |
| batch partial | — | 7 |
| cancelled | — | 130 |

Internal failures print `Run alchemux debug to collect a local report.` Known first-hit failures print a cause and next action instead.

## Agents

You are operating the CLI for a human.

1. Run `alchemux debug --plain`.
2. Read the printed paths and `issue.md`.
3. Read the bundle. If it contains secrets or private data, stop and tell the user.
4. Do not create a GitHub issue unless the user approved.
5. If `gh` is available, search for duplicate issues before filing:
   `gh search issues --repo bmurrtech/alchemux "<fracture code>"`
6. Prefer the printed prefilled URL, or `gh issue create --body-file <issue.md>` after approval.
7. Never paste secrets, cookies, tokens, or raw logs into chat or a public issue.
8. Attach the bundle only after the user has reviewed it.

No TTY: `alchemux debug` prints paths and the URL and never creates an issue.
