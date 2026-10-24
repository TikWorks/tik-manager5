"""Assign people to tasks and set a task's status from the hub (TM5-176).

Mixed into ``MainWindow``. The tree's menu has Assign to Me, Assign People... and Status
(on every selected task); the task bar above the works has the status button, a chip per
person (× takes them off) and + (the people picker). Each change is one ``tasks.*`` call,
then the tree is read again so every view shows it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tik_manager5_hub.api import HubError
from tik_manager5_hub.views.people_picker import PeoplePicker

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow


class TaskActions:
    def connect_task_signals(self: MainWindow) -> None:
        tree = self.tree_panel
        tree.assign_me.connect(self.assign_me)
        tree.assign_people.connect(lambda tasks: self.open_people_picker(tasks))
        tree.set_task_status.connect(self.set_task_status)
        bar = self.works_panel.task_bar
        bar.status_picked.connect(
            lambda status: bar.node and self.set_task_status([bar.node], status)
        )
        bar.unassign.connect(lambda pid: bar.node and self.unassign_people([bar.node], [pid]))
        bar.assign_clicked.connect(
            lambda: bar.node and self.open_people_picker([bar.node], bar.add_button)
        )
        self.people_picker: PeoplePicker | None = None

    def me_id(self: MainWindow) -> str:
        """The person acting, as records name them: the principal id, never the actor
        (``person@host``)."""
        project = self.api.project or {}
        me = (project.get("principal") or {}).get("id")
        return str(me or str(project.get("actor") or "").rsplit("@", 1)[0])

    def task_node_of(self: MainWindow, node: dict[str, Any] | None) -> dict[str, Any] | None:
        """The task a selected task or category belongs to, as the tree reads it now."""
        nodes = self.tree_panel.nodes
        if node is None:
            return None
        if node.get("kind") == "category":
            node = nodes.get(node.get("parent_id") or "")
        if node is None or node.get("kind") != "task":
            return None
        return nodes.get(node["id"], node)

    def show_task_bar(self: MainWindow, picked: list[dict[str, Any]]) -> None:
        """The task bar for one picked task (or a category of it); hidden otherwise."""
        task = self.task_node_of(picked[0]) if len(picked) == 1 else None
        if task is not None and task.get("deleted"):
            task = None
        locked = str((task or {}).get("locked_by") or "")
        self.works_panel.task_bar.set_task(task, self.me_id(), locked)

    def _task_call(self: MainWindow, method: str, doing: str, **params: Any) -> bool:
        try:
            self.api.call(method, **params)
        except HubError as exc:
            self.fail(exc, doing)
            return False
        self.reload()
        if self.people_picker is not None and self.people_picker.isVisible():
            ids = {t["id"] for t in self.people_picker.tasks}
            self.people_picker.set_tasks(
                [self.tree_panel.nodes[i] for i in ids if i in self.tree_panel.nodes]
            )
        return True

    def assign_me(self: MainWindow, tasks: list[dict[str, Any]]) -> bool:
        return self.assign_people(tasks, [self.me_id()])

    def assign_people(
        self: MainWindow, tasks: list[dict[str, Any]], principal_ids: list[str]
    ) -> bool:
        return self._task_call(
            "tasks.assign",
            "Could not assign",
            task_ids=[t["id"] for t in tasks],
            principal_ids=list(principal_ids),
        )

    def unassign_people(
        self: MainWindow, tasks: list[dict[str, Any]], principal_ids: list[str]
    ) -> bool:
        return self._task_call(
            "tasks.unassign",
            "Could not unassign",
            task_ids=[t["id"] for t in tasks],
            principal_ids=list(principal_ids),
        )

    def set_task_status(self: MainWindow, tasks: list[dict[str, Any]], status: str) -> bool:
        return self._task_call(
            "tasks.set_status",
            "Could not set the status",
            task_ids=[t["id"] for t in tasks],
            status=status,
        )

    def open_people_picker(
        self: MainWindow, tasks: list[dict[str, Any]], anchor=None
    ) -> PeoplePicker | None:
        """The people picker for ``tasks``, under ``anchor`` (a widget) or the mouse."""
        try:
            people = self.api.call("tasks.people")["people"]
        except HubError as exc:
            self.fail(exc, "Could not list the people")
            return None
        old = self.people_picker
        if old is not None:  # a hidden child of the window otherwise, one per open
            old.close()
            old.deleteLater()
        picker = PeoplePicker(people, tasks, self.me_id(), parent=self)
        picker.toggled.connect(
            lambda pid, on: (self.assign_people if on else self.unassign_people)(
                picker.tasks, [pid]
            )
        )
        self.people_picker = picker
        from PySide6.QtGui import QCursor

        if anchor is not None:
            picker.move(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        else:
            picker.move(QCursor.pos())
        picker.show()
        return picker
