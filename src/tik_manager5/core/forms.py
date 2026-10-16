"""One form schema for every form the hub draws from a declaration (TM5-165).

TM4 drew its settings dialogs from a UI-definition dictionary per key (``type``, ``value``,
``minimum``, ``maximum``, ``disables``) and guessed the rest (a string holding an existing
path became a path browser). TM5 declares the same rules once, here, and every declared
form uses them: the fixed settings keys (``tik_manager5.core.settings.SettingDef``), plugin
options (``tik_manager5.plugins.Setting``), metadata definitions and the tracker sign-in
form. A type is always declared, never guessed from the value.

A field's rules, as JSON (``to_dict``; every key optional):

``min`` / ``max``
    The smallest and largest number allowed (each number of a ``vector`` too).
``decimals``
    How many decimals a float field shows and keeps.
``placeholder``
    The grey text an empty text field shows (``"Empty: TIK_FFMPEG, then PATH"``).
``required``
    The field may not be left empty (text, list or object).
``visible_if``
    ``[{"key": "format", "equals": "video"}]``: the field shows only while every named field
    of the same form holds that value (``equals`` may be a list: any of them). TM4 called
    the reverse ``disables``. A hidden field keeps its value and still applies.

Standard library only: the engine and the DCC bridge use this module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "FIELD_TYPES",
    "Rules",
    "InvalidRules",
    "is_visible",
    "rules_from",
]

#: The field types a form draws, each with its editor. ``path`` is a folder and ``file`` a
#: program (both text with a browse button); ``vector2Int`` and friends are TM4's.
FIELD_TYPES = (
    "string",
    "path",
    "file",
    "combo",
    "boolean",
    "integer",
    "float",
    "vector2Int",
    "vector2Float",
    "vector3Int",
    "vector3Float",
    "list",
    "dict",
)

_RULE_KEYS = ("min", "max", "decimals", "placeholder", "required", "visible_if")


class InvalidRules(ValueError):
    """A declaration's rules that do not make sense (``min`` above ``max``...)."""


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class Rules:
    """A field's rules; an empty ``Rules()`` allows anything its type allows."""

    minimum: float | None = None
    maximum: float | None = None
    decimals: int | None = None
    placeholder: str = ""
    required: bool = False
    #: ((key, (value, ...)), ...): shown while each key holds one of its values.
    visible_if: tuple[tuple[str, tuple[Any, ...]], ...] = ()

    def __post_init__(self) -> None:
        for name in ("minimum", "maximum"):
            value = getattr(self, name)
            if value is not None and not _number(value):
                raise InvalidRules(f"{name} must be a number")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise InvalidRules(f"min {self.minimum} is above max {self.maximum}")
        if self.decimals is not None and (
            not isinstance(self.decimals, int)
            or isinstance(self.decimals, bool)
            or not 0 <= self.decimals <= 10
        ):
            raise InvalidRules("decimals must be a whole number from 0 to 10")

    def __bool__(self) -> bool:
        return bool(self.to_dict())

    def problem(self, value: Any) -> str:
        """Why ``value`` breaks these rules (a sentence end), or "" when it keeps them."""
        if self.required and (value is None or value == "" or value == [] or value == {}):
            return "must not be empty"
        numbers: Sequence[Any] = ()
        if _number(value):
            numbers = (value,)
        elif isinstance(value, (list, tuple)) and all(_number(v) for v in value):
            numbers = value
        for number in numbers:
            if self.minimum is not None and number < self.minimum:
                return f"must be at least {_text(self.minimum)}"
            if self.maximum is not None and number > self.maximum:
                return f"must be at most {_text(self.maximum)}"
        return ""

    def visible(self, values: Mapping[str, Any]) -> bool:
        return is_visible(self.visible_if, values)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.minimum is not None:
            out["min"] = self.minimum
        if self.maximum is not None:
            out["max"] = self.maximum
        if self.decimals is not None:
            out["decimals"] = self.decimals
        if self.placeholder:
            out["placeholder"] = self.placeholder
        if self.required:
            out["required"] = True
        if self.visible_if:
            out["visible_if"] = [
                {"key": key, "equals": list(values) if len(values) != 1 else values[0]}
                for key, values in self.visible_if
            ]
        return out


def _text(number: float) -> str:
    return str(int(number)) if float(number).is_integer() else str(number)


def _conditions(raw: Any) -> tuple[tuple[str, tuple[Any, ...]], ...]:
    if raw in (None, (), []):
        return ()
    if isinstance(raw, Mapping):
        raw = [raw]
    out = []
    for item in raw:
        if isinstance(item, Mapping):
            key, equals = item.get("key"), item.get("equals")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            key, equals = item
        else:
            raise InvalidRules("visible_if takes {key, equals} pairs")
        if not isinstance(key, str) or not key:
            raise InvalidRules("visible_if needs the key it follows")
        values = tuple(equals) if isinstance(equals, (list, tuple)) else (equals,)
        out.append((key, values))
    return tuple(out)


def rules_from(
    data: Mapping[str, Any] | None = None,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    decimals: int | None = None,
    placeholder: str = "",
    required: bool = False,
    visible_if: Any = None,
) -> Rules:
    """Rules from their JSON form (``{"min": 0, "visible_if": {...}}``) or from keywords
    (a declaration in code). Unknown JSON keys are refused, so a typo never passes as a
    rule that does nothing."""
    if data:
        unknown = sorted(set(data) - set(_RULE_KEYS))
        if unknown:
            raise InvalidRules(f"unknown form rules {', '.join(unknown)}")
        minimum = data.get("min", minimum)
        maximum = data.get("max", maximum)
        decimals = data.get("decimals", decimals)
        placeholder = data.get("placeholder", placeholder)
        required = data.get("required", required)
        visible_if = data.get("visible_if", visible_if)
    if not isinstance(placeholder, str):
        raise InvalidRules("placeholder must be text")
    if not isinstance(required, bool):
        raise InvalidRules("required must be true or false")
    return Rules(minimum, maximum, decimals, placeholder, required, _conditions(visible_if))


def is_visible(conditions: Any, values: Mapping[str, Any]) -> bool:
    """Whether a field with these ``visible_if`` conditions shows, given the form's values.
    ``conditions`` is a ``Rules.visible_if`` tuple or its JSON form."""
    if not conditions:
        return True
    if not (isinstance(conditions, tuple) and all(isinstance(c, tuple) for c in conditions)):
        conditions = _conditions(conditions)
    return all(values.get(key) in wanted for key, wanted in conditions)
