"""Small pieces the details panel is built from (TM5-181): a notice row, a fold that
remembers whether it is open, the play button on the thumbnail, an element's pop-up and a
button with a menu beside it.

The panel says only what matters; these keep the rest one click away."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.display import human_size

__all__ = [
    "FOLDS",
    "ElementInfo",
    "FoldSection",
    "NoticeRow",
    "avatar",
    "icon",
    "icon_button",
    "lay_out_now",
    "play_badge",
    "split_button",
]

#: Whether each fold is open, by key, for this hub session.
FOLDS: dict[str, bool] = {}

_TONES = {"info": "notice", "warning": "notice-warning", "danger": "notice-danger"}


def lay_out_now(parent: QWidget) -> None:
    """Show and place what was just added to ``parent`` before anything is painted.

    Qt shows a widget added to a visible parent, and lays it out, in events of their own. A
    paint that comes first draws the panel without its new widgets and the rest in their
    places, which flickers (TM5-200)."""
    shown = Qt.FindChildOption.FindDirectChildrenOnly
    for child in parent.findChildren(QWidget, options=shown):
        # Hidden on purpose stays hidden; not shown yet is what a new widget is.
        asked = child.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide)
        if child.isHidden() and not asked and not child.isWindow():
            child.show()
    # Also the requests these send on, up to the scroll area.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)


def _path(name: str) -> QPainterPath:
    """A 24 x 24 stroke drawing."""
    path = QPainterPath()
    if name == "play":
        path.moveTo(7, 4)
        path.lineTo(20, 12)
        path.lineTo(7, 20)
        path.closeSubpath()
    elif name == "info":
        path.addEllipse(QPointF(12, 12), 9, 9)
        path.moveTo(12, 11)
        path.lineTo(12, 16.5)
        path.addEllipse(QPointF(12, 7.6), 0.4, 0.4)
    elif name == "pencil":
        path.moveTo(4, 20)
        path.lineTo(8, 20)
        path.lineTo(19, 9)
        path.lineTo(15, 5)
        path.lineTo(4, 16)
        path.closeSubpath()
    elif name == "star":
        points = [
            (12, 3), (14.8, 8.7), (21, 9.6), (16.5, 14), (17.6, 20.2),
            (12, 17.3), (6.4, 20.2), (7.5, 14), (3, 9.6), (9.2, 8.7),
        ]  # fmt: skip
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        path.closeSubpath()
    elif name == "chevron-right":
        path.moveTo(9, 6)
        path.lineTo(15, 12)
        path.lineTo(9, 18)
    elif name == "chevron-down":
        path.moveTo(6, 9)
        path.lineTo(12, 15)
        path.lineTo(18, 9)
    return path


def icon(name: str, color: str | None = None, size: int = 16, fill: bool = False) -> QIcon:
    """A small stroke icon in ``color`` (the theme's text colour by default)."""
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    pen = QPen(QColor(color or theme.current().text), 2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QColor(color or theme.current().text) if fill else Qt.BrushStyle.NoBrush)
    painter.drawPath(_path(name))
    painter.end()
    return QIcon(pixmap)


def icon_button(name: str, tip: str, object_name: str, size: int = 26) -> QPushButton:
    """A borderless square button showing one icon."""
    button = QPushButton()
    button.setObjectName(object_name)
    button.setIcon(icon(name, theme.current().muted))
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.setFixedSize(size, size)
    set_role(button, "icon")
    return button


def play_badge(parent: QWidget) -> QPushButton:
    """The round play button on a thumbnail's bottom-left corner; its caller places it."""
    button = QPushButton(parent)
    button.setObjectName("play_preview")
    button.setIcon(icon("play", "#ffffff", 14, fill=True))
    button.setToolTip("Play the preview")
    button.setAccessibleName("Play the preview")
    button.setFixedSize(36, 36)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setStyleSheet(
        "QPushButton { background: rgba(12, 14, 18, 190); border: 1px solid "
        "rgba(255,255,255,40); border-radius: 18px; padding: 0; min-width: 0; }"
        "QPushButton:hover { background: rgba(12, 14, 18, 235); border-color: #ff8a00; }"
        "QPushButton::menu-indicator { image: none; width: 0; }"
    )
    return button


def split_button(
    text: str,
    role: str,
    actions: Sequence[tuple[str, Callable[[], Any] | None, bool] | None],
) -> tuple[QPushButton, QPushButton]:
    """A main button and a narrow ▾ button whose menu holds ``actions``: ``(text, slot,
    enabled)`` entries, None for a separator. Lay the two out side by side, no gap."""
    main = QPushButton(text)
    set_role(main, role)
    more = QPushButton()
    more.setIcon(icon("chevron-down", theme.current().on_accent if role == "primary" else None))
    more.setFixedWidth(30)
    set_role(more, f"{role}-more" if role == "primary" else "small")
    menu = QMenu(more)
    for entry in actions:
        if entry is None:
            menu.addSeparator()
            continue
        label, slot, enabled = entry
        action = menu.addAction(label)
        action.setEnabled(bool(enabled))
        if slot is not None:
            action.triggered.connect(lambda _=False, s=slot: s())
    more.setMenu(menu)
    return main, more


class NoticeRow(QFrame):
    """One thing worth knowing about the version, said in one line: someone has it open,
    it has issues, its file is missing."""

    def __init__(
        self,
        text: str,
        tone: str = "info",
        lead: QWidget | None = None,
        trail: QWidget | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        set_role(self, _TONES.get(tone, "notice"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 7, 10, 7)
        outer.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(10)
        if lead is not None:
            row.addWidget(lead, 0, Qt.AlignmentFlag.AlignVCenter)
        self.text_label = QLabel(text)
        self.text_label.setWordWrap(True)
        self.text_label.setMinimumWidth(1)
        set_role(self.text_label, "" if tone == "info" else tone)
        row.addWidget(self.text_label, 1)
        if trail is not None:
            row.addWidget(trail, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(row)
        #: Rows or buttons under the line (an issue list).
        self.extra = QVBoxLayout()
        self.extra.setSpacing(4)
        outer.addLayout(self.extra)


class FoldSection(QWidget):
    """A header that opens and closes the rows under it; its summary says what is inside.
    Whether it is open is remembered by ``key`` for the session (``FOLDS``)."""

    toggled = Signal(str, bool)

    def __init__(
        self,
        key: str,
        title: str,
        summary: Sequence[tuple[str, str]],
        opened: bool,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.key = key
        self.setObjectName(key)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header = QPushButton()
        self.header.setObjectName(f"fold:{key}")
        set_role(self.header, "fold")
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        line = QHBoxLayout(self.header)
        line.setContentsMargins(4, 0, 4, 0)
        line.setSpacing(8)
        self.chevron = QLabel()
        self.chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        line.addWidget(self.chevron)
        name = QLabel(title)
        set_role(name, "fold-title")
        name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        line.addWidget(name, 1)
        self.summary_row = QHBoxLayout()
        self.summary_row.setSpacing(4)
        line.addLayout(self.summary_row)
        self.header.setMinimumHeight(36)
        self.header.clicked.connect(lambda: self.set_open(not self.is_open(), user=True))
        outer.addWidget(self.header)
        self.content = QWidget()
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(24, 2, 4, 10)
        self.body.setSpacing(3)
        outer.addWidget(self.content)
        self._parts: list[str] = []
        self.set_summary(summary)
        self._open = not opened  # so set_open draws
        self.set_open(opened)

    def set_summary(self, parts: Sequence[tuple[str, str]]) -> None:
        while self.summary_row.count():
            widget = self.summary_row.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self._parts = [text for text, _role in parts]
        for index, (text, role) in enumerate(parts):
            label = QLabel(("· " if index else "") + text)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            set_role(label, f"fold-{role}" if role else "fold-muted")
            self.summary_row.addWidget(label)

    def summary_text(self) -> str:
        return " · ".join(self._parts)

    def is_open(self) -> bool:
        return self._open

    def set_open(self, opened: bool, user: bool = False) -> None:
        if opened == self._open:
            return
        self._open = opened
        self.content.setVisible(opened)
        name = "chevron-down" if opened else "chevron-right"
        self.chevron.setPixmap(icon(name, theme.current().muted, 12).pixmap(12, 12))
        if user:
            FOLDS[self.key] = opened
            self.toggled.emit(self.key, opened)


class ElementInfo(QFrame):
    """What a published element is: its size, what made it, frames, path, and View / Copy
    path / Open folder. Shown as a pop-up from the element card's ``i``."""

    view = Signal(str)
    reveal = Signal(str)

    def __init__(
        self,
        element: dict[str, Any],
        lines: Sequence[str] = (),
        parent: QWidget | None = None,
    ):
        super().__init__(parent, Qt.WindowType.Popup)
        set_role(self, "popup")
        self.setObjectName("element_info")
        self.setFixedWidth(300)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(6)
        head = QHBoxLayout()
        role = QLabel(str(element.get("role", "")))
        set_role(role, "badge")
        head.addWidget(role)
        name = QLabel(str(element.get("path", "")).replace("\\", "/").rsplit("/", 1)[-1])
        name.setMinimumWidth(1)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        set_role(name, "strong")
        head.addWidget(name, 1)
        size = human_size(element.get("size"))
        if size:
            label = QLabel(size)
            set_role(label, "muted")
            head.addWidget(label)
        layout.addLayout(head)
        for text in lines:
            if text:
                label = QLabel(text)
                label.setWordWrap(True)
                set_role(label, "muted")
                layout.addWidget(label)
        path = str(element.get("abs_path") or "")
        if path:
            shown = QLabel(path.replace("\\", "\\​").replace("/", "/​"))
            shown.setWordWrap(True)
            shown.setMinimumWidth(1)
            shown.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            set_role(shown, "mono")
            layout.addWidget(shown)
        missing = element.get("exists", True) is False
        if missing:
            gone = QLabel("Missing on disk.")
            set_role(gone, "danger")
            layout.addWidget(gone)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for key, text, enabled, slot in (
            ("element_view", "View", bool(path) and not missing, lambda: self.view.emit(path)),
            ("element_copy", "Copy path", bool(path), lambda: _copy(path)),
            ("element_folder", "Open folder", bool(path), lambda: self.reveal.emit(path)),
        ):
            button = QPushButton(text)
            button.setObjectName(key)
            set_role(button, "small")
            button.setEnabled(enabled)
            button.clicked.connect(slot)
            button.clicked.connect(self.close)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)


def _copy(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


def avatar(text: str) -> QLabel:
    """A person's initials in a small round badge."""
    label = QLabel(text)
    label.setFixedSize(24, 24)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    set_role(label, "avatar")
    return label
