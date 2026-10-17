"""Plugin settings: declared defaults, merged with a per-project studio override.

A plugin declares ``settings`` as a mapping of key to either a plain default
value or a :class:`Setting` (default plus type, label and choices for UIs).
A plain ``dict`` value declares a group of settings, so settings can nest
(TM4 extractors group theirs per category: ``{"Animation": {"start_frame": ...}}``).

The studio override for a project is ``{plugin_name: {key: value}}``. Merging
puts the override on top of the defaults. Keys the plugin does not declare,
and values of the wrong declared type, are warned and ignored, never applied.

TM5-169: :func:`resolve_settings` stacks the layers a publish uses (the studio's and the
project's ``plugins`` settings, the category's, the metadata, the artist's edit in the
Publish window) and says where each value came from. Metadata reaches a setting only
through a declared binding, ``Setting(None, from_metadata="start_frame")``; TM4 let any
metadata key with a setting's name change an extract, so a ``resolution`` key meant for
renders could change a playblast by accident.
"""

from __future__ import annotations

import copy
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.core import forms

__all__ = [
    "METADATA",
    "ResolvedPluginSettings",
    "Setting",
    "metadata_bindings",
    "resolve_settings",
    "SettingsWarning",
    "MergedSettings",
    "defaults_from_schema",
    "merge_settings",
]

# Declared type names -> accepted Python types. TM4's UI names are accepted too.
_TYPES: dict[str, tuple[type, ...]] = {
    "bool": (bool,),
    "boolean": (bool,),
    "int": (int,),
    "integer": (int,),
    "float": (int, float),
    "str": (str,),
    "string": (str,),
    "list": (list, tuple),
    "vector2Int": (list, tuple),
    "vector2Float": (list, tuple),
    "dict": (dict,),
}


class SettingsWarning(UserWarning):
    """A studio override named a setting the plugin does not declare, or had the wrong type."""


@dataclass(frozen=True)
class Setting:
    """One declared setting. Only ``default`` is required."""

    default: Any
    type: str | None = None
    label: str = ""
    choices: tuple[Any, ...] = ()
    help: str = ""
    #: The metadata key this setting takes its value from, when the record's metadata
    #: (project, subproject or task) sets it. Only declared bindings apply.
    from_metadata: str = ""
    #: The form rules every declared form shares (``tik_manager5.core.forms``, TM5-165):
    #: ``Setting(5, minimum=1, maximum=10)``; ``visible_if={"key": "format", "equals":
    #: "video"}`` names a sibling setting of the same group.
    minimum: float | None = None
    maximum: float | None = None
    decimals: int | None = None
    placeholder: str = ""
    required: bool = False
    visible_if: Any = None

    @property
    def rules(self) -> forms.Rules:
        return forms.rules_from(
            minimum=self.minimum,
            maximum=self.maximum,
            decimals=self.decimals,
            placeholder=self.placeholder,
            required=self.required,
            visible_if=self.visible_if,
        )

    def accepts(self, value: Any) -> bool:
        if self.choices and value not in self.choices:
            return False
        if self.rules.problem(value):
            return False
        if self.type is None or self.type not in _TYPES:
            return True
        allowed = _TYPES[self.type]
        if isinstance(value, bool) and bool not in allowed:
            return False
        return isinstance(value, allowed)


