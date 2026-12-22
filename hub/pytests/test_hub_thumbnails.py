"""Thumbnails in the hub (TM5-151): replace from a screen region or a file, the lightbox,
letterboxing, and type cards for file works."""

from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPixmap


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def _png(path, width=320, height=100, color="red"):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    assert image.save(str(path))
    return str(path)


def _gif(path):
    """A 1 x 1 animated GIF of two frames (Qt cannot write GIFs)."""
    head = b"GIF89a" + bytes([1, 0, 1, 0, 0x80, 0, 0]) + bytes([0, 0, 0, 255, 255, 255])
    loop = b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"

    def frame(data):
        image = b"\x2c" + bytes([0, 0, 0, 0, 1, 0, 1, 0, 0]) + bytes([2, 2]) + data + b"\x00"
        return b"\x21\xf9\x04\x00\x0a\x00\x00\x00" + image

    path.write_bytes(head + loop + frame(b"\x44\x01") + frame(b"\x4c\x01") + b"\x3b")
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
    assert list(replace) == [
        "Re-take from the DCC View",
        "Snapshot a Screen Region...",
        "Use an Image or GIF File...",
        "Paste Image",
    ]
    # No DCC here: re-take shows, greyed, so the artist knows it exists.
    assert not replace["Re-take from the DCC View"].isEnabled()

    picked = _png(tmp_path / "board.bmp", 1200, 400)
    started = []

    def pick(_parent, _title, folder, _filter):
        started.append(folder)
        return picked, ""

    monkeypatch.setattr(actions.QFileDialog, "getOpenFileName", pick)
    assert window.replace_thumbnail(version, "file")
    # The next pick starts where this one was found, never in the DCC's install folder.
    assert window.thumbnail_folder() == str(tmp_path)
    window.settle()
    version = window.works_panel.selected_version()
    assert version["thumb"].endswith(".jpg") and "_thumbnail_" in version["thumb"]
    # A real JPEG, converted from the BMP and fitted in the thumbnail resolution (TM5-165).
    assert QImage(version["thumb"]).width() == 960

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


def test_a_closed_lightbox_animates_nothing(qtbot, tmp_path):
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QMovie

    from tik_manager5_hub.views.thumbnail_tools import Lightbox

    items = [{"path": _gif(tmp_path / f"{n}.gif"), "title": n} for n in ("a", "b")]
    box = Lightbox(items)
    qtbot.addWidget(box)
    first = box.movie
    assert first.state() == QMovie.MovieState.Running
    box.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
    )
    assert first.state() == QMovie.MovieState.NotRunning
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert box.findChildren(QMovie) == [box.movie]  # the stepped-off movie is freed
    shown = box.movie
    box.accept()
    assert box.movie is None and shown.state() == QMovie.MovieState.NotRunning
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert box.findChildren(QMovie) == []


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


def test_the_details_thumbnail_carries_its_own_options(window, project, monkeypatch, tmp_path):
    """TM4 kept the options on the thumbnail: hover buttons, a right-click menu, drops."""
    from PySide6.QtCore import QMimeData, QUrl

    root, info = project
    window.open_project(str(root))
    window.settle()
    version = _show_anim(window, info)
    preview = window.details._preview_label
    assert list(preview.buttons) == ["screen", "file"]  # no DCC: no Re-take button
    assert preview.acceptDrops()
    menu = _actions(window.thumbnail_menu(version))
    assert list(menu)[0] == "View Full Frame"
    assert "Snapshot a Screen Region..." in menu and "Use an Image or GIF File..." in menu

    # An animated GIF dropped on it becomes the thumbnail, as it is.
    gif = _gif(tmp_path / "turntable.gif")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(gif)])
    assert preview.dropped_image(mime) == os.path.normpath(gif)  # backslashes on Windows
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "notes.txt"))])
    assert preview.dropped_image(mime) == ""
    preview.replace_requested.emit("file", gif)
    window.settle()
    version = window.works_panel.selected_version()
    assert version["thumb"].endswith(".gif")
    assert window.thumbnail_caption(version).startswith("from a file, by ")

    # It plays while the mouse is over its row in the versions list.
    panel = window.works_panel
    panel.play_thumbnail(version["thumb"])
    playing = panel.versions.itemDelegate().playing
    assert playing is not None and playing[0] == version["thumb"]
    panel.play_thumbnail(None)
    assert panel.versions.itemDelegate().playing is None
    panel.play_thumbnail(_png(tmp_path / "still.png"))  # a still image never plays
    assert panel.versions.itemDelegate().playing is None

    # A deleted version shows its thumbnail but offers no way to replace it.
    window.details._preview({**version, "deleted": True})
    assert window.details._preview_label.buttons == {}


