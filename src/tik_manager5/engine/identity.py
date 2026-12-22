"""Who is acting: the one identity resolver for the hub, DCCs, the CLI and the farm.

Decision 0013. Before it, the sidecar lower-cased ``getpass``, the CLI took ``TIK_USER``
and the DCC bridge took the login as it was, so one person wrote under three ids.

The OS login comes from the process token (``pwd`` on POSIX, ``GetUserNameExW`` on
Windows), never from ``USERNAME``, ``LOGNAME`` or ``USER``, which any process can set.
:func:`resolve` maps it to the studio's person:

1. a login bound to a person acts as that person (``source: "person"``);
2. a login the studio does not know is a newcomer, ``login:<login>``, with the studio's
   ``access.newcomer_role`` (``"newcomer"``);
3. without a studio (a personal project) the casefolded login is the id, as before
   (``"login"``).

A requested identity (``TIK_USER``, ``--user``, the sidecar's ``principal``) is honoured
only in open mode, or for a service principal (the farm) acting for someone; then the
service is recorded too. The studio's own records (people, roles, its name, approved
plugins) are always written as the login: no command that writes them takes a requested
identity. Anywhere else it is refused with a sentence. This stops casual
spoofing on a share; it does not stop a script that builds its own ``Engine``: guardrails
prevent mistakes, not malice.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.machine import host_name
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import Principal

if TYPE_CHECKING:
    from tik_manager5.engine import Engine
    from tik_manager5.engine.settings import Studio

__all__ = [
    "Identity",
    "IdentityRefused",
    "SERVICE_ENV",
    "USER_ENV",
    "os_login",
    "host_name",
    "resolve",
    "adopt",
    "StampedStore",
    "login_principal",
]

#: ``TIK_SERVICE=1``: this process is a service (the farm), which may act for people when
#: its login is bound to a ``service`` person.
SERVICE_ENV = "TIK_SERVICE"
#: The person a launcher asks to act as (honoured only where :func:`resolve` allows it).
USER_ENV = "TIK_USER"


class IdentityRefused(PermissionDenied):
    """A requested identity (``TIK_USER``, ``--user``, an RPC ``principal``) is not
    honoured here."""


def os_login() -> str:
    """This process's login, from its token: casefolded, a Windows domain kept as
    ``domain\\user``. Environment variables are never read."""
    if sys.platform == "win32":  # pragma: no cover - Windows only
        return _windows_login()
    import pwd

    try:
        return pwd.getpwuid(os.geteuid()).pw_name.casefold()
    except KeyError:  # a uid with no passwd entry (some containers)
        return f"uid{os.geteuid()}"


def _windows_login() -> str:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    size = wintypes.ULONG(0)
    secur32 = ctypes.WinDLL("secur32")
    name_sam_compatible = 2
    secur32.GetUserNameExW(name_sam_compatible, None, ctypes.byref(size))
    if size.value:
        buffer = ctypes.create_unicode_buffer(size.value)
        if secur32.GetUserNameExW(name_sam_compatible, buffer, ctypes.byref(size)):
            return buffer.value.casefold()
    advapi32 = ctypes.WinDLL("advapi32")
    length = wintypes.DWORD(257)
    buffer = ctypes.create_unicode_buffer(257)
    if advapi32.GetUserNameW(buffer, ctypes.byref(length)):
        return buffer.value.casefold()
    return "unknown"


@dataclass(frozen=True)
class Identity:
    """Who acts. ``source``: ``person``, ``newcomer``, ``login`` (no studio), ``requested``
    (an honoured override) or ``explicit`` (given by the caller: tests, services).
    ``assured`` is False whenever the login itself is not the evidence (an honoured
    override). ``acting_for``: the service that acts for ``principal`` (the farm)."""

    principal: Principal
    login: str
    host: str
    source: str
    assured: bool = True
    acting_for: str = ""
    studio_uid: str = ""

    def meta(self) -> dict[str, Any]:
        """``meta.identity`` for records written through a service: who asked, who wrote."""
        return {"login": self.login, "host": self.host, "source": self.source}

    def to_dict(self) -> dict[str, Any]:
        return {
            "principal": {
                "id": self.principal.id,
                "name": self.principal.name,
                "type": self.principal.type,
            },
            "login": self.login,
            "host": self.host,
            "source": self.source,
            "assured": self.assured,
            "acting_for": self.acting_for,
            "studio_uid": self.studio_uid,
        }


def login_principal(login: str | None = None) -> Principal:
    """The principal of a personal project: the casefolded login (today's ids)."""
    login = login or os_login()
    return Principal(login, login, "user")


def resolve(
    studio: Studio | None,
    *,
    requested: str | None = None,
    service: bool | None = None,
    mode: str = "open",
    login: str | None = None,
    host: str | None = None,
) -> Identity:
    """Who acts, for a project of ``studio`` (None: a personal project) in access ``mode``.

    ``requested`` is an identity someone asked for (``TIK_USER``, ``--user``, RPC); see the
    module docstring for when it is honoured. ``service`` defaults to ``TIK_SERVICE``.
    """
    from tik_manager5.engine.people import People, login_key, newcomer_id

    login = (login or os_login()).casefold()
    host = host or host_name()
    if service is None:
        service = os.environ.get(SERVICE_ENV, "") not in ("", "0")
    requested = (requested or "").strip() or None
    people = People(studio) if studio is not None and studio.record() is not None else None
    uid = (studio.uid or "") if people is not None else ""
    if people is None:
        if requested and requested.casefold() != login:
            if mode != "open":
                raise IdentityRefused(
                    f"{requested!r} was asked for, but this project's access mode is {mode}: "
                    f"you act as your login ({login})."
                )
            return Identity(
                Principal(requested, requested, "user"), login, host, "requested", False
            )
        return Identity(login_principal(login), login, host, "login")
    me = people.by_login(login)
    wanted = people.lookup(requested) if requested else None
    if me is None and wanted is None and requested:
        # A newcomer asking for their own login asks for nobody else: they act as it.
        if login_key(requested) in (login, newcomer_id(login)):
            requested = None
    if requested:
        if me is not None and wanted is not None and wanted.id == me.id:
            return Identity(me.principal(), login, host, "person", studio_uid=uid)
        acts_for = me is not None and me.type == "service" and service
        if mode == "open" or acts_for:
            if wanted is not None:
                principal = wanted.principal()
            else:
                principal = Principal(requested, requested, "user")
            return Identity(
                principal,
                login,
                host,
                "requested",
                False,
                acting_for=me.id if acts_for and me is not None else "",
                studio_uid=uid,
            )
        raise IdentityRefused(
            f"{requested!r} was asked for (TIK_USER, --user or the sidecar's principal), "
            f"but {studio.name} is in {mode} mode: only a service person may act for "
            f"someone. You act as your login ({login})."
        )
    if me is not None:
        return Identity(me.principal(), login, host, "person", studio_uid=uid)
    principal = Principal(newcomer_id(login), login, "user", (login,))
    return Identity(principal, login, host, "newcomer", studio_uid=uid)


class StampedStore:
    """A store that adds ``meta.identity`` (who asked, from which login and host) to every
    record it writes: used when the login is not the evidence for who acts (an honoured
    ``TIK_USER``, or a service acting for someone), so history says who really wrote it."""

    def __init__(self, store: Any, identity: dict[str, Any]):
        self._store = store
        self._identity = dict(identity)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)

    @property
    def actor(self) -> str:
        return self._store.actor

    def put_record(self, record: Record) -> Any:
        if "identity" not in record.meta:
            record = replace(record, meta={**record.meta, "identity": dict(self._identity)})
        return self._store.put_record(record)

    def with_actor(self, actor: str) -> StampedStore:
        return StampedStore(self._store.with_actor(actor), self._identity)


