"""Best-effort model/runtime downloads with retry, progress, checksum, and concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, Union

PathLike = Union[str, Path]
ProgressCb = Callable[[int, Optional[int]], None]
FetchFn = Callable[[str, Path, Optional[ProgressCb]], None]


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject any HTTP redirect downgrade away from HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not str(newurl).lower().startswith("https://"):
            raise ValueError(f"Refusing non-HTTPS redirect target: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_fetch(url: str, target: Path, progress: Optional[ProgressCb]) -> None:
    if not url.lower().startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS download URL: {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "alchemux"})
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
    try:
        with opener.open(request, timeout=60) as response:
            final_url = str(response.geturl() or "")
            if final_url and not final_url.lower().startswith("https://"):
                raise ValueError(f"Refusing non-HTTPS final URL: {final_url}")
            total_raw = response.headers.get("Content-Length")
            total = int(total_raw) if total_raw and total_raw.isdigit() else None
            done = 0
            with tmp.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        tmp.replace(target)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(
    url: str,
    dest: PathLike,
    *,
    expected_sha256: str = "",
    retries: int = 2,
    progress: Optional[ProgressCb] = None,
    fetch: Optional[FetchFn] = None,
) -> Path:
    """Download ``url`` to ``dest`` atomically with retry and SHA-256 verification."""
    target = Path(dest)
    fetcher = fetch or _default_fetch
    last_error: Optional[Exception] = None
    attempts = max(1, retries)
    for _ in range(attempts):
        try:
            if target.exists():
                target.unlink()
            fetcher(url, target, progress)
            if expected_sha256 and _sha256(target) != expected_sha256.lower():
                raise ValueError("checksum mismatch")
            return target
        except Exception as exc:
            last_error = exc
            if target.exists():
                try:
                    target.unlink()
                except OSError:
                    pass
    raise RuntimeError(f"download failed: {target.name}: {last_error}")


def download_many(
    items: Sequence[dict[str, Any]],
    *,
    retries: int = 2,
    max_workers: int = 2,
    fetch: Optional[FetchFn] = None,
) -> list[Path]:
    """Download multiple files concurrently when more than one item is requested."""
    if not items:
        return []
    if len(items) == 1:
        item = items[0]
        return [
            download_file(
                str(item["url"]),
                item["dest"],
                expected_sha256=str(item.get("sha256") or ""),
                retries=retries,
                progress=item.get("progress"),
                fetch=fetch,
            )
        ]

    results: list[Optional[Path]] = [None] * len(items)
    workers = max(1, min(max_workers, len(items)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(
                download_file,
                str(item["url"]),
                item["dest"],
                expected_sha256=str(item.get("sha256") or ""),
                retries=retries,
                progress=item.get("progress"),
                fetch=fetch,
            ): idx
            for idx, item in enumerate(items)
        }
        for future in as_completed(future_map):
            idx = future_map[future]
            results[idx] = future.result()
    return [p for p in results if p is not None]
