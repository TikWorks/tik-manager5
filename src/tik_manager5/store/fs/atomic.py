"""Atomic file operations that behave on local disks, SMB shares and Windows.

Three primitives:

``publish_exclusive(path, data)``
    Make ``path`` appear with its full content, or raise ``FileExistsError``.
    The data goes to a temp file in the same folder, is fsynced, and is then
    hard-linked to its final name. ``link`` fails if the name exists, so it is
    as exclusive as ``O_CREAT|O_EXCL`` (it is the classic lock-file technique
    for NFS, where O_EXCL used to be unreliable), and the final name never
    exists half-written. Filesystems without hard links (FAT, some SMB and
    sync setups) fall back to ``O_CREAT|O_EXCL`` plus write, which has a short
    window where readers can see an empty or truncated file; readers treat
    that as "not ready yet".

``replace(src, dst)``
    Atomically put ``src`` in place of ``dst``. On Windows this uses
    ``SetFileInformationByHandle(FileRenameInfoEx)`` with POSIX semantics, so a
    reader holding ``dst`` open (with ``FILE_SHARE_DELETE``) does not block the
    swap, and falls back to ``MoveFileExW``. On POSIX it is ``os.replace``
    followed by an fsync of the folder. Antivirus scanners, indexers and sync
    clients briefly hold files open on Windows, so sharing violations are
    retried with bounded exponential backoff and jitter, then surface as
    ``StoreBusy``.

``open_shared_read(path)``
    Open for reading without blocking writers. On Windows that needs
    ``CreateFileW`` with every share flag; Python's ``open`` omits
    ``FILE_SHARE_DELETE``, which would make a concurrent ``replace`` fail.

All Windows code is guarded by ``sys.platform`` so this module imports anywhere.
"""

from __future__ import annotations

import errno
import os
import random
import secrets
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO, TypeVar

from tik_manager5.core.errors import StoreBusy

__all__ = [
    "publish_exclusive",
    "write_temp",
    "write_all",
    "replace",
    "open_shared_read",
    "read_bytes_shared",
    "fsync_dir",
    "retry_busy",
    "is_transient",
]

WINDOWS = sys.platform == "win32"
_O_BINARY = getattr(os, "O_BINARY", 0)

T = TypeVar("T")

#: Windows error codes that mean "someone else has the file open right now".
_WIN_BUSY = frozenset({5, 32, 33})  # ACCESS_DENIED, SHARING_VIOLATION, LOCK_VIOLATION
_POSIX_BUSY = frozenset({errno.EBUSY, errno.ETXTBSY, errno.EAGAIN})


# --------------------------------------------------------------------------
# Backoff
# --------------------------------------------------------------------------
def is_transient(exc: BaseException) -> bool:
    """True for errors worth retrying: sharing violations and busy files.

    ``PermissionError`` is included on every platform because Windows reports
    sharing violations as it and SMB clients sometimes map them to EACCES. A
    genuine permission problem therefore costs one backoff budget before it
    surfaces as ``StoreBusy`` (with the original error chained).
    """
    if isinstance(exc, PermissionError):
        return True
    if not isinstance(exc, OSError):
        return False
    if getattr(exc, "winerror", None) in _WIN_BUSY:
        return True
    return exc.errno in _POSIX_BUSY


def retry_busy(
    fn: Callable[[], T],
    *,
    what: str = "file operation",
    budget: float = 5.0,
    base: float = 0.01,
    cap: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    rand: Callable[[], float] = random.random,
) -> T:
    """Call ``fn`` until it stops raising transient errors, for at most ``budget`` seconds.

    Delays grow as ``base * 2**attempt`` capped at ``cap``, with full jitter
    (a uniform delay between half and all of that). Raises ``StoreBusy`` once
    the budget is spent. Non-transient errors propagate immediately.
    """
    deadline = clock() + budget
    attempt = 0
    while True:
        try:
            return fn()
        except OSError as exc:
            if not is_transient(exc):
                raise
            # Capped exponent: a long budget must never overflow the float.
            delay = min(cap, base * (2 ** min(attempt, 30))) * (0.5 + rand() / 2)
            if clock() + delay > deadline:
                raise StoreBusy(f"{what} kept failing: {exc}") from exc
            sleep(delay)
            attempt += 1


