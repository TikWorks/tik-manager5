"""Take the documentation's hub screenshots, in the real hub, in the demo project.

    python tools/docs/demo_project.py /srv/northlight
    python tools/docs/shoot_hub.py /srv/northlight [NAME ...]

Needs PySide6 and Pillow. Writes ``docs/source/images/hub/<name>.webp``. After a change to the hub's
look, run it again and commit what changed; with names, only those pictures are taken.
"""

from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import demo_project  # noqa: E402

OUT = HERE.parents[1] / "docs" / "source" / "images" / "hub"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "1.5")

ACCENT = "#ff7f00"


class Studio:
    """The hub, open on the demo, and the camera."""

    def __init__(self, folder: Path, wanted: list[str]):
        os.environ.update(demo_project.environment(folder))
        os.environ.pop("TIK_STUDIO", None)
        self.folder, self.wanted = folder, wanted
        self.info = json.loads((folder / "demo.json").read_text(encoding="utf-8"))
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication

        from tik_manager5_hub import theme

        self.app = QApplication.instance() or QApplication([])
        self.app.setFont(QFont("Inter", 10))
        theme.apply_theme(self.app, "dark")
        self.window = self.new_window()

    def new_window(self, settings_name: str = "hub.json", size=(1360, 800)):
        from tik_manager5_hub.api import local_api
        from tik_manager5_hub.main_window import MainWindow
        from tik_manager5_hub.settings import HubSettings

        api = local_api(read_max_age=0.0)
        api.hello()
        path = self.folder / "user" / settings_name
        path.unlink(missing_ok=True)
        settings = HubSettings.load(path)
        settings.theme, settings.projects_root = "dark", self.info["projects"]
        settings.dcc_executables = {
            "maya": "/usr/autodesk/maya2027/bin/maya",
            "houdini": "/opt/hfs20.5/bin/houdini",
            "nuke": "/usr/local/Nuke15.1v5/Nuke15.1",
            "blender": "/opt/blender-4.2/blender",
        }
        window = MainWindow(api, settings, live_updates=False)
        window.resize(*size)
        window.show()
        return window

    # -- taking pictures ---------------------------------------------------------------------

    def settle(self, seconds: float = 0.25) -> None:
        self.window.settle()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def save(self, name: str, pixmap) -> None:
        from PIL import Image
        from PySide6.QtCore import QBuffer

        if self.wanted and name not in self.wanted:
            return
        buffer = QBuffer()
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        pixmap.save(buffer, "PNG")
        OUT.mkdir(parents=True, exist_ok=True)
        image = Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGB")
        image.save(OUT / f"{name}.webp", quality=90, method=6)
        print(name, image.size)

    def shot(self, name: str, widget=None, crop=None, marks=(), extra=(), height=0) -> None:
        """``widget`` (the window by default) as it is on screen. ``crop`` keeps the part these
        widgets cover; ``marks`` puts numbers 1, 2, 3... on widgets; ``extra`` pastes popups
        ``(popup, x, y)`` where they open; ``height`` cuts empty space below the crop."""
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtGui import QColor, QFont, QPainter, QPen

        widget = widget or self.window
        self.settle()
        pixmap = widget.grab()
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRect()
        for popup, x, y in extra:
            popup.ensurePolished()
            popup.resize(popup.sizeHint())  # adjustSize would stop at the small virtual screen
            painter.drawPixmap(x, y, popup.grab())
            painter.setPen(QPen(QColor("#4a4a4a"), 1))
            painter.drawRect(x, y, popup.width() - 1, popup.height() - 1)
            area = area.united(QRect(x, y, popup.width(), popup.height()))
        for number, (target, side) in enumerate(marks, start=1):
            at = target.mapTo(widget, QPoint(0, 0))
            rect = QRect(at, target.size())
            centre = {
                "center": rect.center(),
                "top": QPoint(rect.center().x(), rect.top() + 4),
                "left": QPoint(rect.left() - 2, rect.center().y()),
                "right": QPoint(rect.right() - 12, rect.center().y()),
                "corner": QPoint(rect.right() - 16, rect.top() + 18),
                "after": QPoint(rect.left() + 335, rect.center().y()),
                "below": QPoint(rect.center().x(), rect.bottom() + 16),
                "bottom": QPoint(rect.center().x(), rect.bottom() - 18),
            }[side]
            painter.setPen(QPen(QColor("white"), 2))
            painter.setBrush(QColor("#d6306f"))
            painter.drawEllipse(centre, 13, 13)
            font = QFont("Inter", 10)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(
                QRect(centre - QPoint(13, 13), centre + QPoint(13, 13)),
                Qt.AlignmentFlag.AlignCenter,
                str(number),
            )
        painter.end()
        if crop:
            for target in crop:
                area = area.united(QRect(target.mapTo(widget, QPoint(0, 0)), target.size()))
            area = area.adjusted(-10, -10, 10, 10).intersected(widget.rect())
            if height:
                area.setHeight(min(area.height(), height))
            ratio = pixmap.devicePixelRatio()
            pixmap = pixmap.copy(
                round(area.x() * ratio),
                round(area.y() * ratio),
                round(area.width() * ratio),
                round(area.height() * ratio),
            )
        self.save(name, pixmap)

    def dialog(self, name: str, open_it, prepare=None, size=None, before=None) -> None:
        """Run ``open_it`` (which shows a modal dialog), take the dialog, cancel it."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog

        if self.wanted and name not in self.wanted:
            return
        real, taken = QDialog.exec, []

        def fake(dialog) -> int:
            if before is not None and not taken and before(dialog):
                return real(dialog)
            dialog.show()
            if size:
                dialog.resize(*size)
            self.settle(0.5)
            if prepare is not None:
                prepare(dialog)
                self.settle(0.5)
            self.shot(name, dialog)
            taken.append(dialog)
            dialog.hide()
            return int(QDialog.DialogCode.Rejected)

        QDialog.exec = fake
        try:
            open_it()
            self.settle()
        finally:
            QDialog.exec = real
        if not taken:
            print(f"{name}: NO DIALOG ({self.window.status_text.text()})")
        QTimer.singleShot(0, lambda: None)

    # -- finding things ----------------------------------------------------------------------

    def open(self) -> None:
        self.window.open_project(self.info["root"])
        self.settle()

    def go(self, work: str, tab: int = 0) -> None:
        self.window.reveal_work(self.info[work], tab=tab)
        self.settle(0.4)

    def node(self, key: str) -> dict:
        return next(n for n in self.window.nodes if n["id"] == self.info[key])


def pictures(s: Studio) -> None:
    w = s.window
    s.shot("start-page", crop=[w.start_page.open_button.parentWidget()])
    first_run(s)
    s.dialog("set-project", w.choose_project)
    s.dialog("new-project", w.new_project, prepare=_fill_new_project)

    s.open()
    s.go("light_work")
    tree, works, details = w.tree_panel, w.works_panel, w.details
    s.shot("overview")
    s.shot(
        "tour",
        marks=[
            (tree.tree, "center"),
            (works.task_bar, "after"),
            (works.works, "center"),
            (works.versions, "center"),
            (details, "center"),
            (w.new_work_button, "below"),
            (w.launch_button, "below"),
            (w.search, "below"),
        ],
    )
    s.shot("tree", crop=[tree])
    s.shot("versions", crop=[works.versions_title, works.versions], height=330)
    s.shot("details-work", crop=[details], height=470)
    s.shot("task-bar", crop=[works.breadcrumb, works.title, works.task_bar])

    # Menus, drawn where they open.
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QDialog

    def at(widget, dx=0, dy=0):
        p = widget.mapTo(w, QPoint(dx, dy))
        return p.x(), p.y()

    version = works.selected_version()
    s.shot("version-menu", crop=[works.versions], extra=[(w.build_version_menu(version), *at(works.versions, 150, 10))], height=700)  # fmt: skip  # noqa: E501
    s.shot("work-menu", crop=[works.works], extra=[(w.build_work_menu(works.selected_work()), *at(works.works, 120, 30))], height=320)  # fmt: skip  # noqa: E501
    s.shot("new-work-menu", crop=[works.title, w.launch_button], extra=[(w.build_new_work_menu(w.selected_category()), *at(w.new_work_button, 0, 28))], height=170)  # fmt: skip  # noqa: E501
    node = s.node("task:SH0010")
    tree.select(node["id"])
    s.settle()
    item = tree.tree.currentItem()
    spot = tree.tree.viewport().mapTo(w, tree.tree.visualItemRect(item).center())
    s.shot("tree-menu", crop=[tree], extra=[(tree.build_menu(node), spot.x(), spot.y())])

    # Filters, tasks, people.
    tree.everything_below.setChecked(True)
    s.settle()
    works.work_filter.setText("light")
    s.settle()
    s.shot(
        "filtered", crop=[works.breadcrumb, works.title, works.works, works.versions], height=330
    )
    works.clear_filters()
    tree.everything_below.setChecked(False)
    tree.set_mine(True)
    s.shot("my-tasks", crop=[tree], height=420)
    tree.set_mine(False)
    s.go("anim_work")
    picker = w.open_people_picker([w.task_node_of(w.current_node)], works.task_bar)
    s.shot("people-picker", crop=[works.breadcrumb, works.title, works.task_bar], extra=[(picker, *at(works.task_bar, 150, 34))])  # fmt: skip  # noqa: E501
    picker.close()

    # Building the structure.
    s.dialog(
        "new-subproject",
        lambda: w.new_subproject(s.node("props")),
        prepare=_name("name", "Birds"),
    )
    s.dialog("new-task", lambda: w.new_task(s.node("characters")), prepare=_name("name", "Finn"))
    s.dialog("metadata", lambda: w.edit_metadata(s.node("task:SH0020")))
    s.dialog("delete", lambda: w.delete_node(s.node("task:Boat")))

    # Publishes.
    s.go("model_work", tab=1)
    s.shot("publish-tab")
    s.shot("details-publish", crop=[details])
    publish = works.selected_version()
    s.shot("publish-menu", crop=[works.versions], extra=[(w.build_version_menu(publish), *at(works.versions, 150, 10))], height=400)  # fmt: skip  # noqa: E501
    s.dialog("dependencies-used-by", lambda: w.show_dependencies(publish), size=(900, 520))
    s.go("light_work")
    s.dialog("dependencies", lambda: w.show_dependencies(works.selected_version()), size=(900, 520))
    w.show_history(s.node("task:SH0020"))
    history = next(d for d in w.findChildren(QDialog) if type(d).__name__ == "HistoryDialog")
    s.settle(1)
    s.shot("history", history)
    history.close()

    _review(s)

    # The project menu.
    s.dialog("plugins", w.show_plugins, size=(1100, 640))
    s.dialog("palette", w.show_palette)
    s.dialog("legend", w.show_legend)
    s.dialog("save-template", w.save_as_template, size=(480, 460))
    s.dialog("import-tm4", w.import_tm4_project)

    for name, page in (
        ("settings-user", "user/general"),
        ("settings-localization", "user/localization"),
        ("settings-dccs", "user/dccs"),
        ("settings-preview", "project/preview"),
        ("settings-review", "project/review"),
        ("settings-publish", "project/publish"),
        ("settings-categories", "project/categories"),
        ("settings-metadata", "project/metadata"),
        ("settings-launch", "project/launch"),
        ("settings-local-policy", "project/localization"),
        ("settings-access", "project/access"),
        ("settings-tracker", "project/tracker"),
        ("settings-studio", "studio/studio"),
        ("settings-people", "studio/people"),
        ("settings-approval", "studio/plugin-approval"),
    ):
        s.dialog(name, lambda p=page: w.open_settings(p), size=(1180, 720))
    s.dialog(
        "settings-search",
        lambda: w.open_settings("project/preview"),
        prepare=lambda d: d.search_settings("ffmpeg"),
        size=(1180, 720),
    )
    s.dialog("category-publish", lambda: _category_publish(s), size=(1080, 680))


def _review(s: Studio) -> None:
    """Send to Review, To review, the review window with a note being drawn, and the notes as
    the artist finds them on the version."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    w = s.window
    tree, works, details = w.tree_panel, w.works_panel, w.details
    s.go("light_work")
    s.dialog(
        "review-send",
        lambda: w.send_to_review(works.selected_version()),
        prepare=_name("note", "Warmer beam: is the sea dark enough?"),
    )
    tree.set_mode("review")
    s.settle(0.5)
    tree.tree.setCurrentItem(tree._review_items[s.info["review_waiting"]])
    s.settle(0.8)
    s.shot("to-review")
    if not s.wanted or "review-window" in s.wanted:
        w.open_review(tree.review_ids(), s.info["review_waiting"])
        review = w.review_window
        review.resize(1360, 800)

        def until(ready, what: str) -> None:
            end = time.monotonic() + 30
            while not ready():
                if time.monotonic() > end:
                    raise SystemExit(f"review-window: {what}")
                s.settle(0.1)

        until(lambda: review.shown_frame() == 0, "no first frame (is ffmpeg installed?)")
        review.setFocus()
        for _ in range(30):
            QTest.keyClick(review, Qt.Key.Key_Right)
        until(lambda: review.shown_frame() == 30, "frame 30 did not show")
        canvas, box = review.canvas, review.canvas.picture_rect()

        def drag(*points) -> None:
            spots = [
                QPoint(round(box.left() + x * box.width()), round(box.top() + y * box.height()))
                for x, y in points
            ]
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=spots[0])
            for spot in spots[1:]:
                QTest.mouseMove(canvas, spot)
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=spots[-1])

        review.tool_buttons["circle"].click()
        drag((0.40, 0.52), (0.46, 0.60), (0.52, 0.70))
        review.tool_buttons["arrow"].click()
        drag((0.70, 0.36), (0.60, 0.50), (0.54, 0.58))
        review.note_box.setPlainText("The hand is on the rail now. Ease it in over 4 frames")
        s.shot("review-window", review)
        review.note_box.clear()
        canvas.clear()
        review.close()
    tree.set_mode("all")
    w.reveal_work(s.info["review_work"], s.info["review_retake"])
    s.settle(0.6)
    s.shot("review-notes", crop=[details], height=610)


