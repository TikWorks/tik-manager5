"""Workflow files in a project, and which one a publish uses.

Workflows live in the project's metadata folder, one file per workflow::

    <metadata root>/workflows/<name>.json          the workflow (hashed, versioned)
    <metadata root>/workflows/<name>.layout.json   optional: where a graph editor
                                                   draws each step; never hashed
    <metadata root>/workflows/_deleted/            deleted workflows, moved here, and
                                                   copies of files saved over unseen

Files are written as :meth:`Workflow.dumps` writes them (sorted keys, two-space
indent, final newline), so they diff cleanly in git and a sync folder.

**Selection.** The ``publish_workflow`` metadata key picks the workflow, with
TM4's metadata inheritance (project > subprojects > task; a category, work or
version sees its task's). Its value is a workflow name for every category, or an
object from category name to workflow name with ``"*"`` for the rest::

    "model_publish"
    {"Model": "model_publish", "Rig": "rig_publish", "*": "default"}

Unset, or ``"default"``, means ``default.json`` when the project has one, else
the built-in default (every validator, then every extractor: the publish before
workflows existed).

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.workflows.model import (
    DEFAULT_NAME,
    Problem,
    Workflow,
    WorkflowError,
    check_structure,
    loads_workflow,
    valid_name,
)

__all__ = [
    "WORKFLOWS_DIR",
    "WORKFLOW_KEY",
    "LAYOUT_SUFFIX",
    "DELETED_DIR",
    "Selection",
    "WorkflowLibrary",
    "select_name",
]

WORKFLOWS_DIR = "workflows"
WORKFLOW_KEY = "publish_workflow"
LAYOUT_SUFFIX = ".layout.json"
DELETED_DIR = "_deleted"


@dataclass(frozen=True)
class Selection:
    """Which workflow a category's publishes use, and why."""

    name: str
    reason: str
    builtin: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "reason": self.reason, "builtin": self.builtin}


def select_name(metadata: Mapping[str, Any] | None, category: str) -> tuple[str, str]:
    """``(workflow name, reason)`` from resolved metadata and the category's name."""
    value = (metadata or {}).get(WORKFLOW_KEY)
    if value is None or value == "":
        return DEFAULT_NAME, f"{WORKFLOW_KEY} is not set"
    if isinstance(value, str):
        return value, f"{WORKFLOW_KEY} is {value!r}"
    if isinstance(value, Mapping):
        if category in value:
            return str(value[category]), f"{WORKFLOW_KEY} names it for {category}"
        folded = {str(k).casefold(): v for k, v in value.items()}
        if category.casefold() in folded:
            return str(folded[category.casefold()]), f"{WORKFLOW_KEY} names it for {category}"
        if "*" in value:
            return str(value["*"]), f"{WORKFLOW_KEY} names it for every other category"
        return DEFAULT_NAME, f"{WORKFLOW_KEY} names no workflow for {category}"
    raise WorkflowError(
        f"{WORKFLOW_KEY} must be a workflow name or an object of category: name, not {value!r}"
    )


