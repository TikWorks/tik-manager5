"""Small widgets shared by the main window and its dialogs, styled as Tik Manager 4's.

Python 3.9 syntax. Qt comes from ``tik_bridge.qt``; nothing here is built at import time.
"""

from __future__ import annotations

import os
from typing import Optional, Sequence

from tik_bridge import qt

__all__ = [
    "THEME_DIR",
    "RC_DIR",
    "ORANGE",
    "icon",
    "pixmap",
    "style_sheet",
    "TikButton",
    "TikIconButton",
    "HeaderLabel",
    "ResolvedText",
    "HorizontalSeparator",
    "VerticalSeparator",
    "ColumnHeader",
    "FilterWidget",
    "enum",
    "ask",
    "tell",
]

THEME_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "theme")
RC_DIR = os.path.join(THEME_DIR, "rc")
ORANGE = "#ff8d1c"

#: The coloured line under each column header, as TM4 draws them.
SUBPROJECT_COLOR = (221, 160, 221)
TASK_COLOR = (0, 255, 255)
WORK_COLOR = (174, 215, 91)
VERSION_COLOR = (255, 180, 60)

_BUTTON_STYLE = """
QPushButton {{
    color: {text};
    background-color: {background};
    border-width: 1px;
    border-color: {border};
    border-style: solid;
    padding: 5px;
    font-size: 12px;
    border-radius: {radius};
}}
QPushButton:hover {{
    background-color: {hover};
    border: 1px solid #ff8d1c;
}}
QPushButton:disabled {{
    color: #505050;
    background-color: #303030;
    border: 1px solid #1e1e1e;
    padding: 5px;
    font-size: 12px;
}}
QPushButton:pressed {{
    background-color: #ff8d1c;
    border: 1px solid #ff8d1c;
}}
"""


def icon(name: str):
    """A ``QIcon`` from ``theme/rc`` (``name`` with or without ``.png``)."""
    if not name.endswith(".png"):
        name += ".png"
    return qt.QtGui.QIcon(os.path.join(RC_DIR, name))


def pixmap(name: str):
    if not name.endswith(".png"):
        name += ".png"
    return qt.QtGui.QPixmap(os.path.join(RC_DIR, name))


def style_sheet() -> str:
    """TM4's ``tikManager.qss`` with its ``rc:`` images pointed at ``theme/rc``."""
    with open(os.path.join(THEME_DIR, "tikManager.qss"), encoding="utf-8") as handle:
        text = handle.read()
    return text.replace('url("rc:', 'url("%s/' % RC_DIR.replace("\\", "/"))


def enum(owner, scope: str, member: str):
    """``enum(QFrame, "Shape", "HLine")``: Qt 6's scoped enum, or Qt 5's flat one."""
    group = getattr(owner, scope, None)
    if group is not None and hasattr(group, member):
        return getattr(group, member)
    return getattr(owner, member)


def _rgb(color) -> str:
    if isinstance(color, (tuple, list)):
        return "rgb(%d, %d, %d)" % tuple(color)
    return str(color)


class TikButton(qt.QtWidgets.QPushButton if qt.available() else object):  # type: ignore[misc]
    """TM4's grey rounded button with an orange hover."""

    def __init__(
        self,
        text: str = "",
        parent=None,
        background: str = "#404040",
        text_color: str = "#b1b1b1",
        radius: str = "4px",
    ):
        super().__init__(text, parent)
        self._colors = (text_color, background)
        self.setFont(qt.QtGui.QFont("Arial", 10))
        self._apply(radius)

    def _apply(self, radius: str) -> None:
        text_color, background = self._colors
        hover = qt.QtGui.QColor(background).lighter(110).name()
        self.setStyleSheet(
            _BUTTON_STYLE.format(
                text=text_color, background=background, border="#1e1e1e", hover=hover, radius=radius
            )
        )


