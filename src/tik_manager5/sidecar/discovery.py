"""The discovery file: how the hub and DCC panels find a running sidecar.

``sidecar.json`` holds ``{pid, port, token, started_at, version, protocol_version}``
and lives in a per-user runtime directory only its owner can read:

- POSIX: ``$XDG_RUNTIME_DIR/tik`` when ``XDG_RUNTIME_DIR`` is set, else the user's
  cache folder: ``~/Library/Caches/Tik/run`` on macOS, ``$XDG_CACHE_HOME/tik/run``
  (default ``~/.cache/tik/run``) elsewhere. Never under ``~/.tik``: a ``.tik`` folder
  marks a project, and the home folder is not one. The directory is ``0700`` and the
  file ``0600``.
- Windows: ``%LOCALAPPDATA%\\Tik\\run`` (the user profile's ACL already limits it
  to the user).

The file is written atomically (temp file then rename) so a reader never sees
half of it, and removed on shutdown only if it still names this process.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import sys
from pathlib import Path
from typing import Any

__all__ = [
    "DISCOVERY_NAME",
    "default_runtime_dir",
    "discovery_path",
    "ensure_private_dir",
    "pid_alive",
    "write_discovery",
    "read_discovery",
    "remove_discovery",
]

DISCOVERY_NAME = "sidecar.json"

_IS_WINDOWS = sys.platform == "win32"


def default_runtime_dir() -> Path:
    if _IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Tik" / "run"
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg and os.path.isabs(xdg) and os.path.isdir(xdg):
        return Path(xdg) / "tik"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "Tik" / "run"
    cache = os.environ.get("XDG_CACHE_HOME")
    base = Path(cache) if cache and os.path.isabs(cache) else Path.home() / ".cache"
    return base / "tik" / "run"


def discovery_path(runtime_dir: str | os.PathLike[str] | None = None) -> Path:
    return Path(runtime_dir or default_runtime_dir()) / DISCOVERY_NAME


def ensure_private_dir(path: Path) -> Path:
    """Create ``path`` (0700 on POSIX) and refuse one that another user owns."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not _IS_WINDOWS:
        info = path.stat()
        if info.st_uid != os.getuid():
            raise PermissionError(f"runtime directory {path} is owned by another user")
        if stat.S_IMODE(info.st_mode) & 0o077:
            os.chmod(path, 0o700)
    return path


def write_discovery(runtime_dir: str | os.PathLike[str] | None, info: dict[str, Any]) -> Path:
    """Atomically write the discovery file with owner-only permissions. Returns its path."""
    directory = ensure_private_dir(Path(runtime_dir or default_runtime_dir()))
    target = directory / DISCOVERY_NAME
    tmp = directory / f".{DISCOVERY_NAME}.{secrets.token_hex(6)}.tmp"
    data = json.dumps(info, indent=2, sort_keys=True).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if not _IS_WINDOWS:
            os.chmod(tmp, 0o600)  # in case a umask widened nothing; never wider than 0600
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


def read_discovery(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Read a discovery file (default: the per-user one). Raises ``FileNotFoundError``."""
    target = Path(path) if path is not None else discovery_path()
    if target.is_dir():
        target = target / DISCOVERY_NAME
    with open(target, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not {"port", "token"} <= set(data):
        raise ValueError(f"{target} is not a sidecar discovery file")
    return data


def remove_discovery(path: Path, token: str) -> bool:
    """Remove the file if it still carries ``token`` (a newer sidecar may have replaced it)."""
    try:
        current = read_discovery(path)
    except (OSError, ValueError):
        return False
    if current.get("token") != token:
        return False
    try:
        os.unlink(path)
    except FileNotFoundError:
        return False
    return True


def pid_alive(pid: int) -> bool:
    """Whether process ``pid`` still runs on this machine. Unknown (a permission error)
    counts as alive: only a process known to be gone is treated as gone."""
    if pid <= 0:
        return False
    if _IS_WINDOWS:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return kernel32.GetLastError() == 5  # ERROR_ACCESS_DENIED: it exists
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True
