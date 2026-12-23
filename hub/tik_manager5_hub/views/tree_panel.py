"""The left pane: the project's subprojects, tasks and categories, with the buttons that
create, rename, delete and restore them.

TM5-157: Ctrl and Shift pick several nodes (their works are listed together), a filter
keeps each match's parents, a task's dot takes its kind's colour (asset, shot, global, as
TM4's task types), and a task can be made at the project's root or in several subprojects
at once.

TM5-176: a task row ends with its people's initials and its status glyph; the menu assigns
people and sets the status (on several tasks at once); All | My tasks switches the tree to
a flat list of the tasks the person is on, grouped by status."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.browse import tree_matches
from tik_manager5_hub.locate import add_locate_items
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.conflict_dialog import CONFLICT_HINT, field_name
from tik_manager5_hub.views.display import deleted_text, omitted_text, resized
from tik_manager5_hub.views.icons import subproject_pixmap
from tik_manager5_hub.views.node_icons import task_icon_of
from tik_manager5_hub.views.task_status import (
    STATUS_LABELS,
    STATUSES,
    paint_avatars,
    paint_status,
    status_icon,
    status_of,
)
from tik_manager5_hub.views.trackers import tracker_tooltip

__all__ = ["TreePanel", "NODE_ROLE", "is_omitted", "is_mine"]

NODE_ROLE = Qt.ItemDataRole.UserRole + 1
STRUCTURE_KINDS = ("subproject", "task", "category")
#: Subproject icons' size in the tree, in logical pixels.
_ICON = 16


def _state_text(node: dict[str, Any]) -> str:
    """Who deleted or omitted it, when and why, for its tooltip."""
    lines = [deleted_text(node.get("deleted_info")), omitted_text(node.get("omitted"))]
    return "\n".join(line for line in lines if line)


def _both(node: dict[str, Any]) -> str:
    """A task's tooltip: its state and tracker link, then its status and people."""
    return "\n".join(line for line in (_tooltip(node), _task_tooltip(node)) if line)


def _tooltip(node: dict[str, Any]) -> str:
    """A node's tooltip: its deleted or omitted state, whether it was moved, then its
    tracker link."""
    moved = (
        "Moved here; its files stay in the folder it was created in."
        if node.get("created_under")
        else ""
    )
    kind = str(node.get("type") or "").title() if node.get("kind") == "subproject" else ""
    return "\n".join(
        line for line in (_state_text(node), moved, tracker_tooltip(node), kind) if line
    )


def is_omitted(node: dict[str, Any] | None) -> bool:
    """Omitted (TM5-147): TM4's soft hide, a status, separate from deleted."""
    return bool(node) and node.get("status") == "omitted"


def is_mine(node: dict[str, Any] | None, me: str) -> bool:
    """A live task ``me`` (a principal id) is assigned to."""
    if not node or node.get("kind") != "task" or not me:
        return False
    if node.get("deleted") or is_omitted(node):
        return False
    return any(p.get("id") == me for p in node.get("assignees") or ())


#: My tasks' groups, in the order they are listed (TM5-176): what needs doing first.
MINE_ORDER = ("retake", "in_progress", "review", "not_started", "done")


def _task_tooltip(node: dict[str, Any]) -> str:
    """A task's status and who is on it; nothing for an unassigned task not started."""
    people = ", ".join(str(p.get("name") or p.get("id")) for p in node.get("assignees") or ())
    status = status_of(node)
    if not people and status == "not_started":
        return ""
    return "\n".join(line for line in (STATUS_LABELS[status], people) if line)


