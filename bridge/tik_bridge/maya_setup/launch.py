"""What Maya's Tik Manager shelf and menu run.

The hub is Tik Manager's one window, in Maya as everywhere else. "Tik Manager" starts the
sidecar inside Maya (``tik_bridge.dcc_host``) and opens the hub attached to it, so the hub's
Save New Work, New Version, Publish and Load / Import / Reference act on this Maya. A
second click brings the open hub to the front. Nothing needs a scene or
``TIK_PROJECT_ROOT``: the hub opens its last project, or its project picker.

"New Version" and "Publish Scene" are TM4's shelf shortcuts: they open only the hub's
New Version dialog or Publish window for the open work version, in front of Maya
(``tik-hub --dialog``), as TM4's shelf opened its publish window. Batch Maya, or a Maya
without the hub, asks for the notes here and runs them without it.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
import sys
import time

from tik_bridge.handlers.maya import MayaHandler
from tik_bridge.session import (
    ActionResult,
    EngineUnavailable,
    Session,
    find_project_root,
    launch_hub,
    open_engine,
)

__all__ = ["attach_on_start", "host", "show_hub", "show_panel", "run_action"]

_STATE = {"host": None, "hub": None, "hub_started_at": None, "dialog": None, "callbacks": []}


def _tell(message: str, title: str = "Tik Manager") -> None:
    from maya import cmds

    if cmds.about(batch=True):
        print("%s: %s" % (title, message))
    else:
        cmds.confirmDialog(title=title, message=message, button=["OK"])


def _flash(message: str) -> None:
    from maya import cmds

    if cmds.about(batch=True):
        print("Tik Manager: " + message)
    else:
        cmds.inViewMessage(assistMessage=message, position="topCenter", fade=True)


def host():
    """The sidecar inside this Maya, started on first use; None (after saying why) when
    this Maya's Python cannot run the engine."""
    if _STATE["host"] is not None:
        return _STATE["host"]
    import maya.utils

    from tik_bridge.dcc_host import DccHost
    from tik_bridge.hub_attach import launch_runtime_dir

    try:
        handler = MayaHandler()
        started = DccHost(
            handler,
            maya.utils.executeInMainThreadWithResult,
            runtime_dir=launch_runtime_dir(),
            window_handle=_main_window_handle(handler),
        ).start()
    except (ImportError, SyntaxError, EngineUnavailable) as exc:
        _tell("Tik Manager needs Maya 2023 or newer (Python 3.9+): %s" % exc)
        return None
    _STATE["host"] = started
    _watch_scene(started)
    return started


def attach_on_start():
    """At Maya's start: serve the hub that launched this Maya (TM5-174); it attaches on
    its own. Nothing when the artist started Maya."""
    from tik_bridge.hub_attach import LAUNCH_RUNTIME_ENV

    if not os.environ.get(LAUNCH_RUNTIME_ENV):
        return None
    try:
        return host()
    except Exception as exc:  # Maya starts; the hub stays on its own
        print("Tik Manager: could not attach to the hub: %s" % exc)
        return None


def _main_window_handle(handler):
    """Maya's main window id, the hub's owner window: an HWND on Windows, an X11 window
    on Linux (TM5-155). None on macOS, where another process's window cannot own it."""
    if sys.platform == "darwin":
        return None
    try:
        window = handler.main_window()
        return int(window.winId()) if window is not None else None
    except Exception as exc:  # the hub then opens as a free window
        print("Tik Manager: could not find Maya's main window: %s" % exc)
        return None


def _watch_scene(started) -> None:
    """Tell the hub when a scene is opened, saved or started new."""
    from maya import OpenMaya

    message = OpenMaya.MSceneMessage

    def replaced(*_) -> None:
        started.scene_replaced()
        started.notify()

    _STATE["callbacks"].append(message.addCallback(message.kAfterOpen, replaced))
    _STATE["callbacks"].append(message.addCallback(message.kAfterSave, lambda *_: started.notify()))
    _STATE["callbacks"].append(message.addCallback(message.kAfterNew, replaced))


def _hub_running() -> bool:
    process = _STATE["hub"]
    return process is not None and process.poll() is None


def _start_failed(message: str) -> None:
    """A hub this Maya started exited at once: say why, on Maya's main thread."""
    try:
        import maya.utils

        maya.utils.executeDeferred(_tell, message)
    except Exception:  # noqa: BLE001 - Maya is closing: the hub's log still says why
        print("Tik Manager: " + message)


def _launch(args, env) -> None:
    from tik_bridge.session import spawn_hub

    # Never waits on Maya's main thread for the hub to start (it froze Maya ~0.8 s).
    _STATE["hub"] = spawn_hub(args, env, on_failure=_start_failed)
    _STATE["hub_started_at"] = time.monotonic()
    spawned = getattr(host(), "hub_spawned", None)  # started: show_hub asked it first
    if spawned is not None:
        spawned()


