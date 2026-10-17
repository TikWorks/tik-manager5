"""Open folder, Copy path, Copy id and Copy link for any record (TM5-159).

``add_locate_items`` puts the same "Open folder" and "Copy" submenu on the tree's, the
works' and the versions' right-click menus. ``LocateActions.locate`` asks the sidecar's
``paths.of`` where the record is (from the names it was created with, so a renamed record
still opens its real folder) and opens or copies it.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMenu

from tik_manager5_hub.api import HubError
from tik_manager5_hub.dccs import reveal

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

#: What the Copy submenu copies, by ``paths.of`` key, in menu order.
COPY_ITEMS = (
    ("copy_file", "File path"),
    ("copy_folder", "Folder path"),
    ("copy_relative", "Path in the project"),
    ("copy_id", "Id"),
    ("copy_link", "tik:// link"),
)

#: The kinds that have a file of their own (a work version's scene file).
HAS_FILE = ("work_version",)


def add_locate_items(menu: QMenu, kind: str, emit: Callable[[str], Any]) -> QMenu:
    """Add "Open folder" and a "Copy" submenu to ``menu``; each calls ``emit(what)``.
    Returns the Copy submenu, so a caller can add more (an element's path)."""
    menu.addAction("Open folder", lambda: emit("open"))
    copy = QMenu("Copy", menu)
    menu.addMenu(copy)
    copy.setObjectName("copy_menu")
    for what, text in COPY_ITEMS:
        if what == "copy_file" and kind not in HAS_FILE:
            continue
        copy.addAction(text, lambda w=what: emit(w))
    return copy


def copy_text(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


class LocateActions:
    """Mixed into ``MainWindow``."""

    def locate(self: MainWindow, record_id: str, what: str = "open") -> dict[str, Any] | None:
        """Open or copy where ``record_id`` is. Returns the ``paths.of`` answer."""
        try:
            where = self.api.call("paths.of", record_id=record_id)
        except HubError as exc:
            self.fail(exc, "Could not find where it is")
            return None
        label = where.get("label") or where.get("kind") or "it"
        if what == "open":
            folder = where.get("abs_folder") or ""
            file = where.get("abs_file") or ""
            target = file if file and os.path.exists(file) else folder
            if not os.path.exists(target):
                note = f"{folder} is not on disk yet: opened the nearest folder that is."
                self.set_status(note, error=True)
            else:
                self.set_status(f"Opened the folder of {label}")
            try:
                reveal(target)
            except OSError as exc:
                self.fail(exc, "Could not open the folder")
            return where
        text = {
            "copy_file": where.get("abs_file"),
            "copy_folder": where.get("abs_folder"),
            "copy_relative": where.get("file") or where.get("folder") or ".",
            "copy_id": where.get("id"),
            "copy_link": where.get("link"),
        }.get(what)
        if not text:
            self.set_status(f"{label} has nothing to copy there.", error=True)
            return where
        copy_text(str(text))
        self.set_status(f"Copied {text}")
        return where

    def add_locate_menu(self: MainWindow, menu: QMenu, record_id: str, kind: str) -> QMenu:
        """``add_locate_items`` for a works-pane record (a work or a version)."""
        menu.addSeparator()
        return add_locate_items(menu, kind, lambda what: self.locate(record_id, what))
