"""Keeping the hub in front of the DCC it follows: the one that opened it, or one it launched.

The DCC host reports its main window's native handle (``dcc.window_handle``: a Windows
HWND, or an X11 window id). On Windows the hub becomes an *owned* window of it, the same
relation a DCC's own dialogs have: always above the DCC, minimised with it, never behind it.
Elsewhere Qt makes the DCC's window the hub's transient parent, which X11 window managers
honour the same way. macOS gives no such relation across processes; there the hub is a
normal window that the shelf button raises.
"""

from __future__ import annotations

import sys

from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QWidget

__all__ = ["clear_owner", "set_owner"]

_GWLP_HWNDPARENT = -8
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010


def set_owner(widget: QWidget, owner: int | None) -> bool:
    """Make the native window ``owner`` own ``widget``'s window. True when it worked."""
    if not owner:
        return False
    if sys.platform == "win32":
        return _set_owner_windows(int(widget.winId()), int(owner))
    if sys.platform == "darwin":
        return False
    try:
        foreign = QWindow.fromWinId(int(owner))
    except Exception:
        return False
    handle = widget.windowHandle()
    if foreign is None or handle is None:
        return False
    # Keep the foreign window alive as long as the hub's window.
    widget._tik_owner_window = foreign
    handle.setTransientParent(foreign)
    return True


def clear_owner(widget: QWidget) -> bool:
    """Let ``widget``'s window go: a free window again, as when the DCC that a hub launched
    closes (Windows has already dropped an owner that is gone; this also covers one still
    running). True when it worked."""
    if sys.platform == "win32":
        return _set_owner_windows(int(widget.winId()), 0)
    if sys.platform == "darwin":
        return False
    handle = widget.windowHandle()
    if handle is None:
        return False
    handle.setTransientParent(None)
    widget._tik_owner_window = None
    return True


def _set_owner_windows(hwnd: int, owner: int) -> bool:
    """``owner`` 0 makes ``hwnd`` an unowned window again."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    if not hwnd or (owner and not user32.IsWindow(owner)):
        return False
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        setter = user32.SetWindowLongPtrW
        setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        setter.restype = ctypes.c_ssize_t
    else:
        setter = user32.SetWindowLongW
        setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        setter.restype = ctypes.c_long
    ctypes.set_last_error(0)
    previous = setter(hwnd, _GWLP_HWNDPARENT, owner)
    if previous == 0 and ctypes.get_last_error() != 0:
        return False
    # A window that was already showing keeps its place in the z-order until something
    # moves it: 3ds Max, in front when the hub appears, would keep the hub hidden behind
    # it. Putting the hub on top makes Windows order it above its new owner from now on.
    user32.SetWindowPos.argtypes = (
        [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    )
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)
    return True
