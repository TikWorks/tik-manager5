"""The hub remembers its layout (TM5-161), mixed into ``MainWindow``.

Kept in ``hub.json`` under ``ui`` (``HubSettings`` keeps keys it does not know):

    "ui": {
      "geometry": [x, y, width, height], "maximized": false,
      "splitter": [300, 700, 400],
      "header": true, "dcc_bar": true, "density": "comfortable",
      "preview_send_to_review": false, "publish_send_to_review": false,
      "projects": {"<project id>": {"expanded": [ids], "show_deleted": false,
                                    "show_omitted": false, "selection": {...}}}
    }

Per-project state is keyed by the project record's id, never its path, so a remapped
drive, another OS's mount or a synced copy resumes the same way. The saved window
geometry is checked against the screens there are now (``safe_geometry``): a window
saved on a monitor that is gone comes back on one that is there, never off screen.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMenu

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["DENSITIES", "LayoutActions", "safe_geometry", "ui_state"]

DENSITIES = ("comfortable", "compact")
#: How many projects keep their own layout; the oldest is dropped first.
MAX_PROJECTS = 30
#: How much of a saved window must still be on a screen to be put back where it was.
_MIN_VISIBLE = 120


def ui_state(settings) -> dict[str, Any]:
    """The ``ui`` part of hub.json, created when missing."""
    ui = settings.extra.get("ui")
    if not isinstance(ui, dict):
        ui = {}
        settings.extra["ui"] = ui
    return ui


def safe_geometry(saved: Any, screens: Iterable[QRect]) -> QRect | None:
    """``saved`` ([x, y, w, h]) moved and shrunk to fit the screens there are now, or None
    when it is unusable. A window still mostly on a screen stays where it was; one whose
    screen is gone goes to the first screen, centred."""
    try:
        x, y, w, h = (int(v) for v in saved)
    except (TypeError, ValueError):
        return None
    screens = [s for s in screens if s.width() > 0 and s.height() > 0]
    if w < 200 or h < 150 or not screens:
        return None
    rect = QRect(x, y, w, h)
    for screen in screens:
        overlap = screen.intersected(rect)
        if overlap.width() >= _MIN_VISIBLE and overlap.height() >= _MIN_VISIBLE:
            target = screen
            break
    else:
        target = screens[0]
        rect.moveCenter(target.center())
    rect.setWidth(min(rect.width(), target.width()))
    rect.setHeight(min(rect.height(), target.height()))
    rect.moveLeft(max(target.left(), min(rect.left(), target.right() - rect.width() + 1)))
    rect.moveTop(max(target.top(), min(rect.top(), target.bottom() - rect.height() + 1)))
    return rect


def _screens() -> list[QRect]:
    return [s.availableGeometry() for s in QGuiApplication.screens()]


class LayoutActions:
    # -- the window -----------------------------------------------------------------------

    def restore_window_layout(self: MainWindow) -> None:
        """Put the window, the panes and the View toggles back as they were."""
        ui = ui_state(self.settings)
        rect = safe_geometry(ui.get("geometry"), _screens())
        if rect is not None:
            self.setGeometry(rect)
        self._restore_maximized = bool(ui.get("maximized"))
        sizes = ui.get("splitter")
        if isinstance(sizes, list) and len(sizes) == 3 and all(isinstance(s, int) for s in sizes):
            if all(s > 0 for s in sizes):
                self.body_split.setSizes(sizes)
        self.set_header_visible(ui.get("header", True) is not False, save=False)
        self.set_dcc_bar_wanted(ui.get("dcc_bar", True) is not False, save=False)
        self.set_density(str(ui.get("density") or "comfortable"), save=False)

    def save_window_layout(self: MainWindow) -> None:
        ui = ui_state(self.settings)
        maximized = self.isMaximized()
        if not maximized and not self.isMinimized():
            g = self.geometry()
            ui["geometry"] = [g.x(), g.y(), g.width(), g.height()]
        ui["maximized"] = maximized
        ui["splitter"] = list(self.body_split.sizes())
        ui["header"] = self.header_bar.isVisibleTo(self) if self.isVisible() else self._header_on
        ui["dcc_bar"] = self._dcc_bar_wanted
        ui["density"] = self.density
        self.save_project_layout()
        self.settings.save()

    def showEvent(self: MainWindow, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        if getattr(self, "_restore_maximized", False):
            self._restore_maximized = False
            self.showMaximized()

    # -- per project, by id --------------------------------------------------------------

    def _project_ui(self: MainWindow, project_id: str | None) -> dict[str, Any]:
        if not project_id:
            return {}
        projects = ui_state(self.settings).setdefault("projects", {})
        if not isinstance(projects, dict):
            projects = {}
            ui_state(self.settings)["projects"] = projects
        found = projects.get(project_id)
        return found if isinstance(found, dict) else {}

    def save_project_layout(self: MainWindow) -> None:
        """Note the open project's expanded nodes and tree toggles, under its id."""
        project_id = getattr(self, "project_id", None)
        if not project_id or not self.api.is_open:
            return
        projects = ui_state(self.settings).setdefault("projects", {})
        projects.pop(project_id, None)
        tree = self.tree_panel
        projects[project_id] = {
            "expanded": tree.expanded_ids(),
            "show_deleted": tree.show_deleted.isChecked(),
            "show_omitted": tree.show_omitted.isChecked(),
            "selection": self.settings.selection_for(self.api.project_root),
        }
        while len(projects) > MAX_PROJECTS:
            projects.pop(next(iter(projects)))

    def restore_project_layout(self: MainWindow, project_id: str | None) -> bool:
        """Before the tree is first drawn: its toggles and which nodes were open. Returns
        whether Show deleted was on (the tree must then be read with deleted nodes)."""
        saved = self._project_ui(project_id)
        tree = self.tree_panel
        expanded = saved.get("expanded")
        tree.restore_expanded = {str(i) for i in expanded} if isinstance(expanded, list) else None
        for box, key in ((tree.show_deleted, "show_deleted"), (tree.show_omitted, "show_omitted")):
            box.blockSignals(True)
            box.setChecked(bool(saved.get(key)))
            box.blockSignals(False)
        selection = saved.get("selection")
        if isinstance(selection, dict) and selection and self.api.is_open:
            if not self.settings.selection_for(self.api.project_root):
                # Opened from a path this hub never saw it at: resume by its id.
                self.settings.remember_selection(self.api.project_root, selection)
        return bool(saved.get("show_deleted"))

    # -- View menu -----------------------------------------------------------------------

    def build_view_menu(self: MainWindow, menu: QMenu | None = None) -> QMenu:
        menu = menu or QMenu(self)
        menu.clear()
        menu.addAction(self.refresh_action)
        menu.addSeparator()
        menu.addAction(self.tree_panel.show_deleted)
        menu.addAction(self.tree_panel.show_omitted)
        menu.addSeparator()
        header = menu.addAction("Show the Menu Bar", lambda: self.set_header_visible(False))
        header.setCheckable(True)
        header.setChecked(True)
        header.setToolTip("Ctrl+Shift+H shows it again")
        bar = menu.addAction(
            "Show the DCC Bar", lambda: self.set_dcc_bar_wanted(not self._dcc_bar_wanted)
        )
        bar.setCheckable(True)
        bar.setChecked(self._dcc_bar_wanted)
        menu.addSeparator()
        for name in DENSITIES:
            action = menu.addAction(name.title(), lambda n=name: self.set_density(n))
            action.setCheckable(True)
            action.setChecked(self.density == name)
        themes = menu.addMenu("Theme")
        for name in ("system", "dark", "light"):
            action = themes.addAction(name.title(), lambda n=name: self.set_theme(n))
            action.setCheckable(True)
            action.setChecked(self.settings.theme == name)
        menu.addSeparator()
        menu.addAction("Reset the Layout", self.reset_layout)
        return menu

    def set_header_visible(self: MainWindow, on: bool, *, save: bool = True) -> None:
        self._header_on = bool(on)
        self.header_bar.setVisible(self._header_on)
        if not self._header_on:
            self.set_status("The menu bar is hidden: Ctrl+Shift+H shows it again.")
        if save:
            ui_state(self.settings)["header"] = self._header_on
            self.settings.save()

    def toggle_header(self: MainWindow) -> None:
        self.set_header_visible(not self._header_on)

    def set_dcc_bar_wanted(self: MainWindow, on: bool, *, save: bool = True) -> None:
        """Show the DCC bar when a DCC is attached (it never shows without one)."""
        self._dcc_bar_wanted = bool(on)
        self.dcc_bar_holder.setVisible(self._dcc_bar_wanted and bool(self.api.dcc))
        if save:
            ui_state(self.settings)["dcc_bar"] = self._dcc_bar_wanted
            self.settings.save()

    def set_density(self: MainWindow, name: str, *, save: bool = True) -> None:
        """Comfortable or compact: the panes' margins and the tree's rows."""
        self.density = name if name in DENSITIES else "comfortable"
        compact = self.density == "compact"
        # Panes meet at hairlines in both densities; compact tightens margins, rows,
        # indents and thumbnails, so it shows clearly more on screen.
        self.tree_panel.tree.setIndentation(12 if compact else 16)
        self.tree_panel.tree.itemDelegate().compact = compact
        self.tree_panel.layout().setContentsMargins(*((6, 6, 6, 4) if compact else (10, 10, 10, 8)))
        self.tree_panel.tree.doItemsLayout()
        self.works_panel.set_compact(compact)
        self.setProperty("density", self.density)
        if save:
            ui_state(self.settings)["density"] = self.density
            self.settings.save()

    def reset_layout(self: MainWindow) -> None:
        ui = ui_state(self.settings)
        for key in ("geometry", "maximized", "splitter", "header", "dcc_bar", "density"):
            ui.pop(key, None)
        self.settings.save()
        self.showNormal()
        self.resize(1440, 880)
        self.body_split.setSizes([300, 700, 400])
        self.set_header_visible(True, save=False)
        self.set_dcc_bar_wanted(True, save=False)
        self.set_density("comfortable", save=False)
        self.set_status("The layout is back to how it started")
