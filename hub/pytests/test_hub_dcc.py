"""The hub opened from a DCC's shelf: attached to the sidecar inside a stand-in Maya, it
shows the DCC bar and runs the scene actions in that Maya."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QCheckBox, QLabel, QMenu, QPushButton

from tik_manager5_hub.views.preview_cameras import PreviewCameras
from tik_manager5_hub.views.works_panel import ITEM_ROLE, WorksPanel


def _drop_deleted():
    """Delete the widgets a rebuilt panel let go of, so findChild sees only the new ones."""
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _items(view):
    return [view.item(i).data(ITEM_ROLE) for i in range(view.count())]


@pytest.fixture
def maya_window(qtbot, settings, fake_maya, project):
    from tik_manager5_hub.api import connect_dcc
    from tik_manager5_hub.main_window import MainWindow

    api = connect_dcc(str(fake_maya))
    win = MainWindow(api, settings, live_updates=False)
    qtbot.addWidget(win)
    win.show()
    win.attach_dcc()
    assert win.open_project(str(project[0]))
    win.settle()
    yield win, project[1], fake_maya
    win.background.shutdown()
    api.close_project()


def test_attached_hub_shows_the_dcc_bar(maya_window):
    window, _info, _runtime = maya_window
    assert window.api.dcc["name"] == "maya"
    assert window.dcc_bar.isVisibleTo(window)
    assert window.dcc_bar.name.text() == "Maya 2025"
    assert window.dcc_bar.scene.text() == "Untitled scene"
    assert not window.dcc_bar.increment.isEnabled()
    assert "Maya" in window.windowTitle()
    assert window.save_new_work_button.isVisibleTo(window)


def test_save_new_work_then_increment_then_publish(maya_window, dialogs, qtbot, monkeypatch):
    window, info, runtime = maya_window
    window.reveal(info["anim_category_id"])
    window.settle()
    assert window.save_new_work_button.isEnabled()

    dialogs.answers = [{"name": "hub", "notes": "First save from the hub"}]
    window.save_new_work()
    window.settle()
    work = window.works_panel.selected_work()
    assert work["label"] == "anim_Animation_hub"
    assert window.works_panel.selected_version()["number"] == 1
    assert window.dcc_bar.scene.text() == "anim_Animation_hub v001"
    assert window.dcc_bar.increment.isEnabled()

    dialogs.answers = [{"notes": "Second pass"}]
    window.increment_version()
    window.settle()
    assert window.works_panel.selected_version()["number"] == 2
    assert window.works_panel.selected_version()["notes"] == "Second pass"

    seen = []

    def drive(publish_window):
        """The artist's run through the publish window."""
        from PySide6.QtWidgets import QDialog

        seen.append(publish_window)
        qtbot.waitUntil(lambda: bool(publish_window.plan), timeout=10000)
        plan = publish_window.plan
        assert "about publish version v001" in publish_window.header.text()
        assert [c["plugin"] for c in plan["validations"]] == ["forbidden_nodes", "turtle"]
        assert [e["plugin"] for e in plan["extracts"]] == ["source", "alembic", "preview"]
        publish_window.validate()
        qtbot.waitUntil(lambda: not publish_window._busy, timeout=10000)
        assert publish_window.blocking() == ["Forbidden Nodes", "Turtle Nodes"]
        publish_window.fix_all()
        qtbot.waitUntil(
            lambda: publish_window.checks["forbidden_nodes"]["state"] == "ok", timeout=10000
        )
        qtbot.waitUntil(lambda: not publish_window._busy, timeout=10000)
        publish_window.ask_reason = lambda label: "Turtle is stripped on the farm"
        publish_window.set_ignored("turtle", True)
        assert publish_window.blocking() == []
        publish_window.notes.setPlainText("For lighting")
        publish_window.publish()
        qtbot.waitUntil(lambda: publish_window.result is not None, timeout=20000)
        assert publish_window.result["ok"], publish_window.result
        return QDialog.DialogCode.Accepted

    from tik_manager5_hub.views.publish_window import PublishWindow

    monkeypatch.setattr(PublishWindow, "exec", drive)
    window.publish_scene()
    window.settle()
    publish_window = seen[0]
    states = [(e["plugin"], e["state"]) for e in publish_window.events]
    assert ("turtle", "failed") in states and ("alembic", "ok") in states
    assert window.works_panel.tab == WorksPanel.PUBLISH
    published = window.works_panel.selected_version()
    assert published["kind"] == "publish_version" and published["number"] == 1
    # The scene had changes, so it was saved over v002 and published from (decision 0017).
    assert "saved the scene over v002 to publish from" in " ".join(publish_window.result["details"])
    shown = [label.text() for label in window.details.findChildren(QLabel)]
    assert any(t.endswith("from work v002") for t in shown)
    assert "Forbidden Nodes" in shown and "Turtle Nodes" in shown
    assert any(t.startswith("ignored: Turtle is stripped") for t in shown)


def test_export_selection_as_work(maya_window, dialogs):
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"])
    window.settle()
    assert window.new_work_button.isEnabled()
    menu = {a.text(): a for a in window.build_works_menu().actions()}
    new_work = {a.text(): a for a in menu["New Work"].menu().actions()}
    assert new_work["from Selection..."].isEnabled()

    dialogs.answers = [{"name": "props", "notes": "Just the props"}]
    window.export_selection_as_work()
    window.settle()
    asked = dialogs.seen[-1]
    assert asked.windowTitle() == "Export Selection as Work"
    assert window.works_panel.selected_work()["label"] == "anim_Animation_props"
    assert window.works_panel.selected_version()["number"] == 1
    assert window.dcc_bar.scene.text() == "Untitled scene"  # the open scene stays
    assert window.status_text.text().startswith("Exported the selection as anim_Animation_props")


def test_replace_a_thumbnail_from_the_maya_view(maya_window, dialogs):
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    version = window.works_panel.selected_version()
    menu = {a.text(): a for a in window.build_version_menu(version).actions() if a.text()}
    replace = [a.text() for a in menu["Replace Thumbnail"].menu().actions()]
    assert replace[0] == "Re-take from the Maya View"
    # The thumbnail itself offers Re-take while the mouse is over it.
    preview = window.details._preview_label
    assert list(preview.buttons) == ["viewport", "screen", "file"]
    before = version["thumb"]
    preview.buttons["viewport"].click()
    window.settle()
    after = window.works_panel.selected_version()["thumb"]
    assert after != before and "_thumbnail_" in after
    assert window.thumbnail_caption(window.works_panel.selected_version()).startswith(
        "from the view, by "
    )