def test_paste_an_image_from_the_clipboard(window, project, tmp_path):
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QGuiApplication

    root, info = project
    window.open_project(str(root))
    window.settle()
    version = _show_anim(window, info)
    picture = QImage(64, 32, QImage.Format.Format_RGB32)
    picture.fill(QColor("orange"))
    QGuiApplication.clipboard().setImage(picture)
    assert _actions(window.thumbnail_menu(version))["Paste Image"].isEnabled()
    assert window.replace_thumbnail(version, "clipboard")
    window.settle()
    version = window.works_panel.selected_version()
    assert QImage(version["thumb"]).width() == 64
    assert window.thumbnail_caption(version).startswith("pasted, by ")

    # A copied GIF file is pasted as it is, still animated.
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(_gif(tmp_path / "loop.gif"))])
    QGuiApplication.clipboard().setMimeData(mime)
    assert window.replace_thumbnail(version, "clipboard")
    window.settle()
    assert window.works_panel.selected_version()["thumb"].endswith(".gif")

    QGuiApplication.clipboard().clear()
    assert not _actions(window.thumbnail_menu(version))["Paste Image"].isEnabled()
    assert not window.replace_thumbnail(version, "clipboard")


def test_the_lightbox_is_borderless_and_full_frame(window, project, monkeypatch):
    from tik_manager5_hub.views.thumbnail_tools import FILL, Lightbox

    root, info = project
    window.open_project(str(root))
    window.settle()
    version = _show_anim(window, info)
    monkeypatch.setattr(Lightbox, "exec", lambda self: 0)
    box = window.view_thumbnail(version)
    assert box.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert box.parent() is window  # stays above the DCC the hub is parented to
    assert box.geometry() == window.screen().geometry()
    box.show()
    box._fit()
    # A small thumbnail is scaled up to fill the frame, aspect ratio kept.
    room = box.view.viewport().size()
    shown = box.view.mapFromScene(box.item.boundingRect()).boundingRect()
    assert shown.width() >= FILL * room.width() - 2 or shown.height() >= FILL * room.height() - 2
    assert "Esc" in box.hint.text()
    box.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    )
    assert box.result() == box.DialogCode.Accepted


