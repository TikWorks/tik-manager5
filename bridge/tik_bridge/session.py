"""The DCC's side of the hub: the scene actions over the engine, and no Qt.

``Session`` binds an engine to a DCC handler and works out where the open scene
sits (which work version of which work, whose) with ``Engine.context_for_path``,
an indexed lookup of the scene path. The main actions, named as Tik
Manager 4 names them, are:

- ``save``: overwrite the open work version. When the engine refuses
  (``IncrementVersionRequired``: someone else's work version, or a published
  one) it increments the version instead and says why, so the artist is told.
- ``increment_version`` (TM4's Increment Version): save the next work version
  of the current work, with notes.
- ``new_work`` (TM4's Save New Work): create (or reuse) a work in a category,
  set the scene's fps, frame range and resolution from the project's metadata
  (inherited down to the category's task), then save its first work version.
- ``publish`` (TM4's Publish Scene): the category's publish workflow (validators
  and extractors through ``tik_manager5.workflows``, decision 0006) when plugins are
  installed, otherwise a copy of the scene, into a two-phase engine publish that
  adds a publish version to the work's publish. The publish version records the
  workflow's name, version, content hash and every step's plugin version.
- ``open_hub``: launch the hub, if one is configured.

Every action returns an ``ActionResult`` instead of raising, so the UI only
shows messages.

Metadata (TM4's ``fps``, ``start_frame``, ``end_frame``, ``resolution``, resolved by
``Engine.metadata``): ``new_work`` applies it to the scene through the handler's
``apply_metadata``; ``save`` and ``increment_version`` leave the scene alone and list
what differs in ``details`` (TM4's metadata pre-checks, which warn); ``publish`` hands it
to the plugins as ``context.metadata``.

The engine runs in process on Python 3.9 or newer (TM5-156), so every DCC from
Maya 2023, Houdini 19.5 and Nuke 14 on runs every action. Older DCC Pythons get
``EngineUnavailable`` from ``open_engine`` with a clear message (``RemoteEngine``).

Presence: opening a work version, starting a new work and incrementing the
version write this user's presence note for the work (``Engine.open_presence``).
While a hub follows the DCC, ``scene_presence`` keeps the note on the open scene
(``follow``, also for one opened through the DCC's own File menu) and refreshes it
every ``heartbeat_interval`` seconds (``heartbeat``); ``close`` clears it.
``SessionContext.open_by`` lists the others who have the work
open, and the label says "also open by Adam since 10:02". Presence is advisory:
it never blocks an action, and a presence failure never fails one.

Local work (decision 0014): with the project's ``send_on_close``, when the DCC's Python
exits every session queues what this artist saved on this machine and never sent and
works the transfer queue for up to ``EXIT_SEND_BUDGET`` seconds (``send_on_exit``);
whatever is left stays queued, and the hub or ``tik local run`` finishes it.

Python 3.9 syntax. ``tik`` is imported lazily so this module imports in any DCC.
"""

from __future__ import annotations

import atexit
import contextlib
import dataclasses
import functools
import inspect
import logging
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

__all__ = [
    "ENGINE_MIN_PYTHON",
    "ActionResult",
    "EngineUnavailable",
    "RemoteEngine",
    "Session",
    "SessionContext",
    "check_entry",
    "OpenByOther",
    "CategoryChoice",
    "find_project_root",
    "find_hub_command",
    "find_hub_python",
    "launch_hub",
    "open_engine",
]

LOG = logging.getLogger(__name__)

ENGINE_MIN_PYTHON = (3, 9)
METADATA_DIR = ".tik"
HUB_ENV = "TIK_HUB_COMMAND"
#: ``Engine.read_max_age`` while one action runs (as ``tik_manager5.sidecar.api``'s
#: ``READ_MAX_AGE``): its reads of the settings reuse the refresh the action began with,
#: since each refresh reads every event log on the share. Between actions every read
#: refreshes, as before.
ACTION_READ_MAX_AGE = 2.0


def _python():
    return tuple(sys.version_info[:2])


def _one_action(method):
    """Run a ``Session`` action with ``ACTION_READ_MAX_AGE`` on its engine, then put the
    engine's own value back. An engine without ``read_max_age`` is left alone."""

    @functools.wraps(method)
    def action(self, *args, **kwargs):
        engine = self.engine
        before = getattr(engine, "read_max_age", None)
        if not isinstance(before, (int, float)) or before >= ACTION_READ_MAX_AGE:
            return method(self, *args, **kwargs)  # nested, or a longer window already
        engine.read_max_age = ACTION_READ_MAX_AGE
        try:
            return method(self, *args, **kwargs)
        finally:
            engine.read_max_age = before

    return action


class EngineUnavailable(RuntimeError):
    """The engine cannot run in this Python and no remote engine is available."""


class RemoteEngine:
    """What a DCC older than the engine's floor gets: a clear refusal.

    The engine runs in process in every DCC on Python 3.9 or newer (TM5-156): Maya 2023,
    Houdini 19.5, Nuke 14, Blender 2.93, 3ds Max 2023 and everything since, which is the
    3-4 years of back versions Tik Manager supports. In process, every action (publish,
    checks, ingest, people and access) works the same as in the newest DCC, with no
    second process to start or keep alive. Older DCCs (Python 3.7: Maya 2022, Houdini
    19.0, Nuke 13) can still use the hub on its own to browse and open files.
    """

    def __init__(self):
        raise EngineUnavailable(
            "Tik Manager's engine needs Python %d.%d+ (Maya 2023, Houdini 19.5, Nuke 14 or "
            "newer) and this application runs Python %d.%d. Open the Tik Manager hub on its "
            "own to browse the project." % (ENGINE_MIN_PYTHON + _python())
        )


def find_hub_command(home: Optional[str] = None) -> Optional[List[str]]:
    """How to start the hub from this bridge, or None when there is no hub to start.

    ``home`` is the folder holding ``bridge/`` (default: this bridge's). The hub is
    ``<home>/hub/run_hub.py`` (PySide6), run with the first Python found by
    ``find_hub_python``.
    """
    if home is None:
        home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    script = os.path.join(home, "hub", "run_hub.py")
    if not os.path.isfile(script):
        return None
    python = find_hub_python(home)
    return [python, os.path.normpath(script)] if python else None


#: The hub's own floor (PySide6 needs it; the engine alone runs on 3.9).
HUB_MIN_PYTHON = (3, 11)


def _can_run_hub() -> bool:
    """True when this process's Python could run the hub: 3.11+ with PySide6."""
    if _python() < HUB_MIN_PYTHON:
        return False
    import importlib.util

    try:
        return importlib.util.find_spec("PySide6") is not None
    except (ImportError, ValueError):
        return False


def find_hub_python(home: str) -> Optional[str]:
    """A Python to run the hub with: ``TIK_HUB_PYTHON``, then Tik Manager's bundled Python
    (``<home>/python``), then the DCC's own (``mayapy`` beside ``maya.exe``), then this
    process's Python, then ``python3`` on PATH. The hub needs Python 3.11+ with PySide6,
    so the DCC's own Python is skipped when it lacks them (Maya 2024: 3.10 and PySide2);
    a Python on PATH that lacks them reports so when the hub starts."""
    windows = sys.platform.startswith("win")
    candidates = [os.environ.get("TIK_HUB_PYTHON", "")]
    bundled = os.path.join(home, "python")
    candidates += [
        os.path.join(bundled, "python.exe"),
        os.path.join(bundled, "bin", "python3"),
    ]
    # The DCC's own Python only when it can run the hub: Maya 2024's mayapy is Python
    # 3.10 with PySide2, so there the bundled Python (or one on PATH) runs it.
    if _can_run_hub():
        here = os.path.dirname(sys.executable or "")
        candidates += [
            os.path.join(here, "mayapy.exe" if windows else "mayapy"),
        ]
        name = os.path.basename(sys.executable or "").lower()
        if name.startswith("python") or name.startswith("mayapy"):
            candidates.append(sys.executable)
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.normpath(candidate)
    # Then the Python ``tik dcc install`` ran with, when it could run the hub, and a source
    # checkout's own virtual environment. Houdini and Nuke bring no PySide6 of their own.
    for candidate in (
        recorded_hub_python(),
        os.path.join(home, ".venv", "Scripts", "python.exe"),
        os.path.join(home, ".venv", "bin", "python"),
    ):
        if candidate and os.path.isfile(candidate) and _python_runs_hub(candidate):
            return os.path.normpath(candidate)
    for name in ("python3", "python"):
        found = shutil.which(name)
        # Windows' "python3" may be the Microsoft Store alias, which only prints how to
        # install Python; and a Python on PATH often lacks PySide6. Either would start
        # nothing, silently, so a PATH Python must prove it can run the hub first.
        if found and "windowsapps" not in found.lower() and _python_runs_hub(found):
            return found
    return None


#: Beside the user's settings file: the Python ``tik dcc install`` ran with, when it can
#: run the hub (one line, its path).
HUB_PYTHON_FILE = "hub_python.txt"


def recorded_hub_python() -> str:
    """The Python ``tik dcc install`` recorded for the hub, or ""."""
    try:
        from tik_manager5.engine.settings import user_settings_path

        path = user_settings_path().parent / HUB_PYTHON_FILE
        with open(str(path), encoding="utf-8") as stream:
            return stream.read().strip()
    except (ImportError, OSError, ValueError):
        return ""


#: What a DCC sets for its own Python and Qt that breaks another Python or another Qt:
#: Houdini's PYTHONHOME makes the hub's Python load Houdini's standard library ("SRE
#: module mismatch"), a DCC's Qt plugin path loads its Qt plugins into PySide6. The hub
#: finds the engine and its own modules by itself (``hub/run_hub.py``).
DCC_ONLY_ENV = (
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "PYTHONUSERBASE",
    "PYTHONEXECUTABLE",
    "QT_PLUGIN_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "QML2_IMPORT_PATH",
    "QML_IMPORT_PATH",
    # Maya runs its Qt unscaled; the hub must follow the monitor's scale like any app.
    "QT_ENABLE_HIGHDPI_SCALING",
)


def _platform_without_darkmode(value: str) -> str:
    """``QT_QPA_PLATFORM`` without a ``darkmode`` option: Maya sets
    ``windows:darkmode=0``, which keeps the hub's title bars white in the dark theme."""
    name, _, options = value.partition(":")
    kept = [opt for opt in options.split(",") if opt and not opt.startswith("darkmode")]
    return name + (":" + ",".join(kept) if kept else "")