class TikIconButton(TikButton):
    """A square or round button holding one icon (refresh, info, view...)."""

    def __init__(
        self,
        icon_name: str,
        size: int = 22,
        icon_size: Optional[int] = None,
        circle: bool = True,
        parent=None,
    ):
        super().__init__("", parent)
        self.setFixedSize(size, size)
        self._apply("%dpx" % (size // 2) if circle else "4px")
        self.setIcon(icon(icon_name))
        if icon_size:
            self.setIconSize(qt.QtCore.QSize(icon_size, icon_size))


class HeaderLabel(qt.QtWidgets.QLabel if qt.available() else object):  # type: ignore[misc]
    """A dialog's big coloured title ("New Work", "New Version")."""

    def __init__(self, text: str, color: str = "orange", parent=None):
        super().__init__(text, parent)
        self.setStyleSheet("font-size: 14pt; font-weight: bold; color: %s;" % color)


class ResolvedText(qt.QtWidgets.QLabel if qt.available() else object):  # type: ignore[misc]
    """A selectable line showing a resolved path or file name."""

    def __init__(self, text: str = "", color: str = "gray", parent=None):
        super().__init__(text, parent)
        self.setTextInteractionFlags(qt.qt_enum("TextInteractionFlag", "TextSelectableByMouse"))
        self.setStyleSheet("color: %s;" % color)
        self.setWordWrap(True)


class HorizontalSeparator(qt.QtWidgets.QLabel if qt.available() else object):  # type: ignore[misc]
    def __init__(self, color=(100, 100, 100), height: int = 1, parent=None):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setStyleSheet("background-color: %s; border: none;" % _rgb(color))


class VerticalSeparator(qt.QtWidgets.QLabel if qt.available() else object):  # type: ignore[misc]
    def __init__(self, color=(100, 100, 100), width: int = 2, height: int = 30, parent=None):
        super().__init__(parent)
        self.setFixedWidth(width)
        self.setFixedHeight(height)
        self.setStyleSheet("background-color: %s;" % _rgb(color))


class ColumnHeader(qt.QtWidgets.QWidget if qt.available() else object):  # type: ignore[misc]
    """A column's bold title, a refresh button on the right and TM4's coloured line under it.
    ``refresh_btn`` is the button."""

    def __init__(self, title: str, color, parent=None):
        super().__init__(parent)
        layout = qt.QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        row = qt.QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.label = qt.QtWidgets.QLabel(title, self)
        self.label.setStyleSheet("font-size: 14px; font-weight: bold;")
        row.addWidget(self.label)
        row.addStretch()
        self.refresh_btn = TikIconButton("refresh", size=18, icon_size=14, parent=self)
        self.refresh_btn.setToolTip("Refresh")
        row.addWidget(self.refresh_btn)
        layout.addLayout(row)
        layout.addWidget(HorizontalSeparator(color, parent=self))


class FilterWidget(qt.QtWidgets.QWidget if qt.available() else object):  # type: ignore[misc]
    """TM4's filter line under a list. ``textChanged`` is the line edit's signal."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = qt.QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.line = qt.QtWidgets.QLineEdit(self)
        self.line.setPlaceholderText("Filter")
        self.line.setClearButtonEnabled(True)
        layout.addWidget(self.line)
        self.textChanged = self.line.textChanged


def ask(parent, title: str, text: str, buttons: Sequence[str] = ("Yes", "No")) -> str:
    """A question box; returns the clicked button's text."""
    widgets = qt.QtWidgets
    box = widgets.QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    made = {}
    for label in buttons:
        made[box.addButton(label, enum(widgets.QMessageBox, "ButtonRole", "AcceptRole"))] = label
    qt.exec_(box)
    return made.get(box.clickedButton(), buttons[-1])


def tell(
    parent, title: str, text: str, critical: bool = False, details: Sequence[str] = ()
) -> None:
    """An information (or error) box, with ``details`` under "Show Details"."""
    widgets = qt.QtWidgets
    box = widgets.QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(enum(widgets.QMessageBox, "Icon", "Critical" if critical else "Information"))
    if details:
        box.setDetailedText("\n".join(details))
    qt.exec_(box)
