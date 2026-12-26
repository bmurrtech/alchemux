"""Cancel-safe subprocess execution with child process-tree cleanup."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
from typing import Optional

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_PROCS: set[subprocess.Popen] = set()


def _register_proc(proc: subprocess.Popen) -> None:
    with _ACTIVE_LOCK:
        _ACTIVE_PROCS.add(proc)


def _unregister_proc(proc: subprocess.Popen) -> None:
    with _ACTIVE_LOCK:
        _ACTIVE_PROCS.discard(proc)


def terminate_process_tree(
    proc: subprocess.Popen, *, grace_sec: float = 2.0
) -> None:
    """Terminate a subprocess and its process group/children, escalating to kill."""
    if proc.poll() is not None:
        return
    if os.name != "nt":
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                return
        try:
            proc.wait(timeout=grace_sec)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                return
        try:
            proc.wait(timeout=grace_sec)
        except subprocess.TimeoutExpired:
            pass
    else:
        taskkill_ok = False
        try:
            res = subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                check=False,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=5,
            )
            taskkill_ok = res.returncode == 0
        except Exception:
            taskkill_ok = False
        if taskkill_ok:
            try:
                proc.wait(timeout=grace_sec)
                return
            except subprocess.TimeoutExpired:
                pass
        try:
            proc.terminate()
        except OSError:
            return
        try:
            proc.wait(timeout=grace_sec)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            proc.kill()
        except OSError:
            return
        try:
            proc.wait(timeout=grace_sec)
        except subprocess.TimeoutExpired:
            pass


def terminate_all_active_processes(*, grace_sec: float = 2.0) -> None:
    """Kill all currently tracked child processes (used on Ctrl+C cancel)."""
    with _ACTIVE_LOCK:
        procs = list(_ACTIVE_PROCS)
    for proc in procs:
        terminate_process_tree(proc, grace_sec=grace_sec)


def run_cancellable(
    args: list[str],
    *,
    cwd: Optional[str] = None,
    timeout: Optional[float] = None,
    text: bool = True,
    check: bool = False,
) -> subprocess.CompletedProcess:
    """Run an argument-list subprocess with process-group cleanup on cancel/timeout."""
    popen_kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": text,
        "cwd": cwd,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    else:
        create_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if create_group:
            popen_kwargs["creationflags"] = create_group

    proc = subprocess.Popen(args, **popen_kwargs)
    _register_proc(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_process_tree(proc)
        try:
            proc.communicate(timeout=1.0)
        except Exception:
            pass
        raise
    except KeyboardInterrupt:
        terminate_process_tree(proc)
        try:
            proc.communicate(timeout=1.0)
        except Exception:
            pass
        raise
    finally:
        _unregister_proc(proc)

    result = subprocess.CompletedProcess(
        args=args,
        returncode=proc.returncode,
        stdout=stdout,
        stderr=stderr,
    )
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode,
            args,
            output=stdout,
            stderr=stderr,
        )
    return result
