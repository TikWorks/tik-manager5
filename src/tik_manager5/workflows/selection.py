"""Choosing which workflow publishes use, and finding who uses one.

The choice is the ``publish_workflow`` metadata of a project, subproject or task
(:mod:`tik_manager5.workflows.library` reads it). ``tik workflow select`` and the hub both
write it here. It works on an open engine, so ``tik_manager5.workflows`` does not import it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from tik_manager5.core import metadata as md
from tik_manager5.engine.errors import PermissionDenied, WrongKind
from tik_manager5.workflows.library import WORKFLOW_KEY

__all__ = ["select_workflow", "workflow_users"]


def select_workflow(
    engine: Any, record_id: str, name: str | None, categories: Sequence[str] = ()
) -> Any:
    """Make a project, subproject or task publish with the workflow ``name``: in
    ``categories``, or in every category when none is given. None removes the record's own
    choice, for those categories or altogether; what it inherits is not touched.

    Returns the value the record itself now holds, None when it has none. Whether the
    workflow exists is the caller's to check. Raises ``WrongKind`` for any other record.
    """
    record = engine.get(record_id)
    if record.kind not in md.METADATA_KINDS:
        raise WrongKind(
            "a workflow is selected on the project, a subproject or a task; for one "
            "category, select it there for that category's name"
        )
    # The record's own value, or else the one it inherits.
    item = engine.metadata(record.id).item(WORKFLOW_KEY)
    if name is None:
        return _remove(engine, record.id, item, categories)
    value: Any = name
    if categories:
        # The key resolves nearest-wins as a whole, so the other categories must keep what
        # they had.
        value = _mapping(item.value if item is not None else None)
        value.update({category: name for category in categories})
    engine.set_metadata(record.id, WORKFLOW_KEY, value)
    return value


def _mapping(value: Any) -> dict[str, Any]:
    """A ``publish_workflow`` value as ``{category: name}``."""
    if isinstance(value, str):
        return {"*": value} if value else {}
    return dict(value) if isinstance(value, Mapping) else {}


def _remove(engine: Any, record_id: str, item: Any, categories: Sequence[str]) -> Any:
    if item is None or not item.overridden:
        return None
    if categories:
        # select_name finds a category whatever its case, so every spelling goes.
        dropped = {category.casefold() for category in categories}
        held = _mapping(item.value)
        kept = {k: v for k, v in held.items() if k.casefold() not in dropped}
        if len(kept) == len(held):
            return item.value
        if kept:
            engine.set_metadata(record_id, WORKFLOW_KEY, kept)
            return kept
    engine.unset_metadata(record_id, WORKFLOW_KEY)
    return None


def workflow_users(engine: Any, name: str | None = None) -> list[dict[str, Any]]:
    """Every place whose own ``publish_workflow`` names a workflow (``name``, when given):
    ``{"record_id", "kind", "label", "path", "category", "name"}``, one for each category it
    names, sorted by path then category. ``category`` is ``"*"`` for every (other) category;
    ``path`` is the labels below the project joined with ``/``, "" for the project. Deleted
    places, and those this person may not read, are left out.
    """
    engine.refresh_for_read()
    index = engine.index
    users = []
    for kind in md.METADATA_KINDS:
        for record in index.records(kind):
            held = _mapping(index.value(record.id, md.field_for(WORKFLOW_KEY)))
            named = {
                category: str(workflow)
                for category, workflow in held.items()
                if workflow and (name is None or workflow == name)
            }
            if not named or not _is_live(engine, record.id):
                continue
            label = index.label(record.id)
            above = [index.label(r.id) for r in index.ancestors(record.id) if r.kind != "project"]
            path = "" if kind == "project" else "/".join([*reversed(above), label])
            for category, workflow in named.items():
                users.append(
                    {
                        "record_id": record.id,
                        "kind": kind,
                        "label": label,
                        "path": path,
                        "category": category,
                        "name": workflow,
                    }
                )
    return sorted(users, key=lambda u: (u["path"], u["category"]))


def _is_live(engine: Any, record_id: str) -> bool:
    """Neither the record nor one above it is deleted, and this person may read it."""
    try:
        engine.authorize("read", record_id)
    except PermissionDenied:
        return False
    index = engine.index
    chain = [record_id, *(r.id for r in index.ancestors(record_id))]
    return not any(index.is_deleted(i) for i in chain)
