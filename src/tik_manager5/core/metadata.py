"""Tik Manager 4's metadata keys, their types, and how values are checked, parsed and shown.

In TM4 the project and every subproject carry metadata (``fps``, ``resolution``,
``start_frame``, ``end_frame``, ``mode``... and any studio key), a task may override
it (``metadata_overrides``), and everything below inherits the nearest value. TM5
keeps the key names. A value set on a record is a ``metadata.<key>`` annotation
(``tik_manager5.engine.metadata`` resolves them); this module holds the rules that need no
index: key names, TM4's definitions (``defaults/metadata.json``), value checks, and
the text form the CLI and the hub type and show.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.core import forms
from tik_manager5.core.errors import TikError

__all__ = [
    "FIELD_PREFIX",
    "METADATA_KINDS",
    "TYPES",
    "MetadataDefinition",
    "InvalidMetadata",
    "DEFAULT_DEFINITIONS",
    "definitions_from_tm4",
    "field_for",
    "key_of",
    "is_metadata_field",
    "check_key",
    "check_value",
    "guess_type",
    "parse_text",
    "format_value",
]

#: An annotation field ``metadata.<key>`` holds one metadata value set on its target.
FIELD_PREFIX = "metadata."

#: Records that carry metadata, as in TM4: the project, subprojects and tasks.
METADATA_KINDS = ("project", "subproject", "task")

#: TM4's metadata value types (``ui/layouts/settings_layout.py``).
TYPES = (
    "string",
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

MAX_KEY_LENGTH = 128


class InvalidMetadata(TikError, ValueError):
    """A metadata key or value the rules refuse (empty key, wrong type, bad text)."""


@dataclass(frozen=True)
class MetadataDefinition:
    """One known key: its type, the value TM4 offers when it is added, and the choices."""

    key: str
    type: str
    default: Any = None
    enum: tuple[str, ...] = field(default=())
    #: min, max, decimals, placeholder, required (``tik_manager5.core.forms``, TM5-165).
    rules: forms.Rules = field(default=forms.Rules())

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "type": self.type,
            "default": self.default,
            "default_text": format_value(self.default, self.type),
        }
        if self.enum:
            out["enum"] = list(self.enum)
        out.update(self.rules.to_dict())
        return out


def _definitions(raw: Mapping[str, Any]) -> dict[str, MetadataDefinition]:
    out: dict[str, MetadataDefinition] = {}
    for key, data in raw.items():
        if not isinstance(key, str) or not isinstance(data, Mapping):
            continue
        enum = tuple(str(e) for e in data.get("enum") or () if isinstance(e, (str, int, float)))
        default = data.get("default")
        kind = data.get("type")
        if kind not in TYPES:
            kind = guess_type(default, enum)
        try:
            rules = forms.rules_from({k: data[k] for k in RULE_FIELDS if k in data})
        except forms.InvalidRules:
            rules = forms.Rules()
        out[key] = MetadataDefinition(key, kind, default, enum, rules)
    return out


#: The form rules a definition may hold beside its type, default and enum.
RULE_FIELDS = ("min", "max", "decimals", "placeholder", "required")


#: TM4's ``defaults/metadata.json``, in its order.
DEFAULT_DEFINITIONS: dict[str, MetadataDefinition] = _definitions(
    {
        "mode": {"default": "global", "enum": ["global", "asset", "shot"], "type": "combo"},
        "colorspace": {"default": "linear", "type": "string"},
        "resolution": {"default": [1920, 1080], "type": "vector2Int", "min": 1},
        "pixel_aspect": {"default": 1.0, "type": "float", "min": 0.01, "decimals": 3},
        "fps": {"default": 24.0, "type": "float", "min": 1, "max": 1000, "decimals": 3},
        "start_frame": {"default": 1001, "type": "integer"},
        "end_frame": {"default": 1100, "type": "integer"},
        "pre_roll": {"default": 30, "type": "integer", "min": 0},
        "post_roll": {"default": 2, "type": "integer", "min": 0},
        "pre_handle": {"default": 0, "type": "integer", "min": 0},
        "post_handle": {"default": 0, "type": "integer", "min": 0},
        "lens": {"default": 50.0, "type": "float", "min": 0.1},
        "camera": {"default": "generic", "type": "string"},
        "exposure": {"default": 0.0, "type": "float"},
        "sub_steps": {"default": 1, "type": "integer", "min": 1},
        "maya_version": {"default": "", "type": "string"},
        "houdini_version": {"default": "", "type": "string"},
        "nuke_version": {"default": "", "type": "string"},
        "3dsmax_version": {"default": "", "type": "string"},
        # TM5-153: one table of pinned versions, {"maya": "2025", "houdini": ">=20.5,<21"}.
        "dcc_versions": {"default": {}, "type": "dict"},
    }
)


def definitions_from_tm4(settings: Any) -> dict[str, MetadataDefinition]:
    """The definitions a project uses: TM4's defaults, then the imported commons
    ``metadata.json``, then the project's ``project_metadata.json`` (TM4's fallback order).

    ``settings`` is the project record's ``body.settings``.
    """
    out = dict(DEFAULT_DEFINITIONS)
    tm4 = settings.get("tm4") if isinstance(settings, Mapping) else None
    if not isinstance(tm4, Mapping):
        return out
    commons = tm4.get("commons")
    for raw in (
        commons.get("metadata") if isinstance(commons, Mapping) else None,
        tm4.get("project_metadata"),
    ):
        if isinstance(raw, Mapping):
            out.update(_definitions(raw))
    return out


# Keys --------------------------------------------------------------------------------------
def field_for(key: str) -> str:
    """The annotation field of a key: ``metadata.<key>``."""
    return FIELD_PREFIX + check_key(key)


def key_of(field_name: str) -> str | None:
    """The key of a ``metadata.<key>`` field, else None."""
    if isinstance(field_name, str) and field_name.startswith(FIELD_PREFIX):
        key = field_name[len(FIELD_PREFIX) :]
        return key or None
    return None


def is_metadata_field(field_name: Any) -> bool:
    return key_of(field_name) is not None


def check_key(key: Any) -> str:
    """A usable key: any text TM4 allows, without outer spaces or control characters."""
    if not isinstance(key, str) or not key.strip():
        raise InvalidMetadata("a metadata key must be a non-empty string")
    if key != key.strip():
        raise InvalidMetadata(f"metadata key {key!r} starts or ends with a space")
    if len(key) > MAX_KEY_LENGTH:
        raise InvalidMetadata(f"metadata key {key[:20]!r}... is longer than {MAX_KEY_LENGTH}")
    if any(ord(c) < 32 or ord(c) == 127 for c in key):
        raise InvalidMetadata(f"metadata key {key!r} has control characters")
    return key


# Values ------------------------------------------------------------------------------------
def guess_type(value: Any, enum: Iterable[str] = ()) -> str:
    """TM4's ``guess_data_type`` for a value without a definition."""
    if tuple(enum):
        return "combo"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, (list, tuple)) and len(value) in (2, 3):
        numbers = [v for v in value if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if len(numbers) == len(value):
            size = len(value)
            if all(isinstance(v, int) for v in numbers):
                return f"vector{size}Int"
            return f"vector{size}Float"
    return "list"


def _json_safe(value: Any, key: str) -> Any:
    """Plain JSON (str, finite number, bool, list, dict with str keys), else refuse."""
    if value is None:
        raise InvalidMetadata(f"{key}: a value cannot be null; unset the key to inherit")
    if isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidMetadata(f"{key}: {value} is not a finite number")
        return value
    if isinstance(value, (list, tuple)):
        return [_json_safe(v, key) for v in value]
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise InvalidMetadata(f"{key}: object keys must be strings")
        return {k: _json_safe(v, key) for k, v in value.items()}
    raise InvalidMetadata(f"{key}: {type(value).__name__} is not a metadata value")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_value(
    key: str, value: Any, definitions: Mapping[str, MetadataDefinition] | None = None
) -> Any:
    """The value to store for ``key``. A key with a definition must match its type (an
    integral float is accepted for an integer, an integer for a float); a custom key takes
    any plain JSON value but null (null means "not set here")."""
    key = check_key(key)
    value = _json_safe(value, key)
    definition = (definitions or DEFAULT_DEFINITIONS).get(key)
    if definition is None:
        return value
    return _check_rules(key, _check_type(key, value, definition), definition)


def _check_type(key: str, value: Any, definition: MetadataDefinition) -> Any:
    kind = definition.type
    if kind in ("string", "combo"):
        if not isinstance(value, str):
            raise InvalidMetadata(f"{key} must be text")
        if kind == "combo" and definition.enum and value not in definition.enum:
            raise InvalidMetadata(f"{key} must be one of {', '.join(definition.enum)}")
        return value
    if kind == "boolean":
        if not isinstance(value, bool):
            raise InvalidMetadata(f"{key} must be true or false")
        return value
    if kind == "integer":
        if _number(value) and float(value).is_integer():
            return int(value)
        raise InvalidMetadata(f"{key} must be a whole number")
    if kind == "float":
        if _number(value):
            return value
        raise InvalidMetadata(f"{key} must be a number")
    if kind.startswith("vector"):
        size = int(kind[6])
        whole = kind.endswith("Int")
        if not isinstance(value, list) or len(value) != size or not all(map(_number, value)):
            raise InvalidMetadata(f"{key} must be {size} numbers")
        if whole:
            if not all(float(v).is_integer() for v in value):
                raise InvalidMetadata(f"{key} must be {size} whole numbers")
            return [int(v) for v in value]
        return value
    if kind == "list" and not isinstance(value, list):
        raise InvalidMetadata(f"{key} must be a list")
    if kind == "dict" and not isinstance(value, dict):
        raise InvalidMetadata(f"{key} must be an object")
    return value


def _check_rules(key: str, value: Any, definition: MetadataDefinition) -> Any:
    problem = definition.rules.problem(value)
    if problem:
        raise InvalidMetadata(f"{key} {problem}")
    return value


_SEPARATED = re.compile(r"^\s*(-?\d+(?:\.\d+)?)(?:\s*[x×,; ]\s*(-?\d+(?:\.\d+)?)){1,2}\s*$")


def _numbers(text: str) -> list[int | float] | None:
    """``1920x1080``, ``1920 1080``, ``1920, 1080`` or ``1 2 3`` as numbers."""
    if not _SEPARATED.match(text):
        return None
    parts = re.split(r"\s*[x×,; ]\s*", text.strip())
    out: list[int | float] = []
    for part in parts:
        out.append(float(part) if "." in part else int(part))
    return out


def _literal(text: str) -> Any:
    """A JSON literal (number, true/false, list, object), else None."""
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value


def parse_text(
    key: str, text: str, definitions: Mapping[str, MetadataDefinition] | None = None
) -> Any:
    """The value a person typed for ``key``, typed by its definition (TM4's), else guessed:
    a number, ``true``/``false``, ``1920x1080`` or JSON become those; anything else is text."""
    key = check_key(key)
    if not isinstance(text, str):
        raise InvalidMetadata(f"{key}: expected text")
    raw = text.strip()
    definition = (definitions or DEFAULT_DEFINITIONS).get(key)
    kind = definition.type if definition is not None else None
    if kind in ("string", "combo"):
        return check_value(key, text, definitions)
    if not raw:
        if kind is None:
            return check_value(key, text, definitions)
        raise InvalidMetadata(f"{key}: type a value")
    lowered = raw.lower()
    if kind == "boolean" or (kind is None and lowered in ("true", "false", "yes", "no")):
        if lowered in ("true", "yes", "on", "1"):
            return True
        if lowered in ("false", "no", "off", "0"):
            return False
        raise InvalidMetadata(f"{key} must be true or false, not {raw!r}")
    if kind is not None and (kind.startswith("vector") or kind == "list"):
        numbers = _numbers(raw)
        value = numbers if numbers is not None else _literal(raw)
        if value is None:
            raise InvalidMetadata(f"{key}: {raw!r} is not a list of numbers (e.g. 1920x1080)")
        return check_value(key, value, definitions)
    if kind in ("integer", "float"):
        value = _literal(raw)
        if not _number(value):
            what = "a whole number" if kind == "integer" else "a number"
            raise InvalidMetadata(f"{key} must be {what}, not {raw!r}")
        return check_value(key, value, definitions)
    if kind == "dict":
        value = _literal(raw)
        if not isinstance(value, dict):
            raise InvalidMetadata(f"{key} must be a JSON object")
        return check_value(key, value, definitions)
    # A custom key: guess as TM4's settings do.
    value = _literal(raw)
    if value is not None and not isinstance(value, str):
        return check_value(key, value, definitions)
    numbers = _numbers(raw)
    if numbers is not None and len(numbers) > 1:
        return check_value(key, numbers, definitions)
    return check_value(key, text, definitions)


def _num_text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value)) if abs(value) < 1e15 else repr(value)
    return str(value)


def format_value(value: Any, kind: str | None = None) -> str:
    """The text the CLI and the hub show, and that ``parse_text`` reads back."""
    if value is None:
        return ""
    kind = kind or guess_type(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if _number(value):
        if kind == "float" and isinstance(value, float):
            return repr(value) if not value.is_integer() else _num_text(value)
        return _num_text(value)
    if isinstance(value, list) and kind.startswith("vector") and all(map(_number, value)):
        return (
            "x".join(_num_text(v) for v in value)
            if len(value) == 2
            else " ".join(_num_text(v) for v in value)
        )
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