# --------------------------------------------------------------------------
# Durability helpers
# --------------------------------------------------------------------------
def fsync_dir(path: str | os.PathLike[str]) -> None:
    """Flush a folder's entries so a rename or link survives a crash. No-op on Windows."""
    if WINDOWS:
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # some network filesystems refuse fsync on folders
    finally:
        os.close(fd)


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]
    os.fsync(fd)


def write_temp(folder: Path, stem: str, data: bytes) -> Path:
    """Write ``data`` to a fresh, fsynced temp file in ``folder`` and return its path.

    Temp names start with a dot and end in ``.tmp`` so every listing skips them.
    """
    while True:
        tmp = folder / f".{stem}.{secrets.token_hex(6)}.tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o644)
        except FileExistsError:  # pragma: no cover - 48 random bits
            continue
        break
    try:
        write_all(fd, data)
    except BaseException:
        os.close(fd)
        _unlink_quietly(tmp)
        raise
    os.close(fd)
    return tmp


def _unlink_quietly(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Exclusive publish
# --------------------------------------------------------------------------
def publish_exclusive(path: Path, data: bytes, *, use_link: bool = True) -> bool:
    """Create ``path`` holding ``data``; raise ``FileExistsError`` if it exists.

    Returns whether hard links worked, so the caller can stop trying them on a
    filesystem that lacks them. The caller creates ``path.parent``.
    """
    if use_link:
        tmp = write_temp(path.parent, path.name, data)
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise
        except (OSError, NotImplementedError):
            # EPERM on FAT/CIFS, ENOTSUP, Windows ERROR_INVALID_FUNCTION or
            # ERROR_NOT_SUPPORTED. A real permission problem shows up again
            # in the fallback below and propagates from there.
            use_link = False
        else:
            fsync_dir(path.parent)
            return True
        finally:
            _unlink_quietly(tmp)

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o644)
    try:
        write_all(fd, data)
    except BaseException:
        os.close(fd)
        # We created it, nobody else can own it: remove the partial file so a
        # retry does not collide with our own garbage.
        _unlink_quietly(path)
        raise
    os.close(fd)
    fsync_dir(path.parent)
    return False


# --------------------------------------------------------------------------
# Atomic replace
# --------------------------------------------------------------------------
def replace(src: Path, dst: Path, *, budget: float = 5.0) -> None:
    """Atomically replace ``dst`` with ``src``, retrying sharing violations, else StoreBusy."""
    retry_busy(lambda: _replace_once(src, dst), what=f"replacing {dst}", budget=budget)


def _replace_once(src: Path, dst: Path) -> None:
    if WINDOWS:
        _win_replace(str(src), str(dst))
    else:
        os.replace(src, dst)
        fsync_dir(Path(dst).parent)


# --------------------------------------------------------------------------
# Shared read
# --------------------------------------------------------------------------
def open_shared_read(path: str | os.PathLike[str]) -> BinaryIO:
    """Open ``path`` for binary reading without blocking renames or deletes by writers."""
    if WINDOWS:
        return _win_open_shared_read(os.fspath(path))
    return open(path, "rb")


def read_bytes_shared(path: str | os.PathLike[str]) -> bytes:
    with open_shared_read(path) as fh:
        return fh.read()


