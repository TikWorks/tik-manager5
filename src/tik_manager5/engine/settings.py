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
so a project adds to or overrides the studio's list. Every item says where its value comes
from and what each scope holds, so the hub can show it and offer a reset.
"""

from __future__ import annotations

import json
import os
import socket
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
from tik_manager5.core.errors import RecordExists
from tik_manager5.core.paths import RootMap, split_aliases
from tik_manager5.core.records import Record

if TYPE_CHECKING:
    from tik_manager5.engine import Engine
    from tik_manager5.engine.auth import Policy, Principal

__all__ = [
    "STUDIO_ENV",
    "STUDIO_METADATA_DIR",
    "STUDIO_RECORD_ID",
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
        return cls(values, target)

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.values.get(section, {}).get(key, default)

    def set(self, section: str, key: str, value: Any) -> Any:
        """Set and save; returns the checked value."""
        checked = st.check_value(section, key, value, "user")
        self.values.setdefault(section, {})[key] = checked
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
        self.save()

    def save(self) -> None:
        """Write the file (temp file, then rename)."""
        target = self.path or user_settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(self.values, indent=2, sort_keys=True), encoding="utf-8")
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
class Studio:
    """The studio folder's store: one ``studio`` record holding the studio's settings.

    Opening one touches nothing; the store is read on the first ``values`` and written on
    the first ``set`` (which makes the ``.tik-studio`` folder and the studio record).
    ``max_age`` is how long a read is reused before the store's new events are read again:
    a studio folder is often on the same slow share as the projects.
    """

    def __init__(
        self,
        folder: str | os.PathLike[str],
        principal: Principal,
        policy: Policy | None = None,
        *,
        host: str | None = None,
        max_age: float = 5.0,
    ):
        self.folder = Path(folder)
        self.principal = principal
        self.policy = policy
        self.host = host or socket.gethostname()
        self.max_age = max_age
        self._engine: Engine | None = None
        self._read_at = 0.0
        self._lock = threading.RLock()

    @property
    def metadata_root(self) -> Path:
        return self.folder / STUDIO_METADATA_DIR

    @property
    def exists(self) -> bool:
        return self.metadata_root.is_dir()

    def engine(self) -> Engine:
        with self._lock:
            if self._engine is None:
                from tik_manager5.engine import Engine

                self._engine = Engine.open(
                    self.folder,
                    self.principal,
                    self.policy,
                    metadata_root=self.metadata_root,
                    host=self.host,
                    studio=None,
                )
            return self._engine

    def _fresh(self, force: bool = False) -> Engine | None:
        """The engine with its index caught up (at most every ``max_age`` seconds), or None
        when the studio folder has no store yet."""
        with self._lock:
            if not self.exists:
                return None
            engine = self.engine()
            now = time.monotonic()
            if force or now - self._read_at > self.max_age:
                engine.refresh()
                self._read_at = now
            return engine

    def record(self) -> Record | None:
        engine = self._fresh()
        return None if engine is None else engine.index.find(STUDIO_RECORD_ID)

    def values(self, section: str) -> dict[str, Any]:
        """``{key: value}`` the studio sets in ``section`` (unset keys left out)."""
        with self._lock:
            engine = self._fresh()
            if engine is None or engine.index.find(STUDIO_RECORD_ID) is None:
                return {}
            return _annotated(engine, STUDIO_RECORD_ID, section)

    def conflicted(self, section: str, key: str) -> bool:
        with self._lock:
            engine = self._fresh()
            if engine is None:
                return False
            return bool(engine.index.conflicts(STUDIO_RECORD_ID, st.field_for(section, key)))

    def ensure(self) -> Record:
        """The studio record, written when the folder has none yet."""
        with self._lock:
            engine = self.engine()
            engine.refresh()
            found = engine.index.find(STUDIO_RECORD_ID)
            if found is not None:
                return found
            engine.authorize("configure", None)
            record = Record.new(
                "studio",
                None,
                self.principal.id,
                {"name": self.folder.name or "Studio"},
                id=STUDIO_RECORD_ID,
            )
            try:
                return engine.ctx.write(record)
            except RecordExists:
                engine.refresh()
                return engine.index.get(STUDIO_RECORD_ID)

    def set(self, section: str, key: str, value: Any) -> Record:
        """Write the studio's value (null unsets it): one annotation."""
        with self._lock:
            self.ensure()
            record = self.engine().annotate(STUDIO_RECORD_ID, st.field_for(section, key), value)
            self._read_at = 0.0
            return record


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
    left out). ``inherited`` is what the nearest scope would see without its own value."""

    section: str
    key: str
    value: Any
    source: str
    scopes: dict[str, Any]
    default: Any
    type: str = ""
    conflicted: tuple[str, ...] = ()

    def inherited_for(self, scope: str) -> tuple[Any, str]:
        """What ``scope`` sees from the scopes past it, and from where."""
        order = list(st.SCOPES)
        for later in order[order.index(scope) + 1 :]:
            if later in self.scopes:
                return self.scopes[later], later
        return self.default, "default"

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
        }
        if self.type and not st.section(self.section).definitions:
            out["text"] = md.format_value(self.value, self.type)
        return out


@dataclass(frozen=True)
class ResolvedSettings:
    """Every section's items, as one person sees them in one project (or none)."""

    items: tuple[SettingItem, ...]
    #: ``{"user": path, "project": {id, name} | None, "studio": {folder, exists} | None}``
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

    def projects_root(self, system: str | None = None) -> str:
        """This OS's projects root: the nearest scope's (user, then studio), else ""."""
        return str(self.get("projects", projects_root_key(system), "") or "")

    def bookmarks(self) -> list[dict[str, str]]:
        """The nearest scope's bookmarked projects (an empty list set by the user stays
        empty: it does not bring the studio's back)."""
        return bookmark_entries(self.get("projects", "bookmarks", []))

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
        project.refresh()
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
                    _item(sec.name, key, "", defaults.get(key), per_scope, conflicted.get(key))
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
    where["studio"] = (
        None if studio is None else {"folder": str(studio.folder), "exists": studio.exists}
    )
    return ResolvedSettings(tuple(items), where)


def _item(section, key, kind, default, per_scope, conflicted) -> SettingItem:
    scopes = {s: per_scope[s][key] for s in st.SCOPES if key in per_scope.get(s, {})}
    source = next(iter(scopes), "default")
    value = scopes[source] if scopes else default
    return SettingItem(section, key, value, source, scopes, default, kind, tuple(conflicted or ()))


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