def hub_environment(env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """``env`` (default: this process's) without what the DCC set for its own Python and
    Qt, for a Python that is not the DCC's: the hub, or a check of one."""
    clean = dict(os.environ if env is None else env)
    for name in DCC_ONLY_ENV:
        clean.pop(name, None)
    platform = clean.get("QT_QPA_PLATFORM")
    if platform and "darkmode" in platform:
        stripped = _platform_without_darkmode(platform)
        if stripped == "windows":
            clean.pop("QT_QPA_PLATFORM")
        else:
            clean["QT_QPA_PLATFORM"] = stripped
    return clean


_HUB_CHECK = (
    "import sys, importlib.util; "
    "sys.exit(0 if sys.version_info >= (3, 11) and importlib.util.find_spec('PySide6') else 1)"
)
_CHECKED: dict = {}


def _python_runs_hub(python: str) -> bool:
    """True when ``python`` is 3.11+ with PySide6 (asked once per path, without a window)."""
    if python not in _CHECKED:
        kwargs = {"creationflags": _NO_WINDOW} if sys.platform.startswith("win") else {}
        try:
            done = subprocess.run(
                [python, "-c", _HUB_CHECK],
                env=hub_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                **kwargs,
            )
            _CHECKED[python] = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _CHECKED[python] = False
    return _CHECKED[python]


def split_command(command: str) -> List[str]:
    """``command`` split into arguments the way the platform's shell would. On Windows
    shlex keeps backslashes only in its non-POSIX mode, which also keeps the quotes around
    a quoted token ("C:\\Program Files\\..."): one surrounding pair is taken off."""
    if not sys.platform.startswith("win"):
        return shlex.split(command)
    return [
        arg[1:-1] if len(arg) >= 2 and arg[0] == arg[-1] == '"' else arg
        for arg in shlex.split(command, posix=False)
    ]


def launch_hub(
    project_root: Optional[str] = None,
    focus_id: Optional[str] = None,
    hub_command: Optional[str] = None,
    hub_finder: Optional[Callable[[], Optional[List[str]]]] = None,
    launcher: Optional[Callable[[List[str], dict], None]] = None,
    runtime_dir: Optional[str] = None,
    dialog: Optional[str] = None,
) -> ActionResult:
    """Start the hub, on ``project_root`` when given (focused on ``focus_id``), else on its
    own project picker. ``TIK_HUB_COMMAND`` (or ``hub_command``) wins over ``hub_finder``.
    ``runtime_dir`` is where a DCC host's discovery file is: the hub attaches to that DCC.
    ``dialog`` (``publish``, ``increment``, ``review``) shows only that dialog of the hub
    for the DCC's open scene (``tik-hub --dialog``)."""
    command = hub_command if hub_command is not None else os.environ.get(HUB_ENV)
    if command:
        args = split_command(command)
    else:
        args = (hub_finder or find_hub_command)() or []
    if args and runtime_dir:
        args = list(args) + ["--runtime-dir", runtime_dir]
    if args and dialog:
        args = list(args) + ["--dialog", dialog]
    if not args:
        message = (
            "Could not find the Tik Manager hub. It needs Python 3.11+ with PySide6: install "
            "Tik Manager (it brings its own), or set TIK_HUB_PYTHON to a Python with PySide6 "
            "(or %s to the command that starts the hub)." % HUB_ENV
        )
        print("tik: " + message)
        return ActionResult("open_hub", False, message)
    env = dict(os.environ)
    env.pop("TIK_PROJECT_ROOT", None)
    env.pop("TIK_FOCUS_ID", None)
    if project_root:
        env["TIK_PROJECT_ROOT"] = str(project_root)
    if focus_id:
        env["TIK_FOCUS_ID"] = focus_id
    try:
        (launcher or _spawn)(args, env)
    except Exception as exc:
        return _failed("open_hub", exc)
    return ActionResult("open_hub", True, "Opening the hub.")


# The folders a project's store keeps under ``.tik``. A ``.tik`` holding none of them (a
# ``~/.tik/run`` left by an older sidecar) does not make its folder a project.
_STORE_DIRS = ("records", "events", "claims", "pointers")


def _holds_store(folder: str) -> bool:
    meta = os.path.join(folder, METADATA_DIR)
    # One stat for the usual level with no ``.tik`` at all, not one per store folder.
    if not os.path.isdir(meta):
        return False
    return any(os.path.isdir(os.path.join(meta, name)) for name in _STORE_DIRS)


def find_project_root(path: Optional[str]) -> Optional[str]:
    """The nearest folder at or above ``path`` whose ``.tik`` metadata folder holds a
    project store."""
    if not path:
        return None
    current = os.path.abspath(str(path))
    if not os.path.isdir(current):
        current = os.path.dirname(current)
    while True:
        if _holds_store(current):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def open_engine(
    project_root: str,
    user: Optional[str] = None,
    display_name: str = "",
    metadata_root: Optional[str] = None,
):
    """An in-process ``Engine`` on the project's ``FileStore``, acting as whoever this
    login is in the project's studio: the engine's one identity resolver
    (``tik_manager5.engine.identity``), so the DCC writes under the same person id as the
    hub and ``tik``. ``user`` (or ``TIK_USER``) is a request, honoured only where the
    project's access mode allows it. Raises ``EngineUnavailable`` on Python < 3.9.
    """
    if _python() < ENGINE_MIN_PYTHON:
        RemoteEngine()  # raises EngineUnavailable with the reason
    from tik_manager5.engine import Engine, Principal
    from tik_manager5.engine.identity import USER_ENV, apply, host_name, os_login
    from tik_manager5.store.fs import FileStore

    login = os_login()
    host = host_name()
    root = metadata_root or os.path.join(project_root, METADATA_DIR)
    store = FileStore(root, "%s@%s" % (login, host))
    engine = Engine(store, project_root, Principal(login, display_name or login))
    apply(engine, requested=user or os.environ.get(USER_ENV) or None)
    return engine


def _is_me(principal, author) -> bool:
    """The engine's ``Principal.is_me`` (aliases, case-insensitive logins), or id equality
    for an engine without it."""
    is_me = getattr(principal, "is_me", None)
    if is_me is not None:
        return bool(is_me(author))
    return author == getattr(principal, "id", None)


@dataclasses.dataclass(frozen=True)
class OpenByOther:
    """Someone else who has the same work open (advisory)."""

    user: str
    name: str
    host: str
    #: Local ``HH:MM`` of when they opened it (by their clock), or "".
    since: str
    #: ``live`` (heartbeat seen moving) or ``assumed`` (not watched long enough yet).
    state: str = "live"

    @property
    def text(self) -> str:
        return "%s since %s" % (self.name, self.since) if self.since else self.name


@dataclasses.dataclass(frozen=True)
class SessionContext:
    """Where the open scene sits in the project."""

    work_version_id: str
    work_id: str
    category_id: str
    task_id: str
    number: int
    author: str
    mine: bool
    frozen: bool
    #: Subproject labels from the top, then the task label.
    path: List[str]
    category: str
    work_name: str
    scene_path: str
    file_format: str
    #: Others who have this work open right now, earliest first.
    open_by: Tuple[OpenByOther, ...] = ()
    #: The work's newest work version: its number, id and author (TM5-155).
    latest_number: Optional[int] = None
    latest_id: Optional[str] = None
    latest_author: str = ""
    #: What was last saved is published (``frozen``: and it may not be saved over).
    published: bool = False

    @property
    def is_latest(self) -> bool:
        """The open version is the work's newest (or the newest cannot be read)."""
        return self.latest_number is None or self.latest_number <= self.number

    @property
    def latest_text(self) -> str:
        """``"latest is v005 by adam"``; "" when the open version is the latest."""
        if self.is_latest:
            return ""
        by = " by %s" % self.latest_author if self.latest_author else ""
        return "latest is v%03d%s" % (self.latest_number, by)

    @property
    def label(self) -> str:
        """``"SH0010 / Animation / v006, yours, also open by Adam since 10:02"``."""
        task = self.path[-1] if self.path else ""
        who = "yours" if self.mine else "by %s" % self.author
        text = "%s / %s / v%03d, %s" % (task, self.category, self.number, who)
        if self.published:
            text += ", published"
        if not self.is_latest:
            text += ", " + self.latest_text
        if self.open_by:
            text += ", also open by " + ", ".join(o.text for o in self.open_by)
        return text

    @property
    def long_label(self) -> str:
        parts = list(self.path) + [self.category, self.work_name, "v%03d" % self.number]
        return " / ".join(parts)


@dataclasses.dataclass(frozen=True)
class CategoryChoice:
    """A category a new work can go into, labelled ``subproject / task / category``."""

    category_id: str
    label: str


#: How long a DCC that is closing keeps sending (seconds); the rest stays queued.
EXIT_SEND_BUDGET = 30.0
_EXIT_SESSIONS: "weakref.WeakSet" = weakref.WeakSet()
_EXIT_HOOK = [False]


def _send_all_on_exit() -> None:
    """``atexit``: every live session sends what it can (``Session.send_on_exit``)."""
    seen = set()
    for session in list(_EXIT_SESSIONS):
        key = id(session.engine)
        if key in seen:
            continue
        seen.add(key)
        session.send_on_exit()


def _watch_exit(session: "Session") -> None:
    _EXIT_SESSIONS.add(session)
    if not _EXIT_HOOK[0]:
        atexit.register(_send_all_on_exit)
        _EXIT_HOOK[0] = True


def _saved_text(record: Any, number: Optional[int] = None) -> str:
    """``Saved v008.``, or where it is when it was saved on this machine (decision 0014)."""
    number = int(record.body.get("number", 0)) if number is None else number
    if record.body.get("storage") == "local":
        return "Saved v%03d on this machine (not sent to the studio)." % number
    return "Saved v%03d." % number


@dataclasses.dataclass
class ActionResult:
    """What an action did, for the hub or the DCC's message to show."""

    action: str
    ok: bool
    message: str
    #: The work version record written or saved over, if any.
    work_version: Any = None
    #: The publish version record, for ``publish``.
    publish_version: Any = None
    #: Set when ``save`` had to become New Version: the engine's reason.
    increment_reason: Optional[str] = None
    details: List[str] = dataclasses.field(default_factory=list)
    error: Optional[BaseException] = None
    #: For ``validate``, ``fix`` and ``select``: one entry per validator (``check_entry``).
    checks: List[dict] = dataclasses.field(default_factory=list)
    #: For ``validate``: the saved scene's hash the checks ran on (a later change makes
    #: them stale in the publish window).
    scene_hash: Optional[str] = None
    #: For ``ingest``: the ingestor that ran, and the element's role and path.
    ingested: Optional[dict] = None
    #: For ``create_preview``: the ``preview`` annotation written on the work version.
    preview: Any = None

    @property
    def fell_back(self) -> bool:
        return self.increment_reason is not None


def _belongs_elsewhere(extractor: str, dcc: str) -> bool:
    """Whether a category's extractor that is not loaded here ships only with other
    DCCs (Trigger's ``rig`` and ``rig_extras`` in a Maya Rig publish): nothing is
    missing, so the publish does not say so. One this DCC ships, or nobody does, is."""
    from tik_bridge.plugins import shipped_for

    owners = shipped_for("extract", extractor)
    return bool(owners) and str(dcc or "").lower() not in owners


def _name_unavailable(names, dcc: str, out: List[str]) -> None:
    """A line in ``out`` for each plugin of a publish that is not loaded in ``dcc``."""
    for name in names:
        if not _belongs_elsewhere(str(name), dcc):
            out.append("%s is not available in %s." % (name, dcc))


def _increment_version_required():
    from tik_manager5.core.errors import IncrementVersionRequired

    return IncrementVersionRequired


class Session:
    """The scene actions for one DCC handler over one engine.

    ``runner`` is a ``tik_manager5.workflows.WorkflowRunner``, a
    ``tik_manager5.plugins.PublishRunner`` (run as a workflow runner), or anything with
    ``context``/``validate``/``extract`` (published without workflows). When omitted, a
    ``WorkflowRunner`` is built from the installed plugins if ``tik_manager5.plugins``
    imports; with no extractors for this DCC the publish falls back to copying the scene
    file.
    """

    def __init__(
        self,
        engine,
        handler,
        runner=None,
        hub_command: Optional[str] = None,
        launcher: Optional[Callable[[List[str], dict], Any]] = None,
        hub_finder: Optional[Callable[[], Optional[List[str]]]] = None,
    ):
        self.engine = engine
        self.handler = handler
        self._runner = runner
        self._runner_checked = runner is not None
        #: The project the plugins were loaded for (None: a runner handed in).
        self._runner_root = None
        #: Plugins that did not load, said on every publish (never skipped silently).
        self.plugin_errors = []
        self.hub_command = hub_command if hub_command is not None else os.environ.get(HUB_ENV)
        self._launcher = launcher or _spawn
        self._hub_finder = hub_finder or find_hub_command
        #: The work this session holds a presence note for, the work version the note
        #: names, and when it was last written (``clock``). Actions write it on the DCC's
        #: main thread, ``scene_presence`` on its own: one at a time.
        self.presence_work: Optional[str] = None
        self.presence_version: Optional[str] = None
        self.presence_at = float("-inf")
        self.clock: Callable[[], float] = time.monotonic
        self._presence_lock = threading.RLock()
        #: The last result of each validator ``validate`` ran: ``fix`` and ``select`` use it.
        self._checked: dict = {}
        #: The running (or last) publish's step events, for the publish window.
        self.progress: List[dict] = []
        self._sealed: List[str] = []
        #: The work version ``_seal`` last found to be its recorded scene hash.
        self._verified_scene: Optional[str] = None
        self._publish_options: dict = {"skip": [], "settings": {}}
        #: The publish element open read-only (``open_read_only``), while it is open.
        self._read_only: Optional[dict] = None
        #: Ingests into a scene that is not a work version yet, ``(scene key, input id)``:
        #: recorded on the work version that scene becomes (TM5-175).
        self._unsaved_inputs: List[Tuple[str, str]] = []
        #: ``context()`` by scene path while ``reusing_context`` is open, else None.
        self._context_memo: Optional[dict] = None
        _watch_exit(self)
        registry = getattr(runner, "registry", None)
        hooks = getattr(engine, "hooks", None)
        if registry is not None and hooks is not None:  # its hooks run on saves too
            hooks.use(registry)

    # -- context ------------------------------------------------------------------------

    def context(self) -> Optional[SessionContext]:
        """Where the open scene is, or None if it is not a work version of this project."""
        scene = self.handler.get_scene_file()
        if not scene:
            return None
        memo = self._context_memo
        if memo is not None and scene in memo:
            return memo[scene]
        self.engine.refresh()  # another machine may have published this work version
        opened = self.engine.context_for_path(scene, refresh=False)  # just refreshed
        found = None
        if opened is not None:
            found = self._context_for(self.engine.get(opened.work_version_id))
        if memo is not None:
            memo[scene] = found
        return found

    @contextlib.contextmanager
    def reusing_context(self):
        """Within the block, ``context()`` works the open scene out once (one refresh, one
        presence read) and gives the same answer again: for one read of the scene, such
        as the host's ``dcc.state``. Outside it, every call reads the share afresh."""
        if self._context_memo is not None:  # an outer block already holds one
            yield
            return
        self._context_memo = {}
        try:
            yield
        finally:
            self._context_memo = None

    def _context_for(self, work_version, presence: bool = True) -> SessionContext:
        """``presence``: read who else has the work open (a listing of the share); False
        leaves ``open_by`` empty, for callers that never show it."""
        index = self.engine.index
        work = index.get(work_version.parent_id)
        category = index.get(work.parent_id)
        task = index.get(category.parent_id)
        subprojects = [
            index.label(r.id) for r in index.ancestors(task.id) if r.kind == "subproject"
        ]
        subprojects.reverse()
        author = work_version.body.get("author", "")
        return SessionContext(
            work_version_id=work_version.id,
            work_id=work.id,
            category_id=category.id,
            task_id=task.id,
            number=int(work_version.body.get("number", 0)),
            author=author,
            mine=_is_me(self.engine.principal, author),
            frozen=self.engine.is_frozen(work_version.id),
            published=self.engine.is_published(work_version.id),
            path=subprojects + [index.label(task.id)],
            category=index.label(category.id),
            work_name=index.label(work.id),
            scene_path=work_version.body.get("scene_path", ""),
            file_format=work_version.body.get("file_format", ""),
            open_by=tuple(self.others(work.id)) if presence else (),
            **self._latest_of(work.id),
        )

    def _latest_of(self, work_id: str) -> dict:
        """``latest_number``, ``latest_id`` and ``latest_author`` of a work. Never raises."""
        try:
            latest = self.engine.index.latest_work_version(work_id)
        except Exception as exc:
            LOG.debug("could not read the latest version of %s: %s", work_id, exc)
            return {}
        if latest is None:
            return {}
        return {
            "latest_number": int(latest.body.get("number", 0)),
            "latest_id": latest.id,
            "latest_author": str(latest.body.get("author", "")),
        }

    def others(self, work_id: str) -> List[OpenByOther]:
        """Who else has ``work_id`` open. Empty when presence cannot be read."""
        try:
            seen = self.engine.who_has_open(work_id)
        except Exception as exc:  # presence is advisory; never break the caller
            LOG.debug("could not read presence of %s: %s", work_id, exc)
            return []
        return [
            OpenByOther(
                user=o.user,
                name=o.name,
                host=o.presence.host,
                since=_clock(o.since),
                state=o.state,
            )
            for o in seen
        ]

    def context_label(self) -> str:
        ctx = self.context()
        if ctx is not None:
            return ctx.label
        read_only = self.read_only()
        if read_only is not None:
            return read_only["label"]
        if self.handler.get_scene_file():
            return "Not a Tik Manager work version"
        return "Untitled scene"

    def categories(self) -> List[CategoryChoice]:
        """Every category in the project, labelled by its place, for the Save New Work picker."""
        index = self.engine.index
        index.refresh()
        out = []
        for category in index.records("category"):
            if index.is_deleted(category.id):
                continue
            task = index.find(category.parent_id or "")
            if task is None or index.is_deleted(task.id):
                continue
            # A deleted subproject takes everything under it out of the listings.
            chain = [r for r in index.ancestors(task.id) if r.kind == "subproject"]
            if any(index.is_deleted(r.id) for r in chain):
                continue
            names = [index.label(r.id) for r in chain]
            names.reverse()
            names += [index.label(task.id), index.label(category.id)]
            out.append(CategoryChoice(category.id, " / ".join(names)))
        return sorted(out, key=lambda c: c.label.lower())

    def _file_format(self, ctx: Optional[SessionContext]) -> Optional[str]:
        """Keep the open scene's format when the handler can save it."""
        scene = self.handler.get_scene_file()
        ext = os.path.splitext(scene)[1].lower() if scene else ""
        if not ext and ctx is not None:
            ext = ctx.file_format.lower()
        formats = [f.lower() for f in self.handler.formats]
        return ext if ext and ext in formats else None

    # -- presence -------------------------------------------------------------------------

    @property
    def heartbeat_interval(self) -> float:
        """Seconds between ``heartbeat`` calls while a work is open."""
        return float(getattr(self.engine, "heartbeat_interval", 60.0))

    def _track(self, work_id: str, work_version_id: Optional[str]) -> None:
        """Hold a presence note for ``work_id`` (and only it). Never raises."""
        with self._presence_lock:
            self.presence_at = self.clock()  # also when it fails: tried again in an interval
            try:
                if self.presence_work == work_id:
                    self.engine.heartbeat(work_id, work_version_id=work_version_id)
                    self.presence_version = work_version_id
                    return
                if self.presence_work is not None:
                    self.engine.close_presence(self.presence_work)
                    self.presence_work = self.presence_version = None
                self.engine.open_presence(
                    work_id, work_version_id=work_version_id, dcc=self.handler.name
                )
                self.presence_work, self.presence_version = work_id, work_version_id
            except Exception as exc:  # presence is advisory
                LOG.debug("presence for %s failed: %s", work_id, exc)

    def follow(self, ctx: Optional[SessionContext]) -> None:
        """The open scene is ``ctx``: move this user's note there, or clear it (None: an
        untitled or foreign scene). Writes nothing when the note already says so. Asks the
        DCC nothing, so any thread may call it. Never raises."""
        with self._presence_lock:
            if ctx is None:
                self.close()
            elif (self.presence_work, self.presence_version) != (ctx.work_id, ctx.work_version_id):
                self._track(ctx.work_id, ctx.work_version_id)

    def heartbeat(self) -> None:
        """Keep this user's presence note fresh, if there is one: one small write, on any
        thread. Never raises."""
        with self._presence_lock:
            if self.presence_work is not None:
                self._track(self.presence_work, self.presence_version)

    def close(self) -> None:
        """Clear this user's presence note (the hub left or the DCC is closing). Never
        raises."""
        with self._presence_lock:
            work_id, self.presence_work, self.presence_version = self.presence_work, None, None
            if work_id is None:
                return
            try:
                self.engine.close_presence(work_id)
            except Exception as exc:
                LOG.debug("could not clear presence of %s: %s", work_id, exc)

    def set_project(self) -> List[str]:
        """Point the DCC at this project (``handler.set_project_context``), with every other
        mount of the projects root mapped to this machine's (the ``paths`` settings).
        Returns what changed; a DCC that cannot set it is not an error."""
        setter = getattr(self.handler, "set_project_context", None)
        if setter is None:
            return []
        remap = {}
        root_map = getattr(self.engine, "root_map", None)
        if callable(root_map):
            try:
                roots = root_map()
                local = roots.local
                if local:
                    remap = {alias: local for alias in roots.aliases if alias != local}
            except Exception as exc:  # unreadable settings: no remap
                LOG.debug("path roots unavailable: %s", exc)
        try:
            return list(setter(str(self.engine.project_root), remap) or [])
        except Exception as exc:
            return ["Could not set the project: %s" % exc]

    # -- actions ------------------------------------------------------------------------------

    @_one_action
    def save(self, notes: str = "") -> ActionResult:
        """Save over the open work version, or increment the version when the engine requires it."""
        ctx = self.context()
        if ctx is None and self.read_only() is not None:
            return self._refuse_read_only("save")
        if ctx is None:
            return ActionResult(
                "save",
                False,
                "This scene is not a Tik Manager work version yet. Use Save New Work to start one.",
            )
        refused = self._preflight_refusal("save", ctx.work_id, "save")
        if refused is not None:
            return refused
        increment_version_required = _increment_version_required()
        project = self.set_project()
        self._load_hooks()
        try:
            record = self.engine.save(ctx.work_version_id, self.handler)
        except increment_version_required as exc:
            reason = getattr(exc, "reason", str(exc))
            result = self._increment_version(ctx, notes, action="save")
            if result.ok:
                result.details = project + result.details
                result.increment_reason = reason
                result.message = "Save became New Version: %s. %s" % (
                    reason,
                    _saved_text(result.work_version),
                )
                result = self._quick_checks(result)
            return result
        except Exception as exc:
            return _failed("save", exc)
        self._track(ctx.work_id, ctx.work_version_id)
        return self._quick_checks(
            ActionResult(
                "save",
                True,
                _saved_text(record, ctx.number),
                work_version=record,
                details=project + self._mismatches(ctx.work_id) + self._hook_lines(),
            )
        )

    def send_on_exit(self, budget: float = EXIT_SEND_BUDGET) -> Optional[str]:
        """The DCC is closing (decision 0014, ``send_on_close``): queue every version this
        artist saved on this machine and never sent, and send for up to ``budget``
        seconds. A send cut short is given back to the queue and its temp removed; the hub
        or ``tik local run`` resumes it. Returns a sentence, or None when nothing was to
        send. Never raises."""
        if getattr(self.engine, "run_transfers", None) is None:
            return None  # an engine without local work (a remote one)
        try:
            found = self.engine.localization(fresh=True)
            if not (found.enabled and found.send_on_close):
                return None
            if not self.engine.queue_unsent():
                return None
            results = self.engine.run_transfers(budget_seconds=budget)
        except Exception as exc:
            LOG.warning("could not send on close: %s", exc)
            return "Could not send on close: %s" % exc
        sent = sum(1 for r in results if r.get("ok"))
        from tik_manager5.localization.queue import ACTIVE

        left = len(self.engine.transfer_jobs(ACTIVE))
        if sent:
            text = "Sent %d version(s) to the studio on close." % sent
        else:
            text = "Nothing was sent on close."
        if left:
            text += " %d left in the queue; the hub sends them." % left
        LOG.info(text)
        return text

    @_one_action
    def increment_version(self, notes: str = "", file_format: Optional[str] = None) -> ActionResult:
        """TM4's Increment Version: save the next work version of the open work. A scene
        open read-only from a publish (or a publish's own file) is saved as the next
        work version of the work it was published from (Arda, 13 Dec 2026: New Version
        works on a publish too), which says where it came from."""
        ctx = self.context()
        if ctx is None:
            published = self._open_publish_version()
            if published is not None:
                return self._quick_checks(self._version_of_publish(published, notes, file_format))
        if ctx is None:
            return ActionResult(
                "increment_version",
                False,
                "This scene is not a Tik Manager work version yet. Use Save New Work to start one.",
            )
        return self._quick_checks(self._increment_version(ctx, notes, file_format=file_format))

    def _open_publish_version(self) -> Optional[str]:
        """The publish version the open scene is: the one open read-only, or the one
        whose element the scene file is; None for anything else."""
        held = self.read_only()
        if held is not None:
            return str(held["publish_version_id"])
        try:
            scene = self.handler.get_scene_file()
            found = self.engine.item_at(scene) if scene else None
        except Exception as exc:  # a scene outside the project is no publish
            LOG.debug("could not say what the open scene is: %s", exc)
            return None
        if found and found.get("kind") == "publish_version":
            return str(found["id"])
        return None

    def _version_of_publish(
        self, publish_version_id: str, notes: str, file_format: Optional[str]
    ) -> ActionResult:
        """The open scene saved as the next work version of the work the publish
        version came from, derived from it."""
        action = "increment_version"
        try:
            published = self.engine.get(publish_version_id)
            source = self.engine.get(str(published.body.get("work_version_id") or ""))
        except Exception as exc:
            return _failed(action, exc)
        work_id = source.parent_id or ""
        refused = self._preflight_refusal(action, work_id, "increment")
        if refused is not None:
            return refused
        project = self.set_project()
        self._load_hooks()
        try:
            record = self.engine.new_work_version(
                work_id,
                self.handler,
                notes,
                derived_from=source.id,
                file_format=file_format or self._file_format(None),
                from_publish_version=publish_version_id,
            )
        except Exception as exc:
            return _failed(action, exc)
        self._forget_read_only()
        self._track(record.parent_id, record.id)
        return ActionResult(
            action,
            True,
            "%s from publish v%03d."
            % (_saved_text(record).rstrip("."), int(published.body.get("number", 0) or 0)),
            work_version=record,
            details=project + self._mismatches(work_id) + self._hook_lines(),
        )

    def _refuse_read_only(self, action: str) -> ActionResult:
        held = self._read_only or {}
        return ActionResult(
            action,
            False,
            "The scene is %s. Use New Version (or Save New Work, Ingest Version) to "
            "keep a copy as a work version." % held.get("label", "read-only"),
        )

    @_one_action
    def ingest_version(
        self, work_id: str, notes: str = "", file_format: Optional[str] = None
    ) -> ActionResult:
        """TM4's Ingest Version: save the open scene, whatever it is, as the next work version
        of ``work_id``."""
        refused = self._preflight_refusal("ingest_version", work_id, "ingest")
        if refused is not None:
            return refused
        ctx = self.context()
        source = self._ingest_source()
        project = self.set_project()
        self._load_hooks()
        try:
            record = self.engine.new_work_version(
                work_id,
                self.handler,
                notes,
                derived_from=ctx.work_version_id if ctx is not None else None,
                file_format=file_format or self._file_format(None),
                from_publish_version=self._read_only_source(),
                ingested_from=source,
                ingested=self._held_inputs(),
            )
        except Exception as exc:
            return _failed("ingest_version", exc)
        self._forget_held()
        self._track(record.parent_id, record.id)
        return self._quick_checks(
            ActionResult(
                "ingest_version",
                True,
                _saved_text(record),
                work_version=record,
                details=project + self._mismatches(work_id) + self._hook_lines(),
            )
        )

    # -- pre-flight (TM5-153) ------------------------------------------------------------

    def check(self, action: str = "save", record_id: Optional[str] = None) -> List[dict]:
        """What in the open scene differs from the project before ``action`` (``save``,
        ``increment``, ``ingest``, ``new_work``, ``open``, ``publish``): one dict per
        ``Finding`` (``key``, ``message``, ``scene``, ``expected``, ``fixable``,
        ``blocking``). ``record_id`` defaults to the open work. Never raises: a check that
        cannot run finds nothing."""
        if record_id is None:
            ctx = self.context()
            if ctx is None:
                return []
            record_id = ctx.work_id
        facts = getattr(self.handler, "scene_facts", None)
        preflight = getattr(self.engine, "preflight", None)
        if facts is None or preflight is None:
            return []
        try:
            return [f.to_dict() for f in preflight(record_id, facts(), action)]
        except Exception as exc:
            LOG.debug("pre-flight of %s failed: %s", record_id, exc)
            return []

    def _preflight_refusal(self, action: str, record_id: str, check: str):
        """An ActionResult refusing ``action`` when a pre-flight finding blocks it, else
        None. Its ``details`` list every finding, so the artist is told what to fix."""
        found = self.check(check, record_id)
        blocking = [f for f in found if f.get("blocking")]
        if not blocking:
            return None
        return ActionResult(
            action,
            False,
            "The project blocks this until the scene matches: %s"
            % " ".join(f["message"] for f in blocking),
            details=[f["message"] for f in found],
        )

    def apply_project_settings(
        self, record_id: Optional[str] = None, keys: Optional[List[str]] = None
    ) -> ActionResult:
        """Set the open scene's fps, frame range and resolution (or only ``keys``) from the
        metadata of ``record_id``, the open work by default: a pre-flight's Fix, and the
        DCC bar's Apply Project Settings."""
        action = "apply_project_settings"
        if record_id is None:
            ctx = self.context()
            if ctx is None:
                return ActionResult(
                    action, False, "Save this scene as a Tik Manager work version first."
                )
            record_id = ctx.work_id
        values = self.metadata(record_id)
        apply = getattr(self.handler, "apply_metadata", None)
        if not values or apply is None:
            return ActionResult(action, True, "The project sets nothing this DCC can apply.")
        try:
            if keys is None:
                done = list(apply(values))
            else:
                done = list(apply(values, list(keys)))
        except Exception as exc:
            return _failed(action, exc)
        if not done:
            return ActionResult(action, True, "The scene already matches the project.")
        return ActionResult(action, True, "; ".join(done) + ".", details=done)

    def _ingest_source(self) -> Optional[dict]:
        """``{path, sha256, host}`` of the scene Ingest Version takes in (TM5-155): the file
        as it was last saved on disk, hashed before the new version is written. None for
        an untitled scene. Never raises."""
        import hashlib

        from tik_manager5.core.machine import host_name

        try:
            scene = self.handler.get_scene_file()
        except Exception:
            scene = None
        if not scene:
            return None
        out = {"path": str(scene), "host": host_name()}
        try:
            if os.path.isfile(scene):
                digest = hashlib.sha256()
                with open(scene, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1 << 20), b""):
                        digest.update(chunk)
                out["sha256"] = digest.hexdigest()
        except OSError as exc:
            LOG.debug("could not hash %s: %s", scene, exc)
        return out

    def metadata_mismatches(self, record_id: str) -> List[str]:
        """What in the open scene differs from ``record_id``'s metadata (TM4's pre-checks)."""
        return self._mismatches(record_id)

    def _increment_version(
        self,
        ctx: SessionContext,
        notes: str,
        action: str = "increment_version",
        file_format: Optional[str] = None,
    ):
        if action == "increment_version":
            refused = self._preflight_refusal(action, ctx.work_id, "increment")
            if refused is not None:
                return refused
        project = self.set_project() if action == "increment_version" else []
        self._load_hooks()
        try:
            record = self.engine.new_work_version(
                ctx.work_id,
                self.handler,
                notes,
                derived_from=ctx.work_version_id,
                file_format=file_format or self._file_format(ctx),
            )
        except Exception as exc:
            return _failed(action, exc)
        self._track(record.parent_id, record.id)
        return ActionResult(
            action,
            True,
            _saved_text(record),
            work_version=record,
            details=project + self._mismatches(ctx.work_id) + self._hook_lines(),
        )

    @_one_action
    def new_work(
        self,
        category_id: str,
        name: str,
        notes: str = "",
        file_format: Optional[str] = None,
        apply_metadata: bool = True,
    ) -> ActionResult:
        """TM4's Save New Work: save the open scene as work ``name`` in ``category_id``.

        The work is named ``<task>_<category>_<name>`` as TM4 names works, and is
        created when the category has none of that name for this DCC. Unless
        ``apply_metadata`` is false, the scene first takes the fps, frame range and
        resolution the category's task inherits (``details`` says what was set).
        """
        applied: List[str] = self.set_project()
        self._load_hooks()
        try:
            work = self._find_work(category_id, name)
            if apply_metadata:
                applied += self.apply_metadata(category_id)
            # Checked before an empty work is created (TM5-153).
            refused = self._preflight_refusal(
                "new_work", work.id if work is not None else category_id, "new_work"
            )
            if refused is not None:
                refused.details = applied + refused.details
                return refused
            if work is None:
                work = self.engine.create_work(category_id, name, self.handler.name)
            ctx = self.context()
            record = self.engine.new_work_version(
                work.id,
                self.handler,
                notes,
                derived_from=ctx.work_version_id if ctx is not None else None,
                file_format=file_format or self._file_format(None),
                from_publish_version=self._read_only_source(),
                ingested=self._held_inputs(),
            )
        except Exception as exc:
            return _failed("new_work", exc)
        self._forget_held()
        self._track(record.parent_id, record.id)
        return self._quick_checks(
            ActionResult(
                "new_work",
                True,
                _saved_text(record).replace("Saved ", "Saved %s " % work.body.get("name", name), 1),
                work_version=record,
                details=applied + self._hook_lines(),
            )
        )

    @_one_action
    def save_over(self, work_version_id: str) -> ActionResult:
        """Save the open scene over a work version it was not opened from (a tool makes its
        scene again: Auto Face), under the rules of Save; the scene is that version from
        then on. As for a new work, it first takes what the task's metadata says. A version
        that may not change is refused: the caller asks ``Engine.increment_reason`` first
        and saves the next one instead."""
        details: List[str] = self.set_project()
        self._load_hooks()
        try:
            work = self.engine.get(self.engine.get(work_version_id).parent_id)
            details += self.apply_metadata(work.parent_id)
            refused = self._preflight_refusal("save", work.id, "save")
            if refused is not None:
                refused.details = details + refused.details
                return refused
            record = self.engine.save(work_version_id, self.handler)
        except Exception as exc:
            return _failed("save", exc)
        self._forget_held()
        self._track(work.id, work_version_id)
        return self._quick_checks(
            ActionResult(
                "save",
                True,
                _saved_text(record),
                work_version=record,
                details=details + self._hook_lines(),
            )
        )

    @_one_action
    def save_selection_as_work(
        self,
        category_id: str,
        name: str,
        notes: str = "",
        file_format: Optional[str] = None,
    ) -> ActionResult:
        """TM4's Export Selection as Work: save what is selected as the next version of
        work ``name`` in ``category_id`` (v001 of a new one). The open scene keeps its own
        name and unsaved changes, so it stays the work it was and nothing is applied to it."""
        action = "save_selection_as_work"
        if not getattr(self.handler, "can_save_selection", False):
            return ActionResult(
                action, False, "%s cannot export the selection as a work." % self.handler.name
            )
        try:
            count = getattr(self.handler, "selection_count", lambda: None)
            if count() == 0:  # before an empty work is created
                return ActionResult(
                    action, False, "Nothing is selected. Select what to export first."
                )
            ctx = self.context()
            work = self._find_work(category_id, name)
            refused = self._preflight_refusal(
                action, work.id if work is not None else category_id, "new_work"
            )
            if refused is not None:
                return refused
            if work is None:
                work = self.engine.create_work(category_id, name, self.handler.name)
            record = self.engine.new_work_version(
                work.id,
                self.handler,
                notes,
                derived_from=ctx.work_version_id if ctx is not None else None,
                file_format=file_format or self._file_format(None),
                selection=True,
                ingested=self._held_inputs(),
            )
        except Exception as exc:
            return _failed(action, exc)
        return ActionResult(
            action,
            True,
            "Exported the selection as %s v%03d. The open scene stays as it was."
            % (work.body.get("name", name), record.body["number"]),
            work_version=record,
        )

    def capture_thumbnail(self, version_id: str) -> ActionResult:
        """TM4's Replace Thumbnail from the viewport: capture the DCC's view as the
        thumbnail of a work or publish version (a new image; the old one is kept)."""
        import shutil
        import tempfile

        action = "capture_thumbnail"
        if not getattr(self.handler, "thumbnails_enabled", True):
            return ActionResult(action, False, "%s has no view to capture." % self.handler.name)
        folder = tempfile.mkdtemp(prefix="tik_thumbnail_")
        try:
            path = os.path.join(folder, "view.jpg")
            width, height = self.engine.work_versions.thumbnail_resolution()
            written = self.handler.thumbnail(path, width, height)
            if not written:
                return ActionResult(action, False, "Could not capture the view.")
            self.engine.replace_thumbnail(version_id, written, "viewport")
        except Exception as exc:
            return _failed(action, exc)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return ActionResult(action, True, "Replaced the thumbnail with the current view.")

    # -- previews (TM5-152) ---------------------------------------------------------------

    def _preview_extractor(self):
        """``(runner, plugin)`` of this DCC's ``preview`` extractor; ``plugin`` is None when
        there is none here."""
        runner = self._plugin_runner()
        registry = getattr(runner, "registry", None)
        if registry is None:
            return runner, None
        try:
            return runner, registry.get("extractor", "preview", runner.dcc).plugin()
        except KeyError:
            return runner, None

    def _preview_values(self, runner, plugin, ctx, context) -> dict:
        """The preview extractor's values: its defaults, the studio's, then the category's."""
        configure = getattr(runner, "_configure", None)
        values = dict(configure(plugin, context, None).settings if configure else {})
        if not values:
            values = dict(plugin.default_settings())
        overrides = self.engine.category_definition(ctx.work_version_id).get("settings") or {}
        values.update(overrides.get("preview") or {})
        return values

    @_one_action
    def preview_options(self) -> dict:
        """What Create Preview offers for the open scene: ``cameras`` (every camera the
        extractor sees), ``selected`` (the ones it would use), ``start_frame``,
        ``end_frame``, ``resolution`` and ``label`` (the work and version). ``ok`` is False,
        with a ``message``, when no preview can be made here."""
        ctx = self.context()
        if ctx is None:
            return {"ok": False, "message": "Save this scene as a Tik Manager work version first."}
        runner, plugin = self._preview_extractor()
        if plugin is None:
            return {"ok": False, "message": "%s makes no previews here." % self.handler.name}
        context = runner.context(
            category=ctx.category,
            name=ctx.work_name,
            **self._metadata_args(ctx.work_id),
            preview=self.preview_settings(),
        )
        try:
            values = self._preview_values(runner, plugin, ctx, context)
            cameras = [str(c) for c in plugin.default_settings().get("cameras") or []]
        except Exception as exc:
            return {"ok": False, "message": "%s: %s" % (type(exc).__name__, exc)}
        metadata = context.metadata or {}
        project = dict(context.preview or {})
        resolution = list(values.get("resolution") or [1920, 1080])
        if "resolution" in metadata:
            resolution = list(metadata["resolution"])
        elif resolution == [1920, 1080] and project.get("resolution"):
            resolution = list(project["resolution"])
        ranges = None
        try:
            ranges = self.handler.get_ranges()
        except Exception:
            ranges = None

        def frame(key, attribute):
            if metadata.get(key) is not None:
                return metadata[key]
            if values.get(key) is not None:
                return values[key]
            return getattr(ranges, attribute, None)

        return {
            "ok": True,
            "message": "",
            "work_version_id": ctx.work_version_id,
            "label": "%s v%03d" % (ctx.work_name, int(ctx.number)),
            "cameras": cameras,
            "selected": [str(c) for c in values.get("cameras") or cameras],
            "start_frame": frame("start_frame", "start"),
            "end_frame": frame("end_frame", "end"),
            "resolution": [int(v) for v in resolution[:2]],
            "modified": bool(self.handler.is_modified()),
        }

    @_one_action
    def create_preview(
        self,
        cameras: Optional[List[str]] = None,
        start_frame: Optional[float] = None,
        end_frame: Optional[float] = None,
        resolution: Optional[List[int]] = None,
        label: str = "",
    ) -> ActionResult:
        """TM4's Create Preview: run this DCC's preview extractor (the one a publish runs)
        on the open scene into a new folder of its work version, and record it there. The
        values given win over the category's, the studio's and the extractor's own."""
        action = "create_preview"
        ctx = self.context()
        if ctx is None:
            return ActionResult(
                action, False, "Save this scene as a Tik Manager work version first."
            )
        runner, plugin = self._preview_extractor()
        if plugin is None:
            return ActionResult(action, False, "%s makes no previews here." % self.handler.name)
        try:
            from tik_manager5.plugins.runner import extract_with

            context = runner.context(
                category=ctx.category,
                name=ctx.work_name,
                **self._metadata_args(ctx.work_id),
                preview=self.preview_settings(),
            )
            values = self._preview_values(runner, plugin, ctx, context)
            given = {
                "cameras": list(cameras) if cameras else None,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "resolution": list(resolution) if resolution else None,
            }
            values.update({k: v for k, v in given.items() if v is not None})
            modified = bool(self.handler.is_modified())
            folder = self.engine.new_preview_folder(ctx.work_version_id)
            with _warnings_of("tik_bridge.plugins._preview") as warned:
                outcome = extract_with(plugin, folder, context.with_settings(values))
            if outcome.state != "ok" or not outcome.elements:
                _remove_empty(folder)
                message = outcome.message or "The preview wrote nothing."
                return ActionResult(action, False, message, details=[outcome.detail or ""])
            elements = [(e.role, e.path) for e in outcome.elements]
            settings = {k: values.get(k) for k in ("cameras", "start_frame", "end_frame")}
            settings["resolution"] = values.get("resolution")
            preview = self.engine.record_preview(
                ctx.work_version_id,
                folder,
                elements,
                label=label,
                settings=settings,
                modified=modified,
            )
        except Exception as exc:
            return _failed(action, exc)
        movies = [p for _r, p in elements if str(p).lower().endswith(_VIDEO)]
        made = "a movie" if movies else "the images"
        message = "Made a preview of %s v%03d (%s)." % (
            ctx.work_name,
            int(ctx.number),
            made,
        )
        if not movies and warned:
            # The video was asked for but not made: say why instead of only logging it.
            message += " " + " ".join(warned)
        if modified:
            message += " The scene has unsaved changes: the preview shows them."
        return ActionResult(action, True, message, preview=preview)

    # -- metadata -------------------------------------------------------------------------

    def metadata(self, record_id: str) -> dict:
        """The resolved metadata ``{key: value}`` of a record (a category or work sees its
        task's). Empty when it cannot be read: metadata never blocks an action."""
        return self._metadata_args(record_id)["metadata"]

    def _metadata_args(self, record_id: str) -> dict:
        """``metadata`` and ``metadata_from`` of a record for a plugin context, from one
        resolve (each resolve reads every event log on the share). ``metadata_from`` names
        the record that set each key (``{"start_frame": "SH010"}``), for the settings'
        sources (TM5-169). Each is empty when it cannot be read."""
        try:
            resolved = self.engine.metadata(record_id)
        except Exception as exc:
            LOG.debug("could not read the metadata of %s: %s", record_id, exc)
            return {"metadata": {}, "metadata_from": {}}
        try:
            values = dict(resolved.values)
        except Exception as exc:
            LOG.debug("could not read the metadata of %s: %s", record_id, exc)
            values = {}
        try:
            sources = {item.key: str(item.source.label or item.source.kind) for item in resolved}
        except Exception as exc:
            LOG.debug("could not read the metadata sources of %s: %s", record_id, exc)
            sources = {}
        return {"metadata": values, "metadata_from": sources}

    def plugin_layers(self) -> list:
        """The studio's and the project's ``plugins`` settings, as the runner's layers
        (TM5-169). Empty when they cannot be read: plugins then use their defaults."""
        try:
            return self.engine.settings().plugin_layers()
        except Exception as exc:
            LOG.debug("could not read the plugin settings: %s", exc)
            return []

    def no_movie_note(self) -> str:
        """Why a publish's preview, which the project wants as a video, has only its
        images; "" when the project wants images. Create Preview says it from the
        preview's own warnings."""
        preview = self.preview_settings()
        if preview.get("format", "video") == "image" or not preview.get("post_conversion", True):
            return ""
        from tik_manager5 import media

        if media.find_ffmpeg(str(preview.get("ffmpeg_path") or "") or None) is None:
            return "No movie: " + media.FFMPEG_MISSING
        return "No movie: ffmpeg could not convert the images; the log says why."

    def preview_settings(self) -> dict:
        """The project's preview settings (resolution, HUDs, ffmpeg...). Empty when they
        cannot be read: previews then use their own defaults."""
        try:
            return dict(self.engine.settings().section("preview"))
        except Exception as exc:
            LOG.debug("could not read the preview settings: %s", exc)
            return {}

    def apply_metadata(self, record_id: str) -> List[str]:
        """Set the open scene's fps, frame range and resolution from ``record_id``'s
        metadata. Returns what was set, one line each. Never raises."""
        values = self.metadata(record_id)
        if not values:
            return []
        apply = getattr(self.handler, "apply_metadata", None)
        if apply is None:
            return []
        try:
            return list(apply(values))
        except Exception as exc:
            LOG.warning("could not apply metadata: %s", exc)
            return ["Could not apply the project's metadata: %s" % exc]

    def _mismatches(self, work_id: str) -> List[str]:
        """TM4's metadata pre-check after a save: what in the scene differs. Never raises."""
        check = getattr(self.handler, "metadata_mismatches", None)
        values = self.metadata(work_id) if check is not None else {}
        if not values:
            return []
        try:
            return list(check(values))
        except Exception as exc:
            LOG.debug("metadata check failed: %s", exc)
            return []

    def _find_work(self, category_id: str, name: str):
        from tik_manager5.engine import naming

        category = self.engine.get(category_id)
        task = self.engine.get(category.parent_id)
        full_name = naming.construct_work_name(
            task.body.get("name", ""), category.body.get("name", ""), name.strip()
        )
        key = naming.collision_key(full_name)
        dcc = naming.collision_key(self.handler.name)
        for work in self.engine.children(category_id, "work"):
            if (
                naming.collision_key(work.body.get("name", "")) == key
                and naming.collision_key(work.body.get("dcc", "_")) == dcc
            ):
                return work
        return None

    @_one_action
    def publish(
        self,
        notes: str = "",
        ignore: Union[Mapping[str, str], Sequence[str]] = (),
        skip: Sequence[str] = (),
        settings: Optional[Mapping[str, Mapping[str, Any]]] = None,
        tracker: Optional[Mapping[str, str]] = None,
        workflow: Optional[str] = None,
    ) -> ActionResult:
        """TM4's Publish Scene: add a publish version of the open work version to its work's
        publish. A publish always comes from a sealed work version (TM5-106): unsaved
        changes, a scene file changed outside Tik Manager, or a validator's fix are saved
        over the open work version first (decision 0017; a published or someone else's
        work version has them saved as a new one, with the publish notes), and the publish
        comes from that one, so its backlink is exact.

        ``ignore`` is ``{validator: reason}``: the failed validators the artist chose to
        ignore, and why. The engine refuses an ignore without a reason, and records every
        validator's result on the publish version (decision 0012). ``skip`` names optional
        extracts the artist switched off, ``settings`` the artist's values per extract for
        this publish. All three name a workflow's step by its id, or every step of a plugin
        by the plugin's name; a name that is a step's id means that step only.

        ``tracker`` is ``{tracker: status}``: the status each linked production tracker's
        task moves to ("" leaves it; left out, the link's own). ``workflow`` names the publish
        workflow to run instead of the one the category selects (``tik publish --workflow``,
        TM5-109; ``default`` is the built-in one). Each step's progress goes
        to ``self.progress`` as it runs."""
        options = {}
        if tracker:
            options["tracker"] = {str(k): str(v or "") for k, v in tracker.items()}
        self.engine.publish_options = options
        try:
            return self._publish(notes, ignore, skip, settings, workflow)
        finally:
            self.engine.publish_options = {}
            self._publish_options["workflow"] = None

    def _publish(self, notes, ignore, skip, settings, workflow=None):
        self.progress = []
        self._publish_options = {
            "skip": list(skip or ()),
            "settings": dict(settings or {}),
            "workflow": workflow or None,
        }
        ctx = self.context()
        if ctx is None:
            return ActionResult(
                "publish",
                False,
                "Save this scene as a Tik Manager work version before publishing.",
            )
        reasons = _ignore_reasons(ignore)
        missing = sorted(name for name, reason in reasons.items() if not reason)
        if missing:
            return ActionResult(
                "publish",
                False,
                "Say why %s may be ignored; nothing was published." % ", ".join(missing),
            )
        ignore = list(reasons)
        details = []
        self._sealed = []
        named = self._publish_options.get("workflow")
        if named and _as_workflow_runner(self._plugin_runner()) is None:
            return ActionResult(
                "publish",
                False,
                "The workflow %r cannot run: no publish plugins are loaded in %s. "
                "Nothing was published." % (named, self.handler.name),
            )
        ctx, failed = self._seal(ctx, notes, details)
        if failed is not None:
            return failed
        runner = self._plugin_runner()
        try:
            workflow_runner = _as_workflow_runner(runner)
            if workflow_runner is not None:
                result = self._publish_with_workflow(workflow_runner, ctx, notes, reasons, details)
            elif runner is not None:
                result = self._publish_with_runner(runner, ctx, notes, reasons, details)
            else:
                result = self._publish_scene_copy(ctx, notes)
        except Exception as exc:
            result = _failed("publish", exc)
        result.details = details + list(self.plugin_errors) + result.details
        if result.ok and self._sealed:
            result.message = " ".join([result.message] + self._sealed)
        published = getattr(result, "publish_version", None)
        if result.ok and published is not None and published.body.get("storage") == "local":
            # Cache Publish Files (decision 0014): say where it is.
            result.message += " It is on this machine (not sent to the studio)."
        if result.ok:
            # What the engine's publish hooks said (a production tracker comment, say).
            for line in getattr(self.engine, "publish_messages", None) or []:
                result.details.append(str(line))
        return result

    def _seal(self, ctx, notes, out, fixed=False):
        """``(context, None)`` of a work version the publish may come from: ``ctx`` when
        the scene is what it saved, else a new work version saved now. ``fixed``: the
        validators ran since the last check, so only their changes in the open scene are
        looked for (the file is not hashed again). ``(None, failed result)`` when the
        save failed. Sets ``_verified_scene`` to the work version whose file is known to be
        its recorded hash (it was compared, or just saved)."""
        self._verified_scene = None
        if self.handler.is_modified():
            why = (
                "The validators' fixes changed the scene"
                if fixed
                else "The scene had unsaved changes"
            )
            held = "the validators' fixes" if fixed else "the unsaved changes"
        elif fixed:
            return ctx, None
        else:
            try:
                changed = bool(self.engine.scene_changed(ctx.work_version_id))
            except Exception as exc:  # the engine's commit checks again
                LOG.debug("could not compare the scene of v%03d: %s", ctx.number, exc)
                return ctx, None
            if not changed:
                self._verified_scene = ctx.work_version_id
                return ctx, None
            why = "The file of v%03d changed after it was saved" % ctx.number
            held = "the scene as it is on disk"
        # Publishing says "this is the version I approve" (decision 0017): the changes are
        # saved over the open work version, which the engine re-records, and the publish
        # comes from it. Only a version the engine will not let change (published, someone
        # else's, on another machine) has them saved as the next one.
        self._load_hooks()
        try:
            self.engine.save(ctx.work_version_id, self.handler)
        except _increment_version_required():
            pass
        except Exception as exc:
            return None, _failed("publish", exc)
        else:
            out.append("%s; saved the scene over v%03d to publish from." % (why, ctx.number))
            self._sealed.append("v%03d holds %s." % (ctx.number, held))
            self._verified_scene = ctx.work_version_id
            return ctx, None
        saved = self._increment_version(ctx, notes, action="publish")
        if not saved.ok:
            return None, saved
        sealed = self.context()
        if sealed is None:
            return None, ActionResult("publish", False, "The saved scene could not be found again.")
        out.append("%s; saved the scene as v%03d to publish from." % (why, sealed.number))
        self._sealed.append("v%03d holds %s." % (sealed.number, held))
        self._verified_scene = sealed.work_version_id
        return sealed, None

    def _saves_over(self, ctx) -> bool:
        """Whether ``_seal`` saves unsaved changes over the open work version (decisions
        0017 and 0018), not as the next one. Never raises."""
        try:
            return not self.engine.increment_reason(ctx.work_version_id)
        except Exception as exc:  # the save itself says what is wrong
            LOG.debug("could not tell where v%03d saves: %s", ctx.number, exc)
            return True

    def _load_hooks(self) -> None:
        """Load the plugins before a save, so the save and publish hooks of this DCC's
        plugin folders run (TM5-170). Never raises."""
        try:
            self._plugin_runner()
        except Exception as exc:  # a broken plugin setup never blocks a save
            LOG.debug("could not load the plugins before a save: %s", exc)

    def quick_validators(self, ctx=None, metadata=None) -> List[str]:
        """The scene validators a save runs at once (TM5-108): those a publish of the open
        work version runs (``validator_names``) that say they are ``fast``."""
        runner = self._plugin_runner()
        registry = getattr(runner, "registry", None)
        if registry is None:
            return []
        out = []
        for name in self.validator_names(ctx, metadata):
            try:
                info = registry.get("validator", name, runner.dcc)
            except KeyError:
                continue
            if getattr(info.plugin, "fast", False) and getattr(info.plugin, "target", "") in (
                "scene",
                "",
            ):
                out.append(name)
        return out

    def _quick_checks(self, result: ActionResult) -> ActionResult:
        """Validate while you work (TM5-108): after a save, run the fast validators on the
        saved scene, keep their results for Fix and Select, record them on the work version
        (``Engine.record_checks``) and say how many issues they found. Advisory: it never
        changes whether the save worked, and it never raises."""
        record = result.work_version
        if not result.ok or record is None:
            return result
        try:
            ctx = self._context_for(self.engine.get(record.id), presence=False)
            resolved = self._metadata_args(ctx.work_id)
            quick = self.quick_validators(ctx, resolved["metadata"])
            if not quick:
                return result
            runner = self._plugin_runner()
            context = runner.context(
                category=ctx.category,
                name=ctx.work_name,
                **resolved,
                preview=self.preview_settings(),
            )
            checks = [
                self._check(runner, context, name, settings=settings, step=step, when=when)
                for step, name, settings, when in self._scene_checks(ctx, context.metadata)
                if name in quick
            ]
            scene = self._recorded_scene_hash(ctx)  # the save has just hashed the file
            self.engine.record_checks(record.id, checks, scene.split(":", 1)[-1] if scene else None)
        except Exception as exc:  # advisory: a broken check never fails a save
            LOG.warning("quick checks after the save failed: %s", exc)
            return result
        result.checks = checks
        issues = [c for c in checks if c["state"] in ("failed", "warning")]
        if issues:
            result.details.append(
                "%d issue%s: %s. Fix them now or in the publish."
                % (
                    len(issues),
                    "" if len(issues) == 1 else "s",
                    ", ".join("%s (%s)" % (c["label"], c["message"] or c["state"]) for c in issues),
                )
            )
        return result

    def _hook_lines(self) -> List[str]:
        """What the post-save hooks said (a failed one included), for the artist."""
        return [str(line) for line in getattr(self.engine, "hook_messages", None) or []]

    def _plugin_runner(self):
        """The publish runner for this DCC: entry-point plugins, then Tik Manager's own
        plugins for this DCC (``tik_bridge.plugins``), then the studio, project and user
        plugin folders (``tik_manager5.plugins.folders``). Loaded once per project;
        None when no plugin runs here (the publish copies the scene file)."""
        root = str(self.engine.project_root)
        if self._runner_checked and self._runner_root in (None, root):
            if self._runner is not None:  # settings may have changed since it loaded
                self._runner.plugin_settings = self.plugin_layers()
            return self._runner
        self._runner_checked = True
        self._runner_root = root
        self._runner = None
        self.plugin_errors = []
        try:
            from tik_bridge.plugins import builtin_folders
            from tik_manager5.plugins import (
                PluginRegistry,
                SceneCopy,
                default_plugin_folders,
                load_plugins,
            )
            from tik_manager5.workflows import WorkflowRunner
        except ImportError:
            return None
        dcc = self.handler.name
        registry = PluginRegistry()
        try:
            folders = builtin_folders(dcc) + default_plugin_folders(root)
            load_plugins(registry, dcc, root, folders=folders)
        except Exception as exc:  # a broken setup never blocks the scene-copy publish
            LOG.warning("could not load publish plugins: %s", exc)
            self.plugin_errors.append("Publish plugins: %s" % exc)
        for error in registry.errors:
            LOG.warning(
                "plugin %s did not load: %s\n%s", error.source, error.message, error.traceback
            )
            self.plugin_errors.append("Plugin %s did not load: %s" % (error.source, error.message))
        hooks = getattr(self.engine, "hooks", None)
        if hooks is not None:  # save and publish hooks of this DCC's folders (TM5-170)
            hooks.use(registry)
        if not [i for i in registry.plugins(None, dcc) if i.kind != "extension"]:
            return None
        if not registry.plugins("extractor", dcc):
            registry.register(SceneCopy, origin="builtin")
        self._runner = WorkflowRunner(
            registry, dcc, dcc_handler=self.handler, transport=self._transport()
        )
        self._runner.plugin_settings = self.plugin_layers()
        return self._runner

    def _transport(self):
        """The plugins' file access: ``LocalCacheTransport`` (decision 0014), so ingestors
        read this machine's copies and pull what is missing; None (the filesystem) for an
        engine without local work."""
        if getattr(self.engine, "local", None) is None:
            return None
        try:
            from tik_manager5.localization.transport import LocalCacheTransport
        except ImportError:
            return None
        return LocalCacheTransport(self.engine)

    # -- checks --------------------------------------------------------------------------

    def validator_names(self, ctx=None, metadata=None) -> List[str]:
        """The scene validators a publish of the open work version runs, in order: those of
        the workflow file it runs (``_selected_file``), else the category's ``validations``
        when its definition lists validations or extracts (an empty list means none run, as
        the publish's category workflow does), else every validator enabled by default here
        (a category nobody defined, or one set to run everything). ``metadata`` as in
        ``_selected_file``."""
        ctx = ctx or self.context()
        if ctx is not None:
            workflow = self._selected_file(ctx, metadata)
            if workflow is not None:
                steps = _scene_validator_steps(workflow, self._plugin_runner())
                return list(dict.fromkeys(step.plugin for step in steps))
            definition = self.engine.category_definition(ctx.work_version_id)
            if "validations" in definition or "extracts" in definition:
                return [str(name) for name in definition.get("validations") or ()]
        runner = self._plugin_runner()
        registry = getattr(runner, "registry", None)
        if registry is None:
            return []
        return [
            info.name
            for info in registry.plugins("validator", runner.dcc)
            if info.plugin.enabled_by_default and getattr(info.plugin, "target", "scene") == "scene"
        ]

    def _scene_checks(self, ctx, metadata=None, name: Optional[str] = None) -> list:
        """``(step, validator, settings, condition)`` of each check a publish of ``ctx`` runs
        on the scene, in order: a workflow file's steps with their own settings and conditions,
        else the category's validators, named by themselves, with the category's settings and
        no condition. ``name`` keeps one step, or every step of one validator. ``metadata`` as
        in ``_selected_file``."""
        workflow = self._selected_file(ctx, metadata)
        if workflow is None:
            settings = self.engine.category_definition(ctx.work_version_id).get("settings") or {}
            names = [name] if name else self.validator_names(ctx, metadata)
            return [(n, n, settings.get(n), None) for n in names]
        found = [
            (step.id, step.plugin, step.settings, step.when)
            for step in _scene_validator_steps(workflow, self._plugin_runner())
        ]
        if not name:
            return found
        return (
            [c for c in found if c[0] == name]
            or [c for c in found if c[1] == name]
            or [(name, name, None, None)]
        )

    @_one_action
    def validate(self, plugin: Optional[str] = None) -> ActionResult:
        """Run one scene validator, or all of them, without publishing (the publish
        window's Validate). ``plugin`` is a validator's name, or the id of its step in the
        workflow file the publish runs. Each result is in ``checks``; a step whose condition
        does not hold is not run and reads ``skipped``, as the publish records it."""
        ctx = self.context()
        if ctx is None:
            return ActionResult(
                "validate", False, "Save this scene as a Tik Manager work version first."
            )
        resolved = self._metadata_args(ctx.work_id)
        try:
            wanted = self._scene_checks(ctx, resolved["metadata"], plugin)
        except Exception as exc:  # the selected workflow file is missing or broken
            return _failed("validate", exc)
        runner = self._plugin_runner()
        context = None
        if runner is not None:
            context = runner.context(
                category=ctx.category,
                name=ctx.work_name,
                **resolved,
                preview=self.preview_settings(),
            )
        checks = [
            self._check(runner, context, name, settings=settings, step=step, when=when)
            for step, name, settings, when in wanted
        ]
        ran = [c for c in checks if c["state"] != "skipped"]
        failed = [n for n, c in zip(_check_names(checks), checks) if c["state"] == "failed"]
        if not checks:
            message = "No validators run here."
        elif failed:
            message = "%d of %d checks failed: %s." % (len(failed), len(ran), ", ".join(failed))
        elif ran:
            message = "All %d checks passed." % len(ran)
        else:
            message = "No check ran:"
        skipped = len(checks) - len(ran)
        if skipped:
            message += " %d %s skipped." % (skipped, "was" if skipped == 1 else "were")
        result = ActionResult(
            "validate", not failed, message, checks=checks, scene_hash=self._scene_hash(ctx)
        )
        result.details = list(self.plugin_errors)
        return result

    def fix(self, plugin: str) -> ActionResult:
        """Run a validator's fix on what it last found, then report its new result.
        ``plugin`` as in ``validate``."""
        return self._act_on_check("fix", plugin)

    def select(self, plugin: str) -> ActionResult:
        """Select in the scene what a validator last found. ``plugin`` as in ``validate``."""
        return self._act_on_check("select", plugin)

    def _act_on_check(self, action: str, plugin: str) -> ActionResult:
        found = self._checked.get(plugin)
        if found is None:
            # A step nothing is remembered of is checked first: what another step of its
            # validator found is not its own.
            is_step = self._is_check_step(plugin)
            found = None if is_step else self._last_check(plugin)
        if found is None:
            checked = self.validate(plugin)
            found = self._checked.get(plugin) if is_step else self._last_check(plugin)
            if found is None:  # not loaded here, or it crashed
                checks = checked.checks or [check_entry(plugin, plugin, "unavailable")]
                why = checks[0]["message"] or "Nothing to %s." % action
                return ActionResult(
                    action, False, "%s: %s" % (checks[0]["label"], why), checks=checks
                )
        entry, result = dict(found[0]), found[1]
        call = getattr(result, action, None)
        if call is None:
            verb = "fix" if action == "fix" else "select what it found"
            return ActionResult(
                action, False, "%s cannot %s." % (entry["label"], verb), checks=[entry]
            )
        try:
            outcome = call()
        except Exception as exc:
            return _failed(action, exc)
        if action == "select":
            return ActionResult(action, True, "Selected what %s found." % entry["label"])
        runner, context = found[2], found[3]
        checked = self._check(runner, context, entry["plugin"], outcome, step=entry["step"])
        ok = checked["state"] != "failed"
        message = "%s %s: %s" % (
            checked["label"],
            "fixed" if ok else "still fails",
            checked["message"] or checked["state"],
        )
        return ActionResult(action, ok, message, checks=[checked])

    def _is_check_step(self, name: str) -> bool:
        """Whether a scene check of the workflow file this publish runs has the id ``name``."""
        try:
            ctx = self.context()
            workflow = self._selected_file(ctx) if ctx is not None else None
            if workflow is None:
                return False
            steps = _scene_validator_steps(workflow, self._plugin_runner())
        except Exception as exc:  # a missing or broken file: ``validate`` says so
            LOG.debug("could not read the workflow of %s: %s", name, exc)
            return False
        return any(step.id == name for step in steps)

    def _last_check(self, name: str):
        """What the step ``name`` last found, else the first step of the validator ``name``."""
        if name in self._checked:
            return self._checked[name]
        return next((c for c in self._checked.values() if c[0]["plugin"] == name), None)

    def _check(
        self, runner, context, name: str, result=None, settings=None, step="", when=None
    ) -> dict:
        """Run validator ``name`` (or take ``result``) and remember it for fix and select, by
        its ``step`` in a workflow file (its own name without one). It is ``skipped`` when the
        step's condition, ``when``, does not hold."""
        step = step or name
        info = None
        registry = getattr(runner, "registry", None)
        if registry is not None:
            try:
                info = registry.get("validator", name, runner.dcc)
            except KeyError:
                info = None
        if info is None:
            self._checked.pop(step, None)
            return check_entry(
                name,
                name,
                "unavailable",
                "Not available in %s." % self.handler.name,
                ignorable=True,
                step=step,
            )
        if result is None and when is not None:
            reason = _unmet(runner, info, context, when, settings)
            if reason:
                self._checked.pop(step, None)
                return check_entry(name, info.label, "skipped", reason, step=step)
        if result is None:
            try:
                plugin = info.plugin()
                configure = getattr(runner, "_configure", None)
                configured = configure(plugin, context, None) if configure else context
                if settings:  # the category's own settings for this validator
                    configured = configured.with_settings(dict(configured.settings, **settings))
                result = plugin.run(configured)
            except Exception as exc:  # a crashing check reads as failed, never as passed
                self._checked.pop(step, None)
                message = "%s: %s" % (type(exc).__name__, exc)
                return check_entry(name, info.label, "failed", message, step=step)
        state = getattr(result.state, "value", result.state)
        entry = check_entry(
            name,
            info.label,
            str(state),
            result.message,
            items=list(result.items),
            ignorable=bool(result.ignorable),
            fixable=result.fix is not None,
            selectable=result.select is not None,
            version=getattr(info, "version", ""),
            step=step,
        )
        self._checked[step] = (entry, result, runner, context)
        return entry

    def _scene_file(self, ctx) -> str:
        """The open work version's scene file as this machine reads it: its local copy when
        localized (decision 0014), else the project folder's."""
        record = self.engine.index.find(getattr(ctx, "work_version_id", "") or "")
        if record is None:
            return os.path.join(str(self.engine.project_root), *ctx.scene_path.split("/"))
        return str(self.engine.ctx.file_path(record, ctx.scene_path))

    def _publish_scene_copy(self, ctx, notes):
        source = self._scene_file(ctx)

        def extract(directory):
            target = os.path.join(str(directory), os.path.basename(source))
            shutil.copy2(source, target)
            return [("scene", target)]

        # No plugin is loaded here: the required validators are recorded as unavailable.
        required = self.engine.required_validations(ctx.work_version_id)
        validations = [
            _validation_entry(
                name, name, "", "", "unavailable", "No validators are loaded.", True, False, {}
            )
            for name in required
        ]
        record = self.engine.publish(
            ctx.work_version_id, extract, "scene", notes=notes, validations=validations or None
        )
        return ActionResult(
            "publish",
            True,
            "Published %s v%03d from work version v%03d."
            % (ctx.work_name, record.body["number"], ctx.number),
            publish_version=record,
        )

    def _publish_with_workflow(self, runner, ctx, notes, reasons, out):
        """Publish through the category's workflow (``publish_workflow`` metadata, else the
        default). The publish version number is claimed only when the first step that
        writes files runs, so a failed scene check burns no number. A failed run keeps
        its run directory, so the next publish of this work version resumes."""
        from tik_manager5.workflows import RunDir

        context = runner.context(
            category=ctx.category,
            name=ctx.work_name,
            work_version_id=ctx.work_version_id,
            **self._metadata_args(ctx.work_id),
            preview=self.preview_settings(),
        )
        workflow = self._workflow_for(runner, ctx, context, out)
        overrides = self.engine.category_definition(ctx.work_version_id).get("settings") or {}
        workflow = _tailored(workflow, runner, self._publish_options, out, overrides)
        tickets = []
        current = [ctx]

        def prepare():
            # The scene checks (and their fixes) have run: publish from what they left.
            sealed, failed = self._seal(current[0], notes, out, fixed=True)
            if failed is not None:
                raise _PublishStopped(failed)
            current[0] = sealed
            # The workflow ran the pre-publish hooks as action steps (TM5-170).
            ticket = self.engine.prepare_publish(sealed.work_version_id, hooks=False)
            tickets.append(ticket)
            return ticket.directory, ticket.number

        run_dir = RunDir.for_key(ctx.work_version_id)
        try:
            result = runner.run_workflow(
                workflow,
                context,
                prepare=prepare,
                ignore=list(reasons),
                run_dir=run_dir,
                scene_hash=(
                    self._recorded_scene_hash(ctx)
                    if self._verified_scene == ctx.work_version_id
                    else self._scene_hash(ctx)
                ),
                progress=self.progress.append,
            )
        except _PublishStopped as stop:
            return stop.result
        except BaseException as exc:
            for ticket in tickets:
                self._abandon(ticket, "%s: %s" % (type(exc).__name__, exc))
            raise
        ctx = current[0]
        veto = result.veto
        if veto is not None:  # a hook said no (TM5-170): the same words everywhere
            for ticket in tickets:
                self._abandon(ticket, veto.message)
            said = veto.message if veto.message.endswith((".", "!", "?")) else veto.message + "."
            return ActionResult("publish", False, said + " Nothing was published.")
        # A setting a plugin does not have, or of the wrong type, was not used: say so. What
        # binding the workflow warned about is not about a setting, and ``_workflow_for`` has
        # named the plugins this DCC does not have, in the artist's words.
        bind_warnings = {str(problem): problem.code for problem in result.workflow.warnings}
        for warning in result.warnings:
            code = bind_warnings.get(warning)
            if code is None:
                out.append("Setting not used: %s" % warning)
            elif code != "unknown_plugin":
                out.append(warning)
        for step in result.steps:
            if step.kind == "validator" and step.validation is not None:
                if step.target == "scene" or step.state == "failed":
                    out.append("%s: %s" % (step.plugin, step.message))
            elif step.kind == "extractor" and step.state not in ("ok", "blocked", "unavailable"):
                out.append("%s %s: %s" % (step.plugin, step.state, step.reason))
        if _preview_without_movie(result.steps):
            note = self.no_movie_note()
            if note:
                out.append("preview: " + note)
        if not tickets:
            if result.blocking:
                return ActionResult("publish", False, "Validation failed; nothing was published.")
            return ActionResult(
                "publish", False, "Nothing to publish: no step of the workflow wrote files."
            )
        ticket = tickets[0]
        if not result.ok:
            if any(x.state == "failed" for x in result.extractions) or not result.elements:
                failure = "Extraction failed"
            elif not result.package_report.passed:
                failure = "The published files failed validation"
            else:
                failure = "Validation failed"
            self._abandon(ticket, failure)
            return ActionResult(
                "publish",
                False,
                "%s; publish version v%03d of %s was released unpublished."
                % (failure, ticket.number, ctx.work_name),
            )
        # The extractors' own elements, so a bundle keeps its pieces (meta).
        elements = _as_elements((e, step.plugin) for step in result.steps for e in step.elements)
        roles = [role for role, _path in elements]
        entry = _entry_role(roles)
        validations = _workflow_validations(
            runner, result, reasons, self.engine.required_validations(ctx.work_version_id)
        )
        record = self._commit(
            ticket, elements, entry, notes, workflow=result.provenance(), validations=validations
        )
        if isinstance(record, ActionResult):
            return record
        run_dir.remove()
        return ActionResult(
            "publish",
            True,
            "Published %s v%03d from work version v%03d."
            % (ctx.work_name, record.body["number"], ctx.number),
            publish_version=record,
        )

    def _selected_file(self, ctx, metadata=None):
        """The workflow file a publish of ``ctx`` runs: the one named for this publish, else
        the one the ``publish_workflow`` metadata selects. None when the publish uses the
        category's lists or the built-in default. Raises ``WorkflowError`` when the file is
        missing or cannot be used. ``metadata`` is the work's resolved metadata when the
        caller has it already (each resolve reads the share)."""
        if _as_workflow_runner(self._plugin_runner()) is None:
            return None  # no plugins, or a runner that knows no workflows
        from tik_manager5.workflows import library_for

        library = library_for(self.engine)
        name = (self._publish_options or {}).get("workflow")
        if name == "default":
            return None
        if not name:
            if metadata is None:
                metadata = self._metadata_args(ctx.work_id)["metadata"]
            selection = library.select(metadata, ctx.category)
            if selection.builtin:
                return None
            name = selection.name
        return library.load(name)

    def _workflow_for(self, runner, ctx, context, out):
        """The workflow a publish of ``ctx`` runs: one ``publish_workflow`` metadata names,
        else the category's validations and extracts, else every plugin loaded here."""
        from tik_manager5.workflows import (
            category_workflow,
            with_hooks,
            with_scene_fallback,
        )

        selected = self._selected_file(ctx, context.metadata)
        if selected is not None:
            # A workflow file publishes the scene when no extract of it runs here, as a
            # category does.
            workflow, added = with_scene_fallback(selected, runner.registry, runner.dcc)
            out.extend(added)
            _name_unavailable(_not_loaded(selected, runner), runner.dcc, out)
        elif (self._publish_options or {}).get("workflow") == "default":
            workflow = runner.default_workflow()
        else:
            definition = self.engine.category_definition(ctx.work_version_id)
            workflow = category_workflow(runner.registry, runner.dcc, ctx.category, definition)
            extracts = definition.get("extracts") or ()
            missing = [n for n in extracts if not _is_loaded(runner, "extractor", n)]
            _name_unavailable(missing, runner.dcc, out)
            workflow = workflow or runner.default_workflow()
        # Every pre-publish hook runs as an action step, pinned in the provenance (TM5-170).
        return with_hooks(workflow, runner.registry, runner.dcc)[0]

    @_one_action
    def publish_plan(self) -> dict:
        """What a publish of the open work version will do, for the publish window: the
        work and about which publish version it becomes, every check (idle, not run yet)
        and every extract with its settings, the files it writes and whether the artist may
        switch it off. A check or an extract whose step's condition does not hold is
        ``skipped``, with the reason as its message. Nothing runs and nothing is written."""
        ctx = self.context()
        if ctx is None:
            return {"ok": False, "message": "Save this scene as a Tik Manager work version first."}
        runner = _as_workflow_runner(self._plugin_runner())
        out: List[str] = []
        header = {
            "work_name": ctx.work_name,
            "category": ctx.category,
            "label": ctx.long_label,
            "work_version": ctx.number,
            "expected_number": self.engine.expected_publish_number(ctx.work_version_id),
            "modified": bool(self.handler.is_modified()),
            # Where a publish keeps unsaved changes: over this version, or in a new one.
            "saves_over": self._saves_over(ctx),
            "scene_hash": self._scene_hash(ctx),
        }
        if runner is None:
            return dict(
                header,
                ok=True,
                message="",
                validations=[],
                extracts=[
                    {
                        "step": "scene",
                        "plugin": "scene",
                        "label": "Scene file",
                        "state": "idle",
                        "message": "",
                        "optional": False,
                        "outputs": [os.path.basename(ctx.scene_path)],
                        "settings": {},
                        "values": {},
                    }
                ],
                trackers=self._tracker_choices(ctx),
                details=list(self.plugin_errors),
            )
        context = runner.context(
            category=ctx.category,
            name=ctx.work_name,
            work_version_id=ctx.work_version_id,
            **self._metadata_args(ctx.work_id),
            preview=self.preview_settings(),
        )
        workflow = self._workflow_for(runner, ctx, context, out)
        registry = runner.registry
        overrides = {}
        if workflow.builtin:  # a workflow file has its own settings, not the category's
            overrides = self.engine.category_definition(ctx.work_version_id).get("settings") or {}
        validations = []
        for step_id, name, settings, when in self._scene_checks(ctx, context.metadata):
            try:
                info = registry.get("validator", name, runner.dcc)
            except KeyError:
                message = "Not available in %s." % runner.dcc
                validations.append(check_entry(name, name, "unavailable", message, step=step_id))
                continue
            plugin = info.plugin()
            skipped = _unmet(runner, info, context, when, settings)
            entry = check_entry(
                name,
                info.label,
                "skipped" if skipped else "idle",
                skipped,
                ignorable=bool(plugin.ignorable),
                fixable=plugin.fixable,
                selectable=plugin.selectable,
                version=info.version,
                step=step_id,
            )
            entry["description"] = _first_paragraph(info.plugin)
            validations.append(entry)
        extracts = []
        for step in workflow.steps:
            if step.kind and step.kind != "extractor":
                continue
            # A step without a kind is an extractor when one by that name is loaded, as
            # the publish binds it; ``_workflow_for`` has named a missing one.
            try:
                info = registry.get("extractor", step.plugin, runner.dcc)
            except KeyError:
                continue
            plugin = info.plugin()
            if overrides.get(step.plugin) and not step.settings:
                step = dataclasses.replace(step, settings=dict(overrides[step.plugin]))
            resolved = runner._merged(
                plugin, _StepView(step), None, context, getattr(workflow, "builtin", True)
            )
            values = resolved.values
            skipped = _unmet(runner, info, context, step.when, step.settings)
            extracts.append(
                {
                    "step": step.id,
                    "plugin": step.plugin,
                    "label": info.label,
                    "state": "skipped" if skipped else "idle",
                    "message": skipped,
                    "optional": bool(getattr(plugin, "optional", False)),
                    "description": _first_paragraph(info.plugin),
                    "outputs": [
                        "%s%s" % (ctx.work_name, ext)
                        for ext in (getattr(plugin, "extensions", ()) or ())[:1]
                    ],
                    "settings": _schema(plugin.settings_schema()),
                    "values": _jsonable(values),
                    # Where each value that is not the plugin's default came from.
                    "sources": _jsonable(resolved.sources),
                }
            )
        return dict(
            header,
            ok=True,
            message="",
            validations=validations,
            extracts=extracts,
            trackers=self._tracker_choices(ctx),
            details=list(self.plugin_errors) + out,
        )

    def _tracker_choices(self, ctx) -> list:
        """The production trackers this publish posts to, for the publish window: the task,
        its status at the last sync, the statuses an artist may pick and the default."""
        try:
            from tik_manager5.trackers.push import publish_choices

            return publish_choices(self.engine, ctx.work_version_id)
        except Exception as exc:  # a tracker never stops a publish
            LOG.debug("could not read the tracker choices: %s", exc)
            return []

    def _scene_hash(self, ctx) -> Optional[str]:
        """The saved scene's content hash, so unchanged steps can be reused; None if unread."""
        from tik_manager5.workflows.runs import hash_path

        path = self._scene_file(ctx)
        try:
            return "sha256:" + hash_path(path)[0]
        except OSError:
            return None

    def _recorded_scene_hash(self, ctx) -> Optional[str]:
        """The scene hash Tik Manager recorded for the open work version (TM5-106), with no
        read of the file: for callers that have just saved it or checked it against that
        hash. Hashes the file when nothing was recorded."""
        from tik_manager5.engine.publishing import recorded_scene_sha256

        try:
            record = self.engine.index.find(getattr(ctx, "work_version_id", "") or "")
            recorded = (
                recorded_scene_sha256(self.engine.ctx, record) if record is not None else None
            )
        except Exception as exc:  # the file is read instead
            LOG.debug("could not read the recorded scene hash: %s", exc)
            recorded = None
        return "sha256:" + recorded if recorded else self._scene_hash(ctx)

    def _publish_with_runner(self, runner, ctx, notes, reasons, out):
        ignore = list(reasons)
        context = runner.context(
            category=ctx.category,
            name=ctx.work_name,
            **self._metadata_args(ctx.work_id),
            preview=self.preview_settings(),
        )
        # Validate before claiming, so a failed check does not burn a publish version number.
        report = runner.validate(context, ignore=ignore)
        for item in getattr(report, "results", []):
            out.append("%s: %s" % (getattr(item, "plugin", "?"), getattr(item, "message", "")))
        if not report.passed:
            return ActionResult("publish", False, "Validation failed; nothing was published.")
        ctx, failed = self._seal(ctx, notes, out, fixed=True)
        if failed is not None:
            return failed
        ticket = self.engine.prepare_publish(ctx.work_version_id)
        context = dataclasses.replace(context, publish_version=ticket.number)
        try:
            failure, elements = self._extract(runner, ticket, context, ignore, out)
        except BaseException as exc:
            self._abandon(ticket, "%s: %s" % (type(exc).__name__, exc))
            raise
        if failure is not None:
            self._abandon(ticket, failure)
            return ActionResult(
                "publish",
                False,
                "%s; publish version v%03d of %s was released unpublished."
                % (failure, ticket.number, ctx.work_name),
            )
        roles = [role for role, _path in elements]
        entry = _entry_role(roles)
        validations = _report_validations(report, reasons)
        ran = {v["plugin"] for v in validations}
        for name in self.engine.required_validations(ctx.work_version_id):
            if name not in ran:
                ran.add(name)
                message = "Not available in %s." % self.handler.name
                validations.append(
                    _validation_entry(name, name, "", "", "unavailable", message, True, False, {})
                )
        record = self._commit(ticket, elements, entry, notes, validations=validations)
        if isinstance(record, ActionResult):
            return record
        return ActionResult(
            "publish",
            True,
            "Published %s v%03d from work version v%03d."
            % (ctx.work_name, record.body["number"], ctx.number),
            publish_version=record,
        )

    def _commit(self, ticket, elements, entry, notes, **extra):
        """Commit the prepared publish; when the engine refuses it (a publish gate), the
        publish version is released and the refusal comes back as a failed result."""
        from tik_manager5.engine.gates import PublishGateError

        try:
            return self.engine.commit_publish(ticket, elements, entry, notes=notes, **extra)
        except PublishGateError as exc:
            self._abandon(ticket, str(exc))
            return ActionResult(
                "publish",
                False,
                "%s; publish version v%03d was released unpublished." % (exc, ticket.number),
            )

    def _extract(self, runner, ticket, context, ignore, out):
        """Run the extractors and the package validators into the prepared publish version.

        Returns ``(failure message or None, [(role, path), ...])``.
        """
        outcomes = runner.extract(ticket.directory, context)
        failed = [x for x in outcomes if x.state == "failed"]
        for x in outcomes:
            if x.state != "ok":
                out.append("%s %s: %s" % (x.plugin, x.state, x.message))
        elements = _as_elements(
            (e, x.plugin) for x in outcomes if x.state == "ok" for e in x.elements
        )
        if failed or not elements:
            return "Extraction failed", elements
        package = runner.validate(
            dataclasses.replace(
                context,
                output_dir=ticket.directory,
                elements=tuple(e for x in outcomes for e in x.elements),
            ),
            target="package",
            ignore=ignore,
        )
        if not package.passed:
            return "The published files failed validation", elements
        return None, elements

    def _abandon(self, ticket, reason: str) -> None:
        """Release a prepared publish so the hub shows it abandoned at once."""
        try:
            self.engine.abandon_publish(ticket, reason)
        except Exception as exc:  # the number stays taken either way
            LOG.warning("could not release publish version v%03d: %s", ticket.number, exc)

    def open_hub(self) -> ActionResult:
        """Launch the hub on this project, focused on the open work version.

        ``TIK_HUB_COMMAND`` wins; otherwise ``find_hub_command`` looks for an installed or
        source-checkout hub."""
        ctx = self.context()
        return launch_hub(
            str(self.engine.project_root),
            ctx.work_version_id if ctx is not None else None,
            hub_command=self.hub_command or "",
            hub_finder=self._hub_finder,
            launcher=self._launcher,
        )

    # -- open ------------------------------------------------------------------------------------

    def open_work_version(self, work_version_id: str, force: bool = False) -> ActionResult:
        """Open a work version's scene in the DCC (TM4's Load). A project that pins
        another version of the DCC with ``block`` refuses it (TM5-153)."""
        refused = self._preflight_refusal("open", work_version_id, "open")
        if refused is not None:
            return refused
        try:
            opened = self.engine.open_work_version(work_version_id)
            project = self.set_project()
            self.handler.open(str(opened.abs_path), force=force)
        except Exception as exc:
            return _failed("open", exc)
        self._track(opened.work_id, opened.work_version_id)
        return ActionResult("open", True, "Opened v%03d." % opened.number, details=project)

    def work_from_publish(
        self,
        publish_version_id: str,
        work_id: Optional[str] = None,
        category_id: Optional[str] = None,
        name: Optional[str] = None,
        notes: str = "",
        force: bool = False,
    ) -> ActionResult:
        """TM4's Load on a publish: open a publish version's source scene and save it at
        once as a new work version, so nobody edits a published file (TM5-115).

        The new work version goes to ``work_id``, else to work ``name`` in
        ``category_id`` (made when missing), else to the publishing work. It records the
        publish version (``from_publish_version`` and its inputs) and derives from the
        work version it was published from. Opening and saving are one call on the DCC's
        main thread; should the save fail, the scene that was open before comes back so
        the published file is never left as the current scene."""
        action = "work_from_publish"
        try:
            record, element, abs_path, source = self._source_scene(publish_version_id)
            if work_id:
                target = self.engine.index.get(work_id)
            elif category_id and name:
                target = self._find_work(category_id, name)
                if target is None:
                    target = self.engine.create_work(category_id, name, self.handler.name)
            else:
                target = self.engine.index.get(source["work_id"])
        except Exception as exc:
            return _failed(action, exc)
        number = int(record.body.get("number", 0))
        if not notes:
            notes = "Work from %s publish v%03d." % (source["work_name"], number)
        previous = None
        try:
            previous = self.handler.current_scene()
        except Exception:  # an untitled scene, or a handler that cannot say
            previous = None
        try:
            self.handler.open(abs_path, force=force)
        except Exception as exc:
            return _failed(action, exc)
        try:
            saved = self.engine.new_work_version(
                target.id,
                self.handler,
                notes,
                file_format=os.path.splitext(abs_path)[1] or None,
                from_publish_version=record.id,
            )
        except Exception as exc:
            message = str(exc) or type(exc).__name__
            try:
                if previous and os.path.normcase(previous) != os.path.normcase(abs_path):
                    self.handler.open(previous, force=True)
                    message += " The scene you had open is back."
                else:
                    message += " Do not save: the open scene is the published file."
            except Exception:
                message += " Do not save: the open scene is the published file."
            return ActionResult(action, False, message, error=exc)
        self._track(saved.parent_id, saved.id)
        return ActionResult(
            action,
            True,
            "Saved %s v%03d from publish v%03d."
            % (target.body.get("name", ""), saved.body["number"], number),
            work_version=saved,
        )

    def open_read_only(
        self, publish_version_id: str, element: Optional[str] = None, force: bool = False
    ) -> ActionResult:
        """TM4's Load on a non-source element: open a publish element the DCC reads
        without making a work version (TM5-166). A copy in a temporary folder is opened,
        made read-only on disk, so the published file can never be written; the scene
        reads "read-only <work> publish v003", Save and New Version are refused, and
        Save New Work or Ingest Version from it record the publish version it came from."""
        action = "open_read_only"
        try:
            if element:
                record, entry, abs_path, source = self._element(publish_version_id, element)
                if entry.get("bundled"):
                    raise LookupError("A bundle folder cannot be opened as a scene.")
            else:
                record, entry, abs_path, source = self._source_scene(publish_version_id)
        except Exception as exc:
            return _failed(action, exc)
        if not os.path.isfile(abs_path):
            return ActionResult(action, False, "%s is missing on disk." % abs_path)
        number = int(record.body.get("number", 0))
        folder = tempfile.mkdtemp(prefix="tik_read_only_")
        copy = os.path.join(folder, os.path.basename(abs_path))
        try:
            shutil.copy2(abs_path, copy)
            os.chmod(copy, 0o444)
            self.handler.open(copy, force=force)
        except Exception as exc:
            shutil.rmtree(folder, ignore_errors=True)
            return _failed(action, exc)
        self._forget_read_only()
        label = "read-only %s publish v%03d" % (source["work_name"], number)
        self._read_only = {
            "publish_version_id": record.id,
            "number": number,
            "role": str(entry.get("role") or ""),
            "work_id": source["work_id"],
            "label": label,
            "path": copy,
        }
        return ActionResult(action, True, "Opened %s." % label)

    def read_only(self) -> Optional[dict]:
        """The publish element open read-only, while the DCC still has that copy open."""
        held = self._read_only
        if held is None:
            return None
        try:
            scene = self.handler.get_scene_file()
        except Exception:
            scene = None
        if not scene or os.path.normcase(os.path.abspath(scene)) != os.path.normcase(held["path"]):
            self._forget_read_only()
            return None
        return dict(held)

    def _read_only_source(self) -> Optional[str]:
        held = self.read_only()
        return held["publish_version_id"] if held is not None else None

    def _forget_read_only(self) -> None:
        held, self._read_only = self._read_only, None
        if held is not None:
            folder = os.path.dirname(held["path"])
            try:
                os.chmod(held["path"], 0o644)
            except OSError:
                pass
            shutil.rmtree(folder, ignore_errors=True)

    def _source_scene(self, publish_version_id: str):
        """The element of a publish version this DCC can open as a scene: its ``source``
        element, else the entry or any element in one of the DCC's scene formats."""
        record, _entry, _path, source = self._element(publish_version_id, None)
        formats = {str(f).lower().lstrip(".") for f in self.handler.formats or ()}
        elements = [e for e in record.body.get("elements") or [] if isinstance(e, Mapping)]
        entry = record.body.get("entry")

        def openable(e) -> bool:
            ext = os.path.splitext(str(e.get("path", "")))[1].lower().lstrip(".")
            return not e.get("bundled") and (not formats or ext in formats)

        ranked = (
            [e for e in elements if e.get("role") == "source" and openable(e)]
            + [e for e in elements if e.get("role") == entry and openable(e)]
            + [e for e in elements if openable(e)]
        )
        if not ranked:
            raise LookupError(
                "Publish v%03d has no %s scene to work from."
                % (int(record.body.get("number", 0)), self.handler.name)
            )
        _r, element, abs_path, _s = self._element(publish_version_id, ranked[0].get("role"))
        return record, element, abs_path, source

    # -- ingest ----------------------------------------------------------------------------

    def ingestors(self) -> List[dict]:
        """Every ingestor loaded for this DCC, as plain data, in load order. The hub
        ranks them per element with ``tik_manager5.plugins.rank_ingestors``."""
        registry = getattr(self._plugin_runner(), "registry", None)
        if registry is None:
            return []
        from tik_manager5.plugins import ingestor_entry

        dcc = self.handler.name
        return [ingestor_entry(info.plugin) for info in registry.plugins("ingestor", dcc)]

    @_one_action
    def ingest(
        self,
        publish_version_id: str,
        mode: str = "import",
        element: Optional[str] = None,
        ingestor: Optional[str] = None,
        namespace: str = "",
        piece: Optional[str] = None,
        follow: Optional[str] = None,
    ) -> ActionResult:
        """Bring one element of a publish version into the open scene (TM4's Import and
        Reference) through an ingestor plugin, and stamp it.

        ``follow`` (``"live"`` or ``"promoted"``) brings the element in from the publish's
        LIVE or PROMOTED folder instead of its version folder, so a reference follows
        the branch on reload (``publish.stable_paths``); the stamp names the version the
        folder holds now.

        ``piece`` names one piece of a bundle (one camera's playblast, one texture set):
        only that piece comes in, matched to an ingestor by its own extension, with the
        request's ``sequential`` set from the piece. Without it a bundle comes in whole.

        ``element`` is the element's role or project-relative path (default: the entry
        element); ``ingestor`` the plugin's name (default: the best match, by role, then
        extension). The ingestor gets the publishing work's category, so the same alembic
        comes in one way for Model and another for Animation, and both the receiving
        task's metadata and the source's. With no ingestor plugins loaded at all, a scene
        element comes in through the DCC handler as before."""
        try:
            found = self._element(publish_version_id, element)
        except LookupError as exc:
            return ActionResult(mode, False, str(exc), error=exc)
        record, entry, abs_path, source = found
        if follow:
            try:
                record, abs_path = self._stable_element(record, entry, follow)
            except LookupError as exc:
                return ActionResult(mode, False, str(exc), error=exc)
            publish_version_id = record.id
        number = int(record.body.get("number", 0))
        role = str(entry.get("role") or "")
        name = os.path.basename(abs_path)
        if not os.path.exists(abs_path):
            return ActionResult(mode, False, "%s is missing on disk." % name)
        sequential = False
        frames = None
        colorspace = str(entry.get("colorspace") or "")
        if piece:
            pieces = entry.get("pieces") if isinstance(entry.get("pieces"), Mapping) else {}
            if piece not in pieces:
                return ActionResult(mode, False, "%s has no piece %s." % (name, piece))
            sequential = bool(pieces[piece].get("sequential"))
            frames = pieces[piece].get("sequence") or None
            colorspace = str(pieces[piece].get("colorspace") or colorspace)
            abs_path = os.path.join(abs_path, *str(pieces[piece]["path"]).split("/"))
            name = "%s of %s" % (piece, name)
        elif isinstance(entry.get("sequence"), Mapping):
            # A folder that is one frame sequence: its ingestor gets the first frame and
            # the range the publish recorded (TM5-166).
            frames = entry["sequence"]
            sequential = True
            colorspace = str(frames.get("colorspace") or colorspace)
            abs_path = os.path.join(abs_path, *str(frames["first_file"]).split("/"))
        runner = self._plugin_runner()
        registry = getattr(runner, "registry", None)
        loaded = self.ingestors() if registry is not None else []
        if not loaded:
            result = self._handler_ingest(abs_path, publish_version_id, number, mode, namespace)
            if result.ok:
                self._record_ingest(result, publish_version_id, "dcc." + mode, mode, role)
            return result
        from pathlib import Path

        from tik_manager5.plugins import (
            IngestRequest,
            PluginFailure,
            bundle_extensions,
            rank_ingestors,
            run_ingest,
        )

        folder = None if piece or frames else bundle_extensions(entry)
        ranked = rank_ingestors(loaded, role, abs_path, mode, folder=folder)
        if ingestor:
            ranked = [e for e in ranked if e["name"] == ingestor]
        if not ranked:
            if ingestor:
                message = "%s cannot %s a %s element (%s)." % (ingestor, mode, role, name)
            else:
                message = "No %s ingestor can %s a %s element (%s)." % (
                    self.handler.name.title(),
                    mode,
                    role or "file",
                    name,
                )
            return ActionResult(mode, False, message)
        chosen = ranked[0]
        known = self._known_context()
        ctx = known[1]
        context = runner.context(
            category=source["category"],
            name=source["work_name"],
            metadata=self.metadata(ctx.work_id) if ctx is not None else {},
            source_metadata=self.metadata(source["work_id"]),
        )
        request = IngestRequest(
            publish_version_id,
            number,
            role,
            Path(abs_path),
            mode,
            namespace=namespace,
            sequential=sequential,
            frames=dict(frames) if frames else None,
            colorspace=colorspace,
            up_axis=str(entry.get("up_axis") or ""),
        )
        plugin = registry.get("ingestor", chosen["name"], runner.dcc).plugin()
        before = self._stamped(publish_version_id)
        try:
            run_ingest(plugin, request, context)
        except PluginFailure as exc:
            details = [exc.detail] if exc.detail else []
            return ActionResult(mode, False, exc.message, details=details)
        info = {"role": role, "mode": mode, "ingestor": chosen["name"]}
        if piece:
            info["piece"] = piece
        if follow:
            info["follows"] = follow
        for node in _added(before, self._stamped(publish_version_id)):
            self._note_ingest(node, info)
        verb = "Referenced" if mode == "reference" else "Imported"
        result = ActionResult(
            mode,
            True,
            "%s %s v%03d (%s) with %s."
            % (verb, source["work_name"], number, name, chosen["label"]),
            ingested={
                "ingestor": chosen["name"],
                "role": role,
                "path": abs_path,
                "piece": piece or None,
            },
        )
        return self._record_ingest(
            result, publish_version_id, "dcc." + mode, mode, role, known=known
        )

    def _stable_element(self, record, entry, branch: str):
        """``(publish version the branch folder holds, the element's path in it)``."""
        from tik_manager5.engine import stable_paths as sp

        if branch not in sp.BRANCH_FOLDERS:
            raise LookupError("follow must be live or promoted, not %r." % branch)
        publishing = self.engine.publishing
        folder = publishing.stable_dir(record.parent_id)
        info = sp.read_stable(folder, branch)
        if info is None and not publishing.refresh_stable_paths(record.parent_id):
            # Stable paths were turned on after this publish last moved: write them now.
            info = sp.read_stable(folder, branch)
        if info is None:
            raise LookupError(
                "This publish has no %s folder: set Stable paths in Settings > Publishing."
                % sp.BRANCH_FOLDERS[branch]
            )
        held = (info.get("elements") or {}).get(str(entry.get("role") or ""))
        holder = self.engine.index.find(str(info.get("publish_version_id") or ""))
        if not held or holder is None:
            raise LookupError(
                "The %s folder has no %s element." % (sp.BRANCH_FOLDERS[branch], entry.get("role"))
            )
        return holder, os.path.join(str(folder), sp.BRANCH_FOLDERS[branch], held["path"])

    def _stamped(self, publish_version_id: str) -> List[Any]:
        """The scene nodes stamped with ``publish_version_id``."""
        try:
            stamps = list(self.handler.iter_input_stamps())
        except Exception as exc:  # reading stamps never breaks an action
            LOG.debug("could not read the input stamps: %s", exc)
            return []
        return [node for pv_id, _number, node in stamps if pv_id == publish_version_id]

    def _note_ingest(self, node, info: dict) -> None:
        try:
            self.handler.write_ingest_info(node, info)
        except Exception as exc:  # the stamp itself is there; the note only helps updates
            LOG.debug("could not note how %s came in: %s", node, exc)

    # -- scene inventory ---------------------------------------------------------------------

    def inventory(self) -> List[dict]:
        """What the open scene uses: one entry per stamped publish version, in the order
        the stamps are found, with how it came in and whether it is out of date (not its
        publish's live publish version)."""
        groups = {}  # type: dict
        for pv_id, number, node in self.handler.iter_input_stamps():
            group = groups.setdefault(
                pv_id, {"number": number, "nodes": [], "info": {}, "ways": []}
            )
            group["nodes"].append(node)
            info = self.handler.ingest_info(node) or {}
            if not group["info"]:
                group["info"] = info
            way = (str(info.get("mode") or ""), str(info.get("role") or ""))
            if any(way) and way not in group["ways"]:
                group["ways"].append(way)
        stamps = bool(getattr(self.handler, "stamps_inputs", False))
        began = getattr(self.engine, "_refresh_began", None)
        tracked = self._tracked_ids()
        for group in groups.values():
            group["in_scene"] = True
        # What Tik Manager recorded for this scene but the scene shows no stamp of (it was
        # merged, flattened or renamed, or the DCC cannot stamp): kept, never dropped
        # silently; Remove drops it (TM5-175).
        for pv_id in tracked:
            if pv_id not in groups:
                groups[pv_id] = {
                    "number": None,
                    "nodes": [],
                    "info": {},
                    "in_scene": False if stamps else None,
                }
        if not groups:
            return []
        if getattr(self.engine, "_refresh_began", began) is began:
            self.engine.refresh()  # _tracked_ids did not (an untitled scene)
        out = []
        for pv_id, group in groups.items():
            entry = self._inventory_entry(pv_id, group)
            entry["in_scene"] = group["in_scene"]
            entry["tracked"] = pv_id in tracked
            out.append(entry)
        return out

    def _node_label(self, node) -> str:
        label = getattr(self.handler, "node_label", None)
        return str(label(node)) if label is not None else str(node)

    def _inventory_entry(self, pv_id: str, group: dict) -> dict:
        index = self.engine.index
        info = group["info"]
        entry = {
            "publish_version_id": pv_id,
            "number": int(group["number"] or 0),
            "nodes": [self._node_label(n) for n in group["nodes"]],
            # One publish version imported and referenced: both ways, in the order found.
            "mode": _joined([m for m, _r in group.get("ways") or ()])
            or str(info.get("mode") or ""),
            "role": _joined([r for _m, r in group.get("ways") or ()])
            or str(info.get("role") or ""),
            "ingestor": str(info.get("ingestor") or ""),
            "follows": str(info.get("follows") or "pinned"),
            "kind": "publish_version",
            "unsafe": False,
            "known": False,
            "out_of_date": False,
            "live_id": None,
            "live_number": None,
            "target_id": None,
            "target_number": None,
            "latest_number": None,
            "versions": [],
            "work_name": "",
            "category": "",
            "label": pv_id,
        }
        record = index.find(pv_id)
        if record is None:  # another project's, or not synced here yet
            return entry
        if not entry["number"]:
            entry["number"] = int(record.body.get("number", 0))
        if record.kind == "work_version":
            return self._work_version_entry(record, entry)
        ancestors = {r.kind: r for r in index.ancestors(record.id)}
        work, category = ancestors.get("work"), ancestors.get("category")
        live = self.engine.resolve(record.parent_id)
        # What it should be on: the promoted version for an input that follows PROMOTED,
        # else the live one (a promote moves PROMOTED followers, never live ones).
        target = (
            self.engine.resolve(record.parent_id, via="promoted")
            if entry["follows"] == "promoted"
            else live
        )
        versions = [
            {"id": v.id, "number": int(v.body.get("number", 0))}
            for v in index.publish_versions(record.parent_id)
        ]
        entry.update(
            known=True,
            work_name=index.label(work.id) if work is not None else "",
            category=index.label(category.id) if category is not None else "",
            live_id=live.id if live is not None else None,
            live_number=int(live.body.get("number", 0)) if live is not None else None,
            target_id=target.id if target is not None else None,
            target_number=int(target.body.get("number", 0)) if target is not None else None,
            latest_number=max([v["number"] for v in versions], default=None),
            versions=versions,
            out_of_date=target is not None and target.id != pv_id,
        )
        entry["label"] = "%s (%s)" % (entry["work_name"], entry["category"])
        return entry

    def _work_version_entry(self, record, entry: dict) -> dict:
        """An inventory entry for a work version brought in unprotected (TM5-166): it is
        out of date when its work has a newer work version."""
        index = self.engine.index
        work = index.get(record.parent_id)
        category = index.find(work.parent_id or "")
        versions = [
            {"id": v.id, "number": int(v.body.get("number", 0))}
            for v in index.work_versions(work.id)
        ]
        latest = versions[-1] if versions else None
        entry.update(
            kind="work_version",
            unsafe=True,
            known=True,
            work_name=index.label(work.id),
            category=index.label(category.id) if category is not None else "",
            live_id=latest["id"] if latest else None,
            live_number=latest["number"] if latest else None,
            latest_number=latest["number"] if latest else None,
            versions=versions,
            out_of_date=latest is not None and latest["id"] != record.id,
        )
        entry["label"] = "%s (%s) work version" % (entry["work_name"], entry["category"])
        return entry

    @_one_action
    def ingest_work_version(
        self,
        work_version_id: str,
        mode: str = "reference",
        namespace: str = "",
        ingestor: Optional[str] = None,
        accept_unsafe: bool = False,
    ) -> ActionResult:
        """TM4's Import and Reference of a work version (TM5-166). A work version is not
        protected the way a publish is: its file can be saved over or deleted. So it comes
        in only when ``accept_unsafe`` says the artist was warned, and not at all when the
        project's ``publish.work_version_ingest`` is ``forbid``. It is stamped with the
        work version's id, so the next work version lists it among its inputs, the
        dependency tree shows it as an unsafe input, and the inventory says when its work
        has moved on."""
        try:
            policy = self.engine.ctx.shared_setting("publish", "work_version_ingest")
        except Exception:
            policy = "warn"
        if policy == "forbid":
            return ActionResult(
                mode,
                False,
                "This project does not allow bringing in work versions (Settings > "
                "Publishing). Publish it and bring the publish in.",
            )
        if not accept_unsafe:
            return ActionResult(
                mode,
                False,
                "A work version is not protected: it can be saved over or deleted. "
                "Bring it in only after the artist accepts that.",
            )
        index = self.engine.index
        self.engine.refresh()
        record = index.find(work_version_id)
        if record is None or record.kind != "work_version":
            return ActionResult(mode, False, "There is no work version %s." % work_version_id)
        number = int(record.body.get("number", 0))
        found = self.engine.locate(record.id)
        if not found.reachable and found.where != "missing":
            return ActionResult(mode, False, found.reason)
        abs_path = os.path.abspath(str(self.engine.ctx.file_path(record)))
        if not os.path.isfile(abs_path):
            return ActionResult(mode, False, "%s is missing on disk." % abs_path)
        work = index.get(record.parent_id)
        category = index.find(work.parent_id or "")
        before = self._stamped(record.id)
        runner = self._plugin_runner()
        registry = getattr(runner, "registry", None)
        loaded = self.ingestors() if registry is not None else []
        info = {"role": "source", "mode": mode, "ingestor": "", "kind": "work_version"}
        info["unsafe"] = True
        ranked = []
        if loaded:
            from tik_manager5.plugins import rank_ingestors

            ranked = rank_ingestors(loaded, "source", abs_path, mode)
            if ingestor:
                ranked = [e for e in ranked if e["name"] == ingestor]
        known = None
        if not ranked and not ingestor:
            # No plugin takes it: the DCC handler brings its own scene in.
            result = self._handler_ingest(abs_path, record.id, number, mode, namespace)
        else:
            from pathlib import Path

            from tik_manager5.plugins import IngestRequest, PluginFailure, run_ingest

            if not ranked:
                return ActionResult(
                    mode,
                    False,
                    "No %s ingestor can %s %s."
                    % (self.handler.name.title(), mode, os.path.basename(abs_path)),
                )
            chosen = ranked[0]
            known = self._known_context()
            ctx = known[1]
            context = runner.context(
                category=index.label(category.id) if category is not None else "",
                name=index.label(work.id),
                metadata=self.metadata(ctx.work_id) if ctx is not None else {},
                source_metadata=self.metadata(work.id),
            )
            request = IngestRequest(
                record.id, number, "source", Path(abs_path), mode, namespace=namespace
            )
            plugin = registry.get("ingestor", chosen["name"], runner.dcc).plugin()
            try:
                run_ingest(plugin, request, context)
            except PluginFailure as exc:
                details = [exc.detail] if exc.detail else []
                return ActionResult(mode, False, exc.message, details=details)
            info["ingestor"] = chosen["name"]
            result = ActionResult(mode, True, "")
        if result.ok:
            for node in _added(before, self._stamped(record.id)):
                self._note_ingest(node, info)
            verb = "Referenced" if mode == "reference" else "Imported"
            result.message = "%s %s work version v%03d (unprotected)." % (
                verb,
                index.label(work.id),
                number,
            )
            self._record_ingest(
                result, record.id, "dcc.ingest_work_version", mode, "source", known=known
            )
        return result

    @_one_action
    def update_input(self, publish_version_id: str, to: Optional[str] = None) -> ActionResult:
        """Move everything stamped with ``publish_version_id`` to ``to`` (default: its
        publish's live publish version). A reference or cache is repathed in place so the
        artist's edits stay; anything else is removed and brought in again the way it
        first came in."""
        nodes = self._stamped(publish_version_id)
        if not nodes:
            return ActionResult("update", False, "Nothing in the scene uses that version.")
        self.engine.refresh()
        record = self.engine.index.find(publish_version_id)
        if record is not None and record.kind == "work_version":
            return self._update_work_version_input(record, nodes, to)
        branch = "live"
        if to is None and record is not None:
            follows = {(self.handler.ingest_info(n) or {}).get("follows") for n in nodes}
            # Everything follows PROMOTED: its promoted version, else the live one.
            branch = "promoted" if follows == {"promoted"} else "live"
            target = self.engine.resolve(record.parent_id, via=branch)
            to = target.id if target is not None else None
        if not to:
            return ActionResult("update", False, "There is no %s version to update to." % branch)
        if to == publish_version_id:
            return ActionResult("update", True, "Already up to date.")
        # Each way it came in (imported and also referenced) is moved its own way.
        ways = {}  # type: dict
        for node in nodes:
            info = self.handler.ingest_info(node) or {}
            key = tuple(
                str(info.get(k) or "") for k in ("mode", "role", "piece", "ingestor", "follows")
            )
            ways.setdefault(key, (info, []))[1].append(node)
        result = None
        for info, way_nodes in ways.values():
            result = self._update_way(record, publish_version_id, way_nodes, info, to)
            if not result.ok:
                return result
        return result

    def _update_way(self, record, publish_version_id, nodes, info, to) -> ActionResult:
        """``update_input`` for the nodes that came in one way (same mode, role, piece)."""
        role, mode = info.get("role") or None, info.get("mode") or "import"
        piece = info.get("piece") or None
        try:
            target, entry, abs_path, source = self._element(to, role)
        except LookupError as exc:
            return ActionResult("update", False, str(exc), error=exc)
        follows = info.get("follows") or None
        if follows and to == self._branch_target(record, follows):
            # It follows LIVE or PROMOTED: reload from the branch folder, which already
            # holds ``to``.
            try:
                _held, abs_path = self._stable_element(target, entry, follows)
            except LookupError as exc:
                return ActionResult("update", False, str(exc), error=exc)
        if piece:
            pieces = entry.get("pieces") if isinstance(entry.get("pieces"), Mapping) else {}
            if piece not in pieces:
                message = "v%03d has no piece %s." % (int(target.body.get("number", 0)), piece)
                return ActionResult("update", False, message)
            abs_path = os.path.join(abs_path, *str(pieces[piece]["path"]).split("/"))
        number = int(target.body.get("number", 0))
        ingestor = info.get("ingestor") or None
        rest = []
        try:
            for node in nodes:
                if self.handler.replace_input(node, abs_path):
                    self.handler.write_input_stamp(node, to, number)
                else:
                    rest.append(node)
            loaded = [e["name"] for e in self.ingestors()] if rest and ingestor else []
            if loaded and ingestor not in loaded:
                # It came in some other way (a Houdini Tik Import loader): bringing it
                # in again would fail, so it is not removed.
                return ActionResult(
                    "update", False, "Could not move it to v%03d in place." % number
                )
            for node in rest:
                self.handler.remove_input(node)
        except Exception as exc:  # the DCC's own error, shown in the hub
            return ActionResult("update", False, str(exc) or type(exc).__name__, error=exc)
        if rest:
            following = follows if follows and to == self._branch_target(record, follows) else None
            again = self.ingest(to, mode, role, ingestor, piece=piece, follow=following)
            if not again.ok:
                return ActionResult(
                    "update",
                    False,
                    "Removed the old version but could not bring v%03d in: %s"
                    % (number, again.message),
                    details=again.details,
                )
        result = ActionResult(
            "update", True, "%s is now v%03d." % (source["work_name"] or "The input", number)
        )
        self._record_switch(result, publish_version_id, to, mode, role or "")
        return result

    def _update_work_version_input(self, record, nodes, to: Optional[str]) -> ActionResult:
        """Move an unprotected work version input to ``to`` (default: its work's newest)."""
        index = self.engine.index
        if to is None:
            latest = index.latest_work_version(record.parent_id)
            to = latest.id if latest is not None else None
        if not to or to == record.id:
            return ActionResult("update", True, "Already up to date.")
        target = index.find(to)
        if target is None or target.kind != "work_version":
            return ActionResult("update", False, "There is no work version %s." % to)
        info = self.handler.ingest_info(nodes[0]) or {}
        mode = info.get("mode") or "reference"
        number = int(target.body.get("number", 0))
        abs_path = os.path.abspath(str(self.engine.ctx.file_path(target)))
        rest = []
        try:
            for node in nodes:
                if self.handler.replace_input(node, abs_path):
                    self.handler.write_input_stamp(node, to, number)
                else:
                    rest.append(node)
            for node in rest:
                self.handler.remove_input(node)
        except Exception as exc:  # the DCC's own error, shown in the hub
            return ActionResult("update", False, str(exc) or type(exc).__name__, error=exc)
        if rest:
            again = self.ingest_work_version(
                to, mode, ingestor=info.get("ingestor") or None, accept_unsafe=True
            )
            if not again.ok:
                return ActionResult(
                    "update",
                    False,
                    "Removed the old version but could not bring v%03d in: %s"
                    % (number, again.message),
                )
        result = ActionResult(
            "update",
            True,
            "%s is now work version v%03d." % (index.label(record.parent_id), number),
        )
        self._record_switch(result, record.id, to, mode, "source")
        return result

    def _branch_target(self, record, branch: str) -> Optional[str]:
        """The publish version a branch folder of ``record``'s publish holds now."""
        from tik_manager5.engine import stable_paths as sp

        if record is None or branch not in sp.BRANCH_FOLDERS:
            return None
        info = sp.read_stable(self.engine.publishing.stable_dir(record.parent_id), branch)
        return str(info.get("publish_version_id")) if info else None

    def select_input(self, publish_version_id: str) -> ActionResult:
        """Select what ``publish_version_id`` brought into the scene."""
        nodes = self._stamped(publish_version_id)
        try:
            self.handler.select_nodes(nodes)
        except Exception as exc:
            return ActionResult("select", False, str(exc) or type(exc).__name__, error=exc)
        return ActionResult("select", True, "Selected %d node(s)." % len(nodes))

    def remove_input(self, publish_version_id: str) -> ActionResult:
        """Take what ``publish_version_id`` brought in out of the scene, and record the
        removal, so the next work version no longer carries it (TM5-175). An input Tik
        Manager tracks but the scene no longer shows (its stamp was lost) is only dropped
        from the record."""
        nodes = self._stamped(publish_version_id)
        if not nodes:
            if publish_version_id not in self._tracked_ids():
                return ActionResult("remove", False, "Nothing in the scene uses that version.")
            result = ActionResult(
                "remove", True, "No longer tracked: the scene had nothing of it left."
            )
            return self._record_removal(result, publish_version_id)
        try:
            for node in nodes:
                self.handler.remove_input(node)
        except Exception as exc:
            return ActionResult("remove", False, str(exc) or type(exc).__name__, error=exc)
        result = ActionResult("remove", True, "Removed %d node(s)." % len(nodes))
        return self._record_removal(result, publish_version_id)

    # -- ingest records (TM5-175) ---------------------------------------------------------

    def _scene_key(self) -> str:
        try:
            scene = self.handler.get_scene_file()
        except Exception:  # an untitled scene, or a handler that cannot say
            scene = None
        return os.path.normcase(os.path.abspath(scene)) if scene else ""

    def _held_inputs(self) -> List[str]:
        """What was brought into the open scene while it was not a work version."""
        key = self._scene_key()
        return list(dict.fromkeys(i for k, i in self._unsaved_inputs if k == key))

    def _forget_held(self) -> None:
        self._unsaved_inputs = []

    def scene_replaced(self) -> None:
        """The DCC opened a scene or started a new one: what was held for the scene open
        before (``_record_ingest``) never came into this one. Every untitled scene has the
        same key, so the held inputs would otherwise go to the next untitled scene's work
        version."""
        self._forget_held()

    def _tracked_ids(self) -> List[str]:
        """The inputs Tik Manager records for the open scene: its work version's tracked
        inputs, or what is held for an unsaved scene. Never raises."""
        ctx = None
        try:
            ctx = self.context()
            if ctx is None:
                return self._held_inputs()
            return [i["id"] for i in self.engine.tracked_inputs(ctx.work_version_id)]
        except Exception as exc:  # the inventory still shows the stamps
            LOG.debug("could not read the tracked inputs: %s", exc)
            return []

    def _known_context(self) -> Tuple[str, Optional[SessionContext]]:
        """``(scene key, context())`` of the open scene, for ``_record_ingest`` and
        ``_record_removal`` to reuse later in the same action."""
        return self._scene_key(), self.context()

    def _context_again(self, known) -> Optional[SessionContext]:
        """``known``'s context (``_known_context``) while the same scene is open, else
        ``context()``: the scene's work version does not change while it stays open."""
        if known is not None and known[0] == self._scene_key():
            return known[1]
        return self.context()

    def _record_ingest(
        self,
        result: ActionResult,
        input_id: str,
        route: str,
        mode: str = "",
        role: str = "",
        known=None,
    ) -> ActionResult:
        """Record what was just brought in (``Engine.record_ingest``): on the open work
        version, or held for the work version an unsaved scene becomes. The ingest itself
        is done either way; a failure to record it is said in ``details``. ``known``: a
        ``_known_context`` from earlier in the action."""
        try:
            ctx = self._context_again(known)
            if ctx is None:
                self._unsaved_inputs.append((self._scene_key(), input_id))
            else:
                self.engine.record_ingest(
                    ctx.work_version_id, input_id, route=route, mode=mode, role=role
                )
        except Exception as exc:
            LOG.warning("could not record the ingest of %s: %s", input_id, exc)
            result.details = list(result.details) + [
                "Tik Manager could not record this ingest: %s" % exc
            ]
        return result

    def _record_removal(self, result: ActionResult, input_id: str, known=None) -> ActionResult:
        """Record that ``input_id`` left the open scene (Scene Inventory > Remove)."""
        try:
            ctx = self._context_again(known)
            if ctx is None:
                self._unsaved_inputs = [(k, i) for k, i in self._unsaved_inputs if i != input_id]
            else:
                self.engine.record_removal(ctx.work_version_id, input_id)
        except Exception as exc:
            LOG.warning("could not record the removal of %s: %s", input_id, exc)
            result.details = list(result.details) + [
                "Tik Manager could not record this removal: %s" % exc
            ]
        return result

    def _record_switch(
        self, result: ActionResult, old: str, new: Optional[str], mode: str, role: str
    ) -> None:
        """An update or switch: the old version left the scene, the new one came in."""
        if new and new != old:
            try:
                known = self._known_context()
            except Exception as exc:  # each record says why it could not be made
                LOG.debug("could not read the open scene's context: %s", exc)
                known = None
            self._record_removal(result, old, known=known)
            self._record_ingest(result, new, "dcc.update_input", mode, role, known=known)

    def ingest_file(self, abs_path: str, mode: str = "import") -> ActionResult:
        """Import or reference a plain file through the DCC handler. When the file is a
        publish version's element, the ingest is recorded like any other (TM5-175); any
        other file is the artist's own responsibility."""
        method = "reference_scene" if mode == "reference" else "import_scene"
        if not hasattr(self.handler, method):
            return ActionResult(
                mode,
                False,
                "%s cannot %s a file by its path; %s a publish version instead, which picks "
                "the ingest that fits its element." % (self.handler.name, mode, mode),
            )
        try:
            if mode == "reference":
                self.handler.reference_scene(abs_path)
            else:
                self.handler.import_scene(abs_path)
        except Exception as exc:  # the DCC's own error, shown in the hub
            return ActionResult(mode, False, str(exc) or type(exc).__name__, error=exc)
        verb = "Referenced" if mode == "reference" else "Imported"
        result = ActionResult(mode, True, "%s %s" % (verb, os.path.basename(abs_path or "")))
        try:
            from tik_manager5.engine.publishing import inputs_from_paths

            self.engine.refresh()
            found = inputs_from_paths(self.engine.ctx, [abs_path])
        except Exception as exc:  # provenance never fails the ingest
            LOG.debug("could not match %s to a publish version: %s", abs_path, exc)
            found = []
        for input_id in found:
            self._record_ingest(result, input_id, "dcc." + mode, mode)
        return result

    def _element(self, publish_version_id: str, element: Optional[str]):
        """``(record, element, abs_path, source)`` of a publish version's element:
        ``source`` names the publishing work, its category and id."""
        index = self.engine.index
        self.engine.refresh()
        try:
            record = index.get(publish_version_id)
        except Exception:
            raise LookupError("There is no publish version %s." % publish_version_id) from None
        elements = [e for e in record.body.get("elements") or [] if isinstance(e, Mapping)]
        entry_path = record.body.get("entry")
        if element:
            picked = [e for e in elements if element in (e.get("role"), e.get("path"))]
        else:
            picked = [e for e in elements if entry_path in (e.get("role"), e.get("path"))]
            picked = picked or elements[:1]
        if not picked:
            raise LookupError(
                "Publish version v%03d has no %s element."
                % (int(record.body.get("number", 0)), element or "")
            )
        ancestors = {r.kind: r for r in index.ancestors(record.id)}
        work, category = ancestors.get("work"), ancestors.get("category")
        source = {
            "work_id": work.id if work is not None else "",
            "work_name": index.label(work.id) if work is not None else "",
            "category": index.label(category.id) if category is not None else "",
        }
        abs_path = os.path.abspath(str(self.engine.ctx.file_path(record, picked[0].get("path"))))
        return record, picked[0], abs_path, source

    def _handler_ingest(self, abs_path, publish_version_id, number, mode, namespace):
        """No ingestor plugins here: the DCC handler brings the scene in and stamps it.
        ``namespace`` goes to a handler that takes one (Maya's); the others ignore it."""
        before = self._stamped(publish_version_id)
        try:
            if hasattr(self.handler, "ingest"):
                kwargs = {"mode": mode}
                if namespace and _takes_namespace(self.handler.ingest):
                    kwargs["namespace"] = namespace
                self.handler.ingest(abs_path, publish_version_id, number, **kwargs)
            elif mode == "reference":
                if namespace and _takes_namespace(self.handler.reference_scene):
                    self.handler.reference_scene(abs_path, namespace)
                else:
                    self.handler.reference_scene(abs_path)
            else:
                self.handler.import_scene(abs_path)
        except Exception as exc:  # the DCC's own error, shown in the hub
            return ActionResult(mode, False, str(exc) or type(exc).__name__, error=exc)
        for node in _added(before, self._stamped(publish_version_id)):
            self._note_ingest(node, {"role": "", "mode": mode, "ingestor": ""})
        verb = "Referenced" if mode == "reference" else "Imported"
        return ActionResult(mode, True, "%s %s" % (verb, os.path.basename(abs_path)))