# --------------------------------------------------------------------------
# Windows implementation. Never executed on POSIX; imported lazily.
# --------------------------------------------------------------------------
if WINDOWS:  # pragma: no cover - exercised by the Windows CI job
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _GENERIC_READ = 0x80000000
    _DELETE = 0x00010000
    _SYNCHRONIZE = 0x00100000
    _FILE_SHARE_ALL = 0x1 | 0x2 | 0x4  # READ | WRITE | DELETE
    _OPEN_EXISTING = 3
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    _FILE_RENAME_INFO_EX = 22  # FILE_INFO_BY_HANDLE_CLASS.FileRenameInfoEx
    _FILE_RENAME_FLAG_REPLACE_IF_EXISTS = 0x1
    _FILE_RENAME_FLAG_POSIX_SEMANTICS = 0x2
    _MOVEFILE_REPLACE_EXISTING = 0x1
    _MOVEFILE_WRITE_THROUGH = 0x8

    # Errors meaning "this OS or filesystem does not do FileRenameInfoEx":
    # INVALID_FUNCTION, NOT_SUPPORTED, INVALID_PARAMETER (pre-1607 Windows,
    # FAT, many SMB servers).
    _RENAME_EX_UNSUPPORTED = frozenset({1, 50, 87})

    _CreateFileW = _kernel32.CreateFileW
    _CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _CreateFileW.restype = wintypes.HANDLE

    _CloseHandle = _kernel32.CloseHandle
    _CloseHandle.argtypes = [wintypes.HANDLE]
    _CloseHandle.restype = wintypes.BOOL

    _SetFileInformationByHandle = _kernel32.SetFileInformationByHandle
    _SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _SetFileInformationByHandle.restype = wintypes.BOOL

    _MoveFileExW = _kernel32.MoveFileExW
    _MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    _MoveFileExW.restype = wintypes.BOOL

    _rename_ex_supported = True

    def _win_error() -> OSError:
        # WinError maps codes to the right subclass: 2/3 -> FileNotFoundError,
        # 5/32 -> PermissionError. ``winerror`` is kept on the exception.
        return ctypes.WinError(ctypes.get_last_error())

    def _open_handle(path: str, access: int) -> int:
        handle = _CreateFileW(
            path, access, _FILE_SHARE_ALL, None, _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None
        )
        if handle is None or handle == _INVALID_HANDLE_VALUE:
            raise _win_error()
        return handle

    def _rename_info(target: str) -> ctypes.Structure:
        # FILE_RENAME_INFO: union{BOOLEAN ReplaceIfExists; DWORD Flags}, HANDLE
        # RootDirectory, DWORD FileNameLength (bytes, no terminator), WCHAR
        # FileName[]. ctypes adds the same padding as the C compiler.
        units = len(target.encode("utf-16-le")) // 2

        class FILE_RENAME_INFO(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("RootDirectory", wintypes.HANDLE),
                ("FileNameLength", wintypes.DWORD),
                ("FileName", wintypes.WCHAR * (units + 1)),
            ]

        info = FILE_RENAME_INFO()
        info.Flags = _FILE_RENAME_FLAG_REPLACE_IF_EXISTS | _FILE_RENAME_FLAG_POSIX_SEMANTICS
        info.RootDirectory = None
        info.FileNameLength = units * 2
        info.FileName = target
        return info

    def _win_replace(src: str, dst: str) -> None:
        global _rename_ex_supported
        dst = os.path.abspath(dst)  # the rename target must be a full path
        if _rename_ex_supported:
            handle = _open_handle(os.path.abspath(src), _DELETE | _SYNCHRONIZE)
            try:
                info = _rename_info(dst)
                ok = _SetFileInformationByHandle(
                    handle, _FILE_RENAME_INFO_EX, ctypes.byref(info), ctypes.sizeof(info)
                )
                err = 0 if ok else ctypes.get_last_error()
            finally:
                _CloseHandle(handle)
            if ok:
                return
            if err not in _RENAME_EX_UNSUPPORTED:
                raise ctypes.WinError(err)
            _rename_ex_supported = False  # remember for this process; use MoveFileExW
        flags = _MOVEFILE_REPLACE_EXISTING | _MOVEFILE_WRITE_THROUGH
        if not _MoveFileExW(src, dst, flags):
            raise _win_error()

    def _win_open_shared_read(path: str) -> BinaryIO:
        handle = _open_handle(path, _GENERIC_READ)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _CloseHandle(handle)
            raise
        # The fd now owns the handle; closing the file object closes both.
        return os.fdopen(fd, "rb")