class WorkflowLibrary:
    """The workflow files in one folder (``<metadata root>/workflows``)."""

    def __init__(self, directory: Path | str):
        self.directory = Path(directory)

    @classmethod
    def for_metadata_root(cls, metadata_root: Path | str) -> WorkflowLibrary:
        return cls(Path(metadata_root) / WORKFLOWS_DIR)

    def path(self, name: str) -> Path:
        if not valid_name(name):
            raise WorkflowError(f"{name!r} is not a workflow name")
        return self.file_path(name)

    def file_path(self, name: str) -> Path:
        """Where ``<name>.json`` is, without checking the name (for listing a misnamed file)."""
        return self.directory / (f"{name}.json")

    def layout_path(self, name: str) -> Path:
        return self.directory / (f"{name}{LAYOUT_SUFFIX}")

    def names(self) -> list[str]:
        """Workflow file names, sorted. Layout files and dotfiles are left out; a file whose
        name is not a workflow name is listed, so :meth:`read` reports it as invalid."""
        if not self.directory.is_dir():
            return []
        out = []
        for path in self.directory.glob("*.json"):
            if path.name.endswith(LAYOUT_SUFFIX) or path.name.startswith("."):
                continue
            out.append(path.stem)
        return sorted(out)

    def exists(self, name: str) -> bool:
        return valid_name(name) and self.path(name).is_file()

    def read(self, name: str) -> tuple[Workflow | None, list[Problem]]:
        """The workflow in ``<name>.json`` and the problems found reading it and in its
        graph. Plugins are not checked here (see :func:`tik_manager5.workflows.check_workflow`)."""
        if not valid_name(name):
            return None, [
                Problem(
                    "invalid_name",
                    f"{self.file_path(name).name} is not a valid workflow file name: a "
                    "workflow name is lowercase letters, digits, _ and - (rename the file)",
                )
            ]
        path = self.path(name)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None, [Problem("not_found", f"no workflow file {path}")]
        except OSError as exc:
            return None, [Problem("unreadable", f"cannot read {path}: {exc}")]
        except UnicodeDecodeError as exc:
            return None, [Problem("unreadable", f"{path} is not UTF-8 text: {exc}")]
        workflow, problems = loads_workflow(text, str(path))
        if workflow is None:
            return None, problems
        if workflow.name != name:
            problems.append(
                Problem(
                    "name_mismatch",
                    f"the file is {path.name} but the workflow inside is named {workflow.name!r}",
                )
            )
        problems.extend(check_structure(workflow))
        if not any(p.is_error for p in problems) and text != workflow.dumps():
            problems.append(
                Problem(
                    "not_canonical",
                    "not in canonical formatting; `tik workflow format` rewrites it",
                    severity="warning",
                )
            )
        return workflow, problems

    def load(self, name: str) -> Workflow:
        """The workflow ``name``. Raises :class:`WorkflowError` listing its errors."""
        workflow, problems = self.read(name)
        if workflow is None or any(p.is_error for p in problems):
            raise WorkflowError(f"workflow {name!r} cannot be used", problems)
        return workflow

    def write(self, workflow: Workflow, *, overwrite: bool = False) -> Path:
        """Write ``<name>.json`` in canonical form. Refuses to replace a file unless
        ``overwrite``; an invalid graph is refused always."""
        problems = check_structure(workflow)
        if any(p.is_error for p in problems):
            raise WorkflowError(f"workflow {workflow.name!r} is not valid", problems)
        path = self.path(workflow.name)
        if path.exists() and not overwrite:
            raise WorkflowError(f"{path} already exists")
        _write_text(path, workflow.dumps())
        return path

    def read_layout(self, name: str) -> dict[str, Any] | None:
        try:
            data = json.loads(self.layout_path(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def write_layout(self, name: str, layout: Mapping[str, Any]) -> Path:
        path = self.layout_path(name)
        if not valid_name(name):
            raise WorkflowError(f"{name!r} is not a workflow name")
        text = json.dumps(dict(layout), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        _write_text(path, text)
        return path

    def remove(self, name: str) -> Path:
        """Move ``<name>.json`` and its layout into ``_deleted/`` as
        ``<name>-<first 8 of the content hash>`` (``<name>-broken`` for a file with
        errors) and return the workflow's new path. Nothing is ever deleted: it takes the
        place of an older copy of that name, and an older copy that is not the same bytes
        is kept as ``-2``, ``-3``..."""
        moved, moved_layout = self._aside(name)
        # The layout first: one left behind would be the next workflow's of that name.
        if self.layout_path(name).is_file():
            os.replace(self.layout_path(name), moved_layout)
        os.replace(self.path(name), moved)
        return moved

    def keep_copy(self, name: str) -> Path:
        """Copy ``<name>.json`` and its layout to where :meth:`remove` would move them, and
        return the copy's path: for a file about to be saved over by someone who has not
        seen what is in it."""
        copy, copy_layout = self._aside(name)
        for source, target in ((self.path(name), copy), (self.layout_path(name), copy_layout)):
            if source.is_file():
                shutil.copyfile(source, target)
        return copy

    def _aside(self, name: str) -> tuple[Path, Path]:
        """Where in ``_deleted/`` the workflow ``name`` and its layout go, with room made
        there. Raises :class:`WorkflowError` when there is no such workflow."""
        path, layout = self.path(name), self.layout_path(name)
        if not path.is_file():
            raise WorkflowError(f"no workflow file {path}")
        workflow, problems = self.read(name)
        tag = "broken"
        if workflow is not None and not any(p.is_error for p in problems):
            tag = workflow.hash.split(":", 1)[1][:8]
        deleted = WorkflowLibrary(self.directory / DELETED_DIR)
        deleted.directory.mkdir(parents=True, exist_ok=True)
        stem = f"{name}-{tag}"
        moved, moved_layout = deleted.file_path(stem), deleted.layout_path(stem)
        old = (_bytes(moved), _bytes(moved_layout))
        if old != (None, None) and old != (_bytes(path), _bytes(layout)):
            deleted._make_room(stem)
        return moved, moved_layout

    def _make_room(self, stem: str) -> None:
        """Rename the copy ``stem`` and its layout to the first free ``stem-<n>``."""
        n = 2
        while self.file_path(f"{stem}-{n}").exists() or self.layout_path(f"{stem}-{n}").exists():
            n += 1
        for where in (self.file_path, self.layout_path):
            if where(stem).is_file():
                os.replace(where(stem), where(f"{stem}-{n}"))

    def select(self, metadata: Mapping[str, Any] | None, category: str) -> Selection:
        """Which workflow ``category`` uses under ``metadata``. ``builtin`` means the
        engine's default (no ``default.json`` here)."""
        name, reason = select_name(metadata, category)
        if name == DEFAULT_NAME and not self.exists(DEFAULT_NAME):
            return Selection(DEFAULT_NAME, reason, builtin=True)
        if not self.exists(name):
            where = self.path(name) if valid_name(name) else name
            raise WorkflowError(
                f"workflow {name!r} is selected ({reason}) but {where} does not exist"
            )
        return Selection(name, reason)


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
