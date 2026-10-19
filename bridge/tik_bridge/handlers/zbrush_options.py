"""ZBrush's export options window, answered so a Python export of Alembic or FBX finishes.

ZBrush 2027 exports these formats through a ZScript that asks for options in a separate
program, ``ZData/ZPlugs64/ExportImportData/ExportImport.exe``. On ``Tool:Export`` ZBrush
deletes the format's ``<FMT>_ExpSettings.dat``, writes ``lock.bin`` ("processing") in its
``ExportImport`` folder and starts the program, then waits for the lock to go. Its OK
deletes the lock and writes the settings; ZBrush then presses ``Zscript:Reload`` and
``Tool:Export`` itself and writes the file a moment after Python's press returns (which
raises "Unknown Script Error"). Nobody presses OK in a publish, and while ZBrush's Home
Page window is open ZBrush never starts the program at all, so the press would wait
forever.

So :func:`export` starts an answerer, this file run as a script in a Python of its own
(ZBrush runs no Python while it waits): it presses Return in the options window, starts
the program itself (as ZBrush does) when the lock waits with no window, and quits when the
lock is gone. Then :func:`export` waits for the file. Press ``Tool:Export`` once only: a
second press collides with ZBrush's own and writes an empty file.

Found on ZBrush 2027.0.1 (2026-10-19). Python 3.9 syntax; the answerer part imports only
the standard library, as it runs with ``-I``.
"""

from __future__ import annotations

import glob
import os
import subprocess
import sys
import time
from typing import Callable, List, Optional, Sequence

__all__ = ["FORMATS", "export", "options_folder"]

#: Per extension: the format's number in ZBrush's options program, its export ZScript (as
#: ZBrush itself names it, though the file on disk is "EXP_Alembic ABC_abc.zsc") and its
#: settings file.
FORMATS = {
    ".abc": ("13", "EXP_Alembic ZBC_abc.zsc", "ABC_ExpSettings.dat"),
    ".fbx": ("0", "EXP_FBX_fbx.zsc", "FBX_ExpSettings.dat"),
}
WINDOW_TITLE = "ExportImport Options"
#: How long a lock waits with no options window before the answerer starts the program.
LAUNCH_AFTER = 2.0
#: The most an export (answerer and file) may take.
EXPORT_SECONDS = 120.0
#: A written file counts as finished when its size holds this long.
SETTLE_SECONDS = 0.3
_NO_WINDOW = 0x08000000


def options_folder(executable: Optional[str] = None) -> Optional[str]:
    """``%APPDATA%/Maxon/Maxon ZBrush <version>_<id>/ExportImport`` of this ZBrush."""
    appdata = os.environ.get("APPDATA", "")
    install = os.path.basename(os.path.dirname(executable or sys.executable or ""))
    if not appdata or not install:
        return None
    found = [
        p
        for p in glob.glob(os.path.join(appdata, "Maxon", glob.escape(install) + "_*"))
        if os.path.isdir(p)
    ]
    if not found:
        return None
    return os.path.join(max(found, key=os.path.getmtime), "ExportImport")


def answer_command(ext: str, python: str, executable: Optional[str] = None) -> Optional[List[str]]:
    """The answerer's command line for an export to ``ext``, or None when ZBrush exports
    that format without options (OBJ) or its options program is missing."""
    found = FORMATS.get(ext.lower())
    folder = options_folder(executable)
    if found is None or folder is None:
        return None
    index, script, settings = found
    data = os.path.join(os.path.dirname(executable or sys.executable), "ZData")
    program = os.path.join(data, "ZPlugs64", "ExportImportData", "ExportImport.exe")
    if not os.path.isfile(program):
        return None
    # The program reads forward slashes, as ZBrush passes them.
    args = [
        os.path.join(folder, "style.zxt"),
        index,
        "0",
        os.path.join(data, "3DFileFormats", script),
        os.path.join(folder, settings),
    ]
    return [python, "-I", os.path.abspath(__file__), folder, program] + [
        a.replace("\\", "/") for a in args
    ]


def _answerer_python() -> Optional[str]:
    """A Python for the answerer (any 3.x: it needs only the standard library)."""
    from tik_bridge.session import find_hub_python

    home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
    python = find_hub_python(os.path.abspath(home))
    # pythonw: a venv's python.exe starts the base Python with a console of its own
    quiet = os.path.join(os.path.dirname(python or ""), "pythonw.exe")
    return quiet if python and os.path.isfile(quiet) else python


