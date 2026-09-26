"""The panel's brain: five actions over the engine, and no Qt.

``Session`` binds an engine to a DCC handler and works out where the open scene
sits (which work, which version, whose) with ``Engine.context_for_path``, an
indexed lookup of the scene path. The five panel actions are:

- ``save``: overwrite the open version. When the engine refuses
  (``VersionUpRequired``: someone else's version, or a published one) it
  versions up instead and says why, so the panel can tell the artist.
- ``version_up``: save the next version of the current work, with notes.
- ``new_work``: create (or reuse) a work under a task, then version it up.
- ``publish``: validators and extractors through ``tik.plugins`` when it is
  installed, otherwise a copy of the scene, into a two-phase engine publish.
- ``open_hub``: launch the hub, if one is configured.

Every action returns an ``ActionResult`` instead of raising, so the UI only
shows messages.

The engine needs Python 3.11. DCCs that ship 3.9 or 3.10 will talk to the
engine through the sidecar (``RemoteEngine``); that transport is not built yet,
so ``open_engine`` raises ``EngineUnavailable`` there with a clear message.

Presence: opening a version, starting a new work and versioning up write this
user's presence note for the work (``Engine.open_presence``). The panel calls
``heartbeat`` on a timer (every ``heartbeat_interval`` seconds), which also
notices a scene opened through the DCC's own File menu, and ``close`` clears
the note. ``SessionContext.open_by`` lists the others who have the work open,
and the label says "also open by Anil since 10:02". Presence is advisory: it
never blocks an action, and a presence failure never fails one.

Python 3.9 syntax. ``tik`` is imported lazily so this module imports in any DCC.
"""

from __future__ import annotations

import dataclasses
import getpass
import logging
import os
import shlex
import shutil
import socket
import subprocess
import sys
from typing import Any, Callable, List, Optional, Sequence, Tuple

__all__ = [
    "ENGINE_MIN_PYTHON",
    "ActionResult",
    "EngineUnavailable",
    "RemoteEngine",
    "Session",
    "SessionContext",
    "OpenByOther",
    "TaskChoice",
    "find_project_root",
    "open_engine",
]

LOG = logging.getLogger(__name__)

ENGINE_MIN_PYTHON = (3, 11)
METADATA_DIR = ".tik"
HUB_ENV = "TIK_HUB_COMMAND"


def _python():
    return tuple(sys.version_info[:2])


class EngineUnavailable(RuntimeError):
    """The engine cannot run in this Python and no remote engine is available."""


class RemoteEngine:
    """The engine, reached through the sidecar (JSON-RPC over localhost HTTP).

    DCCs on Python 3.9/3.10 cannot import the engine in process. They will
    start or find the sidecar, read its port and bearer token from the
    per-user launch file (decision 0001, section 3), and call the same methods
    ``Session`` calls on ``Engine``: ``get``, ``children``, ``label``,
    ``version_up``, ``save``, ``prepare_publish``, ``commit_publish``...
    The scene handler stays in the DCC: the sidecar would ask the bridge to
    save to the path it generated.

    Not implemented yet.
    """

    def __init__(self, endpoint: str = "", token: str = ""):
        raise EngineUnavailable(
            "Tik Manager's engine needs Python %d.%d+ and this DCC runs Python %d.%d. "
            "The sidecar connection for older DCC Pythons is not built yet."
            % (ENGINE_MIN_PYTHON + _python())
        )