def test_create_a_preview_and_play_it(maya_window, dialogs, monkeypatch):
    window, info, _runtime = maya_window
    assert window.dcc_bar.preview.isVisible()
    dialogs.answers = [{"notes": "Saved for a preview"}]
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.ingest_version()
    window.settle()

    def untick_the_witness(dialog):
        cameras = next(w for w in dialog.findChildren(PreviewCameras))
        assert cameras.listed == ["|shotCam", "|witnessCam"]
        cameras.set_checked("|witnessCam", False)

    dialogs.answers = [
        {
            "start": "1001",
            "end": "1010",
            "resolution": "1280x720",
            "label": "blocking",
            "_before": untick_the_witness,
        }
    ]
    assert window.create_preview()
    window.settle()
    version = window.works_panel.selected_version()
    assert version["previews"] == 1 and version["preview_media"].endswith("_review.mp4")
    settings = Path(version["preview_media"]).read_text()
    assert "('cameras', ['|shotCam'])" in settings and "('resolution', [1280, 720])" in settings
    played = []
    monkeypatch.setattr(window, "view_file", played.append)
    menu = {a.text(): a for a in window.build_version_menu(version).actions() if a.text()}
    runs = menu["Previews (1)"].menu().actions()
    assert runs[0].text().startswith("blocking")
    entries = [a for a in runs[0].menu().actions() if a.text()]
    assert entries[0].text().startswith("Play ") and entries[0].isEnabled()
    entries[0].trigger()
    assert played == [version["preview_media"]]
    window.details.findChild(QPushButton, "play_preview").click()
    assert played[-1] == version["preview_media"]

    # A second run: both runs' menus stay usable (each is parented to the Previews menu).
    dialogs.answers = [{"start": "1", "end": "2"}]
    assert window.create_preview()
    window.settle()
    version = window.works_panel.selected_version()
    menu = {a.text(): a for a in window.build_version_menu(version).actions() if a.text()}
    runs = [a.menu() for a in menu["Previews (2)"].menu().actions()]
    assert [len(r.actions()) for r in runs] == [len(runs[0].actions())] * 2


def test_ingest_version_into_the_selected_work(maya_window, dialogs):
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    dialogs.answers = [{"notes": "Ingested"}]
    window.ingest_version()
    window.settle()
    selected = window.works_panel.selected_version()
    assert selected["number"] == 7 and selected["notes"] == "Ingested"


def test_load_and_import(maya_window, qtbot):
    window, info, runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    version = _items(window.works_panel.versions)[-1]
    window.open_version(version)
    window.settle()
    qtbot.waitUntil(lambda: "v001" in window.dcc_bar.scene.text(), timeout=10000)

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    live = window.works_panel.selected_version()
    window.import_publish(live, reference=True)
    window.settle()
    log = runtime / "maya.log"
    qtbot.waitUntil(lambda: log.exists() and "reference" in log.read_text(), timeout=10000)
    assert log.read_text().strip().endswith("hero.abc")


def test_ingest_an_element_with_a_chosen_ingestor(maya_window, dialogs, qtbot):
    from PySide6.QtWidgets import QComboBox, QPushButton

    window, info, runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.open_version(_items(window.works_panel.versions)[-1])
    window.settle()
    qtbot.waitUntil(lambda: "v001" in window.dcc_bar.scene.text(), timeout=10000)

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    qtbot.waitUntil(lambda: window.ingestors is not None, timeout=10000)
    window.settle()
    _drop_deleted()
    details = window.details
    cache = details.findChild(QComboBox, "ingest_with:cache")
    preview = details.findChild(QComboBox, "ingest_with:preview")
    # Matched by extension first, then the one that takes anything.
    assert [cache.itemText(i) for i in range(cache.count())] == [
        "Ingest Alembic",
        "Import Anything",
    ]
    assert [preview.itemText(i) for i in range(preview.count())] == ["Import Anything"]
    assert not details.findChild(QPushButton, "reference:preview").isEnabled()

    details.findChild(QPushButton, "reference:cache").click()
    window.settle()
    log = runtime / "maya.log"
    qtbot.waitUntil(lambda: log.exists() and "reference Model" in log.read_text(), timeout=10000)
    assert log.read_text().strip().endswith("hero.abc")
    assert window.settings.ingestors == {"cache": "alembic"}

    # The animator's next work version records the model as an input.
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    assert ", latest is v" in window.dcc_bar.scene.text()  # v001 is open (TM5-155)
    dialogs.answers = [{}, {"notes": "With the model"}]
    window.increment_version()
    window.settle()
    assert dialogs.seen[-2].windowTitle() == "New version from an older one?"
    newest = window.works_panel.selected_version()
    assert newest["record"]["body"]["inputs"], newest
    _drop_deleted()
    uses = window.details.findChild(QPushButton, "dependencies")
    assert uses is not None and uses.text().startswith("Uses "), newest


def test_reference_following_live(maya_window, qtbot):
    from PySide6.QtWidgets import QComboBox, QPushButton

    window, info, runtime = maya_window
    window.api.call(  # on by default
        "settings.set", scope="project", section="publish", key="stable_paths", value="none"
    )
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    qtbot.waitUntil(lambda: window.ingestors is not None, timeout=10000)
    _drop_deleted()
    assert window.details.findChild(QComboBox, "follow:cache") is None  # stable paths off

    window.api.call(
        "settings.set", scope="project", section="publish", key="stable_paths", value="live"
    )
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    _drop_deleted()
    follow = window.details.findChild(QComboBox, "follow:cache")
    assert [follow.itemText(i) for i in range(follow.count())] == ["Pinned to v002", "Follow LIVE"]
    follow.setCurrentIndex(1)
    window.details.findChild(QPushButton, "reference:cache").click()
    window.settle()
    log = runtime / "maya.log"
    qtbot.waitUntil(lambda: log.exists() and "reference" in log.read_text(), timeout=10000)
    line = log.read_text().strip().splitlines()[-1]
    assert "LIVE" in line and line.endswith("hero.abc"), line


