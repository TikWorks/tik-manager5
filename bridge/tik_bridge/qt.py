"""A minimal Qt shim: PySide6 first, then PySide2.

Importing this module never fails. When neither binding is installed,
``QtCore``, ``QtGui`` and ``QtWidgets`` are placeholders that raise
``QtUnavailable`` the moment anything is looked up on them, so the error
appears only when a UI is actually built.

Set ``TIK_QT_API`` to ``PySide6`` or ``PySide2`` to force a binding.

Differences between the two bindings that the bridge hits are smoothed here:

- ``QAction`` and ``QShortcut`` moved from ``QtWidgets`` to ``QtGui`` in Qt 6.
- ``exec_()`` is ``exec()`` in PySide6 (``exec_`` is deprecated there).
- ``wrap_instance`` wraps a DCC's main window pointer with the right shiboken.
- ``QtCore.Qt`` enums: Qt 6 wants the scoped form (``Qt.AlignmentFlag.AlignLeft``);
  ``qt_enum`` resolves either form on both bindings.
"""

from __future__ import annotations

import importlib
import os

__all__ = [
    "QT_API",
    "QT6",
    "QtUnavailable",
    "QtCore",
    "QtGui",
    "QtWidgets",
    "Signal",
    "Slot",
    "QAction",
    "available",
    "require",
    "exec_",
    "qt_enum",
    "wrap_instance",
]

_BINDINGS = ("PySide6", "PySide2")


class QtUnavailable(ImportError):
    """Neither PySide6 nor PySide2 can be imported."""


class _Missing:
    """Stands in for a Qt module or class when no binding is installed."""

    def __init__(self, name: str, reason: str):
        self.__name = name
        self.__reason = reason

    def __getattr__(self, attr):
        raise QtUnavailable(
            "Tik Manager's panel needs PySide6 or PySide2, and neither could be imported "
            "(%s). Looked up %s.%s." % (self.__reason, self.__name, attr)
        )

    def __call__(self, *args, **kwargs):
        raise QtUnavailable(
            "Tik Manager's panel needs PySide6 or PySide2 (%s). Tried to use %s."
            % (self.__reason, self.__name)
        )

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "<missing Qt: %s>" % self.__name


def _load():
    forced = os.environ.get("TIK_QT_API", "").strip()
    order = [forced] if forced else list(_BINDINGS)
    errors = []
    for name in order:
        if name not in _BINDINGS:
            errors.append("TIK_QT_API=%r is not one of %s" % (name, ", ".join(_BINDINGS)))
            continue
        try:
            core = importlib.import_module(name + ".QtCore")
            gui = importlib.import_module(name + ".QtGui")
            widgets = importlib.import_module(name + ".QtWidgets")
        except Exception as exc:  # ImportError, or a broken binding (missing libGL, ...)
            errors.append("%s: %s" % (name, exc))
            continue
        return name, core, gui, widgets, "; ".join(errors)
    return None, None, None, None, "; ".join(errors) or "no binding found"


QT_API, _core, _gui, _widgets, _reason = _load()
QT6 = QT_API == "PySide6"

if QT_API is None:
    QtCore = _Missing("QtCore", _reason)
    QtGui = _Missing("QtGui", _reason)
    QtWidgets = _Missing("QtWidgets", _reason)
    Signal = _Missing("Signal", _reason)
    Slot = _Missing("Slot", _reason)
    QAction = _Missing("QAction", _reason)
else:
    QtCore = _core
    QtGui = _gui
    QtWidgets = _widgets
    Signal = QtCore.Signal
    Slot = QtCore.Slot
    QAction = QtGui.QAction if QT6 else QtWidgets.QAction


def available() -> bool:
    """True if a Qt binding imported."""
    return QT_API is not None


def require() -> None:
    """Raise ``QtUnavailable`` with the import errors if no binding imported."""
    if QT_API is None:
        raise QtUnavailable(
            "Tik Manager's panel needs PySide6 or PySide2, and neither could be imported: "
            + _reason
        )


def exec_(obj, *args):
    """Run a dialog, menu or application event loop on either binding."""
    method = getattr(obj, "exec", None) or obj.exec_
    return method(*args)


def qt_enum(scope: str, member: str):
    """``qt_enum("AlignmentFlag", "AlignLeft")``: the scoped enum, or the old flat one."""
    require()
    qt = QtCore.Qt
    group = getattr(qt, scope, None)
    if group is not None and hasattr(group, member):
        return getattr(group, member)
    return getattr(qt, member)


def wrap_instance(pointer, base=None):
    """Wrap a raw widget pointer (a DCC's main window) as a Qt object."""
    require()
    shiboken = importlib.import_module("shiboken6" if QT6 else "shiboken2")
    return shiboken.wrapInstance(int(pointer), base or QtWidgets.QWidget)
