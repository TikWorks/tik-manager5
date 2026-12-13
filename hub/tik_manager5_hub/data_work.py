"""Save New Work for a file a DCC writes itself: the hub's own dialog, without its window.

Trigger keeps its data (skin weights, looks, control shapes...) as works of DCC
``trigger3``, and a data field's **Save New Work...** asks where the new work goes the way
every other Save New Work does: ``tik-hub --new-work DCC --category ID [--name NAME]
PROJECT`` shows only the Save New Work dialog (Subproject, Task and Category, Name, Notes,
and where it writes), starting at ``--category`` (the Trigger session's own category, the
rig's), and prints the choice as one JSON line::

    {"category_id": "...", "name": "weights", "notes": "..."}

exiting 0 (1, printing nothing, when cancelled). The caller writes the work
(``Engine.create_work_from_file``): the dialog writes nothing. It offers only the
project's categories, so it never makes one.

:class:`DataWorkDialogs` is just enough of the main window for the Save New Work pickers
(``actions.DccActions``) to run as they do there.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QDialog, QWidget

from tik_manager5_hub.actions import DccActions
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.views.dialogs import FormDialog

__all__ = ["DataWorkDialogs", "run_new_work"]


class DataWorkDialogs(QWidget, DccActions):
    """The never-shown parent of the dialog: holds the api and the project's tree."""

    def __init__(self, api: HubApi, nodes: list[dict[str, Any]], parent: QWidget | None = None):
        super().__init__(parent)
        self.api = api
        self.nodes = nodes
        self._by_id = {n["id"]: n for n in nodes}
        self.background = None

    def breadcrumb(self, node_id: str | None) -> str:
        """The labels from the top subproject down to ``node_id``, as the tree shows."""
        out = []
        current = self._by_id.get(node_id or "")
        while current is not None and current["kind"] != "project":
            out.append(str(current.get("label", "")))
            current = self._by_id.get(current.get("parent_id") or "")
        return " / ".join(reversed(out))

    def save_new_work(  # type: ignore[override] - the DCC's own takes no file
        self, category_id: str, dcc: str, name: str = ""
    ) -> dict[str, Any] | None:
        """The Save New Work dialog for a ``dcc`` file: where (starting at
        ``category_id``), the name (``name`` suggested) and the notes; the choice, or None
        when cancelled."""
        category = self._by_id.get(category_id) or {}
        if category.get("kind") != "category":
            category = next((n for n in self.nodes if n["kind"] == "category"), {})
        if not category:
            raise HubError("The project has no category to save a work in.", "NoCategory")
        dialog = FormDialog(
            self, "Save New Work", "Where the work goes, and its name.", action="Save"
        )
        chosen = self._structure_pickers(dialog, category)
        dialog.add_name(
            "name",
            "Name",
            name,
            placeholder="main, weights, face...",
            what="work name",
            optional=True,
        )
        dialog.add_notes("notes", "Notes", placeholder="What is this work for?")
        dialog.require_notes("notes", self.notes_rule("work_version"))
        self._add_plan_card(dialog)
        cache = self._plan_cache(dialog)

        def validate(d) -> str:
            category_id = chosen()
            if not category_id:
                self._show_plan(d, None)
                return "Pick a category."
            typed = d.fields["name"].text()
            key = (category_id, typed.strip())
            if cache.get("key") == key:
                return self._show_plan(d, cache["plan"])
            cache.clear()
            try:
                plan = self.api.call(
                    "work_versions.plan_new",
                    category_id=category_id,
                    name=typed.strip(),
                    dcc=dcc,
                    file_format=None,
                )
            except HubError as exc:
                return self._show_plan(d, {"ok": False, "problem": exc.message})
            if plan.get("ok"):
                cache.update(key=key, plan=plan)
            return self._show_plan(d, plan)

        dialog.validate = validate
        dialog.apply = lambda d: {
            "category_id": d.value("category"),
            "name": d.value("name").strip(),
            "notes": d.value("notes").strip(),
        }
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.result_value


def run_new_work(
    api: HubApi, root: str, category_id: str, dcc: str, name: str = ""
) -> dict[str, Any] | None:
    """``--new-work``: open ``root`` and ask where a new ``dcc`` work goes; the choice,
    or None when cancelled. Raises HubError when the project cannot be opened."""
    api.open_project(root)
    try:
        nodes = api.call("project.tree")["nodes"]
        return DataWorkDialogs(api, nodes).save_new_work(category_id, dcc, name)
    finally:
        api.close_project()
