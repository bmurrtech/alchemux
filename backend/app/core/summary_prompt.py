"""Shipped and user-editable local summary prompt."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Union

PathLike = Union[str, Path]

PROMPT_FILENAME = "summary-prompt.md"


def shipped_summary_prompt_path() -> Path:
    """Packaged restoration source for the summary prompt."""
    return Path(__file__).resolve().parent.parent / "templates" / PROMPT_FILENAME


def shipped_summary_prompt() -> str:
    """Return the shipped summary prompt text."""
    return shipped_summary_prompt_path().read_text(encoding="utf-8")


def default_summary_prompt_path(config_dir: PathLike) -> Path:
    """Editable prompt path beside config.toml."""
    return Path(config_dir) / PROMPT_FILENAME


def resolve_summary_prompt_path(
    config_dir: PathLike, configured: str = ""
) -> Path:
    """Resolve the configured prompt path, or the default beside config."""
    raw = (configured or "").strip()
    if not raw:
        return default_summary_prompt_path(config_dir)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(config_dir) / path
    return path


def _read_nonempty(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return None
    return text


def load_summary_prompt(
    config_dir: PathLike, configured: str = ""
) -> str:
    """Load the user prompt, or the shipped prompt when that file is missing or empty."""
    text = _read_nonempty(resolve_summary_prompt_path(config_dir, configured))
    if text is not None:
        return text
    return shipped_summary_prompt()


def install_summary_prompt(config_dir: PathLike) -> Path:
    """Copy the shipped prompt beside config when the editable file is missing or empty."""
    dest = default_summary_prompt_path(config_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if _read_nonempty(dest) is None:
        dest.write_text(shipped_summary_prompt(), encoding="utf-8")
    return dest


def restore_summary_prompt(config: Any) -> Optional[Path]:
    """Restore the shipped prompt when the configured file is missing or empty.

    A non-empty file is left as edited. A missing configured path is reset to
    the default file beside config.toml.
    """
    config_dir = Path(config.toml_path).parent
    configured = ""
    getter = getattr(config, "get", None)
    if callable(getter):
        configured = str(getter("local_ai.summary_prompt_file") or "")
    current = resolve_summary_prompt_path(config_dir, configured)
    if _read_nonempty(current) is not None:
        return None
    dest = install_summary_prompt(config_dir)
    setter = getattr(config, "set", None)
    if configured.strip() and callable(setter):
        setter("local_ai.summary_prompt_file", "")
    return dest
