"""Known-issue repeat-state behavior for debug CTAs.

Seams under test:
- emit_fracture repeat window
- corrupt or missing state treated as a first hit
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.core.fracture_runtime import (  # noqa: E402
    REPEAT_STATE_NAME,
    clear_repeat_state,
    emit_fracture,
    read_repeat_state,
)


def test_first_known_issue_hit_prints_workaround_without_debug_cta(
    tmp_path: Path, capsys
) -> None:
    exit_code = emit_fracture(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code="E-KI-HTTP-403",
        discriminator="http_403",
        work_dir=tmp_path,
    )
    captured = capsys.readouterr()
    assert exit_code == 6
    assert "workaround:" in captured.err
    assert "Run alchemux debug" not in captured.err


def test_second_hit_within_window_reprints_repeat_hint(
    tmp_path: Path, capsys
) -> None:
    kwargs = dict(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code="E-KI-HTTP-403",
        discriminator="http_403",
        work_dir=tmp_path,
    )
    emit_fracture(**kwargs)
    capsys.readouterr()
    emit_fracture(**kwargs)
    captured = capsys.readouterr()
    assert "This happened before." in captured.err


def test_version_change_resets_repeat_count(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    versions = {"value": ("0.1.7", "2026.10.26")}

    def fake_versions() -> tuple[str, str]:
        return versions["value"]

    monkeypatch.setattr(
        "app.core.fracture_runtime._versions", fake_versions
    )
    kwargs = dict(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code="E-KI-HTTP-403",
        discriminator="http_403",
        work_dir=tmp_path,
    )
    emit_fracture(**kwargs)
    emit_fracture(**kwargs)
    capsys.readouterr()
    versions["value"] = ("0.1.8", "2026.10.26")
    emit_fracture(**kwargs)
    captured = capsys.readouterr()
    assert "This happened before." not in captured.err
    state = read_repeat_state(tmp_path)
    assert state is not None
    assert state["count"] == 1


def test_ttl_expiry_treats_next_hit_as_fresh(tmp_path: Path, capsys) -> None:
    emit_fracture(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code="E-KI-HTTP-403",
        discriminator="http_403",
        work_dir=tmp_path,
    )
    path = tmp_path / "debug" / REPEAT_STATE_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data["timestamp"] = int(time.time()) - (25 * 60 * 60)
    path.write_text(json.dumps(data), encoding="utf-8")
    capsys.readouterr()
    emit_fracture(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code="E-KI-HTTP-403",
        discriminator="http_403",
        work_dir=tmp_path,
    )
    captured = capsys.readouterr()
    assert "This happened before." not in captured.err


def test_success_clears_repeat_state(tmp_path: Path) -> None:
    emit_fracture(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code="E-KI-HTTP-403",
        discriminator="http_403",
        work_dir=tmp_path,
    )
    clear_repeat_state(tmp_path)
    assert read_repeat_state(tmp_path) is None


def test_corrupt_repeat_state_behaves_like_first_hit(
    tmp_path: Path, capsys
) -> None:
    folder = tmp_path / "debug"
    folder.mkdir()
    (folder / REPEAT_STATE_NAME).write_text("{not-json", encoding="utf-8")
    exit_code = emit_fracture(
        stage="distill",
        message="HTTP Error 403: Forbidden",
        code="E-KI-HTTP-403",
        discriminator="http_403",
        work_dir=tmp_path,
    )
    captured = capsys.readouterr()
    assert exit_code == 6
    assert "This happened before." not in captured.err
    assert "Run alchemux debug" not in captured.err


def test_environment_limits_never_print_debug_cta(
    tmp_path: Path, capsys
) -> None:
    for code in ("E-USE-NO-TTY", "E-ENV-CLIPBOARD"):
        emit_fracture(
            stage="scribe",
            message=code,
            code=code,
            work_dir=tmp_path,
        )
        emit_fracture(
            stage="scribe",
            message=code,
            code=code,
            work_dir=tmp_path,
        )
    captured = capsys.readouterr()
    assert "Run alchemux debug" not in captured.err
