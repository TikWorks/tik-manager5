"""The DCCs' own logos, as Tik Manager 4 showed them: on work rows, the DCC bar, the
launch menu and the DCC pickers in Settings.

The images are in ``resources/dcc/<id>.png``, one per DCC id of ``tik_manager5.core.dccs``
(TM4's set, ``tik_manager4/ui/theme/rc``; Cinema 4D, ZBrush and Affinity from
the applications' own installed icons). A DCC without a logo gets ``None`` here, and
its caller shows the short text badge instead. Each image is read once and kept.
"""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtGui import QColor, QIcon, QImage, QPixmap

from tik_manager5_hub.dccs import display_name, normalise_dcc

__all__ = ["LOGO_DIR", "add_dcc_item", "dcc_icon", "dcc_logo", "logo_path"]

#: How much of a muted logo shows (a work never published).
MUTED_OPACITY = 0.55

LOGO_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "resources", "dcc")

_pixmaps: dict[str, QPixmap | None] = {}
_icons: dict[str, QIcon | None] = {}


def logo_path(dcc: str | None) -> str | None:
    """``.../resources/dcc/maya.png`` for ``"Maya"`` or ``"maya"``; ``None`` if it has none."""
    name = (dcc or "").strip().lower()
    if not name:
        return None
    key = normalise_dcc(name) or name
    path = os.path.join(LOGO_DIR, f"{key}.png")
    return path if os.path.isfile(path) else None


def dcc_logo(dcc: str | None, *, muted: bool = False) -> QPixmap | None:
    """The DCC's logo at its full size (draw it scaled), or ``None``. ``muted``: in greys
    and faded, for a work never published (the hollow grey tile of the text badge)."""
    key = (dcc or "").strip().lower()
    cache_key = f"{key}|muted" if muted else key
    if cache_key not in _pixmaps:
        if muted:
            full = dcc_logo(key)
            _pixmaps[cache_key] = _muted(full) if full is not None else None
        else:
            path = logo_path(key)
            pixmap = QPixmap(path) if path else None
            _pixmaps[key] = pixmap if pixmap is not None and not pixmap.isNull() else None
    return _pixmaps[cache_key]


def _muted(pixmap: QPixmap) -> QPixmap:
    """``pixmap`` in greys at ``MUTED_OPACITY``, its transparency kept. Once per DCC."""
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            grey = round(0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue())
            alpha = round(color.alpha() * MUTED_OPACITY)
            image.setPixelColor(x, y, QColor(grey, grey, grey, alpha))
    return QPixmap.fromImage(image)


def dcc_icon(dcc: str | None) -> QIcon | None:
    """The DCC's logo as an icon for menus, buttons and combo boxes, or ``None``."""
    key = (dcc or "").strip().lower()
    if key not in _icons:
        path = logo_path(key)
        _icons[key] = QIcon(path) if path else None
    return _icons[key]


def add_dcc_item(combo: Any, dcc: str) -> None:
    """Add ``dcc`` to a combo box: its logo (where it has one), its name, its id as data."""
    icon = dcc_icon(dcc)
    if icon is None:
        combo.addItem(display_name(dcc), dcc)
    else:
        combo.addItem(icon, display_name(dcc), dcc)
