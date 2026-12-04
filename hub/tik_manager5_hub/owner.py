"""Keeping the hub in front of the DCC that opened it.

The DCC host reports its main window's native handle (``dcc.window_handle``: a Windows
HWND, or an X11 window id). On Windows the hub becomes an *owned* window of it, the same
relation a DCC's own dialogs have: always above the DCC, minimised with it, never behind it.
Elsewhere Qt makes the DCC's window the hub's transient parent, which X11 window managers
honour the same way. macOS gives no such relation across processes; there the hub is a
normal window that the shelf button raises.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtWidgets import QWidget

__all__ = ["clear_owner", "owner_geometry", "place_over", "set_owner"]

_GWLP_HWNDPARENT = -8
_GA_ROOT = 2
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


def owner_geometry(owner: int | None) -> QRect | None:
    """Where the native window ``owner`` is on the desktop, in Qt's coordinates; None when
    it can't be told (macOS, a closed window)."""
    if not owner or sys.platform == "darwin":
        return None
    try:
        foreign = QWindow.fromWinId(int(owner))
    except Exception:
        return None
    if foreign is None:
        return None
    rect = foreign.geometry()
    foreign.deleteLater()  # a foreign window is only wrapped: its native window stays
    return rect if rect.isValid() and not rect.isEmpty() else None


def place_over(widget: QWidget, owner: int | None) -> bool:
    """Centre ``widget`` on the window ``owner`` and fit it to that monitor, instead of
    where Qt puts a window that has no Qt parent on screen (the monitor under the mouse).
    True when it was placed."""
    rect = owner_geometry(owner)
    if rect is None:
        return False
    screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
    if screen is None:
        return False
    area = screen.availableGeometry()
    frame = widget.frameGeometry()
    extra_w = max(0, frame.width() - widget.width())
    extra_h = max(0, frame.height() - widget.height())
    width = min(widget.width(), area.width() - extra_w)
    height = min(widget.height(), area.height() - extra_h)
    if (width, height) != (widget.width(), widget.height()):
        widget.resize(width, height)
    x = rect.center().x() - (width + extra_w) // 2
    y = rect.center().y() - (height + extra_h) // 2
    x = max(area.left(), min(x, area.right() + 1 - width - extra_w))
    y = max(area.top(), min(y, area.bottom() + 1 - height - extra_h))
    widget.move(x, y)
    return True


def clear_owner(widget: QWidget) -> None:
    """Undo :func:`set_owner`: the hub stands on its own again (the DCC it launched has
    closed)."""
    if sys.platform == "win32":
        _set_owner_windows(int(widget.winId()), 0)
        return
    handle = widget.windowHandle()
    if handle is not None:
        handle.setTransientParent(None)
    widget._tik_owner_window = None


def _set_owner_windows(hwnd: int, owner: int) -> bool:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    if not hwnd:
        return False
    if owner:
        if not user32.IsWindow(owner):
            return False
        # Own by the DCC's top-level window: a handle inside it (Houdini's main window can
        # sit in a native frame) would leave the hub behind the frame.
        owner = user32.GetAncestor(owner, _GA_ROOT) or owner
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
