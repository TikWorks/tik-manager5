"""The actions every DCC's Tik Manager menu, shelf and hotkeys offer: one table (TM5-155).

TM4 gave each DCC its own hand-written shelf or menu, and they drifted (labels, order,
which DCCs had Publish). Each DCC's menu here is built from ``SHELF_ACTIONS``: the same
labels, icons and order everywhere, the command each runs, and a default hotkey each DCC
registers in its own way (``nuke_shortcut``, ``maya_hotkey``, ``blender_keymap``).

Python 3.9 syntax; no DCC imports.
"""

from __future__ import annotations

from typing import NamedTuple, Optional, Tuple

from tik_bridge import icons as _icons

__all__ = [
    "SHELF_ACTIONS",
    "ShelfAction",
    "blender_keymap",
    "command",
    "maya_hotkey",
    "nuke_shortcut",
    "parse_hotkey",
]


class ShelfAction(NamedTuple):
    key: str
    label: str
    #: ``open_hub``, or a ``run_action`` name (``increment_version``, ``publish``,
    #: ``send_to_review``).
    action: str
    icon: str
    #: ``Ctrl+Alt+Shift+T``: the default hotkey; "" for none.
    hotkey: str
    tooltip: str


#: In TM4's order: the hub (TM4's Main UI), New Version, Publish Scene; then TM5's
#: Send to Review (TM5-200).
SHELF_ACTIONS: Tuple[ShelfAction, ...] = (
    ShelfAction(
        "hub",
        "Tik Manager",
        "open_hub",
        _icons.HUB,
        "Ctrl+Alt+Shift+T",
        "Open the Tik Manager hub, attached to this application",
    ),
    ShelfAction(
        "new_version",
        "New Version",
        "increment_version",
        _icons.NEW_VERSION,
        "Ctrl+Alt+Shift+V",
        "Save the open work's scene as its next work version",
    ),
    ShelfAction(
        "publish",
        "Publish Scene",
        "publish",
        _icons.PUBLISH,
        "Ctrl+Alt+Shift+P",
        "Validate, extract and publish the open work version",
    ),
    ShelfAction(
        "send_to_review",
        "Send to Review",
        "send_to_review",
        _icons.REVIEW,
        "",
        "Send the open work version for review",
    ),
)


def command(setup_package: str, action: ShelfAction) -> str:
    """The Python a menu item runs: ``setup_package`` is the DCC's
    ``tik_bridge.<dcc>_setup`` package, which has a ``launch`` module."""
    head = "from %s import launch\n" % setup_package
    if action.action == "open_hub":
        return head + "launch.show_hub()"
    return head + "launch.run_action(%r)" % action.action


def parse_hotkey(text: str) -> Optional[Tuple[str, bool, bool, bool]]:
    """``(key, ctrl, alt, shift)`` for ``"Ctrl+Alt+Shift+T"``; None for ""."""
    parts = [p.strip() for p in str(text or "").split("+") if p.strip()]
    if not parts:
        return None
    mods = {p.lower() for p in parts[:-1]}
    unknown = mods - {"ctrl", "alt", "shift"}
    if unknown:
        raise ValueError("unknown modifier %s in %r" % (sorted(unknown), text))
    return parts[-1], "ctrl" in mods, "alt" in mods, "shift" in mods


def nuke_shortcut(text: str) -> str:
    """Nuke's ``addCommand`` shortcut: ``ctrl+alt+shift+T``."""
    parsed = parse_hotkey(text)
    if parsed is None:
        return ""
    key, ctrl, alt, shift = parsed
    mods = [m for m, on in (("ctrl", ctrl), ("alt", alt), ("shift", shift)) if on]
    return "+".join(mods + [key])


def maya_hotkey(text: str) -> Optional[dict]:
    """``cmds.hotkey`` keywords: ``{"keyShortcut": "t", "ctrlModifier": True, ...}``.
    Maya reads the shifted letter itself, so the key is lower case."""
    parsed = parse_hotkey(text)
    if parsed is None:
        return None
    key, ctrl, alt, shift = parsed
    return {
        "keyShortcut": key.lower(),
        "ctrlModifier": ctrl,
        "altModifier": alt,
        "shiftModifier": shift,
    }


def blender_keymap(text: str) -> Optional[dict]:
    """``keymap_items.new`` keywords: ``{"type": "T", "value": "PRESS", "ctrl": True...}``."""
    parsed = parse_hotkey(text)
    if parsed is None:
        return None
    key, ctrl, alt, shift = parsed
    return {
        "type": key.upper(),
        "value": "PRESS",
        "ctrl": ctrl,
        "alt": alt,
        "shift": shift,
    }
