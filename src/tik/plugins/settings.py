"""Plugin settings: declared defaults, merged with a per-project studio override.

A plugin declares ``settings`` as a mapping of key to either a plain default
value or a :class:`Setting` (default plus type, label and choices for UIs).
A plain ``dict`` value declares a group of settings, so settings can nest
(TM4 extractors group theirs per category: ``{"Animation": {"start_frame": ...}}``).

The studio override for a project is ``{plugin_name: {key: value}}``. Merging
puts the override on top of the defaults. Keys the plugin does not declare,
and values of the wrong declared type, are warned and ignored, never applied.
"""

from __future__ import annotations

import copy
import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "Setting",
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

    def accepts(self, value: Any) -> bool:
        if self.choices and value not in self.choices:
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
            _merge_into(current, value, sub_schema, f"{dotted}.", problems)
            continue
        if isinstance(spec, Setting) and not spec.accepts(value):
            problems.append(f"setting {dotted!r} rejected value {value!r} (expects {spec.type})")
            continue
        target[key] = copy.deepcopy(value)
