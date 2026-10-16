"""The scroll-wheel guard (TM5-165): scrolling a form never changes a value by accident.

TM4 guarded some of its combo boxes one by one. Here one application-wide event filter
ignores the wheel over any combo box or spin box that does not have the keyboard focus, and
hands the event to the widget under it, so the page scrolls instead. Click a field (or tab
to it) and the wheel changes it as usual.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox, QWidget

__all__ = ["WheelGuard", "guard_focus", "install_wheel_guard"]


class WheelGuard(QObject):
    """Drops wheel events on unfocused combo boxes and spin boxes; the parent scrolls."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt's name
        kind = event.type()
        if kind not in (QEvent.Type.Wheel, QEvent.Type.Polish):
            return False
        if not isinstance(watched, (QComboBox, QAbstractSpinBox)):
            return False
        if kind == QEvent.Type.Polish:
            # Qt gives a spin box the focus on the wheel (WheelFocus) before any filter
            # sees the event; a click or tab only, so "has focus" means it was picked.
            guard_focus(watched)
            return False
        if watched.hasFocus():
            return False
        # The scroll area (or whatever holds the field) gets the wheel instead.
        event.ignore()
        return True


def install_wheel_guard(app: QApplication | None = None) -> WheelGuard | None:
    """Install the guard on ``app`` (the running application) once; returns it."""
    app = app or QApplication.instance()  # type: ignore[assignment]
    if app is None:
        return None
    guard = getattr(app, "tik_wheel_guard", None)
    if guard is None:
        guard = WheelGuard(app)
        app.installEventFilter(guard)
        app.tik_wheel_guard = guard  # type: ignore[attr-defined]
    return guard


def guard_focus(widget: QWidget) -> None:
    """Let ``widget`` take focus by click or tab only, never by the wheel, so the guard's
    "has focus" means the person picked it."""
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