@dataclass
class MergedSettings:
    values: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def defaults_from_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The plain default values of a declared settings mapping."""
    out: dict[str, Any] = {}
    for key, spec in schema.items():
        if isinstance(spec, Setting):
            out[key] = copy.deepcopy(spec.default)
        elif isinstance(spec, Mapping):
            out[key] = defaults_from_schema(spec)
        else:
            out[key] = copy.deepcopy(spec)
    return out


def merge_settings(
    defaults: Mapping[str, Any],
    override: Mapping[str, Any] | None,
    *,
    schema: Mapping[str, Any] | None = None,
    plugin: str = "",
    warn: bool = True,
) -> MergedSettings:
    """Put ``override`` on top of ``defaults``.

    ``schema`` (the declared settings) is used for type checks where it holds
    :class:`Setting` objects. Unknown keys and rejected values end up in
    ``MergedSettings.warnings`` and, when ``warn`` is true, as
    :class:`SettingsWarning`.
    """
    values = copy.deepcopy(dict(defaults))
    problems: list[str] = []
    _merge_into(values, override or {}, schema or {}, prefix="", problems=problems)
    if warn:
        for problem in problems:
            where = f"plugin {plugin!r}: " if plugin else ""
            warnings.warn(where + problem, SettingsWarning, stacklevel=2)
    return MergedSettings(values, problems)


def _merge_into(
    target: dict[str, Any],
    override: Mapping[str, Any],
    schema: Mapping[str, Any],
    prefix: str,
    problems: list[str],
    applied: list[str] | None = None,
) -> None:
    for key, value in override.items():
        dotted = f"{prefix}{key}"
        if key not in target:
            problems.append(f"unknown setting {dotted!r} ignored")
            continue
        spec = schema.get(key) if isinstance(schema, Mapping) else None
        current = target[key]
        if isinstance(current, dict) and not isinstance(spec, Setting):
            if not isinstance(value, Mapping):
                problems.append(f"setting group {dotted!r} needs a mapping, got {value!r}")
                continue
            sub_schema = spec if isinstance(spec, Mapping) else {}
            _merge_into(current, value, sub_schema, f"{dotted}.", problems, applied)
            continue
        if isinstance(spec, Setting) and not spec.accepts(value):
            problems.append(f"setting {dotted!r} rejected value {value!r} (expects {spec.type})")
            continue
        target[key] = copy.deepcopy(value)
        if applied is not None:
            applied.append(dotted)


def metadata_bindings(schema: Mapping[str, Any], prefix: str = "") -> dict[str, str]:
    """``{dotted setting key: metadata key}`` for every ``Setting(from_metadata=...)``."""
    out: dict[str, str] = {}
    for key, spec in schema.items():
        dotted = f"{prefix}{key}"
        if isinstance(spec, Setting):
            if spec.from_metadata:
                out[dotted] = spec.from_metadata
        elif isinstance(spec, Mapping):
            out.update(metadata_bindings(spec, f"{dotted}."))
    return out


@dataclass
class ResolvedPluginSettings:
    """A plugin's values and, for each value a layer set, where it came from:
    ``sources[dotted key] = {"source": "studio" | "project" | "category" | "metadata" |
    "artist" ..., "key": <metadata key>, "from": <the record that set it>}``. A key not in
    ``sources`` is the plugin's default."""

    values: dict[str, Any]
    sources: dict[str, dict[str, str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"values": copy.deepcopy(self.values), "sources": copy.deepcopy(self.sources)}


#: The layer name that stands for the record's metadata in ``resolve_settings``.
METADATA = "metadata"


def resolve_settings(
    defaults: Mapping[str, Any],
    schema: Mapping[str, Any] | None,
    layers: Sequence[tuple[str, Mapping[str, Any] | None]],
    *,
    metadata: Mapping[str, Any] | None = None,
    metadata_from: Mapping[str, str] | None = None,
) -> ResolvedPluginSettings:
    """``defaults`` with each layer put on top, in order. A layer named ``metadata``
    applies the record's ``metadata`` to the settings bound to it (``from_metadata``);
    ``metadata_from`` names the record each metadata key came from (``SH010``)."""
    schema = schema or {}
    values = copy.deepcopy(dict(defaults))
    sources: dict[str, dict[str, str]] = {}
    problems: list[str] = []
    for source, override in layers:
        if source == METADATA:
            _apply_metadata(values, schema, metadata or {}, metadata_from or {}, sources, problems)
            continue
        if not override:
            continue
        applied: list[str] = []
        layer_problems: list[str] = []
        _merge_into(values, override, schema, "", layer_problems, applied)
        problems.extend(f"{source}: {p}" for p in layer_problems)
        for dotted in applied:
            sources[dotted] = {"source": source}
    return ResolvedPluginSettings(values, sources, problems)


def _apply_metadata(values, schema, metadata, metadata_from, sources, problems) -> None:
    for dotted, key in metadata_bindings(schema).items():
        if metadata.get(key) is None:
            continue
        *groups, leaf = dotted.split(".")
        target, spec = values, schema
        for group in groups:
            target = target.get(group) if isinstance(target, dict) else None
            spec = spec.get(group, {}) if isinstance(spec, Mapping) else {}
        if not isinstance(target, dict) or leaf not in target:
            continue
        setting = spec.get(leaf) if isinstance(spec, Mapping) else None
        value = metadata[key]
        if isinstance(setting, Setting) and not setting.accepts(value):
            problems.append(f"metadata {key!r} = {value!r} does not fit setting {dotted!r}")
            continue
        target[leaf] = copy.deepcopy(value)
        sources[dotted] = {"source": METADATA, "key": key, "from": str(metadata_from.get(key, ""))}
