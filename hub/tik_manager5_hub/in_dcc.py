"""The hub's small dialogs inside a DCC's own Qt, without starting a hub process.

A DCC whose Python can run the hub (3.11+ with PySide6: Maya 2025 and later) shows the
version picker and Save New Work for a file the DCC writes itself (Trigger's data) right
in its own process: no new Python, no second Qt, no project opened from cold each time.
The engine runs in process too (``api.local_api``), one per project, kept, so the second
dialog on a project opens at once.

The dialogs look like the hub's (``theme.apply_theme_to``), parented to the DCC's main
window; the DCC keeps its own look. ``tik_bridge.picker`` uses this when it can and
starts ``tik-hub --pick`` / ``--new-work`` otherwise (an older DCC Python).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QWidget

from tik_manager5_hub import data_work
from tik_manager5_hub.api import HubApi, local_api
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.theme import apply_theme_to
from tik_manager5_hub.views.picker_dialog import PickerDialog

__all__ = ["ask_new_work", "ask_slots", "choose_project", "last_project", "main_window", "pick"]

#: One in-process engine per project root, kept open.
_APIS: dict[str, HubApi] = {}


def _api(root: str) -> HubApi:
    api = _APIS.get(root)
    if api is None:
        api = local_api()
        api.hello()
        api.open_project(root)
        _APIS[root] = api
    return api


def last_project() -> str | None:
    """The project the artist used last: the quick Save New Work's last, else the one
    the hub opened last (its recent list's first); None when there is neither."""
    from tik_manager5_hub.views.quick_save import last_project as last_quick_save

    remembered = last_quick_save()
    if remembered:
        return remembered
    recent = HubSettings.load().recent_projects
    return recent[0] if recent else None


def choose_project(parent: QWidget | None = None) -> str | None:
    """No project known at all: ask the artist for one (the dialogs' **Set project…**),
    or None when they cancel. A dialog never refuses for want of a project."""
    root = QFileDialog.getExistingDirectory(
        parent if parent is not None else main_window(), "Which Tik Manager project?"
    )
    return root or None


def main_window() -> QWidget | None:
    """The DCC's main window: the widget named ``MayaWindow``, else the active window,
    else the first visible top-level window."""
    app = QApplication.instance()
    if app is None:
        return None
    tops = [w for w in app.topLevelWidgets() if isinstance(w, QWidget)]
    for widget in tops:
        if widget.objectName() == "MayaWindow":
            return widget
    return app.activeWindow() or next((w for w in tops if w.isVisible()), None)


def _host(parent: QWidget | None) -> QWidget:
    """A hidden widget under the DCC's window that carries the hub's look to the dialogs
    it parents."""
    host = QWidget(parent if parent is not None else main_window())
    host.hide()
    apply_theme_to(host, HubSettings.load().theme)
    return host


def ask_new_work(
    root: str,
    dcc: str,
    category_id: str,
    name: str = "",
    parent: QWidget | None = None,
    file_format: str = "",
) -> dict[str, Any] | None:
    """The quick Save New Work for a ``dcc`` file (``data_work``), in this process: where
    the artist chose (``root``: the project, this one unless they picked another), the
    name and notes, or None when cancelled. No ``root`` asks for a project first."""
    root = root or last_project() or choose_project(parent)
    if not root:
        return None
    api = _api(root)
    host = _host(parent)
    try:
        return data_work.ask(
            api,
            dcc,
            category_id,
            name,
            file_format,
            parent=host,
            projects=HubSettings.load().recent_projects,
            open_project=_api,
        )
    finally:
        host.deleteLater()


def ask_slots(
    root: str,
    tool: str,
    slots: list[dict[str, Any]],
    name: str = "",
    parent: QWidget | None = None,
) -> dict[str, Any] | None:
    """The slots window (``data_work.ask_slots``), in this process: where each of
    ``tool``'s works goes in ``root``, or None when cancelled. No ``root`` asks for a
    project first."""
    root = root or last_project() or choose_project(parent)
    if not root:
        return None
    api = _api(root)
    host = _host(parent)
    try:
        return data_work.ask_slots(api, tool, slots, name, parent=host)
    finally:
        host.deleteLater()


def pick(
    root: str,
    kind: str = "",
    extensions=(),
    published_only: bool = False,
    parent: QWidget | None = None,
    current: dict[str, Any] | None = None,
    roles=(),
) -> dict[str, Any] | None:
    """The version picker on ``root``, in this process: the chosen version (as
    ``tik-hub --pick`` prints it), or None when cancelled. ``current`` is the version
    the caller holds now; the hub's recent projects can be picked from too. No ``root``
    asks for a project first."""
    root = root or last_project() or choose_project(parent)
    if not root:
        return None
    api = _api(root)
    host = _host(parent)
    try:
        dialog = PickerDialog(
            api,
            kind,
            list(extensions),
            parent=host,
            published_only=published_only,
            current=current,
            projects=HubSettings.load().recent_projects,
            open_project=_api,
            roles=roles,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted and not dialog.chosen:
            return None
        return dialog.chosen
    finally:
        host.deleteLater()
