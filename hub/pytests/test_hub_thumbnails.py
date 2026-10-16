"""Thumbnails in the hub (TM5-151): replace from a screen region or a file, the lightbox,
letterboxing, and type cards for file works."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPixmap


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def _png(path, width=320, height=100, color="red"):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    assert image.save(str(path))
    return str(path)


def _show_anim(window, info):
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    return window.works_panel.selected_version()


def test_replace_from_a_file_and_a_screen_region(window, project, monkeypatch, tmp_path):
    from tik_manager5_hub import actions

    root, info = project
    window.open_project(str(root))
    window.settle()
    version = _show_anim(window, info)
    menu = _actions(window.build_version_menu(version))
    assert "View Thumbnail" in menu
    replace = _actions(menu["Replace Thumbnail"].menu())
    assert list(replace) == ["From a Screen Region...", "From a File..."]  # no DCC here

    picked = _png(tmp_path / "board.bmp")
    monkeypatch.setattr(actions.QFileDialog, "getOpenFileName", lambda *a, **k: (picked, ""))
    assert window.replace_thumbnail(version, "file")
    window.settle()
    version = window.works_panel.selected_version()
    assert version["thumb"].endswith(".jpg") and "_thumbnail_" in version["thumb"]
    # A real JPEG, converted from the BMP and fitted in the thumbnail resolution (TM5-165).
    assert QImage(version["thumb"]).width() == 220

    region = QImage(40, 30, QImage.Format.Format_RGB32)
    region.fill(QColor("blue"))
    monkeypatch.setattr(actions, "grab_region", lambda _window: region)
    assert window.replace_thumbnail(version, "screen")
    window.settle()
    version = window.works_panel.selected_version()
    assert QImage(version["thumb"]).size().width() == 40
    caption = window.thumbnail_caption(version)
    assert caption.startswith("from a screen region, by ") and caption.endswith("2 earlier kept")

    monkeypatch.setattr(actions, "grab_region", lambda _window: None)  # Esc
    assert not window.replace_thumbnail(version, "screen")


def test_the_lightbox_steps_through_the_versions(window, project, monkeypatch):
    from tik_manager5_hub.views.thumbnail_tools import Lightbox

    root, info = project
    window.open_project(str(root))
    window.settle()
    version = _show_anim(window, info)
    monkeypatch.setattr(Lightbox, "exec", lambda self: 0)
    box = window.view_thumbnail(version)
    assert box.current()["version"]["id"] == version["id"]
    assert box.caption.text().startswith("anim_Animation_main v006  (1 of 6)")
    assert "saved with the version, by " in box.caption.text()
    assert not box.item.pixmap().isNull()
    box.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
    )
    assert box.current()["version"]["number"] == 5
    box.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier)
    )
    box.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier)
    )
    assert box.index == 0  # stops at the ends


def test_region_grabber_crops_at_the_device_pixel_ratio(qtbot):
    from tik_manager5_hub.views.thumbnail_tools import RegionGrabber

    shot = QPixmap(400, 200)
    shot.fill(QColor("green"))
    shot.setDevicePixelRatio(2.0)
    grabber = RegionGrabber(shot, QRect(0, 0, 200, 100))
    qtbot.addWidget(grabber)
    image = grabber.crop(QRect(10, 10, 50, 20))
    assert (image.width(), image.height()) == (100, 40)


def test_prepare_image_keeps_animations_and_makes_jpegs(tmp_path):
    from tik_manager5_hub.views.thumbnail_tools import MAX_SIDE, prepare_image

    big = _png(tmp_path / "huge.png", 4000, 1000)
    path, made = prepare_image(big)
    assert made and path.endswith(".jpg")
    assert QImage(path).width() == MAX_SIDE
    (tmp_path / "notes.txt").write_text("hello")
    try:
        prepare_image(str(tmp_path / "notes.txt"))
    except ValueError as exc:
        assert "not an image" in str(exc)
    else:
        raise AssertionError("a text file is not an image")


def test_file_works_show_their_image_or_a_type_card(window, project, dialogs, tmp_path):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"])
    window.settle()
    sheet = tmp_path / "sheet.png"
    _png(sheet)
    notes = tmp_path / "brief.txt"
    notes.write_text("the brief")
    dialogs.answers = [{"name": "sheet"}]
    window.work_from_file([str(sheet)])
    window.settle()
    sheet_version = window.works_panel.selected_version()
    assert sheet_version["thumb"] and sheet_version["card"] == "PNG"
    dialogs.answers = [{"name": "brief"}]
    window.work_from_file([str(notes)])
    window.settle()
    brief = window.works_panel.selected_version()
    assert brief["thumb"] is None and brief["card"] == "TXT"
    assert window.details._preview_label.text() == "TXT\nv001"
