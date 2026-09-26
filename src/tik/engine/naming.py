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

from tik.engine.errors import InvalidName

__all__ = [
    "MAX_COMPONENT_LENGTH",
    "RESERVED_NAMES",
    "ILLEGAL_CHARS",
    "sanitize_component",
    "collision_key",
    "find_collision",
    "normalize_extension",
    "version_file_name",
    "work_file_path",
    "thumbnail_path",
    "publish_dir",
    "PUBLISH_DIR",
    "THUMBNAIL_DIR",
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

#: Directory beside the DCC folders that holds publish packages.
PUBLISH_DIR = "publish"
#: Directory inside a DCC folder that holds version thumbnails.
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


def version_file_name(work_name: str, number: int, file_format: str) -> str:
    """``<work name>_v<NNN><ext>``."""
    if number < 1:
        raise ValueError("version numbers start at 1")
    return f"{sanitize_component(work_name)}_v{number:03d}{normalize_extension(file_format)}"


def _task_parts(folder_names: Sequence[str], task_name: str, step: str) -> list[str]:
    return [sanitize_component(n) for n in (*folder_names, task_name, step)]


def _dcc_component(dcc: str) -> str:
    part = sanitize_component(dcc)
    if part.casefold() == PUBLISH_DIR:
        raise InvalidName(f"{dcc!r} cannot be a DCC folder: it is the publish folder name")
    return part


def work_file_path(
    folder_names: Sequence[str],
    task_name: str,
    step: str,
    dcc: str,
    work_name: str,
    number: int,
    file_format: str,
) -> str:
    """``<folders...>/<task>/<step>/<dcc>/<work>_v<NNN>.<ext>``, relative to the project root."""
    parts = _task_parts(folder_names, task_name, step)
    parts.append(_dcc_component(dcc))
    parts.append(version_file_name(work_name, number, file_format))
    return "/".join(parts)


def thumbnail_path(
    folder_names: Sequence[str],
    task_name: str,
    step: str,
    dcc: str,
    work_name: str,
    number: int,
    extension: str = ".jpg",
) -> str:
    """``<folders...>/<task>/<step>/<dcc>/thumbnails/<work>_v<NNN>.jpg``."""
    parts = _task_parts(folder_names, task_name, step)
    parts.append(_dcc_component(dcc))
    parts.append(THUMBNAIL_DIR)
    parts.append(version_file_name(work_name, number, extension))
    return "/".join(parts)


def publish_dir(
    folder_names: Sequence[str],
    task_name: str,
    step: str,
    product_name: str,
    number: int,
) -> str:
    """``<folders...>/<task>/<step>/publish/<product>/v<NNN>``, relative to the project root."""
    if number < 1:
        raise ValueError("publish numbers start at 1")
    parts = _task_parts(folder_names, task_name, step)
    parts.extend([PUBLISH_DIR, sanitize_component(product_name), f"v{number:03d}"])
    return "/".join(parts)