def _added(before: List[Any], after: List[Any]) -> List[Any]:
    """The nodes of ``after`` that are not in ``before``. Krita's nodes compare but have
    no hash, so they cannot go in a set."""
    try:
        known = set(before)
        return [node for node in after if node not in known]
    except TypeError:
        return [node for node in after if node not in before]


def _takes_namespace(method) -> bool:
    """Whether a handler method accepts a ``namespace`` argument. A method whose
    signature cannot be read is called without one."""
    try:
        params = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return False
    return "namespace" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def check_entry(
    plugin,
    label,
    state,
    message="",
    items=(),
    ignorable=True,
    fixable=False,
    selectable=False,
    version="",
    step="",
) -> dict:
    """One validator's result as the hub's publish window shows it. ``step`` is its step in a
    workflow file; without one it is the validator's name."""
    return {
        "step": step or plugin,
        "plugin": plugin,
        "label": label or plugin,
        "version": str(version or ""),
        "state": state,
        "message": message or "",
        "items": [str(i) for i in items],
        "ignorable": bool(ignorable),
        "fixable": bool(fixable),
        "selectable": bool(selectable),
    }


class _StepView:
    """A ``Step`` as ``WorkflowRunner._merged`` reads it (``step.step.settings``)."""

    def __init__(self, step):
        self.step = step
        self.id = step.id


