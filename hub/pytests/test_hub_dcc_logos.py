"""The DCCs' own logos (TM4's set plus Cinema 4D, ZBrush, Affinity): one per DCC, found
by any spelling of the DCC, muted for works never published, and on the launch menu, the
DCC bar and Settings."""

from __future__ import annotations

import os

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QComboBox

from tik_manager5_hub.dccs import KNOWN_DCCS
from tik_manager5_hub.views.dcc_bar import DccBar
from tik_manager5_hub.views.dcc_icons import LOGO_DIR, add_dcc_item, dcc_icon, dcc_logo, logo_path

#: The DCCs TM4 shipped a logo for (``tik_manager4/ui/theme/rc``): none may lose it.
TM4_LOGOS = (
    "maya",
    "houdini",
    "nuke",
    "blender",
    "3dsmax",
    "krita",
    "photoshop",  # not a DCC of TM5 (decision 0020), but imported TM4 works show it
    "substance",
    "mari",
    "katana",
    "gaffer",
    "trigger3",
)
#: Taken from the applications' own installed icons (TM4 had none for them).
NEW_LOGOS = ("cinema4d", "zbrush", "affinity")


def test_every_shipped_dcc_has_a_logo(qapp):
    for dcc in TM4_LOGOS + NEW_LOGOS:
        assert logo_path(dcc), dcc
        pixmap = dcc_logo(dcc)
        assert pixmap is not None and pixmap.width() >= 32, dcc


def test_logos_are_named_by_dcc_id():
    names = {os.path.splitext(f)[0] for f in os.listdir(LOGO_DIR) if f.endswith(".png")}
    assert names <= {*KNOWN_DCCS, "standalone", "photoshop"}


def test_any_spelling_of_a_dcc_finds_its_logo(qapp):
    assert logo_path("Maya") == logo_path("maya")
    assert logo_path("houdini_fx") == logo_path("houdini")
    assert logo_path("no_such_app") is None
    assert logo_path(None) is None
    assert dcc_icon("no_such_app") is None


def test_muted_logo_is_grey_and_faded(qapp):
    argb = QImage.Format.Format_ARGB32
    full = dcc_logo("houdini").toImage().convertToFormat(argb)  # orange
    muted = dcc_logo("houdini", muted=True).toImage().convertToFormat(argb)
    x, y = full.width() // 2, 2  # the orange square above the swirl
    color, grey = full.pixelColor(x, y), muted.pixelColor(x, y)
    assert color.red() != color.blue()
    assert grey.red() == grey.green() == grey.blue()
    assert grey.alpha() < color.alpha()
    assert dcc_logo("houdini", muted=True) is dcc_logo("houdini", muted=True)  # read once


def test_combo_items_carry_the_logo_and_the_id(qapp):
    combo = QComboBox()
    add_dcc_item(combo, "maya")
    add_dcc_item(combo, "no_such_app")
    assert combo.itemData(0) == "maya" and combo.itemText(0) == "Maya"
    assert not combo.itemIcon(0).isNull()
    assert combo.itemIcon(1).isNull()


def test_dcc_bar_shows_the_logo_beside_the_name(qtbot):
    bar = DccBar()
    qtbot.addWidget(bar)
    bar.set_dcc({"name": "maya", "version": "2027"})
    assert not bar.logo.isHidden() and not bar.logo.pixmap().isNull()
    bar.set_dcc({"name": "no_such_app"})
    assert bar.logo.isHidden()
