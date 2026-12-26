"""Resolve local model files from a custom store or Alchemux's models store."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterable, Optional, Union

PathLike = Union[str, Path]


def sha256_file(path: PathLike) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _matches(
    path: Path,
    expected_size: int,
    expected_sha256: str,
    *,
    require_checksum: bool = False,
) -> bool:
    if not path.is_file():
        return False
    if expected_size and path.stat().st_size != expected_size:
        return False
    if expected_sha256:
        return sha256_file(path) == expected_sha256.lower()
    if require_checksum:
        return False
    return True


def _default_candidates(store_root: Path, filename: str) -> list[Path]:
    """Check models/<filename> when given app root, or <filename> when given models dir."""
    if store_root.name == "models":
        return [store_root / filename]
    return [store_root / "models" / filename, store_root / filename]


def resolve_model_file(
    *,
    filename: str,
    expected_size: int,
    expected_sha256: str,
    cache_dir: Optional[PathLike] = None,
    models_dir: Optional[PathLike] = None,
    custom_store: Optional[PathLike] = None,
) -> Optional[Path]:
    """Return a matching model path from custom store or default models dir, else None.

    Custom store reuse requires filename + size + checksum match (when checksum is
    known in the registry, it must match; when custom_store points to a file, its
    basename must also match ``filename``).
    """
    if custom_store:
        store = Path(custom_store).expanduser()
        custom_candidates: list[Path] = []
        if store.is_file():
            if store.name == filename:
                custom_candidates.append(store)
        elif store.is_dir():
            custom_candidates.append(store / filename)
        # Custom store reuse requires filename + positive byte size + verified SHA-256.
        if expected_size > 0 and expected_sha256:
            for candidate in custom_candidates:
                if _matches(
                    candidate,
                    expected_size,
                    expected_sha256,
                    require_checksum=True,
                ):
                    return candidate

    root = Path(
        models_dir if models_dir is not None else (cache_dir or "")
    ).expanduser()
    if str(root):
        for candidate in _default_candidates(root, filename):
            if _matches(candidate, expected_size, expected_sha256):
                return candidate
    return None


def find_unused_models(
    models_dir: PathLike,
    *,
    active_filenames: Iterable[str],
) -> list[Path]:
    """Return sorted unused weight files inside Alchemux's own models directory.

    Ignores hidden files, incomplete ``.part`` downloads, subdirectories, and the
    currently selected model filenames. Never inspects custom external stores or
    sibling ``runtimes/``.
    """
    root = Path(models_dir).expanduser()
    if not root.is_dir():
        return []
    keep = {name.strip() for name in active_filenames if name and name.strip()}
    unused: list[Path] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file() or entry.is_symlink():
            continue
        if entry.name.startswith(".") or entry.name.endswith(".part"):
            continue
        if entry.name in keep:
            continue
        unused.append(entry)
    return unused


def purge_unused_models(
    paths: Iterable[PathLike],
    *,
    allowed_root: PathLike,
) -> tuple[list[Path], int]:
    """Delete unused model files strictly contained inside ``allowed_root``.

    Returns ``(deleted_paths, bytes_reclaimed)``. Refuses to delete anything
    outside ``allowed_root`` (defense-in-depth against touching external stores
    or runtimes).
    """
    root_resolved = Path(allowed_root).expanduser().resolve()
    deleted: list[Path] = []
    reclaimed = 0
    for raw in paths:
        candidate = Path(raw).expanduser()
        if candidate.is_symlink() or not candidate.is_file():
            continue
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root_resolved)
        except ValueError:
            continue
        if resolved.parent != root_resolved:
            continue
        try:
            size = resolved.stat().st_size
            resolved.unlink()
            deleted.append(candidate)
            reclaimed += size
        except OSError:
            continue
    return deleted, reclaimed
