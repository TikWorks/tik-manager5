"""What a person may call a workflow: the rule every name prompt of the hub shares."""

from __future__ import annotations

from collections.abc import Collection

from tik_manager5.engine.naming import RESERVED_NAMES
from tik_manager5.workflows.model import DEFAULT_NAME, valid_name

__all__ = ["NAME_RULE", "workflow_name_problem"]

NAME_RULE = (
    "Lowercase letters, digits, - and _, up to 64 of them. It starts with a letter or a digit."
)


def workflow_name_problem(name: str, taken: Collection[str] = ()) -> str:
    """Why a new workflow cannot be called ``name``; "" when it can. The engine's own
    names (``workflows.from_category``) avoid the same ones."""
    if not name:
        return "Give it a name."
    if name == DEFAULT_NAME:
        return (
            f"{name} is what every category without a choice of its own publishes with. "
            "Pick another name."
        )
    if name in taken:
        return "This name is taken."
    if not valid_name(name):
        return f"This cannot be the name of a file. {NAME_RULE}"
    if name.upper() in RESERVED_NAMES:
        return f"Windows keeps the name {name} for itself. Pick another name."
    return ""
