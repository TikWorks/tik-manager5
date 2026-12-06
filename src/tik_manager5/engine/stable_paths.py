"""LIVE and PROMOTED folders: stable paths on disk for the live and promoted publish
versions (TM5-114, TM4's "active" branching).

TM5's live and promoted publish versions are pointers in the store. Programs that only
know file paths (a Maya reference, a Houdini file node, a render farm) need a path that
does not change when the pointer moves. With the project setting
``publish.stable_paths`` set to ``live`` (or ``live_promoted``), every move of the
pointer rewrites ``<publish folder>/LIVE`` (and ``PROMOTED``) from the immutable
``v<NNN>`` package it names:

* a USD file gets a small ``.usda`` stub that sublayers the versioned file, so nothing is
  copied and a USD reader follows it;
* any other file is a hard link to the versioned one where the file system allows it,
  else a symbolic link, else (and only then) a copy;
* a bundle folder is rebuilt the same way, file by file;
* ``stable.json`` says which publish version the folder holds and how each file got
  there.

Better than TM4: TM4 copied every file into LIVE and its "Passive" mode still copied
(it tested the setting's string for truth). Here the setting is an enum checked strictly,
the versioned package is never touched, and a failure to refresh (a file held open on
Windows) is reported and never fails the publish: the pointer is the truth and the next
move tries again.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine.protect import remove_tree

__all__ = [
    "BRANCH_FOLDERS",
    "MODES",
    "STABLE_FILE",
    "USD_EXTENSIONS",
    "branches_for",
    "read_stable",
    "remove_stable_folder",
    "stable_name",
    "tm4_name",
    "write_stable_folder",
]

LOG = logging.getLogger(__name__)

#: ``publish.stable_paths`` values.
MODES = ("none", "live", "live_promoted")
#: The folder each branch writes next to the ``v<NNN>`` packages.
BRANCH_FOLDERS = {"live": "LIVE", "promoted": "PROMOTED"}
#: What a stable folder holds, written last.
STABLE_FILE = "stable.json"
USD_EXTENSIONS = (".usd", ".usda", ".usdc", ".usdz")

_VERSION_TOKEN = re.compile(r"[._-]v\d{3,}(?=[._-]|$)", re.IGNORECASE)


def branches_for(mode: Any) -> tuple[str, ...]:
    """The branches ``mode`` keeps on disk; an unknown value keeps none."""
    return {"live": ("live",), "live_promoted": ("live", "promoted")}.get(str(mode), ())


def stable_name(name: str) -> str:
    """A versioned file's name without its version token: ``hero_v003.abc`` -> ``hero.abc``."""
    stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
    return _VERSION_TOKEN.sub("", stem) + dot + ext


def _usd_stub(source: Path, stub: Path) -> None:
    # The stub's folder is swapped in beside the packages: the relative path still holds.
    rel = os.path.relpath(source, stub.parent).replace("\\", "/")
    stub.write_text(f"#usda 1.0\n(\n    subLayers = [@{rel}@]\n)\n", encoding="utf-8")


def _link(source: Path, target: Path) -> str:
    """Put ``source`` at ``target``: a hard link, else a symbolic link, else a copy.
    Never writes through an existing ``target`` (it may be a hard link into a package)."""
    try:  # each of the three refuses an existing target itself: no stat first
        os.link(source, target)
        return "hardlink"
    except FileExistsError:
        raise
    except OSError:
        pass
    try:
        os.symlink(os.path.relpath(source, target.parent), target)
        return "symlink"
    except FileExistsError:
        raise
    except (OSError, NotImplementedError):
        pass
    with open(source, "rb") as src, open(target, "xb") as dst:
        shutil.copyfileobj(src, dst)
    shutil.copystat(source, target)
    return "copy"


def _link_tree(source: Path, target: Path) -> str:
    """Rebuild ``source`` at ``target`` file by file, as ``rglob`` walks it: a symlinked
    folder becomes an empty folder, broken links and special files are left out and an
    unreadable folder is left empty. The listing gives each entry's type, so a file costs
    one link and a folder one mkdir (a NAS pays for every stat)."""
    target.mkdir()
    used = set()
    pending = [(os.fspath(source), target)]
    while pending:
        src, dst = pending.pop()
        try:
            scan = os.scandir(src)
        except PermissionError:
            continue
        with scan:
            entries = sorted(scan, key=lambda entry: entry.name)
        for entry in entries:
            dest = dst / entry.name
            if entry.is_dir():
                dest.mkdir(exist_ok=True)
                if not entry.is_symlink():
                    pending.append((entry.path, dest))
            elif entry.is_file():
                used.add(_link(Path(entry.path), dest))
    for way in ("copy", "symlink", "hardlink"):  # the weakest way any file got there
        if way in used:
            return way
    return "hardlink"


