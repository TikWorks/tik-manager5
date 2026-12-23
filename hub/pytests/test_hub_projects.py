"""Picking a project: TM4's Set Project dialog, reopening the last project where it was
left, and never losing a project because its drive was not there for a moment."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent

from tik_manager5_hub.views.project_dialog import PATH_ROLE, PROJECT_ROLE, ProjectDialog


def _rows(view):
    return [view.item(i) for i in range(view.count())]


def _projects_root(project, tmp_path):
    """A projects root holding the sample project, another project and a plain folder."""
    root, _info = project
    shows = tmp_path / "shows"
    shows.mkdir()
    shutil.move(str(root), shows / "demo")
    (shows / "other" / ".tik").mkdir(parents=True)
    (shows / "notes").mkdir()
    (shows / ".hidden").mkdir()
    return shows


def test_set_project_lists_the_projects_root(qtbot, window, settings, project, tmp_path):
    shows = _projects_root(project, tmp_path)
    settings.projects_root = str(shows)
    dialog = ProjectDialog(settings, lambda p: None, window.background)
    qtbot.addWidget(dialog)
    rows = lambda: _rows(dialog.folders)  # noqa: E731
    qtbot.waitUntil(lambda: bool(rows()) and all(i.data(PROJECT_ROLE) is not None for i in rows()))
    rows = {i.text(): i.data(PROJECT_ROLE) for i in _rows(dialog.folders)}
    assert rows == {"demo": True, "notes": False, "other": True}
    dialog.filter.setText("OTH")
    assert [i.text() for i in _rows(dialog.folders) if not i.isHidden()] == ["other"]


def test_picking_a_listed_folder_uses_what_the_listing_found(
    qtbot, window, settings, project, tmp_path, monkeypatch
):
    """The listing already looked for each folder's .tik: picking one does not look again,
    a bookmark does."""
    from tik_manager5_hub.views import project_dialog

    shows = _projects_root(project, tmp_path)
    settings.projects_root = str(shows)
    dialog = ProjectDialog(settings, lambda p: None, window.background, "", None, lambda p: True)
    qtbot.addWidget(dialog)
    rows = lambda: _rows(dialog.folders)  # noqa: E731
    qtbot.waitUntil(lambda: bool(rows()) and all(i.data(PROJECT_ROLE) is not None for i in rows()))
    looked = []
    real = project_dialog.is_project
    monkeypatch.setattr(project_dialog, "is_project", lambda p: looked.append(p) or real(p))
    by_name = {i.text(): i for i in rows()}
    dialog.folders.setCurrentItem(by_name["notes"])
    assert dialog.adopt_button.isEnabled()
    dialog.folders.setCurrentItem(by_name["demo"])
    assert not dialog.adopt_button.isEnabled()
    assert looked == []
    dialog.add_bookmark(str(shows / "notes"))
    mark = next(i for i in _rows(dialog.bookmarks) if i.data(PATH_ROLE) == str(shows / "notes"))
    dialog.bookmarks.setCurrentItem(mark)
    assert looked == [str(shows / "notes")] and dialog.adopt_button.isEnabled()


def test_a_derived_projects_root_is_listed_not_remembered(
    qtbot, window, settings, project, tmp_path
):
    """No projects root set: the last project's folder is listed, but only a folder the
    user chooses becomes the projects root (a studio's root still applies later)."""
    shows = _projects_root(project, tmp_path)
    settings.projects_root = ""
    settings.recent_projects = [str(shows / "demo")]
    dialog = ProjectDialog(settings, lambda p: None, window.background)
    qtbot.addWidget(dialog)
    assert dialog.look_in.text() == os.path.normpath(str(shows))
    qtbot.waitUntil(lambda: dialog.folders.count() > 0)
    assert settings.projects_root == ""
    dialog.set_root(str(tmp_path))  # Look in / Browse
    assert settings.projects_root == os.path.normpath(str(tmp_path))


def test_set_project_opens_and_bookmarks(qtbot, window, settings, project, tmp_path):
    shows = _projects_root(project, tmp_path)
    settings.projects_root = str(shows)
    dialog = ProjectDialog(
        settings, lambda p: None if window.open_project(p) else window.last_problem
    )
    qtbot.addWidget(dialog)
    demo = next(i for i in _rows(dialog.folders) if i.text() == "demo")

    # Drag the project onto the bookmarks, as from the list or Explorer.
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(demo.data(PATH_ROLE))])
    drop = QDropEvent(
        QPointF(5, 5),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    dialog.bookmarks.dropEvent(drop)
    assert [i.text() for i in _rows(dialog.bookmarks)] == ["demo"]
    assert settings.bookmarks == [str(shows / "demo")]

    # A plain folder is refused with the reason; the dialog stays open.
    dialog.set_project(str(shows / "notes"))
    assert "no .tik folder" in dialog.problem.text()
    assert dialog.chosen is None

    dialog.bookmarks.setCurrentRow(0)
    dialog.set_button.click()
    window.settle()
    assert dialog.chosen == str(shows / "demo")
    assert window.project_label.text() == "Demo Show"


def test_a_missing_drive_keeps_the_project(window, settings, project, tmp_path):
    root = str(project[0])
    assert window.open_project(root)
    window.settle()
    gone = str(tmp_path / "V_drive_not_connected" / "show")
    settings.remember_project(gone)
    assert not window.open_project(gone)
    window.settle()
    assert "Cannot reach" in window.last_problem
    assert gone in settings.recent_projects and root in settings.recent_projects


def test_a_moved_project_is_located(window, settings, project, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    root = str(project[0])
    assert window.open_project(root)
    window.settle()
    settings.add_bookmark(root)
    window.close_project()
    moved = tmp_path / "moved" / "demo"
    moved.parent.mkdir()
    shutil.move(root, moved)
    assert not window.open_project(root)
    assert window.start_page.locate_button.isVisibleTo(window.start_page)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(moved))
    window.start_page.locate_button.click()
    window.settle()
    assert window.project_label.text() == "Demo Show"
    assert settings.recent_projects[0] == str(moved)
    assert root not in settings.recent_projects
    assert os.path.normpath(str(moved)) in settings.bookmarks
    assert not window.start_page.locate_button.isVisibleTo(window.start_page)


def test_a_project_under_another_mount_opens_through_the_path_roots(
    window, settings, project, tmp_path
):
    import sys

    from tik_manager5.engine.settings import UserSettings

    root = project[0]
    here = {"darwin": "darwin", "win32": "windows"}.get(sys.platform, "linux")
    other, mount = ("linux", "/mnt/projects") if here == "windows" else ("windows", "P:/Projects")
    UserSettings.load().set("paths", other, mount)
    UserSettings.load().set("paths", here, str(root.parent))
    elsewhere = f"{mount}/{root.name}"
    settings.remember_project(elsewhere)
    assert window.open_project(elsewhere)
    window.settle()
    assert window.project_label.text() == "Demo Show"
    assert settings.recent_projects[0] == os.path.normpath(str(root))
    assert elsewhere not in settings.recent_projects


def test_reopening_restores_the_selection(qtbot, settings, project):
    from tik_manager5_hub.api import local_api
    from tik_manager5_hub.main_window import MainWindow

    root, info = project

    def hub():
        api = local_api()
        api.hello()
        win = MainWindow(api, settings, live_updates=False)
        qtbot.addWidget(win)
        win.show()
        return win

    first = hub()
    first.open_project(str(root))
    first.settle()
    first.reveal(info["anim_category_id"], info["anim_work_id"])
    first.settle()
    old = first.works_panel.versions.item(2)
    first.works_panel.versions.setCurrentItem(old)
    first.settle()
    chosen = first.works_panel.selected_version()["id"]
    first.close()
    first.background.shutdown()
    first.api.close_project()

    second = hub()
    second.open_project(str(root))
    second.settle()
    assert second.tree_panel.selected_node()["id"] == info["anim_category_id"]
    assert second.works_panel.selected_work()["id"] == info["anim_work_id"]
    assert second.works_panel.selected_version()["id"] == chosen
    second.background.shutdown()
    second.api.close_project()


def test_thumbnails_load_off_the_ui_thread(qtbot, window, project):
    from tik_manager5_hub.views.thumbs import Thumbnails

    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    path = window.works_panel.selected_version()["thumbnail_path"]
    thumbs = Thumbnails(workers=1)
    assert thumbs.get(path, 112, 64) is None  # queued, not read on this thread
    with qtbot.waitSignal(thumbs.loaded, timeout=5000):
        pass
    pixmap = thumbs.get(path, 112, 64)
    assert pixmap is not None and (pixmap.width(), pixmap.height()) == (112, 64)
    assert thumbs.get(str(root / "nope.png"), 112, 64) is None
    qtbot.waitUntil(lambda: thumbs.missing(str(root / "nope.png"), 112, 64))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a named pipe")
def test_a_slow_thumbnail_read_lets_other_threads_run(qtbot, tmp_path):
    """On a share a read waits on the network; the window's thread must keep running.
    A named pipe stands in for the slow file: its read waits until a Python thread
    writes, which only happens if the loader let go of the interpreter."""
    from PySide6.QtGui import QImage

    from tik_manager5_hub.views.thumbs import _load

    image = QImage(480, 270, QImage.Format.Format_RGB32)
    image.fill(0x336699)
    image.save(str(tmp_path / "frame.png"))
    png = (tmp_path / "frame.png").read_bytes()
    pipe = tmp_path / "slow.png"
    os.mkfifo(pipe)

    def write():
        with open(pipe, "wb") as stream:
            stream.write(png)

    writer = threading.Thread(target=write, daemon=True)
    loaded = []
    reader = threading.Thread(target=lambda: loaded.append(_load(str(pipe), 112, 64)), daemon=True)
    reader.start()
    writer.start()
    reader.join(10)
    assert loaded and loaded[0] is not None and loaded[0].width() == 112


_ICONS_WHILE_THUMBNAILS_LOAD = """
import os, sys, threading
from PySide6.QtGui import QGuiApplication, QImage, QPixmap, QPixmapCache
from tik_manager5_hub.views.thumbs import _load

app = QGuiApplication([])
path = sys.argv[1]

def work():
    while True:
        _load(path, 112, 64)

for _ in range(3):
    threading.Thread(target=work, daemon=True).start()
for _ in range(300):
    QPixmapCache.clear()
    assert not QPixmap(path).isNull()
    threading.Event().wait(0.0005)  # let the loaders in
print("done", flush=True)
os._exit(0)
"""


def test_loading_thumbnails_never_deadlocks_the_ui_thread(tmp_path):
    """The UI thread loads icons while thumbnails load. A loader that needs Python while it
    holds Qt's image plugin lock hangs both for good, so this runs in its own process."""
    from PySide6.QtGui import QImage

    image = QImage(320, 180, QImage.Format.Format_RGB32)
    image.fill(0x336699)
    path = tmp_path / "frame.png"
    assert image.save(str(path))
    hub = Path(__file__).resolve().parents[1]
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(hub), env.get("PYTHONPATH")]))
    ran = subprocess.run(
        [sys.executable, "-c", _ICONS_WHILE_THUMBNAILS_LOAD, str(path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.stdout.strip() == "done", ran.stderr
