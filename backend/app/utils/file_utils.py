"""
File management utilities for save path, directory creation, and file organization.
"""

import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Tuple

from app.core.logger import setup_logger

logger = setup_logger(__name__)


ALCHEMUX_MEDIA_DIR = "alchemux"
ALCHEMUX_WORK_DIR = ".temp"
_LEGACY_TEMP_DIRS = frozenset({"./tmp", "./temp", "tmp", "temp", ".tmp"})


def ensure_directory(path: str) -> Path:
    """
    Ensure directory exists, creating it if necessary.

    Args:
        path: Directory path (can be relative or absolute)

    Returns:
        Path object for the directory
    """
    path_obj = Path(path).expanduser().resolve()
    path_obj.mkdir(parents=True, exist_ok=True)
    logger.debug(f"Ensured directory exists: {path_obj}")
    return path_obj


def get_download_path(base_path: str, filename: str) -> Path:
    """
    Get full download path under a single alchemux folder at the chosen output dir.

    If the chosen path is already named alchemux, files stay in that folder.
    """
    base = ensure_directory(base_path)
    folder = (
        base if base.name.lower() == ALCHEMUX_MEDIA_DIR else base / ALCHEMUX_MEDIA_DIR
    )
    ensure_directory(str(folder))

    file_path = folder / filename
    logger.debug(f"Download path: {file_path}")
    return file_path


def resolve_work_dir(config) -> Path:
    """
    Hidden work directory for yt-dlp staging and future local debug artifacts.

    Persistent configs default to <config-dir>/.temp. Legacy ./tmp and ./temp
    values resolve to that hidden default so media folders stay clean.
    """
    raw = config.get("paths.temp_dir") or config.get("TEMP_PATH") or ""
    text = str(raw).strip()
    env_path = getattr(config, "env_path", None)
    env_ok = env_path is not None and Path(env_path) != Path(os.devnull)

    if text and text not in _LEGACY_TEMP_DIRS:
        path = Path(text).expanduser()
        if not path.is_absolute():
            base = Path(env_path).parent if env_ok else Path.cwd()
            path = base / path
        return ensure_directory(str(path))

    if env_ok:
        return ensure_directory(str(Path(env_path).parent / ALCHEMUX_WORK_DIR))

    output_dir = config.get("paths.output_dir") or config.get("DOWNLOAD_PATH")
    if output_dir:
        base = Path(output_dir).expanduser()
        folder = (
            base
            if base.name.lower() == ALCHEMUX_MEDIA_DIR
            else base / ALCHEMUX_MEDIA_DIR
        )
        return ensure_directory(str(folder / ALCHEMUX_WORK_DIR))

    return ensure_directory(str(Path.cwd() / ALCHEMUX_WORK_DIR))


def detect_source_type(url: str) -> str:
    """
    Detect media source type from URL.

    Args:
        url: Media URL

    Returns:
        Source type (youtube, facebook, soundcloud, etc.)
    """
    url_lower = url.lower()
    if any(d in url_lower for d in ["youtube.com", "youtu.be"]):
        return "youtube"
    if any(d in url_lower for d in ["facebook.com", "fb.watch", "m.facebook.com"]):
        return "facebook"
    if "soundcloud.com" in url_lower:
        return "soundcloud"
    if "spotify.com" in url_lower:
        return "spotify"
    if "podcasts.apple.com" in url_lower:
        return "apple_podcasts"
    return "unknown"


def sanitize_filename(filename: str, max_length: int = 200) -> str:
    """
    Sanitize filename for cross-platform compatibility.

    Args:
        filename: Original filename
        max_length: Maximum filename length

    Returns:
        Sanitized filename
    """
    import re

    # Remove or replace invalid characters
    filename = re.sub(r'[<>:"/\\|?*]', "_", filename)
    # Remove leading/trailing dots and spaces
    filename = filename.strip(". ")
    # Limit length
    if len(filename) > max_length:
        name, ext = os.path.splitext(filename)
        filename = name[: max_length - len(ext)] + ext

    logger.debug(f"Sanitized filename: {filename}")
    return filename


def find_ffmpeg_binary() -> Optional[Path]:
    """
    Find ffmpeg binary on system PATH only (no bundled ffmpeg).

    Returns:
        Path to ffmpeg binary, or None if not found
    """
    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        logger.debug(f"Found ffmpeg in PATH: {ffmpeg_path}")
        return Path(ffmpeg_path)
    logger.debug("ffmpeg not found on system PATH")
    return None


def find_ffprobe_binary() -> Optional[Path]:
    """
    Find ffprobe binary on system PATH only (no bundled ffprobe).

    Returns:
        Path to ffprobe binary, or None if not found
    """
    ffprobe_path = shutil.which("ffprobe")
    if ffprobe_path:
        logger.debug(f"Found ffprobe in PATH: {ffprobe_path}")
        return Path(ffprobe_path)
    logger.debug("ffprobe not found on system PATH")
    return None


def get_ffmpeg_location() -> Optional[str]:
    """
    Get ffmpeg location for yt-dlp: FFMPEG_PATH (if set) or system PATH only.

    Checks in order:
    1. FFMPEG_PATH (if FFMPEG_CUSTOM_PATH=true)
    2. System PATH

    Returns:
        Directory path containing ffmpeg/ffprobe, or None if not found
    """
    # Check if custom path is enabled
    custom_path_enabled = os.getenv("FFMPEG_CUSTOM_PATH", "false").lower() == "true"

    if custom_path_enabled:
        # Check for custom FFMPEG_PATH in environment
        ffmpeg_env = os.getenv("FFMPEG_PATH", "").strip()
        if ffmpeg_env:
            # If it's a file path, use its parent directory
            # If it's a directory, use it directly
            env_path = Path(ffmpeg_env)
            if env_path.is_file():
                logger.debug(f"Using FFMPEG_PATH from environment (file): {env_path}")
                return str(env_path.parent)
            elif env_path.is_dir():
                logger.debug(
                    f"Using FFMPEG_PATH from environment (directory): {env_path}"
                )
                return str(env_path)
            else:
                logger.warning(f"FFMPEG_PATH set but path not found: {ffmpeg_env}")
        else:
            logger.warning("FFMPEG_CUSTOM_PATH=true but FFMPEG_PATH is not set")

    # System PATH only
    ffmpeg_path = find_ffmpeg_binary()
    if ffmpeg_path:
        # Return the directory containing ffmpeg
        return str(ffmpeg_path.parent)
    return None


