"""Waking a DCC whose Python only runs while one of its buttons does (ZBrush).

ZBrush gives Python no time while it is idle: no timer, no idle callback, and the
sidecar's server thread never runs between button presses (found in ZBrush 2027.0.1).
It does run Python for a button's hotkey, and a hotkey posted to its main window from
another process fires even while ZBrush is in the background or minimised, without
taking the focus. So such a DCC writes ``wake_hotkey`` into its discovery file, binds
that hotkey to a button that serves the hub for as long as requests keep coming
(``tik_bridge.zbrush_setup.launch.serve_hub``), and the hub posts the hotkey while it
waits for an answer (:class:`Waker`).

ZBrush runs a hotkey only while it believes it is the active application: once the hub
has the focus it hands the key on to Windows (which beeps) until the artist clicks it.
So the hotkey goes after the messages Windows sends a window it activates
(:data:`_ACTIVATION`); the focus stays where it is (found in ZBrush 2027.0.1).

A posted hotkey is dropped while the artist holds the mouse button on the canvas or a
ZBrush dialog is open, and one press serves for a few seconds at most, so it is posted
again every :data:`REPOST_SECONDS` until the answer comes. Not more often: every press
left over once the answer came still runs the button briefly. Windows only: elsewhere
nothing is posted.

Standard library only (``ctypes``).
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from typing import Any

__all__ = ["REPOST_SECONDS", "Waker", "parse_hotkey", "post_hotkey", "wake_messages"]

#: How often the hotkey is posted again while a request waits for its answer.
REPOST_SECONDS = 1.0

_MODIFIERS = {"ALT": 0x12, "CTRL": 0x11}  # VK_MENU, VK_CONTROL
_WM_KEYDOWN, _WM_KEYUP, _WM_CHAR = 0x0100, 0x0101, 0x0102
_WM_SYSKEYDOWN, _WM_SYSKEYUP, _WM_SYSCHAR = 0x0104, 0x0105, 0x0106
#: WM_ACTIVATEAPP, WM_NCACTIVATE, WM_ACTIVATE (WA_ACTIVE), WM_SETFOCUS: what Windows sends
#: a window it activates, posted only, so nothing takes the focus.
_ACTIVATION = [(0x001C, 1, 0), (0x0086, 1, 0), (0x0006, 1, 0), (0x0007, 0, 0)]


def parse_hotkey(hotkey: str) -> tuple[str, str]:
    """``"ALT+k"`` -> ``("ALT", "k")``: ZBrush's form, one modifier and one character."""
    modifier, _, key = hotkey.rpartition("+")
    modifier = modifier.upper()
    if modifier not in _MODIFIERS or len(key) != 1 or not key.isalnum():
        raise ValueError(f"not a ZBrush hotkey: {hotkey!r}")
    return modifier, key.lower()


def _messages(hotkey: str) -> list[tuple[int, int, int]]:
    """The (message, wParam, lParam) a real key press sends, modifier first."""
    modifier, key = parse_hotkey(hotkey)
    mod_vk, key_vk = _MODIFIERS[modifier], ord(key.upper())
    alt = modifier == "ALT"
    down, up = (_WM_SYSKEYDOWN, _WM_SYSKEYUP) if alt else (_WM_KEYDOWN, _WM_KEYUP)
    char = _WM_SYSCHAR if alt else _WM_CHAR
    context = 1 << 29 if alt else 0
    released = (1 << 30) | (1 << 31)

    def lparam(vk: int, flags: int) -> int:
        return 1 | (_scan_code(vk) << 16) | flags

    char_code = ord(key) if alt else ord(key) & 0x1F  # CTRL+k sends the control character
    return [
        (down, mod_vk, lparam(mod_vk, context)),
        (down, key_vk, lparam(key_vk, context)),
        (char, char_code, lparam(key_vk, context)),
        (up, key_vk, lparam(key_vk, context | released)),
        (_WM_KEYUP, mod_vk, lparam(mod_vk, released)),
    ]


def wake_messages(hotkey: str) -> list[tuple[int, int, int]]:
    """Everything :func:`post_hotkey` posts: the activation, then the key press."""
    return list(_ACTIVATION) + _messages(hotkey)


def _scan_code(vk: int) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return int(ctypes.windll.user32.MapVirtualKeyW(vk, 0))  # MAPVK_VK_TO_VSC


def _windows_of(pid: int) -> list[int]:  # pragma: no cover - Windows only
    """The visible top-level windows of process ``pid``."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[int] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(int(hwnd))
        return True

    user32.EnumWindows(proc(each), 0)
    return found


def post_hotkey(pid: int, hotkey: str, window: int | None = None) -> bool:
    """Post ``hotkey`` to the main window of process ``pid`` (or to ``window``); False
    when nothing was posted (not Windows, no window)."""
    if sys.platform != "win32":
        return False
    import ctypes

    windows = [window] if window else _windows_of(pid)
    if not windows:
        return False
    post = ctypes.windll.user32.PostMessageW
    for hwnd in windows:
        for message, wparam, lparam in wake_messages(hotkey):
            post(hwnd, message, wparam, lparam)
    return True


class Waker:
    """Runs a call to a DCC's sidecar while posting its wake hotkey until it returns.

    ``post`` is :func:`post_hotkey` with the pid and hotkey bound (tests pass their own).
    """

    def __init__(self, post: Callable[[], Any], interval: float = REPOST_SECONDS):
        self._post = post
        self.interval = interval

    def call(self, fn: Callable[[], Any]) -> Any:
        done = threading.Event()

        def keep_posting() -> None:
            while True:
                try:
                    self._post()
                except Exception:  # a failed post must never fail the call itself
                    pass
                if done.wait(self.interval):
                    return

        poster = threading.Thread(target=keep_posting, name="tik-dcc-wake", daemon=True)
        poster.start()
        try:
            return fn()
        finally:
            done.set()
