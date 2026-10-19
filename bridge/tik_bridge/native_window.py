"""The main window of a DCC that has no Qt (Cinema 4D, ZBrush), for the hub to be owned by.

``hub_attach.main_window_handle`` reads ``winId()`` from the handler's ``main_window()``;
a DCC with Qt gives its Qt main window, these give :func:`process_main_window`.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional, Tuple

__all__ = ["NativeWindow", "process_main_window"]


class NativeWindow:
    """A native window handle that answers ``winId()`` as a Qt window does."""

    def __init__(self, hwnd: int):
        self.hwnd = hwnd

    def winId(self):  # noqa: N802 - Qt's name, read by hub_attach.main_window_handle
        return int(self.hwnd)


def process_main_window(title_hint: str, pid: Optional[int] = None) -> Optional[NativeWindow]:
    """This process's main window on Windows: the largest visible top-level window that no
    other window owns, one whose title contains ``title_hint`` (any case) first. None
    elsewhere or when there is none. Safe off the DCC's main thread: it sends no window
    messages."""
    if not sys.platform.startswith("win"):
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    pid = os.getpid() if pid is None else pid
    hint = title_hint.lower()
    found: List[Tuple[bool, int, int]] = []

    def visit(hwnd, _param):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindow(hwnd, 4):  # GW_OWNER: a dialog or tool window
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        title = ctypes.create_unicode_buffer(256)
        # Never GetWindowTextW: on this process's own windows it sends WM_GETTEXT to their
        # thread, the DCC's main thread, which may be busy (ZBrush serving the hub).
        user32.InternalGetWindowText(hwnd, title, 256)
        area = (rect.right - rect.left) * (rect.bottom - rect.top)
        found.append((hint in title.value.lower(), area, int(hwnd)))
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows(callback, 0)
    return NativeWindow(max(found)[2]) if found else None
