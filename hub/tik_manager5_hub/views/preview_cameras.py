"""The cameras of Create Preview (TM5-152): every camera the DCC's preview extractor sees,
each one ticked or not. With no camera listed the DCC picks (every camera it has)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from tik_manager5_hub.theme import set_role

__all__ = ["PreviewCameras"]


class PreviewCameras(QWidget):
    changed = Signal()

    def __init__(self, cameras: Sequence[str], selected: Sequence[str], parent=None):
        super().__init__(parent)
        self.listed = [str(c) for c in cameras]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(4)
        title = QLabel("CAMERAS")
        set_role(title, "section")
        layout.addWidget(title)
        self.list = QListWidget()
        self.list.setObjectName("preview_cameras")
        chosen = set(selected or cameras)
        for camera in self.listed:
            item = QListWidgetItem(camera.split("|")[-1] or camera)
            item.setToolTip(camera)
            item.setData(Qt.ItemDataRole.UserRole, camera)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if camera in chosen else Qt.CheckState.Unchecked
            )
            self.list.addItem(item)
        rows = max(1, min(len(self.listed), 5))
        self.list.setFixedHeight(rows * 24 + 8)
        self.list.itemChanged.connect(lambda _item: self.changed.emit())
        if self.listed:
            layout.addWidget(self.list)
        else:
            self.list.hide()
            hint = QLabel("No camera found to list: the preview uses every camera it has.")
            hint.setWordWrap(True)
            set_role(hint, "muted")
            layout.addWidget(hint)

    def chosen(self) -> list[str]:
        """The ticked cameras (full names), in the DCC's order."""
        out = []
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return out

    def set_checked(self, camera: str, checked: bool) -> None:
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == camera:
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
