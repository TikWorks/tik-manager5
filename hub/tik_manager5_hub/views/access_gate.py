"""Grey out what the person may not do, before anyone clicks (TM5-124).

The right-click menus of the tree, the works and the versions are built as before; just
before one opens, ``gate_menu`` asks the engine once (``access.can``) about every action in
it that changes something, disables the refused ones and puts the engine's sentence in
their tooltip ("Delete on SQ010 needs Admin. Ask Arda."). In open mode nothing is refused,
so nothing changes.
"""

from __future__ import annotations

import re
from typing import Any

from PySide6.QtWidgets import QMenu

from tik_manager5_hub.api import HubApi, HubError

#: A menu entry's text -> the engine action it needs (owner rules for delete, restore,
#: rename and notes are the engine's: ``access.can``).
MENU_ACTIONS = {
    "New subproject...": "create_subproject",
    "New task...": "create_task",
    "New category...": "create_category",
    "Edit...": "annotate.label",
    "Edit Metadata...": "annotate.metadata",
    "Project Metadata...": "annotate.metadata",
    "Delete...": "delete",
    "Restore": "restore",
    "Rename...": "rename",
    "Promote": "promote_publish_version",
    "Edit notes...": "note",
    "Publish Snapshot...": "publish",
    # Moving, duplicating and ordering structure (TM5-171): Lead and up, not configure.
    "Move to...": "annotate.parent",
    "Duplicate...": "create_subproject",
    "Move Up": "annotate.category_order",
    "Move Down": "annotate.category_order",
    # Local work (decision 0014): the engine says whose versions a person may send.
    "Send to Studio": "send_version",
    "Send Again": "send_version",
    "Ask to Send...": "request_send",
    "Mark as Lost...": "mark_lost",
}


def live_action_text(version: dict[str, Any]) -> str:
    """What moving live to ``version`` is called: a rollback when it is older than the live
    publish version, else making it live (every publish still moves live to itself)."""
    number = int(version.get("number") or 0)
    text = version.get("number_text") or f"v{number:03d}"
    live = version.get("live_number")
    if live and number < int(live):
        return f"Roll back to {text}"
    return f"Make {text} live"


def live_action_text_matches(text: str) -> bool:
    return bool(re.fullmatch(r"Roll back to v\d+|Make v\d+ live", text))


def action_for(text: str) -> str | None:
    text = text.replace("&", "")
    if text.startswith("New task"):
        return "create_task"
    if live_action_text_matches(text):
        return "set_live_publish_version"
    return MENU_ACTIONS.get(text)


def gate_menu(api: HubApi, menu: QMenu, target_id: str | None) -> list[str]:
    """Disable what ``access.can`` refuses on ``target_id`` (None: the project). Returns
    the texts of the entries it disabled."""
    if not api.is_open:
        return []
    if target_id is None:
        projects = (api.project or {}).get("projects") or []
        target_id = projects[0]["id"] if projects else None
    entries: list[tuple[Any, str]] = []
    for action in menu.actions():
        mapped = action_for(action.text())
        if mapped and action.isEnabled():
            entries.append((action, mapped))
    if not entries:
        return []
    try:
        results = api.call(
            "access.can",
            checks=[{"action": mapped, "target_id": target_id} for _, mapped in entries],
        )["results"]
    except HubError:
        return []
    disabled = []
    for (action, _mapped), result in zip(entries, results):
        if not result.get("allowed", True):
            action.setEnabled(False)
            action.setToolTip(result.get("reason") or "")
            disabled.append(action.text())
    if disabled:
        menu.setToolTipsVisible(True)
    return disabled
