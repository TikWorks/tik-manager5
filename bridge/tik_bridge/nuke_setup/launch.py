"""What Nuke's Tik Manager menu runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this Nuke, owned by its main window; TM4's "New
Version" and "Publish Scene" open only the hub's Increment Version dialog or Publish
window for the open script, in front of it (``tik-hub --dialog``).

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge.handlers.nuke import NukeHandler
from tik_bridge.hub_attach import HubAttach

__all__ = ["ATTACH", "host", "notify", "scene_replaced", "show_hub", "show_panel", "run_action"]


def _gui() -> bool:
    import nuke

    return bool(nuke.GUI)


def _tell(message: str) -> None:
    import nuke

    if _gui():
        nuke.message(message)
    else:
        print("Tik Manager: " + message)


def _flash(message: str) -> None:
    import nuke

    nuke.tprint("Tik Manager: " + message)


def _call_in_main(fn):
    """Run ``fn`` on Nuke's main thread (the hub's requests arrive on a server thread);
    a terminal session runs it where it is."""
    if not _gui():
        return fn()
    import nuke

    return nuke.executeInMainThreadWithResult(fn)


def _ask_notes(title: str, button: str):
    import nuke

    if not _gui():
        return ""
    return nuke.getInput("%s notes:" % title, "")


ATTACH = HubAttach(
    NukeHandler,
    "Nuke 14 or newer",
    call_in_main=_call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
    has_ui=_gui,
)


def host():
    return ATTACH.host()


def notify() -> None:
    ATTACH.notify()


def scene_replaced() -> None:
    """The open scene is another one (opened or new): drop the ingests held for the
    one before (``Session.scene_replaced``). The scene callbacks call this before
    :func:`notify`."""
    ATTACH.scene_replaced()


def show_hub():
    return ATTACH.show_hub()


def show_panel():
    """Menus made by earlier builds call this; it opens the hub."""
    return ATTACH.show_hub()


def run_action(action: str, notes=None):
    return ATTACH.run_action(action, notes)
