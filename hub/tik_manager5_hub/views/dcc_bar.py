"""The bar that shows when the hub was opened from a DCC: the DCC, its open scene, and
TM4's scene buttons that run inside it (Increment Version, Create Preview, Publish Scene)."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton

from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.theme import set_role

__all__ = ["DccBar", "scene_text"]


def scene_text(state: dict[str, Any] | None) -> tuple[str, str]:
    """``("anim_Layout_blocking v002", "Sequences / SEQ010 / ...")`` for a ``dcc.state``."""
    if not state:
        return "", ""
    modified = " (unsaved changes)" if state.get("modified") else ""
    ctx = state.get("context")
    if ctx:
        number = ctx.get("number")
        name = ctx.get("work_name") or ctx.get("label") or ""
        title = f"{name} v{number:03d}" if isinstance(number, int) else str(name)
        path = [str(p) for p in ctx.get("path") or []]
        if ctx.get("category"):
            path.append(str(ctx["category"]))
        if ctx.get("latest_text"):  # someone saved a newer version (TM5-155)
            title += f", {ctx['latest_text']}"
        return title + modified, " / ".join(path)
    read_only = state.get("read_only")
    if read_only:  # a publish element opened read-only (TM5-166)
        return (
            str(read_only.get("label") or "read-only publish") + modified,
            "Saving is refused. Save New Work or Ingest Version keeps a copy as a work version.",
        )
    scene = state.get("scene") or ""
    title = os.path.basename(scene) if scene else "Untitled scene"
    return (
        title + modified,
        "Not a work yet: pick a category and Save New Work, or pick a work and Ingest Version.",
    )


class DccBar(QFrame):
    increment_requested = Signal()
    preview_requested = Signal()
    check_requested = Signal()
    publish_requested = Signal()
    show_scene_requested = Signal()
    inventory_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, "dccbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 10, 8)
        layout.setSpacing(10)
        self.dot = QLabel("●")
        set_role(self.dot, "live")
        self.name = QLabel("")
        set_role(self.name, "appname")
        self.scene = QPushButton("")
        set_role(self.scene, "ghost")
        self.scene.setToolTip("Show the open scene's work version in the lists")
        self.scene.clicked.connect(self.show_scene_requested.emit)
        self.detail = QLabel("")
        set_role(self.detail, "muted")
        layout.addWidget(self.dot)
        layout.addWidget(self.name)
        layout.addWidget(self.scene)
        layout.addWidget(self.detail, 1)
        self.inventory = QPushButton("Scene Inventory")
        set_role(self.inventory, "ghost")
        self.inventory.clicked.connect(self.inventory_requested.emit)
        layout.addWidget(self.inventory)
        self.check = QPushButton("Check Scene")
        set_role(self.check, "ghost")
        self.check.clicked.connect(self.check_requested.emit)
        layout.addWidget(self.check)
        self.increment = QPushButton("Increment Version")
        self.increment.clicked.connect(self.increment_requested.emit)
        self.preview = QPushButton("Create Preview")
        self.preview.clicked.connect(self.preview_requested.emit)
        self.preview.hide()  # shown when the DCC has a preview extractor
        self.publish = QPushButton("Publish Scene")
        set_role(self.publish, "primary")
        self.publish.clicked.connect(self.publish_requested.emit)
        layout.addWidget(self.increment)
        layout.addWidget(self.preview)
        layout.addWidget(self.publish)
        self.state: dict[str, Any] | None = None

    def set_dcc(self, dcc: dict[str, Any]) -> None:
        self.name.setText(f"{display_name(dcc.get('name'))} {dcc.get('version') or ''}".strip())
        self.preview.setVisible(bool(dcc.get("can_preview")))

    def set_state(self, state: dict[str, Any] | None, *, busy: bool = False) -> None:
        self.state = state
        title, detail = scene_text(state)
        self.scene.setText(title)
        behind = bool(state and (state.get("context") or {}).get("latest_text"))
        set_role(self.scene, "updates" if behind else "ghost")
        self.detail.setText(detail)
        is_work = bool(state and state.get("context"))
        self.scene.setEnabled(is_work)
        self.check.setEnabled(is_work and not busy)
        self.increment.setEnabled(is_work and not busy)
        self.preview.setEnabled(is_work and not busy)
        self.publish.setEnabled(is_work and not busy)
        updates = int((state or {}).get("updates") or 0)
        self.inventory.setText(
            f"{updates} update{'s' if updates != 1 else ''}" if updates else "Scene Inventory"
        )
        set_role(self.inventory, "updates" if updates else "ghost")
        self.inventory.setToolTip(
            f"{updates} publish version{'s' if updates != 1 else ''} in this scene "
            "are not the live one. Open the inventory to update them."
            if updates
            else "What this scene uses, which version, and what is out of date"
        )
        tip = "" if is_work else "Open or save a work version first."
        self.check.setToolTip(
            tip or "Compare the scene's fps, frame range and DCC version with the project."
        )
        self.increment.setToolTip(tip or "Save the open scene as the next work version.")
        self.publish.setToolTip(tip or "Validate, extract and publish the open work version.")
        self.preview.setToolTip(
            tip or "Playblast the open scene into a preview of its work version (all are kept)."
        )