def test_grab_region_offers_every_screen_and_returns_the_hub(qtbot, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QWidget

    from tik_manager5_hub.views import thumbnail_tools
    from tik_manager5_hub.views.thumbnail_tools import RegionGrabber, grab_region

    shown = []
    region = QImage(30, 20, QImage.Format.Format_RGB32)

    def show(self):
        shown.append(self)
        if len(shown) == 1:  # the artist drags on the first screen
            QTimer.singleShot(0, lambda: self.finish(region))

    monkeypatch.setattr(RegionGrabber, "show", show)
    hub = QWidget()
    qtbot.addWidget(hub)
    hub.show()
    image = grab_region(hub)
    assert image is region
    assert len(shown) == len(thumbnail_tools.QGuiApplication.screens())
    assert hub.isVisible()


def test_the_details_panel_shows_every_pixel_of_a_big_capture(window, project, qtbot, tmp_path):
    """TM5-195: a 960 x 540 capture reaches the details panel whole, however wide the panel,
    and the memory the big pictures take stays bounded."""
    from tik_manager5_hub.views.thumbs import Thumbnails, thumbnails

    big = _png(tmp_path / "capture.png", 960, 540)
    details = window.details
    thumbnails().clear()
    details._thumbnail(big)
    qtbot.waitUntil(lambda: details._thumbnail(big) is not None)
    scale = min(1.0, 420 * details.devicePixelRatioF() / 540)  # it shows 420 high at most
    assert details._thumbnail(big).height() == round(540 * scale)

    cache = Thumbnails(workers=1, limit_mb=1)
    for n in range(4):
        path = _png(tmp_path / f"{n}.png", 400, 400)  # 0.6 MB each
        cache.get(path, 400, 400, True)
        qtbot.waitUntil(lambda p=path: cache.get(p, 400, 400, True) is not None)
    assert len(cache._cache) == 1


def test_the_details_thumbnail_reads_its_file_once_for_every_hover(qtbot, monkeypatch, tmp_path):
    """Whether the big thumbnail animates is read from its file on the first hover only;
    a file not synced yet is asked again."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QEnterEvent

    from tik_manager5_hub.views import details_panel

    asked = []

    def counting(path):
        asked.append(path)
        return path.endswith("turntable.gif")

    monkeypatch.setattr(details_panel, "is_animated", counting)

    def hover(preview, times):
        for _ in range(times):
            point = QPointF(1, 1)
            preview.enterEvent(QEnterEvent(point, point, point))
            assert (preview.movie is not None) == preview.path.endswith("turntable.gif")
            preview.leaveEvent(QEvent(QEvent.Type.Leave))
            assert preview.movie is None

    for name in ("still.gif", "turntable.gif"):
        path = _gif(tmp_path / name)
        preview = details_panel.ThumbPreview(path, "", None)
        qtbot.addWidget(preview)
        asked.clear()
        hover(preview, 3)
        assert asked == [path]

    missing = str(tmp_path / "syncing.gif")
    preview = details_panel.ThumbPreview(missing, "", None)
    qtbot.addWidget(preview)
    asked.clear()
    hover(preview, 2)
    assert asked == [missing, missing]

    # A still image is never animated: cached on the first hover, with no stat even
    # when it is missing.
    stats = []
    real_exists = os.path.exists
    monkeypatch.setattr(
        details_panel.os.path, "exists", lambda p: stats.append(p) or real_exists(p)
    )
    for path in (str(tmp_path / "syncing.jpg"), _png(tmp_path / "still.png")):
        preview = details_panel.ThumbPreview(path, "", None)
        qtbot.addWidget(preview)
        asked.clear()
        hover(preview, 3)
        assert asked == [path]
    assert stats == []


def test_a_playing_thumbnail_repaints_only_its_rows(window, project, monkeypatch, tmp_path):
    """Each frame of a hover GIF repaints the rows showing it, not the whole list."""
    from tik_manager5_hub.views.works_panel import ITEM_ROLE

    root, info = project
    window.open_project(str(root))
    window.settle()
    _show_anim(window, info)
    panel = window.works_panel
    view = panel.versions
    assert view.count() >= 1
    gif = _gif(tmp_path / "turntable.gif")
    item = view.item(0)
    item.setData(ITEM_ROLE, {**item.data(ITEM_ROLE), "thumb": gif})
    updated = []
    viewport = view.viewport()
    monkeypatch.setattr(viewport, "update", lambda *args: updated.append(args))

    panel.play_thumbnail(gif)
    movie = view.itemDelegate().playing[1]
    movie.stop()
    updated.clear()
    movie.frameChanged.emit(0)
    assert updated == [(view.visualItemRect(item),)]
    updated.clear()
    panel._repaint_playing(str(tmp_path / "other.gif"))
    assert updated == []
    panel.play_thumbnail(None)


def test_a_playing_thumbnail_reads_only_the_rows_in_view(window, project, monkeypatch, tmp_path):
    """A long list: each frame reads and repaints only the rows in view, not every row
    (reading a row copies its whole dict), and a row scrolled into view is repainted."""
    root, info = project
    window.open_project(str(root))
    window.settle()
    row = _show_anim(window, info)
    panel = window.works_panel
    view = panel.versions
    window.show()
    view.resize(view.width(), 200)
    gif = _gif(tmp_path / "turntable.gif")
    other = str(tmp_path / "other.gif")
    rows = [{**row, "id": f"v{n}", "thumb": gif if n in (0, 150) else other} for n in range(200)]
    panel.set_versions(rows, "v0")
    view.scrollToTop()
    updated, read = [], []
    viewport = view.viewport()
    monkeypatch.setattr(viewport, "update", lambda *args: updated.append(args))
    item_at = view.item
    monkeypatch.setattr(view, "item", lambda i: read.append(i) or item_at(i))

    panel._repaint_playing(gif)
    assert updated == [(view.visualItemRect(item_at(0)),)]
    assert 0 < len(read) < 50
    updated.clear()
    view.scrollToItem(item_at(150))
    panel._repaint_playing(gif)
    assert updated == [(view.visualItemRect(item_at(150)),)]
    updated.clear()
    panel.update_rows(view, lambda v: {**v, "thumb": other} if v["id"] == "v150" else v)
    panel._repaint_playing(gif)
    assert updated == []


def test_the_lightbox_frees_each_animation_it_leaves(qtbot, tmp_path):
    """Stepping through animated thumbnails keeps one QMovie (one open file) at most, and
    closing the lightbox frees that one too."""
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QMovie

    from tik_manager5_hub.views.thumbnail_tools import Lightbox

    items = [{"path": _gif(tmp_path / f"v{n}.gif"), "title": f"v{n}"} for n in range(3)]
    box = Lightbox(items)
    qtbot.addWidget(box)
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Left):
        box.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert len(box.findChildren(QMovie)) == 1
    box.accept()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert box.findChildren(QMovie) == [] and box.movie is None


def test_a_missing_thumbnail_is_read_again_after_a_refresh(window, project, qtbot, tmp_path):
    """A thumbnail not there yet (still syncing from another machine) is read again on
    Refresh, and a GIF missing on the first hover plays once it arrives."""
    from tik_manager5_hub.views.thumbs import thumbnails

    root, _info = project
    window.open_project(str(root))
    window.settle()
    cache = thumbnails()
    late = tmp_path / "late.png"
    assert cache.get(str(late), 32, 32) is None
    qtbot.waitUntil(lambda: cache.missing(str(late), 32, 32))
    _png(late)
    assert cache.get(str(late), 32, 32) is None  # still remembered as missing
    window.refresh()
    assert not cache.missing(str(late), 32, 32)
    assert cache.get(str(late), 32, 32) is None  # queued again
    qtbot.waitUntil(lambda: cache.get(str(late), 32, 32) is not None)

    panel = window.works_panel
    gif = tmp_path / "late.gif"
    panel.play_thumbnail(str(gif))
    assert panel.versions.itemDelegate().playing is None
    assert str(gif) not in panel._animated
    _gif(gif)
    panel.play_thumbnail(str(gif))
    assert panel.versions.itemDelegate().playing is not None
    panel.play_thumbnail(None)


def test_the_versions_hover_filter_survives_the_hub_closing(window):
    """Closing the hub deletes the versions list before its viewport stops sending events
    (Windows sends Leave and others while the window is torn down): the hover filter must
    not touch the deleted list, or every event prints "Internal C++ object already
    deleted" and the console fills with hundreds of errors."""
    import shiboken6
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    panel = window.works_panel
    viewport = panel.versions.viewport()
    shiboken6.delete(panel.versions)
    leave = QEvent(QEvent.Type.Leave)
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(1, 1),
        QPointF(1, 1),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    for event in (leave, move, QEvent(QEvent.Type.Hide)):
        assert panel.eventFilter(viewport, event) is False


def test_maya_thumbnails_are_saved_lighter(qtbot, tmp_path):
    """TM5-195: Maya ignores the JPEG quality it is given, so its file is saved again."""
    from tik_bridge.handlers.maya import _lighten_jpeg

    busy = QImage(960, 540, QImage.Format.Format_RGB32)
    for x in range(0, 960):
        for y in range(0, 540):
            busy.setPixel(x, y, 0xFFFFFFFF if (x * y) % 7 < 2 else 0xFF336699)
    path = tmp_path / "t.jpg"
    assert busy.save(str(path), "JPG", 98)
    before = path.stat().st_size
    _lighten_jpeg(str(path))
    after = path.stat().st_size
    assert after < before * 0.8 and QImage(str(path)).size().toTuple() == (960, 540)
    _lighten_jpeg(str(path))  # already light: never bigger
    assert path.stat().st_size <= after

    path.write_bytes(b"not an image")
    _lighten_jpeg(str(path))
    assert path.read_bytes() == b"not an image"  # left as Maya wrote it
    assert [p.name for p in tmp_path.iterdir()] == ["t.jpg"]


def test_max_thumbnails_fill_the_frame_and_previews_keep_the_whole_view(qtbot, tmp_path):
    """3ds Max's grabs are fitted with Qt (tik_bridge.handlers.max): black bars only where
    a preview must keep its framing, and the colours stay what the viewport shows."""
    from PySide6.QtGui import QColor, QImage

    from tik_bridge.handlers.max import fit_image

    grab = QImage(1400, 900, QImage.Format.Format_RGB32)
    grab.fill(QColor(90, 90, 90))
    source, out = str(tmp_path / "grab.png"), str(tmp_path / "out.jpg")
    assert grab.save(source)
    for fill, corner in ((True, 90), (False, 0)):
        fit_image(source, out, 220, 124, fill)
        image = QImage(out)
        assert (image.width(), image.height()) == (220, 124)
        assert abs(image.pixelColor(2, 60).red() - corner) <= 3
        assert abs(image.pixelColor(110, 62).red() - 90) <= 3
