"""Serve the hub from inside a DCC: the hub is the one UI, the DCC does the scene work.

The DCC runs the same sidecar the hub otherwise launches for itself (``tik_manager5.sidecar``), on a
background thread, with ``dcc.*`` methods added. The hub that the DCC's shelf starts
attaches to it through a discovery file in this host's own runtime folder
(``run_hub.py --runtime-dir <folder>``), finds ``dcc`` in ``engine.hello`` and shows the work
buttons: Save New Work, Export Selection as Work, New Version, Ingest Version,
Publish, and Load / Import / Reference in this DCC.

Scene calls run on the DCC's main thread through ``call_in_main`` (Maya:
``maya.utils.executeInMainThreadWithResult``). ``dcc.wait`` is a long poll the hub keeps
open: it returns when the scene changes (``notify``) or when the shelf asks the hub to come
to the front (``request_raise``).

Needs the engine, so Python 3.9+ at run time (TM5-156); Python 3.9 syntax like the rest of the
bridge (``tik_manager5.sidecar`` is imported when the host starts, not at import).
"""

from __future__ import annotations

import atexit
import dataclasses
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Union

from tik_bridge.scene_presence import ScenePresence
from tik_bridge.session import ActionResult, Session

LOG = logging.getLogger(__name__)

_EMPTY_STATE = {"scene": "", "modified": False, "context": None, "updates": 0, "read_only": None}

__all__ = ["DccHost", "prune_runtime_dirs", "result_dict", "runtime_dir_for"]

#: Longest ``dcc.wait`` the host holds a request for, in milliseconds.
MAX_WAIT_MS = 60000
#: A hub that has not polled for this long is gone (it polls again at once).
HUB_GONE_AFTER_S = 5.0


def _has_preview(handler) -> bool:
    """Whether Tik Manager ships a preview extractor for this DCC (Create Preview, TM5-152).
    A studio's own preview plugin still runs through ``dcc.create_preview``."""
    from tik_bridge.plugins import BUILTIN_FOLDER

    name = str(getattr(handler, "name", "") or "").lower()
    return bool(name) and (BUILTIN_FOLDER / name / "extract" / "preview.py").is_file()


def _extensions():
    from tik_bridge import extensions

    return extensions


def runtime_dir_for(dcc: str, pid: Optional[int] = None) -> str:
    """This DCC process's own runtime folder: a standalone hub never attaches to it by
    accident, and two Mayas never share one."""
    from tik_manager5.sidecar.discovery import discovery_path

    base = os.path.dirname(str(discovery_path()))
    return os.path.join(base, "dcc", "%s-%d" % (dcc or "dcc", pid or os.getpid()))


def prune_runtime_dirs(base: Optional[str] = None) -> int:
    """Remove the runtime folders of DCCs that are no longer running (a DCC that crashed or
    was killed never removes its own). A folder is removed only when its name ends in a
    process id that is gone and it holds nothing but discovery files. Returns how many."""
    import re

    from tik_manager5.sidecar.discovery import DISCOVERY_NAME, discovery_path, pid_alive

    root = base or os.path.join(os.path.dirname(str(discovery_path())), "dcc")
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    removed = 0
    for name in names:
        match = re.match(r"^.+-(\d+)$", name)
        if not match or int(match.group(1)) == os.getpid() or pid_alive(int(match.group(1))):
            continue
        folder = os.path.join(root, name)
        try:
            entries = os.listdir(folder)
            if any(e != DISCOVERY_NAME and not e.endswith(".tmp") for e in entries):
                continue
            for entry in entries:
                os.unlink(os.path.join(folder, entry))
            os.rmdir(folder)
            removed += 1
        except OSError:
            continue
    return removed


def _updates(entries) -> int:
    """How many inventory entries Update can move: out of date and not a tracked input
    whose stamp is gone from the scene (TM5-175), as the hub's inventory dialog counts."""
    return sum(1 for e in entries if e["out_of_date"] and e.get("in_scene") is not False)


def result_dict(result: ActionResult) -> Dict[str, Any]:
    """An ``ActionResult`` as JSON for the hub."""
    work_version = result.work_version
    publish_version = result.publish_version
    out = {
        "action": result.action,
        "ok": bool(result.ok),
        "message": result.message,
        "details": list(result.details),
        "work_version_id": getattr(work_version, "id", None),
        "work_id": getattr(work_version, "parent_id", None),
        "publish_version_id": getattr(publish_version, "id", None),
        "checks": [dict(c) for c in getattr(result, "checks", None) or []],
        "scene_hash": getattr(result, "scene_hash", None),
        "ingested": getattr(result, "ingested", None),
    }
    preview = getattr(result, "preview", None)
    if preview is not None:  # the hub sends exactly this one to review
        out["version_id"], out["preview_id"] = preview.parent_id, preview.id
    return out