def find_project_root(path: Optional[str]) -> Optional[str]:
    """The nearest folder at or above ``path`` holding a ``.tik`` metadata folder."""
    if not path:
        return None
    current = os.path.abspath(str(path))
    if not os.path.isdir(current):
        current = os.path.dirname(current)
    while True:
        if os.path.isdir(os.path.join(current, METADATA_DIR)):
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
    """An in-process ``Engine`` on the project's ``FileStore``.

    ``user`` defaults to ``TIK_USER`` or the login name; the store actor is
    ``<user>@<host>``. Raises ``EngineUnavailable`` on Python < 3.11.
    """
    if _python() < ENGINE_MIN_PYTHON:
        return RemoteEngine()  # raises EngineUnavailable with the reason
    from tik.engine import Engine, Principal
    from tik.store.fs import FileStore

    user = user or os.environ.get("TIK_USER") or getpass.getuser()
    host = socket.gethostname().split(".")[0] or "localhost"
    root = metadata_root or os.path.join(project_root, METADATA_DIR)
    store = FileStore(root, "%s@%s" % (user, host))
    return Engine(store, project_root, Principal(user, display_name or user))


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

    version_id: str
    work_id: str
    task_id: str
    number: int
    author: str
    mine: bool
    frozen: bool
    #: Folder labels from the top, then the task label.
    path: List[str]
    step: str
    work_name: str
    scene_path: str
    file_format: str
    #: Others who have this work open right now, earliest first.
    open_by: Tuple[OpenByOther, ...] = ()

    @property
    def label(self) -> str:
        """``"shot010 / animation / v006, yours, also open by Anil since 10:02"``."""
        place = self.path[-2] if len(self.path) > 1 else (self.path[0] if self.path else "")
        step = self.step or (self.path[-1] if self.path else "")
        who = "yours" if self.mine else "by %s" % self.author
        text = "%s / %s / v%03d, %s" % (place, step, self.number, who)
        if self.frozen:
            text += ", published"
        if self.open_by:
            text += ", also open by " + ", ".join(o.text for o in self.open_by)
        return text

    @property
    def long_label(self) -> str:
        return " / ".join(list(self.path) + [self.work_name, "v%03d" % self.number])


@dataclasses.dataclass(frozen=True)
class TaskChoice:
    task_id: str
    label: str


@dataclasses.dataclass
class ActionResult:
    """What an action did, for the panel to show."""

    action: str
    ok: bool
    message: str
    #: The version record written or saved over, if any.
    version: Any = None
    #: The publish record, for ``publish``.
    publish: Any = None
    #: Set when ``save`` had to become a version up: the engine's reason.
    version_up_reason: Optional[str] = None
    details: List[str] = dataclasses.field(default_factory=list)
    error: Optional[BaseException] = None

    @property
    def fell_back(self) -> bool:
        return self.version_up_reason is not None


def _version_up_required():
    from tik.core.errors import VersionUpRequired

    return VersionUpRequired


