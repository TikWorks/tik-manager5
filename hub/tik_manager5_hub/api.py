"""How the hub talks to the engine: the sidecar's methods, in this process or in a DCC.

The hub opened on its own runs the sidecar's ``Dispatcher`` in this process, so every call
is a plain function call into the engine. The hub opened from a DCC's shelf talks to the
sidecar that DCC runs (``tik_bridge.dcc_host``) over localhost HTTP, because scene work
(save, publish, load) must run inside the DCC. Both answer the same methods with the same
JSON, so the rest of the hub never knows which one it has.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["HubApi", "HubError", "connect_dcc", "local_api"]


class HubError(Exception):
    """A call failed. ``type`` is the engine's error type name (``NameCollision``...)."""

    def __init__(self, message: str, type_name: str = "", data: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.type = type_name
        self.data = dict(data or {})


Transport = Callable[[str, dict[str, Any]], Any]


class HubApi:
    """The sidecar's methods plus the handle of the open project.

    ``call("work_versions.details", work_id=...)`` adds the open project's ``handle``
    when the method takes one and it was not given.
    """

    def __init__(self, transport: Transport, *, remote: bool = False):
        self._transport = transport
        self.remote = remote
        self.handle: str | None = None
        self.project: dict[str, Any] | None = None
        self.dcc: dict[str, Any] | None = None
        #: The process id of the DCC serving this API (0: not a DCC, or not known).
        self.dcc_pid = 0
        #: Each request wakes the DCC (ZBrush, which runs no Python while idle): the hub
        #: then skips its periodic background reads, each of which would stall the DCC.
        self.wakes_dcc = False
        self._own_engine: _OwnEngine | None = None
        self._lock = threading.Lock()

    # -- calls ---------------------------------------------------------------------------

    def raw(self, method: str, **params: Any) -> Any:
        """Call ``method`` with exactly ``params``."""
        return self._transport(method, params)

    def call(self, method: str, **params: Any) -> Any:
        """Call ``method`` on the open project."""
        if "handle" not in params:
            if self.handle is None:
                raise HubError("No project is open.", "NoProject")
            params["handle"] = self.handle
        return self._transport(method, params)

    @property
    def local(self) -> HubApi | _OwnEngine:
        """Where local work's files are moved (the transfer queue, sends, pulls, hashing):
        this API, or for a DCC that must be woken the same project in the hub's own
        process (TM5-182). There a copy would stall while the DCC is idle, and each look at
        its progress would stall the DCC. Cheap: that project opens on its first call."""
        with self._lock:
            if not self.wakes_dcc or self.project is None:
                return self
            if self._own_engine is None:
                self._own_engine = _OwnEngine(self.project)
            return self._own_engine

    # -- project -------------------------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self.handle is not None

    @property
    def project_root(self) -> str:
        return str((self.project or {}).get("project_root", ""))

    def open_project(self, root: str) -> dict[str, Any]:
        """Open ``root`` (closing the project open before) and return ``project.open``."""
        return self.adopt(self.raw("project.open", project_root=str(Path(root))))

    def adopt(self, opened: dict[str, Any]) -> dict[str, Any]:
        """Make ``opened`` (a ``project.open`` answer) the open project, closing the one
        open before."""
        self.close_project()
        with self._lock:
            self.handle = opened["handle"]
            self.project = opened
        return opened

    def close_project(self) -> None:
        with self._lock:
            handle, self.handle, self.project = self.handle, None, None
            own, self._own_engine = self._own_engine, None
        if own is not None:
            own.close()
        if handle is not None:
            try:
                self.raw("project.close", handle=handle)
            except HubError:
                pass

    def hello(self) -> dict[str, Any]:
        hello = self.raw("engine.hello")
        self.dcc = hello.get("dcc") if isinstance(hello, dict) else None
        return hello


class _OwnEngine:
    """The project a DCC has open, open in the hub's process too (see ``HubApi.local``).

    It opens on the first ``call``, so call it off the UI thread; one that could not open is
    tried again on the next call. Two processes on one project are the everyday hub beside
    a DCC: the caches, the event log and the transfer queue are made for it.
    """

    def __init__(self, attached: dict[str, Any]):
        self._root = str(attached.get("project_root", ""))
        self._actor = attached.get("actor")
        self._api: HubApi | None = None
        self._closed = False
        self._lock = threading.Lock()  # held while the project opens

    def call(self, method: str, **params: Any) -> Any:
        with self._lock:
            if self._api is None and not self._closed:
                self._api = self._open()
            api = self._api
        if self._closed or api is None:
            self.close()  # close() may have come while the project was opening
            raise HubError("The project was closed.", "NoProject")
        return api.call(method, **params)

    def _open(self) -> HubApi:
        api = local_api()
        actor = api.open_project(self._root).get("actor")
        if self._actor and actor != self._actor:
            # Never send in someone else's name (a DCC started with another TIK_USER).
            api.close_project()
            raise HubError(f"The hub works as {actor}, the DCC as {self._actor}.", "WrongPerson")
        return api

    def close(self) -> None:
        """Close the project, without waiting: a ``call`` still opening it closes it."""
        self._closed = True
        if not self._lock.acquire(blocking=False):
            return
        try:
            api, self._api = self._api, None
        finally:
            self._lock.release()
        if api is not None:
            api.close_project()


def local_api(principal=None, cache_dir=None, read_max_age=None) -> HubApi:
    """The engine in this process, indexing each project in a local cache (``cache_dir``,
    default the machine's cache folder) so opening a project on a share stays fast.
    ``read_max_age``: see ``Engine.read_max_age`` (default ``READ_MAX_AGE``)."""
    from tik_manager5.cache.location import default_cache_dir
    from tik_manager5.sidecar.api import READ_MAX_AGE, Dispatcher, SidecarApi
    from tik_manager5.sidecar.errors import error_for

    dispatcher = Dispatcher(
        SidecarApi(
            principal,
            cache_dir=cache_dir or default_cache_dir(),
            read_max_age=READ_MAX_AGE if read_max_age is None else read_max_age,
        )
    )

    def transport(method: str, params: dict[str, Any]) -> Any:
        try:
            return dispatcher.call(method, params)
        except Exception as exc:
            mapped = error_for(exc)
            if mapped is None:
                raise
            data = mapped.get("data") or {}
            raise HubError(
                str(mapped.get("message", exc)), str(data.get("type", "")), data
            ) from exc

    return HubApi(transport)


#: Long polls a DCC that must be woken answers when it is next awake (ZBrush).
_HELD_POLLS = frozenset({"dcc.wait", "events.poll"})


def _waker(pid: int, hotkey: Any):
    """The :class:`~tik_manager5.sidecar.wake.Waker` for a DCC that names a wake hotkey."""
    if not pid or not hotkey:
        return None
    from tik_manager5.sidecar.wake import Waker, parse_hotkey, post_hotkey

    try:
        parse_hotkey(str(hotkey))
    except ValueError:
        return None
    return Waker(lambda: post_hotkey(pid, str(hotkey)))


def connect_dcc(runtime_dir: str, *, timeout: float = 120.0) -> HubApi:
    """The sidecar a DCC serves, found through the discovery file in ``runtime_dir``."""
    from tik_manager5.sidecar.client import (
        SidecarClient,
        SidecarError,
        SidecarRpcError,
        SidecarTransportError,
    )
    from tik_manager5.sidecar.discovery import read_discovery

    client = SidecarClient.from_discovery(runtime_dir, timeout=timeout)
    try:
        info = read_discovery(runtime_dir)
        pid = int(info.get("pid") or 0)
    except (OSError, ValueError, TypeError):
        info, pid = {}, 0
    waker = _waker(pid, info.get("wake_hotkey"))

    def send(method: str, params: dict[str, Any]) -> Any:
        # ZBrush runs Python only while a button does: wake it for every request but the
        # held long polls, which it answers whenever it is next awake. Waking it for
        # those would keep it busy for as long as the hub is open.
        if waker is None or method in _HELD_POLLS:
            return client.call(method, params)
        return waker.call(lambda: client.call(method, params))

    def transport(method: str, params: dict[str, Any]) -> Any:
        try:
            return send(method, params)
        except SidecarRpcError as exc:
            raise HubError(exc.message, exc.type, exc.data) from exc
        except SidecarTransportError as exc:
            raise HubError(f"The DCC stopped answering ({exc.message}).", "DccUnreachable") from exc
        except SidecarError as exc:
            raise HubError(f"The DCC stopped answering ({exc}).", "DccUnreachable") from exc

    api = HubApi(transport, remote=True)
    api.dcc_pid = pid  # to tell a DCC that is gone from one that is busy (TM5-44)
    api.wakes_dcc = waker is not None
    api.hello()
    return api