def _scene_validator_steps(workflow, runner) -> list:
    """The steps of a workflow file that check the scene, in run order. One whose plugin is
    not loaded here counts when the file says it is a validator."""
    out = []
    for step in workflow.order():
        if step.kind not in ("", "validator"):
            continue
        try:
            info = runner.registry.get("validator", step.plugin, runner.dcc)
        except KeyError:
            if step.kind:
                out.append(step)
            continue
        if getattr(info.plugin, "target", "scene") == "scene":
            out.append(step)
    return out


def _unmet(runner, info, context, when, settings) -> str:
    """Why a publish skips a check or an extract whose condition is ``when``, in the publish's
    own words, or "" when it runs. Every condition reads the metadata, the step's settings or
    the category, work and DCC, all known before the publish. A plugin that cannot start
    reads "": running it says why."""
    if when is None:
        return ""
    from tik_manager5.workflows import Step

    step = _StepView(Step(info.name, info.name, when=when, settings=dict(settings or {})))
    try:
        values = runner._merged(info.plugin(), step, None, context, False).values
    except Exception as exc:
        LOG.debug("could not read the settings of %s: %s", info.name, exc)
        return ""
    reason = runner.unmet_condition(when, context, values)
    return "Skipped: %s." % reason if reason else ""


def _check_names(checks) -> List[str]:
    """The name to say for each check: its label, with the step's id when several steps of
    its plugin share the label, as the publish window names its rows."""
    steps: Dict[tuple, set] = {}
    for check in checks:
        steps.setdefault((check["plugin"], check["label"]), set()).add(check["step"])
    return [
        "%s (%s)" % (c["label"], c["step"])
        if len(steps[(c["plugin"], c["label"])]) > 1
        else c["label"]
        for c in checks
    ]