def adopt(engine: Engine, identity: Identity) -> Engine:
    """Make ``engine`` act as ``identity``: its principal, and its store's actor
    (``<person id>@<host>``), so every record and event names the person. When the login
    is not the evidence (``assured`` False, or acting for someone), records also carry
    ``meta.identity``."""
    engine.adopt(identity.principal)
    engine.identity = identity
    if (not identity.assured or identity.acting_for) and not isinstance(
        engine.ctx.store, StampedStore
    ):
        meta = identity.meta()
        if identity.acting_for:
            meta["acting_for"] = identity.acting_for
        store = StampedStore(engine.ctx.store, meta)
        engine.ctx.store = store
        if getattr(engine.ctx.index, "store", None) is not None:
            try:
                engine.ctx.index.store = store
            except AttributeError:
                pass
    return engine


def apply(
    engine: Engine,
    *,
    requested: str | None = None,
    service: bool | None = None,
) -> Identity:
    """Resolve who acts in ``engine``'s project (its own studio and access mode) and make
    the engine act as them. The one call the sidecar, CLI and DCC bridge make."""
    from tik_manager5.engine.access import mode_for

    studio = engine.studio()
    if studio is not None:
        studio.expire()  # who acts is decided on the studio as it is now, not 5 s ago
    identity = resolve(
        studio,
        requested=requested,
        service=service,
        mode=mode_for(engine),
        host=engine.ctx.host,
    )
    adopt(engine, identity)
    return identity