def _is_wsl() -> bool:
    """
    Detect if running in WSL (Windows Subsystem for Linux).

    Returns:
        True if running in WSL, False otherwise
    """
    try:
        # Check for WSL-specific environment variables
        if os.getenv("WSL_DISTRO_NAME") or os.getenv("WSL_INTEROP"):
            return True
        # Check /proc/version for Microsoft/WSL indicators
        if os.path.exists("/proc/version"):
            with open("/proc/version", "r") as f:
                version_info = f.read().lower()
                if "microsoft" in version_info or "wsl" in version_info:
                    return True
    except Exception:
        pass
    return False


def is_wsl() -> bool:
    """Public alias for WSL detection."""
    return _is_wsl()


def looks_like_windows_abs_path(path: str) -> bool:
    """True for paths like C:\\Users\\... or C:/Users/... (not valid as-is under WSL)."""
    s = (path or "").strip().strip('"').strip("'")
    if len(s) >= 3 and s[0].isalpha() and s[1] == ":" and s[2] in ("\\", "/"):
        return True
    return False


def validate_output_path(path: str) -> Tuple[bool, Optional[str]]:
    """
    Validate a user content / output directory path.

    Under WSL, rejects Windows-style absolute paths with a clear remediation hint.
    """
    if not path or not path.strip():
        return False, "Path cannot be empty"

    raw = path.strip()
    if is_wsl() and looks_like_windows_abs_path(raw):
        # Suggest /mnt/c/... form
        drive = raw[0].lower()
        rest = raw[2:].replace("\\", "/").lstrip("/")
        suggested = f"/mnt/{drive}/{rest}" if rest else f"/mnt/{drive}"
        return (
            False,
            "Windows paths cannot be used directly from WSL. "
            f"Use {suggested} or choose a Linux path.",
        )

    expanded = os.path.expanduser(raw)

    try:
        path_obj = Path(expanded)
        if path_obj.exists():
            if not os.access(path_obj, os.W_OK):
                return False, f"Path exists but is not writable: {expanded}"
        else:
            parent = path_obj.parent
            if parent.exists():
                if not os.access(parent, os.W_OK):
                    return (
                        False,
                        f"Parent directory exists but is not writable: {parent}",
                    )
    except Exception as e:
        return False, f"Invalid path: {e}"

    return True, None


def open_folder(folder_path: Path) -> bool:
    """
    Open a folder in the system's default file manager (platform-aware).

    Supports:
    - macOS: uses `open`
    - Windows: uses `explorer.exe`
    - WSL2: uses `explorer.exe` (Windows file manager)
    - Linux: uses `xdg-open` (requires xdg-utils package)

    Args:
        folder_path: Path to the folder to open

    Returns:
        True if folder was opened successfully, False otherwise
    """
    folder_str = str(folder_path.resolve())

    try:
        system = platform.system()

        # macOS
        if system == "Darwin":
            subprocess.run(["open", folder_str], check=False, timeout=5)
            logger.debug(f"Opened folder (macOS): {folder_str}")
            return True

        # Windows or WSL2
        if system == "Windows" or _is_wsl():
            # In WSL2, use explorer.exe with Windows path conversion
            if _is_wsl():
                # Convert WSL path to Windows path (e.g., /mnt/c/... -> C:\...)
                if folder_str.startswith("/mnt/"):
                    # Extract drive letter and path
                    parts = folder_str[5:].split("/", 1)
                    if len(parts) == 2:
                        drive_letter = parts[0].upper()
                        win_path = f"{drive_letter}:\\{parts[1].replace('/', '\\')}"
                        subprocess.run(
                            ["explorer.exe", win_path], check=False, timeout=5
                        )
                        logger.debug(f"Opened folder (WSL2): {win_path}")
                        return True
                # Fallback: try explorer.exe with WSL path (may not work)
                subprocess.run(["explorer.exe", folder_str], check=False, timeout=5)
                logger.debug(f"Opened folder (WSL2 fallback): {folder_str}")
                return True
            else:
                # Native Windows
                subprocess.run(["explorer", folder_str], check=False, timeout=5)
                logger.debug(f"Opened folder (Windows): {folder_str}")
                return True

        # Linux (native, not WSL)
        if system == "Linux":
            # Try xdg-open first
            xdg_open = shutil.which("xdg-open")
            if xdg_open:
                subprocess.run([xdg_open, folder_str], check=False, timeout=5)
                logger.debug(f"Opened folder (Linux xdg-open): {folder_str}")
                return True
            else:
                logger.warning(
                    "xdg-open not found. Install xdg-utils package for folder opening on Linux."
                )
                return False

        # Unknown platform
        logger.warning(f"Unsupported platform for folder opening: {system}")
        return False

    except subprocess.TimeoutExpired:
        logger.warning(f"Timeout opening folder: {folder_str}")
        return False
    except FileNotFoundError as e:
        logger.warning(f"Command not found for opening folder: {e}")
        return False
    except Exception as e:
        logger.warning(f"Could not open folder {folder_str}: {e}")
        return False