def _is_loaded(runner, kind: str, name: str) -> bool:
    try:
        runner.registry.get(kind, name, runner.dcc)
    except KeyError:
        return False
    return True


def _not_loaded(workflow, runner) -> list:
    """The plugins a workflow file names that are not loaded here, each once. Not its
    validators: the publish window lists those as unavailable checks."""
    kinds = {"extractor": ("extractor",), "action": ("hook",)}
    names = [
        step.plugin
        for step in workflow.steps
        if step.kind != "validator"
        and not any(
            _is_loaded(runner, kind, step.plugin)
            for kind in kinds.get(step.kind, ("validator", "extractor", "hook"))
        )
    ]
    return list(dict.fromkeys(names))


def _overlaid(settings, over) -> dict:
    """``settings`` with ``over`` on top, setting groups merged."""
    out = dict(settings or {})
    for key, value in (over or {}).items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            value = _overlaid(out[key], value)
        out[key] = value
    return out


def _extract_ids(workflow, runner) -> set:
    """The ids of the steps that are extracts, whether or not they are loaded here."""
    return {
        step.id
        for step in workflow.steps
        if step.kind == "extractor"
        or (not step.kind and _is_loaded(runner, "extractor", step.plugin))
    }


def _choice_names(step, extract_ids) -> tuple:
    """What a choice of the artist may call ``step``: its id, and its plugin's name unless
    that is an extract's id, which means that extract only. (The first step of a plugin
    usually has the plugin's own name.)"""
    return (step.id,) if step.plugin in extract_ids else (step.plugin, step.id)


