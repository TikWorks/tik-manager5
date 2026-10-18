"""A filter field with keyword pills, and the funnel menu of extra filters.

``FilterBar``: what is typed filters at once; Enter keeps it as a pill, so ``horse`` and
``camel`` can both be asked for (a row shows when it matches any of them); Backspace in
the empty field drops the newest pill. The idea is TikWorks' keyword filter bar.

``FilterMenu``: a small funnel button whose menu holds checkable filters (Mine, This
DCC...) and Clear all. Both turn bright yellow while they filter, so nobody mistakes a
filtered list for everything.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.theme import set_role

__all__ = ["FilterBar", "FilterMenu", "funnel_icon"]


class _Field(QLineEdit):
    """A line edit that keeps plain keys typed into it (a window's single-key shortcuts
    would otherwise take them) and says when Backspace hits an empty field."""

    backspace_on_empty = Signal()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride:
            mods = event.modifiers() & (
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.AltModifier
                | Qt.KeyboardModifier.MetaModifier
            )
            if not mods and event.text() and event.text().isprintable():
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.key() == Qt.Key.Key_Backspace and not self.text():
            self.backspace_on_empty.emit()
            return
        super().keyPressEvent(event)


class _Pill(QFrame):
    """One kept keyword, with a cross that removes it."""

    remove_clicked = Signal(str)

    def __init__(self, keyword: str, parent=None):
        super().__init__(parent)
        self.keyword = keyword
        set_role(self, "pill")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 1, 2, 1)
        layout.setSpacing(2)
        label = QLabel(keyword)
        set_role(label, "pill")
        layout.addWidget(label)
        close = QToolButton()
        close.setText("✕")
        close.setToolTip(f"Stop filtering for “{keyword}”")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        set_role(close, "pill-close")
        close.clicked.connect(lambda: self.remove_clicked.emit(self.keyword))
        layout.addWidget(close)


class FilterBar(QWidget):
    """A filter field plus a row of kept keywords (hidden while there are none)."""

    changed = Signal()

    def __init__(self, placeholder: str, tip: str = "", parent=None):
        super().__init__(parent)
        self.pills: list[_Pill] = []
        self.field = _Field()
        self.field.setPlaceholderText(placeholder)
        self.field.setClearButtonEnabled(True)
        self.field.setToolTip(
            "\n".join(
                t for t in (tip, "Enter keeps a word as a tag: rows matching any tag show.") if t
            )
        )
        set_role(self.field, "filter")
        self.pill_row = QWidget()
        self._pill_layout = QHBoxLayout(self.pill_row)
        self._pill_layout.setContentsMargins(0, 0, 0, 0)
        self._pill_layout.setSpacing(4)
        self._pill_layout.addStretch(1)
        self.pill_row.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.field)
        layout.addWidget(self.pill_row)
        self.field.textChanged.connect(lambda _t: self._changed())
        self.field.returnPressed.connect(self.commit)
        self.field.backspace_on_empty.connect(self._remove_last)

    # -- what it filters for ------------------------------------------------------------

    @property
    def keywords(self) -> list[str]:
        """The kept keywords, oldest first."""
        return [pill.keyword for pill in self.pills]

    def terms(self) -> list[str]:
        """Every keyword a row may match: the pills, then what is being typed."""
        typed = self.field.text().strip()
        return self.keywords + ([typed] if typed else [])

    def is_active(self) -> bool:
        return bool(self.terms())

    # -- editing ------------------------------------------------------------------------

    def text(self) -> str:
        return self.field.text()

    def setText(self, text: str) -> None:  # noqa: N802 - QLineEdit's name, for callers
        self.field.setText(text)

    def commit(self) -> None:
        """Keep the typed text as a pill (a keyword already kept just clears the field)."""
        keyword = self.field.text().strip()
        if not keyword:
            return
        self.field.blockSignals(True)
        self.field.clear()
        self.field.blockSignals(False)
        if keyword.lower() not in (k.lower() for k in self.keywords):
            pill = _Pill(keyword, self.pill_row)
            pill.remove_clicked.connect(self.remove)
            self._pill_layout.insertWidget(self._pill_layout.count() - 1, pill)
            self.pills.append(pill)
            self.pill_row.show()
        self._changed()

    def set_keywords(self, keywords) -> None:
        """Replace the pills with ``keywords`` (the field is left as it is)."""
        self._drop_pills()
        for keyword in keywords or ():
            keyword = str(keyword).strip()
            if keyword and keyword.lower() not in (k.lower() for k in self.keywords):
                pill = _Pill(keyword, self.pill_row)
                pill.remove_clicked.connect(self.remove)
                self._pill_layout.insertWidget(self._pill_layout.count() - 1, pill)
                self.pills.append(pill)
        self.pill_row.setVisible(bool(self.pills))
        self._changed()

    def remove(self, keyword: str) -> None:
        for pill in list(self.pills):
            if pill.keyword == keyword:
                self.pills.remove(pill)
                self._discard(pill)
                break
        self.pill_row.setVisible(bool(self.pills))
        self._changed()

    def clear(self, emit: bool = True) -> None:
        """Drop every pill and the typed text."""
        self._drop_pills()
        self.pill_row.hide()
        self.field.blockSignals(True)
        self.field.clear()
        self.field.blockSignals(False)
        self._show_state()
        if emit:
            self.changed.emit()

    def _remove_last(self) -> None:
        if self.pills:
            self.remove(self.pills[-1].keyword)

    def _drop_pills(self) -> None:
        for pill in self.pills:
            self._discard(pill)
        self.pills = []

    def _discard(self, pill: _Pill) -> None:
        self._pill_layout.removeWidget(pill)
        # Hidden first: a visible widget without a parent opens as its own window.
        pill.hide()
        pill.setParent(None)
        pill.deleteLater()

    def _changed(self) -> None:
        self._show_state()
        self.changed.emit()

    def _show_state(self) -> None:
        role = "filter-active" if self.is_active() else "filter"
        if self.field.property("role") != role:
            set_role(self.field, role)


class FilterMenu(QToolButton):
    """The funnel: checkable filters in a menu, Clear all at the end. Grey with nothing
    ticked; yellow, with how many are ticked, otherwise."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.options: dict[str, QAction] = {}
        self.menu_ = QMenu(self)
        self.menu_.setToolTipsVisible(True)
        self._clear_separator = self.menu_.addSeparator()
        self.clear_action = self.menu_.addAction("Clear all", self.clear)
        self.setMenu(self.menu_)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._show_state()

    def add_option(self, key: str, text: str, tip: str = "") -> QAction:
        """A checkable filter, listed above Clear all in the order added."""
        action = QAction(text, self)
        action.setCheckable(True)
        action.setToolTip(tip or text)
        action.toggled.connect(lambda _on: self._changed())
        action.changed.connect(self._show_state)  # enabled or shown
        self.menu_.insertAction(self._clear_separator, action)
        self.options[key] = action
        self._show_state()
        return action

    def active(self) -> list[str]:
        """The ticked filters that apply (shown and enabled)."""
        return [k for k, a in self.options.items() if self._applies(a)]

    def clear(self, emit: bool = True) -> None:
        for action in self.options.values():
            action.blockSignals(True)
            action.setChecked(False)
            action.blockSignals(False)
        self._show_state()
        if emit:
            self.changed.emit()

    @staticmethod
    def _applies(action: QAction) -> bool:
        return action.isChecked() and action.isEnabled() and action.isVisible()

    def _changed(self) -> None:
        self._show_state()
        self.changed.emit()

    def _show_state(self) -> None:
        on = [a for a in self.options.values() if self._applies(a)]
        palette = theme.current()
        self.setIcon(funnel_icon(palette.on_filtered if on else palette.muted))
        self.setText(str(len(on)) if on else "")
        self.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if on
            else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self.clear_action.setEnabled(bool(on))
        names = [a.text() for a in on]
        listed = ", ".join(a.text() for a in self.options.values() if a.isVisible())
        self.setToolTip(f"Filtered: {', '.join(names)}" if names else f"More filters: {listed}")
        role = "filter-menu-active" if on else "filter-menu"
        if self.property("role") != role:
            set_role(self, role)

    def restyle(self) -> None:
        """Redraw the icon in the current theme's colours."""
        self._show_state()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        # A theme switch sets the application palette: redraw the funnel in its colours.
        if event.type() == QEvent.Type.PaletteChange:
            self._show_state()
        super().changeEvent(event)


def funnel_icon(color: str, size: int = 16) -> QIcon:
    """A funnel drawn in ``color``, sharp at any screen scale."""
    icon = QIcon()
    for ratio in (1.0, 2.0):
        pixels = round(size * ratio)
        pixmap = QPixmap(pixels, pixels)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(pixels / 16, pixels / 16)
        path = QPainterPath()
        path.moveTo(QPointF(1.5, 2.5))
        path.lineTo(QPointF(14.5, 2.5))
        path.lineTo(QPointF(9.5, 8.5))
        path.lineTo(QPointF(9.5, 13.0))
        path.lineTo(QPointF(6.5, 14.5))
        path.lineTo(QPointF(6.5, 8.5))
        path.closeSubpath()
        painter.fillPath(path, QColor(color))
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        icon.addPixmap(pixmap)
    return icon
