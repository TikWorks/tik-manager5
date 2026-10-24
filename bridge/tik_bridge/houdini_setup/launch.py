"""What Houdini's Tik Manager menu and shelf run (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this Houdini, owned by its main window; TM4's
"New Version" and "Publish Scene" open only the hub's Increment Version dialog or
Publish window for the open scene, in front of it (``tik-hub --dialog``).

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge.handlers.houdini import HoudiniHandler
from tik_bridge.hub_attach import HubAttach

__all__ = ["ATTACH", "host", "notify", "show_hub", "show_panel", "run_action"]


def _ui() -> bool:
    import hou

    return bool(hou.isUIAvailable())


def _tell(message: str) -> None:
    import hou

    if _ui():
        hou.ui.displayMessage(message, title="Tik Manager")
    else:
        print("Tik Manager: " + message)


def _flash(message: str) -> None:
    import hou

    if _ui():
        hou.ui.setStatusMessage("Tik Manager: " + message)
    else:
        print("Tik Manager: " + message)


def _call_in_main(fn):
    """Run ``fn`` on Houdini's main thread (the hub's requests arrive on a server thread);
    hython has no event loop, so there it runs where it is."""
    if not _ui():
        return fn()
    import hdefereval

    return hdefereval.executeInMainThreadWithResult(fn)


def _ask_notes(title: str, button: str):
    import hou

    if not _ui():
        return ""
    choice, text = hou.ui.readInput(
        "Notes:", buttons=(button, "Cancel"), default_choice=0, close_choice=1, title=title
    )
    return None if choice != 0 else text


ATTACH = HubAttach(
    HoudiniHandler,
    "Houdini 19.5 or newer",
    call_in_main=_call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
    has_ui=_ui,
)


def host():
    return ATTACH.host()


def notify() -> None:
    ATTACH.notify()


def scene_replaced() -> None:
    ATTACH.scene_replaced()


def show_hub():
    return ATTACH.show_hub()


def show_panel():
    """Shelves made by earlier builds call this; it opens the hub."""
    return ATTACH.show_hub()


def run_action(action: str, notes=None):
    return ATTACH.run_action(action, notes)