def _tailored_file(workflow, runner, options, out):
    """A workflow file with the artist's choices for this publish (TM5-199). A choice names
    a step by its id, or every step of a plugin by the plugin's name; a name that is an
    extract's id means that step only (``_choice_names``). An optional extract
    switched off stays in the workflow, marked ``off``: the run records it as skipped, and
    the steps that need its file are skipped too."""
    skip = set(options.get("skip") or ())
    chosen = options.get("settings") or {}
    if not (skip or chosen):
        return workflow
    steps = []
    extracts = []  # the extracts that can run here; the run reports the others
    extract_ids = _extract_ids(workflow, runner)
    for step in workflow.steps:
        names = _choice_names(step, extract_ids)
        run_settings: Dict[str, Any] = {}
        for name in names:
            run_settings = _overlaid(run_settings, chosen.get(name))
        if run_settings:
            step = dataclasses.replace(step, run_settings=run_settings)
        info = None
        if step.kind in ("", "extractor"):
            try:
                info = runner.registry.get("extractor", step.plugin, runner.dcc)
            except KeyError:
                pass
        if info is not None:
            if skip.intersection(names):
                if getattr(info.plugin, "optional", False):
                    step = dataclasses.replace(step, off=True)
                else:
                    out.append("%s cannot be switched off; it ran." % step.plugin)
            extracts.append(step)
        steps.append(step)
    if extracts and all(step.off for step in extracts):
        raise ValueError("Every extract is switched off; switch one on to publish.")
    return dataclasses.replace(workflow, steps=tuple(steps))


