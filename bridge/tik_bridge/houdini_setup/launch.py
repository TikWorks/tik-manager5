"""What Houdini's Tik Manager menu and shelf run.

The hub is Tik Manager's one window, in Houdini as everywhere else. "Tik Manager" starts
the sidecar inside Houdini (``tik_bridge.dcc_host``) and opens the hub attached to it,
owned by Houdini's main window, so the hub's Save New Work, Increment Version, Publish and
Load / Import / Reference act on this Houdini. A second click brings the open hub to the
front. TM4's "New Version" and "Publish Scene" shelf tools ask for notes in a Houdini
dialog and run without the hub when the open scene is a work version.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
import sys

from tik_bridge.handlers.houdini import HoudiniHandler
from tik_bridge.session import (
    EngineUnavailable,
    Session,
    find_project_root,
    launch_hub,
    open_engine,
)

__all__ = ["host", "notify", "show_hub", "show_panel", "run_action"]

_STATE = {"host": None, "hub": None}


def _ui() -> bool:
    import hou

    return bool(hou.isUIAvailable())


def _tell(message: str, title: str = "Tik Manager") -> None:
    import hou

    if _ui():
        hou.ui.displayMessage(message, title=title)
    else:
        print("%s: %s" % (title, message))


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


def _main_window_handle(handler):
    """Houdini's main window HWND on Windows (the hub's owner window), else None."""
    if not sys.platform.startswith("win"):
        return None
    try:
        window = handler.main_window()
        return int(window.winId()) if window is not None else None
    except Exception as exc:  # the hub then opens as a free window
        print("Tik Manager: could not find Houdini's main window: %s" % exc)
        return None


def host():
    """The sidecar inside this Houdini, started on first use; None (after saying why) when
    this Houdini's Python cannot run the engine."""
    if _STATE["host"] is not None:
        return _STATE["host"]
    from tik_bridge.dcc_host import DccHost

    try:
        handler = HoudiniHandler()
        started = DccHost(
            handler, _call_in_main, window_handle=_main_window_handle(handler)
        ).start()
    except (ImportError, SyntaxError, EngineUnavailable) as exc:
        _tell("Tik Manager needs Houdini 20 or newer (Python 3.10+): %s" % exc)
        return None
    _STATE["host"] = started
    return started


def notify() -> None:
    """Tell an attached hub the scene changed (the scene callbacks call this)."""
    if _STATE["host"] is not None:
        _STATE["host"].notify()


def _hub_running() -> bool:
    process = _STATE["hub"]
    return process is not None and process.poll() is None


def _launch(args, env) -> None:
    from tik_bridge.session import spawn_hub

    _STATE["hub"] = spawn_hub(args, env)


def _project_root():
    return os.environ.get("TIK_PROJECT_ROOT") or find_project_root(HoudiniHandler().current_scene())


def show_hub():
    """The Tik Manager button: open the hub attached to this Houdini, or raise it."""
    started = host()
    if started is None:
        return None
    if _hub_running():
        started.request_raise()
        return None
    result = launch_hub(_project_root(), runtime_dir=started.runtime_dir, launcher=_launch)
    if result.ok:
        _flash("Opening Tik Manager...")
    else:
        _tell(result.message)
    return result


def show_panel():
    """Shelves made by earlier builds call this; it opens the hub."""
    return show_hub()


def _session():
    """A ``Session`` on the open scene's project, or None when the scene is not in one."""
    root = _project_root()
    if not root:
        return None
    try:
        return Session(open_engine(root), HoudiniHandler())
    except EngineUnavailable as exc:
        _tell(str(exc))
        return None


def _ask_notes(title: str, button: str):
    import hou

    if not _ui():
        return ""
    choice, text = hou.ui.readInput(
        "Notes:", buttons=(button, "Cancel"), default_choice=0, close_choice=1, title=title
    )
    return None if choice != 0 else text


def run_action(action: str, notes: str = ""):
    """TM4's New Version and Publish Scene shelf tools (and ``open_hub``)."""
    if action in ("open_hub", "show_hub", "panel"):
        return show_hub()
    if action == "save":  # earlier builds' Save: TM4 has none; New Version saves
        action = "increment_version"
    if action not in ("increment_version", "publish"):
        raise ValueError("unknown action %r" % action)
    session = _session()
    ctx = session.context() if session is not None else None
    if ctx is None:
        _tell(
            "This scene is not a Tik Manager work version yet. Use Save New Work in Tik "
            "Manager to save it into a category, or Ingest Version to add it to a work."
        )
        return show_hub()
    title, button = (
        ("New Version", "Save") if action == "increment_version" else ("Publish Scene", "Publish")
    )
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
    notify()
    session.close()
    return result
