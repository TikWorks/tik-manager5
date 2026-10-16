"""One registry of the hub's commands, their shortcuts and when they apply (TM5-161).

Each ``Command`` becomes a ``QAction`` on the main window, so its shortcut works anywhere
in the hub; the same registry fills Help > Keyboard Shortcuts and the Ctrl+K command
palette, so every command is reachable from the keyboard and listed in one place.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from tik_manager5_hub.theme import set_role

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["COMMANDS", "Command", "CommandPalette", "ShortcutsDialog", "ShortcutActions"]


@dataclass(frozen=True)
class Command:
    id: str
    text: str
    #: The ``MainWindow`` method it runs (no arguments).
    run: str
    shortcut: str = ""
    #: The ``MainWindow`` method saying whether it applies now; None: always.
    when: str | None = None
    group: str = "General"
    #: False: the key belongs to a pane (Enter and Space in the version list), which
    #: handles it itself; the registry only lists it.
    bound: bool = True


COMMANDS: tuple[Command, ...] = (
    Command("refresh", "Refresh", "refresh", "F5", "has_project"),
    Command("search", "Find a Work", "focus_search", "Ctrl+F", "has_project"),
    Command("palette", "All Commands...", "show_palette", "Ctrl+K"),
    Command(
        "open",
        "Open the Selected Version",
        "open_selected",
        "Return",
        "has_version",
        "Versions",
        bound=False,
    ),
    Command("info", "Version Info...", "info_selected", "Ctrl+I", "has_version", "Versions"),
    Command(
        "copy_path",
        "Copy the Selected Path",
        "copy_selected_path",
        "Ctrl+Shift+C",
        "has_selection",
        "Versions",
    ),
    Command(
        "open_folder",
        "Open the Selected Folder",
        "open_selected_folder",
        "Ctrl+E",
        "has_selection",
        "Versions",
    ),
    Command(
        "delete",
        "Delete the Selection...",
        "delete_selected",
        "Delete",
        "has_selection",
        "Versions",
    ),
    Command(
        "preview",
        "Show the Thumbnail",
        "view_thumbnail",
        "Space",
        "has_version",
        "Versions",
        bound=False,
    ),
    Command(
        "increment", "Increment Version", "increment_version", "Ctrl+S", "can_increment", "DCC"
    ),
    Command("save_new", "Save New Work...", "save_new_work", "Ctrl+Shift+S", "has_dcc", "DCC"),
    Command("publish", "Publish...", "publish_scene", "Ctrl+P", "can_increment", "DCC"),
    Command("launch", "Launch a DCC...", "show_launch_menu", "", "has_project", "DCC"),
    Command("send_all", "Send All to Studio", "send_all", "", "has_project", "Local Work"),
    Command("plugins", "Plugins...", "show_plugins", "", "has_project", "General"),
    Command("projects", "Set Project...", "choose_project", "Ctrl+O"),
    Command("settings", "Settings...", "open_settings", "Ctrl+,"),
    Command("header", "Show or Hide the Header", "toggle_header", "Ctrl+Shift+H", None, "View"),
    Command("shortcuts", "Keyboard Shortcuts", "show_shortcuts", "F1", None, "Help"),
    Command("docs", "Documentation", "open_documentation", "", None, "Help"),
    Command("report", "Report a Problem...", "report_problem", "", None, "Help"),
    Command("diagnostics", "Copy Diagnostics", "copy_diagnostics", "", None, "Help"),
    Command("save_diagnostics", "Save Diagnostics...", "save_diagnostics", "", None, "Help"),
    Command("logs", "Show Log Folder", "show_log_folder", "", None, "Help"),
    Command("updates", "Check for Updates...", "check_for_updates", "", None, "Help"),
    Command("about", "About Tik Manager", "show_about", "", None, "Help"),
)


class ShortcutActions:
    """Mixed into ``MainWindow``: the registry's actions and the checks they use."""

    def install_commands(self: MainWindow) -> None:
        self.command_actions: dict[str, QAction] = {}
        for command in COMMANDS:
            action = QAction(command.text, self)
            if command.shortcut and command.bound:
                action.setShortcut(QKeySequence(command.shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            action.triggered.connect(lambda _=False, c=command: self.run_command(c.id))
            self.addAction(action)
            self.command_actions[command.id] = action

    def command(self: MainWindow, command_id: str) -> Command:
        return next(c for c in COMMANDS if c.id == command_id)

    def command_applies(self: MainWindow, command: Command) -> bool:
        if command.when is None:
            return True
        try:
            return bool(getattr(self, command.when)())
        except Exception:  # noqa: BLE001 - a rule that cannot tell means "not now"
            return False

    def _typing(self: MainWindow) -> bool:
        focus = QApplication.focusWidget()
        return isinstance(focus, QLineEdit) or (
            focus is not None and focus.inherits("QPlainTextEdit")
        )

    def run_command(self: MainWindow, command_id: str) -> bool:
        """Run a registry command when it applies; False (and a status line) when not."""
        command = self.command(command_id)
        if command.shortcut == "Delete" and self._typing():
            return False
        if not self.command_applies(command):
            self.set_status(f"{command.text}: not available here.", error=True)
            return False
        getattr(self, command.run)()
        return True

    # -- the rules ------------------------------------------------------------------------

    def has_project(self: MainWindow) -> bool:
        return bool(self.api.is_open)

    def has_version(self: MainWindow) -> bool:
        return self.api.is_open and self.works_panel.selected_version() is not None

    def has_selection(self: MainWindow) -> bool:
        return self.api.is_open and self._selected_record() is not None

    def has_dcc(self: MainWindow) -> bool:
        return bool(self.api.dcc) and self.api.is_open

    def can_increment(self: MainWindow) -> bool:
        return self.has_dcc() and bool((self.dcc_state or {}).get("context"))

    # -- what they do --------------------------------------------------------------------

    def _selected_record(self: MainWindow) -> tuple[str, dict[str, Any]] | None:
        """What a keyboard command acts on: the focused pane's selection."""
        focus = QApplication.focusWidget()
        tree = self.tree_panel.tree
        if focus is tree or (focus is not None and tree.isAncestorOf(focus)):
            node = self.tree_panel.selected_node()
            return ("node", node) if node else None
        version = self.works_panel.selected_version()
        if version is not None and focus is self.works_panel.versions:
            return ("version", version)
        work = self.works_panel.selected_work()
        if work is not None and focus is self.works_panel.works:
            return ("work", work)
        if version is not None:
            return ("version", version)
        node = self.tree_panel.selected_node()
        return ("node", node) if node else None

    def focus_search(self: MainWindow) -> None:
        if not self.header_bar.isVisible():
            self.set_header_visible(True)
        self.search.setFocus()
        self.search.selectAll()

    def open_selected(self: MainWindow) -> None:
        self.open_version(self.works_panel.selected_version())

    def info_selected(self: MainWindow) -> None:
        version = self.works_panel.selected_version()
        if version is not None:
            self.show_info(version)

    def copy_selected_path(self: MainWindow) -> None:
        picked = self._selected_record()
        if picked is not None:
            kind = picked[1].get("kind")
            self.locate(picked[1]["id"], "copy_file" if kind == "work_version" else "copy_folder")

    def open_selected_folder(self: MainWindow) -> None:
        picked = self._selected_record()
        if picked is not None:
            self.locate(picked[1]["id"], "open")

    def delete_selected(self: MainWindow) -> None:
        """Delete (always with its confirm) what the focused pane has selected."""
        picked = self._selected_record()
        if picked is None:
            return
        what, record = picked
        if what == "node":
            if record["kind"] != "project" and not record.get("deleted"):
                self.delete_node(record)
        elif what == "work":
            if not record.get("deleted"):
                self._work_state(record, "delete")
        elif not record.get("deleted"):
            self._delete_or_restore_version(record)

    def send_all(self: MainWindow) -> None:
        """Send every version saved on this machine (local work, TM5-131..137)."""
        self.send_versions(None)

    def show_palette(self: MainWindow) -> None:
        palette = CommandPalette(self)
        self.command_palette = palette
        palette.exec()

    def show_shortcuts(self: MainWindow) -> None:
        dialog = ShortcutsDialog(self)
        self.shortcuts_dialog = dialog
        dialog.exec()


def _key_text(shortcut: str) -> str:
    return (
        QKeySequence(shortcut).toString(QKeySequence.SequenceFormat.NativeText) if shortcut else ""
    )


class ShortcutsDialog(QDialog):
    """Help > Keyboard Shortcuts: the registry, grouped."""

    def __init__(self, window: MainWindow):
        super().__init__(window)
        self.setWindowTitle("Keyboard Shortcuts")
        self.resize(520, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        title = QLabel("Keyboard Shortcuts")
        set_role(title, "title")
        layout.addWidget(title)
        hint = QLabel("Ctrl+K lists every command; type to find one.")
        set_role(hint, "muted")
        layout.addWidget(hint)
        self.tree = QTreeWidget()
        self.tree.setObjectName("shortcuts")
        self.tree.setHeaderLabels(["Command", "Keys"])
        self.tree.setRootIsDecorated(False)
        groups: dict[str, list[Command]] = {}
        for command in COMMANDS:
            groups.setdefault(command.group, []).append(command)
        for group, commands in groups.items():
            head = QTreeWidgetItem(self.tree, [group.upper(), ""])
            head.setFirstColumnSpanned(True)
            font = head.font(0)
            font.setBold(True)
            head.setFont(0, font)
            head.setFlags(Qt.ItemFlag.ItemIsEnabled)
            for command in commands:
                QTreeWidgetItem(self.tree, [command.text, _key_text(command.shortcut)])
        self.tree.header().resizeSection(0, 300)
        layout.addWidget(self.tree, 1)


class CommandPalette(QDialog):
    """Ctrl+K: every command, filtered as you type; Enter runs the highlighted one."""

    def __init__(self, window: MainWindow):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle("All Commands")
        self.resize(520, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Type a command")
        self.filter.textChanged.connect(self.refill)
        self.filter.returnPressed.connect(self.run_current)
        layout.addWidget(self.filter)
        self.list = QListWidget()
        self.list.setObjectName("palette")
        self.list.itemActivated.connect(lambda _item: self.run_current())
        layout.addWidget(self.list, 1)
        self.refill()

    def refill(self, _text: str = "") -> None:
        needle = self.filter.text().strip().casefold()
        self.list.clear()
        for command in COMMANDS:
            if command.id == "palette":
                continue
            if needle and needle not in f"{command.group} {command.text}".casefold():
                continue
            keys = _key_text(command.shortcut)
            item = QListWidgetItem(f"{command.text}" + (f"    {keys}" if keys else ""))
            item.setData(Qt.ItemDataRole.UserRole, command.id)
            applies = self.window_.command_applies(command)
            if not applies:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip("Not available here")
            self.list.addItem(item)
        for i in range(self.list.count()):
            if self.list.item(i).flags() & Qt.ItemFlag.ItemIsEnabled:
                self.list.setCurrentRow(i)
                break

    def run_current(self) -> None:
        item = self.list.currentItem()
        if item is None or not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        command_id = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        self.window_.run_command(command_id)


def palette_commands(window: MainWindow) -> list[tuple[str, bool]]:
    """(text, applies) of every command, for tests and the palette."""
    return [(c.text, window.command_applies(c)) for c in COMMANDS]