def _tailored(workflow, runner, options, out, overrides=None):
    """``workflow`` without the optional extracts the artist switched off, with the
    category's own plugin settings on its steps (``overrides``: the default workflow has
    none of its own) and the artist's settings for this publish as each step's
    ``run_settings`` (applied last and recorded as the artist's, TM5-169). A workflow file
    has its own settings, so ``overrides`` are not for it (``_tailored_file``)."""
    if workflow is None:
        return workflow
    if not getattr(workflow, "builtin", False):
        return _tailored_file(workflow, runner, options, out)
    skip = set(options.get("skip") or ())
    chosen = options.get("settings") or {}
    overrides = overrides or {}
    if not (skip or chosen or overrides):
        return workflow
    steps = []
    extract_ids = _extract_ids(workflow, runner)
    for step in workflow.steps:
        # The publish window names an extract by its step here too.
        extract = step.kind == "extractor"
        names = _choice_names(step, extract_ids) if extract else (step.plugin,)
        if step.kind == "extractor" and skip.intersection(names):
            try:
                optional = getattr(
                    runner.registry.get("extractor", step.plugin, runner.dcc).plugin,
                    "optional",
                    False,
                )
            except KeyError:
                optional = True
            if optional:
                out.append("%s: skipped (switched off for this publish)." % step.plugin)
                continue
            out.append("%s cannot be switched off; it ran." % step.plugin)
        if overrides.get(step.plugin) and not step.settings:
            step = dataclasses.replace(step, settings=dict(overrides[step.plugin]))
        run_settings = next((chosen[name] for name in names if chosen.get(name)), None)
        if run_settings:
            step = dataclasses.replace(step, run_settings=dict(run_settings))
        steps.append(step)
    if any(s.kind == "extractor" for s in workflow.steps) and not any(
        s.kind == "extractor" for s in steps
    ):
        raise ValueError("Every extract is switched off; switch one on to publish.")
    return dataclasses.replace(workflow, steps=tuple(steps))