def show_hub():
    """The shelf's Tik Manager button: open the hub attached to this Maya, or raise it."""
    started = host()
    if started is None:
        return None
    from tik_bridge.hub_attach import hub_heard, hub_starting, launch_focus

    if hub_starting(_STATE["hub"], _STATE["hub_started_at"], started):  # a double click
        _flash("Opening Tik Manager...")
        return None
    gone = getattr(started, "hub_gone", lambda: False)()  # it said it closed: no wait
    if not gone and (_hub_running() or started.hub_attached()):  # one hub per Maya
        if hub_heard(started, started.request_raise()):
            return None
        # nobody heard it: the hub that seemed attached has closed (its long poll is still
        # held, or its process is still exiting); forget it, or the new hub would take it
        # for a live one and close itself
        started.forget_hubs()

    scene = MayaHandler().current_scene()
    root = os.environ.get("TIK_PROJECT_ROOT") or find_project_root(scene)
    result = launch_hub(
        root, focus_id=launch_focus(scene), runtime_dir=started.runtime_dir, launcher=_launch
    )
    if result.ok:
        _flash("Opening Tik Manager...")
    else:
        _tell(result.message)
    return result


def _launch_dialog(args, env) -> None:
    from tik_bridge.session import spawn_hub

    _STATE["dialog"] = spawn_hub(args, env, on_failure=_start_failed)


def show_dialog(action: str):
    """New Version, Publish Scene or Send to Review: the hub's own dialog for the open
    scene, alone and in front of Maya. None while one is still open; else the launch's result."""
    from tik_bridge.hub_attach import DIALOGS

    started = host()
    if started is None:
        return None
    if _STATE["dialog"] is not None and _STATE["dialog"].poll() is None:
        _flash("Tik Manager is already showing a dialog.")
        return None
    root = os.environ.get("TIK_PROJECT_ROOT") or find_project_root(MayaHandler().current_scene())
    result = launch_hub(
        root, runtime_dir=started.runtime_dir, launcher=_launch_dialog, dialog=DIALOGS[action]
    )
    if result.ok:
        _flash("Opening Tik Manager...")
    return result


def show_panel():
    """Shelves made by earlier builds call this; it opens the hub."""
    return show_hub()


def _session():
    """A ``Session`` on the open scene's project, or None when the scene is not in one."""
    handler = MayaHandler()
    root = os.environ.get("TIK_PROJECT_ROOT") or find_project_root(handler.current_scene())
    if not root:
        return None
    try:
        return Session(open_engine(root), handler)
    except EngineUnavailable as exc:
        _tell(str(exc))
        return None


def _ask_notes(title: str, button: str):
    from maya import cmds

    if cmds.about(batch=True):
        return ""
    reply = cmds.promptDialog(
        title=title,
        message="Notes:",
        button=[button, "Cancel"],
        defaultButton=button,
        cancelButton="Cancel",
        dismissString="Cancel",
    )
    if reply != button:
        return None
    return cmds.promptDialog(query=True, text=True)


def run_action(action: str, notes=None):
    """TM4's New Version and Publish Scene shelf buttons (and ``open_hub``): the hub's
    dialog for the open work version. ``notes`` (or batch Maya) runs it here, with none.
    Send to Review is the hub's dialog only: ``notes`` are not for it."""
    from tik_bridge.hub_attach import DIALOGS, NEEDS_WINDOW, SAVE_FIRST

    if action in ("open_hub", "show_hub"):
        return show_hub()
    if action == "save":  # earlier builds' Save: TM4 has none; New Version saves
        action = "increment_version"
    if action not in DIALOGS:
        raise ValueError("unknown action %r" % action)
    session = _session()
    ctx = session.context() if session is not None else None
    if ctx is None and action == "send_to_review":
        _tell(SAVE_FIRST)
        return None
    if ctx is None:
        _tell(
            "This scene is not a Tik Manager work version yet. Use Save New Work in Tik "
            "Manager to save it into a category, or Ingest Version to add it to a work."
        )
        return None  # only the warning, as TM4: no hub after it
    from maya import cmds

    if action == "send_to_review":
        session.close()
        if cmds.about(batch=True):
            launched = ActionResult(action, False, NEEDS_WINDOW)
        else:
            launched = show_dialog(action)
        if launched is not None and not launched.ok:
            _tell(launched.message)
        return launched
    if notes is None and not cmds.about(batch=True):
        launched = show_dialog(action)
        if launched is None or launched.ok:
            session.close()
            return launched
        # no hub to show it: Maya's own notes prompt still saves or publishes
        print("Tik Manager: " + launched.message)
    title, button = (
        ("New Version", "Save") if action == "increment_version" else ("Publish Scene", "Publish")
    )
    if notes is None:
        notes = _ask_notes("%s: %s v%03d" % (title, ctx.work_name, ctx.number), button)
    if notes is None:
        return None
    if action == "increment_version":
        result = session.increment_version(notes)
    else:
        result = session.publish(notes)
    if result.ok:
        _flash(result.message)
    else:
        _tell("\n".join([result.message] + list(result.details)))
    if _STATE["host"] is not None:
        _STATE["host"].notify()
    session.close()
    return result
