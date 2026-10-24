"""Where a new project goes, and whether it can go there (the hub's New Project).

A new project is a folder ``<parent>/<name made safe>`` holding ``.tik``. TM4's New
Project names the folder after the project, so TM5 does too; the record keeps the name as
typed and only the folder name goes through ``sanitize_component``.

``check_new_project`` never touches the disk beyond looking. Every refusal is a sentence a
person can act on, with a stable ``code`` for programs.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.core import metadata as md
from tik_manager5.engine.errors import InvalidName
from tik_manager5.engine.naming import sanitize_component

__all__ = [
    "NewProjectCheck",
    "check_adopt_folder",
    "check_new_project",
    "unsafe_project_folder",
    "parse_project_metadata",
    "is_tm4_project",
    "is_tm5_project",
    "METADATA_DIR",
]

METADATA_DIR = ".tik"


@dataclass(frozen=True)
class NewProjectCheck:
    """The outcome of ``check_new_project``.

    ``code`` is one of: ``empty_name``, ``invalid_name``, ``no_parent``,
    ``parent_not_absolute``, ``parent_missing``, ``parent_not_folder``, ``not_folder``,
    ``already_project``, ``tm4_project``, ``not_empty``, and for a folder made a project
    (``check_adopt_folder``, TM5-158) ``folder_missing``, ``drive_root``, ``home_folder``,
    ``inside_project``; None when the project can be made.
    """

    name: str
    folder_name: str | None
    project_root: str | None
    code: str | None = None
    problem: str | None = None

    @property
    def ok(self) -> bool:
        return self.code is None

    @property
    def renamed(self) -> bool:
        """The folder name differs from the typed name (characters a folder cannot hold)."""
        return self.folder_name is not None and self.folder_name != self.name

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "name": self.name,
            "folder_name": self.folder_name,
            "project_root": self.project_root,
            "renamed": self.renamed,
            "code": self.code,
            "problem": self.problem,
        }


def is_tm4_project(folder: str | os.PathLike[str]) -> bool:
    """A Tik Manager 4 project: ``tikDatabase/project_structure.json`` is there."""
    return (Path(folder) / "tikDatabase" / "project_structure.json").is_file()


# The folders a project's store keeps under ``.tik`` (see ``store.fs.store``). A ``.tik``
# holding none of them is not a project: a ``~/.tik/run`` left by sidecars before TM5's
# runtime folder moved to the user's cache folder must not make the home folder one.
_STORE_DIRS = ("records", "events", "claims", "pointers")


def is_tm5_project(folder: str | os.PathLike[str]) -> bool:
    """Whether ``folder`` holds a TM5 project: its ``.tik`` keeps a store."""
    meta = Path(folder) / METADATA_DIR
    try:
        # One stat for the usual level with no ``.tik`` at all, not one per store folder.
        if not meta.is_dir():
            return False
        return any((meta / name).is_dir() for name in _STORE_DIRS)
    except OSError:
        return False


def _inside_project(folder: Path) -> Path | None:
    """The TM5 project above ``folder`` (not ``folder`` itself), if any."""
    for above in folder.parents:
        if is_tm5_project(above):
            return above
    return None


def unsafe_project_folder(folder: str | os.PathLike[str]) -> tuple[str, str] | None:
    """``(code, problem)`` when ``folder`` must never become a project (TM5-158): a drive
    or filesystem root, the user's home folder, or a folder inside another project."""
    path = Path(os.path.abspath(str(folder)))
    if path.parent == path:  # "/", "C:\\", a share's root
        return "drive_root", f"{path} is a whole drive. Make a project in a folder on it."
    try:
        home = Path(os.path.abspath(os.path.expanduser("~")))
    except (KeyError, RuntimeError):  # no home folder known
        home = None
    if home is not None and os.path.normcase(str(path)) == os.path.normcase(str(home)):
        return "home_folder", f"{path} is your home folder. Make a project in a folder in it."
    above = _inside_project(path)
    if above is not None:
        return (
            "inside_project",
            f"{path} is inside the project {above}. A project cannot hold another one.",
        )
    return None


