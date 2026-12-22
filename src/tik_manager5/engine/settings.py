"""Settings at their three scopes, resolved nearest first (decision 0011).

``tik_manager5.core.settings`` declares the sections and checks values. This module reads
and writes them:

- **user**: :class:`UserSettings`, one JSON file per person and machine
  (``%APPDATA%\\Tik\\settings.json`` on Windows, ``~/Library/Application Support/Tik/`` on
  macOS, ``$XDG_CONFIG_HOME/tik/`` elsewhere; ``TIK_USER_SETTINGS`` names another file).
  It is the person's own file, like the hub's ``hub.json``, so it is rewritten in place.
- **project**: ``setting.<section>.<key>`` annotations on the project record, written through
  ``Projects.annotate`` like every annotation (``configure`` capability, latest change wins).
- **studio**: the same annotations on the one ``studio`` record of the studio folder's own
  store, ``<studio folder>/.tik-studio`` (:class:`Studio`). The studio folder is the user's
  ``general.studio_folder``, else ``TIK_STUDIO``: TM4's commons folder.

:func:`resolve` puts them together: for a fixed key, the nearest scope that sets it gives
the value, else the built-in default; definitions (categories, metadata) merge key by key,
so a project adds to or overrides the studio's list. Roles are the exception: access
checks read one layer (a studio project the studio's, else the project's), so the other is
listed as ``ignored``. Every item says where its value comes from and what each scope holds,
so the hub can show it and offer a reset.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.core import forms
from tik_manager5.core import metadata as md
from tik_manager5.core import settings as st
from tik_manager5.core.errors import PermissionDenied, RecordExists, TikError
from tik_manager5.core.ids import derived_id, new_id
from tik_manager5.core.machine import host_name
from tik_manager5.core.paths import RootMap, split_aliases
from tik_manager5.core.records import Record
from tik_manager5.engine.errors import StudioNotFound
from tik_manager5.engine.index import find_known

if TYPE_CHECKING:
    from tik_manager5.engine import Engine
    from tik_manager5.engine.auth import Principal

__all__ = [
    "STUDIO_ENV",
    "STUDIO_METADATA_DIR",
    "STUDIO_IDENTITY_ID",
    "STUDIO_RECORD_ID",
    "StudioNotFound",
    "short_uid",
    "acceptance_id",
    "USER_FILE_ENV",
    "ResolvedSettings",
    "SettingItem",
    "Studio",
    "UserSettings",
    "metadata_definitions",
    "resolve",
    "studio_folder",
    "user_settings_path",
]

#: The studio folder when the user has not picked one (studio-wide deployments set it).
STUDIO_ENV = "TIK_STUDIO"
#: Another user settings file (tests, several setups on one machine).
USER_FILE_ENV = "TIK_USER_SETTINGS"
#: The studio's store, inside the studio folder. Not ``.tik``: a studio is not a project.
STUDIO_METADATA_DIR = ".tik-studio"
#: The one studio record. Every writer computes the same id, so two admins setting up a
#: studio folder at once write one record (the store's exclusive create lets one win).
STUDIO_RECORD_ID = "01900000-0000-7000-8000-000000000001"


def user_settings_path() -> Path:
    override = os.environ.get(USER_FILE_ENV)
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tik" / "settings.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Tik" / "settings.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base_path = Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".config"
    return base_path / "tik" / "settings.json"


# User --------------------------------------------------------------------------------------
@dataclass
class UserSettings:
    """``{section: {key: value}}`` for the sections set at user scope."""

    values: dict[str, dict[str, Any]] = field(default_factory=dict)
    path: Path | None = None
    #: The file as read. A section, key or value this build does not know (a newer
    #: build's, sharing the file) stays in it when another key is set or unset.
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> UserSettings:
        """The file at ``path``; a missing or unreadable file, or a value that no longer
        checks, gives the defaults for it."""
        target = Path(path) if path is not None else user_settings_path()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        values: dict[str, dict[str, Any]] = {}
        for name, keys in (data if isinstance(data, dict) else {}).items():
            sec = st.SECTIONS.get(name)
            if sec is None or "user" not in sec.scopes or not isinstance(keys, dict):
                continue
            for key, value in keys.items():
                try:
                    values.setdefault(name, {})[key] = st.check_value(name, key, value, "user")
                except (st.InvalidSetting, md.InvalidMetadata):
                    continue
        return cls(values, target, data if isinstance(data, dict) else {})

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.values.get(section, {}).get(key, default)

    def set(self, section: str, key: str, value: Any) -> Any:
        """Set and save; returns the checked value."""
        checked = st.check_value(section, key, value, "user")
        self.values.setdefault(section, {})[key] = checked
        if not isinstance(self.raw.get(section), dict):
            self.raw[section] = {}
        self.raw[section][key] = checked
        self.save()
        return checked

    def unset(self, section: str, key: str) -> None:
        """Drop this file's value (the default applies again) and save."""
        sec = st.section(section)
        if "user" not in sec.scopes:
            raise st.InvalidSetting(f"{sec.label} settings are not set for the user")
        keys = self.values.get(section, {})
        keys.pop(key, None)
        if not keys:
            self.values.pop(section, None)
        raw = self.raw.get(section)
        if isinstance(raw, dict):
            raw.pop(key, None)
            if not raw:
                self.raw.pop(section, None)
        self.save()

    def save(self) -> None:
        """Write the file (temp file, then rename): the checked values over what was read,
        so entries this build does not know are kept."""
        out = dict(self.raw)
        for section, keys in self.values.items():
            raw = out.get(section)
            out[section] = {**(raw if isinstance(raw, dict) else {}), **keys}
        target = self.path or user_settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(out, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, target)


