"""Run unmodified TM4 plugin classes in TM5's runner.

TM4 plugins subclass ``ExtractCore``, ``ValidateCore`` or ``IngestCore`` and
talk to their instance attributes (``category``, ``extract_folder``,
``settings``, ``metadata``, ``state``, ``fail_message``...). This module:

* never imports tik_manager4. It recognises TM4 classes by shape (a base
  class called ``ExtractCore``/``ValidateCore``/``IngestCore``);
* registers stand-ins for the TM4 base modules (:func:`install_compat_modules`)
  so a TM4 plugin file imports without TM4 installed. If a real tik_manager4
  is importable it is left alone and its classes are adapted the same way;
* lets the bridge offer TM4's own DCC helpers (``tik_manager4.dcc.maya.utils``) inside
  that DCC (:func:`provide_compat_helpers`), and says which TM4 module a plugin needs
  when nobody supplies it (:func:`explain_import_error`);
* wraps a TM4 class in a TM5 :class:`~tik_manager5.plugins.api.Validator`,
  :class:`~tik_manager5.plugins.api.Extractor` or :class:`~tik_manager5.plugins.api.Ingestor`
  (:func:`adapt`), translating TM5 calls into the TM4 call sequence that
  ``objects/publisher.py``, ``objects/publish.py`` and the publish dialog use.

Mapping, TM4 -> TM5:

========================  =================================================
TM4                       TM5
========================  =================================================
module file stem (name)   ``name``; for extractors also the element ``role``
``nice_name``             ``label``
work category             ``context.category`` (sets ``category``)
task metadata             ``context.metadata`` (wrapped in TM4 ``Metadata``)
``exposed_settings``      settings groups per category, typed from the UI
``global_exposed_...``    top-level settings
``state == "passed"``     ``ok``
``state == "ignored"``    ``warning``
``state == "failed"``     ``failed`` with ``fail_message``; ``ignorable`` kept
``autofixable/fix()``     ``fixable`` / ``fix`` action (fix, then validate)
``selectable/select()``   ``selectable`` / ``select`` action
``checked_by_default``    ``enabled_by_default``
``extract()`` + state     ``extract()`` returning the ``resolve_output()`` path
``bundled``/bundle_info   one directory element, bundle facts in ``meta``
``state=="unavailable"``  :class:`~tik_manager5.plugins.api.PluginSkipped`
``valid_extensions``      ingestor ``extensions``
``importable/referenc..`` ingestor ``modes``: import / reference
``bring_in/reference``    ``ingest()``, returns the input stamp
========================  =================================================
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
import types
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

from tik_manager5.plugins import _tm4_compat
from tik_manager5.plugins.api import (
    ExtractedElement,
    Extractor,
    Ingestor,
    IngestRequest,
    InputStamp,
    Plugin,
    PluginContext,
    PluginFailure,
    PluginSkipped,
    ValidationResult,
    Validator,
)
from tik_manager5.plugins.settings import Setting

__all__ = [
    "TM4_BASES",
    "TM4_HELPERS",
    "explain_import_error",
    "install_compat_modules",
    "provide_compat_helpers",
    "remove_compat_modules",
    "tm4_kind",
    "is_tm4_plugin",
    "adapt",
    "Tm4Validator",
    "Tm4Extractor",
    "Tm4Ingestor",
]

#: TM4 base class name -> TM5 plugin kind.
TM4_BASES = {"ValidateCore": "validator", "ExtractCore": "extractor", "IngestCore": "ingestor"}

#: TM4 DCC helper module -> the DCC it is supplied in (``tik_bridge.tm4_helpers``).
TM4_HELPERS = {
    "tik_manager4.dcc.blender.utils": "blender",
    "tik_manager4.dcc.houdini.utils": "houdini",
    "tik_manager4.dcc.maya.utils": "maya",
}

#: TM4's DCC packages. Empty stand-ins, so that a failed import names the whole module
#: (``from tik_manager4.dcc.maya import fbx_utility``), not only its missing parent.
_DCC_PACKAGES = (
    "blender",
    "gaffer",
    "houdini",
    "katana",
    "krita",
    "mari",
    "max",
    "maya",
    "nuke",
    "photoshop",
    "standalone",
    "substance",
    "trigger",
    "trigger3",
)

_MARK = "__tik_tm4_compat__"

_LAYOUT: dict[str, dict[str, Any]] = {
    "tik_manager4": {},
    "tik_manager4.dcc": {},
    "tik_manager4.dcc.validate_core": {
        "ValidateCore": _tm4_compat.ValidateCore,
        "Metadata": _tm4_compat.Metadata,
    },
    "tik_manager4.dcc.extract_core": {
        "ExtractCore": _tm4_compat.ExtractCore,
        "Settings": _tm4_compat.Settings,
        "Metadata": _tm4_compat.Metadata,
    },
    "tik_manager4.dcc.ingest_core": {
        "IngestCore": _tm4_compat.IngestCore,
        "Metadata": _tm4_compat.Metadata,
    },
    "tik_manager4.core": {},
    "tik_manager4.core.settings": {"Settings": _tm4_compat.Settings},
    "tik_manager4.objects": {},
    "tik_manager4.objects.metadata": {
        "Metadata": _tm4_compat.Metadata,
        "Metaitem": _tm4_compat.Metaitem,
    },
    "tik_manager4.external": {},
    "tik_manager4.ui": {},
    **{f"tik_manager4.dcc.{name}": {} for name in _DCC_PACKAGES},
}

#: Stand-in package -> the folder its helper modules are in (:func:`provide_compat_helpers`).
_helper_folders: dict[str, str] = {}


# -- compat modules ------------------------------------------------------------


def _real_tm4_available() -> bool:
    existing = sys.modules.get("tik_manager4")
    if existing is not None:
        return not getattr(existing, _MARK, False)
    try:
        return importlib.util.find_spec("tik_manager4") is not None
    except (ImportError, ValueError):
        return False


def provide_compat_helpers(package: str, folder: os.PathLike[str] | str) -> None:
    """Let TM4 plugins import the modules in ``folder`` as ``<package>.<module>``.

    The bridge calls it inside a DCC (``tik_manager4.dcc.maya``). Nothing is imported
    until a plugin asks for a module, and a real tik_manager4 is never touched.
    """
    _helper_folders[package] = str(folder)
    _offer_helpers()


def _offer_helpers() -> None:
    for package, folder in _helper_folders.items():
        module = sys.modules.get(package)
        if module is not None and getattr(module, _MARK, False):
            module.__path__ = [folder]


def _install(name: str, module: types.ModuleType, package: bool) -> None:
    if package and not hasattr(module, "__path__"):
        module.__path__ = []  # type: ignore[attr-defined]
    if not hasattr(module, _MARK):
        setattr(module, _MARK, True)
    sys.modules[name] = module
    if "." in name:
        parent_name, _, child = name.rpartition(".")
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, child, module)


def install_compat_modules(force: bool = False) -> list[str]:
    """Register the TM4 base-class stand-ins under their TM4 module names.

    Does nothing when a real tik_manager4 is importable, unless ``force``.
    Idempotent. Returns the module names it added.
    """
    if not force and _real_tm4_available():
        return []
    added: list[str] = []
    for name, attrs in _LAYOUT.items():
        existing = sys.modules.get(name)
        if existing is not None and (getattr(existing, _MARK, False) or not force):
            continue
        module = types.ModuleType(name, f"TM5 stand-in for {name}.")
        module.__dict__.update(attrs)
        _install(name, module, package=not attrs)
        added.append(name)
    if added:
        _offer_helpers()
    return added


def remove_compat_modules() -> list[str]:
    """Drop every module this adapter registered (stand-ins and the bridge's helpers)."""
    _helper_folders.clear()
    if not getattr(sys.modules.get("tik_manager4"), _MARK, False):
        return []
    names = [n for n in sys.modules if n == "tik_manager4" or n.startswith("tik_manager4.")]
    for name in names:
        del sys.modules[name]
    return names


def explain_import_error(exc: BaseException) -> str:
    """What to tell people when a TM4 plugin did not load because it imports a TM4 module
    that is not here: which one, and what to do. ``""`` for any other error."""
    if not isinstance(exc, ImportError) or not getattr(
        sys.modules.get("tik_manager4"), _MARK, False
    ):
        return ""
    missing = exc.name or ""
    if missing.partition(".")[0] != "tik_manager4":
        return ""
    attribute = re.match(r"cannot import name '(\w+)'", str(exc))
    if attribute:
        missing = f"{missing}.{attribute.group(1)}"
    dcc = TM4_HELPERS.get(missing)
    if dcc is not None:
        return f"it imports {missing}, which loads only inside {dcc}"
    return (
        f"it imports {missing} from Tik Manager 4, which Tik Manager 5 does not have: "
        "port what the plugin uses of it into the plugin"
    )


# -- recognising TM4 classes -----------------------------------------------------


def tm4_kind(cls: Any) -> str | None:
    """``"validator"``, ``"extractor"`` or ``"ingestor"`` for a TM4 plugin class, else None."""
    if not isinstance(cls, type) or cls.__name__ in TM4_BASES:
        return None
    for base in cls.__mro__[1:]:
        kind = TM4_BASES.get(base.__name__)
        if kind is not None:
            return kind
    return None


def is_tm4_plugin(cls: Any) -> bool:
    return tm4_kind(cls) is not None


def _metadata(values: Mapping[str, Any]) -> Any:
    if hasattr(values, "get_value") and hasattr(values, "exists"):
        return values  # already a TM4 Metadata (real or stand-in)
    return _tm4_compat.Metadata(dict(values))


def _tm4_name(cls: type) -> str:
    return getattr(cls, "name", "") or _tm4_compat._module_stem(cls)


# -- adapters --------------------------------------------------------------------


class Tm4Validator(Validator):
    abstract = True
    tm4_class: ClassVar[type]

    def __init__(self) -> None:
        self.tm4 = self.tm4_class()

    @classmethod
    def source_path(cls) -> Path | None:
        return _source(cls.tm4_class)

    @property
    def fixable(self) -> bool:
        return bool(getattr(self.tm4, "autofixable", False))

    @property
    def selectable(self) -> bool:
        return bool(getattr(self.tm4, "selectable", False))

    def check(self, context: PluginContext) -> ValidationResult:
        self.tm4.metadata = _metadata(context.metadata)
        if hasattr(self.tm4, "reset"):
            self.tm4.reset()
        self.tm4.validate()
        return self._result()

    def fix(self, context: PluginContext, result: ValidationResult) -> ValidationResult:
        # The TM4 publish dialog runs fix() then validate().
        self.tm4.fix()
        self.tm4.validate()
        return self._result()

    def select(self, context: PluginContext, result: ValidationResult) -> None:
        self.tm4.select()

    def _result(self) -> ValidationResult:
        state = getattr(self.tm4, "state", "idle")
        message = getattr(self.tm4, "fail_message", "") or ""
        ignorable = bool(getattr(self.tm4, "ignorable", True))
        if state == "passed":
            return ValidationResult.ok(ignorable=ignorable)
        if state == "failed":
            return ValidationResult.failed(message or f"{self.label} failed.", ignorable=ignorable)
        if state == "ignored":
            return ValidationResult.warning(
                message or f"{self.label} was skipped.", ignorable=ignorable
            )
        return ValidationResult.warning(
            f"{self.label} did not report a result (state {state!r}).", ignorable=ignorable
        )


class Tm4Extractor(Extractor):
    abstract = True
    tm4_class: ClassVar[type]

    def __init__(self) -> None:
        self.tm4 = self.tm4_class()
        self._defaults = self._read_settings()

    @classmethod
    def source_path(cls) -> Path | None:
        return _source(cls.tm4_class)

    @property
    def extensions(self) -> tuple[str, ...]:  # type: ignore[override]
        ext = getattr(self.tm4, "extension", "")
        return (ext,) if ext else ()

    def default_settings(self) -> dict[str, Any]:
        return self._read_settings()

    def settings_schema(self) -> Mapping[str, Any]:
        schema: dict[str, Any] = {}
        for key, ui in (getattr(self.tm4, "global_exposed_settings_ui", None) or {}).items():
            schema[key] = _setting(ui)
        for group, items in (getattr(self.tm4, "exposed_settings_ui", None) or {}).items():
            schema[group] = {key: _setting(ui) for key, ui in items.items()}
        return schema

    def extract(self, output_dir: Path, context: PluginContext) -> list[ExtractedElement]:
        tm4 = self.tm4
        tm4.category = context.category
        # Metadata first (TM4 lets metadata override exposed settings), then
        # whatever the studio or artist changed from the defaults.
        tm4.metadata = _metadata(context.metadata)
        self._apply_settings(context.settings)
        tm4.extract_folder = str(output_dir)
        tm4.extract_name = context.name or self.name
        tm4.version_string = (
            f"v{context.publish_version:03d}" if context.publish_version is not None else ""
        )
        if getattr(tm4, "state", "") == "unavailable" or not getattr(tm4, "enabled", True):
            raise PluginSkipped(getattr(tm4, "message", "") or f"{self.label} is unavailable.")
        tm4.extract()
        if tm4.state == "failed":
            raise PluginFailure(f"{self.label} extraction failed.", getattr(tm4, "message", ""))
        path = Path(tm4.resolve_output())
        bundled = bool(getattr(tm4, "bundled", False))
        meta = {
            "tm4_type": self.name,
            "extension": getattr(tm4, "extension", ""),
            "bundled": bundled,
            "bundle_match_id": getattr(tm4, "bundle_match_id", 0),
        }
        if bundled:
            meta["bundle_info"] = dict(getattr(tm4, "bundle_info", {}) or {})
        return [ExtractedElement(self.role, path, meta)]

    def _read_settings(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        global_settings = getattr(self.tm4, "global_settings", None)
        if global_settings is not None:
            values.update(dict(global_settings.get_data()))
        for group, settings in (getattr(self.tm4, "settings", None) or {}).items():
            values[group] = dict(settings.get_data())
        return values

    def _apply_settings(self, merged: Mapping[str, Any]) -> None:
        groups = getattr(self.tm4, "settings", None) or {}
        for key, value in merged.items():
            default = self._defaults.get(key)
            if key in groups and isinstance(value, Mapping):
                for sub_key, sub_value in value.items():
                    if (default or {}).get(sub_key) != sub_value:
                        groups[key].edit_property(sub_key, sub_value)
                        self.tm4.exposed_settings_ui[key][sub_key]["value"] = sub_value
            elif value != default:
                self.tm4.global_settings.edit_property(key, value)
                self.tm4.global_exposed_settings_ui[key]["value"] = value


class Tm4Ingestor(Ingestor):
    abstract = True
    tm4_class: ClassVar[type]

    @classmethod
    def source_path(cls) -> Path | None:
        return _source(cls.tm4_class)

    def accepts(self, role: str, path: Path | str, mode: str = "import") -> bool:
        if getattr(self.tm4_class, "bundle", False):
            return mode in self.modes and Path(path).is_dir()
        return super().accepts(role, path, mode)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        tm4 = self.tm4_class()
        tm4.sequential = request.sequential
        tm4.metadata = _metadata(context.metadata)
        tm4.namespace = request.namespace
        tm4.category = context.category
        if getattr(tm4, "bundle", False):
            tm4._file_path = str(request.path)  # bundle ingestors take a folder
        else:
            tm4.ingest_path = str(request.path)
        if request.mode == "reference":
            tm4.reference()
        else:
            tm4.bring_in()
        if getattr(tm4, "state", "") == "failed":
            raise PluginFailure(
                f"{self.label} could not bring in {Path(request.path).name}.",
                getattr(tm4, "last_error", ""),
            )
        return self.stamp(request)


_ADAPTERS: dict[str, type[Plugin]] = {
    "validator": Tm4Validator,
    "extractor": Tm4Extractor,
    "ingestor": Tm4Ingestor,
}


def adapt(tm4_class: type, dcc: str = "*") -> type[Plugin]:
    """A TM5 plugin class that runs ``tm4_class`` unchanged."""
    kind = tm4_kind(tm4_class)
    if kind is None:
        raise TypeError(f"{tm4_class!r} is not a TM4 ExtractCore/ValidateCore/IngestCore class")
    name = _tm4_name(tm4_class)
    attrs: dict[str, Any] = {
        "__module__": tm4_class.__module__,
        "__doc__": tm4_class.__doc__,
        "tm4_class": tm4_class,
        "name": name,
        "label": getattr(tm4_class, "nice_name", "") or tm4_class.__name__,
        "dcc": dcc,
        "version": "tm4",
    }
    if kind == "validator":
        attrs["enabled_by_default"] = bool(getattr(tm4_class, "checked_by_default", True))
    elif kind == "extractor":
        attrs["role"] = name
        attrs["optional"] = bool(getattr(tm4_class, "optional", False))
        attrs["color"] = tuple(getattr(tm4_class, "color", (255, 255, 255)))
    else:
        attrs["extensions"] = tuple(getattr(tm4_class, "valid_extensions", ()) or ())
        modes = []
        if getattr(tm4_class, "importable", True):
            modes.append("import")
        if getattr(tm4_class, "referencable", True):
            modes.append("reference")
        attrs["modes"] = tuple(modes)
    return type(f"Tm4{tm4_class.__name__}", (_ADAPTERS[kind],), attrs)


def _setting(ui: Any) -> Setting:
    if not isinstance(ui, Mapping):
        return Setting(ui)
    return Setting(
        default=ui.get("value"),
        type=ui.get("type"),
        label=ui.get("display_name", ""),
        help=ui.get("tooltip", ""),
    )


def _source(cls: type) -> Path | None:
    module = sys.modules.get(cls.__module__)
    module_file = getattr(module, "__file__", None)
    return Path(module_file) if module_file else None