class _PublishStopped(Exception):
    """A publish stopped before any number was claimed; ``result`` says why."""

    def __init__(self, result):
        super().__init__(result.message)
        self.result = result


def _as_elements(items) -> list:
    """Extractor outputs as ``(role, path)`` pairs the engine commits, keeping an element's
    ``meta`` (a bundle's pieces). ``items`` may pair each output with the extractor that
    made it: the name goes in the meta (the element's type, TM5-167), and a role two
    extractors both made is qualified by the later one's name (``usd.preview``) so
    neither is lost."""
    out = []
    seen = set()
    for item in items:
        extractor = None
        if isinstance(item, tuple) and len(item) == 2 and hasattr(item[0], "role"):
            item, extractor = item
        role = getattr(item, "role", None)
        if role is None:
            out.append(tuple(item))
            seen.add(out[-1][0])
            continue
        meta = dict(getattr(item, "meta", None) or {})
        if extractor:
            meta.setdefault("extractor", str(extractor))
            if role in seen:
                role = "%s.%s" % (extractor, role)
        seen.add(role)
        if meta:
            from tik_manager5.plugins import ExtractedElement

            out.append(ExtractedElement(role, item.path, meta))
        else:
            out.append((role, item.path))
    return out


def _first_paragraph(cls) -> str:
    doc = cls.__dict__.get("__doc__") or getattr(sys.modules.get(cls.__module__), "__doc__", "")
    text = " ".join((doc or "").strip().split("\n\n", 1)[0].split())
    return text


def _schema(schema) -> dict:
    """A settings schema as JSON (``tik_manager5.sidecar.plugins.schema_dict``)."""
    try:
        from tik_manager5.sidecar.plugins import schema_dict
    except ImportError:
        return {}
    return schema_dict(schema)


def _jsonable(value):
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _entry_role(roles) -> str:
    """The element a publish version opens with: the scene file (``scene``, or TM4's
    ``source``), else the first one written."""
    for role in ("scene", "source"):
        if role in roles:
            return role
    return roles[0]


def _ignore_reasons(ignore) -> dict:
    """``{validator: reason}`` from a mapping, or from bare names (no reason given)."""
    if isinstance(ignore, Mapping):
        return {str(k): str(v or "").strip() for k, v in ignore.items()}
    return {str(name): "" for name in ignore or ()}


def _validation_entry(
    plugin, label, version, target, state, message, ignorable, ignored, reasons, step=""
):
    """``reasons`` is what the artist said, by step id or by validator."""
    entry = {
        "plugin": plugin,
        "label": label or plugin,
        "version": version or "",
        "target": target or "scene",
        "state": state,
        "message": message or "",
        "ignorable": bool(ignorable),
        "ignored": bool(ignored),
    }
    if ignored:
        entry["reason"] = reasons.get(step) or reasons.get(plugin, "")
    return entry


def _workflow_validations(runner, result, reasons, required) -> list:
    """Every validator's result as the engine records it (its worst, when several steps run
    it), then the required validators that were not steps: ``not_run`` when loaded here, else
    ``unavailable``."""
    from tik_manager5.engine.gates import STATES, worst_per_validator

    registry = getattr(runner, "registry", None)
    dcc = getattr(runner, "dcc", None)

    def info(name):
        try:
            return registry.get("validator", name, dcc)
        except (AttributeError, KeyError):
            return None

    ran = {r.step: r for r in result.steps}
    entries = []
    for step in result.provenance()["steps"]:
        if step.get("kind") != "validator":
            continue
        name = step["plugin"]
        found = info(name)
        outcome = ran.get(step["id"])
        state = outcome.state if outcome is not None else "not_run"
        if state not in STATES:  # blocked by an earlier failure
            state = "not_run"
        validation = getattr(outcome, "validation", None)
        ignorable = (
            validation.ignorable
            if validation is not None
            else getattr(getattr(found, "plugin", None), "ignorable", True)
        )
        entries.append(
            _validation_entry(
                name,
                getattr(found, "label", name),
                step.get("version"),
                getattr(outcome, "target", ""),
                state,
                getattr(outcome, "message", ""),
                ignorable,
                bool(getattr(outcome, "ignored", False)),
                reasons,
                step["id"],
            )
        )
    said: Dict[str, list] = {}
    for entry in entries:
        if entry.get("reason"):
            said.setdefault(entry["plugin"], []).append(entry["reason"])
    entries = worst_per_validator(entries)
    for entry in entries:
        if entry["ignored"]:  # the reasons of its other steps too: one entry stands for all
            entry["reason"] = "; ".join(dict.fromkeys(said.get(entry["plugin"], ())))
    seen = {entry["plugin"] for entry in entries}
    for name in required:
        if name in seen:
            continue
        seen.add(name)
        found = info(name)
        state = "not_run" if found is not None else "unavailable"
        message = "" if found is not None else "Not available in %s." % (dcc or "this DCC")
        label = getattr(found, "label", name)
        entries.append(_validation_entry(name, label, "", "", state, message, True, False, {}))
    return entries


def _report_validations(report, reasons) -> list:
    """A duck-typed runner's validation report as the engine records it."""
    ignored = set(getattr(report, "ignored", ()) or ())
    entries = []
    for item in getattr(report, "results", None) or []:
        name = getattr(item, "plugin", "") or "validator"
        state = getattr(getattr(item, "state", None), "value", getattr(item, "state", "ok"))
        ignorable = getattr(item, "ignorable", True)
        entries.append(
            _validation_entry(
                name,
                name,
                "",
                "scene",
                str(state),
                getattr(item, "message", ""),
                ignorable,
                ignorable and name in ignored,
                reasons,
            )
        )
    return entries


def _as_workflow_runner(runner):
    """``runner`` as a ``tik_manager5.workflows.WorkflowRunner``: itself, one made from a
    ``PublishRunner``, or None for anything else (a duck-typed runner keeps the
    validate / extract flow)."""
    if runner is None:
        return None
    if callable(getattr(runner, "run_workflow", None)):
        return runner
    try:
        from tik_manager5.plugins import PublishRunner
        from tik_manager5.workflows import WorkflowRunner
    except ImportError:
        return None
    if isinstance(runner, PublishRunner):
        return WorkflowRunner.from_runner(runner)
    return None


def _joined(values) -> str:
    """``"import + reference"``: the distinct non-empty values, in order."""
    out = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return " + ".join(out)


def _clock(when) -> str:
    """``HH:MM`` in this machine's time zone for an aware datetime, or ""."""
    if when is None:
        return ""
    try:
        return when.astimezone().strftime("%H:%M")
    except (ValueError, OverflowError, OSError):
        return ""


#: Windows: start the hub without a console window (``CREATE_NO_WINDOW``).
_NO_WINDOW = 0x08000000


def hub_log_path() -> str:
    """Where a hub started from a DCC writes its output (it has no console)."""
    return os.path.join(tempfile.gettempdir(), "tik_manager5_hub.log")


def spawn_hub(
    args: List[str], env: dict, on_failure: Optional[Callable[[str], None]] = None
) -> subprocess.Popen:
    """Start the hub detached from the DCC: no console window on Windows (``mayapy`` and
    ``python`` are console programs), and its output goes to ``hub_log_path()`` so a
    hub that fails to start still says why.

    A hub that cannot start (no PySide6, a broken install) exits at once. Without
    ``on_failure`` this waits ``_START_GRACE_S`` for that and raises ``RuntimeError`` with
    the reason. With it, it returns at once and a thread watches instead, calling
    ``on_failure(message)`` (from that thread) if the hub failed: the DCC's menu click then
    never freezes the DCC while the hub starts."""
    kwargs = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = _NO_WINDOW
    log_path = hub_log_path()
    with open(log_path, "ab") as log:
        start = log.tell()
        process = subprocess.Popen(
            args,
            env=hub_environment(env),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            close_fds=True,
            **kwargs,
        )
    if sys.platform.startswith("win"):
        _let_come_to_front(getattr(process, "pid", 0))
    if on_failure is not None:
        import threading

        def watch() -> None:
            message = _start_failure(process, log_path, start)
            if message:
                on_failure(message)

        threading.Thread(target=watch, name="tik-hub-start", daemon=True).start()
        return process
    message = _start_failure(process, log_path, start)
    if message:
        raise RuntimeError(message)
    return process


def _start_failure(process: subprocess.Popen, log_path: str, start: int) -> Optional[str]:
    """Why ``process``, a hub just started, failed at once; None while it runs (or when it
    finished cleanly)."""
    try:
        code = process.wait(timeout=_START_GRACE_S)
    except subprocess.TimeoutExpired:
        return None
    if code == 0:
        return None
    return "The hub did not start (exit code %s). %s" % (code, _log_tail(log_path, start))


def _let_come_to_front(pid: int) -> None:
    """Windows: the DCC, in front while its menu is used, lets the new hub take the
    foreground; otherwise Windows opens the hub behind the DCC."""
    try:
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(int(pid))
    except Exception:
        pass


#: How long ``spawn_hub`` watches a new hub for an immediate failure.
_START_GRACE_S = 0.8


def _log_tail(path: str, start: int, lines: int = 4) -> str:
    try:
        with open(path, "rb") as stream:
            stream.seek(start)
            text = stream.read().decode("utf-8", "replace").strip()
    except OSError:
        text = ""
    tail = "\n".join(text.splitlines()[-lines:])
    return ("Its last words:\n" + tail) if tail else "See %s." % path


def _spawn(args: List[str], env: dict) -> None:
    spawn_hub(args, env)


_VIDEO = (".mp4", ".mov", ".avi", ".mkv", ".webm")


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(record.getMessage())
        except Exception:
            pass


@contextlib.contextmanager
def _warnings_of(name: str):
    """The warnings logger ``name`` writes inside the block, as a list of lines."""
    logger = logging.getLogger(name)
    handler = _Collect()
    logger.addHandler(handler)
    try:
        yield handler.lines
    finally:
        logger.removeHandler(handler)


def _preview_without_movie(steps) -> bool:
    """Whether a publish's preview extract made its images (role ``preview``) but no
    video (role ``review``)."""
    for step in steps:
        if getattr(step, "kind", "") != "extractor" or getattr(step, "state", "") != "ok":
            continue
        roles = {getattr(e, "role", "") for e in getattr(step, "elements", None) or ()}
        if "preview" in roles and "review" not in roles:
            return True
    return False


def _remove_empty(folder) -> None:
    """Remove a preview folder a failed run left empty (and nothing else)."""
    from pathlib import Path

    try:
        for path in sorted(Path(folder).rglob("*"), reverse=True):
            if path.is_dir():
                path.rmdir()
        Path(folder).rmdir()
    except OSError:
        pass


def _failed(action: str, exc: BaseException) -> ActionResult:
    LOG.debug("%s failed", action, exc_info=exc)
    return ActionResult(action, False, str(exc) or type(exc).__name__, error=exc)