def studio_folder(user: UserSettings | None = None) -> Path | None:
    """The user's studio folder, else ``TIK_STUDIO`` (a launcher's), else the one the
    installer was given (:func:`install_defaults`, TM5-172), else None."""
    user = user if user is not None else UserSettings.load()
    chosen = str(user.get("general", "studio_folder", "") or "").strip()
    chosen = chosen or os.environ.get(STUDIO_ENV, "").strip()
    chosen = chosen or str(install_defaults().get("studio_folder") or "").strip()
    return Path(chosen) if chosen else None


# Install defaults (TM5-172) ----------------------------------------------------------------
#: Names another install-defaults file (a deployment tool, tests).
INSTALL_DEFAULTS_ENV = "TIK_INSTALL_DEFAULTS"
INSTALL_DEFAULTS_FILE = "defaults.json"


def install_defaults_path() -> Path:
    """``defaults.json`` at the top of the installed folder (beside ``src/``, ``bridge/``
    and ``python/``), or ``TIK_INSTALL_DEFAULTS``. Every program of the install reads it:
    the hub, ``tik`` and the DCCs, which load the engine from ``src/``."""
    override = os.environ.get(INSTALL_DEFAULTS_ENV)
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / INSTALL_DEFAULTS_FILE


def install_defaults() -> dict[str, Any]:
    """What the installer was told for every person on this computer: ``studio_folder``,
    the studio a new workstation starts with (a person's own studio folder, then
    ``TIK_STUDIO``, come first). Missing or unreadable: nothing."""
    try:
        data = json.loads(install_defaults_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_install_defaults(*, studio_folder: str | None = None) -> Path:
    """Write the install defaults (the installer's ``/STUDIO=`` or ``--studio``); an empty
    ``studio_folder`` removes it. Returns the file."""
    target = install_defaults_path()
    data = install_defaults()
    if studio_folder is not None:
        if studio_folder.strip():
            data["studio_folder"] = studio_folder.strip()
        else:
            data.pop("studio_folder", None)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, target)
    return target


# Projects root and bookmarks (TM5-172) -----------------------------------------------------
_OS_KEYS = {"win32": "root_windows", "darwin": "root_darwin"}


def projects_root_key(system: str | None = None) -> str:
    """The ``projects`` key of this OS's projects root (``root_windows``...)."""
    return _OS_KEYS.get(system or sys.platform, "root_linux")


def bookmark_entries(value: Any) -> list[dict[str, str]]:
    """``projects.bookmarks`` as ``[{"path", "project_id"}]`` (project_id "" when the
    bookmark only names a folder); anything unreadable is left out."""
    try:
        checked = st.check_bookmarks(value if isinstance(value, list) else [])
    except st.InvalidSetting:
        return []
    return [{"path": e, "project_id": ""} if isinstance(e, str) else dict(e) for e in checked]


# Studio ------------------------------------------------------------------------------------
#: Gives a studio made before studios had a uid its uid, once (decision 0013): every machine
#: computes this id, so the store's exclusive create lets exactly one first writer win.
STUDIO_IDENTITY_ID = derived_id(STUDIO_RECORD_ID, "identity")


def acceptance_id(project_id: str) -> str:
    """The id of a studio's ``studio_project`` record for a project: every machine binding
    the project computes the same, so racing writers make one."""
    return derived_id(STUDIO_RECORD_ID, f"project:{project_id}")


