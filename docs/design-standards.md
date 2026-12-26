# Alchemux Design Standards (Alchemical Pulse)

**Purpose:** Keep Alchemux terminal UI visually cohesive (**Variant 2: Alchemical Pulse**), legible without color or animation, and safe across macOS, Linux, Windows `cp1252`, piped stdout, and CI.

**Document type:** Pointer-reached technical reference for agents.

**When to read:**
- Adding a CLI command, subcommand, or pipeline stage
- Modifying progress, spinner, warning, completion (`seal`), or error (`fracture`) output
- Updating Typer `--help` options, panels, or README terminal screenshots

## Single Source of Truth

Do not duplicate glossary or mapping tables here. Reach the canonical doc for each concern:

| Concern | Canonical source |
|---|---|
| Arcane ↔ technical stage names, messages, and sigils | [legend.md](legend.md) |
| Domain vocabulary (`distill`, `seal`, `fracture`, etc.) | [../CONTEXT.md](../CONTEXT.md) |
| Runtime console implementation | `backend/app/cli/output.py` (`ArcaneConsole`) |
| Coded fractures and exit codes | `backend/app/core/fracture_registry.py`, `backend/app/core/fracture_runtime.py` |
| CLI root `--help` panel layout | `backend/app/cli/app.py` |
| Existing UI config keys (`plain`, `animations`, `colors`) | `backend/app/templates/config.toml.example` (`[ui]`) |

## Palette & Redundancy

Pair every color with a distinct glyph and text label so state never depends on color alone.

| Role | Rich style | Where used | Plain / `NO_COLOR` |
|---|---|---|---|
| Brand / phase | `gold3` (banner uses `yellow`) | Gothic ASCII logo, `Rule` phase headers, progress pulse | Unstyled text |
| Active I/O | `cyan` | `distill`, `evaporate`, I/O spinners, determinate bars | Unstyled text |
| Active local AI | `magenta` | On-device STT, diarization, transcription, summary (`ai=True`) | Unstyled text |
| Sealed / success | `green` | `✓` marks, finished progress bar, `DOUBLE` Seal box | `✓` / `[■]` |
| Warning | `yellow` | `!` warning rows (non-fatal fallback or notice) | `!` |
| Fracture / error | `bold red` / `red` | `×` / `⟬⌿⟭`, `HEAVY` `FRACTURED` box | `[×]` / `⟬⌿⟭` |
| Secondary | `dim` | Dividers, paths, URLs, elapsed durations, subtitles | Unstyled text |

`gold3` auto-downgrades to `yellow` in 16-color terminals via Rich.

## Status Glyphs & Stage Rows

Use one glyph per state in new and updated commands (note: legacy `storage.py` still emits `⚠` as a follow-up):

- Success: `✓`
- Warning: `!` (replaces mixed `⚠`, `⚠️`, and `!`)
- Fracture / failure: `×` (or `⟬⌿⟭` inside arcane `FRACTURED` boxes)
- Stage sigils: reuse `ArcaneConsole.SIGILS` (see [legend.md](legend.md)) in both arcane and technical modes.

Align stage completion and warning rows (`stage_ok()` / `print_warning()`) with a 3-column `Table.grid(padding=(0, 1))`:
- Sigil column: `width=2`, `bold`
- Stage column: `no_wrap=True`, `width=10` when `arcane_terms=True`, `width=16` when `arcane_terms=False` (prevents `"detect source"` and `"extract metadata"` from wrapping)
- Body column: combined status glyph (`✓` green / `!` yellow), message, and optional `[dim]{duration}[/dim]`

In `--plain` / `NO_COLOR` mode, emit one unwrapped line via `markup=False, highlight=False`.

## Dividers, Panels & CLI Help

- **Phase headers:** Use responsive `Rule(f"[bold gold3]⟦ {display_phase} ⟧[/bold gold3]", characters="~∿", style="dim")`. Plain mode prints `~~ ⟦ {display_phase} ⟧ ~~`. Never emit hardcoded fixed-width wave strings that wrap on narrow terminals.
- **Seal box (success):** `Panel.fit(..., box=box.DOUBLE, border_style="green", padding=(0, 1))` with `[bold green]■[/bold green]` artifact lines. Plain mode prints `=== SEAL COMPLETE [— <title>] ===` (or `SAVE COMPLETE`) header/footer with `->` ASCII arrows.
- **Fractured box (failure summary):** `Panel.fit(..., box=box.HEAVY, border_style="red", padding=(0, 1))` on stderr. Plain mode prints `=== FRACTURED ===` header/footer.
- **Root `--help` panels:** Group options in `backend/app/cli/app.py` via `rich_help_panel` using four semantic panels (`Media & Output`, `Local AI`, `Storage & Config`, `Display & Diagnostics`), keeping `--version`/`-v` and `--help`/`-h` in default `Options` and subcommands in default `Commands`. Check `backend/app/cli/app.py` (or `alchemux --help`) for the authoritative flag list rather than caching flags here.