class Session:
    """The five panel actions for one DCC handler over one engine.

    ``runner`` is a ``tik.plugins.PublishRunner`` (or anything with its
    ``context``/``validate``/``extract`` methods). When omitted, one is built
    from the installed plugins if ``tik.plugins`` imports; with no extractors
    for this DCC the publish falls back to copying the scene file.
    """

    def __init__(
        self,
        engine,
        handler,
        runner=None,
        hub_command: Optional[str] = None,
        launcher: Optional[Callable[[List[str], dict], Any]] = None,
        product_type: str = "scene",
    ):
        self.engine = engine
        self.handler = handler
        self._runner = runner
        self._runner_checked = runner is not None
        self.hub_command = hub_command if hub_command is not None else os.environ.get(HUB_ENV)
        self._launcher = launcher or _spawn
        self.product_type = product_type
        #: The work this session holds a presence note for.
        self.presence_work: Optional[str] = None

    # -- context ------------------------------------------------------------------------

    def context(self) -> Optional[SessionContext]:
        """Where the open scene is, or None if it is not a version of this project."""
        scene = self.handler.get_scene_file()
        if not scene:
            return None
        self.engine.refresh()  # another machine may have published this version
        opened = self.engine.context_for_path(scene)
        if opened is None:
            return None
        return self._context_for(self.engine.get(opened.version_id))

    def _context_for(self, version) -> SessionContext:
        index = self.engine.index
        work = index.get(version.parent_id)
        task = index.get(work.parent_id)
        folders = [index.label(r.id) for r in index.ancestors(task.id) if r.kind == "folder"]
        folders.reverse()
        author = version.body.get("author", "")
        return SessionContext(
            version_id=version.id,
            work_id=work.id,
            task_id=task.id,
            number=int(version.body.get("number", 0)),
            author=author,
            mine=author == self.engine.principal.id,
            frozen=self.engine.is_frozen(version.id),
            path=folders + [index.label(task.id)],
            step=task.body.get("step", ""),
            work_name=index.label(work.id),
            scene_path=version.body.get("scene_path", ""),
            file_format=version.body.get("file_format", ""),
            open_by=tuple(self.others(work.id)),
        )

    def others(self, work_id: str) -> List[OpenByOther]:
        """Who else has ``work_id`` open. Empty when presence cannot be read."""
        try:
            seen = self.engine.who_has_open(work_id)
        except Exception as exc:  # presence is advisory; never break the panel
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
        if self.handler.get_scene_file():
            return "Not a Tik Manager version"
        return "Untitled scene"

    def tasks(self) -> List[TaskChoice]:
        """Every task in the project, labelled by its folder path, for the New Work picker."""
        index = self.engine.index
        index.refresh()
        out = []
        for task in index.records("task"):
            if index.is_deleted(task.id):
                continue
            names = [index.label(r.id) for r in index.ancestors(task.id) if r.kind == "folder"]
            names.reverse()
            out.append(TaskChoice(task.id, " / ".join(names + [index.label(task.id)])))
        return sorted(out, key=lambda t: t.label.lower())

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
        """Seconds between ``heartbeat`` calls the panel should make."""
        return float(getattr(self.engine, "heartbeat_interval", 60.0))

    def _track(self, work_id: str, version_id: Optional[str]) -> None:
        """Hold a presence note for ``work_id`` (and only it). Never raises."""
        try:
            if self.presence_work == work_id:
                self.engine.heartbeat(work_id, version_id=version_id)
                return
            if self.presence_work is not None:
                self.engine.close_presence(self.presence_work)
                self.presence_work = None
            self.engine.open_presence(work_id, version_id=version_id, dcc=self.handler.name)
            self.presence_work = work_id
        except Exception as exc:  # presence is advisory
            LOG.debug("presence for %s failed: %s", work_id, exc)

    def heartbeat(self) -> Optional[SessionContext]:
        """Keep this user's presence note fresh; call it on a timer.

        Follows the open scene: a scene opened through the DCC's own menus moves
        the note to its work, an untitled or foreign scene clears it. Returns the
        context it found. Never raises.
        """
        try:
            ctx = self.context()
        except Exception as exc:
            LOG.debug("heartbeat could not read the context: %s", exc)
            return None
        if ctx is None:
            self.close()
        else:
            self._track(ctx.work_id, ctx.version_id)
        return ctx

    def close(self) -> None:
        """Clear this user's presence note (the panel or the DCC is closing). Never raises."""
        work_id, self.presence_work = self.presence_work, None
        if work_id is None:
            return
        try:
            self.engine.close_presence(work_id)
        except Exception as exc:
            LOG.debug("could not clear presence of %s: %s", work_id, exc)

    # -- actions ------------------------------------------------------------------------------

    def save(self, notes: str = "") -> ActionResult:
        """Save over the open version, or version up when the engine requires it."""
        ctx = self.context()
        if ctx is None:
            return ActionResult(
                "save",
                False,
                "This scene is not a Tik Manager version yet. Use New Work to start one.",
            )
        version_up_required = _version_up_required()
        try:
            record = self.engine.save(ctx.version_id, self.handler)
        except version_up_required as exc:
            reason = getattr(exc, "reason", str(exc))
            result = self._version_up(ctx, notes, action="save")
            if result.ok:
                result.version_up_reason = reason
                result.message = "Save became Version Up: %s. Saved v%03d." % (
                    reason,
                    result.version.body["number"],
                )
            return result
        except Exception as exc:
            return _failed("save", exc)
        self._track(ctx.work_id, ctx.version_id)
        return ActionResult("save", True, "Saved v%03d." % ctx.number, version=record)

    def version_up(self, notes: str = "") -> ActionResult:
        ctx = self.context()
        if ctx is None:
            return ActionResult(
                "version_up",
                False,
                "This scene is not a Tik Manager version yet. Use New Work to start one.",
            )
        return self._version_up(ctx, notes)

    def _version_up(self, ctx: SessionContext, notes: str, action: str = "version_up"):
        try:
            record = self.engine.version_up(
                ctx.work_id,
                self.handler,
                notes,
                derived_from=ctx.version_id,
                file_format=self._file_format(ctx),
            )
        except Exception as exc:
            return _failed(action, exc)
        self._track(record.parent_id, record.id)
        return ActionResult(action, True, "Saved v%03d." % record.body["number"], version=record)

    def new_work(
        self, task_id: str, name: str, notes: str = "", file_format: Optional[str] = None
    ) -> ActionResult:
        """Save the open scene as the next version of work ``name`` under ``task_id``.

        The work is created when the task has none of that name for this DCC.
        """
        try:
            work = self._find_work(task_id, name)
            if work is None:
                work = self.engine.create_work(task_id, name, self.handler.name)
            ctx = self.context()
            record = self.engine.version_up(
                work.id,
                self.handler,
                notes,
                derived_from=ctx.version_id if ctx is not None else None,
                file_format=file_format or self._file_format(None),
            )
        except Exception as exc:
            return _failed("new_work", exc)
        self._track(record.parent_id, record.id)
        return ActionResult(
            "new_work",
            True,
            "Saved %s v%03d." % (name, record.body["number"]),
            version=record,
        )

    def _find_work(self, task_id: str, name: str):
        from tik.engine import naming

        key = naming.collision_key(name)
        dcc = naming.collision_key(self.handler.name)
        for work in self.engine.children(task_id, "work"):
            if (
                naming.collision_key(work.body.get("name", "")) == key
                and naming.collision_key(work.body.get("dcc", "_")) == dcc
            ):
                return work
        return None

    def publish(
        self,
        notes: str = "",
        product_name: Optional[str] = None,
        product_type: Optional[str] = None,
        ignore: Sequence[str] = (),
    ) -> ActionResult:
        """Publish the open version. Unsaved changes are saved first (maybe as a version up)."""
        ctx = self.context()
        if ctx is None:
            return ActionResult(
                "publish", False, "Save this scene as a Tik Manager version before publishing."
            )
        details = []
        if self.handler.is_modified():
            saved = self.save(notes)
            if not saved.ok:
                saved.action = "publish"
                return saved
            details.append(saved.message)
            ctx = self.context()
            if ctx is None:
                return ActionResult("publish", False, "The saved scene could not be found again.")
        product_name = product_name or ctx.work_name
        product_type = product_type or self.product_type
        runner = self._plugin_runner()
        try:
            if runner is not None:
                result = self._publish_with_runner(
                    runner, ctx, product_name, product_type, notes, ignore, details
                )
            else:
                result = self._publish_scene_copy(ctx, product_name, product_type, notes)
        except Exception as exc:
            result = _failed("publish", exc)
        result.details = details + result.details
        return result

    def _plugin_runner(self):
        if self._runner_checked:
            return self._runner
        self._runner_checked = True
        try:
            from tik.plugins import PluginRegistry, PublishRunner
        except ImportError:
            return None
        registry = PluginRegistry()
        try:
            registry.load_entry_points()
        except Exception as exc:  # a broken plugin never blocks the scene-copy publish
            LOG.warning("could not load publish plugins: %s", exc)
        if not registry.plugins("extractor", self.handler.name):
            return None
        self._runner = PublishRunner(registry, self.handler.name, dcc_handler=self.handler)
        return self._runner

    def _publish_scene_copy(self, ctx, product_name, product_type, notes):
        source = os.path.join(str(self.engine.project_root), *ctx.scene_path.split("/"))

        def extract(directory):
            target = os.path.join(str(directory), os.path.basename(source))
            shutil.copy2(source, target)
            return [("scene", target)]

        record = self.engine.publish(
            ctx.version_id, product_name, product_type, extract, "scene", notes=notes
        )
        return ActionResult(
            "publish",
            True,
            "Published %s v%03d from v%03d." % (product_name, record.body["number"], ctx.number),
            publish=record,
        )

    def _publish_with_runner(self, runner, ctx, product_name, product_type, notes, ignore, out):
        context = runner.context(step=ctx.step, name=ctx.work_name, version=ctx.number)
        # Validate before claiming, so a failed check does not burn a publish number.
        report = runner.validate(context, ignore=ignore)
        for item in getattr(report, "results", []):
            out.append("%s: %s" % (getattr(item, "plugin", "?"), getattr(item, "message", "")))
        if not report.passed:
            return ActionResult("publish", False, "Validation failed; nothing was published.")
        ticket = self.engine.prepare_publish(ctx.version_id, product_name, product_type)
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
                "%s; v%03d of %s was released unpublished."
                % (failure, ticket.number, product_name),
            )
        roles = [role for role, _path in elements]
        entry = "scene" if "scene" in roles else roles[0]
        record = self.engine.commit_publish(ticket, elements, entry, notes=notes)
        return ActionResult(
            "publish",
            True,
            "Published %s v%03d from v%03d." % (product_name, record.body["number"], ctx.number),
            publish=record,
        )

    def _extract(self, runner, ticket, context, ignore, out):
        """Run the extractors and the package validators into the prepared publish.

        Returns ``(failure message or None, [(role, path), ...])``.
        """
        outcomes = runner.extract(ticket.directory, context)
        failed = [x for x in outcomes if x.state == "failed"]
        for x in outcomes:
            if x.state != "ok":
                out.append("%s %s: %s" % (x.plugin, x.state, x.message))
        elements = [(e.role, e.path) for x in outcomes if x.state == "ok" for e in x.elements]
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
            LOG.warning("could not release publish v%03d: %s", ticket.number, exc)

    def open_hub(self) -> ActionResult:
        """Launch the hub (``TIK_HUB_COMMAND``), focused on the open version."""
        if not self.hub_command:
            message = "The hub is not configured. Set %s to the hub command." % HUB_ENV
            print("tik: " + message)
            return ActionResult("open_hub", False, message)
        args = shlex.split(self.hub_command, posix=not sys.platform.startswith("win"))
        env = dict(os.environ)
        env["TIK_PROJECT_ROOT"] = str(self.engine.project_root)
        ctx = self.context()
        if ctx is not None:
            env["TIK_FOCUS_ID"] = ctx.version_id
        try:
            self._launcher(args, env)
        except Exception as exc:
            return _failed("open_hub", exc)
        return ActionResult("open_hub", True, "Opening the hub.")

    # -- open ------------------------------------------------------------------------------------

    def open_version(self, version_id: str, force: bool = False) -> ActionResult:
        """Open a version's scene in the DCC."""
        try:
            opened = self.engine.open_version(version_id)
            self.handler.open(str(opened.abs_path), force=force)
        except Exception as exc:
            return _failed("open", exc)
        self._track(opened.work_id, opened.version_id)
        return ActionResult("open", True, "Opened v%03d." % opened.number)


def _clock(when) -> str:
    """``HH:MM`` in this machine's time zone for an aware datetime, or ""."""
    if when is None:
        return ""
    try:
        return when.astimezone().strftime("%H:%M")
    except (ValueError, OverflowError, OSError):
        return ""


def _spawn(args: List[str], env: dict) -> None:
    subprocess.Popen(args, env=env)


def _failed(action: str, exc: BaseException) -> ActionResult:
    LOG.debug("%s failed", action, exc_info=exc)
    return ActionResult(action, False, str(exc) or type(exc).__name__, error=exc)
