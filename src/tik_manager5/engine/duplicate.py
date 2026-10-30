"""Duplicate a subproject or a task with everything under it (TM5-171).

The subtree becomes a structure template (``template_from_project``'s shapes, tasks
included) and ``apply_template`` writes it under the new parent: subprojects, tasks and
their categories (in the task's order) with the metadata set on each. Works, work
versions and publishes are never copied, and nothing on disk is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tik_manager5.core.records import Record
from tik_manager5.engine import naming
from tik_manager5.engine.errors import BatchRefused, WrongKind
from tik_manager5.engine.templates import (
    ProjectTemplate,
    TemplateSubproject,
    TemplateTask,
    apply_template,
)

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = ["duplicate", "subtree_template"]


def _own(engine: Engine, record_id: str) -> dict[str, Any]:
    return {i.key: i.value for i in engine.metadata(record_id) if i.overridden}


def _task(engine: Engine, record: Record, name: str | None = None) -> TemplateTask:
    categories = tuple(engine.label(c.id) for c in engine.children(record.id, "category"))
    return TemplateTask(name or engine.label(record.id), categories, _own(engine, record.id))


def _sub(engine: Engine, record: Record, name: str | None = None) -> TemplateSubproject:
    return TemplateSubproject(
        name or engine.label(record.id),
        engine.subproject_type(record.id),
        _own(engine, record.id),
        tuple(_sub(engine, c) for c in engine.children(record.id, "subproject")),
        tuple(_task(engine, t) for t in engine.children(record.id, "task")),
    )


def subtree_template(engine: Engine, record_id: str, name: str = "") -> ProjectTemplate:
    """The live structure under (and including) a subproject or task, as a template whose
    top item is named ``name`` (its label when empty)."""
    record = engine.get(record_id)
    top = name.strip() or None
    if record.kind == "subproject":
        return ProjectTemplate("duplicate", "duplicate", subprojects=(_sub(engine, record, top),))
    if record.kind == "task":
        return ProjectTemplate("duplicate", "duplicate", tasks=(_task(engine, record, top),))
    raise WrongKind(f"only a subproject or a task is duplicated; {record_id} is a {record.kind}")


def _clashes(engine: Engine, record: Record) -> list[tuple[str, str]]:
    """Subprojects under ``record`` holding a subproject and a task with the same label.

    A rename only checks siblings of its own kind (the folders keep their creation
    names), but the copy is created from labels, so such a pair cannot be copied."""
    if record.kind != "subproject":
        return []
    problems: list[tuple[str, str]] = []
    subs = engine.children(record.id, "subproject")
    seen: list[str] = []
    for child in [*subs, *engine.children(record.id, "task")]:
        label = engine.label(child.id)
        hit = naming.find_collision(label, seen)
        if hit is not None:
            problems.append(
                (
                    record.id,
                    f"subproject {engine.label(record.id)!r} has a subproject and a task both"
                    f" named {hit!r}; rename one before duplicating",
                )
            )
        seen.append(label)
    for sub in subs:
        problems.extend(_clashes(engine, sub))
    return problems


def duplicate(engine: Engine, record_id: str, parent_id: str, name: str) -> list[Record]:
    """Copy a subproject or task, and the structure under it, under ``parent_id`` as
    ``name``. Returns every record written; the copy itself first."""
    if not isinstance(name, str) or not name.strip():
        raise naming.InvalidName("name the copy")
    naming.check_name(name.strip(), "name")
    # Check the whole subtree first: records are write-once, so a clash found halfway
    # through would leave a partial copy behind.
    problems = _clashes(engine, engine.get(record_id))
    if problems:
        raise BatchRefused(problems)
    template = subtree_template(engine, record_id, name)
    return apply_template(engine, parent_id, template)
