"""Plugin discovery.

Plugins come from three places, in the order a caller usually loads them:

1. Python entry points in the ``tik_manager5.plugins`` group (installed packages). An
   entry point may name a plugin class, a module (every plugin class defined
   in it), or a callable returning plugin classes.
2. Directories of ``.py`` files: site and studio plugin folders, like TM4's
   ``collect_classes``. Files starting with ``_`` are skipped. With
   ``tm4_dcc=...`` unmodified TM4 plugin classes in those files are adapted.
3. Direct :meth:`PluginRegistry.register` calls.

A plugin is keyed by ``(kind, dcc, name)``; loading the same key again
replaces the earlier one (a studio folder overrides a site folder), and the
replacement is recorded in :attr:`PluginRegistry.shadowed`.

A broken plugin never breaks discovery: its import error or bad declaration
is kept in :attr:`PluginRegistry.errors` with the traceback.

A folder can require approval (TM5-125): with ``approved`` (a set of sha256), a file whose
hash is not in it is never imported. It is listed in :attr:`PluginRegistry.blocked`, and in
``errors`` with origin ``approval`` and the reason, so every place that shows load errors
shows it too.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import os
import sys
import traceback
import types
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.plugins.api import KINDS, PLUGIN_API_VERSION, Plugin

__all__ = [
    "ENTRY_POINT_GROUP",
    "PluginBlocked",
    "PluginInfo",
    "PluginLoadError",
    "PluginRegistry",
]

ENTRY_POINT_GROUP = "tik_manager5.plugins"


@dataclass(frozen=True)
class PluginInfo:
    """What was loaded, and from where, precisely enough to pin it later."""

    name: str
    kind: str
    dcc: str
    version: str
    api_version: int
    label: str
    origin: str  # "entry_point", "file" or "registered"
    source: str  # entry point spec, file path or dotted class path
    sha256: str | None  # of the plugin's source file
    plugin: type = field(compare=False, repr=False)
    #: The plugin folder's scope (``studio``, ``project``, ``user``...), "" for others.
    scope: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.kind, self.dcc, self.name)

    def runs_in(self, dcc: str | None) -> bool:
        if dcc is None or self.dcc == "*":
            return True
        return self.dcc.lower() == dcc.lower()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "dcc": self.dcc,
            "version": self.version,
            "api_version": self.api_version,
            "origin": self.origin,
            "source": self.source,
            "sha256": self.sha256,
            "scope": self.scope,
        }


@dataclass(frozen=True)
class PluginLoadError:
    origin: str
    source: str
    message: str
    traceback: str = ""


@dataclass(frozen=True)
class PluginBlocked:
    """A plugin file that was not imported because the studio has not approved its hash."""

    source: str
    scope: str
    sha256: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "scope": self.scope,
            "sha256": self.sha256,
            "reason": self.reason,
        }


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[tuple[str, str, str], PluginInfo] = {}
        self.errors: list[PluginLoadError] = []
        self.blocked: list[PluginBlocked] = []
        self.shadowed: list[tuple[PluginInfo, PluginInfo]] = []
        #: Files left out on purpose (a TM4 extension), with why: not errors.
        self.skipped: list[PluginLoadError] = []
        # sha256 by real path while one load_file runs, so a file with several plugin
        # classes is read once; None outside it, so every other register hashes afresh.
        self._hash_memo: dict[str, str | None] | None = None

    # -- loading -------------------------------------------------------------

    def register(
        self,
        plugin: type,
        *,
        origin: str = "registered",
        source: str | None = None,
        scope: str = "",
    ) -> PluginInfo:
        """Add one plugin class. Raises ``ValueError`` if it is not a usable plugin."""
        _check_declaration(plugin)
        src_path = plugin.source_path()
        info = PluginInfo(
            name=plugin.name,
            kind=plugin.kind,
            dcc=plugin.dcc or "*",
            version=str(plugin.version),
            api_version=int(plugin.api_version),
            label=plugin.label or plugin.name,
            origin=origin,
            source=source or f"{plugin.__module__}.{plugin.__qualname__}",
            sha256=self._hash(src_path),
            plugin=plugin,
            scope=scope,
        )
        self._add(info)
        return info

    def _replay(self, other: PluginRegistry, loaded: Iterable[PluginInfo]) -> list[PluginInfo]:
        """Add what ``other``, a fresh registry, loaded (``loaded``, in order) as if it was
        loaded here: the same plugins, replacements, errors, blocked and skipped files,
        without importing or hashing anything again. :func:`plugin_overview` loads a folder
        once this way for every DCC it looks at."""
        out = []
        for info in loaded:
            self._add(info)
            out.append(info)
        self.errors.extend(other.errors)
        self.blocked.extend(other.blocked)
        self.skipped.extend(other.skipped)
        return out

    def load_entry_points(
        self, group: str = ENTRY_POINT_GROUP, entry_points: Iterable[Any] | None = None
    ) -> list[PluginInfo]:
        """Load every entry point in ``group`` (or the given ones, for tests and embedding)."""
        if entry_points is None:
            entry_points = _entry_points(group)
        loaded: list[PluginInfo] = []
        for ep in entry_points:
            source = f"{ep.name} = {ep.value}"
            try:
                target = ep.load()
                classes = _classes_from(target)
            except Exception as exc:
                self._error("entry_point", source, exc)
                continue
            for cls in classes:
                loaded.extend(self._try_register(cls, "entry_point", source))
        return loaded

    def load_directory(
        self,
        directory: Path | str,
        *,
        tm4_dcc: str | None = None,
        scope: str = "",
        approved: AbstractSet[str] | None = None,
    ) -> list[PluginInfo]:
        """Load every ``*.py`` in ``directory`` (not recursive), sorted by file name.
        ``scope`` is recorded on each plugin (where it came from, for people). With
        ``approved``, only files whose sha256 is in it are imported."""
        directory = Path(directory)
        if not directory.is_dir():
            self.errors.append(
                PluginLoadError("file", str(directory), "plugin directory does not exist")
            )
            return []
        loaded: list[PluginInfo] = []
        for path in sorted(directory.glob("*.py")):
            if path.name.startswith("_"):
                continue
            source = None
            if approved is not None:
                source = self._approved_source(path, scope, approved)
                if source is None:
                    continue
            loaded.extend(self.load_file(path, tm4_dcc=tm4_dcc, scope=scope, source=source))
        return loaded

    def _approved_source(self, path: Path, scope: str, approved: AbstractSet[str]) -> bytes | None:
        """The bytes of ``path`` when their sha256 is approved, else None (and blocked).
        The caller runs exactly these bytes (``load_file(source=...)``): neither a planted
        ``__pycache__`` file nor a file swapped after the check can run in their place."""
        try:
            data: bytes | None = path.read_bytes()
        except OSError:
            data = None
        sha = "" if data is None else hashlib.sha256(data).hexdigest()
        if data is not None and sha in approved:
            return data
        reason = (
            f"not approved by the studio (sha256 {sha[:12]}): an admin approves it with "
            "tik studio approve-plugins"
        )
        blocked = PluginBlocked(str(path), scope, sha, reason)
        self.blocked.append(blocked)
        self.errors.append(PluginLoadError("approval", str(path), reason))
        return None

    def load_file(
        self,
        path: Path | str,
        *,
        tm4_dcc: str | None = None,
        scope: str = "",
        source: bytes | None = None,
    ) -> list[PluginInfo]:
        """Import one plugin file and register the plugin classes defined in it. With
        ``source`` (the file's bytes, already checked), those bytes run, never a cache."""
        path = Path(path).resolve()
        outer_memo = self._hash_memo
        self._hash_memo = {}
        if source is not None:
            self._hash_memo[os.path.realpath(str(path))] = hashlib.sha256(source).hexdigest()
        try:
            return self._load_file(path, tm4_dcc=tm4_dcc, scope=scope, source=source)
        finally:
            self._hash_memo = outer_memo

    def _load_file(
        self, path: Path, *, tm4_dcc: str | None, scope: str, source: bytes | None
    ) -> list[PluginInfo]:
        if tm4_dcc is not None:
            from tik_manager5.plugins import tm4_adapter

            tm4_adapter.install_compat_modules()
        try:
            module = _import_file(path, source)
        except Exception as exc:
            self._error("file", str(path), exc)
            return []
        loaded: list[PluginInfo] = []
        for obj in list(vars(module).values()):
            if not inspect.isclass(obj) or obj.__module__ != module.__name__:
                continue
            if issubclass(obj, Plugin):
                if obj.is_abstract():
                    continue
                loaded.extend(self._try_register(obj, "file", str(path), scope))
            elif tm4_dcc is not None:
                from tik_manager5.plugins import tm4_adapter

                if not tm4_adapter.is_tm4_plugin(obj):
                    continue
                try:
                    adapted = tm4_adapter.adapt(obj, dcc=tm4_dcc)
                except Exception as exc:
                    self._error("file", f"{path}::{obj.__name__}", exc)
                    continue
                loaded.extend(self._try_register(adapted, "file", str(path), scope))
        return loaded

    # -- queries -------------------------------------------------------------

    def plugins(self, kind: str | None = None, dcc: str | None = None) -> list[PluginInfo]:
        """Loaded plugins in load order. ``dcc`` also matches plugins declared for any DCC."""
        return [
            info
            for info in self._plugins.values()
            if (kind is None or info.kind == kind) and info.runs_in(dcc)
        ]

    def get(self, kind: str, name: str, dcc: str | None = None) -> PluginInfo:
        """The plugin called ``name``. A DCC-specific plugin wins over a ``"*"`` one."""
        found = [i for i in self.plugins(kind, dcc) if i.name == name]
        if not found:
            raise KeyError(f"no {kind} named {name!r} for dcc {dcc!r}")
        found.sort(key=lambda i: i.dcc == "*")
        return found[0]

    def __len__(self) -> int:
        return len(self._plugins)

    # -- internals -----------------------------------------------------------

    def _add(self, info: PluginInfo) -> None:
        previous = self._plugins.get(info.key)
        if previous is not None and previous.plugin is not info.plugin:
            self.shadowed.append((previous, info))
        self._plugins[info.key] = info

    def _hash(self, path: Path | None) -> str | None:
        if path is None or self._hash_memo is None:
            return _sha256(path)
        key = os.path.realpath(str(path))
        if key not in self._hash_memo:
            self._hash_memo[key] = _sha256(path)
        return self._hash_memo[key]

    def _try_register(
        self, cls: type, origin: str, source: str, scope: str = ""
    ) -> list[PluginInfo]:
        try:
            return [self.register(cls, origin=origin, source=source, scope=scope)]
        except Exception as exc:
            self._error(origin, f"{source}::{getattr(cls, '__name__', cls)}", exc)
            return []

    def _error(self, origin: str, source: str, exc: BaseException) -> None:
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        message = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, ImportError):
            from tik_manager5.plugins import tm4_adapter

            message = tm4_adapter.explain_import_error(exc) or message
        self.errors.append(PluginLoadError(origin, source, message, tb))


