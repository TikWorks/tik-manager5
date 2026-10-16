"""Path components and work-file paths.

Every name that reaches the disk goes through ``sanitize_component`` first so a
project written on Linux or macOS opens on Windows, and so two names that only
differ in case or Unicode normalization never land on the same file. Record
bodies keep the name the user typed; only paths are sanitized.

All generated paths are POSIX-style and relative to the project root.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from tik_manager5.engine.errors import InvalidName

__all__ = [
    "MAX_COMPONENT_LENGTH",
    "RESERVED_NAMES",
    "ILLEGAL_CHARS",
    "sanitize_component",
    "check_name",
    "collision_key",
    "find_collision",
    "normalize_extension",
    "construct_work_name",
    "work_version_file_name",
    "work_dir_component",
    "work_file_path",
    "thumbnail_path",
    "publish_dir",
    "publish_version_dir",
    "PREVIEW_DIR",
    "PUBLISH_DIR",
    "THUMBNAIL_DIR",
    "preview_dir",
]

#: Longest path component we generate, in characters. NTFS allows 255 UTF-16
#: units, but deep VFX trees hit the 260 character MAX_PATH long before that.
MAX_COMPONENT_LENGTH = 100

#: Characters Windows refuses in a file name.
ILLEGAL_CHARS = frozenset('<>:"/\\|?*')

#: Device names Windows reserves, with or without an extension. Superscript
#: digits are reserved too (``COM¹``).
RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{d}" for d in "123456789¹²³"}
    | {f"LPT{d}" for d in "123456789¹²³"}
)

#: Directory inside a DCC folder that holds the publishes of its works (TM4's layout).
PUBLISH_DIR = "publish"
#: Directory inside a DCC folder that holds work version thumbnails.
PREVIEW_DIR = "previews"
THUMBNAIL_DIR = "thumbnails"

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_component(name: str, *, max_length: int = MAX_COMPONENT_LENGTH) -> str:
    """Return ``name`` as a path component that is legal on Windows, macOS and Linux.

    Rules, in order: NFC normalization; illegal characters ``<>:"/\\|?*`` and
    control characters become ``_``; leading whitespace and trailing dots and
    spaces are stripped; the result is truncated to ``max_length``; a Windows
    reserved device name (``CON``, ``com1.txt``, ...) gets ``_`` appended to its
    stem. Case is preserved; use ``collision_key`` to compare names.

    Raises ``InvalidName`` if nothing usable is left (``""``, ``"."``, ``".."``).
    """
    if not isinstance(name, str):
        raise InvalidName(f"name must be a string, got {type(name).__name__}")
    text = unicodedata.normalize("NFC", name)
    text = "".join("_" if ch in ILLEGAL_CHARS else ch for ch in text)
    text = _CONTROL.sub("_", text)
    text = text.lstrip().rstrip(". ")
    if len(text) > max_length:
        text = text[:max_length].rstrip(". ")
    if not text:
        raise InvalidName(f"{name!r} is empty once made safe for the filesystem")
    stem, dot, rest = text.partition(".")
    if stem.rstrip(" ").upper() in RESERVED_NAMES:
        text = stem.rstrip(" ") + "_" + dot + rest
        if len(text) > max_length:
            # Only reachable with a tiny max_length; keep the reserved-name fix.
            text = text[:max_length]
    return text


def check_name(name: object, what: str = "name") -> str:
    """Refuse a typed subproject, task or category name that would not survive as a folder.

    Stricter than ``sanitize_component``, which repairs names (the TM4 importer needs
    that): a name typed now must be non-empty, must not start or end with whitespace,
    must not end with a dot and must not hold ``<>:"/\\|?*`` or control characters.
    Returns the name unchanged. Raises ``InvalidName`` with a sentence a person can act on.
    """
    if not isinstance(name, str) or not name.strip():
        raise InvalidName(f"{what} must not be empty")
    if name != name.strip():
        raise InvalidName(f"{what} {name!r} must not start or end with a space")
    bad = sorted({ch for ch in name if ch in ILLEGAL_CHARS})
    if bad:
        raise InvalidName(f"{what} {name!r} cannot contain {' '.join(bad)}")
    if _CONTROL.search(name):
        raise InvalidName(f"{what} {name!r} cannot contain control characters")
    if name.endswith("."):
        raise InvalidName(f"{what} {name!r} must not end with a dot")
    sanitize_component(name)
    return name


def collision_key(name: str) -> str:
    """The key two names collide on: sanitized, NFC, casefolded.

    macOS (APFS/HFS+ default) and Windows are case-insensitive, so ``Hero`` and
    ``hero`` are the same directory there even when Linux keeps them apart.
    """
    return unicodedata.normalize("NFC", sanitize_component(name).casefold())


def find_collision(name: str, existing: Iterable[str]) -> str | None:
    """Return the first name in ``existing`` that lands on the same path as ``name``."""
    key = collision_key(name)
    for other in existing:
        try:
            if collision_key(other) == key:
                return other
        except InvalidName:
            continue
    return None


def normalize_extension(file_format: str) -> str:
    """``"ma"`` or ``".ma"`` -> ``".ma"``. Extensions are sanitized like names."""
    ext = file_format.strip().lstrip(".")
    if not ext:
        raise InvalidName("file format is empty")
    return "." + sanitize_component(ext)


def construct_work_name(task_name: str, category_name: str, name: str = "") -> str:
    """TM4's work name: ``<task>_<category>_<name>`` (``<task>_<category>`` when ``name`` is empty).

    The name the artist types becomes part of it; what TM4 shows and writes to
    disk is this constructed name.
    """
    parts = [task_name, category_name]
    if name:
        parts.append(name)
    return "_".join(parts)


def work_version_file_name(work_name: str, number: int, file_format: str | None) -> str:
    """``<work name>_v<NNN><ext>``; ``<work name>_v<NNN>`` for a folder work version
    (``file_format`` None, TM5-107)."""
    if number < 1:
        raise ValueError("work version numbers start at 1")
    ext = "" if file_format is None else normalize_extension(file_format)
    return f"{sanitize_component(work_name)}_v{number:03d}{ext}"


def _category_parts(
    subproject_names: Sequence[str], task_name: str, category_name: str
) -> list[str]:
    return [sanitize_component(n) for n in (*subproject_names, task_name, category_name)]


def work_dir_component(work_name: str) -> str:
    """The work's folder under its DCC folder. ``publish``, ``thumbnails`` and
    ``previews`` are taken."""
    part = sanitize_component(work_name)
    if part.casefold() in (PUBLISH_DIR, THUMBNAIL_DIR, PREVIEW_DIR):
        raise InvalidName(f"{work_name!r} cannot be a work name: that folder is reserved")
    return part


def work_file_path(
    subproject_names: Sequence[str],
    task_name: str,
    category_name: str,
    dcc: str,
    work_name: str,
    number: int,
    file_format: str | None,
) -> str:
    """``<subprojects...>/<task>/<category>/<dcc>/<work>/<work>_v<NNN>.<ext>`` (TM4's layout),
    relative to the project root; no extension for a folder (``file_format`` None)."""
    parts = _category_parts(subproject_names, task_name, category_name)
    parts.append(sanitize_component(dcc))
    parts.append(work_dir_component(work_name))
    parts.append(work_version_file_name(work_name, number, file_format))
    return "/".join(parts)


def thumbnail_path(
    subproject_names: Sequence[str],
    task_name: str,
    category_name: str,
    dcc: str,
    work_name: str,
    number: int,
    extension: str = ".jpg",
) -> str:
    """``<subprojects...>/<task>/<category>/<dcc>/thumbnails/<work>_v<NNN>_thumbnail.jpg``."""
    if number < 1:
        raise ValueError("work version numbers start at 1")
    parts = _category_parts(subproject_names, task_name, category_name)
    parts.append(sanitize_component(dcc))
    parts.append(THUMBNAIL_DIR)
    stem = f"{sanitize_component(work_name)}_v{number:03d}_thumbnail"
    parts.append(stem + normalize_extension(extension))
    return "/".join(parts)


def preview_dir(
    subproject_names: Sequence[str],
    task_name: str,
    category_name: str,
    dcc: str,
    work_name: str,
    number: int,
) -> str:
    """``<subprojects...>/<task>/<category>/<dcc>/previews/<work>_v<NNN>``: a work version's
    previews (TM5-152), one folder per Create Preview inside it."""
    if number < 1:
        raise ValueError("work version numbers start at 1")
    parts = _category_parts(subproject_names, task_name, category_name)
    parts.append(sanitize_component(dcc))
    parts.append(PREVIEW_DIR)
    parts.append(f"{sanitize_component(work_name)}_v{number:03d}")
    return "/".join(parts)


def publish_dir(
    subproject_names: Sequence[str],
    task_name: str,
    category_name: str,
    dcc: str,
    work_name: str,
) -> str:
    """TM4's publish folder of a work: ``<subprojects>/<task>/<category>/<dcc>/publish/<work>``."""
    parts = _category_parts(subproject_names, task_name, category_name)
    parts.extend([sanitize_component(dcc), PUBLISH_DIR, sanitize_component(work_name)])
    return "/".join(parts)


def publish_version_dir(
    subproject_names: Sequence[str],
    task_name: str,
    category_name: str,
    dcc: str,
    work_name: str,
    number: int,
) -> str:
    """``<publish folder>/v<NNN>``: one publish version's package, relative to the project root."""
    if number < 1:
        raise ValueError("publish version numbers start at 1")
    base = publish_dir(subproject_names, task_name, category_name, dcc, work_name)
    return f"{base}/v{number:03d}"
