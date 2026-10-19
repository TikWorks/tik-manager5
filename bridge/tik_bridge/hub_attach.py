"""The hub attached to a DCC: what every DCC's Tik Manager menu runs (Houdini, Nuke, and
the DCCs after them; Maya's ``maya_setup/launch.py`` came first and keeps its own copy).

"Tik Manager" starts the sidecar inside the DCC (``tik_bridge.dcc_host``) and opens the
hub attached to it, owned by the DCC's main window, so the hub's Save New Work,
Increment Version, Publish and Load / Import / Reference act on this DCC. A second click
brings the open hub to the front. TM4's "New Version" and "Publish Scene" ask for notes
in the DCC's own dialog and run without the hub when the open scene is a work version.

Each DCC gives :class:`HubAttach` its handler and how to talk in it: run on the main
thread, show a message, flash a status line, ask for notes.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Optional

from tik_bridge import session as _session
from tik_bridge.session import EngineUnavailable, Session, find_project_root, open_engine

__all__ = [
    "LAUNCH_RUNTIME_ENV",
    "HubAttach",
    "launch_focus",
    "launch_runtime_dir",
    "main_window_handle",
]

#: Set by the hub that launched this DCC (``tik_manager5.engine.launch.RUNTIME_ENV``,
#: TM5-174): the folder it watches for this DCC's sidecar.
LAUNCH_RUNTIME_ENV = "TIK_HUB_RUNTIME_DIR"

NOT_A_WORK_VERSION = (
    "This scene is not a Tik Manager work version yet. Use Save New Work in Tik Manager to "
    "save it into a category, or Ingest Version to add it to a work."
)


def main_window_handle(handler) -> Optional[int]:
    """The DCC's main window id, the hub's owner window: an HWND on Windows, an X11
    window on Linux (the hub sets it as its transient parent, TM5-155). None on macOS,
    where another process's window cannot own the hub."""
    if sys.platform == "darwin":
        return None
    try:
        window = handler.main_window()
        return int(window.winId()) if window is not None else None
    except Exception as exc:  # the hub then opens as a free window
        print("Tik Manager: could not find the main window: %s" % exc)
        return None


def launch_runtime_dir() -> Optional[str]:
    """The folder the hub that launched this DCC watches, taken once: a DCC or farm job
    this one starts must not answer the same hub. None when the artist started the DCC."""
    return os.environ.pop(LAUNCH_RUNTIME_ENV, None) or None


def launch_focus(scene: Optional[str]) -> Optional[str]:
    """The task the hub launched this DCC for (``TIK_TASK_ID``), while no scene is open."""
    return None if scene else (os.environ.get("TIK_TASK_ID") or None)