def short_uid(uid: str | None) -> str:
    """The last six hex digits of a studio uid: what the hub shows. A UUIDv7 starts with its
    time, so studios made the same day would share their first digits."""
    return (uid or "").replace("-", "")[-6:]


def _capability_for_section(section: str) -> str:
    """Who may change a studio section: people and roles need ``manage_access``, which
    plugins may run ``manage_integrations``, everything else ``manage_settings``."""
    if section in ("access", "roles"):
        return "manage_access"
    if section == "plugin_approval":
        return "manage_integrations"
    return "manage_settings"


#: Writes made through any Studio in this process, per folder (see ``Studio._wrote``).
_WRITES: dict[str, int] = {}
_WRITES_LOCK = threading.Lock()


class Studio:
    """The studio folder's store: one ``studio`` record holding the studio's settings.

    A studio is created only on purpose (:meth:`create`, ``tik studio init``); opening one,
    reading it and resolving settings from it never write anything, so the folder can be
    read-only for everyone but its admins. Writing a setting to a folder with no studio
    raises ``StudioNotFound``.
    ``max_age`` is how long a read is reused before the store's new events are read again:
    a studio folder is often on the same slow share as the projects.
    """

    def __init__(
        self,
        folder: str | os.PathLike[str],
        principal: Principal,
        *,
        host: str | None = None,
        max_age: float = 5.0,
    ):
        self.folder = Path(folder)
        self.principal = principal
        self.host = host or host_name()
        self.max_age = max_age
        self._engine: Engine | None = None
        self._read_at = 0.0
        self._seen_writes = 0
        self._lock = threading.RLock()

    def _folder_key(self) -> str:
        return os.path.normcase(os.path.abspath(str(self.folder)))

    def _wrote(self, _record: Record) -> None:
        # Every Studio of this folder in this process reads again on its next read: a
        # grant written through one is not missed by the engine checking with another.
        with _WRITES_LOCK:
            key = self._folder_key()
            _WRITES[key] = _WRITES.get(key, 0) + 1

    @classmethod
    def init(
        cls,
        folder: str | os.PathLike[str],
        name: str,
        principal: Principal,
        *,
        host: str | None = None,
        mode: str = "guardrails",
        newcomer_role: str = "artist",
        owner_name: str | None = None,
        owner_login: str | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> Studio:
        """Make ``folder`` a studio named ``name`` (``tik studio init``), or give an existing
        studio from before uids its uid. Two machines doing this at once make one studio.

        A new studio gets its founder in the same operation (decision 0013): a person
        (``owner_name``, default the principal's name, bound to ``owner_login``, default
        this OS login) with the owner grant, the access ``mode`` (guardrails: prevents
        mistakes, not a lock) and the ``newcomer_role`` of logins it does not know yet
        (artist: everyone who can reach the folder works; observer: only people added)."""
        studio = cls(folder, principal, host=host, max_age=0)
        existed = studio.record() is not None
        studio.create(name, meta=meta)
        if not existed:
            studio._found(mode, newcomer_role, owner_name, owner_login)
        return studio

    def _found(
        self, mode: str, newcomer_role: str, owner_name: str | None, owner_login: str | None
    ) -> None:
        from tik_manager5.core.ids import is_id
        from tik_manager5.engine.grants import Grants, founder_ids
        from tik_manager5.engine.identity import os_login
        from tik_manager5.engine.people import NEWCOMER_PREFIX, People

        pid = self.principal.id
        bare = pid[len(NEWCOMER_PREFIX) :] if pid.startswith(NEWCOMER_PREFIX) else pid
        login = (owner_login or os_login()).casefold()
        if owner_login is None and bare.casefold() != login:
            login = ""  # a principal given by name (a service, a test): bind no login
        aliases = []
        if not is_id(pid):
            aliases = [a for a in dict.fromkeys([pid, bare]) if a.casefold() != login]
        people = People(self)
        person_id, grant_id = founder_ids()
        founder = people.find(person_id)
        if founder is None:
            name = owner_name or self.principal.display_name
            if name.startswith(NEWCOMER_PREFIX):
                name = name[len(NEWCOMER_PREFIX) :]
            taken = people.by_login(login) if login else None
            founder = people.add(
                name,
                logins=[login] if login and taken is None else [],
                aliases=aliases,
                id=person_id,
            )
        Grants(self).grant_owner(founder.id, id=grant_id)
        self.set("access", "newcomer_role", newcomer_role)
        self.set("access", "mode", mode)

    @property
    def metadata_root(self) -> Path:
        return self.folder / STUDIO_METADATA_DIR

    @property
    def exists(self) -> bool:
        """The folder has a studio store (it may still lack its record: see ``record``)."""
        try:
            return self.metadata_root.is_dir()
        except OSError:
            return False

    def engine(self) -> Engine:
        with self._lock:
            if self._engine is None:
                from tik_manager5.engine import Engine
                from tik_manager5.engine.auth import AllowAllPolicy

                self._engine = Engine.open(
                    self.folder,
                    self.principal,
                    AllowAllPolicy(),  # ``authorize`` checks each change, by the studio's grants
                    metadata_root=self.metadata_root,
                    host=self.host,
                    studio=None,
                    write_packs=False,  # reading a studio never writes (see the class doc)
                )
                self._engine.ctx.on_write = self._wrote
            return self._engine

    def _fresh(self, force: bool = False) -> Engine | None:
        """The engine with its index caught up (at most every ``max_age`` seconds), or None
        when the studio folder has no store yet. Whether the store exists follows the same
        ``max_age`` window as its data; a missing store is looked for again on every read."""
        with self._lock:
            now = time.monotonic()
            writes = _WRITES.get(self._folder_key(), 0)
            stale = force or writes != self._seen_writes or now - self._read_at > self.max_age
            found = self._read_at > 0 and self.max_age > 0  # at a refresh still fresh
            if (stale or not found) and not self.exists:
                return None
            engine = self.engine()
            if stale:
                engine.refresh()
                self._read_at = now
                self._seen_writes = writes
            return engine

    def expire(self) -> None:
        """Read the store's new events on the next read, however recent the last one."""
        self._read_at = 0.0

    def record(self) -> Record | None:
        engine = self._fresh()
        return None if engine is None else find_known(engine.index, STUDIO_RECORD_ID)

    @property
    def uid(self) -> str | None:
        """The studio's permanent identity: its record's ``uid``, or for a studio made
        before uids, its ``studio_identity`` record's. None: no studio, or no uid yet."""
        with self._lock:
            engine = self._fresh()
            if engine is None:
                return None
            record = find_known(engine.index, STUDIO_RECORD_ID)
            if record is None:
                return None
            uid = record.body.get("uid")
            if not uid:
                identity = find_known(engine.index, STUDIO_IDENTITY_ID)
                uid = identity.body.get("uid") if identity is not None else None
            return str(uid) if uid else None

    @property
    def name(self) -> str:
        """The studio's name (a rename is a ``label`` annotation), else the folder's."""
        with self._lock:
            engine = self._fresh()
            if engine is not None and find_known(engine.index, STUDIO_RECORD_ID) is not None:
                return engine.index.label(STUDIO_RECORD_ID) or self.folder.name
            return self.folder.name

    def status(self) -> dict[str, Any]:
        """What the hub's studio chip shows: ``{folder, uid, short_uid, name, exists,
        reachable, writable, damaged}``. ``exists``: a studio lives there; ``reachable``: the
        folder can be read now; ``writable``: this person can write its store (or, with no
        store, the folder). Reads only."""
        try:
            reachable = self.folder.is_dir()
        except OSError:
            reachable = False
        record = None
        if reachable:
            try:
                record = self.record()
            except (OSError, TikError):
                record = None
        exists = record is not None
        damaged = reachable and not exists and self._has_store()
        target = self.metadata_root if self.exists else self.folder
        writable = reachable and os.access(target, os.W_OK)
        uid = self.uid if exists else None
        return {
            "folder": str(self.folder),
            "uid": uid,
            "short_uid": short_uid(uid),
            "name": self.name if exists else "",
            "exists": exists,
            "reachable": reachable,
            "writable": bool(writable),
            "damaged": damaged,
        }

    def _has_store(self) -> bool:
        try:
            return (self.metadata_root / "events").is_dir() or (
                self.metadata_root / "records"
            ).is_dir()
        except OSError:
            return False

    def values(self, section: str) -> dict[str, Any]:
        """``{key: value}`` the studio sets in ``section`` (unset keys left out)."""
        with self._lock:
            engine = self._fresh()
            if engine is None or find_known(engine.index, STUDIO_RECORD_ID) is None:
                return {}
            return _annotated(engine, STUDIO_RECORD_ID, section)

    def conflicted(self, section: str, key: str) -> bool:
        with self._lock:
            engine = self._fresh()
            if engine is None:
                return False
            return bool(engine.index.conflicts(STUDIO_RECORD_ID, st.field_for(section, key)))

    def create(self, name: str, *, meta: Mapping[str, Any] | None = None) -> Record:
        """Write the studio record with a new random uid and ``name`` (on purpose only).
        On a studio that already exists nothing changes but a missing uid, which is minted
        once. A folder whose store has no studio record is refused as damaged."""
        name = str(name or "").strip()
        if not name:
            raise ValueError("give the studio a name")
        with self._lock:
            found = self._require(missing_ok=True)
            if found is not None:
                self._ensure_uid(found)
                return found
            if not self.folder.is_dir():
                raise StudioNotFound(
                    f"{self.folder} does not exist: make the folder first, so a mistyped "
                    "path never becomes a studio.",
                    str(self.folder),
                )
            if self._has_store():
                # Another machine may be creating it right now: give its record a moment.
                for _ in range(5):
                    time.sleep(0.1)
                    found = self._require(missing_ok=True)
                    if found is not None:
                        self._ensure_uid(found)
                        return found
                raise StudioNotFound(
                    f"{self.metadata_root} holds a studio store without its studio record: "
                    "it may still be syncing, or be damaged. Check it before making a "
                    "studio here.",
                    str(self.folder),
                    damaged=True,
                )
            engine = self.engine()
            record = Record.new(
                "studio",
                None,
                self.principal.id,
                {"name": name, "uid": new_id()},
                dict(meta or {}),
                id=STUDIO_RECORD_ID,
            )
            try:
                written = self._write(engine, record)
            except RecordExists:
                engine.refresh()
                written = engine.index.get(STUDIO_RECORD_ID)
            self._read_at = 0.0
            return written

    def _require(self, *, missing_ok: bool = False) -> Record | None:
        """The studio record; ``StudioNotFound`` when the folder holds no studio."""
        engine = self._fresh(force=True)
        found = None if engine is None else find_known(engine.index, STUDIO_RECORD_ID)
        if found is None and not missing_ok:
            if not self.folder.is_dir():
                why = f"{self.folder} cannot be reached or does not exist"
            else:
                why = f"{self.folder} is not a studio yet"
            raise StudioNotFound(
                f"{why}. Make one on purpose with 'tik studio init' or Settings > Studio > "
                "Create studio here.",
                str(self.folder),
            )
        return found

    def _ensure_uid(self, record: Record) -> str:
        """A studio from before uids gets its uid once, through an exclusive create."""
        if record.body.get("uid"):
            return str(record.body["uid"])
        engine = self.engine()
        found = find_known(engine.index, STUDIO_IDENTITY_ID)
        if found is None:
            identity = Record.new(
                "studio_identity",
                STUDIO_RECORD_ID,
                self.principal.id,
                {"uid": new_id(), "name": engine.index.label(STUDIO_RECORD_ID)},
                id=STUDIO_IDENTITY_ID,
            )
            try:
                found = self._write(engine, identity)
            except RecordExists:
                engine.refresh()
                found = engine.index.get(STUDIO_IDENTITY_ID)
        return str(found.body["uid"])

    def _write(self, engine: Engine, record: Record) -> Record:
        try:
            return engine.ctx.write(record)
        except PermissionError as exc:
            raise self._read_only(exc) from exc

    def _read_only(self, exc: OSError) -> PermissionDenied:
        return PermissionDenied(
            f"{self.principal.display_name} cannot write the studio folder {self.folder} "
            f"({exc.strerror or exc}): only the studio's admins can change it."
        )

    # The studio lock: projects the studio accepted (decision 0013) ----------------------
    def acceptance(self, project_id: str) -> Record | None:
        """The studio's ``studio_project`` record for a project, unless it was released."""
        with self._lock:
            engine = self._fresh()
            if engine is None or find_known(engine.index, STUDIO_RECORD_ID) is None:
                return None
            found = find_known(engine.index, acceptance_id(project_id))
            if found is None or engine.index.value(found.id, "released", False):
                return None
            return found

    def accepted_projects(self) -> list[Record]:
        """The projects bound to this studio and not released, oldest first."""
        return self._projects(released=False)

    def released_projects(self) -> list[Record]:
        """The projects this studio accepted and then released, oldest first."""
        return self._projects(released=True)

    def _projects(self, *, released: bool) -> list[Record]:
        with self._lock:
            engine = self._fresh()
            if engine is None:
                return []
            return [
                r
                for r in engine.index.records("studio_project")
                if bool(engine.index.value(r.id, "released", False)) == released
            ]

    def accept(self, project_id: str, name: str, roots: Mapping[str, str]) -> Record:
        """Accept a project (the studio side of its binding): one write-once record every
        writer computes the same id for. Accepting it again after a release revives it."""
        with self._lock:
            record = self._require()
            assert record is not None
            self._ensure_uid(record)
            engine = self.engine()
            found = find_known(engine.index, acceptance_id(project_id))
            if found is None:
                self.authorize("create_project")
                body = {"project_id": project_id, "name": name, "roots": dict(roots)}
                record = Record.new(
                    "studio_project",
                    STUDIO_RECORD_ID,
                    self.principal.id,
                    body,
                    id=acceptance_id(project_id),
                )
                try:
                    found = self._write(engine, record)
                except RecordExists:
                    engine.refresh()
                    found = engine.index.get(acceptance_id(project_id))
            elif engine.index.value(found.id, "released", False):
                self.authorize("create_project")  # what a first acceptance needs
                self.annotate(found.id, "released", False, reserved=True)
            self._read_at = 0.0
            return found

    def release(self, project_id: str) -> Record:
        """Unbind a project on the studio side (a ``released`` annotation, kept in its
        history): the studio's roles, grants and access mode stop applying to it. The
        project's own ``studio`` annotation is left alone, so it keeps naming the studio
        (unconfirmed): its people stay the same people and the studio's other settings still
        apply. Making it personal as well would cut its people off from their own work."""
        with self._lock:
            self._require()
            engine = self._fresh(force=True)
            assert engine is not None
            found = find_known(engine.index, acceptance_id(project_id))
            if found is None:
                raise StudioNotFound(
                    f"{self.name} never accepted project {project_id}", str(self.folder)
                )
            self.authorize("manage_access")
            return self.annotate(found.id, "released", True, reserved=True)

    def take_back(self, project_id: str) -> None:
        """Undo :meth:`release`: the studio's roles, grants and access mode apply to the
        project again, with the grants it had. Nothing is written in the project. A project
        that is not released is left as it is."""
        with self._lock:
            self._require()
            engine = self._fresh(force=True)
            assert engine is not None
            found = find_known(engine.index, acceptance_id(project_id))
            if found is None:
                raise StudioNotFound(
                    f"{self.name} never accepted project {project_id}", str(self.folder)
                )
            self.authorize("manage_access")
            if engine.index.value(found.id, "released", False):
                self.annotate(found.id, "released", False, reserved=True)

    def set(self, section: str, key: str, value: Any) -> Record:
        """Write the studio's value (null unsets it): one annotation. Raises
        ``StudioNotFound`` when the folder holds no studio. Access and roles need
        ``manage_access``, other settings ``manage_settings`` (outside open mode)."""
        self.authorize(_capability_for_section(section))
        return self.annotate(STUDIO_RECORD_ID, st.field_for(section, key), value)

    def rename(self, name: str) -> Record:
        """Rename the studio (a ``label`` annotation; its uid never changes)."""
        name = str(name or "").strip()
        if not name:
            raise ValueError("give the studio a name")
        self.authorize("manage_settings")
        return self.annotate(STUDIO_RECORD_ID, "label", name)

    def mode(self) -> str:
        """The studio's access mode: the floor of every project it accepted."""
        return str(self.values("access").get("mode") or "open")

    def can(self, capability: str) -> bool:
        """Whether this studio's principal may ``capability`` at the studio itself."""
        if self.mode() == "open" or self.record() is None:
            return True
        from tik_manager5.engine.grants import Rights

        return capability in Rights(self).capabilities(self.principal, None)

    def authorize(self, capability: str) -> None:
        """Refuse a studio change this person may not make (guardrails and enforced: the
        studio's roles and grants decide; open: everyone)."""
        if self.can(capability):
            return
        from tik_manager5.engine.grants import Rights

        rights = Rights(self)
        raise PermissionDenied(
            rights.refusal(self.principal, capability, None).text(self.principal.display_name)
        )

    def require(self, capability: str = "manage_settings") -> Record:
        """The studio record, after checking this person may ``capability`` there: for
        writing files into the studio folder (its templates). Never makes a studio (they
        are made on purpose, decision 0013): ``StudioNotFound`` when the folder holds none."""
        found = self._require()
        assert found is not None
        self.authorize(capability)
        return found

    def annotate(
        self, target_id: str, field_name: str, value: Any, *, reserved: bool = False
    ) -> Record:
        with self._lock:
            record = self._require()
            assert record is not None
            self._ensure_uid(record)
            engine = self.engine()
            try:
                written = engine.projects.annotate(
                    engine.principal, target_id, field_name, value, reserved=reserved
                )
            except PermissionError as exc:
                raise self._read_only(exc) from exc
            self._read_at = 0.0
            return written


def _annotated(engine: Engine, target_id: str, section: str) -> dict[str, Any]:
    prefix = f"{st.FIELD_PREFIX}{section}."
    out: dict[str, Any] = {}
    for field_name in engine.index.annotated_fields(target_id, prefix):
        value = engine.index.value(target_id, field_name)
        if value is not None:
            out[field_name[len(prefix) :]] = value
    return out


# Resolving ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class SettingItem:
    """One key: its value and where it comes from (``user``, ``project``, ``studio`` or
    ``default``), and what each scope sets (``scopes``; a scope that does not set it is
    left out). ``ignored``: scopes listed in ``scopes`` that do not apply here, so they give neither
    ``value`` nor ``source``."""

    section: str
    key: str
    value: Any
    source: str
    scopes: dict[str, Any]
    default: Any
    type: str = ""
    conflicted: tuple[str, ...] = ()
    ignored: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out = {
            "section": self.section,
            "key": self.key,
            "value": self.value,
            "source": self.source,
            "scopes": dict(self.scopes),
            "default": self.default,
            "type": self.type,
            "conflicted": list(self.conflicted),
            "ignored": list(self.ignored),
        }
        if self.type and not st.section(self.section).definitions:
            out["text"] = md.format_value(self.value, self.type)
        return out


@dataclass(frozen=True)
class ResolvedSettings:
    """Every section's items, as one person sees them in one project (or none)."""

    items: tuple[SettingItem, ...]
    #: ``{"user": path, "project": {id, name} | None, "studio": Studio.status() | None}``
    where: dict[str, Any] = field(default_factory=dict)

    def item(self, section: str, key: str) -> SettingItem | None:
        return next((i for i in self.items if i.section == section and i.key == key), None)

    def get(self, section: str, key: str, default: Any = None) -> Any:
        found = self.item(section, key)
        return default if found is None else found.value

    def section(self, name: str) -> dict[str, Any]:
        """``{key: value}`` of one section (a definitions section: every definition)."""
        return {i.key: i.value for i in self.items if i.section == name}

    def root_map(self, system: str | None = None) -> RootMap:
        """The ``paths`` section as a :class:`RootMap`: each OS's aliases from every
        scope, nearest first, so this machine's own mount is tried before the studio's."""
        roots: dict[str, list[str]] = {}
        for item in self.items:
            if item.section != "paths":
                continue
            aliases: list[str] = []
            for scope in st.SCOPES:
                aliases += [a for a in split_aliases(item.scopes.get(scope)) if a not in aliases]
            roots[item.key] = aliases
        return RootMap(roots, system=system)

    def plugin_layers(self) -> list[tuple[str, dict[str, Any]]]:
        """The ``plugins`` section as a publish runner's layers, farthest first:
        ``[("studio", {plugin: {...}}), ("project", {plugin: {...}})]`` (TM5-169)."""
        layers: dict[str, dict[str, Any]] = {"studio": {}, "project": {}}
        for item in self.items:
            if item.section != "plugins":
                continue
            for scope in layers:
                if isinstance(item.scopes.get(scope), dict):
                    layers[scope][item.key] = item.scopes[scope]
        return [(scope, values) for scope, values in layers.items() if values]

    def categories(self, kind: str | None = None) -> list[str]:
        """Live category names, in order (``kind``: those for asset or shot tasks)."""
        return st.category_names(self.section("categories"), kind=kind)

    def to_dict(self) -> dict[str, Any]:
        return {
            "where": self.where,
            "sections": [s.to_dict() for s in st.SECTIONS.values()],
            "items": [i.to_dict() for i in self.items],
        }


def resolve(
    *,
    user: UserSettings | None = None,
    project: Engine | None = None,
    studio: Studio | None = None,
) -> ResolvedSettings:
    """Every setting, nearest scope first. Without ``project`` (no project open) the project
    scope is skipped; without ``studio`` the studio scope is."""
    user = user if user is not None else UserSettings.load()
    project_id = _project_id(project)
    if project is not None:
        project.refresh_for_read()
    ignored = _ignored_scopes(project, project_id, studio)
    items: list[SettingItem] = []
    for sec in st.SECTIONS.values():
        per_scope: dict[str, dict[str, Any]] = {}
        conflicted: dict[str, list[str]] = {}
        if "user" in sec.scopes:
            per_scope["user"] = dict(user.values.get(sec.name, {}))
        if "project" in sec.scopes and project is not None and project_id is not None:
            per_scope["project"] = _annotated(project, project_id, sec.name)
            for key in per_scope["project"]:
                if project.index.conflicts(project_id, st.field_for(sec.name, key)):
                    conflicted.setdefault(key, []).append("project")
        if "studio" in sec.scopes and studio is not None:
            per_scope["studio"] = studio.values(sec.name)
            for key in per_scope["studio"]:
                if studio.conflicted(sec.name, key):
                    conflicted.setdefault(key, []).append("studio")
        if sec.definitions:
            if sec.name == "categories":
                defaults = st.default_categories()
            elif sec.name == "metadata":
                defaults = _metadata_defaults(project, project_id)
            else:
                defaults = {}
            keys = list(defaults)
            for scope in reversed(st.SCOPES):
                keys += [k for k in per_scope.get(scope, {}) if k not in keys]
            for key in keys:
                items.append(
                    _item(
                        sec.name,
                        key,
                        "",
                        defaults.get(key),
                        per_scope,
                        conflicted.get(key),
                        ignored.get(sec.name, ()),
                    )
                )
            continue
        for definition in sec.keys:
            items.append(
                _item(
                    sec.name,
                    definition.key,
                    definition.type,
                    definition.default,
                    per_scope,
                    conflicted.get(definition.key),
                )
            )
    where: dict[str, Any] = {"user": str(user.path or user_settings_path())}
    if project is not None and project_id is not None:
        where["project"] = {"id": project_id, "name": project.index.label(project_id)}
    else:
        where["project"] = None
    where["studio"] = None if studio is None else studio.status()
    return ResolvedSettings(tuple(items), where)


def _ignored_scopes(
    project: Engine | None, project_id: str | None, studio: Studio | None
) -> dict[str, tuple[str, ...]]:
    """``{section: scopes}`` an open project's access checks do not read. Roles come from
    one layer, as ``Rights.roles`` reads them: a project the studio accepted uses the
    studio's (an artist can write the project store, so it cannot redefine its own role),
    any other project its own."""
    if project is None or project_id is None or studio is None:
        return {}
    from tik_manager5.engine.access import studio_applies

    return {"roles": ("project",) if studio_applies(project) else ("studio",)}


def _item(section, key, kind, default, per_scope, conflicted, ignored=()) -> SettingItem:
    scopes = {s: per_scope[s][key] for s in st.SCOPES if key in per_scope.get(s, {})}
    source = next((s for s in scopes if s not in ignored), "default")
    value = scopes[source] if source in scopes else default
    ignored = tuple(s for s in ignored if s in scopes)
    return SettingItem(
        section, key, value, source, scopes, default, kind, tuple(conflicted or ()), ignored
    )


def _project_id(engine: Engine | None) -> str | None:
    if engine is None:
        return None
    projects = engine.index.records("project")
    return projects[0].id if projects else None


def _metadata_defaults(engine: Engine | None, project_id: str | None) -> dict[str, Any]:
    """TM4's metadata definitions, then those a TM4 import brought in (commons, then the
    project's own): the default the studio and the project override."""
    settings: Any = {}
    if engine is not None and project_id is not None:
        settings = engine.index.get(project_id).body.get("settings") or {}
    out = {}
    for key, d in md.definitions_from_tm4(settings).items():
        value: dict[str, Any] = {"type": d.type, "default": d.default}
        if d.enum:
            value["enum"] = list(d.enum)
        value.update(d.rules.to_dict())
        out[key] = value
    return out


def metadata_definitions(
    project_values: Mapping[str, Any],
    studio_values: Mapping[str, Any],
    base: Mapping[str, md.MetadataDefinition],
) -> dict[str, md.MetadataDefinition]:
    """``base`` (TM4's and imported definitions) with the studio's, then the project's,
    definitions on top."""
    out = dict(base)
    for values in (studio_values, project_values):
        for key, value in values.items():
            if not isinstance(value, Mapping):
                continue
            enum = tuple(str(e) for e in value.get("enum") or ())
            kind = value.get("type") if value.get("type") in md.TYPES else "string"
            try:
                rules = forms.rules_from({k: value[k] for k in md.RULE_FIELDS if k in value})
            except forms.InvalidRules:
                rules = forms.Rules()
            out[key] = md.MetadataDefinition(key, kind, value.get("default"), enum, rules)
    return out