def check_adopt_folder(folder: str | os.PathLike[str] | None, name: str | None) -> NewProjectCheck:
    """Whether an existing folder can become a project called ``name`` (the hub's "Make
    This Folder a Project", TM5-158): its files stay where they are and ``.tik`` is added.
    Refused for a drive root, the home folder, a folder inside another project, and a
    folder that already is a TM5 or TM4 project."""
    name = (name or "").strip()
    text = str(folder or "").strip().strip('"')
    root = Path(text) if text else None
    root_text = None if root is None else str(root)
    folder_name = root.name if root is not None else None

    def refuse(code: str, problem: str) -> NewProjectCheck:
        return NewProjectCheck(name, folder_name, root_text, code, problem)

    if not name:
        return refuse("empty_name", "Enter a project name.")
    if root is None:
        return refuse("no_parent", "Choose the folder to make a project.")
    if not root.is_absolute():
        return refuse("parent_not_absolute", f"“{text}” is not a full path.")
    if not root.is_dir():
        return refuse("folder_missing", f"The folder {text} does not exist.")
    unsafe = unsafe_project_folder(root)
    if unsafe is not None:
        return refuse(*unsafe)
    if is_tm5_project(root):
        return refuse("already_project", f"{root} is already a Tik Manager project. Open it.")
    if is_tm4_project(root):
        return refuse(
            "tm4_project",
            f"{root} is a Tik Manager 4 project. Bring it in with Import TM4 Project.",
        )
    return NewProjectCheck(name, folder_name, root_text)


def check_new_project(parent: str | os.PathLike[str] | None, name: str | None) -> NewProjectCheck:
    """Whether a project called ``name`` can be made in ``parent``, and the folder it gets."""
    name = (name or "").strip()
    parent_text = str(parent or "").strip().strip('"')
    folder_name: str | None = None
    if name:
        try:
            folder_name = sanitize_component(name)
        except InvalidName:
            folder_name = None
    root: Path | None = None
    if folder_name and parent_text and Path(parent_text).is_absolute():
        root = Path(parent_text) / folder_name
    root_text = None if root is None else str(root)

    def refuse(code: str, problem: str) -> NewProjectCheck:
        return NewProjectCheck(name, folder_name, root_text, code, problem)

    if not name:
        return refuse("empty_name", "Enter a project name.")
    if folder_name is None:
        return refuse("invalid_name", f"“{name}” cannot be used as a folder name.")
    if not parent_text:
        return refuse("no_parent", "Choose the folder the project goes in.")
    parent_path = Path(parent_text)
    if not parent_path.is_absolute():
        return refuse(
            "parent_not_absolute",
            f"“{parent_text}” is not a full path. Choose the folder with Browse….",
        )
    if not parent_path.exists():
        return refuse("parent_missing", f"The folder {parent_text} does not exist.")
    if not parent_path.is_dir():
        return refuse("parent_not_folder", f"{parent_text} is a file, not a folder.")
    assert root is not None
    unsafe = unsafe_project_folder(root)
    if unsafe is not None and unsafe[0] == "inside_project":
        return refuse(*unsafe)
    if root.exists():
        if not root.is_dir():
            return refuse("not_folder", f"{root} is a file. Pick another project name.")
        if is_tm5_project(root):
            return refuse(
                "already_project",
                f"{root} is already a Tik Manager project. Open it instead, or pick another name.",
            )
        if is_tm4_project(root):
            return refuse(
                "tm4_project",
                f"{root} is a Tik Manager 4 project. Bring it in with Import TM4 Project.",
            )
        if any(root.iterdir()):
            return refuse(
                "not_empty",
                f"{root} already exists and is not empty. Pick another name, or empty the folder.",
            )
    return NewProjectCheck(name, folder_name, root_text)


def parse_project_metadata(texts: Mapping[str, Any] | None) -> dict[str, Any]:
    """Typed text per key (``fps: "25"``, ``resolution: "1920x1080"``) -> typed values,
    by TM4's definitions. Empty texts are left out. Raises ``InvalidMetadata`` naming the
    key, before anything is written."""
    out: dict[str, Any] = {}
    for key, text in (texts or {}).items():
        if text is None or (isinstance(text, str) and not text.strip()):
            continue
        if isinstance(text, str):
            out[key] = md.parse_text(key, text)
        else:
            out[key] = md.check_value(key, text)
    return out