class DccHost:
    """The sidecar inside a DCC, serving ``dcc.*`` for ``handler``.

    ``call_in_main(fn)`` runs ``fn`` on the DCC's main thread and returns its result
    (default: call it here). ``session_factory(engine, handler)`` makes the ``Session``
    the actions run through (tests pass one with a fake launcher).
    """

    def __init__(
        self,
        handler,
        call_in_main: Optional[Callable[[Callable[[], Any]], Any]] = None,
        runtime_dir: Optional[str] = None,
        session_factory: Optional[Callable[[Any, Any], Session]] = None,
        principal=None,
        window_handle: Union[int, Callable[[], Optional[int]], None] = None,
        wake_hotkey: Optional[str] = None,
    ):
        self.handler = handler
        self._call_in_main = call_in_main or (lambda fn: fn())
        self._runtime_dir = runtime_dir
        self._session_factory = session_factory or (lambda engine, h: Session(engine, h))
        self._principal = principal
        #: The DCC's main window (a Windows HWND): the hub makes it its owner window, so the
        #: hub stays in front of the DCC. A callable finds it on each hello (ZBrush, whose
        #: window may not be shown yet when its startup script starts the host).
        self.window_handle = window_handle
        #: For a DCC that runs Python only while a button does (ZBrush): the hotkey the
        #: hub posts to wake it for each request (``tik_manager5.sidecar.wake``).
        self.wake_hotkey = wake_hotkey
        self._sessions: Dict[str, Session] = {}
        #: The publish job per project handle (``dcc.publish_start``).
        self._jobs: Dict[str, Dict[str, Any]] = {}
        #: The last ``dcc.state`` read per project handle, answered while a publish runs.
        self._states: Dict[str, Dict[str, Any]] = {}
        self._job_seq = 0
        self._changed = threading.Condition()
        self._seq = 0
        self._raise_seq = 0
        #: Hubs holding a ``dcc.wait`` now, and when the last one returned (TM5-155).
        self._waiting = 0
        self._last_wait = None
        #: Waits that began before :meth:`forget_hubs` are a gone hub's: the generation
        #: of each held wait, and of the last one that returned.
        self._hub_gen = 0
        #: The last hub said it closed (``dcc.hub_closed``) and none has waited since.
        self._said_closed = False
        self._held_gens: List[int] = []
        self._last_wait_gen = 0
        #: Hub ``events.poll`` long polls held now: not work either (:meth:`busy`).
        self._polling = 0
        #: The newest ``since`` a hub has waited with: a hub that heard a change waits
        #: from it next (:meth:`heard`).
        self._latest_since = 0
        #: Who has this open, kept current while a hub follows this DCC (TM5-187).
        self.presence = self._scene_presence()
        self.api = None
        self.server = None
        self.discovery = None
        #: The DCC's version, read once on its main thread (``dcc_version``).
        self._dcc_version = None  # type: Optional[str]

    def _scene_presence(self) -> ScenePresence:
        return ScenePresence(lambda: list(self._sessions.values()), self.hub_attached)

    # -- life ----------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self.server is not None

    @property
    def runtime_dir(self) -> str:
        if self._runtime_dir is None:
            self._runtime_dir = runtime_dir_for(self.handler.name)
        return self._runtime_dir

    def start(self) -> "DccHost":
        """Listen on 127.0.0.1 and write the discovery file. Idempotent."""
        if self.server is not None:
            return self
        from datetime import datetime, timezone

        from tik_manager5 import __version__
        from tik_manager5.cache.location import default_cache_dir
        from tik_manager5.sidecar.api import PROTOCOL_VERSION, READ_MAX_AGE, Dispatcher, SidecarApi
        from tik_manager5.sidecar.discovery import write_discovery
        from tik_manager5.sidecar.server import SidecarServer
        from tik_manager5.support import logs

        # start() runs on the DCC's main thread: read the version here, directly. Going
        # through the main-thread call from the main thread itself hung Maya 2027.
        try:
            self._dcc_version = str(self.handler.get_dcc_version() or "") or None
        except Exception:  # not the main thread after all: the sidecar's thread asks later
            self._dcc_version = None
        try:  # folders of DCCs that crashed or were killed (TM5-44)
            prune_runtime_dirs(os.path.dirname(self.runtime_dir))
        except Exception:  # never stop the DCC from serving the hub
            LOG.debug("could not prune old runtime folders", exc_info=True)
        # Each DCC writes its own log file (maya.jsonl, houdini.jsonl...), never one the
        # hub or another DCC writes (TM5-162). The DCC's own logging is left alone.
        logs.setup(self.handler.name, logs.user_level())
        # The hub's project index lives in a local cache: a project on a share opens
        # without re-reading every record.
        api = SidecarApi(self._principal, cache_dir=default_cache_dir(), read_max_age=READ_MAX_AGE)
        server = SidecarServer(Dispatcher(api, self.registry()))
        info = {
            "pid": os.getpid(),
            "port": server.port,
            "token": server.token,
            "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "version": __version__,
            "protocol_version": PROTOCOL_VERSION,
            "dcc": self.handler.name,
        }
        if self.wake_hotkey:
            info["wake_hotkey"] = self.wake_hotkey
        try:
            self.discovery = str(write_discovery(self.runtime_dir, info))
        except BaseException:
            server.close()
            raise
        self.presence = self._scene_presence()  # a stopped one never starts again
        server.start()
        self.api, self.server = api, server
        if not self.wake_hotkey:  # a DCC the hub must wake runs no thread in between
            self.presence.start()
        atexit.register(self.presence.stop)  # few DCCs call stop()
        return self

    def stop(self) -> None:
        if self.server is None:
            return
        from pathlib import Path

        from tik_manager5.sidecar.discovery import remove_discovery

        server, self.server = self.server, None
        server.close()
        if self.discovery:
            remove_discovery(Path(self.discovery), server.token)
            try:  # this process's own folder goes with it
                os.rmdir(os.path.dirname(self.discovery))
            except OSError:
                pass
        self.presence.stop()
        atexit.unregister(self.presence.stop)
        self._sessions.clear()
        self.api.close_all()
        with self._changed:
            self._changed.notify_all()

    # -- telling the hub -----------------------------------------------------------------

    def notify(self) -> None:
        """The scene changed (opened, saved, new): wake the hub's ``dcc.wait``."""
        with self._changed:
            self._seq += 1
            self._changed.notify_all()

    def scene_replaced(self) -> None:
        """The DCC opened a scene or started a new one (``Session.scene_replaced``). The
        scene callbacks call this before :meth:`notify`."""
        for session in list(self._sessions.values()):
            try:
                session.scene_replaced()
            except Exception:  # a scene event never breaks the DCC
                LOG.debug("could not forget the held inputs", exc_info=True)

    def request_raise(self) -> int:
        """Ask the attached hub to come to the front (the shelf's Tik Manager button).
        Returns the change's number, for :meth:`heard`."""
        with self._changed:
            self._seq += 1
            self._raise_seq = self._seq
            self._changed.notify_all()
            return self._seq

    def heard(self, seq: int) -> bool:
        """A hub has waited again since change ``seq``: it heard it and is alive."""
        with self._changed:
            return self._latest_since >= seq

    def wait(self, since: int, timeout_ms: int) -> Dict[str, Any]:
        timeout = max(0, min(int(timeout_ms), MAX_WAIT_MS)) / 1000.0
        with self._changed:
            self._said_closed = False  # a hub is following again
            self._waiting += 1
            gen = self._hub_gen
            self._held_gens.append(gen)
            self._latest_since = max(self._latest_since, int(since))
            self.presence.wake()
            try:
                if self._seq <= since and self.server is not None:
                    self._changed.wait(timeout)
                seq, raised = self._seq, self._raise_seq > since
            finally:
                self._waiting -= 1
                self._held_gens.remove(gen)
                self._last_wait = time.monotonic()
                self._last_wait_gen = gen
        return {"seq": seq, "raise": raised}

    def busy(self) -> bool:
        """A request other than a held long poll (``dcc.wait``, ``events.poll``) is being
        answered."""
        if self.server is None:
            return False
        with self._changed:
            held = self._waiting + self._polling
        return self.server.active > held

    def hub_attached(self) -> bool:
        """A hub is following this DCC: it holds a ``dcc.wait``, or held one in the last
        few seconds (between two polls). The Tik Manager button then raises that hub
        instead of starting a second one (TM5-155)."""
        with self._changed:
            if self._hub_gen in self._held_gens:
                return True
            last = self._last_wait if self._last_wait_gen == self._hub_gen else None
        return last is not None and time.monotonic() - last < HUB_GONE_AFTER_S

    def hub_closed(self) -> None:
        """The hub following this DCC said it is closing (``dcc.hub_closed``)."""
        with self._changed:
            self._hub_gen += 1
            self._said_closed = True
        self.presence.wake()

    def hub_spawned(self) -> None:
        """This DCC just started a hub: a "closed" said before is the previous hub's, and
        must not make the new one, still starting, look gone (a double click)."""
        with self._changed:
            self._said_closed = False

    def hub_gone(self) -> bool:
        """The last hub said it closed and none has waited since: the Tik Manager button
        starts a new one at once (its process may still be exiting)."""
        with self._changed:
            return self._said_closed

    def forget_hubs(self) -> None:
        """The hubs waiting so far are gone (a raise went unheard): their waits, held or
        just returned, no longer count as a hub attached, so the hub opened next does not
        take them for one and close itself."""
        with self._changed:
            self._hub_gen += 1
        self.presence.wake()

    # -- state ---------------------------------------------------------------------------

    def session(self, handle: str) -> Session:
        session = self._sessions.get(handle)
        if session is None:
            project = self.api.project(handle)
            session = self._sessions[handle] = self._session_factory(project.engine, self.handler)
        return session

    def dcc_version(self) -> str:
        """The DCC's version, read on its main thread: Maya answers ``cmds.about`` only
        there, and the hub asks from the sidecar's thread. Read once and kept. ``start()``
        reads it directly, being on the main thread; this goes through the main-thread
        call only when that found nothing."""
        if self._dcc_version is None:
            try:
                version = self._call_in_main(self.handler.get_dcc_version)
            except Exception:  # the DCC cannot say; the name is enough
                version = ""
            self._dcc_version = str(version or "")
        return self._dcc_version

    def info(self) -> Dict[str, Any]:
        handler = self.handler
        version = self.dcc_version()
        declared = getattr(handler, "capabilities", None)
        try:
            caps = set(declared()) if callable(declared) else set()
        except Exception as exc:  # a broken declaration falls back to probing
            LOG.debug("could not read the capabilities: %s", exc)
            caps = set()
        if _has_preview(handler):
            caps.add("preview")
        return {
            "name": handler.name,
            "version": str(version or ""),
            "pid": os.getpid(),
            "formats": list(getattr(handler, "formats", []) or []),
            #: What the DCC declares it does (TM5-155); the can_* keys repeat the ones the
            #: hub already read.
            "capabilities": sorted(caps),
            "can_import": "import" in caps or hasattr(handler, "import_scene"),
            "can_reference": "reference" in caps or hasattr(handler, "reference_scene"),
            "can_save_selection": bool(getattr(handler, "can_save_selection", False)),
            "can_capture_thumbnail": bool(getattr(handler, "thumbnails_enabled", False)),
            "can_preview": "preview" in caps,
            "window_handle": (
                self.window_handle() if callable(self.window_handle) else self.window_handle
            ),
            "hub_attached": self.hub_attached(),
        }

    def state(self, handle: Optional[str]) -> Dict[str, Any]:
        def read():
            scene = self.handler.current_scene()
            try:
                modified = bool(self.handler.is_modified())
            except Exception:
                modified = False
            ctx = None
            updates = 0
            read_only = None
            session = found = None
            if handle:
                session = self.session(handle)
                # The inventory works the context out too: one refresh and one presence
                # read of the share serve both.
                with session.reusing_context():
                    try:
                        inputs = session.inventory()
                        updates = _updates(inputs)
                    except Exception as exc:  # the badge is a hint; never break the state
                        LOG.debug("could not read the scene inventory: %s", exc)
                    found = session.context()
                if found is not None:
                    ctx = dataclasses.asdict(found)
                    ctx["open_by"] = [o.text for o in found.open_by]
                    ctx["label"] = found.long_label
                    ctx["is_latest"] = found.is_latest
                    ctx["latest_text"] = found.latest_text
                else:
                    read_only = session.read_only()
            self.presence.saw(handle or "", scene or "", session, found)
            return {
                "scene": scene or "",
                "modified": modified,
                "context": ctx,
                "updates": updates,
                "read_only": read_only,
            }

        key = handle or ""
        if self.publishing(handle):
            # The publish holds the main thread. Waiting for it here froze the hub, and on
            # Windows the hub is an owned window of the DCC's: the DCC then hung too, until
            # the hub was killed. The hub gets the last state; the publish's end wakes it.
            out = dict(self._states.get(key) or _EMPTY_STATE)
            out["publishing"] = True
        else:
            out = self._call_in_main(read)
            self._states[key] = dict(out)
            out["publishing"] = False
        out.update({"dcc": self.info(), "seq": self._seq})
        return out

    def publishing(self, handle: Optional[str] = None) -> bool:
        """A publish job is running (for ``handle``, or for any project)."""
        jobs = [self._jobs.get(handle)] if handle else list(self._jobs.values())
        return any(job and job.get("running") for job in jobs)

    # -- actions -------------------------------------------------------------------------

    def run(
        self, handle: str, action: Callable[[Session], ActionResult], notify: bool = True
    ) -> Dict[str, Any]:
        """Run one scene action on the main thread, then wake the hub (unless the action
        changes nothing the hub shows, like a check)."""
        session = self.session(handle)
        project = self.api.project(handle)
        with project.lock:
            result = self._call_in_main(lambda: action(session))
        self.presence.wake()  # it may have written the note
        if notify:
            self.notify()
        return result_dict(result)

    def preview_options(self, handle: str) -> Dict[str, Any]:
        """``Session.preview_options`` on the main thread, under the project lock."""
        session = self.session(handle)
        with self.api.project(handle).lock:
            return self._call_in_main(session.preview_options)

    def check(self, handle: str, action: str, record_id: Optional[str]) -> Dict[str, Any]:
        """``Session.check`` on the main thread, under the project lock (TM5-153)."""
        session = self.session(handle)
        with self.api.project(handle).lock:
            found = self._call_in_main(lambda: session.check(action, record_id))
        return {"findings": list(found)}

    def plan(self, handle: str) -> Dict[str, Any]:
        """``Session.publish_plan`` on the main thread, under the project lock."""
        session = self.session(handle)
        with self.api.project(handle).lock:
            return self._call_in_main(session.publish_plan)

    def start_publish(
        self, handle: str, action: Callable[[Session], ActionResult]
    ) -> Dict[str, Any]:
        """Run a publish on its own thread (which waits for the main thread), so the hub's
        request answers at once. One publish at a time per project."""
        session = self.session(handle)
        job = self._jobs.get(handle)
        if job is not None and job.get("running"):
            return {"started": False, "job": job["id"]}
        self._job_seq += 1
        job = {"id": self._job_seq, "running": True, "result": None}
        self._jobs[handle] = job
        session.progress = []

        def work():
            try:
                job["result"] = self.run(handle, action)
            except Exception as exc:  # the hub reads the failure from the job
                job["result"] = result_dict(ActionResult("publish", False, str(exc), error=exc))
            finally:
                job["running"] = False

        threading.Thread(target=work, name="tik-publish", daemon=True).start()
        return {"started": True, "job": job["id"]}

    def progress(self, handle: str, since: int = 0) -> Dict[str, Any]:
        """The publish's step events so far, and its result once done. Never waits for
        the main thread: the publish holds it."""
        events = list(self.session(handle).progress)
        job = self._jobs.get(handle) or {}
        return {
            "events": events[max(0, int(since)) :],
            "count": len(events),
            "running": bool(job.get("running")),
            "job": job.get("id"),
            "result": None if job.get("running") else job.get("result"),
        }

    def ingest(
        self,
        handle: str,
        path: Optional[str],
        mode: str,
        publish_version_id=None,
        element: Optional[str] = None,
        ingestor: Optional[str] = None,
        namespace: str = "",
        piece: Optional[str] = None,
        follow: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Import or reference a publish version's element through an ingestor plugin
        (``Session.ingest``), or, with no publish version, a plain file."""
        session = self.session(handle)

        def act() -> ActionResult:
            if publish_version_id:
                return session.ingest(
                    publish_version_id, mode, element, ingestor, namespace, piece, follow
                )
            return session.ingest_file(path or "", mode)

        with self.api.project(handle).lock:
            result = self._call_in_main(act)
        self.notify()
        return result_dict(result)

    def inventory(self, handle: str) -> Dict[str, Any]:
        """``Session.inventory`` on the main thread, with how many entries are out of date."""
        session = self.session(handle)
        with self.api.project(handle).lock:
            entries = self._call_in_main(session.inventory)
        updates = _updates(entries)
        return {"inputs": entries, "updates": updates}

    def extensions(self, handle: str, refresh: bool = False) -> Dict[str, Any]:
        """The Tools menu for this DCC and project (``tik_bridge.extensions``, TM5-154)."""
        from tik_bridge import extensions

        session = self.session(handle)
        with self.api.project(handle).lock:
            return self._call_in_main(lambda: extensions.list_extensions(session, refresh))

    def ingestors(self, handle: str) -> Dict[str, Any]:
        """The ingestors loaded for this DCC in the project, for the hub's "Ingest with"."""
        session = self.session(handle)
        with self.api.project(handle).lock:
            return {"ingestors": self._call_in_main(session.ingestors)}

    # -- the methods -----------------------------------------------------------------------

    def registry(self) -> Dict[str, Any]:
        """The sidecar's methods with ``engine.hello`` saying which DCC this is, plus ``dcc.*``."""
        from tik_manager5.sidecar import api as sidecar

        Param, Method = sidecar.Param, sidecar.Method
        handle = sidecar.HANDLE
        optional_handle = Param("handle", "string", required=False, nullable=True)
        notes = Param("notes", "string", required=False, default="")
        file_format = Param("file_format", "string", required=False, nullable=True)
        registry = dict(sidecar.REGISTRY)
        host = self

        def hello(api, p):
            out = sidecar.REGISTRY["engine.hello"].func(api, p)
            out["dcc"] = host.info()
            out["capabilities"]["methods"] = sorted(registry)
            return out

        def add(name: str, summary: str, func, params=(), result="DccResult"):
            registry[name] = Method(name, func, tuple(params), result, summary)

        poll = registry["events.poll"]

        def held_poll(api, p):
            # the hub's live updates: held like dcc.wait, so not work (busy)
            with host._changed:
                host._polling += 1
            try:
                return poll.func(api, p)
            finally:
                with host._changed:
                    host._polling -= 1

        registry["events.poll"] = Method(
            poll.name, held_poll, poll.params, poll.result, poll.summary
        )

        add("engine.hello", sidecar.REGISTRY["engine.hello"].summary, hello, result="Hello & {dcc}")
        add(
            "dcc.state",
            "The DCC, its open scene and where that scene sits in the project (null outside it).",
            lambda api, p: host.state(p["handle"]),
            (optional_handle,),
            "DccState",
        )
        add(
            "dcc.wait",
            "Long poll: returns when the scene changed after seq `since`, or the DCC asked the "
            "hub to come to the front (raise), or after timeout_ms.",
            lambda api, p: host.wait(p["since"], p["timeout_ms"]),
            (
                Param("since", "integer", required=False, default=0),
                Param("timeout_ms", "integer", required=False, default=25000),
            ),
            "{seq, raise}",
        )
        add(
            "dcc.hub_closed",
            "The hub following this DCC is closing: it stops counting as attached at once, so "
            "the next Tik Manager click starts a hub without first asking the closed one to "
            "come to the front.",
            lambda api, p: host.hub_closed() or {"ok": True},
            (),
            "{ok}",
        )
        add(
            "dcc.raise_hub",
            "Bring the hub already attached to this DCC to the front: a second hub started "
            "for this DCC asks this, then closes (one hub per DCC, TM5-155).",
            lambda api, p: host.request_raise() and {"ok": True},
            (),
            "{ok}",
        )
        add(
            "dcc.save_new_work",
            "TM4's Save New Work: save the open scene as v001 of a new work in a category.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.new_work(
                    p["category_id"], p["name"], p["notes"], file_format=p["file_format"]
                ),
            ),
            (handle, Param("category_id", "id"), Param("name", "string"), notes, file_format),
        )
        add(
            "dcc.save_selection_as_work",
            "TM4's Export Selection as Work: save what is selected as the next version of "
            "work `name` in a category; the open scene stays as it was.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.save_selection_as_work(
                    p["category_id"], p["name"], p["notes"], file_format=p["file_format"]
                ),
            ),
            (handle, Param("category_id", "id"), Param("name", "string"), notes, file_format),
        )
        add(
            "dcc.capture_thumbnail",
            "TM4's Replace Thumbnail from the viewport: the DCC's current view becomes the "
            "thumbnail of a work or publish version (the old one is kept).",
            lambda api, p: host.run(p["handle"], lambda s: s.capture_thumbnail(p["record_id"])),
            (handle, Param("record_id", "id")),
        )
        add(
            "dcc.preview_options",
            "What Create Preview offers for the open scene: its cameras, frame range, "
            "resolution and label; ok false with a message when no preview can be made.",
            lambda api, p: host.preview_options(p["handle"]),
            (handle,),
            "{ok, message, cameras, selected, start_frame, end_frame, resolution, label}",
        )
        add(
            "dcc.create_preview",
            "TM4's Create Preview: run the DCC's preview extractor on the open scene into a "
            "new folder of its work version and record it there (every run is kept). "
            "`version_id` is that work version, `preview_id` the preview's annotation; "
            "neither is there when no preview was made.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.create_preview(
                    cameras=p["cameras"],
                    start_frame=p["start_frame"],
                    end_frame=p["end_frame"],
                    resolution=p["resolution"],
                    label=p["label"],
                ),
            ),
            (
                handle,
                Param("cameras", "array", required=False, nullable=True),
                Param("start_frame", "number", required=False, nullable=True),
                Param("end_frame", "number", required=False, nullable=True),
                Param("resolution", "array", required=False, nullable=True),
                Param("label", "string", required=False, default=""),
            ),
            "DccResult & {version_id?, preview_id?}",
        )
        add(
            "dcc.check",
            "The pre-flight before `action` (save, increment, ingest, new_work, open, "
            "publish): what in the open scene differs from the project (fps, frame range, "
            "DCC version), each finding fixable or blocking per the project's checks.",
            lambda api, p: host.check(p["handle"], p["action"], p["record_id"]),
            (
                handle,
                Param(
                    "action",
                    "string",
                    required=False,
                    default="save",
                    enum=("save", "increment", "ingest", "new_work", "open", "publish"),
                ),
                Param("record_id", "id", required=False, nullable=True),
            ),
            "{findings: [{key, message, scene, expected, fixable, blocking}]}",
        )
        add(
            "dcc.apply_project_settings",
            "Set the open scene's fps, frame range and resolution (or only `keys`) from the "
            "project's metadata for `record_id` (the open work by default).",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.apply_project_settings(p["record_id"], p["keys"]),
            ),
            (
                handle,
                Param("record_id", "id", required=False, nullable=True),
                Param("keys", "array", required=False, nullable=True),
            ),
        )
        add(
            "dcc.increment_version",
            "TM4's Increment Version: save the open work's scene as its next work version.",
            lambda api, p: host.run(
                p["handle"], lambda s: s.increment_version(p["notes"], file_format=p["file_format"])
            ),
            (handle, notes, file_format),
        )
        add(
            "dcc.ingest_version",
            "TM4's Ingest Version: save the open scene as the next work version of another work.",
            lambda api, p: host.run(
                p["handle"], lambda s: s.ingest_version(p["work_id"], p["notes"], p["file_format"])
            ),
            (handle, Param("work_id", "id"), notes, file_format),
        )
        add(
            "dcc.publish",
            "TM4's Publish Scene: validate, extract and publish the open work version. "
            "`ignore` is {validator: reason} for failed checks the artist chose to ignore; "
            "every check's result is recorded on the publish version.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.publish(
                    p["notes"],
                    ignore=p["ignore"] or {},
                    skip=p["skip"] or (),
                    settings=p["settings"] or {},
                    tracker=p["tracker"] or None,
                ),
            ),
            (
                handle,
                notes,
                Param("ignore", "object", required=False, nullable=True),
                Param("skip", "array", required=False, nullable=True),
                Param("settings", "object", required=False, nullable=True),
                Param("tracker", "object", required=False, nullable=True),
            ),
        )
        add(
            "dcc.publish_start",
            "dcc.publish without holding the request: starts the publish on the DCC's main "
            "thread and answers at once; dcc.publish_progress reports its steps and, when "
            "done, its DccResult. A publish may run for minutes (caches, playblasts).",
            lambda api, p: host.start_publish(
                p["handle"],
                lambda s: s.publish(
                    p["notes"],
                    ignore=p["ignore"] or {},
                    skip=p["skip"] or (),
                    settings=p["settings"] or {},
                    tracker=p["tracker"] or None,
                ),
            ),
            (
                handle,
                notes,
                Param("ignore", "object", required=False, nullable=True),
                Param("skip", "array", required=False, nullable=True),
                Param("settings", "object", required=False, nullable=True),
                Param("tracker", "object", required=False, nullable=True),
            ),
            "{started, job}",
        )
        add(
            "dcc.publish_plan",
            "What a publish of the open work version will do: the work, about which publish "
            "version it becomes, its checks and its extracts with their settings and files.",
            lambda api, p: host.plan(p["handle"]),
            (handle,),
            "PublishPlan",
        )
        add(
            "dcc.publish_progress",
            "The running (or last) publish's step events, from `since` on, and its DccResult "
            "once done: answered while the publish runs on the DCC's main thread.",
            lambda api, p: host.progress(p["handle"], p["since"]),
            (handle, Param("since", "integer", required=False, default=0)),
            "{events, count, running, result}",
        )
        plugin = Param("plugin", "string")
        add(
            "dcc.validate",
            "Run the open work version's scene validators (or just `plugin`) without "
            "publishing; each result is in `checks`.",
            lambda api, p: host.run(p["handle"], lambda s: s.validate(p["plugin"]), False),
            (handle, Param("plugin", "string", required=False, nullable=True)),
        )
        add(
            "dcc.fix",
            "Run a validator's Fix on what it last found; `checks` holds its new result.",
            lambda api, p: host.run(p["handle"], lambda s: s.fix(p["plugin"])),
            (handle, plugin),
        )
        add(
            "dcc.select",
            "Select in the scene what a validator last found.",
            lambda api, p: host.run(p["handle"], lambda s: s.select(p["plugin"]), False),
            (handle, plugin),
        )
        add(
            "dcc.load",
            "TM4's Load: open a work version's scene in this DCC (force: drop unsaved changes).",
            lambda api, p: host.run(
                p["handle"], lambda s: s.open_work_version(p["work_version_id"], force=p["force"])
            ),
            (
                handle,
                Param("work_version_id", "id"),
                Param("force", "boolean", required=False, default=False),
            ),
        )
        add(
            "dcc.work_from_publish",
            "TM4's Load on a publish: open a publish version's source scene and save it at "
            "once as a new work version (of work_id, else work `name` in category_id, else "
            "the publishing work), so nobody edits a published file.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.work_from_publish(
                    p["publish_version_id"],
                    work_id=p["work_id"],
                    category_id=p["category_id"],
                    name=p["name"],
                    notes=p["notes"],
                    force=p["force"],
                ),
            ),
            (
                handle,
                Param("publish_version_id", "id"),
                Param("work_id", "id", required=False, nullable=True),
                Param("category_id", "id", required=False, nullable=True),
                Param("name", "string", required=False, nullable=True),
                Param("notes", "string", required=False, default=""),
                Param("force", "boolean", required=False, default=False),
            ),
        )
        add(
            "dcc.ingest_work_version",
            "TM4's Import and Reference of a work version: unprotected, so only with "
            "accept_unsafe (the artist was warned), and never when the project's "
            "publish.work_version_ingest is forbid. Stamped and tracked like a publish.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.ingest_work_version(
                    p["work_version_id"],
                    p["mode"],
                    namespace=p["namespace"],
                    ingestor=p["ingestor"],
                    accept_unsafe=p["accept_unsafe"],
                ),
            ),
            (
                handle,
                Param("work_version_id", "id"),
                Param(
                    "mode",
                    "string",
                    required=False,
                    default="reference",
                    enum=("import", "reference"),
                ),
                Param("namespace", "string", required=False, default=""),
                Param("ingestor", "string", required=False, nullable=True),
                Param("accept_unsafe", "boolean", required=False, default=False),
            ),
        )
        add(
            "dcc.open_read_only",
            "TM4's Load on a non-source element: open a publish element read-only (a "
            "read-only temporary copy), with no work version. Save and New Version "
            "are refused while it is open.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: s.open_read_only(
                    p["publish_version_id"], element=p["element"], force=p["force"]
                ),
            ),
            (
                handle,
                Param("publish_version_id", "id"),
                Param("element", "string", required=False, nullable=True),
                Param("force", "boolean", required=False, default=False),
            ),
        )
        for mode in ("import", "reference"):
            add(
                "dcc." + mode,
                "TM4's %s: bring a file (a publish version's element) into the open scene."
                % mode.title(),
                lambda api, p, mode=mode: host.ingest(
                    p["handle"],
                    p["path"],
                    mode,
                    p["publish_version_id"],
                    p["element"],
                    p["ingestor"],
                    p["namespace"],
                    p["piece"],
                    p["follow"],
                ),
                (
                    handle,
                    Param("path", "string", required=False, nullable=True),
                    Param("publish_version_id", "id", required=False, nullable=True),
                    Param(
                        "element",
                        "string",
                        required=False,
                        nullable=True,
                        description="The element's role or project-relative path "
                        "(default: the entry element).",
                    ),
                    Param(
                        "ingestor",
                        "string",
                        required=False,
                        nullable=True,
                        description="The ingestor plugin (default: the best match by role, "
                        "then extension).",
                    ),
                    Param("namespace", "string", required=False, default=""),
                    Param(
                        "piece",
                        "string",
                        required=False,
                        nullable=True,
                        description="One piece of a bundle element (default: all of it).",
                    ),
                    Param(
                        "follow",
                        "string",
                        required=False,
                        nullable=True,
                        description="live or promoted: bring it in from the publish's LIVE "
                        "or PROMOTED folder so it follows that branch (default: pinned to "
                        "the version).",
                    ),
                ),
            )
        pv = Param("publish_version_id", "id")
        add(
            "dcc.inventory",
            "What the open scene uses: one entry per stamped publish version, how it came "
            "in, and whether it is out of date.",
            lambda api, p: host.inventory(p["handle"]),
            (handle,),
        )
        add(
            "dcc.update_input",
            "Move what a publish version brought in to another one (default: its live one).",
            lambda api, p: host.run(
                p["handle"], lambda s: s.update_input(p["publish_version_id"], p["to"])
            ),
            (handle, pv, Param("to", "id", required=False, nullable=True)),
        )
        add(
            "dcc.select_input",
            "Select in the scene what a publish version brought in.",
            lambda api, p: host.run(
                p["handle"], lambda s: s.select_input(p["publish_version_id"]), False
            ),
            (handle, pv),
        )
        add(
            "dcc.remove_input",
            "Take what a publish version brought in out of the scene.",
            lambda api, p: host.run(p["handle"], lambda s: s.remove_input(p["publish_version_id"])),
            (handle, pv),
        )
        add(
            "dcc.reload_input",
            "Read what a publish version brought in again from disk (a reference reloads, a "
            "cache refreshes): the inventory's Reload, where the DCC can reload.",
            lambda api, p: host.run(
                p["handle"],
                lambda s: _extensions().reload_input(s, p["publish_version_id"]),
            ),
            (handle, pv),
        )
        add(
            "dcc.extensions",
            "The hub's Tools menu for this DCC: Tik Manager's tools, then the studio's, the "
            "project's and the person's extension plugins, each enabled or with why not.",
            lambda api, p: host.extensions(p["handle"], p["refresh"]),
            (handle, Param("refresh", "boolean", required=False, default=False)),
            "{extensions: Extension[], skipped: [{source, message}], errors: [...]}",
        )
        add(
            "dcc.run_extension",
            "Run one Tools menu entry in the DCC; dry_run only says what it would change "
            "(its preview, in details).",
            lambda api, p: host.run(
                p["handle"],
                lambda s: _extensions().run_extension(s, p["name"], p["dry_run"]),
                not p["dry_run"],
            ),
            (
                handle,
                Param("name", "string"),
                Param("dry_run", "boolean", required=False, default=False),
            ),
        )
        add(
            "dcc.ingestors",
            "The ingestor plugins loaded for this DCC: name, label, roles, extensions, modes.",
            lambda api, p: host.ingestors(p["handle"]),
            (handle,),
        )
        return registry