class HubAttach:
    """One DCC's hub attachment: its sidecar, the hub process and the shelf actions.

    ``needs`` finishes "Tik Manager needs ..." when the DCC's Python cannot run the
    engine (``"Houdini 20 or newer"``). ``ask_notes(title, button)`` returns the notes,
    or None when the artist cancels. ``confirm_raise(host, seq)`` is for a DCC that runs
    no Python while idle (ZBrush): a hub that closed meanwhile still counts as attached
    there, and its process may still be exiting, so the Tik Manager button asks the hub
    to come forward and opens a new one unless this returns True.
    """

    def __init__(
        self,
        handler_factory: Callable[[], Any],
        needs: str,
        call_in_main: Callable[[Callable[[], Any]], Any],
        tell: Callable[[str], None],
        flash: Callable[[str], None],
        ask_notes: Callable[[str, str], Optional[str]],
        wake_hotkey: Optional[str] = None,
        confirm_raise: Optional[Callable[[Any, int], bool]] = None,
    ):
        self.handler_factory = handler_factory
        self.needs = needs
        self.call_in_main = call_in_main
        self.tell = tell
        self.flash = flash
        self.ask_notes = ask_notes
        self.wake_hotkey = wake_hotkey
        self.confirm_raise = confirm_raise
        self.started = None
        self.hub = None

    # -- the sidecar and the hub ---------------------------------------------------------

    def host(self):
        """The sidecar inside this DCC, started on first use; None (after saying why) when
        the DCC's Python cannot run the engine."""
        if self.started is not None:
            return self.started
        from tik_bridge.dcc_host import DccHost

        try:
            handler = self.handler_factory()
            extra = {"wake_hotkey": self.wake_hotkey} if self.wake_hotkey else {}
            self.started = DccHost(
                handler,
                self.call_in_main,
                runtime_dir=launch_runtime_dir(),
                window_handle=main_window_handle(handler),
                **extra,
            ).start()
        except (ImportError, SyntaxError, EngineUnavailable) as exc:
            self.tell("Tik Manager needs %s (Python 3.9+): %s" % (self.needs, exc))
            return None
        return self.started

    def attach_on_start(self):
        """At the DCC's start: serve the hub that launched it (TM5-174), which attaches on
        its own; nothing when the artist started the DCC. Never stops the DCC starting."""
        if not os.environ.get(LAUNCH_RUNTIME_ENV):
            return None
        try:
            return self.host()
        except Exception as exc:  # the DCC starts; the hub stays on its own
            print("Tik Manager: could not attach to the hub: %s" % exc)
            return None

    def notify(self) -> None:
        """Tell an attached hub the scene changed (the scene callbacks call this)."""
        if self.started is not None:
            self.started.notify()

    def hub_running(self) -> bool:
        return self.hub is not None and self.hub.poll() is None

    def _launch(self, args, env) -> None:
        self.hub = _session.spawn_hub(args, env)

    def project_root(self) -> Optional[str]:
        return os.environ.get("TIK_PROJECT_ROOT") or find_project_root(
            self.handler_factory().current_scene()
        )

    def show_hub(self):
        """The Tik Manager button: open the hub attached to this DCC, or raise it."""
        started = self.host()
        if started is None:
            return None
        if self.hub_running() or started.hub_attached():  # one hub per DCC
            seq = started.request_raise()
            if self.confirm_raise is None or self.confirm_raise(started, seq):
                return None
            # nobody heard it: the hub that seemed attached has closed, or is still
            # closing (its process lives on for a moment)
            forget = getattr(started, "forget_hubs", None)
            if forget is not None:
                forget()
        result = _session.launch_hub(
            self.project_root(),
            focus_id=launch_focus(self.handler_factory().current_scene()),
            runtime_dir=started.runtime_dir,
            launcher=self._launch,
        )
        if result.ok:
            self.flash("Opening Tik Manager...")
        else:
            self.tell(result.message)
        return result

    # -- TM4's shelf actions ----------------------------------------------------------------

    def session(self) -> Optional[Session]:
        """A ``Session`` on the open scene's project, or None when it is not in one."""
        root = self.project_root()
        if not root:
            return None
        try:
            return Session(open_engine(root), self.handler_factory())
        except EngineUnavailable as exc:
            self.tell(str(exc))
            return None

    def run_action(self, action: str, notes: Optional[str] = None):
        """TM4's New Version and Publish Scene (and ``open_hub``). ``notes`` skips the
        dialog."""
        if action in ("open_hub", "show_hub", "panel"):
            return self.show_hub()
        if action == "save":  # earlier builds' Save: TM4 has none; New Version saves
            action = "increment_version"
        if action not in ("increment_version", "publish"):
            raise ValueError("unknown action %r" % action)
        session = self.session()
        ctx = session.context() if session is not None else None
        if ctx is None:
            self.tell(NOT_A_WORK_VERSION)
            return self.show_hub()
        title, button = (
            ("New Version", "Save")
            if action == "increment_version"
            else ("Publish Scene", "Publish")
        )
        if notes is None:
            notes = self.ask_notes("%s: %s v%03d" % (title, ctx.work_name, ctx.number), button)
            if notes is None:
                return None
        if action == "increment_version":
            result = session.increment_version(notes)
        else:
            result = session.publish(notes)
        if result.ok:
            self.flash(result.message)
        else:
            self.tell("\n".join([result.message] + list(result.details)))
        self.notify()
        session.close()
        return result