## Motion & Truthful Progress

- **Active I/O pulse marks:** `ArcaneConsole.PULSE_MARKS = ["◐", "◓", "◑", "◒"]`.
- **Active local AI cadence:** `ArcaneConsole.AI_CADENCE = ["◇", "◈", "◆", "◈"]` rendered inside `Live(..., transient=True)` via `stage_status(..., ai=True)`.
- **Spinners:** Non-emoji spinners only from `ArcaneConsole.SPINNER_MAP`.
- **Real waits only:** Animate `distill`, local AI (`detecting speech`, `identifying speakers`, `transcribing`, `summarizing`), `evaporate`, and model downloads. Print settled `stage_ok()` lines directly for instant steps (`vessel`, `attune`, `purge`).
- **Truthful progress:** Use determinate bars only when real totals exist; otherwise show an indeterminate spinner plus real elapsed time.
- **Static equivalence:** When `not console._use_motion()` (`--plain`, `NO_COLOR`, `[ui].animations = false`, or non-TTY), `stage_status()` emits a single static line and `Progress` is disabled.

## Cross-Platform & CI Invariants

Lessons codified from CI run `51997292312` across Ubuntu, macOS, and Windows:

1. **Respect `NO_COLOR` and non-TTY:** Never pass `force_terminal=True` unconditionally. Use `force_terminal=False if plain else None` so piped stdout, `CliRunner`, `--plain`, and `NO_COLOR=1` emit zero `\x1b[` ANSI sequences. Treat any non-empty `NO_COLOR` value except `"0"`, `"false"`, or `"no"` as active.
2. **UTF-8 stdio reconfiguration:** Call `_configure_stdio()` at the start of `app.entrypoint:main()` (`stream.reconfigure(encoding="utf-8", errors="replace")`) so Windows `cp1252` consoles never crash with `UnicodeEncodeError` on ritual glyphs (`~∿`, `⟦⟧`, `╔═╗`, `┏━┓`, `⟁`, `⚗`).
3. **ANSI-safe help assertions in tests:** Rich highlights flags such as `--transcribe` with inline ANSI codes when colors are enabled. Strip ANSI (`re.sub(r"\x1b\[[0-9;]*m", "", text)`) before asserting substrings on `--help` output.
4. **No variation-selector emoji:** Avoid `⚠️` and emoji spinners; stick to single-width glyphs (`!`, `✓`, `×`) and Rich's non-emoji spinner set.

## Boundaries

- Do not replace or edit the gothic ASCII `banner_lines` in `backend/app/cli/output.py`.
- Do not add runtime dependencies for animation, images, sprites, or terminal graphics protocols.
- Do not force ANSI escape codes when output is piped, `--plain`, or `NO_COLOR` is set.
- Do not wrap instant or no-op steps in `stage_status(...)` spinners.
- Do not alter command names, flags, exit codes, or fracture codes for aesthetic changes.
- Do not include simulated error or `FRACTURED` blocks in README hero screenshots.
- Do not add a parallel UI config section; reuse existing `[ui]` keys (`plain`, `animations`, `colors`).

## Completion Criteria

A change affecting terminal UI is done when:

- [ ] New or changed stages/messages follow [legend.md](legend.md) and reuse `ArcaneConsole` (no raw `Console()` bypassing plain/`NO_COLOR` handling).
- [ ] `NO_COLOR=1` and `--plain` emit zero `\x1b[` sequences for affected commands.
- [ ] `PYTHONIOENCODING=cp1252` subprocess check prints affected output without `UnicodeEncodeError`.
- [ ] Technical mode (`arcane_terms=False`) does not wrap `"detect source"` or `"extract metadata"`.
- [ ] `uv run --group dev python -m pytest backend/app/tests -q`, `prek run --all-files`, and `uv lock --check` exit 0.