def _unique_name(name: str, role: str, used: set[str]) -> str:
    """``name``, or ``<stem>_<role><ext>`` (then ``_2``, ``_3``...) when another element
    already took it: two elements must never share a file in the stable folder."""
    if name.casefold() not in used:
        return name
    stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
    base = f"{stem}_{re.sub(r'[^A-Za-z0-9_-]', '_', role) or 'element'}"
    candidate, count = base + dot + ext, 1
    while candidate.casefold() in used:
        count += 1
        candidate = f"{base}_{count}{dot}{ext}"
    return candidate


def tm4_name(role: str, publish_name: str, source: Path, usd: bool) -> str:
    """The name TM4's active branching gave an element in LIVE / PROMOTED:
    ``<ROLE>_<publish name>`` with ``.usda`` for USD, else the versioned file's extension
    (``USD_hero.usda``, ``ALEMBIC_hero.abc``). Scenes made with TM4 reference these."""
    return f"{role.upper()}_{publish_name}" + (".usda" if usd else source.suffix)


def write_stable_folder(
    publish_dir: Path,
    branch: str,
    record: Record,
    abs_path,
    publish_name: str = "",
    tm4_names: bool = False,
) -> dict[str, Any]:
    """(Re)write ``publish_dir/LIVE`` (or ``PROMOTED``) for publish version ``record``.

    ``tm4_names`` names the files as TM4 did (``tm4_name``), for a publish imported from
    TM4, so the paths its scenes already reference keep working.

    ``abs_path`` maps a record's project-relative element path to an absolute one. The
    new folder is built beside the old one and swapped in, so a reader sees the old or
    the new version, never half of each; a failed swap puts the old folder back. Returns
    what ``stable.json`` says."""
    folder = publish_dir / BRANCH_FOLDERS[branch]
    staging = publish_dir / f".{folder.name}.{new_id()}"
    staging.mkdir(parents=True)
    old = None
    try:
        elements = {}
        used: set[str] = {STABLE_FILE}
        for element in record.body.get("elements") or ():
            if not isinstance(element, Mapping):
                continue
            source = Path(abs_path(element["path"]))
            role = str(element.get("role", ""))
            name = stable_name(source.name)
            usd = source.is_file() and source.suffix.lower() in USD_EXTENSIONS
            if tm4_names and role and publish_name:
                name = tm4_name(role, publish_name, source, usd)
            elif usd:
                name = name.rsplit(".", 1)[0] + (".usda" if source.suffix == ".usda" else ".usd")
            name = _unique_name(name, role, used)
            used.add(name.casefold())
            if usd:
                _usd_stub(source, staging / name)
                via = "usd_sublayer"
            elif source.is_dir():
                via = _link_tree(source, staging / name)
            else:
                via = _link(source, staging / name)
            elements[role] = {
                "path": name,
                "source": element["path"],
                "via": via,
            }
        info = {
            "branch": branch,
            "publish_name": publish_name,
            "publish_version_id": record.id,
            "number": int(record.body.get("number", 0)),
            "entry": record.body.get("entry", ""),
            "elements": elements,
        }
        (staging / STABLE_FILE).write_text(json.dumps(info, indent=2), encoding="utf-8")
        if folder.exists():
            old = publish_dir / f".{folder.name}.old.{new_id()}"
            os.replace(folder, old)
        os.replace(staging, folder)
    except BaseException:
        _quiet_remove(staging)
        if old is not None and not os.path.lexists(folder):
            try:
                os.replace(old, folder)  # put the previous folder back
            except OSError:
                LOG.warning("could not restore %s from %s", folder, old)
        raise
    if old is not None:
        _quiet_remove(old)
    return info


def remove_stable_folder(publish_dir: Path, branch: str) -> bool:
    """Remove a stable folder this module wrote (it holds ``stable.json``); True if it did.
    A folder of that name without ``stable.json`` is someone else's and is left alone."""
    folder = publish_dir / BRANCH_FOLDERS[branch]
    if not (folder / STABLE_FILE).is_file():
        return False
    remove_tree(folder)
    return True


def _quiet_remove(folder: Path) -> None:
    try:
        remove_tree(folder)
    except OSError:
        pass


def read_stable(publish_dir: Path, branch: str) -> dict[str, Any] | None:
    """What ``stable.json`` of a branch folder says, or None."""
    try:
        data = json.loads((publish_dir / BRANCH_FOLDERS[branch] / STABLE_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
