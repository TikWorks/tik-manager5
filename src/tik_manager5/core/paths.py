"""Project roots per OS: the same folder seen as ``P:/Projects``, ``\\\\server\\projects``,
``/mnt/projects`` or ``/Volumes/projects`` (decision 0014, item 9).

TM4 stored absolute paths and had no idea that ``P:/Projects/show`` on one machine is
``/mnt/projects/show`` on another, so scenes opened on another OS lost their references
and a remounted project stopped being recognised. Here a :class:`RootMap` lists every
alias of the root per OS (the ``paths`` settings section), and:

- :meth:`RootMap.localize` turns a path written under any alias into this machine's;
- :meth:`RootMap.relative` finds a path under a project root wherever either is mounted,
  so the engine still knows the open scene after a remount or a drive-letter change.

Comparisons ignore case and slash direction for Windows-style paths (a drive letter or a
UNC share), since Windows does. Pure: nothing here touches the disk except the
``exists`` check that picks this machine's root.
"""

from __future__ import annotations

import os
import platform
import re
from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = ["SYSTEMS", "RootMap", "current_system", "norm", "split_aliases"]

#: The keys of the ``paths`` settings section, as ``platform.system()`` names them.
SYSTEMS = ("windows", "linux", "darwin")

_WINDOWS_STYLE = re.compile(r"^(?:[A-Za-z]:|//)")


def current_system() -> str:
    name = platform.system().lower()
    return name if name in SYSTEMS else "linux"


def norm(path: str | os.PathLike[str]) -> str:
    """Forward slashes, no trailing slash (``C:/`` and ``/`` stay roots)."""
    text = os.fspath(path).replace("\\", "/")
    if len(text) > 1 and text.endswith("/") and not re.match(r"^[A-Za-z]:/$", text):
        text = text.rstrip("/") or "/"
    return text


def _key(path: str) -> str:
    """What two paths compare by: case-folded when Windows-style."""
    return path.lower() if _WINDOWS_STYLE.match(path) else path


def split_aliases(value: object) -> list[str]:
    """A setting's aliases: a list, or text separated by ``;`` or new lines."""
    if isinstance(value, str):
        parts: Iterable[object] = re.split(r"[;\n]", value)
    elif isinstance(value, (list, tuple)):
        parts = value
    else:
        return []
    out: list[str] = []
    for part in parts:
        text = norm(str(part).strip()) if str(part).strip() else ""
        if text and text not in out:
            out.append(text)
    return out


def _realpath(path: str | os.PathLike[str]) -> str:
    """``os.path.realpath`` that never raises. On Windows, Python 3.9's raises for a network
    path it cannot reach (WinError 53, fixed in 3.10); such a path has no links to resolve."""
    try:
        return os.path.realpath(path)
    except OSError:
        return os.fspath(path)


class RootMap:
    """Every alias of the root, per OS; ``local`` is the one this machine uses."""

    def __init__(
        self,
        roots: Mapping[str, Sequence[str] | str] | None = None,
        system: str | None = None,
        override: str | None = None,
        exists: Callable[[str], bool] = os.path.isdir,
    ):
        self.system = system or current_system()
        self.roots = {s: split_aliases((roots or {}).get(s)) for s in SYSTEMS}
        self.override = norm(override) if override else None
        self._exists = exists

    @property
    def aliases(self) -> list[str]:
        """Every alias of every OS, longest first (so ``/mnt/p/x`` beats ``/mnt/p``)."""
        seen: list[str] = []
        for system in SYSTEMS:
            seen += [a for a in self.roots[system] if a not in seen]
        if self.override and self.override not in seen:
            seen.append(self.override)
        return sorted(seen, key=len, reverse=True)

    @property
    def local(self) -> str | None:
        """This machine's root: the override, else the first alias of this OS that
        exists, else the first one listed."""
        if self.override:
            return self.override
        mine = self.roots.get(self.system) or []
        for alias in mine:
            if self._exists(alias):
                return alias
        return mine[0] if mine else None

    def __bool__(self) -> bool:
        return bool(self.aliases)

    def split(self, path: str | os.PathLike[str]) -> tuple[str, str] | None:
        """``(alias, rest)`` when ``path`` sits under an alias; ``rest`` has no leading
        slash. None otherwise."""
        text = norm(path)
        key = _key(text)
        for alias in self.aliases:
            akey = _key(alias)
            if key == akey:
                return alias, ""
            if key.startswith(akey.rstrip("/") + "/"):
                return alias, text[len(alias.rstrip("/")) + 1 :]
        return None

    def localize(self, path: str | os.PathLike[str]) -> str:
        """``path`` under this machine's root when it was written under any alias; else
        ``path`` unchanged (slashes normalised)."""
        found = self.split(path)
        local = self.local
        if found is None or local is None:
            return norm(path)
        rest = found[1]
        return local.rstrip("/") + ("/" + rest if rest else "")

    def relative(
        self, path: str | os.PathLike[str], project_root: str | os.PathLike[str]
    ) -> str | None:
        """``path`` relative to ``project_root`` (POSIX), wherever either is mounted:
        directly, after resolving links, or through the aliases. None when outside."""
        candidates = [(norm(path), norm(project_root))]
        real = (norm(_realpath(path)), norm(_realpath(project_root)))
        if real not in candidates:
            candidates.append(real)
        for candidate, root in list(candidates):
            in_path, in_root = self.split(candidate), self.split(root)
            if in_path is not None and in_root is not None:
                candidates.append((in_path[1], in_root[1]))
        for candidate, root in candidates:
            ckey, rkey = _key(candidate), _key(root)
            if not rkey:
                if ckey and not ckey.startswith("/") and not _WINDOWS_STYLE.match(ckey):
                    return candidate
                continue
            if ckey.startswith(rkey.rstrip("/") + "/"):
                return candidate[len(root.rstrip("/")) + 1 :]
        return None
