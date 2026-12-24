"""Save New Work for a file a DCC writes itself: the quick Save New Work, without the hub's
window.

Trigger keeps its data (skin weights, looks, control shapes...) as works of DCC
``trigger3``, and so do the Face Designer's schemes and Shape Author's working files. Their
**Save New Work...** asks where the new work goes in the quick Save New Work
(``views/quick_save.py``: the project's tree beside the Save New Work form): ``tik-hub
--new-work DCC --category ID [--name NAME] PROJECT`` shows only that dialog, starting at
``--category`` (the caller's own work's category), and prints the choice as one JSON line::

    {"root": "...", "category_id": "...", "name": "weights", "notes": "..."}

exiting 0 (1, printing nothing, when cancelled). ``root`` is the project the artist chose
(the one given, unless they picked another). The caller writes the work
(``Engine.create_work_from_file``, which gives a live work of that name its next version):
the dialog writes nothing, and it never makes a category.
"""

from __future__ import annotations

from typing import Any

from tik_manager5_hub.api import HubApi
from tik_manager5_hub.views.quick_save import QuickSaveDialog

__all__ = ["ask", "ask_slots", "run_new_work"]


def ask(
    api: HubApi,
    dcc: str,
    category_id: str = "",
    name: str = "",
    file_format: str = "",
    parent=None,
    projects=(),
    open_project=None,
) -> dict[str, Any] | None:
    """The quick Save New Work on ``api``'s project; the choice, or None when cancelled."""
    dialog = QuickSaveDialog(
        api,
        dcc,
        category_id,
        name,
        file_format,
        parent=parent,
        projects=list(projects),
        open_project=open_project,
    )
    try:
        return dialog.ask()
    finally:
        dialog.deleteLater()


def ask_slots(
    api: HubApi, tool: str, slots: list[dict[str, Any]], name: str = "", parent=None
) -> dict[str, Any] | None:
    """Where each of ``tool``'s ``slots`` goes on ``api``'s project (``views/slots_dialog``:
    several works set in one window); the answer, or None when cancelled."""
    from tik_manager5_hub.views.slots_dialog import SlotsDialog

    dialog = SlotsDialog(api, tool, slots, name, parent=parent)
    try:
        return dialog.ask()
    finally:
        dialog.deleteLater()


def run_new_work(
    api: HubApi, root: str, category_id: str, dcc: str, name: str = ""
) -> dict[str, Any] | None:
    """``--new-work``: open ``root`` and ask where a new ``dcc`` work goes; the choice,
    or None when cancelled. Raises HubError when the project cannot be opened."""
    api.open_project(root)
    try:
        return ask(api, dcc, category_id, name)
    finally:
        api.close_project()
