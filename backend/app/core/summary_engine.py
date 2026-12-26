"""llama.cpp transcript summary adapter behind an engine-independent seam."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional, Sequence, Union

from app.core.local_ai_config import (
    DEFAULT_SUMMARY_MAX_TOKENS,
    normalize_summary_max_tokens,
)
from app.utils.subprocess_utils import run_cancellable

PathLike = Union[str, Path]
Runner = Callable[[list[str]], str]

DEFAULT_CONTEXT_SIZE = 8192
DEFAULT_CHUNK_WORDS = 2500
DEFAULT_MERGE_BUDGET_WORDS = 3500
DEFAULT_KV_CACHE_TYPE = "q8_0"
DEFAULT_TEMPERATURE = "0.3"
DEFAULT_TOP_P = "0.95"
DISABLE_THINKING_KWARGS = '{"enable_thinking":false}'
FINAL_MAX_TOKENS = DEFAULT_SUMMARY_MAX_TOKENS
CHUNK_MAX_TOKENS = 2048

_PLACEHOLDER_BODY_RE = re.compile(
    r"^(?:"
    r"no\s+(?:specific\s+)?details(?:\s+(?:provided|available|mentioned|given|found|in\s+the\s+transcript|beyond\s+the\s+header|for\s+this\s+section).*)?"
    r"|no\s+(?:information|content|transcript\s+content)(?:\s+(?:provided|available|mentioned|found).*)?"
    r"|not\s+(?:discussed|covered|mentioned|addressed|present|included)(?:\s+in\s+(?:the\s+)?(?:transcript|audio|excerpt|recording|source).*)?"
    r"|nothing\s+(?:specific\s+)?(?:mentioned|discussed|provided|covered|found).*"
    r"|none(?:\s+provided|\s+mentioned)?"
    r"|n/?a"
    r"|tbd"
    r")\s*\.?$",
    re.IGNORECASE,
)

_METAL_ERROR_MARKERS = (
    "ggml_metal",
    "metal",
    "mtlcommandbuffer",
    "gpu",
)

_THOUGHT_BLOCK_PATTERNS = (
    re.compile(
        r"<\|channel\|?>\s*thought\b.*?<\|?channel\|?>", re.DOTALL | re.IGNORECASE
    ),
    re.compile(r"<\|thought\|>.*?<\|/?thought\|>", re.DOTALL | re.IGNORECASE),
    re.compile(r"<\|think\|>.*?<\|/?think\|>", re.DOTALL | re.IGNORECASE),
    re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE),
    re.compile(r"<thought>.*?</thought>", re.DOTALL | re.IGNORECASE),
)

_STRAY_SPECIAL_MARKERS = (
    "<|channel>thought",
    "<|channel|>thought",
    "<channel|>",
    "<|channel|>",
    "<|thought|>",
    "<|/thought|>",
    "<|think|>",
    "<|/think|>",
    "<think>",
    "</think>",
    "<thought>",
    "</thought>",
    "<|turn>model",
    "<|turn>user",
    "<turn|>",
    "<|turn|>",
)

_GENERATION_RATE = re.compile(r"Generation:\s*([\d.]+)\s*t/s")


def strip_thought_blocks(text: str) -> str:
    """Remove model reasoning/thought blocks and stray special markers."""
    cleaned = text
    for pattern in _THOUGHT_BLOCK_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    for marker in _STRAY_SPECIAL_MARKERS:
        cleaned = cleaned.replace(marker, "")
    return cleaned.strip()


def _extract_assistant_reply(text: str) -> str:
    """Extract the Assistant section from llama-cli -o conversation transcripts."""
    marker = "\nAssistant:\n"
    if marker in text:
        return text.rsplit(marker, 1)[-1]
    if text.startswith("Assistant:\n"):
        return text[len("Assistant:\n") :]
    return text


def _clean_llama_output(raw: str) -> str:
    """Strip common llama-cli banners, thought blocks, timings, and end-of-turn noise."""
    text = strip_thought_blocks(_extract_assistant_reply(raw))
    text = re.sub(r"\n?Exiting\.\.\.\s*$", "", text).strip()
    text = re.sub(
        r"\n?\[\s*Prompt:\s*[\d.]+\s*t/s\s*\|\s*Generation:\s*[\d.]+\s*t/s\s*\]\s*$",
        "",
        text,
    ).strip()
    suffixes = (
        "[end of text]",
        "<end_of_turn>",
        "<|eot_id|>",
        "<|im_end|>",
        "> EOF by user",
        "Exiting...",
    )
    while True:
        prev = text
        for suffix in suffixes:
            if text.endswith(suffix):
                text = text[: -len(suffix)].rstrip()
        text = re.sub(r"\n?\[end of text\]\s*$", "", text).strip()
        text = re.sub(r"\n?>\s*EOF by user\s*$", "", text).strip()
        if text == prev:
            break
    return strip_thought_blocks(text)


def _run_subprocess(args: list[str]) -> subprocess.CompletedProcess[str]:
    exe_path = Path(args[0])
    cwd = str(exe_path.parent) if exe_path.is_file() else None
    return run_cancellable(
        args,
        check=False,
        text=True,
        timeout=3600,
        cwd=cwd,
    )


def _default_runner(args: list[str]) -> str:
    result = _run_subprocess(args)
    if result.returncode == 0:
        return result.stdout

    stderr_text = (result.stderr or "").strip()
    lower = stderr_text.lower()
    if "-ngl" not in args and any(m in lower for m in _METAL_ERROR_MARKERS):
        cpu_args = [*args, "-ngl", "0"]
        retry = _run_subprocess(cpu_args)
        if retry.returncode == 0:
            return retry.stdout
        retry_err = (retry.stderr or "").strip()
        raise RuntimeError(retry_err[:300] or "llama.cpp CPU fallback failed")

    raise RuntimeError(stderr_text[:300] or "llama.cpp failed")


def _chunk_text(text: str, limit: int = DEFAULT_CHUNK_WORDS) -> list[str]:
    words = text.split()
    if len(words) <= limit:
        return [text]
    return [" ".join(words[i : i + limit]) for i in range(0, len(words), limit)]


def _chunk_by_turns(text: str, limit: int = DEFAULT_CHUNK_WORDS) -> list[str]:
    """Split on newline/turn boundaries first, falling back to word slicing."""
    if len(text.split()) <= limit:
        return [text]
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) <= 1:
        return _chunk_text(text, limit)
    chunks: list[str] = []
    current: list[str] = []
    cur_words = 0
    for line in lines:
        lw = len(line.split())
        if lw > limit:
            if current:
                chunks.append("\n".join(current))
                current = []
                cur_words = 0
            chunks.extend(_chunk_text(line, limit))
            continue
        if current and cur_words + lw > limit:
            chunks.append("\n".join(current))
            current = [line]
            cur_words = lw
        else:
            current.append(line)
            cur_words += lw
    if current:
        chunks.append("\n".join(current))
    return chunks


def split_transcript_by_chapters(
    transcript: str,
    entries: Optional[Sequence] = None,
    chapters: Optional[Sequence] = None,
    *,
    max_words: int = DEFAULT_CHUNK_WORDS,
) -> list[str]:
    """Best-effort split of transcript along yt-dlp chapter timestamps.

    Falls back to turn-aware chunking whenever chapters or timed entries are
    absent or alignment yields no usable split.
    """
    if not transcript.strip():
        return []
    if not entries or not chapters:
        return _chunk_by_turns(transcript, max_words)

    parsed_chapters: list[tuple[float, str]] = []
    for ch in chapters:
        if not isinstance(ch, dict):
            continue
        if "start_time" not in ch:
            continue
        try:
            start = float(ch["start_time"])
        except (TypeError, ValueError):
            continue
        parsed_chapters.append((max(0.0, start), str(ch.get("title") or "").strip()))
    parsed_chapters.sort(key=lambda item: item[0])
    if len(parsed_chapters) < 2:
        return _chunk_by_turns(transcript, max_words)

    chunks: list[str] = []
    # Preserve any speech occurring before the first chapter marker (e.g. intro before 0:30).
    first_start = parsed_chapters[0][0]
    if first_start > 0.0:
        intro_entries = [
            e
            for e in entries
            if hasattr(e, "start_time")
            and hasattr(e, "words")
            and float(e.start_time) < first_start
        ]
        intro_body = " ".join(
            str(e.words).strip() for e in intro_entries if str(e.words).strip()
        )
        if intro_body:
            if len(intro_body.split()) > max_words:
                chunks.extend(_chunk_by_turns(intro_body, max_words))
            else:
                chunks.append(intro_body)

    for idx, (c_start, c_title) in enumerate(parsed_chapters):
        c_end = (
            parsed_chapters[idx + 1][0]
            if idx + 1 < len(parsed_chapters)
            else float("inf")
        )
        matched = [
            e
            for e in entries
            if hasattr(e, "start_time")
            and hasattr(e, "words")
            and c_start <= float(e.start_time) < c_end
        ]
        if not matched:
            continue
        body = " ".join(str(e.words).strip() for e in matched if str(e.words).strip())
        if not body:
            continue
        header = f"[Chapter: {c_title}]\n" if c_title else ""
        section = f"{header}{body}".strip()
        if len(section.split()) > max_words:
            chunks.extend(_chunk_by_turns(section, max_words))
        else:
            chunks.append(section)

    return chunks if chunks else _chunk_by_turns(transcript, max_words)


def _escape_transcript_delimiters(text: str) -> str:
    """Neutralize closing delimiter tags inside untrusted transcript text."""
    return re.sub(
        r"</\s*transcript_data\s*>",
        "&lt;/transcript_data&gt;",
        text,
        flags=re.IGNORECASE,
    )


def _invoke_with_prompt_file(
    exe: str,
    model_path: PathLike,
    prompt: str,
    max_tokens: int,
    run: Runner,
    *,
    force_cpu: bool = False,
) -> tuple[str, str]:
    """Pass prompt via 0600 temp file and capture clean output via -o / stdout."""
    prompt_tmp = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix="alchemux-prompt-",
        suffix=".txt",
        delete=False,
    )
    prompt_path = Path(prompt_tmp.name)

    out_tmp = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix="alchemux-summary-",
        suffix=".txt",
        delete=False,
    )
    output_path = Path(out_tmp.name)
    out_tmp.close()

    try:
        for p in (prompt_path, output_path):
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
        prompt_tmp.write(prompt)
        prompt_tmp.close()
        args = [
            exe,
            "-m",
            str(model_path),
            "-f",
            str(prompt_path),
            "-o",
            str(output_path),
            "-c",
            str(DEFAULT_CONTEXT_SIZE),
            "-ctk",
            DEFAULT_KV_CACHE_TYPE,
            "-ctv",
            DEFAULT_KV_CACHE_TYPE,
            "-n",
            str(max_tokens),
            "-st",
            "--simple-io",
            "--jinja",
            "--reasoning",
            "off",
            "--chat-template-kwargs",
            DISABLE_THINKING_KWARGS,
            "--temp",
            DEFAULT_TEMPERATURE,
            "--top-p",
            DEFAULT_TOP_P,
            "--no-display-prompt",
            "--log-disable",
        ]
        if force_cpu:
            args.extend(["-ngl", "0"])
        stdout_text = run(args)
        raw_output = ""
        if output_path.is_file() and output_path.stat().st_size > 0:
            raw_output = output_path.read_text(encoding="utf-8", errors="replace")
        if not raw_output.strip():
            raw_output = stdout_text
        rate = _generation_rate(raw_output) or _generation_rate(stdout_text)
        cleaned = _clean_llama_output(raw_output)
        if not cleaned:
            raise RuntimeError("llama.cpp produced an empty summary")
        return cleaned, rate
    finally:
        for p in (prompt_path, output_path):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


def _generation_rate(raw: str) -> str:
    match = _GENERATION_RATE.search(raw or "")
    if not match:
        return ""
    return f"{match.group(1)} t/s"


def _summary_instructions(prompt_text: Optional[str]) -> str:
    if prompt_text and prompt_text.strip():
        return prompt_text.strip() + "\n\n"
    from app.core.summary_prompt import shipped_summary_prompt

    return shipped_summary_prompt().strip() + "\n\n"


def _summary_material(
    transcript: str,
    *,
    title: str = "",
    chapters: Optional[list] = None,
) -> str:
    from app.utils.info_file import format_chapter_lines

    parts: list[str] = []
    if title.strip():
        parts.append(f"Title: {title.strip()}")
    chapter_lines = format_chapter_lines(chapters or [])
    if chapter_lines:
        parts.append("Chapters:\n" + "\n".join(chapter_lines))
    if transcript.strip():
        safe = _escape_transcript_delimiters(transcript)
        parts.append(f"<transcript_data>\n{safe}\n</transcript_data>")
    return "\n\n".join(parts)


def _is_placeholder_body(body_lines: Sequence[str]) -> bool:
    meaningful: list[str] = []
    for raw in body_lines:
        ln = raw.strip()
        if not ln:
            continue
        cleaned = re.sub(r"^[-*•]\s+", "", ln)
        cleaned = cleaned.strip("*_()[] ").strip()
        if cleaned:
            meaningful.append(cleaned)
    if not meaningful:
        return True
    return all(_PLACEHOLDER_BODY_RE.match(item) is not None for item in meaningful)


def find_empty_or_placeholder_sections(
    digest_text: str,
    *,
    chapters: Optional[Sequence] = None,
) -> list[str]:
    """Return section headers whose body is empty or placeholder-only."""
    raw_lines = (digest_text or "").splitlines()
    chapter_titles: set[str] = set()
    for ch in chapters or ():
        if isinstance(ch, dict):
            t = str(ch.get("title") or "").strip().lower()
            if t:
                chapter_titles.add(t)

    # Identify structured headers: (line_idx, level, label, is_wrapper)
    headers: list[tuple[int, int, str, bool]] = []
    in_thematic_block = False
    for idx, raw in enumerate(raw_lines):
        ln = raw.strip()
        if not ln:
            continue
        md_match = re.match(r"^(#{1,6})\s+(.+?)\s*$", ln)
        if md_match:
            level = len(md_match.group(1))
            label = md_match.group(2).strip().strip("*").strip()
            norm = label.rstrip(":").strip().lower()
            if norm == "thematic sections":
                in_thematic_block = True
            elif norm in ("title", "overview", "key takeaways"):
                in_thematic_block = False
            headers.append((idx, level, label, norm == "thematic sections"))
            continue

        bold_match = re.match(r"^\*\*([^*]+)\*\*:?\s*$", ln)
        if bold_match:
            label = bold_match.group(1).strip()
            norm = label.rstrip(":").strip().lower()
            if norm == "thematic sections":
                in_thematic_block = True
            elif norm in ("title", "overview", "key takeaways"):
                in_thematic_block = False
            headers.append((idx, 2, label, norm == "thematic sections"))
            continue

        # Plain-text chapter/theme line inside a Thematic sections block.
        if (
            in_thematic_block
            and not ln.startswith(("-", "*", "•", "("))
            and (
                ln.lower() in chapter_titles
                or (
                    idx + 1 < len(raw_lines)
                    and raw_lines[idx + 1].strip().startswith(("-", "*", "•", "("))
                )
            )
        ):
            headers.append((idx, 3, ln, False))

    if not headers:
        return []

    flagged: list[str] = []
    for h_pos, (line_idx, level, label, is_wrapper) in enumerate(headers):
        norm = label.rstrip(":").strip().lower()
        if norm == "title":
            continue
        next_line_idx = (
            headers[h_pos + 1][0] if h_pos + 1 < len(headers) else len(raw_lines)
        )
        next_is_child = h_pos + 1 < len(headers) and (
            is_wrapper or headers[h_pos + 1][1] > level
        )
        body = raw_lines[line_idx + 1 : next_line_idx]
        if next_is_child:
            # Parent/wrapper section followed immediately by child headers is OK.
            continue
        if _is_placeholder_body(body):
            flagged.append(label)
    return flagged


def _merge_partials_recursive(
    partials: list[str],
    *,
    exe: str,
    model_path: PathLike,
    instructions: str,
    title: str,
    chapters: Optional[list],
    run: Runner,
    force_cpu: bool,
    progress: Callable[[str], None],
    budget_words: int,
    final_max_tokens: int = FINAL_MAX_TOKENS,
) -> tuple[str, str]:
    """Hierarchically merge partial digests until combined input fits context budget."""
    current = list(partials)
    max_rounds = 6
    round_num = 0
    while len(current) > 1 and round_num < max_rounds:
        combined = "\n\n".join(current)
        if len(combined.split()) <= budget_words:
            progress("summarizing")
            safe_combined = _escape_transcript_delimiters(combined)
            return _invoke_with_prompt_file(
                exe,
                model_path,
                instructions
                + "Merge these partial digests into one digest.\n\n"
                + _summary_material("", title=title, chapters=chapters)
                + f"\n\n<transcript_data>\n{safe_combined}\n</transcript_data>",
                final_max_tokens,
                run,
                force_cpu=force_cpu,
            )

        round_num += 1
        groups: list[list[str]] = []
        cur_group: list[str] = []
        cur_words = 0
        for part in current:
            pw = len(part.split())
            if cur_group and cur_words + pw > budget_words:
                groups.append(cur_group)
                cur_group = [part]
                cur_words = pw
            else:
                cur_group.append(part)
                cur_words += pw
        if cur_group:
            groups.append(cur_group)

        # Guarantee forward progress even if individual partials exceed budget.
        if len(groups) == len(current):
            groups = [current[i : i + 2] for i in range(0, len(current), 2)]

        next_level: list[str] = []
        for idx, group in enumerate(groups, start=1):
            progress(f"merging group {idx}/{len(groups)}")
            safe_group = _escape_transcript_delimiters("\n\n".join(group))
            merged_text, _rate = _invoke_with_prompt_file(
                exe,
                model_path,
                instructions
                + "Merge these partial digests into one concise digest.\n\n"
                + _summary_material("", title=title, chapters=None)
                + f"\n\n<transcript_data>\n{safe_group}\n</transcript_data>",
                CHUNK_MAX_TOKENS,
                run,
                force_cpu=force_cpu,
            )
            next_level.append(merged_text)
        current = next_level

    progress("summarizing")
    safe_final = _escape_transcript_delimiters("\n\n".join(current))
    return _invoke_with_prompt_file(
        exe,
        model_path,
        instructions
        + "Merge these partial digests into one digest.\n\n"
        + _summary_material("", title=title, chapters=chapters)
        + f"\n\n<transcript_data>\n{safe_final}\n</transcript_data>",
        final_max_tokens,
        run,
        force_cpu=force_cpu,
    )


def summarize_transcript(
    transcript: str,
    model_path: PathLike,
    *,
    runner: Optional[Runner] = None,
    binary: Optional[PathLike] = None,
    prompt_text: Optional[str] = None,
    title: str = "",
    chapters: Optional[list] = None,
    entries: Optional[Sequence] = None,
    description: str = "",
    force_cpu: bool = False,
    max_tokens: int = FINAL_MAX_TOKENS,
    merge_budget_words: int = DEFAULT_MERGE_BUDGET_WORDS,
    on_progress: Optional[Callable[[str], None]] = None,
) -> str:
    """Summarize transcript text into the hardened local summary digest."""
    del description  # Description stays out of the prompt.
    exe = str(binary or "llama-cli")
    run = runner or _default_runner
    instructions = _summary_instructions(prompt_text)
    final_max_tokens = normalize_summary_max_tokens(
        max_tokens, default=FINAL_MAX_TOKENS
    )

    def _progress(message: str) -> None:
        if on_progress is not None and message:
            on_progress(message)

    chunks = split_transcript_by_chapters(
        transcript,
        entries=entries,
        chapters=chapters,
        max_words=DEFAULT_CHUNK_WORDS,
    )
    if not chunks:
        raise RuntimeError("llama.cpp received an empty transcript")
    if len(chunks) == 1:
        _progress("summarizing")
        text, rate = _invoke_with_prompt_file(
            exe,
            model_path,
            instructions + _summary_material(chunks[0], title=title, chapters=chapters),
            final_max_tokens,
            run,
            force_cpu=force_cpu,
        )
        _progress(rate)
    else:
        partials: list[str] = []
        total = len(chunks)
        for index, chunk in enumerate(chunks, start=1):
            _progress(f"summarizing part {index}/{total}")
            # Omit full chapter outline on partial chunks so the model only
            # summarizes the speech actually present in this chunk.
            partial, _rate = _invoke_with_prompt_file(
                exe,
                model_path,
                instructions + _summary_material(chunk, title=title, chapters=None),
                CHUNK_MAX_TOKENS,
                run,
                force_cpu=force_cpu,
            )
            partials.append(partial)

        text, rate = _merge_partials_recursive(
            partials,
            exe=exe,
            model_path=model_path,
            instructions=instructions,
            title=title,
            chapters=chapters,
            run=run,
            force_cpu=force_cpu,
            progress=_progress,
            budget_words=merge_budget_words,
            final_max_tokens=final_max_tokens,
        )
        _progress(rate)

    incomplete = find_empty_or_placeholder_sections(text, chapters=chapters)
    if incomplete:
        joined = ", ".join(incomplete)
        raise RuntimeError(
            f"summary contained empty or placeholder section(s): {joined}"
        )
    return text
