"""The bar that shows when the hub was opened from a DCC: the DCC, its open scene, and
TM4's scene buttons that run inside it (Increment Version, Create Preview, Publish Scene),
with the Tools menu of the DCC's extensions (TM5-154)."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton

from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dcc_icons import dcc_icon
from tik_manager5_hub.views.elided_label import ElidedLabel

__all__ = ["DccBar", "fill_tools_menu", "scene_text"]

_SCOPE_TEXT = {"builtin": "Tik Manager", "studio": "Studio", "project": "Project", "user": "Yours"}


def fill_tools_menu(menu: QMenu, tools: list[dict[str, Any]], run) -> int:
    """Put ``dcc.extensions``' entries into ``menu``, nested by their ``menu`` path
    (``Rigging/Checks``), in their order; ``run(name)`` runs one. A disabled entry says why
    in its tooltip. Returns how many entries were added."""
    for old in getattr(menu, "tik_submenus", []):
        old.deleteLater()
    menu.clear()
    menu.setToolTipsVisible(True)
    submenus: dict[str, QMenu] = {"": menu}

    def submenu(path: str) -> QMenu:
        if path not in submenus:
            parent_path, _, name = path.rpartition("/")
            parent = submenu(parent_path)
            child = QMenu(name, parent)
            child.setToolTipsVisible(True)
            parent.addMenu(child)
            submenus[path] = child
        return submenus[path]

    for tool in tools:
        path = "/".join(p.strip() for p in str(tool.get("menu") or "").split("/") if p.strip())
        target = submenu(path)
        label = str(tool.get("label") or tool.get("name"))
        dots = "..." if tool.get("previews") or tool.get("confirm") else ""
        action = target.addAction(label + dots, lambda n=tool["name"]: run(n))
        action.setEnabled(bool(tool.get("enabled", True)))
        scope = _SCOPE_TEXT.get(str(tool.get("scope") or ""), str(tool.get("scope") or ""))
        tip = tool.get("reason") or tool.get("description") or ""
        action.setToolTip(f"{tip}  ({scope})" if scope and tip else tip or scope)
    menu.tik_submenus = [m for p, m in submenus.items() if p]  # kept alive with the menu
    return len(tools)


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
            "Saving is refused. New Version keeps it as the next version of its work.",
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
    #: A Tools menu entry was picked: the extension's name.
    tool_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, "dccbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 10, 8)
        layout.setSpacing(10)
        self.dot = QLabel("●")
        set_role(self.dot, "live")
        self.logo = QLabel()  # the DCC's own logo, hidden for a DCC without one
        self.logo.hide()
        self.name = QLabel("")
        set_role(self.name, "appname")
        self.scene = QPushButton("")
        set_role(self.scene, "ghost")
        self.scene.setToolTip("Show the open scene's work version in the lists")
        self.scene.clicked.connect(self.show_scene_requested.emit)
        self.detail = ElidedLabel()
        set_role(self.detail, "muted")
        layout.addWidget(self.dot)
        layout.addWidget(self.logo)
        layout.addWidget(self.name)
        layout.addWidget(self.scene)
        layout.addWidget(self.detail, 1)
        self.inventory = QPushButton("Scene Inventory")
        set_role(self.inventory, "ghost")
        self.inventory.clicked.connect(self.inventory_requested.emit)
        layout.addWidget(self.inventory)
        self.tools = QPushButton("Tools")
        set_role(self.tools, "ghost")
        self.tools.setToolTip(
            "Tools for this application: project settings, inputs, and your studio's own"
        )
        self.tools_menu = QMenu(self.tools)
        self.tools.setMenu(self.tools_menu)
        self.tools.hide()  # shown once the DCC lists its tools
        layout.addWidget(self.tools)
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

    def set_tools(self, tools: list[dict[str, Any]], problem: str = "") -> None:
        """The Tools menu from ``dcc.extensions`` (filled each time it opens)."""
        if not fill_tools_menu(self.tools_menu, tools, self.tool_requested.emit):
            self.tools_menu.addAction(problem or "No tools for this application").setEnabled(False)

    def set_dcc(self, dcc: dict[str, Any]) -> None:
        self.name.setText(f"{display_name(dcc.get('name'))} {dcc.get('version') or ''}".strip())
        icon = dcc_icon(dcc.get("name"))
        if icon is not None:
            self.logo.setPixmap(icon.pixmap(18, 18))
        self.logo.setVisible(icon is not None)
        self.preview.setVisible(bool(dcc.get("can_preview")))

    def set_state(self, state: dict[str, Any] | None, *, busy: bool = False) -> None:
        title, detail = scene_text(state)
        self.scene.setText(title)
        behind = bool(state and (state.get("context") or {}).get("latest_text"))
        set_role(self.scene, "updates" if behind else "ghost")
        self.detail.setText(detail)
        is_work = bool(state and state.get("context"))
        # A read-only publish increments too: into the next version of its work.
        published = bool(state and not is_work and state.get("read_only"))
        self.scene.setEnabled(is_work)
        self.check.setEnabled(is_work and not busy)
        self.increment.setEnabled((is_work or published) and not busy)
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
        self.increment.setToolTip(
            "Save the read-only publish as the next work version of its work."
            if published
            else tip or "Save the open scene as the next work version."
        )
        self.publish.setToolTip(tip or "Validate, extract and publish the open work version.")
        self.preview.setToolTip(
            tip or "Playblast the open scene into a preview of its work version (all are kept)."
        )
