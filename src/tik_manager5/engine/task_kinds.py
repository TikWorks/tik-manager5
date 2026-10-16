"""A task's kind: ``asset``, ``shot`` or ``global`` (TM4's task type; TM5-157).

TM4 read a task's type from its subproject's ``mode`` metadata and used it for the task's
colour, its icon and which categories New Task ticked. Here one function answers it for
every task at once from the index, with no file reads: walking up from the task, the
first record that says wins. A record says through its own ``mode`` metadata (asset, shot
or global, as TM4's structures set it), or, for a subproject, through a type that is an
asset or a shot (``character`` and ``prop`` are assets, ``sequence`` and ``shot`` are
shots). Nothing saying it: ``global``, as TM4's root tasks were.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core.metadata import field_for

__all__ = ["TASK_KINDS", "kind_of_type", "task_kinds"]

TASK_KINDS = ("asset", "shot", "global")

_TYPE_KINDS = {
    "asset": "asset",
    "character": "asset",
    "prop": "asset",
    "sequence": "shot",
    "shot": "shot",
}

_MODE = field_for("mode")


def kind_of_type(subproject_type: Any) -> str | None:
    """``asset`` or ``shot`` for a subproject type that says one; else None."""
    return _TYPE_KINDS.get(str(subproject_type or "").strip().lower())


def task_kinds(index) -> dict[str, str]:
    """``{task id: kind}`` for every task in ``index``: one pass, each record looked at
    once (answers are kept on the way up, so a big tree costs O(records))."""
    said: dict[str, str | None] = {}

    def own(record) -> str | None:
        mode = index.value(record.id, _MODE, None)
        if isinstance(mode, str) and mode.strip().lower() in TASK_KINDS:
            return mode.strip().lower()
        if record.kind == "subproject":
            kind = index.value(record.id, "subproject_type", record.body.get("subproject_type"))
            return kind_of_type(kind)
        return None

    def kind_at(record_id: str | None) -> str | None:
        chain = []
        current = record_id
        answer: str | None = None
        while current is not None:
            if current in said:
                answer = said[current]
                break
            record = index.find(current)
            if record is None:
                break
            chain.append(current)
            answer = own(record)
            if answer is not None:
                break
            current = record.parent_id
        for record_id in chain:
            said[record_id] = answer
        return answer

    return {task.id: kind_at(task.id) or "global" for task in index.records("task")}