def test_work_from_publish_saves_a_new_work_version(maya_window, dialogs, qtbot):
    from PySide6.QtWidgets import QPushButton

    window, info, runtime = maya_window
    # The model publishes only caches: nothing to open as a scene, so nothing offered.
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    _drop_deleted()
    assert window.details.findChild(QPushButton, "work_from_publish") is None

    window.reveal(info["layout_category_id"], info["layout_work_id"], tab=WorksPanel.PUBLISH)
    window.settle()
    _drop_deleted()
    published = window.works_panel.selected_version()
    dialogs.answers = [{"into": "new", "name": "retake", "notes": "New cameras"}]
    window.details.findChild(QAction, "work_from_publish").trigger()
    window.settle()
    (dialog,) = dialogs.seen
    assert dialog.windowTitle() == "Work from Publish", dialog.problem.text()
    qtbot.waitUntil(lambda: "retake" in window.dcc_bar.scene.text(), timeout=10000)
    work = window.works_panel.selected_work()
    assert work["label"] == "anim_Layout_retake"
    newest = window.works_panel.selected_version()
    body = newest["record"]["body"]
    assert body["from_publish_version"] == published["id"]
    assert body["inputs"][0] == published["id"]
    assert body["notes"] == "New cameras"


def test_open_a_publish_read_only(maya_window, dialogs, qtbot):

    window, info, runtime = maya_window
    window.reveal(info["layout_category_id"], info["layout_work_id"], tab=WorksPanel.PUBLISH)
    window.settle()
    _drop_deleted()
    window.details.findChild(QAction, "open_read_only").trigger()
    window.settle()
    qtbot.waitUntil(lambda: "read-only" in window.dcc_bar.scene.text(), timeout=10000)
    assert window.dcc_bar.scene.text() == "read-only anim_Layout_main publish v001"
    assert "Saving is refused" in window.dcc_bar.detail.text()
    # Arda (13 Dec 2026): New Version of a read-only publish is the next version of
    # its work, as everywhere.
    assert window.dcc_bar.increment.isEnabled()
    assert "next work version of its work" in window.dcc_bar.increment.toolTip()


def test_import_a_work_version_after_the_warning(maya_window, dialogs, qtbot):

    window, info, runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.open_version(_items(window.works_panel.versions)[-1])
    window.settle()
    qtbot.waitUntil(lambda: "v001" in window.dcc_bar.scene.text(), timeout=10000)

    window.reveal(info["hero_model_category_id"], info["hero_model_work_id"])
    window.settle()
    _drop_deleted()
    dialogs.answers = [None]  # the warning, declined: nothing comes in
    _version_action(window, "Import...").trigger()
    window.settle()
    assert dialogs.seen[-1].windowTitle() == "Import a Work Version"
    assert (
        not (runtime / "maya.log").exists() or "anything" not in (runtime / "maya.log").read_text()
    )

    dialogs.answers = [{}]
    _version_action(window, "Import...").trigger()
    window.settle()
    log = runtime / "maya.log"
    qtbot.waitUntil(lambda: log.exists() and "anything import" in log.read_text(), timeout=10000)
    assert "(unprotected)" in window.status_text.text()


def test_scene_inventory_updates_an_old_input(maya_window, qtbot, monkeypatch):
    from PySide6.QtWidgets import QDialog, QPushButton

    from tik_manager5_hub.views.inventory_dialog import InventoryDialog

    window, info, runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.open_version(_items(window.works_panel.versions)[-1])
    window.settle()
    qtbot.waitUntil(lambda: "v001" in window.dcc_bar.scene.text(), timeout=10000)
    assert window.dcc_bar.inventory.text() == "Scene Inventory"

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    versions = window.works_panel.versions
    old = next(i for i in range(versions.count()) if _items(versions)[i]["number"] == 1)
    versions.setCurrentRow(old)
    window.settle()
    qtbot.waitUntil(lambda: window.ingestors is not None, timeout=10000)
    window.settle()
    _drop_deleted()
    window.details.findChild(QPushButton, "reference:cache").click()
    window.settle()
    qtbot.waitUntil(lambda: "reference" in (runtime / "maya.log").read_text(), timeout=10000)
    assert "v001/hero.abc" in (runtime / "maya.log").read_text().replace("\\", "/")
    qtbot.waitUntil(lambda: window.dcc_bar.inventory.text() == "1 update", timeout=10000)

    seen = []

    def drive(dialog):
        seen.append(dialog)
        qtbot.waitUntil(lambda: dialog.loaded and not dialog._busy, timeout=10000)
        (entry,) = dialog.inputs
        assert entry["out_of_date"] and entry["number"] == 1 and entry["live_number"] == 2
        assert dialog.table.item(0, 1).text() == "Reference, cache"
        dialog.findChild(QPushButton, f"select:{entry['publish_version_id']}").click()
        qtbot.waitUntil(lambda: "select hero" in (runtime / "maya.log").read_text())
        qtbot.waitUntil(lambda: not dialog._busy, timeout=10000)
        dialog.update_all.click()
        qtbot.waitUntil(
            lambda: dialog.inputs and dialog.inputs[0]["number"] == 2 and not dialog._busy,
            timeout=10000,
        )
        assert not dialog.inputs[0]["out_of_date"]
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(InventoryDialog, "exec", drive)
    window.dcc_bar.inventory.click()
    window.settle()
    assert seen
    log = (runtime / "maya.log").read_text()
    assert "remove hero" in log  # no repath in the stand-in: removed and referenced again
    qtbot.waitUntil(lambda: window.dcc_bar.inventory.text() == "Scene Inventory", timeout=10000)


