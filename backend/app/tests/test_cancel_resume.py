"""Behavior specs for PRD 0005 Phases A–D: defaults, presets, cancel-safe companions, resume, completeness, and translation."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.core.config_manager import ConfigManager, EphemeralConfig  # noqa: E402
from app.core.hardware import HardwareInfo  # noqa: E402
from app.core.local_ai_config import (  # noqa: E402
    DEFAULT_SUMMARY_MAX_TOKENS,
    SUMMARY_MODELS,
    local_ai_toml_defaults,
    normalize_summary_max_tokens,
    suggest_summary_max_tokens,
)
from app.core.model_registry import MODELS, normalize_model_id  # noqa: E402
from app.utils.info_file import (  # noqa: E402
    read_companion_sections,
    write_companion_info_file,
)
from app.utils.subprocess_utils import run_cancellable  # noqa: E402


# ---------------------------------------------------------------------------
# Phase A: Bolt-only, summary default-off on every machine, 30B opt-in prompt
# ---------------------------------------------------------------------------


def test_qwen_and_inkling_removed_from_registry_and_aliased_to_bolt() -> None:
    assert "qwen-3.5-4b" not in MODELS
    assert "inkling-2-mini" not in MODELS
    assert SUMMARY_MODELS == ("nemotron-3.5-bolt-e4b",)
    assert normalize_model_id("qwen-3.5-4b") == "nemotron-3.5-bolt-e4b"
    assert normalize_model_id("inkling-2-mini") == "nemotron-3.5-bolt-e4b"


def test_setup_defaults_summary_off_even_on_fitting_metal_and_uses_30b_prompt(
    tmp_path: Path, monkeypatch
) -> None:
    from app.core.setup_wizard import interactive_setup_refresh
    from app.core.toml_config import read_toml

    home = tmp_path / "home"
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    for d in (home, cfg_dir, out_dir):
        d.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))

    env_path = cfg_dir / ".env"
    toml_path = cfg_dir / "config.toml"
    env_path.write_text("")
    toml_path.write_text(
        '[paths]\noutput_dir = "./downloads"\n[eula]\naccepted = "true"\n'
    )
    config = ConfigManager(env_path=str(env_path))

    seen: dict[str, tuple[str, bool]] = {}
    select_prompts: list[str] = []

    def confirm(message: str, default: bool = False) -> bool:
        low = message.lower()
        if "local ai transcription" in low:
            seen["stt"] = (message, default)
            return True
        if "use 30b" in low:
            seen["30b"] = (message, default)
            return False
        if "diarization" in low:
            seen["diarize"] = (message, default)
            return True
        if "pin english" in low:
            seen["pin_en"] = (message, default)
            return False
        if "local summarization" in low:
            seen["summary"] = (message, default)
            return True  # Opt in so preset write is verified
        if "download selected" in low:
            return False
        return False

    def fake_select(message: str, choices, default=None):
        select_prompts.append(message)
        return default

    monkeypatch.setattr("app.core.setup_wizard.confirm", confirm)
    monkeypatch.setattr("app.core.setup_wizard.select", fake_select)
    monkeypatch.setattr("app.core.setup_wizard.filepath", lambda **_kw: str(out_dir))
    monkeypatch.setattr("app.core.setup_wizard.is_packaged_build", lambda: False)
    monkeypatch.setattr(
        "app.core.setup_wizard.check_media_deps",
        lambda: (SimpleNamespace(found=True), SimpleNamespace(found=True)),
    )
    # Fitting 48 GB Apple Silicon Metal (both 30B and Bolt fit).
    monkeypatch.setattr(
        "app.core.hardware.probe_hardware_preinstall",
        lambda _pref="auto": HardwareInfo(
            backend="metal",
            gpu_name="Apple Silicon",
            vram_total_bytes=48 * 1024**3,
            ram_total_bytes=48 * 1024**3,
        ),
    )

    assert interactive_setup_refresh(config) is True
    assert "30b" in seen
    assert "Use 30B for better speaker labels? Longer processing." in seen["30b"][0]
    assert seen["30b"][1] is False
    assert seen["summary"][1] is False
    assert seen["summary"][0] == "Enable local summarization?"
    # No summary model picker should appear (Bolt is the only summary model).
    assert not any("summarization model" in p.lower() for p in select_prompts)
    stored = read_toml(toml_path)["local_ai"]
    assert stored["stt_model"] == "nemotron-3.5-asr-0.6b"
    assert stored["summary_model"] == "nemotron-3.5-bolt-e4b"
    assert stored["auto_summarize"] is True
    assert stored["summary_max_tokens"] == 4096


def test_setup_summary_unfit_hardware_shows_optional_warning_and_writes_2048(
    tmp_path: Path, monkeypatch
) -> None:
    from app.core.setup_wizard import interactive_setup_refresh
    from app.core.toml_config import read_toml

    home = tmp_path / "home"
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    for d in (home, cfg_dir, out_dir):
        d.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))

    env_path = cfg_dir / ".env"
    toml_path = cfg_dir / "config.toml"
    env_path.write_text("")
    toml_path.write_text(
        '[paths]\noutput_dir = "./downloads"\n[eula]\naccepted = "true"\n'
    )
    config = ConfigManager(env_path=str(env_path))

    seen_prompt: dict[str, tuple[str, bool]] = {}

    def confirm(message: str, default: bool = False) -> bool:
        low = message.lower()
        if "local ai transcription" in low:
            return True
        if "local summarization" in low:
            seen_prompt["summary"] = (message, default)
            return True
        return False

    monkeypatch.setattr("app.core.setup_wizard.confirm", confirm)
    monkeypatch.setattr(
        "app.core.setup_wizard.select", lambda *_a, default=None, **_kw: default
    )
    monkeypatch.setattr("app.core.setup_wizard.filepath", lambda **_kw: str(out_dir))
    monkeypatch.setattr("app.core.setup_wizard.is_packaged_build", lambda: False)
    monkeypatch.setattr(
        "app.core.setup_wizard.check_media_deps",
        lambda: (SimpleNamespace(found=True), SimpleNamespace(found=True)),
    )
    monkeypatch.setattr(
        "app.core.hardware.probe_hardware_preinstall",
        lambda _pref="auto": HardwareInfo(backend="cpu", ram_total_bytes=8 * 1024**3),
    )

    assert interactive_setup_refresh(config) is True
    assert seen_prompt["summary"][1] is False
    assert "(optional; not recommended on this hardware)" in seen_prompt["summary"][0]
    assert read_toml(toml_path)["local_ai"]["summary_max_tokens"] == 2048


# ---------------------------------------------------------------------------
# Phase B: Summary max tokens presets, allowlist in config.toml, config show
# ---------------------------------------------------------------------------


def test_summary_max_tokens_presets_suggestion_and_config_toml_allowlist(
    tmp_path: Path, monkeypatch
) -> None:
    assert normalize_summary_max_tokens(None) == DEFAULT_SUMMARY_MAX_TOKENS
    assert normalize_summary_max_tokens(2048) == 2048
    assert normalize_summary_max_tokens("6144") == 6144
    assert normalize_summary_max_tokens(1000) == 2048
    assert normalize_summary_max_tokens(3072) == 2048  # Tie breaks to smaller preset
    assert normalize_summary_max_tokens(3500) == 4096
    assert normalize_summary_max_tokens(9000) == 6144
    assert normalize_summary_max_tokens("bad") == 4096

    bolt_bytes = int(MODELS["nemotron-3.5-bolt-e4b"]["size"])
    assert (
        suggest_summary_max_tokens(
            HardwareInfo(backend="cpu", ram_total_bytes=32 * 1024**3), bolt_bytes
        )
        == 2048
    )
    assert (
        suggest_summary_max_tokens(
            HardwareInfo(
                backend="cuda",
                vram_total_bytes=16 * 1024**3,
                vram_free_bytes=16 * 1024**3,
                ram_total_bytes=8 * 1024**3,
            ),
            bolt_bytes,
        )
        == 2048
    )
    assert (
        suggest_summary_max_tokens(
            HardwareInfo(backend="metal", ram_total_bytes=32 * 1024**3), bolt_bytes
        )
        == 4096
    )

    # Ensure TOKEN substring does NOT classify summary_max_tokens as a .env secret.
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    env_path = cfg_dir / ".env"
    toml_path = cfg_dir / "config.toml"
    env_path.write_text("")
    toml_path.write_text('[paths]\noutput_dir = "./downloads"\n')
    cfg = ConfigManager(env_path=str(env_path))
    assert cfg._is_secret_key("local_ai.summary_max_tokens") is False
    cfg.set("local_ai.summary_max_tokens", "6144")
    assert "6144" in toml_path.read_text(encoding="utf-8")
    assert "summary_max_tokens" not in env_path.read_text(encoding="utf-8")

    # Single source of truth for local_ai defaults.
    assert local_ai_toml_defaults()["summary_max_tokens"] == 4096
    assert EphemeralConfig("/tmp/out").get("local_ai.summary_max_tokens") == "4096"


def test_config_wizard_and_show_expose_summary_max_tokens_without_dup_prompt(
    tmp_path: Path, monkeypatch
) -> None:
    from app.cli.commands import config as config_cmd
    from app.core import config_wizard
    from app.core.toml_config import read_toml

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / ".env").write_text("")
    toml_path = cfg_dir / "config.toml"
    toml_path.write_text(
        f'[paths]\noutput_dir = "{(tmp_path / "out").as_posix()}"\n'
        '[local_ai]\nauto_transcribe = false\nsummary_model = "inkling-2-mini"\n'
    )
    cfg = ConfigManager(env_path=str(cfg_dir / ".env"))

    def confirm(message: str, default: bool = False) -> bool:
        return "summary max tokens" in message.lower()

    monkeypatch.setattr(config_wizard, "confirm", confirm)
    monkeypatch.setattr(config_wizard, "select", lambda *_a, **_kw: "6144")
    monkeypatch.setattr(config_wizard.console, "print", lambda *_a, **_kw: None)
    config_wizard.configure_local_ai_settings(cfg)

    stored = read_toml(toml_path)["local_ai"]
    assert stored["summary_model"] == "nemotron-3.5-bolt-e4b"
    assert stored["summary_max_tokens"] == 6144

    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))
    res = CliRunner().invoke(config_cmd.app, ["show", "--plain"])
    assert res.exit_code == 0, res.stdout
    assert "Summary max tokens" in res.stdout
    assert "6144" in res.stdout
    # FR-12 nit: Summary prompt appears once (table row only, no duplicate line below).
    assert res.stdout.count("Summary prompt") == 1


def test_summary_engine_uses_2048_chunk_cap_and_preset_final_cap_and_omits_outline_on_chunks(
    tmp_path: Path,
) -> None:
    from app.core.speaker_timeline import SpeakerTurn
    from app.core.summary_engine import (
        CHUNK_MAX_TOKENS,
        FINAL_MAX_TOKENS,
        summarize_transcript,
    )

    assert CHUNK_MAX_TOKENS == 2048
    assert FINAL_MAX_TOKENS == 4096

    model = tmp_path / "bolt.gguf"
    model.write_bytes(b"bolt")
    calls: list[tuple[int, str]] = []

    def runner(args: list[str]) -> str:
        n_tok = int(args[args.index("-n") + 1])
        prompt = Path(args[args.index("-f") + 1]).read_text(encoding="utf-8")
        calls.append((n_tok, prompt))
        Path(args[args.index("-o") + 1]).write_text(
            "# Talk\n\n## Overview\n\nSummary body.\n\n## Key takeaways\n\n- Kept.\n",
            encoding="utf-8",
        )
        return ""

    entries = [
        SpeakerTurn("speaker_0", 0.0, 20.0, "First chapter content words."),
        SpeakerTurn("speaker_0", 30.0, 50.0, "Second chapter content words."),
    ]
    chapters = [
        {"title": "Alpha Topic", "start_time": 0},
        {"title": "Beta Topic", "start_time": 25},
    ]
    summarize_transcript(
        "First chapter content words. Second chapter content words.",
        model,
        runner=runner,
        binary=tmp_path / "llama-cli",
        title="Talk",
        chapters=chapters,
        entries=entries,
        max_tokens=6144,
    )
    assert len(calls) == 3  # 2 chunk passes + 1 final merge pass
    assert calls[0][0] == 2048
    assert calls[1][0] == 2048
    assert calls[2][0] == 6144
    # Partial chunk passes omit the full chapter outline header ("Chapters:\n").
    assert "Chapters:\n" not in calls[0][1]
    assert "Chapters:\n" not in calls[1][1]
    # Final merge pass includes the full chapter outline.
    assert "Chapters:\n" in calls[2][1]


# ---------------------------------------------------------------------------
# Phase C: Cancel cleanup, early companion, stage progress, incomplete-seal resume
# ---------------------------------------------------------------------------


def test_run_cancellable_kills_child_process_on_keyboard_interrupt(
    tmp_path: Path, monkeypatch
) -> None:
    import subprocess as sp

    pid_file = tmp_path / f"pid_{os.getpid()}.txt"
    script = (
        f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
        "time.sleep(30)"
    )
    orig_comm = sp.Popen.communicate
    raised = {"done": False}

    def interrupt_once(self, *args, **kwargs):
        if not raised["done"]:
            raised["done"] = True
            # Give child a moment to record its PID before raising Ctrl+C.
            deadline = time.monotonic() + 2.0
            while (
                not pid_file.is_file() or pid_file.stat().st_size == 0
            ) and time.monotonic() < deadline:
                time.sleep(0.02)
            raise KeyboardInterrupt()
        return orig_comm(self, *args, **kwargs)

    monkeypatch.setattr(sp.Popen, "communicate", interrupt_once)
    with pytest.raises(KeyboardInterrupt):
        run_cancellable([sys.executable, "-c", script], timeout=10)

    assert pid_file.is_file() and pid_file.stat().st_size > 0
    child_pid = int(pid_file.read_text().strip())
    if os.name != "nt":
        time.sleep(0.1)
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)


def test_run_cancellable_kills_child_process_on_timeout(tmp_path: Path) -> None:
    pid_file = tmp_path / f"pid_to_{os.getpid()}.txt"
    script = (
        f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
        "time.sleep(30)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        run_cancellable([sys.executable, "-c", script], timeout=0.6)
    assert pid_file.is_file() and pid_file.stat().st_size > 0
    child_pid = int(pid_file.read_text().strip())
    if os.name != "nt":
        time.sleep(0.1)
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)


def test_terminate_process_tree_windows_calls_taskkill_first(monkeypatch) -> None:
    from app.utils import subprocess_utils

    calls: list[str] = []

    class FakeProc:
        pid = 4321

        def poll(self):
            return None

        def terminate(self):
            calls.append("terminate")

        def kill(self):
            calls.append("kill")

        def wait(self, timeout=None):
            calls.append("wait")
            return 0

    def fake_run(args, **_kwargs):
        calls.append(f"run:{' '.join(args)}")
        return subprocess.CompletedProcess(args=args, returncode=0)

    monkeypatch.setattr(subprocess_utils.os, "name", "nt")
    monkeypatch.setattr(subprocess_utils.subprocess, "run", fake_run)
    subprocess_utils.terminate_process_tree(FakeProc(), grace_sec=1.0)
    assert calls[0] == "run:taskkill /T /F /PID 4321"
    assert "terminate" not in calls


def test_companion_round_trip_sections_and_sidecars(tmp_path: Path) -> None:
    media = tmp_path / "talk.flac"
    media.write_bytes(b"flac")
    srt = tmp_path / "talk.srt"
    vtt = tmp_path / "talk.vtt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n")
    vtt.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello\n")

    md_path = write_companion_info_file(
        media,
        str(media),
        info={"title": "Local Talk", "duration": 65},
        fmt="md",
        cloud_object_url="s3://bucket/talk.flac",
        summary="Short digest.",
        transcript="Hello world.",
        translated_from="es",
        source_label="Source",
        source_sha256="abc123",
        audio_start_offset="0.000s",
        audio_track="track 1/2 (aac, lang=eng)",
        video_seal_info="/tmp/talk.mp4 (remux, lossy=no)",
        sidecar_paths=[srt, vtt],
    )
    assert md_path is not None
    md_text = md_path.read_text(encoding="utf-8")
    assert "## Source\n" in md_text
    assert "## Source SHA-256\n\nabc123" in md_text
    assert "## Audio Start Offset\n\n0.000s" in md_text
    assert "## Audio Track\n\ntrack 1/2 (aac, lang=eng)" in md_text
    assert "## Video Output\n\n/tmp/talk.mp4 (remux, lossy=no)" in md_text
    assert "## Sidecars\n" in md_text
    assert str(srt) in md_text
    assert str(vtt) in md_text

    parsed_md = read_companion_sections(md_path)
    assert parsed_md["summary"] == "Short digest."
    assert parsed_md["transcript"] == "Hello world."
    assert parsed_md["translated_from"] == "es"
    assert parsed_md["cloud_object_url"] == "s3://bucket/talk.flac"

    txt_path = write_companion_info_file(
        media,
        str(media),
        info={"title": "Local Talk"},
        fmt="txt",
        cloud_object_url="https://example.com/talk.flac",
        summary="Txt digest.",
        transcript="Txt transcript.",
        translated_from="fr",
        sidecar_paths=[srt],
    )
    assert txt_path is not None
    parsed_txt = read_companion_sections(txt_path)
    assert parsed_txt["summary"] == "Txt digest."
    assert parsed_txt["transcript"] == "Txt transcript."
    assert parsed_txt["translated_from"] == "fr"
    assert parsed_txt["cloud_object_url"] == "https://example.com/talk.flac"


def test_overwrite_detection_includes_captions_and_timeline_and_inspect_seal_state(
    tmp_path: Path,
) -> None:
    from app.cli.commands.distill import _existing_output_paths, inspect_seal_state

    media = tmp_path / "talk.flac"
    media.write_bytes(b"flac")
    srt = tmp_path / "talk.srt"
    vtt = tmp_path / "talk.vtt"
    timeline = tmp_path / "talk.speaker-timeline.json"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    vtt.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n")
    timeline.write_text("{}")

    found = _existing_output_paths(media)
    names = {p.name for p in found}
    assert {"talk.flac", "talk.srt", "talk.vtt", "talk.speaker-timeline.json"} <= names

    # Missing companion transcript -> resume_stt.
    state, _ = inspect_seal_state(media, None, run_transcribe=True, run_summarize=False)
    assert state == "resume_stt"

    # Companion has transcript and SRT/VTT exist, timeline absent -> still complete!
    timeline.unlink()
    comp = write_companion_info_file(
        media, "https://example.com/v", info={"title": "Talk"}, transcript="Hello."
    )
    state_no_tl, _ = inspect_seal_state(
        media, comp, run_transcribe=True, run_summarize=False
    )
    assert state_no_tl == "complete"

    # Transcript present, summary enabled and missing -> resume_summary.
    state_sum, secs = inspect_seal_state(
        media, comp, run_transcribe=True, run_summarize=True
    )
    assert state_sum == "resume_summary"
    assert secs["transcript"] == "Hello."

    # Transcript + summary + captions present -> complete.
    comp2 = write_companion_info_file(
        media,
        "https://example.com/v",
        info={"title": "Talk"},
        summary="Digest.",
        transcript="Hello.",
    )
    state_done, _ = inspect_seal_state(
        media, comp2, run_transcribe=True, run_summarize=True
    )
    assert state_done == "complete"

    # Missing SRT/VTT when not translating -> resume_stt.
    srt.unlink()
    state_miss_cap, _ = inspect_seal_state(
        media, comp2, run_transcribe=True, run_summarize=True
    )
    assert state_miss_cap == "resume_stt"

    # When translating, captions are NOT expected -> complete.
    state_tr, _ = inspect_seal_state(
        media, comp2, run_transcribe=True, run_summarize=True, translate_to="en"
    )
    assert state_tr == "complete"


def test_cancel_during_stt_preserves_seal_and_companion_then_rerun_resumes(
    tmp_path: Path, monkeypatch
) -> None:
    from app.cli.app import app
    from app.core import local_ai_pipeline
    from app.core.downloader import MediaDownloader

    home = tmp_path / "home"
    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    for d in (home, cfg_dir, out_dir):
        d.mkdir()
    (cfg_dir / ".env").write_text("")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\n'
        "[ui]\nauto_open = false\n"
        '[download]\ninfo_file = true\ninfo_file_format = "md"\n'
        "[local_ai]\nauto_transcribe = true\nauto_summarize = true\n"
        'stt_model = "nemotron-3.5-asr-0.6b"\n'
        'summary_model = "nemotron-3.5-bolt-e4b"\n'
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr(
        MediaDownloader,
        "extract_metadata",
        lambda self, _u: {"title": "Cancel Talk", "channel": "Chan", "duration": 10},
    )
    download_calls = {"n": 0}

    def fake_download(self, _u: str, base_path: str, **_kw):
        download_calls["n"] += 1
        media = Path(base_path).with_suffix(".flac")
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"flac-bytes")
        return True, str(media), None

    monkeypatch.setattr(MediaDownloader, "download", fake_download)
    monkeypatch.setattr("app.cli.commands.distill.media_deps_ok", lambda: True)
    monkeypatch.setattr(
        "app.cli.commands.distill.enrich_sealed_metadata", lambda *_a, **_kw: True
    )

    def cancel_stt(*_a, status_fn=None, **_kw):
        if status_fn is not None:
            status_fn("preparing audio")
            status_fn("transcribing")
        raise KeyboardInterrupt()

    monkeypatch.setattr(local_ai_pipeline, "run_local_ai", cancel_stt)

    res1 = CliRunner().invoke(app, ["--plain", "https://example.invalid/cancel"])
    assert res1.exit_code == 130, res1.stdout
    assert (
        "preserved" in res1.stdout.lower() or "preserved" in (res1.stderr or "").lower()
    )
    assert "Run alchemux debug" not in res1.stdout
    assert "preparing audio" in res1.stdout
    assert "transcribing" in res1.stdout
    assert "0.0s" in res1.stdout or "s " in res1.stdout or "s\n" in res1.stdout

    sealed = list(out_dir.rglob("*.flac"))
    comps = list(out_dir.rglob("*.info.md"))
    assert len(sealed) == 1
    assert len(comps) == 1
    assert "Cancel Talk" in comps[0].read_text(encoding="utf-8")
    assert download_calls["n"] == 1

    # Second run resumes STT without calling downloader.download again!
    def resume_stt(media_path, *args, on_stt_complete=None, status_fn=None, **_kw):
        m = Path(media_path)
        srt = m.with_name(f"{m.stem}.srt")
        vtt = m.with_name(f"{m.stem}.vtt")
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nResumed words.\n")
        vtt.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nResumed words.\n")
        if status_fn is not None:
            status_fn("transcribing")
            status_fn("summarizing", "summarizing")
            status_fn("summarizing", "22.5 t/s")
        partial = local_ai_pipeline.LocalAiResult(
            transcript="Resumed words.", srt_path=srt, vtt_path=vtt
        )
        if on_stt_complete is not None:
            on_stt_complete(partial)
        return local_ai_pipeline.LocalAiResult(
            transcript="Resumed words.",
            summary="# Cancel Talk\n\n## Overview\n\nDone.\n\n## Key takeaways\n\n- Resumed.\n",
            srt_path=srt,
            vtt_path=vtt,
        )

    monkeypatch.setattr(local_ai_pipeline, "run_local_ai", resume_stt)
    res2 = CliRunner().invoke(app, ["--plain", "https://example.invalid/cancel"])
    assert res2.exit_code == 0, res2.stdout
    assert download_calls["n"] == 1  # No re-download!
    assert "22.5 t/s" in res2.stdout
    parsed = read_companion_sections(comps[0])
    assert parsed["transcript"] == "Resumed words."
    assert "Resumed." in parsed["summary"]
    assert "Cancel_Talk.srt" in comps[0].read_text(encoding="utf-8")


def test_local_resume_preserves_video_seal_info_in_companion(
    tmp_path: Path,
) -> None:
    media = tmp_path / "talk.flac"
    media.write_bytes(b"flac")
    comp = write_companion_info_file(
        media,
        str(media),
        info={"title": "Local Video Talk"},
        source_label="Source",
        video_seal_info="/out/talk.mp4 (normalize, lossy=yes)",
    )
    assert comp is not None
    parsed = read_companion_sections(comp)
    assert parsed["video_seal_info"] == "/out/talk.mp4 (normalize, lossy=yes)"


# ---------------------------------------------------------------------------
# Phase D: Placeholder soft-fail & --translate-to skips captions
# ---------------------------------------------------------------------------


def test_placeholder_chapter_body_soft_fails_summary_and_keeps_transcript(
    tmp_path: Path, monkeypatch
) -> None:
    from app.core import local_ai_pipeline, model_registry
    from app.core.speaker_timeline import SpeakerTurn
    from app.core.stt_engine import SttResult
    from app.core.summary_engine import find_empty_or_placeholder_sections

    bad_digest = (
        "# Title\nTalk\n\n"
        "# Overview\nShort overview.\n\n"
        "# Thematic sections\n"
        "The five things we experience reading fairy-stories\n"
        "*(No specific details provided in the transcript for this section)*\n\n"
        "# Key takeaways\n- Point.\n"
    )
    flagged = find_empty_or_placeholder_sections(
        bad_digest,
        chapters=[{"title": "The five things we experience reading fairy-stories"}],
    )
    assert "The five things we experience reading fairy-stories" in flagged

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    asr_spec = model_registry.get_model("nemotron-3.5-asr-0.6b")
    vad_spec = model_registry.get_model("silero-vad-16k")
    sum_spec = model_registry.get_model("nemotron-3.5-bolt-e4b")
    for spec in (asr_spec, vad_spec, sum_spec):
        (models_dir / spec["filename"]).write_bytes(b"stub")
    stub_sha = hashlib.sha256(b"stub").hexdigest()
    monkeypatch.setattr(
        model_registry,
        "MODELS",
        {
            **model_registry.MODELS,
            "nemotron-3.5-asr-0.6b": {**asr_spec, "size": 4, "sha256": stub_sha},
            "silero-vad-16k": {**vad_spec, "size": 4, "sha256": stub_sha},
            "nemotron-3.5-bolt-e4b": {**sum_spec, "size": 4, "sha256": stub_sha},
        },
    )
    monkeypatch.setattr(
        local_ai_pipeline,
        "probe_hardware_preinstall",
        lambda _p: HardwareInfo(backend="cpu", ram_total_bytes=16 * 1024**3),
    )

    def bad_llama_runner(args: list[str]) -> str:
        Path(args[args.index("-o") + 1]).write_text(bad_digest, encoding="utf-8")
        return ""

    media = tmp_path / "talk.flac"
    media.write_bytes(b"flac")
    res = local_ai_pipeline.run_local_ai(
        media,
        run_transcribe=True,
        run_summarize=True,
        stt_model="nemotron-3.5-asr-0.6b",
        summary_model="nemotron-3.5-bolt-e4b",
        language="en",
        diarize=False,
        write_captions=False,
        models_dir=models_dir,
        runtime_lookup=lambda _eng: tmp_path / "bin",
        transcribe_fn=lambda *_a, **_kw: SttResult(
            text="Kept transcript text.",
            entries=[SpeakerTurn("speaker_0", 0.0, 3.0, "Kept transcript text.")],
            speaker_count=1,
        ),
        summarize_fn=lambda *a, **kw: __import__(
            "app.core.summary_engine", fromlist=["summarize_transcript"]
        ).summarize_transcript(*a, runner=bad_llama_runner, **kw),
    )
    assert res.transcript == "Kept transcript text."
    assert res.summary == ""
    assert "placeholder" in res.error.lower()


def test_translate_to_skips_srt_vtt_and_speaker_timeline(
    tmp_path: Path, monkeypatch
) -> None:
    from app.core import local_ai_pipeline, model_registry
    from app.core.speaker_timeline import SpeakerTurn
    from app.core.stt_engine import SttResult

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    spec_30b = model_registry.get_model("nemotron-3.5-transcribe-30b")
    vad_spec = model_registry.get_model("silero-vad-16k")
    enc_sc = spec_30b["sidecars"][0]
    (models_dir / spec_30b["filename"]).write_bytes(b"dec")
    (models_dir / enc_sc["filename"]).write_bytes(b"enc")
    (models_dir / vad_spec["filename"]).write_bytes(b"vad")
    monkeypatch.setattr(
        model_registry,
        "MODELS",
        {
            **model_registry.MODELS,
            "nemotron-3.5-transcribe-30b": {
                **spec_30b,
                "size": 3,
                "sha256": hashlib.sha256(b"dec").hexdigest(),
                "sidecars": [
                    {
                        **enc_sc,
                        "size": 3,
                        "sha256": hashlib.sha256(b"enc").hexdigest(),
                    }
                ],
            },
            "silero-vad-16k": {
                **vad_spec,
                "size": 3,
                "sha256": hashlib.sha256(b"vad").hexdigest(),
            },
        },
    )
    monkeypatch.setattr(
        local_ai_pipeline,
        "probe_hardware_preinstall",
        lambda _p: HardwareInfo(backend="cpu", ram_total_bytes=16 * 1024**3),
    )

    media = tmp_path / "jp_talk.flac"
    media.write_bytes(b"flac")
    res = local_ai_pipeline.run_local_ai(
        media,
        run_transcribe=True,
        run_summarize=False,
        stt_model="nemotron-3.5-transcribe-30b",
        summary_model="nemotron-3.5-bolt-e4b",
        language="ja",
        translate_to="en",
        hardware="cpu",
        save_speaker_timeline=True,
        write_captions=True,
        models_dir=models_dir,
        runtime_lookup=lambda _eng: tmp_path / "audiocpp_cli",
        transcribe_fn=lambda *_a, **_kw: SttResult(
            text="Translated English transcript.",
            entries=[
                SpeakerTurn("speaker_0", 0.0, 2.0, "Translated English transcript.")
            ],
            translated_from="ja",
        ),
    )
    assert res.error == ""
    assert res.transcript == "Translated English transcript."
    assert res.translated_from == "ja"
    assert res.srt_path is None
    assert res.vtt_path is None
    assert res.speaker_timeline_path is None
    assert not (tmp_path / "jp_talk.srt").exists()
    assert not (tmp_path / "jp_talk.vtt").exists()
    assert not (tmp_path / "jp_talk.speaker-timeline.json").exists()


def test_read_companion_sections_ignores_spoofed_headers_in_description(
    tmp_path: Path,
) -> None:
    md_path = tmp_path / "clip.info.md"
    md_path.write_text(
        "## Title\n\nClip\n\n"
        "## Video Output\n\nclip.mp4 (remux, lossy=no)\n\n"
        "## Description\n\n"
        "## Video Output\n\nSPOOFED\n\n"
        "## Translated from\n\nSPOOFED_LANG\n\n"
        "# Summary\n\nReal summary.\n\n"
        "# Transcript\n\nReal transcript.\n",
        encoding="utf-8",
    )
    md_sections = read_companion_sections(md_path)
    assert md_sections["video_seal_info"] == "clip.mp4 (remux, lossy=no)"
    assert md_sections["translated_from"] == ""
    assert md_sections["summary"] == "Real summary."
    assert md_sections["transcript"] == "Real transcript."

    txt_path = tmp_path / "clip.info.txt"
    txt_path.write_text(
        "Title: Clip\n"
        "Video Output: clip.mp4 (normalize, lossy=yes)\n"
        "Description:\n"
        "Video Output: SPOOFED\n"
        "Translated from: SPOOFED_LANG\n"
        "Summary:\nReal summary.\n"
        "Transcript:\nReal transcript.\n",
        encoding="utf-8",
    )
    txt_sections = read_companion_sections(txt_path)
    assert txt_sections["video_seal_info"] == "clip.mp4 (normalize, lossy=yes)"
    assert txt_sections["translated_from"] == ""
    assert txt_sections["summary"] == "Real summary."
    assert txt_sections["transcript"] == "Real transcript."


def test_translate_to_suppresses_stale_sibling_sidecars_on_disk(
    tmp_path: Path, monkeypatch
) -> None:
    from app.cli.commands import distill as distill_cmd
    from app.cli.output import ArcaneConsole
    from app.core.local_ai_config import resolve_local_ai_prefs
    from app.core.local_ai_pipeline import LocalAiResult

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / ".env").write_text("")
    (cfg_dir / "config.toml").write_text(
        '[download]\ninfo_file = true\ninfo_file_format = "md"\n'
    )
    cfg = ConfigManager(env_path=str(cfg_dir / ".env"))
    media = tmp_path / "jp_clip.flac"
    media.write_bytes(b"flac")
    # Pre-existing stale sidecars on disk must NOT be listed or added when translated.
    for ext in (".srt", ".vtt", ".speaker-timeline.json"):
        (tmp_path / f"jp_clip{ext}").write_text("stale")

    prefs = resolve_local_ai_prefs(
        auto_transcribe=True,
        auto_summarize=False,
        stt_model="nemotron-3.5-transcribe-30b",
        translate_to="en",
    )
    monkeypatch.setattr(
        "app.core.local_ai_pipeline.run_local_ai",
        lambda *_a, **_kw: LocalAiResult(
            transcript="English translation.",
            translated_from="ja",
        ),
    )
    written: set[Path] = set()
    comp = distill_cmd._run_local_ai_with_companions(
        console=ArcaneConsole(arcane_terms=False, plain=True),
        config=cfg,
        file_path=str(media),
        source_value="https://example.invalid/jp",
        metadata={"title": "JP Clip"},
        cloud_object_url=None,
        prefs=prefs,
        resume_mode="fresh",
        existing_sections={},
        companion_extra={},
        written_this_run=written,
    )
    assert comp is not None and comp.is_file()
    body = comp.read_text(encoding="utf-8")
    assert "## Sidecars" not in body
    assert "jp_clip.srt" not in body
    assert "jp_clip.vtt" not in body
    assert "jp_clip.speaker-timeline.json" not in body


def test_multiformat_url_run_preserves_local_ai_sections_in_companion(
    tmp_path: Path, monkeypatch
) -> None:
    from typer.testing import CliRunner

    from app.cli.app import app
    from app.core.downloader import MediaDownloader
    from app.core.local_ai_pipeline import LocalAiResult

    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    cfg_dir.mkdir()
    out_dir.mkdir()
    (cfg_dir / ".env").write_text("")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\n'
        "[ui]\nauto_open = false\n"
        '[download]\ninfo_file = true\ninfo_file_format = "md"\n'
        '[media.audio]\nenabled_formats = ["flac"]\n'
        '[media.video]\nenabled = true\nformat = "mp4"\n'
        "[local_ai]\nauto_transcribe = true\nauto_summarize = true\n"
    )
    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("app.cli.commands.distill.media_deps_ok", lambda: True)
    monkeypatch.setattr(
        "app.cli.commands.distill.enrich_sealed_metadata", lambda *_a, **_kw: True
    )
    monkeypatch.setattr(
        MediaDownloader,
        "extract_metadata",
        lambda self, _u: {"title": "Multi Talk", "channel": "Ch", "duration": 2},
    )

    def fake_download(self, _u: str, base_path: str, **kw):
        ext = ".mp4" if kw.get("video_format") else ".flac"
        target = Path(base_path).with_suffix(ext)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"media")
        return True, str(target), None

    def fake_local_ai(media_path, **kw):
        p = Path(media_path)
        srt = p.with_suffix(".srt")
        vtt = p.with_suffix(".vtt")
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
        vtt.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n")
        return LocalAiResult(
            transcript="Kept transcript.",
            summary="Kept summary.",
            srt_path=srt,
            vtt_path=vtt,
        )

    monkeypatch.setattr(MediaDownloader, "download", fake_download)
    monkeypatch.setattr("app.core.local_ai_pipeline.run_local_ai", fake_local_ai)

    res = CliRunner().invoke(
        app, ["--plain", "--video", "--transcribe", "https://example.invalid/multi"]
    )
    assert res.exit_code == 0, res.stdout
    comp = next(out_dir.rglob("*.info.md"))
    body = comp.read_text(encoding="utf-8")
    assert "# Summary" in body and "Kept summary." in body
    assert "# Transcript" in body and "Kept transcript." in body
    assert "## Sidecars" in body
    assert "Multi_Talk.srt" in body or ".srt" in body


def test_info_txt_cli_resume_preserves_video_output(
    tmp_path: Path, monkeypatch
) -> None:
    from typer.testing import CliRunner

    from app.cli.app import app
    from app.core.local_ai_pipeline import LocalAiResult

    cfg_dir = tmp_path / "cfg"
    out_dir = tmp_path / "out"
    cfg_dir.mkdir()
    out_dir.mkdir()
    (cfg_dir / ".env").write_text("")
    (cfg_dir / "config.toml").write_text(
        f'[paths]\noutput_dir = "{out_dir.as_posix()}"\n'
        "[ui]\nauto_open = false\n"
        '[download]\ninfo_file = true\ninfo_file_format = "txt"\n'
        "[local_ai]\nauto_transcribe = true\nauto_summarize = true\n"
    )
    from app.utils.file_utils import get_download_path

    src = tmp_path / "lecture.mp4"
    src.write_bytes(b"video-src")
    titled = get_download_path(out_dir, "lecture")
    titled.mkdir(parents=True, exist_ok=True)
    sealed_audio = titled / "lecture.flac"
    sealed_audio.write_bytes(b"flac")
    comp = titled / "lecture.info.txt"
    comp.write_text(
        "Title: lecture\n"
        "Video Output: lecture.mp4 (remux, lossy=no)\n"
        "Transcript:\nExisting transcript.\n",
        encoding="utf-8",
    )
    (titled / "lecture.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    (titled / "lecture.vtt").write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n")

    from app.core.local_media import LocalMediaProbe

    monkeypatch.setenv("ALCHEMUX_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("app.cli.commands.distill.media_deps_ok", lambda: True)
    monkeypatch.setattr(
        "app.core.local_media.probe_local_media",
        lambda *_a, **_kw: LocalMediaProbe(
            source_path=src,
            title="lecture",
            duration=1.0,
            chapters=[],
            audio_streams=[{"index": 1, "codec_name": "aac"}],
            video_streams=[{"index": 0, "codec_name": "h264"}],
            audio_stream_index=0,
            selected_audio_stream={"index": 1, "codec_name": "aac"},
            audio_start_offset=0.0,
            source_sha256="abc123",
        ),
    )
    monkeypatch.setattr(
        "app.core.local_ai_pipeline.run_local_ai",
        lambda *_a, **_kw: LocalAiResult(
            transcript="Existing transcript.",
            summary="Resumed summary.",
        ),
    )

    res = CliRunner().invoke(app, ["--plain", "--transcribe", str(src)])
    assert res.exit_code == 0, res.stdout
    body = comp.read_text(encoding="utf-8")
    assert "Video Output: lecture.mp4 (remux, lossy=no)" in body
    assert "Resumed summary." in body