def _check_declaration(plugin: Any) -> None:
    if not (inspect.isclass(plugin) and issubclass(plugin, Plugin)):
        raise ValueError(f"{plugin!r} is not a tik plugin class")
    if plugin.is_abstract():
        raise ValueError(f"{plugin.__name__} is an abstract base")
    if plugin.kind not in KINDS:
        raise ValueError(f"{plugin.__name__} has unknown kind {plugin.kind!r}")
    if not plugin.name:
        raise ValueError(f"{plugin.__name__} has no name")
    if int(plugin.api_version) > PLUGIN_API_VERSION:
        raise ValueError(
            f"{plugin.__name__} needs plugin API v{plugin.api_version}; "
            f"this engine provides v{PLUGIN_API_VERSION}"
        )


def _classes_from(target: Any) -> list[type]:
    if isinstance(target, types.ModuleType):
        return [
            obj
            for obj in vars(target).values()
            if inspect.isclass(obj)
            and issubclass(obj, Plugin)
            and obj.__module__ == target.__name__
            and not obj.is_abstract()
        ]
    if inspect.isclass(target):
        return [target]
    if callable(target):
        return list(target())
    raise TypeError(f"entry point target {target!r} is not a class, module or callable")


def _entry_points(group: str) -> list[Any]:
    # Imported here: importlib.metadata pulls in email, zipfile and more, a cost every
    # hub start paid (~70 ms on Windows) though entry points are read only when loading.
    from importlib import metadata

    eps = metadata.entry_points()
    if hasattr(eps, "select"):
        return list(eps.select(group=group))
    return list(eps.get(group, []))  # Python 3.9


def _import_file(path: Path, source: bytes | None = None) -> types.ModuleType:
    """Import ``path`` as a fresh module. With ``source``, those bytes are compiled and
    run instead of whatever the loader would read (its ``__pycache__`` bytecode too)."""
    digest = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:10]
    module_name = f"_tik_plugin_{digest}_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    # Registered before exec: TM4 bases look their module up by name while the
    # class body is being created.
    sys.modules[module_name] = module
    try:
        if source is None:
            spec.loader.exec_module(module)
        else:
            module.__cached__ = None  # type: ignore[attr-defined]
            code = compile(source, str(path), "exec", dont_inherit=True)
            exec(code, module.__dict__)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise
    return module


def _sha256(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None