def test_ingest_chosen_pieces_of_a_bundle(maya_window, qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QPushButton

    from tik_manager5_hub.views.bundle_dialog import BundleDialog

    window, info, runtime = maya_window
    window.reveal(info["layout_category_id"], info["layout_work_id"], tab=WorksPanel.PUBLISH)
    window.settle()
    qtbot.waitUntil(lambda: window.ingestors is not None, timeout=10000)
    window.settle()
    _drop_deleted()
    seen = []

    def drive(dialog):
        seen.append(dialog)
        assert list(dialog.rows) == ["persp", "shotCam"]
        choice = dialog.rows["shotCam"]["choice"]
        assert choice.itemText(0) == "Image Plane"
        assert dialog.rows["shotCam"]["mode"].currentData() == "import"
        dialog.rows["shotCam"]["tick"].setCheckState(Qt.CheckState.Checked)
        dialog.ingest_ticked()
        qtbot.waitUntil(lambda: "shotCam" in dialog.results and not dialog._busy, timeout=10000)
        assert dialog.results["shotCam"]["ok"], dialog.results
        assert dialog.rows["shotCam"]["result"].text().startswith("Imported")
        assert "persp" not in dialog.results  # only the ticked piece came in
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(BundleDialog, "exec", drive)
    window.details.findChild(QPushButton, "pieces:preview").click()
    window.settle()
    assert seen
    log = (runtime / "maya.log").read_text()
    assert "image_plane True shotCam.1001-1003#.jpg" in log


def test_closing_the_bundle_dialog_stops_its_queue(qtbot):
    from PySide6.QtCore import Qt

    from tik_manager5_hub.views.bundle_dialog import BundleDialog

    class Background:  # holds each job: the DCC is still bringing a piece in
        def __init__(self):
            self.jobs = []

        def run(self, fetch, done, failed):
            self.jobs.append((fetch, done))

    class Api:
        def __init__(self):
            self.calls = []

        def call(self, method, **params):
            self.calls.append((method, params["piece"]))
            return {"ok": True, "message": "Imported"}

    api, background = Api(), Background()
    pieces = {name: {"path": f"{name}.1001-1003#.jpg"} for name in ("a", "b", "c")}
    element = {"role": "preview", "path": "preview", "pieces": pieces}
    ingestors = [{"name": "plane", "label": "Image Plane", "modes": ["import"]}]
    dialog = BundleDialog(api, background, {"id": "v1"}, element, ingestors, "Maya")
    qtbot.addWidget(dialog)
    changed = []
    dialog.changed.connect(lambda: changed.append(True))
    for row in dialog.rows.values():
        row["tick"].setCheckState(Qt.CheckState.Checked)
    dialog.ingest_ticked()
    dialog.reject()  # closed while the first piece is in the DCC
    while background.jobs:
        fetch, done = background.jobs.pop(0)
        done(fetch())
    assert api.calls == [("dcc.import", "a")]
    assert not dialog._busy and changed == [True]


def test_a_refused_scene_action_shows_why():
    from tik_manager5_hub.actions import _ok, scene_details
    from tik_manager5_hub.api import HubError

    refused = {
        "ok": False,
        "message": "Validation failed; nothing was published.",
        "details": ["no_todo: The scene still says TODO.", ""],
    }
    with pytest.raises(HubError) as info:
        _ok(refused)
    assert info.value.message == (
        "Validation failed; nothing was published.\n• no_todo: The scene still says TODO."
    )
    assert info.value.data["details"][0].startswith("no_todo")
    assert scene_details({"details": ["a", "b"]}) == "a\nb"


def test_scene_checks_before_increment_fix_and_block(maya_window, dialogs, monkeypatch):
    """TM5-153: New Version first lists what the scene gets wrong; Fix sets it from
    the project; a blocking check keeps Continue off until it is fixed."""
    from PySide6.QtWidgets import QDialog

    from tik_manager5_hub.views.preflight_dialog import PreflightDialog

    window, info, _runtime = maya_window
    dialogs.answers = [{"notes": "Saved for the checks"}]
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.ingest_version()  # the stand-in Maya now has a work open (24 fps, 1-100)
    window.settle()
    api = window.api
    api.call("metadata.set", record_id=info["project_id"], key="fps", value=25)
    api.call("settings.set", scope="project", section="checks", key="fps", value="block")

    seen = []

    def drive(dialog):
        seen.append(dialog)
        keys = [f["key"] for f in dialog.findings]
        assert keys == ["fps"]  # the sample project sets no frame range
        assert not dialog.continue_button.isEnabled()  # blocked
        assert "24 fps; the project says 25 fps" in dialog.findings[0]["message"]
        dialog.findChild(QPushButton, "fix_fps").click()
        return dialog.result()

    monkeypatch.setattr(PreflightDialog, "exec", drive)
    before = window.works_panel.selected_version()["number"]
    dialogs.answers = [{"notes": "After the fix"}]
    window.increment_version()
    window.settle()
    assert len(seen) == 1 and seen[0].result() == QDialog.DialogCode.Accepted  # all fixed
    assert window.works_panel.selected_version()["number"] == before + 1
    assert api.call("dcc.check")["findings"] == []

    # Cancelling the checks saves nothing.
    api.call("metadata.set", record_id=info["project_id"], key="fps", value=30)
    monkeypatch.setattr(PreflightDialog, "exec", lambda d: QDialog.DialogCode.Rejected)
    window.increment_version()
    window.settle()
    assert window.works_panel.selected_version()["number"] == before + 1

    # Check Scene from the DCC bar shows the same, with Close and no Continue.
    shown = []
    monkeypatch.setattr(
        PreflightDialog, "exec", lambda d: shown.append(d) or QDialog.DialogCode.Rejected
    )
    assert window.dcc_bar.check.isEnabled()
    window.dcc_bar.check.click()
    (dialog,) = shown
    assert dialog.only_checking and not dialog.continue_button.isVisibleTo(dialog)
    assert [f["key"] for f in dialog.findings] == ["fps"]


def test_unsaved_changes_increment_then_load(maya_window, dialogs, monkeypatch):
    """TM5-155: loading over unsaved changes offers New Version, then Load (the changes
    become the next version), Discard and Load, or Cancel."""
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    oldest = _items(window.works_panel.versions)[-1]
    dialogs.answers = [{"notes": "Mine"}]
    window.ingest_version()
    window.settle()
    newest = window.works_panel.selected_version()["number"]
    # The stand-in Maya never reports changes: say the scene has some.
    state = window.api.raw("dcc.state", handle=window.api.handle)
    monkeypatch.setattr(
        window,
        "refresh_dcc_state",
        lambda: setattr(window, "_dcc_state", dict(state, modified=True)),
    )
    loads = []
    real_call = window.api.call
    monkeypatch.setattr(
        window.api,
        "call",
        lambda method, **kw: loads.append(kw) if method == "dcc.load" else real_call(method, **kw),
    )

    dialogs.answers = [None]  # Cancel: nothing happens
    window.load_in_dcc(window.works_panel.selected_work(), oldest)
    window.settle()
    asked = dialogs.seen[-1]
    assert asked.windowTitle() == "Unsaved Changes"
    assert asked.ok_button.text() == "New Version, then Load"
    assert asked.findChild(QPushButton, "choice_discard").text() == "Discard and Load"
    assert loads == []

    dialogs.answers = [{}]  # New Version, then Load
    window.load_in_dcc(window.works_panel.selected_work(), oldest)
    window.settle()
    assert dialogs.seen[-1].problem.text() == "", dialogs.seen[-1].problem.text()
    assert loads and loads[-1]["force"] is True
    versions = real_call("work_versions.details", work_id=info["anim_work_id"])
    numbers = [v["record"]["body"]["number"] for v in versions["work_versions"]]
    assert max(numbers) == newest + 1


def test_save_new_work_picks_where_and_previews_the_path(maya_window, dialogs):
    """TM5-158: subproject, task and category pickers in Save New Work, and the folder and
    file name shown live from the engine's dry run."""
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"])
    window.settle()
    layout = next(n for n in window.nodes if n["id"] == info["layout_category_id"])
    layout_task = next(n for n in window.nodes if n["id"] == layout["parent_id"])
    seen = {}

    def pick_layout(dialog):
        seen["start"] = dialog.plan_text.text()
        fields = dialog.fields
        assert fields["category"].currentData() == info["anim_category_id"]
        fields["subproject"].setCurrentIndex(
            fields["subproject"].findData(layout_task["parent_id"])
        )
        fields["task"].setCurrentIndex(fields["task"].findData(layout_task["id"]))
        fields["category"].setCurrentIndex(fields["category"].findData(layout["id"]))
        dialog.recheck()
        seen["moved"] = dialog.plan_text.text()

    dialogs.answers = [{"name": "pickers", "notes": "Picked", "_before": pick_layout}]
    window.save_new_work()
    window.settle()
    assert "v001 of a new work, anim_Animation_pickers" in seen["start"]
    assert "File: anim_Animation_pickers_v001.ma" in seen["start"]
    # The path shows as the OS writes it: backslashes on Windows.
    folder = seen["start"].replace("\u200b", "").replace("\\", "/")
    assert "In: " in seen["start"] and "/anim/Animation/maya/" in folder
    assert f"{layout_task['name']}_{layout['name']}_pickers_v001.ma" in seen["moved"]
    work = window.works_panel.selected_work()
    assert work["parent_id"] == layout["id"]

    shown = {}

    def look(dialog):
        shown["text"] = dialog.plan_text.text()

    dialogs.answers = [{"notes": "Next", "_before": look}]
    window.increment_version()
    window.settle()
    assert "v002 of" in shown["text"] and "_pickers_v002.ma" in shown["text"]


def test_works_menus_follow_the_tab_and_the_dcc(maya_window):
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    blank = [a.text() for a in window.build_works_menu().actions()]
    assert blank[0] == "Save New Work..."
    work = window.works_panel.selected_work()
    texts = [a.text() for a in window.build_work_menu(work).actions()]
    assert any(t.startswith("Ingest Version") for t in texts)
    window.works_panel.set_tab(WorksPanel.PUBLISH)
    window.settle()
    texts = [a.text() for a in window.build_work_menu(work).actions()]
    assert not any(t.startswith("Ingest Version") for t in texts)


def test_a_hub_the_dcc_opened_closes_when_the_dcc_dies(qtbot, settings, tmp_path):
    """A Maya that crashes or is killed takes its hub with it (TM5-44): the hub notices
    the process is gone instead of showing "Maya" as connected forever."""
    import os
    import subprocess
    import sys

    from conftest import SAMPLE, _env
    from tik_manager5_hub.api import connect_dcc
    from tik_manager5_hub.main_window import MainWindow

    runtime = tmp_path / "maya-runtime"
    runtime.mkdir()
    # A Windows venv's python.exe is a launcher running the real interpreter as a child:
    # that child is the stand-in DCC, with its own pid, and killing the launcher leaves it
    # running. Start the base interpreter, with this environment's packages.
    import site

    python = getattr(sys, "_base_executable", None) or sys.executable
    env = _env()
    if python != sys.executable:
        env["PYTHONPATH"] = os.pathsep.join([*site.getsitepackages(), env.get("PYTHONPATH", "")])
    process = subprocess.Popen(
        [python, str(SAMPLE), "maya", str(runtime)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert process.stdout.readline()
    api = connect_dcc(str(runtime))
    assert api.dcc_pid == process.pid
    win = MainWindow(api, settings)
    qtbot.addWidget(win)
    win.show()
    win.attach_dcc()
    try:
        process.kill()  # no clean exit: its discovery file stays behind
        process.wait(timeout=20)
        qtbot.waitUntil(lambda: not win.isVisible(), timeout=30000)
        assert win._dcc_poller is None
    finally:
        win.stop_dcc()
        win.background.shutdown()


def test_a_broken_dcc_reply_is_dcc_unreachable(tmp_path):
    """A DCC that hangs up mid-reply is reported as gone (DccUnreachable), not as a raw
    exception the hub does not expect."""
    import socket
    import threading

    from tik_manager5.sidecar.discovery import write_discovery
    from tik_manager5_hub.api import HubError, connect_dcc

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def serve():
        conn, _ = listener.accept()
        with conn:
            conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{")
        listener.close()

    threading.Thread(target=serve, daemon=True).start()
    write_discovery(tmp_path, {"port": listener.getsockname()[1], "token": "t", "pid": 0})
    with pytest.raises(HubError) as info:
        connect_dcc(str(tmp_path), timeout=10)
    assert info.value.type == "DccUnreachable"


def test_dcc_gone_needs_the_process_to_be_gone():
    import os

    from tik_manager5_hub.actions import dcc_gone

    class Api:
        dcc_pid = os.getpid()

    assert not dcc_gone(Api, 10)  # alive: only busy
    Api.dcc_pid = 0
    assert not dcc_gone(Api, 2) and dcc_gone(Api, 3)  # pid unknown: three misses


def test_a_scene_change_refreshes_without_blocking_the_window(maya_window, qtbot):
    """Found publishing in Maya 2027: a save during the Source extract woke the poller,
    which read dcc.state on the window's thread; that waits for Maya's main thread, busy
    saving, while Maya waited on the hub's window it owns: both hung until the hub was
    killed. The poller's refresh runs off the window's thread."""
    import threading
    import time

    window, _info, _runtime = maya_window
    real_raw = window.api.raw
    release = threading.Event()

    def raw(method, **params):
        if method == "dcc.state":
            release.wait(10)  # Maya's main thread is busy saving
            return {**real_raw(method, **params), "scene": "after-save.ma"}
        return real_raw(method, **params)

    window.api.raw = raw
    began = time.monotonic()
    window.refresh_dcc_state_later()
    assert time.monotonic() - began < 1.0  # the window's thread did not wait
    ticks = []
    timer_id = window.startTimer(10)
    window.timerEvent = lambda _e: ticks.append(1)
    qtbot.waitUntil(lambda: len(ticks) > 5, timeout=3000)  # it keeps processing events
    window.killTimer(timer_id)
    release.set()
    qtbot.waitUntil(lambda: (window.dcc_state or {}).get("scene") == "after-save.ma", timeout=5000)
    window.api.raw = real_raw


def test_live_updates_read_the_tree_and_the_dcc_off_the_window_thread(maya_window, qtbot):
    """Every event others write (and every tracker sync) reloads: the tree and the DCC's
    state are read on a worker, so a busy share or a busy Maya does not stall the window."""
    import threading

    window, _info, _runtime = maya_window
    real_call, real_raw = window.api.call, window.api.raw
    threads = {}

    def call(method, **params):
        threads.setdefault(method, threading.current_thread())
        return real_call(method, **params)

    def raw(method, **params):
        threads.setdefault(method, threading.current_thread())
        return {**real_raw(method, **params), "scene": "saved-by-the-update.ma"}

    window.api.call, window.api.raw = call, raw
    try:
        window._reload_timer.timeout.emit()
        qtbot.waitUntil(
            lambda: (window.dcc_state or {}).get("scene") == "saved-by-the-update.ma",
            timeout=10000,
        )
        window.settle()
    finally:
        window.api.call, window.api.raw = real_call, real_raw
    assert threads["project.tree"] is not threading.main_thread()
    assert threads["dcc.state"] is not threading.main_thread()
    assert window.status_text.text() != "Refreshing..." and window.refresh_action.isEnabled()


def test_work_version_menu_puts_import_reference_under_for_testing(maya_window):
    window, info, _runtime = maya_window
    window.reveal(info["hero_model_category_id"], info["hero_model_work_id"])
    window.settle()
    menu = window.build_version_menu(window.works_panel.selected_version())
    sub = next(a.menu() for a in menu.actions() if a.text() == "For testing")
    assert [a.text() for a in sub.actions()] == ["Import...", "Reference..."]
    assert not any("unprotected" in a.text() for a in menu.actions())


_KEEP: list = []


def _version_action(window, text):
    """The selected version's right-click entry ``text``, in the menu or one submenu."""
    root = window.build_version_menu(window.works_panel.selected_version())
    _KEEP.append(root)  # the action dies with its menu
    for action in root.actions():
        if action.text() == text:
            return action
    for menu in root.findChildren(QMenu):
        try:
            for action in menu.actions():
                if action.text() == text:
                    return action
        except RuntimeError:  # a submenu Python owned, already gone
            continue
    raise AssertionError(f"no {text!r} in the version menu")


def test_create_preview_sends_the_cameras_read_on_the_ui_thread(window, monkeypatch):
    """Found: the worker making the preview read the camera list widget itself, which the
    artist could still tick and untick while it ran."""
    from PySide6.QtWidgets import QDialog

    from tik_manager5_hub.views.dialogs import FormDialog

    window._dcc_state = {"context": {"label": "anim v001", "work_id": "w1"}}
    sent = {}

    def call(method, **params):
        if method == "dcc.preview_options":
            return {
                "ok": True,
                "cameras": ["camA", "camB"],
                "selected": ["camA", "camB"],
                "start_frame": 1,
                "end_frame": 10,
                "resolution": [1920, 1080],
            }
        assert method == "dcc.create_preview"
        sent.update(params)
        return {"ok": True}

    monkeypatch.setattr(window.api, "call", call)
    jobs = []
    monkeypatch.setattr(
        window.background, "run", lambda fn, done=None, failed=None: jobs.append(fn)
    )
    seen = {}

    def run(dialog):
        cameras = dialog.findChild(PreviewCameras)
        dialog._on_ok()
        seen["locked"] = not cameras.isEnabled()
        cameras.set_checked("camA", False)  # what the user does while it runs
        seen["held"] = not dialog.ok_button.isEnabled()
        jobs.pop()()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(FormDialog, "exec", run)
    window.create_preview()
    assert seen["locked"] and seen["held"]
    assert sent["cameras"] == ["camA", "camB"]


def test_the_checks_table_is_drawn_once_per_validate_and_per_poll(qtbot, monkeypatch):
    """Validate All and a batch of progress events redraw the checks table once each."""
    from tik_manager5_hub.views.publish_window import PublishWindow

    class Api:
        events: list = []

        def call(self, method, **params):
            assert method == "dcc.publish_progress"
            return {"running": True, "events": self.events[params["since"] :]}

    class Background:
        def run(self, work, done, failed):
            pass  # the answer never comes back: only the drawing is looked at

    names = [f"check{i}" for i in range(5)]
    win = PublishWindow(Api(), Background())
    qtbot.addWidget(win)
    win.show_plan(
        {
            "ok": True,
            "work_name": "hub",
            "category": "Animation",
            "expected_number": 1,
            "work_version": 1,
            "validations": [
                {
                    "plugin": n,
                    "label": n.title(),
                    "state": "unavailable" if n == "check4" else "not run",
                    "fixable": False,
                    "selectable": False,
                    "ignorable": True,
                }
                for n in names
            ],
        }
    )
    drawn = []
    fill = win._fill_checks
    monkeypatch.setattr(win, "_fill_checks", lambda: (drawn.append(1), fill()))

    win.validate()
    assert len(drawn) == 1
    assert [win.checks[n]["state"] for n in names] == ["running"] * 4 + ["unavailable"]

    Api.events = [
        {"kind": "validator", "plugin": n, "state": s, "message": f"{n} {s}"}
        for n in names[:4]
        for s in ("running", "failed" if n == "check1" else "ok")
    ] + [{"kind": "extractor", "plugin": "source", "state": "running"}]
    win._poll()
    assert len(drawn) == 2 and len(win.events) == 9
    badges = [win.table.cellWidget(row, 1).text() for row in range(win.table.rowCount())]
    from tik_manager5_hub.views.publish_window import STATES

    expected = ["ok", "failed", "ok", "ok", "unavailable"]
    assert badges == [STATES.get(s, (s, ""))[0] for s in expected]
    assert win.table.item(1, 2).text() == "check1 failed"

    win._poll()  # nothing new: nothing redrawn
    assert len(drawn) == 2


def _publish_plan(**extra):
    plan = {
        "ok": True,
        "work_name": "hub",
        "category": "Animation",
        "expected_number": 1,
        "work_version": 1,
        "validations": [
            {
                "plugin": n,
                "label": n.title(),
                "state": "failed",
                "fixable": True,
                "selectable": False,
                "ignorable": True,
            }
            for n in ("first", "second")
        ],
    }
    plan.update(extra)
    return plan


def test_a_publish_waits_for_a_value_its_extract_does_not_take(qtbot):
    from PySide6.QtWidgets import QCheckBox

    from tik_manager5_hub.views.publish_window import PublishWindow

    background = _HeldBackground()
    win = PublishWindow(object(), background)
    qtbot.addWidget(win)
    crf = {"crf": {"type": "int", "default": 23, "min": 0, "max": 51, "label": "Quality"}}
    extracts = [
        {"plugin": "preview", "label": "Preview", "settings": crf},
        {"plugin": "source", "label": "Source", "settings": {}},
    ]
    win.show_plan(_publish_plan(validations=[], extracts=extracts))
    win.notes.setPlainText("first pass")
    win.form.editors[("crf",)][0].setText("80")
    calls = len(background.calls)
    win.publish()
    assert len(background.calls) == calls
    assert win.problem.text() == "Quality: 80 must be at most 51."
    win.extracts.selectRow(1)  # still so with another extract shown
    win.publish()
    assert len(background.calls) == calls and "Preview: 80" in win.problem.text()
    win.extracts.cellWidget(0, 0).findChild(QCheckBox).setChecked(False)
    win.publish()  # turned off: its settings are not used
    assert len(background.calls) == calls + 1 and win.problem.isHidden()


class _HeldBackground:
    """Keeps each call's callbacks instead of running it: the call is in flight."""

    def __init__(self):
        self.calls = []

    def run(self, work, done, failed):
        self.calls.append((done, failed))


def _row_controls(win):
    out = []
    for row in range(win.table.rowCount()):
        out += win.table.cellWidget(row, 3).findChildren(QPushButton)
        out += win.table.cellWidget(row, 4).findChildren(QCheckBox)
    return out


def test_the_rows_cannot_start_a_second_call_while_one_runs(qtbot):
    """Run, Fix, Select and Ignore on every row are off while validate or fix runs, and
    back on when the call ends (or fails)."""
    from tik_manager5_hub.views.publish_window import PublishWindow

    background = _HeldBackground()
    win = PublishWindow(object(), background)
    qtbot.addWidget(win)
    win.show_plan(_publish_plan())
    assert any(c.isEnabled() for c in _row_controls(win))

    win.validate()
    assert win._busy and not any(c.isEnabled() for c in _row_controls(win))
    background.calls[-1][1](RuntimeError("the DCC went away"))
    assert not win._busy and any(c.isEnabled() for c in _row_controls(win))

    win.show_plan(_publish_plan())
    win.fix("first")
    assert not any(c.isEnabled() for c in _row_controls(win))  # nor the other row's Fix
    background.calls[-1][0]({"checks": [{"plugin": "first", "state": "ok"}]})
    second = win.table.cellWidget(1, 3).findChildren(QPushButton)
    assert [b.text() for b in second if b.isEnabled()] == ["Run", "Fix"]


def test_a_failed_validate_or_fix_puts_the_checks_back(qtbot):
    """A validate or fix that fails (the DCC stops answering) ran nothing: the checks it
    marked running go back to what they were, so Fix, Fix All and Ignore come back on
    and the window still says what blocks the publish."""
    from tik_manager5_hub.views.publish_window import PublishWindow

    def check_back(win):
        assert win.checks["first"]["state"] == "failed"
        assert win.blocking() == ["First", "Second"]
        assert win.table.cellWidget(0, 1).text() != "Running..."
        fix = win.table.cellWidget(0, 3).findChildren(QPushButton)
        assert "Fix" in [b.text() for b in fix if b.isEnabled()]
        assert win.table.cellWidget(0, 4).findChild(QCheckBox).isEnabled()
        assert win.fix_all_button.isEnabled()

    background = _HeldBackground()
    win = PublishWindow(object(), background)
    qtbot.addWidget(win)
    win.show_plan(_publish_plan())
    win.checks["second"]["state"] = "warning"
    win.validate()
    assert win.checks["second"]["state"] == "running"
    background.calls[-1][1](RuntimeError("the DCC went away"))
    assert win.checks["second"]["state"] == "warning"
    win.checks["second"]["state"] = "failed"

    for start in (lambda: win.validate(), lambda: win.fix("first"), win.fix_all):
        win.show_plan(_publish_plan())
        start()
        assert win.checks["first"]["state"] == "running"
        background.calls[-1][1](RuntimeError("the DCC went away"))
        check_back(win)


def test_a_reload_with_nothing_to_publish_turns_publish_off(qtbot):
    """After a failed publish the plan is read again; when the scene is no work version
    any more, Publish, Validate All and Fix All go off and the old checks go."""
    from tik_manager5_hub.views.publish_window import PublishWindow

    background = _HeldBackground()
    win = PublishWindow(object(), background)
    qtbot.addWidget(win)
    win.show_plan(_publish_plan())
    win.notes.setPlainText("A first pass.")
    buttons = (win.publish_button, win.validate_button, win.fix_all_button)
    assert all(b.isEnabled() for b in buttons)

    win.load()
    background.calls[-1][0]({"ok": False, "message": "No scene open."})
    assert win.header.text() == "Nothing to publish"
    assert not any(b.isEnabled() for b in buttons)
    assert win.table.rowCount() == 0


def test_typing_notes_does_not_plan_again(maya_window, dialogs, monkeypatch):
    """The dry-run plan depends on the work or category, the name and the format, never
    the notes: typing notes asks the sidecar nothing, pressing OK plans afresh."""
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    calls = []
    real = window.api.call

    def counting(method, **params):
        calls.append(method)
        return real(method, **params)

    monkeypatch.setattr(window.api, "call", counting)
    seen = {}

    def type_notes(dialog, method, edit_key=None):
        dialog.recheck()
        asked = calls.count(method)
        assert asked >= 1
        text = dialog.plan_text.text()
        for char in "Typed one key at a time":
            dialog.fields["notes"].insertPlainText(char)
        assert calls.count(method) == asked
        assert dialog.plan_text.text() == text
        if edit_key:  # the name changes the plan: one more ask
            dialog.fields[edit_key].setText("other")
            assert calls.count(method) == asked + 1
            asked += 1
        dialog.ok_button.pressed.emit()
        dialog.recheck()
        seen[method] = calls.count(method) - asked

    def ingest(dialog):
        type_notes(dialog, "work_versions.plan_next")

    dialogs.answers = [{"_before": ingest}]
    window.ingest_version()
    window.settle()
    assert seen["work_versions.plan_next"] == 1

    def save(dialog):
        type_notes(dialog, "work_versions.plan_new", "name")

    dialogs.answers = [{"name": "typed", "_before": save}]
    window.save_new_work()
    window.settle()
    assert seen["work_versions.plan_new"] == 1


def test_a_refused_plan_is_asked_again(maya_window, dialogs, monkeypatch):
    """A plan the sidecar refuses (the work is deleted, say) disables OK, so it is not
    kept: the next keystroke, notes included, asks again and can find it fixed."""
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    calls = []
    real = window.api.call

    def refusing(method, **params):
        if method == "work_versions.plan_next":
            calls.append(method)
            if len(calls) == 1:
                return {"ok": False, "problem": "The work is deleted: restore it first."}
        return real(method, **params)

    monkeypatch.setattr(window.api, "call", refusing)
    seen = {}

    def ingest(dialog):
        calls.clear()
        dialog.recheck()
        seen["refused"] = dialog.ok_button.isEnabled()
        dialog.fields["notes"].insertPlainText("a")
        dialog.fields["notes"].insertPlainText("b")
        seen["asked"] = len(calls)
        seen["ok"] = dialog.ok_button.isEnabled()

    dialogs.answers = [{"_before": ingest}]
    window.ingest_version()
    window.settle()
    assert seen == {"refused": False, "asked": 2, "ok": True}


def _busy_dcc(window, monkeypatch):
    """The DCC's main thread is busy: every dcc.* answer waits for the event returned. The
    list gets the thread each was asked on."""
    import threading

    release, asked = threading.Event(), []

    def slow(real):
        def ask(method, **params):
            if method.startswith("dcc."):
                asked.append((method, threading.current_thread()))
                release.wait(10)
            return real(method, **params)

        return ask

    monkeypatch.setattr(window.api, "call", slow(window.api.call))
    monkeypatch.setattr(window.api, "raw", slow(window.api.raw))
    return release, asked


def test_a_reload_never_waits_for_a_busy_dcc(maya_window, monkeypatch):
    """Seen in Nuke: a reload read dcc.state on the window's thread, while Nuke's main
    thread waited on the window it owns, and both hung."""
    import threading
    import time

    window, _info, _runtime = maya_window
    release, asked = _busy_dcc(window, monkeypatch)
    began = time.monotonic()
    window.reload()
    window.reload()  # folded into one more read
    assert time.monotonic() - began < 5.0
    release.set()
    window.settle()
    assert [m for m, _t in asked] == ["dcc.state", "dcc.state"]
    assert all(t is not threading.main_thread() for _m, t in asked)


def test_what_follows_a_save_never_waits_for_a_busy_dcc(maya_window, dialogs, monkeypatch):
    """Seen in Nuke 15: right after a new work was saved, Nuke still showed its Progress
    window while the hub read the scene's state on the window's thread, and both hung."""
    import threading
    import time

    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"])
    window.settle()
    after, seen = window._after_scene_action, {}

    def still_busy(result, status):
        release, asked = _busy_dcc(window, monkeypatch)
        began = time.monotonic()
        after(result, status)
        window.reload()
        seen.update(took=time.monotonic() - began, asked=asked)
        release.set()

    monkeypatch.setattr(window, "_after_scene_action", still_busy)
    dialogs.answers = [{"name": "busy"}]
    window.save_new_work()
    window.settle()
    assert seen["took"] < 5.0
    assert seen["asked"] and all(t is not threading.main_thread() for _m, t in seen["asked"])
    assert window.dcc_bar.scene.text() == "anim_Animation_busy v001"


def test_the_window_answers_while_it_waits_for_the_dcc(maya_window, monkeypatch):
    """Some answers are needed before going on (are there unsaved changes?): the window
    still processes events meanwhile, so a DCC waiting on it goes on and then answers."""
    import threading

    from PySide6.QtCore import QTimer

    window, _info, _runtime = maya_window
    release, asked = _busy_dcc(window, monkeypatch)
    QTimer.singleShot(50, release.set)  # only runs if the window's thread is not blocked
    window.refresh_dcc_state()
    assert release.is_set() and asked[0][1] is not threading.main_thread()
    assert window.ask_dcc("dcc.check", action="save")["findings"] is not None


def test_waiting_for_the_dcc_ends_when_the_hub_closes(qtbot):
    import threading

    from PySide6.QtCore import QTimer

    from tik_manager5_hub.workers import Background

    background, hold = Background(workers=1), threading.Event()
    background.run(lambda: hold.wait(10))  # the one worker is taken
    QTimer.singleShot(50, background.shutdown)
    with pytest.raises(RuntimeError, match="closing"):
        background.wait(lambda: 1)
    with pytest.raises(RuntimeError, match="closing"):
        background.wait(lambda: 1)
    hold.set()


def test_the_dcc_bar_does_not_hold_the_window_wide(maya_window):
    """The hint for a scene that is no work kept the hub at 1550 px or more."""
    window, info, _runtime = maya_window
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    assert window.dcc_bar.detail.text().startswith("Not a work yet")
    # Compared, not a number of pixels: the fonts of the test machines differ a lot.
    detail = window.dcc_bar.detail
    hint, least = detail.text(), window.minimumSizeHint().width()
    for text in ("", hint * 5):
        detail.setText(text)
        window.settle()
        assert window.minimumSizeHint().width() == least
    detail.setText(hint)
    # The header's buttons show their whole text at the narrowest.
    window.resize(window.minimumSizeHint())
    window.settle()
    for button in (window.save_new_work_button, window.ingest_button, window.launch_button):
        assert button.width() >= button.sizeHint().width(), button.text()
    assert window.works_panel.title.width() >= 70


def test_a_cut_label_says_the_whole_text_in_its_tooltip(qtbot):
    from tik_manager5_hub.views.elided_label import ElidedLabel

    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setText("Sequences / SEQ010 / SH0010 / anim")
    label.resize(5000, 20)  # far more than it needs, in any font
    label.grab()
    assert label.toolTip() == ""
    label.resize(40, 20)
    label.grab()
    assert label.toolTip() == label.text() == "Sequences / SEQ010 / SH0010 / anim"


def test_the_publish_window_says_where_unsaved_changes_go():
    from tik_manager5_hub.views.publish_window import _unsaved_text

    assert _unsaved_text({"work_version": 2, "saves_over": True}).endswith(
        "they are saved over v002 first."
    )
    assert _unsaved_text({"work_version": 2, "saves_over": False}).endswith(
        "v002 cannot be saved over: they are saved as a new work version first."
    )