def first_run(s: Studio) -> None:
    """The card of the very first start, before anything was set up."""
    from tik_manager5_hub.first_run import describe_studio
    from tik_manager5_hub.views.first_run import FirstRunCard

    card = FirstRunCard(s.info["projects"], "", s.window.found_dccs(), describe_studio)
    card.setStyleSheet(s.app.styleSheet())
    card.resize(620, card.sizeHint().height())
    card.show()
    s.shot("first-run", card)
    card.hide()


def _category_publish(s: Studio) -> None:
    from tik_manager5_hub.views.settings_dialog import SettingsDialog

    w = s.window
    dialog = SettingsDialog(
        w.api, w.settings, parent=w, page="project/categories", background=w.background
    )
    dialog.show()
    s.settle(0.5)
    dialog.stack.currentWidget().edit_publish("Model")
    dialog.hide()


def _name(field: str, text: str):
    def run(dialog) -> None:
        dialog.fields[field].setText(text)

    return run


def _fill_new_project(dialog) -> None:
    from PySide6.QtCore import Qt

    dialog.name.setText("Harbour Lights")
    found = dialog.template_list.findItems("Asset-Shot", Qt.MatchFlag.MatchContains)
    dialog.template_list.setCurrentItem(found[0])


def main(argv: list[str]) -> int:
    if not argv:
        raise SystemExit(__doc__)
    studio = Studio(Path(argv[0]).resolve(), argv[1:])
    pictures(studio)
    studio.window.background.shutdown()
    return 0


if __name__ == "__main__":
    code = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)  # Qt's own teardown order is not worth waiting for
