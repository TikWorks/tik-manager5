"""Move and duplicate subprojects and tasks, and order a task's categories (TM5-171).

Mixed into ``MainWindow``. The tree's menu has Move to..., Duplicate... and, on a
category, Move Up / Move Down; dragging in the tree does the same (a subproject or task
dropped on a subproject or the project moves there, a category dropped among its task's
categories takes that place). No file moves or is copied: the dialogs say so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QDialog

from tik_manager5_hub.api import HubError
from tik_manager5_hub.views.dialogs import FormDialog, confirm

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow


class StructureMoveActions:
    def connect_move_signals(self: MainWindow) -> None:
        tree = self.tree_panel
        tree.move_node.connect(self.move_node)
        tree.duplicate_node.connect(self.duplicate_node)
        tree.order_categories.connect(self.order_categories)

    def _parents_for(self: MainWindow, node: dict[str, Any]) -> list[tuple[str, Any]]:
        """(breadcrumb, id) of every live project or subproject ``node`` can go under:
        never itself or anything below it."""
        nodes = {n["id"]: n for n in self.nodes}
        below = {node["id"]}
        changed = True
        while changed:
            changed = False
            for n in nodes.values():
                if n.get("parent_id") in below and n["id"] not in below:
                    below.add(n["id"])
                    changed = True
        out: list[tuple[str, Any]] = []
        root = self.tree_panel.root_node()
        if root is not None:
            out.append((f"{root.get('label', '')} (the project root)", root["id"]))
        for n in sorted(
            (n for n in nodes.values() if n["kind"] == "subproject"),
            key=lambda n: self.breadcrumb(n["id"]).lower(),
        ):
            if n["id"] not in below and not n.get("deleted"):
                out.append((self.breadcrumb(n["id"]), n["id"]))
        return out

    def move_node(
        self: MainWindow, node: dict[str, Any], target: dict[str, Any] | None = None
    ) -> bool:
        """Move a subproject or task: to ``target`` (a drop, after a confirm), or to the
        parent picked in a dialog."""
        label = str(node.get("label", ""))
        what = node["kind"]
        files = "Its files stay where they are; new versions keep writing to its original folders."
        if target is not None:
            if target["id"] == node.get("parent_id"):
                return False
            where = (
                self.breadcrumb(target["id"]) if target["kind"] != "project" else "the project root"
            )
            if not confirm(
                self, f"Move {what}", f"Move {label} under {where}?", files, action="Move"
            ):
                return False
            parent_id = target["id"]
        else:
            choices = [c for c in self._parents_for(node) if c[1] != node.get("parent_id")]
            if not choices:
                self.set_status(f"There is nowhere else to move {label}.", error=True)
                return False
            dialog = FormDialog(self, f"Move {label}", files, action="Move")
            dialog.add_choice("parent", "Under", choices)
            dialog.apply = lambda d: self.api.call(
                "structure.move", record_id=node["id"], parent_id=d.value("parent")
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            parent_id = dialog.value("parent")
        if target is not None:
            try:
                self.api.call("structure.move", record_id=node["id"], parent_id=parent_id)
            except HubError as exc:
                self.fail(exc, f"Could not move {label}")
                return False
        self.reload()
        self.tree_panel.select(node["id"])
        self.set_status(f"Moved {label} under {self._label_of(parent_id)}")
        return True

    def _label_of(self: MainWindow, record_id: str) -> str:
        found = next((n for n in self.nodes if n["id"] == record_id), None)
        return str((found or {}).get("label", "")) or "the project"

    def duplicate_node(self: MainWindow, node: dict[str, Any]) -> dict[str, Any] | None:
        """Copy a subproject or task and the structure under it (no works, no files)."""
        label = str(node.get("label", ""))
        what = node["kind"]
        dialog = FormDialog(
            self,
            f"Duplicate {label}",
            f"A new {what} with the subprojects, tasks, categories and metadata under {label}. "
            "Works, versions and files are not copied.",
            action="Duplicate",
        )
        dialog.add_name("name", "Name", f"{label}_copy", what=f"{what} name")
        dialog.add_choice("parent", "Under", self._parents_for(node), node.get("parent_id"))
        dialog.apply = lambda d: self.api.call(
            "structure.duplicate",
            record_id=node["id"],
            parent_id=d.value("parent"),
            name=d.value("name").strip(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        made = dialog.result_value or {}
        record = made.get("record") or {}
        self.reload()
        if record.get("id"):
            self.tree_panel.select(record["id"])
        self.set_status(
            f"Duplicated {label} as {dialog.value('name').strip()} "
            f"({int(made.get('written') or 0)} records)"
        )
        return made

    def order_categories(self: MainWindow, task: dict[str, Any], category_ids: list[str]) -> bool:
        try:
            self.api.call(
                "structure.order_categories", task_id=task["id"], category_ids=category_ids
            )
        except HubError as exc:
            self.fail(exc, "Could not reorder the categories")
            return False
        self.reload()
        self.set_status(f"Reordered the categories of {task.get('label', '')}")
        return True
