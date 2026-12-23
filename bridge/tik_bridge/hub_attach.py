"""The hub attached to a DCC: what every DCC's Tik Manager menu runs (Houdini, Nuke, and
the DCCs after them; Maya's ``maya_setup/launch.py`` came first and keeps its own copy).

"Tik Manager" starts the sidecar inside the DCC (``tik_bridge.dcc_host``) and opens the
hub attached to it, owned by the DCC's main window, so the hub's Save New Work,
New Version, Publish and Load / Import / Reference act on this DCC. A second click
brings the open hub to the front. TM4's "New Version" and "Publish Scene" open only the
hub's New Version dialog or Publish window for the open work version, in front of
the DCC (``tik-hub --dialog``), as TM4's shelf opened its publish window. Without a UI
(a batch DCC), or when the hub cannot start, they ask for notes in the DCC and run here.
"Send to Review" (TM5-200) opens the hub's dialog the same way, and only that way.

Each DCC gives :class:`HubAttach` its handler and how to talk in it: run on the main
thread, show a message, flash a status line, ask for notes.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable, Dict, Optional

from tik_bridge import session as _session
from tik_bridge.session import EngineUnavailable, Session, find_project_root, open_engine

__all__ = [
    "DIALOGS",
    "LAUNCH_RUNTIME_ENV",
    "HubAttach",
    "hub_heard",
    "launch_focus",
    "launch_runtime_dir",
    "main_window_handle",
]

#: Set by the hub that launched this DCC (``tik_manager5.engine.launch.RUNTIME_ENV``,
#: TM5-174): the folder it watches for this DCC's sidecar.
LAUNCH_RUNTIME_ENV = "TIK_HUB_RUNTIME_DIR"

#: The menu actions that open a hub dialog -> ``tik-hub --dialog``'s name for it.
DIALOGS = {"increment_version": "increment", "publish": "publish", "send_to_review": "review"}

NOT_A_WORK_VERSION = (
    "This scene is not a Tik Manager work version yet. Use Save New Work in Tik Manager to "
    "save it into a category, or Ingest Version to add it to a work."
)
#: Send to Review on a scene that is no work version, and in a DCC without a window.
SAVE_FIRST = "Save the scene as a work first."
NEEDS_WINDOW = "Send to Review needs the hub's window. Without one, use: tik review send"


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


#: How long the Tik Manager button waits for the attached hub to answer its raise.
CONFIRM_SECONDS = 0.5


#: A hub started less than this long ago that has not attached yet is still starting: a
#: second click meanwhile (a double click) only says so instead of starting another hub.
STARTING_SECONDS = 15.0


def hub_starting(process: Any, started_at: Optional[float], host: Any) -> bool:
    """``process``, the hub this DCC started at ``started_at`` (``time.monotonic``), is
    still coming up: running, recent, and neither attached nor said closed yet."""
    if process is None or started_at is None or process.poll() is not None:
        return False
    if time.monotonic() - started_at >= STARTING_SECONDS:
        return False
    if getattr(host, "hub_gone", lambda: False)():
        return False
    return not host.hub_attached()


def hub_heard(host: Any, seq: int, most: float = CONFIRM_SECONDS, step: float = 0.02) -> bool:
    """Whether a live hub took the raise ``seq``. A hub that has just closed still looks
    attached: its long poll stays held in the sidecar until it times out, and its process
    may still be exiting. A live hub answers within milliseconds by waiting again."""
    start = time.monotonic()
    while time.monotonic() - start < most:
        if host.heard(seq):
            return True
        time.sleep(step)  # the sidecar's threads run meanwhile
    return host.heard(seq)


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
    or None when the artist cancels. ``confirm_raise(host, seq)``: a hub that closed a
    moment ago still counts as attached, and its process may still be exiting, so the Tik
    Manager button asks the hub to come forward and opens a new one unless this returns
    True (:func:`hub_heard`; ZBrush, which runs no Python while idle, waits longer).
    ``has_ui()`` is False in a batch DCC (hython, ``nuke -t``): New Version and Publish
    Scene then run without the hub's dialogs. ``find_window_late`` looks for the DCC's
    main window on each hub connection, off its main thread, for a DCC whose window is a
    native one that may not be shown yet when the host starts (ZBrush).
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
        has_ui: Optional[Callable[[], bool]] = None,
        find_window_late: bool = False,
    ):
        self.handler_factory = handler_factory
        self.needs = needs
        self.call_in_main = call_in_main
        self.tell = tell
        self.flash = flash
        self.ask_notes = ask_notes
        self.wake_hotkey = wake_hotkey
        self.confirm_raise = confirm_raise or hub_heard
        self.has_ui = has_ui or (lambda: True)
        self.find_window_late = find_window_late
        self.started = None
        self.hub = None
        self.hub_started_at: Optional[float] = None
        self.dialog = None
        # project root -> its Engine, opened (a full read of the project) once per DCC
        # session; each action's ``refresh`` catches it up with other machines' writes
        self._engines: Dict[str, Any] = {}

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
            window: Any = main_window_handle(handler)
            if self.find_window_late:
                window = self._window_finder(handler, window)
            self.started = DccHost(
                handler,
                self.call_in_main,
                runtime_dir=launch_runtime_dir(),
                window_handle=window,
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

    @staticmethod
    def _window_finder(handler, found: Optional[int]) -> Callable[[], Optional[int]]:
        """The DCC's main window, looked for until it is found once, then kept."""
        seen = {"hwnd": found}

        def find() -> Optional[int]:
            if not seen["hwnd"]:
                seen["hwnd"] = main_window_handle(handler)
            return seen["hwnd"]

        return find

    def notify(self) -> None:
        """Tell an attached hub the scene changed (the scene callbacks call this)."""
        if self.started is not None:
            self.started.notify()

    def scene_replaced(self) -> None:
        """Tell the sidecar the DCC opened a scene or started a new one (the scene
        callbacks call this before :meth:`notify`)."""
        if self.started is not None:
            self.started.scene_replaced()

    def hub_running(self) -> bool:
        return self.hub is not None and self.hub.poll() is None

    def _start_failed(self, message: str) -> None:
        """A hub this DCC started exited at once (``spawn_hub``'s watch thread): say why,
        on the DCC's main thread."""
        try:
            self.call_in_main(lambda: self.tell(message))
        except Exception:  # noqa: BLE001 - the DCC is closing: the log still says why
            print("Tik Manager: " + message)

    def _launch(self, args, env) -> None:
        self.hub = _session.spawn_hub(args, env, on_failure=self._start_failed)
        self.hub_started_at = time.monotonic()
        spawned = getattr(self.started, "hub_spawned", None)
        if spawned is not None:
            spawned()

    def dialog_running(self) -> bool:
        return self.dialog is not None and self.dialog.poll() is None

    def _launch_dialog(self, args, env) -> None:
        self.dialog = _session.spawn_hub(args, env, on_failure=self._start_failed)

    def project_root(self) -> Optional[str]:
        return os.environ.get("TIK_PROJECT_ROOT") or find_project_root(
            self.handler_factory().current_scene()
        )

    def show_hub(self):
        """The Tik Manager button: open the hub attached to this DCC, or raise it."""
        started = self.host()
        if started is None:
            return None
        if hub_starting(self.hub, self.hub_started_at, started):  # a double click
            self.flash("Opening Tik Manager...")
            return None
        gone = getattr(started, "hub_gone", lambda: False)()  # it said it closed: no wait
        if not gone and (self.hub_running() or started.hub_attached()):  # one hub per DCC
            seq = started.request_raise()
            if self.confirm_raise(started, seq):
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

    def show_dialog(self, action: str):
        """New Version, Publish Scene or Send to Review: the hub's own dialog for the open
        scene, alone and in front of the DCC. None while one is still open; else the
        launch's result."""
        started = self.host()
        if started is None:
            return None
        if self.dialog_running():
            self.flash("Tik Manager is already showing a dialog.")
            return None
        result = _session.launch_hub(
            self.project_root(),
            runtime_dir=started.runtime_dir,
            launcher=self._launch_dialog,
            dialog=DIALOGS[action],
        )
        if result.ok:
            self.flash("Opening Tik Manager...")
        return result

    # -- TM4's shelf actions ----------------------------------------------------------------

    def engine_for(self, root: str):
        """The Engine on ``root``, opened once per DCC session and shared by every caller
        (the menu actions and Blender's panel). Raises ``EngineUnavailable``."""
        key = os.path.normcase(os.path.abspath(root))
        engine = self._engines.get(key)
        if engine is None:  # only an engine that opened is kept: a failure retries
            engine = self._engines[key] = open_engine(root)
        return engine

    def session(self) -> Optional[Session]:
        """A ``Session`` on the open scene's project, or None when it is not in one."""
        root = self.project_root()
        if not root:
            return None
        try:
            return Session(self.engine_for(root), self.handler_factory())
        except EngineUnavailable as exc:
            self.tell(str(exc))
            return None

    def run_action(self, action: str, notes: Optional[str] = None):
        """TM4's New Version and Publish Scene (and ``open_hub``): the hub's dialog for the
        open work version. ``notes`` (or a DCC without a UI) runs it here, with no dialog.
        Send to Review is the hub's dialog only: ``notes`` are not for it."""
        if action in ("open_hub", "show_hub", "panel"):
            return self.show_hub()
        if action == "save":  # earlier builds' Save: TM4 has none; New Version saves
            action = "increment_version"
        if action not in DIALOGS:
            raise ValueError("unknown action %r" % action)
        session = self.session()
        ctx = session.context() if session is not None else None
        if ctx is None:
            # only the warning, as TM4: no hub after it
            self.tell(SAVE_FIRST if action == "send_to_review" else NOT_A_WORK_VERSION)
            return None
        if action == "send_to_review":
            session.close()
            if self.has_ui():
                launched = self.show_dialog(action)
            else:
                launched = _session.ActionResult(action, False, NEEDS_WINDOW)
            if launched is not None and not launched.ok:
                self.tell(launched.message)
            return launched
        if notes is None and self.has_ui():
            launched = self.show_dialog(action)
            if launched is None or launched.ok:
                session.close()
                return launched
            # no hub to show it: the DCC's own notes prompt still saves or publishes
            print("Tik Manager: " + launched.message)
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