def export(
    abs_path: str,
    press: Callable[[], None],
    start: Optional[Callable[[List[str]], object]] = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Export with ``press`` (``Tool:Export`` with the file name set) and answer ZBrush's
    options window; ``abs_path`` once ZBrush has finished writing it."""
    asks = os.path.splitext(abs_path)[1].lower() in FORMATS
    answerer = None
    if asks and sys.platform.startswith("win") or start is not None:
        python = _answerer_python()
        command = answer_command(os.path.splitext(abs_path)[1], python) if python else None
        if command:
            answerer = (start or _start)(command)
    try:
        try:
            press()
            error = None
        except (ValueError, SystemError) as exc:  # ZBrush's own second export ends the press
            error = exc
        if (asks or error is not None) and not _finished(abs_path, clock, sleep) and error:
            cause = error.__cause__ or error
            raise RuntimeError("ZBrush: %s" % (str(cause) or type(cause).__name__)) from error
    finally:
        stop = getattr(answerer, "kill", None)
        if stop is not None and answerer.poll() is None:
            stop()
    return abs_path


def _start(command: List[str]):
    from tik_bridge.session import hub_environment

    return subprocess.Popen(
        command,
        env=hub_environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
    )


def _finished(path: str, clock, sleep, most: float = EXPORT_SECONDS) -> bool:
    """True once ``path`` exists and its size holds for :data:`SETTLE_SECONDS`."""
    end = clock() + most
    size, since = -1, clock()
    while clock() < end:
        now = os.path.getsize(path) if os.path.isfile(path) else -1
        if now != size:
            size, since = now, clock()
        elif size > 0 and clock() - since >= SETTLE_SECONDS:
            return True
        sleep(0.05)
    return size > 0


# -- the answerer (its own Python) ---------------------------------------------------------


def _options_windows() -> List[int]:  # pragma: no cover - Windows only
    """The visible "ExportImport Options" windows of ExportImport.exe."""
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    found: List[int] = []

    def program_of(pid: int) -> str:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            name = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
            return os.path.basename(name.value).lower()
        finally:
            kernel32.CloseHandle(handle)

    def visit(hwnd, _param):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        user32.InternalGetWindowText(hwnd, title, 256)
        if title.value == WINDOW_TITLE:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if program_of(pid.value) == "exportimport.exe":
                found.append(int(hwnd))
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit), 0)
    return found


def _press_return(hwnd: int) -> None:  # pragma: no cover - Windows only
    import ctypes

    post = ctypes.windll.user32.PostMessageW
    post(hwnd, 0x0100, 0x0D, 0x001C0001)  # WM_KEYDOWN VK_RETURN
    post(hwnd, 0x0101, 0x0D, 0xC01C0001)  # WM_KEYUP


def _locked(folder: str) -> bool:
    try:
        with open(os.path.join(folder, "lock.bin"), "rb") as stream:
            return stream.read(10) == b"processing"
    except OSError:
        return False


def answer(
    folder: str,
    program: Sequence[str],
    windows: Callable[[], List[int]] = _options_windows,
    press_return: Callable[[int], None] = _press_return,
    launch: Callable[[Sequence[str], str], object] = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    most: float = EXPORT_SECONDS,
) -> int:
    """Answer one export: Return in each options window; the program started when the
    lock waits :data:`LAUNCH_AFTER` with no window; 0 once the lock is gone, 1 if the
    export never asked within ``most``."""
    launch = launch or (lambda cmd, cwd: subprocess.Popen(list(cmd), cwd=cwd))
    end = clock() + most
    locked_at = None
    answered = launched = False
    while clock() < end:
        for hwnd in windows():
            press_return(hwnd)
            answered = True  # its window means ZBrush has locked, even if unseen
            locked_at = clock() if locked_at is None else locked_at
        if _locked(folder):
            locked_at = clock() if locked_at is None else locked_at
            if not (answered or launched) and clock() - locked_at >= LAUNCH_AFTER:
                launch(program, folder)
                launched = True
        elif locked_at is not None:
            return 0
        sleep(0.02)
    return 1


if __name__ == "__main__":  # pragma: no cover - run by export()
    sys.exit(answer(sys.argv[1], sys.argv[2:]))