class _NodeDelegate(QStyledItemDelegate):
    """Draws a subproject's TM4 icon in its TM4 colour, a task's box in its type's colour
    (checked when done), or a category's glyph, the label, and a task's status glyph once
    it has one."""

    #: The compact density: shorter rows.
    compact = False

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt's name
        size = super().sizeHint(option, index)
        return QSize(size.width() + 60, max(size.height(), 20 if self.compact else 24))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        node: dict[str, Any] = index.data(NODE_ROLE) or {}
        palette = theme.current()
        if node.get("kind") == "group":  # a My tasks heading
            painter.save()
            small = resized(option.font, -2, bold=True)
            painter.setFont(small)
            painter.setPen(QColor(palette.muted))
            painter.drawText(
                option.rect.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, node["label"]
            )
            painter.restore()
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect
        deleted = bool(node.get("deleted"))
        dimmed = deleted or is_omitted(node)
        accent = QColor(palette.stale if dimmed else palette.accent)
        cx, cy = rect.left() + 10, rect.center().y()
        kind = node.get("kind")
        if kind == "subproject":
            ratio = opt.widget.devicePixelRatioF() if opt.widget else 1.0
            # TM4's colour per type (Arda: they tell things apart at a glance).
            icon = subproject_pixmap(node.get("type"), _ICON, dimmed, ratio)
            painter.drawPixmap(cx - _ICON // 2, cy - _ICON // 2, icon)
        elif kind == "task":
            # Arda's task box in its type's colour, checked once the task is done.
            ratio = opt.widget.devicePixelRatioF() if opt.widget else 1.0
            icon = task_icon_of(node, ratio, dimmed)
            if icon is not None:
                painter.drawPixmap(cx - _ICON // 2, cy - _ICON // 2, icon)
        else:
            painter.setPen(QPen(accent, 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(cx - 4, cy - 4, 8, 8)

        x = rect.left() + 24
        right = rect.right() - 6
        if kind == "task" and not deleted:
            # Its status, then its people's initials (TM5-176).
            # Not started is the normal state and shows nothing; the rest show their glyph.
            if status_of(node) != "not_started":
                paint_status(painter, right - 5, cy, status_of(node))
                right -= 16
            panel = getattr(opt.widget, "panel", None)
            me = getattr(panel, "me", "")
            people = node.get("assignees") or []
            if people:
                right = paint_avatars(painter, right, cy, people, me) - 6
        font = QFont(option.font)
        if dimmed:
            font.setStrikeOut(True)
        painter.setFont(font)
        painter.setPen(QColor(palette.muted if dimmed else palette.text))
        label = str(node.get("label") or node.get("name") or "")
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(label)
        painter.drawText(
            QRect(x, rect.top(), max(0, right - x), rect.height()),
            Qt.AlignmentFlag.AlignVCenter,
            label,
        )
        # A subproject's type is its icon (and its tooltip), not words beside it.
        extra = ""
        if node.get("mine_path"):  # My tasks: where the task is
            extra = node["mine_path"]
        if deleted:
            extra = (extra + "  deleted").strip()
        if is_omitted(node):
            extra = (extra + "  omitted").strip()
        if node.get("conflicts"):
            extra = (extra + "  conflict").strip()
        if node.get("unsent"):  # local work (TM5-135)
            extra = (extra + f"  {node['unsent']} not sent").strip()
        if extra:
            small = resized(option.font, -2)
            painter.setFont(small)
            painter.setPen(QColor(palette.warning if node.get("conflicts") else palette.muted))
            painter.drawText(
                QRect(x + width + 8, rect.top(), max(0, right - x - width - 8), rect.height()),
                Qt.AlignmentFlag.AlignVCenter,
                metrics_small_elide(painter, extra, max(0, right - x - width - 8)),
            )
        painter.restore()


def metrics_small_elide(painter: QPainter, text: str, width: int) -> str:
    """``text`` cut with an ellipsis to fit ``width`` in the painter's font."""
    return painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width)


class _StructureTree(QTreeWidget):
    """The tree, with drag and drop that asks instead of moving items itself (TM5-171):
    a drop becomes a ``TreePanel.drop_plan`` the panel emits; the tree is redrawn from the
    project once the engine has written the move or the new order."""

    def __init__(self, panel: TreePanel):
        super().__init__()
        self.panel = panel
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt's name
        source = self.panel.selected_node()
        item = self.itemAt(event.position().toPoint())
        target = item.data(0, NODE_ROLE) if item is not None else None
        where = {
            QAbstractItemView.DropIndicatorPosition.AboveItem: "above",
            QAbstractItemView.DropIndicatorPosition.BelowItem: "below",
            QAbstractItemView.DropIndicatorPosition.OnItem: "on",
        }.get(self.dropIndicatorPosition(), "on")
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()  # never let Qt move the item: the engine decides
        self.panel.apply_drop(source, target, where)


class TreePanel(QFrame):
    """``node_selected(node or None)`` fires when the selection changes."""

    node_selected = Signal(object)
    #: Open folder or Copy (TM5-159): (node, "open" | "copy_folder" | "copy_id" | ...).
    locate = Signal(object, str)
    new_subproject = Signal(object)
    new_task = Signal(object)
    new_category = Signal(object)
    edit_node = Signal(object)
    #: Edit Metadata on a project, subproject or task.
    edit_metadata = Signal(object)
    #: Resolve Conflict on a conflicted node.
    resolve_conflict = Signal(object)
    #: The "N conflicts need a decision" line was clicked.
    next_conflict = Signal()
    #: ``set_nodes`` showed new nodes.
    nodes_changed = Signal()
    delete_node = Signal(object)
    restore_node = Signal(object)
    #: Omit or Revive a task (TM5-147).
    omit_node = Signal(object)
    revive_node = Signal(object)
    #: Move a subproject or task (TM5-171): (node, target node or None for a dialog).
    move_node = Signal(object, object)
    #: Duplicate a subproject or task (TM5-171).
    duplicate_node = Signal(object)
    #: A task's categories in a new order (TM5-171): (task node, category ids).
    order_categories = Signal(object, list)
    #: Open in Kitsu / Flow / ftrack on a node: (node, tracker name) (TM5-146).
    open_in_tracker = Signal(object, str)
    show_deleted_changed = Signal(bool)
    show_omitted_changed = Signal(bool)
    #: "Everything below" toggled: a subproject lists the works of every task under it.
    everything_below_changed = Signal(bool)
    #: TM5-176, each on a list of task nodes: Assign to Me, Assign People..., Status.
    assign_me = Signal(list)
    assign_people = Signal(list)
    set_task_status = Signal(list, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, "panel")
        self.nodes: dict[str, dict[str, Any]] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        #: Called as ``gate(menu, node)`` before a right-click menu opens (access, TM5-124).
        self.menu_gate: Callable[[QMenu, dict[str, Any] | None], Any] | None = None
        #: Node ids to expand on the next first fill (the project's saved layout, TM5-161).
        self.restore_expanded: set[str] | None = None
        #: Who "My tasks" and the ring on an avatar mean: the person's principal id.
        self.me = ""
        #: The tree shows My tasks (a flat list by status), not the project's structure.
        self.mine = False
        #: The structure's open nodes while My tasks is shown, for coming back to All.
        self._all_expanded: set[str] | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)

        # All | My tasks (TM5-176).
        self.scope_bar = QFrame()
        set_role(self.scope_bar, "segmented")
        scope = QHBoxLayout(self.scope_bar)
        scope.setContentsMargins(0, 0, 0, 0)
        scope.setSpacing(0)
        self.all_button = QPushButton("All")
        self.mine_button = QPushButton("My tasks")
        for button in (self.all_button, self.mine_button):
            button.setCheckable(True)
            set_role(button, "segment")
            scope.addWidget(button, 1)
        self.all_button.setChecked(True)
        self.mine_button.setToolTip("The tasks you are assigned to, by status")
        self.all_button.clicked.connect(lambda: self.set_mine(False))
        self.mine_button.clicked.connect(lambda: self.set_mine(True))
        layout.addWidget(self.scope_bar)

        # The filter and one "+" for the structure; edit, delete and the rest are on the
        # right-click menu, where TM4 kept them too.
        self.buttons_row = QWidget()
        row = QHBoxLayout(self.buttons_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter")
        self.filter.setToolTip("Subprojects, tasks and categories whose name has these words")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _t: self.apply_filter())
        row.addWidget(self.filter, 1)
        self.add_button = QToolButton()
        self.add_button.setText("+")
        self.add_button.setToolTip("New subproject or task")
        self.add_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_role(self.add_button, "filter-menu")
        add_menu = QMenu(self.add_button)
        add_menu.setToolTipsVisible(True)
        self.add_subproject_action = add_menu.addAction("New subproject...")
        self.add_task_action = add_menu.addAction("New task...")
        self.add_button.setMenu(add_menu)
        row.addWidget(self.add_button)
        layout.addWidget(self.buttons_row)
        self.add_subproject_action.triggered.connect(
            lambda: self.new_subproject.emit(self.selected_node() or self.root_node())
        )
        self.add_task_action.triggered.connect(lambda: self.new_task.emit(self.task_targets()))

        self.tree = _StructureTree(self)
        self.tree.setHeaderHidden(True)
        # Ctrl and Shift pick several (TM4's multi-subproject selection).
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setIndentation(16)
        self.tree.setUniformRowHeights(True)
        self.tree.setItemDelegate(_NodeDelegate(self.tree))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemSelectionChanged.connect(self._on_selection)
        layout.addWidget(self.tree, 1)

        # Rarely wanted, so in the View menu (the window adds them there), not on screen.
        self.show_deleted = QAction("Show Deleted", self, checkable=True)
        self.show_deleted.toggled.connect(self.show_deleted_changed.emit)
        self.show_omitted = QAction("Show Omitted", self, checkable=True)
        self.show_omitted.setToolTip(
            "Omitted tasks, works and publishes, struck through, with who omitted them and why."
        )
        self.show_omitted.toggled.connect(self.show_omitted_changed.emit)
        self.everything_below = QCheckBox("Everything below")
        self.everything_below.setToolTip(
            "A selected subproject lists the works of every task under it, not only its own "
            "tasks (TM4's Get Tasks Recursively)."
        )
        self.everything_below.toggled.connect(self.everything_below_changed.emit)
        layout.addWidget(self.everything_below)
        self.conflict_button = QPushButton("")
        set_role(self.conflict_button, "conflicts")
        self.conflict_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.conflict_button.clicked.connect(self.next_conflict.emit)
        self.conflict_button.hide()
        layout.addWidget(self.conflict_button)
        self._update_buttons()

    # -- data ----------------------------------------------------------------------------

    def root_node(self) -> dict[str, Any] | None:
        return next((n for n in self.nodes.values() if n["kind"] == "project"), None)

    def reset(self) -> None:
        """Forget the shown project's items and open nodes: another project is opening, and
        its first fill restores its own saved layout (TM5-161)."""
        self.tree.blockSignals(True)
        self.tree.clear()
        self.tree.blockSignals(False)
        self._items = {}
        self._all_expanded = None
        self.nodes = {}

    def set_nodes(self, nodes: list[dict[str, Any]], select: str | None = None) -> None:
        """Show ``nodes`` (``project.tree``), keeping expansion and the selection."""
        if self._all_expanded is not None:
            expanded = set(self._all_expanded)  # the items shown are My tasks'
        else:
            expanded = {i for i, item in self._items.items() if item.isExpanded()}
        first_fill = not self._items and self._all_expanded is None
        selected = select or (self.selected_node() or {}).get("id")
        self.nodes = {n["id"]: n for n in nodes}
        self._show_mine_count()
        if self.mine:
            if first_fill:
                # The structure is not shown yet: its open nodes are the saved layout (else
                # the subprojects), kept for All and for save_project_layout.
                restore, self.restore_expanded = self.restore_expanded, None
                self._all_expanded = (
                    set(restore)
                    if restore is not None
                    else {n["id"] for n in nodes if n["kind"] == "subproject"}
                )
            else:
                self._all_expanded = expanded
            self._fill_mine(selected)
            return
        self._all_expanded = None
        self.tree.blockSignals(True)
        self.tree.clear()
        self._items = {}
        root = self.root_node()
        children: dict[str | None, list[dict[str, Any]]] = {}
        for node in nodes:
            if node["kind"] in STRUCTURE_KINDS:
                children.setdefault(node["parent_id"], []).append(node)

        def order(n: dict[str, Any]):
            # Subprojects first, then tasks; categories in their task's order (TM5-171),
            # else their creation order (ids are time-ordered), as TM4 listed them.
            rank = STRUCTURE_KINDS.index(n["kind"])
            key = n["id"] if n["kind"] == "category" else str(n.get("label", "")).lower()
            return (rank, int(n.get("order") or 0), key)

        show_omitted = self.show_omitted.isChecked()

        def add(parent_item, parent_id):
            for node in sorted(children.get(parent_id, []), key=order):
                if is_omitted(node) and not show_omitted:
                    continue
                item = QTreeWidgetItem([str(node.get("label", ""))])
                item.setToolTip(0, _tooltip(node) if node["kind"] != "task" else _both(node))
                item.setData(0, NODE_ROLE, node)
                if parent_item is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                self._items[node["id"]] = item
                add(item, node["id"])

        add(None, root["id"] if root else None)
        restore, self.restore_expanded = self.restore_expanded, None
        for node_id, item in self._items.items():
            kind = self.nodes[node_id]["kind"]
            if first_fill and restore is not None:
                item.setExpanded(node_id in restore)
            else:
                item.setExpanded(node_id in expanded or (first_fill and kind == "subproject"))
        self.apply_filter()
        self.tree.blockSignals(False)
        if selected and selected in self._items:
            self.select(selected, emit=False)
        self._update_buttons()
        self.node_selected.emit(self.selected_node())
        self.nodes_changed.emit()

    def apply_filter(self) -> None:
        """Hide what the filter leaves out; a match keeps its parents, opened."""
        shown = tree_matches(self.nodes, self.filter.text())
        for node_id, item in self._items.items():
            item.setHidden(shown is not None and node_id not in shown)
            if shown is not None and node_id in shown and item.childCount() and not self.mine:
                item.setExpanded(True)
        if self.mine:  # a heading with nothing left under it goes too
            for i in range(self.tree.topLevelItemCount()):
                group = self.tree.topLevelItem(i)
                visible = any(not group.child(j).isHidden() for j in range(group.childCount()))
                group.setHidden(not visible)

    # -- My tasks (TM5-176) ------------------------------------------------------------

    def mine_nodes(self) -> list[dict[str, Any]]:
        """The live tasks the person is assigned to."""
        return [n for n in self.nodes.values() if is_mine(n, self.me)]

    def _show_mine_count(self) -> None:
        open_tasks = [n for n in self.mine_nodes() if status_of(n) != "done"]
        self.mine_button.setText(f"My tasks  {len(open_tasks)}" if open_tasks else "My tasks")

    def set_mine(self, mine: bool) -> None:
        """Show My tasks (a flat list by status) or the whole structure."""
        self.all_button.setChecked(not mine)
        self.mine_button.setChecked(mine)
        if mine == self.mine:
            return
        selected = (self.selected_node() or {}).get("id")
        if mine:
            self._all_expanded = {i for i, item in self._items.items() if item.isExpanded()}
        self.mine = mine
        self.buttons_row.setVisible(not mine)
        self.tree.setDragEnabled(not mine)
        self.tree.setAcceptDrops(not mine)
        if mine:
            self._fill_mine(selected)
        else:
            self.set_nodes(list(self.nodes.values()), select=selected)

    def _fill_mine(self, selected: str | None) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        self._items = {}
        groups: dict[str, list[dict[str, Any]]] = {}
        for node in self.mine_nodes():
            groups.setdefault(status_of(node), []).append(node)
        for status in MINE_ORDER:
            tasks = groups.get(status)
            if not tasks:
                continue
            heading = QTreeWidgetItem([STATUS_LABELS[status]])
            heading.setData(0, NODE_ROLE, {"kind": "group", "label": STATUS_LABELS[status]})
            heading.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tree.addTopLevelItem(heading)
            for node in sorted(tasks, key=lambda n: self._where(n["id"]).lower()):
                shown = {**node, "mine_path": self._where(node["id"])}
                item = QTreeWidgetItem([str(node.get("label", ""))])
                item.setToolTip(0, _both(node))
                item.setData(0, NODE_ROLE, shown)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDragEnabled)
                heading.addChild(item)
                self._items[node["id"]] = item
            heading.setExpanded(status != "done")
        if not self._items:
            empty = QTreeWidgetItem(["No tasks assigned to you"])
            empty.setData(0, NODE_ROLE, {"kind": "group", "label": "No tasks assigned to you"})
            empty.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tree.addTopLevelItem(empty)
        self.apply_filter()
        self.tree.blockSignals(False)
        if selected and selected in self._items:
            self.select(selected, emit=False)
        self._update_buttons()
        self.node_selected.emit(self.selected_node())
        self.nodes_changed.emit()

    def _where(self, node_id: str) -> str:
        """The subprojects above a task: ``SEQ010 › SH0010``."""
        return " \u203a ".join(str(n.get("label", "")) for n in self.path_of(node_id)[:-1])

    def task_nodes_for(self, node: dict[str, Any]) -> list[dict[str, Any]]:
        """The tasks a task's menu acts on: every selected task when ``node`` is one of
        them, else ``node``."""
        picked = [n for n in self.selected_nodes() if n.get("kind") == "task"]
        return picked if any(n["id"] == node["id"] for n in picked) else [node]

    def set_conflicts(self, summary: str, texts: dict[str, list[str]]) -> None:
        """The line under the tree ("" hides it) and each conflicted node's sentences, shown
        as its tooltip."""
        self.conflict_button.setText(f"\u26a0  {summary}" if summary else "")
        self.conflict_button.setVisible(bool(summary))
        self.conflict_button.setToolTip("Click to go to the next one." if summary else "")
        for node_id, item in self._items.items():
            node = self.nodes[node_id]
            plain = _both(node) if node.get("kind") == "task" else _tooltip(node)
            if not node.get("conflicts"):
                item.setToolTip(0, plain)
                continue
            lines = texts.get(node_id) or [
                f"Two people changed its {field_name(f)} at the same time."
                for f in sorted(set(node["conflicts"]))
            ]
            head = [plain, ""] if plain else []
            item.setToolTip(0, "\n".join([*head, *lines, "", CONFLICT_HINT]))

    def select(self, node_id: str, emit: bool = True) -> None:
        item = self._items.get(node_id)
        if item is None and self.mine and node_id in self.nodes:
            self.set_mine(False)  # not one of My tasks: show it in the structure
            item = self._items.get(node_id)
        if item is None:
            return
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        if not emit:
            self.tree.blockSignals(True)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        if not emit:
            self.tree.blockSignals(False)
            self._update_buttons()

    def selected_node(self) -> dict[str, Any] | None:
        """The current node (the one clicked last) when it is selected, else the first."""
        current = self.tree.currentItem()
        if current is not None and current.isSelected():
            return current.data(0, NODE_ROLE)
        items = self.tree.selectedItems()
        return items[0].data(0, NODE_ROLE) if items else None

    def selected_nodes(self) -> list[dict[str, Any]]:
        """Every selected node, in tree order."""
        picked = {id(i) for i in self.tree.selectedItems()}
        return [
            self.nodes.get(item.data(0, NODE_ROLE)["id"], item.data(0, NODE_ROLE))
            for item in self._items.values()
            if id(item) in picked
        ]

    def task_targets(self) -> Any:
        """Where + Task makes a task: the selected subprojects (a list when several), the
        selected subproject, or the project root when nothing (or the root) is picked."""
        picked = [n for n in self.selected_nodes() if n["kind"] == "subproject"]
        if len(picked) > 1:
            return picked
        node = self.selected_node()
        if node is None:
            return self.root_node()
        return node

    def path_of(self, node_id: str | None) -> list[dict[str, Any]]:
        """The nodes from the top subproject down to ``node_id``."""
        out = []
        current = self.nodes.get(node_id or "")
        while current is not None and current["kind"] != "project":
            out.append(current)
            current = self.nodes.get(current.get("parent_id") or "")
        return list(reversed(out))

    # -- events --------------------------------------------------------------------------

    def _on_selection(self) -> None:
        self._update_buttons()
        self.node_selected.emit(self.selected_node())

    def structure_owner(self) -> str:
        """The tracker that owns this project's structure (TM5-145), or ""."""
        root = self.root_node()
        for link in (root or {}).get("trackers") or []:
            if link.get("drives_structure"):
                return str(link.get("label") or link.get("tracker") or "")
        return ""

    def _update_buttons(self) -> None:
        node = self.selected_node()
        has_project = self.root_node() is not None
        owner = self.structure_owner()
        add_tip = f"Managed by {owner}: add it there, then sync." if owner else ""
        self.add_subproject_action.setEnabled(
            has_project and not owner and (node is None or node["kind"] == "subproject")
        )
        picked = self.selected_nodes()
        self.add_task_action.setEnabled(
            has_project
            and not owner
            and (node is None or all(n["kind"] in ("project", "subproject") for n in picked))
        )
        self.add_subproject_action.setToolTip(add_tip)
        self.add_task_action.setToolTip(add_tip)
        self.add_button.setEnabled(
            self.add_subproject_action.isEnabled() or self.add_task_action.isEnabled()
        )
        self.add_button.setToolTip(add_tip or "New subproject or task")

    # -- moving and ordering (TM5-171) --------------------------------------------------

    def expanded_ids(self) -> list[str]:
        """The open nodes, to restore them next time (TM5-161)."""
        if self._all_expanded is not None:
            return sorted(self._all_expanded)
        return sorted(i for i, item in self._items.items() if item.isExpanded())

    def category_ids(self, task_id: str) -> list[str]:
        """The task's categories as the tree shows them (its order)."""
        item = self._items.get(task_id)
        if item is None:
            return []
        out = []
        for i in range(item.childCount()):
            node = item.child(i).data(0, NODE_ROLE)
            if node and node["kind"] == "category":
                out.append(node["id"])
        return out

    def category_step(self, category: dict[str, Any], step: int) -> list[str] | None:
        """The task's category order with ``category`` moved ``step`` places, or None."""
        ids = self.category_ids(category["parent_id"])
        if category["id"] not in ids:
            return None
        i = ids.index(category["id"])
        j = i + step
        if j < 0 or j >= len(ids):
            return None
        ids[i], ids[j] = ids[j], ids[i]
        return ids

    def drop_plan(
        self, source: dict[str, Any] | None, target: dict[str, Any] | None, where: str
    ) -> tuple[str, dict[str, Any], Any] | None:
        """What a drop of ``source`` on ``target`` means: ``("order", task, ids)``,
        ``("move", node, new parent)`` or None. ``where`` is above, below or on."""
        if source is None or source.get("deleted"):
            return None
        kind = source["kind"]
        if kind == "category":
            if target is None or target["kind"] != "category":
                return None
            if target["parent_id"] != source["parent_id"] or target["id"] == source["id"]:
                return None
            ids = [i for i in self.category_ids(source["parent_id"]) if i != source["id"]]
            at = ids.index(target["id"]) + (1 if where == "below" else 0)
            ids.insert(at, source["id"])
            task = self.nodes.get(source["parent_id"])
            return ("order", task, ids) if task else None
        if kind not in ("subproject", "task"):
            return None
        if target is None:
            parent = self.root_node()
        elif where == "on" and target["kind"] in ("project", "subproject"):
            parent = target
        elif target["kind"] in ("subproject", "task"):
            parent = self.nodes.get(target.get("parent_id") or "")
        else:
            return None
        if parent is None or parent["id"] in (source["id"], source.get("parent_id")):
            return None
        up = parent
        while up is not None:  # never into itself or below itself
            if up["id"] == source["id"]:
                return None
            up = self.nodes.get(up.get("parent_id") or "")
        return ("move", source, parent)

    def apply_drop(
        self, source: dict[str, Any] | None, target: dict[str, Any] | None, where: str
    ) -> None:
        plan = self.drop_plan(source, target, where)
        if plan is None:
            return
        if plan[0] == "order":
            self.order_categories.emit(plan[1], plan[2])
        elif not self.structure_owner():
            self.move_node.emit(plan[1], plan[2])

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        node = item.data(0, NODE_ROLE) if item else None
        if node is not None and node.get("kind") == "group":
            return  # a My tasks heading has no menu
        if item is not None and not item.isSelected():
            self.tree.setCurrentItem(item)
        elif item is None:
            self.tree.clearSelection()
        menu = self.build_menu(node)
        if self.menu_gate is not None:
            self.menu_gate(menu, node)  # greys out what the person may not do (TM5-124)
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(pos))

    #: ``extender(menu, node)`` adds the window's own entries to a task's menu.
    menu_extender = None
    #: ``save_extender(menu, node)`` puts Save New Work and New Work first on a task's or a
    #: category's menu.
    save_extender = None

    def _add_task_items(self, menu: QMenu, node: dict[str, Any]) -> None:
        """Assign to Me, Assign People... and Status, on every selected task (TM5-176)."""
        tasks = [n for n in self.task_nodes_for(node) if not n.get("deleted")]
        locked = next((str(n.get("locked_by")) for n in tasks if n.get("locked_by")), "")
        tip = f"Managed by {locked}: change it there, then sync." if locked else ""
        menu.addSeparator()
        if len(tasks) > 1:
            menu.addSection(f"{len(tasks)} tasks")
        mine = all(is_mine(n, self.me) for n in tasks)
        entries = [
            ("Assign to Me", lambda: self.assign_me.emit(tasks), not mine and bool(self.me)),
            ("Assign People...", lambda: self.assign_people.emit(tasks), True),
        ]
        for text, slot, enabled in entries:
            action = menu.addAction(text, slot)
            action.setEnabled(enabled and not locked)
            action.setToolTip(tip)
        status_menu = QMenu("Status", menu)
        current = {status_of(n) for n in tasks}
        for status in STATUSES:
            action = status_menu.addAction(
                status_icon(status),
                STATUS_LABELS[status],
                lambda s=status: self.set_task_status.emit(tasks, s),
            )
            action.setCheckable(True)
            action.setChecked(current == {status})
        status_menu.setEnabled(not locked)
        status_menu.setToolTip(tip)
        menu.addMenu(status_menu)
        menu.setToolTipsVisible(True)

    def build_menu(self, node: dict[str, Any] | None) -> QMenu:
        """The right-click menu for ``node``, or for the empty space under the tree."""
        menu = QMenu(self)
        kind = node["kind"] if node else None
        if kind == "group":
            return menu  # a My tasks heading: nothing to act on
        if node is not None and node.get("conflicts"):
            menu.addAction("Resolve Conflict...", lambda: self.resolve_conflict.emit(node))
            menu.addSeparator()
        if kind in ("task", "category") and self.save_extender is not None:
            self.save_extender(menu, node)
        owner = self.structure_owner()
        locked = str((node or {}).get("locked_by") or "")
        if node is None or kind == "subproject":
            target = node or self.root_node()
            action = menu.addAction("New subproject...", lambda: self.new_subproject.emit(target))
            action.setEnabled(not owner)
        if kind == "subproject" or (node is None and self.root_node() is not None):
            several = [n for n in self.selected_nodes() if n["kind"] == "subproject"]
            if node is None:
                target: Any = self.root_node()
                text = "New task at the project root..."
            elif len(several) > 1 and node in several:
                target, text = several, f"New task in {len(several)} subprojects..."
            else:
                target, text = node, "New task..."
            action = menu.addAction(text, lambda: self.new_task.emit(target))
            action.setEnabled(not owner)
        if kind == "task":
            action = menu.addAction("New category...", lambda: self.new_category.emit(node))
            action.setEnabled(not locked)
            if not node.get("deleted"):
                self._add_task_items(menu, node)
        if owner:
            menu.addSection(f"Structure managed by {owner}")
        if node is None and self.root_node() is not None:
            root = self.root_node()
            menu.addAction("Project Metadata...", lambda: self.edit_metadata.emit(root))
            add_locate_items(menu, "project", lambda what: self.locate.emit(root, what))
        if node is not None:
            menu.addSeparator()
            menu.addAction("Edit...", lambda: self.edit_node.emit(node))
            if kind == "task" and not node.get("deleted"):
                if is_omitted(node):
                    action = menu.addAction("Revive", lambda: self.revive_node.emit(node))
                    action.setToolTip(omitted_text(node.get("omitted")))
                else:
                    menu.addAction("Omit...", lambda: self.omit_node.emit(node))
            if kind in ("project", "subproject", "task") and not node.get("deleted"):
                menu.addAction("Edit Metadata...", lambda: self.edit_metadata.emit(node))
            if kind in ("subproject", "task") and not node.get("deleted"):  # TM5-171
                action = menu.addAction("Move to...", lambda: self.move_node.emit(node, None))
                action.setEnabled(not owner and not locked)
                action = menu.addAction("Duplicate...", lambda: self.duplicate_node.emit(node))
                action.setEnabled(not owner)
            if kind == "category" and not node.get("deleted"):
                for text, step in (("Move Up", -1), ("Move Down", 1)):
                    order = self.category_step(node, step)
                    action = menu.addAction(
                        text,
                        lambda o=order: self.order_categories.emit(
                            self.nodes[node["parent_id"]], o
                        ),
                    )
                    action.setEnabled(order is not None and not locked)
            menu.addSeparator()
            add_locate_items(menu, str(kind), lambda what: self.locate.emit(node, what))
            for link in (self.root_node() or {}).get("trackers") or []:
                menu.addAction(
                    f"Open in {link['label']}",
                    lambda n=link["tracker"]: self.open_in_tracker.emit(node, n),
                )
            if kind == "task" and not node.get("deleted") and self.menu_extender is not None:
                self.menu_extender(menu, node)  # Launch (TM5-174)
            menu.addSeparator()
            if node.get("deleted"):
                action = menu.addAction("Restore", lambda: self.restore_node.emit(node))
            else:
                action = menu.addAction("Delete...", lambda: self.delete_node.emit(node))
            action.setEnabled(not locked)
        return menu
