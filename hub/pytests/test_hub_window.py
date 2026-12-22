"""The hub on its own: opening projects, browsing, and managing structure and versions."""

from __future__ import annotations

from tik_manager5_hub.views.works_panel import WorksPanel, work_tip


def _node(window, kind, label):
    return next(n for n in window.nodes if n["kind"] == kind and n["label"] == label)


def _drop_deleted():
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _items(view):
    from tik_manager5_hub.views.works_panel import ITEM_ROLE

    return [view.item(i).data(ITEM_ROLE) for i in range(view.count())]


def test_starts_on_the_project_picker(window):
    assert window.stack.currentIndex() == 0
    assert not window.search.isEnabled()


def test_a_folder_without_tik_is_refused(window, tmp_path):
    assert not window.open_project(str(tmp_path))
    window.settle()
    assert "no .tik folder" in window.start_page.problem.text()
    assert window.stack.currentIndex() == 0


def test_opens_a_project_and_remembers_it(window, project, settings):
    root, _info = project
    assert window.open_project(str(root))
    window.settle()
    assert window.stack.currentIndex() == 1
    assert window.project_label.text() == "Demo Show"
    assert settings.recent_projects[0] == str(root)
    top = [
        window.tree_panel.tree.topLevelItem(i).text(0)
        for i in range(window.tree_panel.tree.topLevelItemCount())
    ]
    assert top == ["Assets", "Sequences"]


def test_a_click_that_also_activates_a_recent_project_opens_it_once(window, project, monkeypatch):
    """Where a single click activates (KDE), Qt sends itemClicked and itemActivated for the
    same click: the second must not start a second open of the same project."""
    root, _info = project
    jobs = []

    def run(work, done, failed):
        if work.__qualname__.startswith("MainWindow.open_project."):
            jobs.append((work, done, failed))

    monkeypatch.setattr(window.background, "run", run)
    window.start_page.set_recent([str(root)])
    item = window.start_page.recent.item(0)
    window.start_page.recent.itemClicked.emit(item)
    window.start_page.recent.itemActivated.emit(item)
    assert len(jobs) == 1
    work, done, _failed = jobs[0]
    done(work())
    assert window.project_label.text() == "Demo Show"
    window.open_project(str(root))  # opening it again later is not blocked
    assert len(jobs) == 2


def test_category_lists_works_and_versions_newest_first(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    works = _items(window.works_panel.works)
    assert [w["label"] for w in works] == ["anim_Animation_blocking", "anim_Animation_main"]
    main = works[1]
    assert main["open_by"], "Adam's and Mia's Mayas have the work open"
    versions = _items(window.works_panel.versions)
    assert [v["number"] for v in versions] == [6, 5, 4, 3, 2, 1]
    assert window.works_panel.selected_version()["number"] == 6
    assert versions[0]["open_by_names"] == ["Adam Davis"]
    assert ("published", "contrast", "contrast_soft") in versions[0]["badges"]


def test_task_lists_works_of_all_its_categories(window, project):
    window.open_project(str(project[0]))
    window.settle()
    task = next(
        n
        for n in window.nodes
        if n["kind"] == "task"
        and n["label"] == "model"
        and window.breadcrumb(n["id"]).startswith("Assets / Hero")
    )
    window.tree_panel.select(task["id"])
    window.settle()
    works = _items(window.works_panel.works)
    assert {w["category_label"] for w in works} == {"Model"}
    assert {w["label"] for w in works} == {"model_Model_main", "model_Model_sculpt"}


def test_publish_tab_shows_live_and_promoted(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    assert window.works_panel.versions_title.text() == "Publish versions"
    versions = _items(window.works_panel.versions)
    assert [v["number"] for v in versions] == [2, 1]
    assert versions[0]["is_live"] and versions[1]["is_promoted"]
    assert versions[0]["folder"].endswith("hero.abc")


def test_publish_mode_says_so_and_counts_hidden_works(window, project):
    window.open_project(str(project[0]))
    window.settle()
    task = next(
        n
        for n in window.nodes
        if n["kind"] == "task"
        and n["label"] == "model"
        and window.breadcrumb(n["id"]).startswith("Assets / Hero")
    )
    window.tree_panel.select(task["id"])
    window.settle()
    panel = window.works_panel
    assert panel.publish_bar.isHidden()
    assert [b.text() for b in panel.tab_buttons] == ["Works  2", "Publish  1"]
    panel.tab_buttons[WorksPanel.PUBLISH].click()
    window.settle()
    assert not panel.publish_bar.isHidden()
    assert panel.works_title.text() == "Published works"
    assert panel.publish_text.text() == "1 work without a publish is hidden."
    (work,) = _items(panel.works)
    assert work["label"] == "model_Model_main"
    # The row counts what the tab lists: publish versions, not work versions.
    panel.works.setCurrentRow(0)
    window.settle()
    assert work["version_count"] == panel.versions.count() == 2
    assert "2 publish versions" in work_tip(work)
    panel.show_works_button.click()
    window.settle()
    assert panel.tab == WorksPanel.WORKS and panel.publish_bar.isHidden()
    assert len(_items(panel.works)) == 2


def test_publish_mode_with_nothing_published_points_to_the_works(window, project):
    window.open_project(str(project[0]))
    window.settle()
    rig = next(
        n
        for n in window.nodes
        if n["kind"] == "category" and window.breadcrumb(n["id"]) == "Assets / Hero / rig / Rig"
    )
    window.works_panel.set_tab(WorksPanel.PUBLISH, emit=False)
    window.tree_panel.select(rig["id"])
    window.settle()
    panel = window.works_panel
    assert panel.lists.isHidden()
    assert "1 work is here: switch to the Works tab" in panel.empty.text()
    assert panel.publish_text.text() == "Nothing published here yet."
    assert panel.show_works_button.text() == "Show works"


def test_search_reveals_a_work(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.search.setText("blocking")
    window._run_search()
    assert window.search_results.count() >= 1
    window._search_pick(window.search_results.item(0))
    window.settle()
    assert window.works_panel.selected_work()["label"] == "anim_Animation_blocking"


def test_pasting_a_scene_path_finds_its_version(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.search.setText(info["anim_scene"])
    window._search_enter()
    window.settle()
    assert window.works_panel.selected_work()["id"] == info["anim_work_id"]


def test_create_subproject_task_and_category(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    assets = _node(window, "subproject", "Assets")
    dialogs.answers = [{"name": "Vehicles", "type": "prop"}]
    window.new_subproject(assets)
    window.settle()
    vehicles = _node(window, "subproject", "Vehicles")
    assert vehicles["type"] == "prop" and vehicles["parent_id"] == assets["id"]
    assert window.tree_panel.selected_node()["id"] == vehicles["id"]

    dialogs.answers = [{"name": "model"}]
    window.new_task(vehicles)
    window.settle()
    task = next(n for n in window.nodes if n["kind"] == "task" and n["parent_id"] == vehicles["id"])
    categories = {
        n["label"] for n in window.nodes if n["kind"] == "category" and n["parent_id"] == task["id"]
    }
    # TM4's New Task: the asset categories and those for any task (Settings > Categories).
    assert categories == {"Model", "Assembly", "LookDev", "Rig", "Temp"}

    dialogs.answers = [{"name": "Groom"}]
    window.new_category(task)
    window.settle()
    assert any(n["label"] == "Groom" for n in window.nodes if n["parent_id"] == task["id"])


def test_a_taken_name_keeps_the_dialog_open(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    assets = _node(window, "subproject", "Assets")
    dialogs.answers = [{"name": "Hero", "type": "character"}]
    window.new_subproject(assets)
    window.settle()
    dialog = dialogs.seen[-1]
    assert dialog.problem.isVisibleTo(dialog)
    assert dialog.problem.text()


def test_edit_task_renames_and_changes_categories(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    task = next(n for n in window.nodes if n["kind"] == "task" and n["label"] == "rig")

    def untick_rig_add_groom(dialog):
        from tik_manager5_hub.actions import CategoryPicker

        picker = next(w for w in dialog.findChildren(CategoryPicker))
        for box, _id, _deleted in picker.boxes:
            if picker.name_of(box) == "Rig":
                box.setChecked(False)
        picker.new_name.setText("Groom")
        picker._add_typed()

    # Rig holds works: a second dialog asks before removing it (TM5-158), answered No first.
    dialogs.answers = [{"name": "rigging", "_before": untick_rig_add_groom}, None]
    window.edit_node(task)
    window.settle()
    asked = dialogs.seen[-1]
    assert "Remove categories with works?" in asked.windowTitle()
    edit = dialogs.seen[-2]
    assert "Nothing was saved" in edit.problem.text()
    assert next(n for n in window.nodes if n["id"] == task["id"])["label"] == "rig"
    dialogs.answers = [{"name": "rigging", "_before": untick_rig_add_groom}, {}]
    window.edit_node(task)
    window.settle()
    renamed = next(n for n in window.nodes if n["id"] == task["id"])
    assert renamed["label"] == "rigging"
    live = {n["label"] for n in window.nodes if n["parent_id"] == task["id"]}
    assert "Groom" in live and "Rig" not in live


def test_delete_and_restore_a_subproject(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    lantern = _node(window, "subproject", "Lantern")
    dialogs.answers = [{}]
    window.delete_node(lantern)
    window.settle()
    assert all(n["id"] != lantern["id"] for n in window.nodes)
    window.tree_panel.show_deleted.setChecked(True)
    window.settle()
    deleted = next(n for n in window.nodes if n["id"] == lantern["id"])
    assert deleted["deleted"]
    window.restore_node(deleted)
    window.settle()
    assert not next(n for n in window.nodes if n["id"] == lantern["id"])["deleted"]


def _set_quietly(box, checked):
    box.blockSignals(True)
    box.setChecked(checked)
    box.blockSignals(False)


def test_opening_a_project_follows_its_own_show_deleted(window, project, dialogs):
    """The worker reads the tree under the box as the last project left it; the opened
    project's saved box decides what is listed, ticked or not."""
    window.open_project(str(project[0]))
    window.settle()
    lantern = _node(window, "subproject", "Lantern")
    dialogs.answers = [{}]
    window.delete_node(lantern)
    window.settle()
    box = window.tree_panel.show_deleted
    window.close_project()  # saves the layout: Show deleted unticked
    _set_quietly(box, True)  # left ticked by another project
    window.open_project(str(project[0]))
    window.settle()
    assert not box.isChecked()
    assert all(n["id"] != lantern["id"] for n in window.nodes)
    _set_quietly(box, True)
    window.close_project()  # saved ticked
    _set_quietly(box, False)
    window.open_project(str(project[0]))
    window.settle()
    assert box.isChecked()
    assert next(n for n in window.nodes if n["id"] == lantern["id"])["deleted"]


def test_edit_notes_keeps_the_version_selected(window, project, dialogs):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    version = _items(window.works_panel.versions)[2]
    dialogs.answers = [{"notes": "Retimed the jump"}]
    window.edit_notes(version)
    window.settle()
    selected = window.works_panel.selected_version()
    assert selected["id"] == version["id"]
    assert selected["notes"] == "Retimed the jump"


def test_set_live(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    first = _items(window.works_panel.versions)[1]
    window.set_live(first)
    window.settle()
    assert window.works_panel.selected_version()["is_live"]


def test_work_from_file(window, project, dialogs, tmp_path):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"])
    window.settle()
    scene = tmp_path / "client_layout.ma"
    scene.write_text("maya scene from the client\n")
    dialogs.answers = [{"file": str(scene), "name": "client", "notes": "From the client"}]
    window.work_from_file()
    window.settle()
    work = window.works_panel.selected_work()
    assert work["label"].endswith("client")
    assert window.works_panel.selected_version()["notes"] == "From the client"


def test_delete_and_restore_a_work_version(window, project, dialogs):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    version = window.works_panel.selected_version()
    dialogs.answers = [{}]
    window._delete_or_restore_version(version)
    window.settle()
    assert [v["number"] for v in _items(window.works_panel.versions)][0] == 5
    window.tree_panel.show_deleted.setChecked(True)
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"], version["id"])
    window.settle()
    deleted = window.works_panel.selected_version()
    assert deleted["deleted"]
    window._delete_or_restore_version(deleted)
    window.settle()
    assert not window.works_panel.selected_version()["deleted"]


def test_focus_shows_a_work_version(window, project):
    root, info = project
    window.open_project(str(root), focus=info["hero_model_latest"])
    window.settle()
    assert window.works_panel.selected_version()["id"] == info["hero_model_latest"]


def test_theme_switch_is_saved(window, settings, qapp):
    window.set_theme("light")
    window.settle()
    from tik_manager5_hub import theme

    assert theme.current() is theme.LIGHT
    assert settings.theme == "light"
    window.set_theme("dark")
    window.settle()


def test_dependencies_show_who_is_behind(window, project, qtbot):
    from PySide6.QtWidgets import QPushButton

    from tik_manager5_hub.views.dependencies_dialog import DependenciesDialog

    root, info = project
    assert window.open_project(str(root))
    window.settle()
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    shown = []

    def capture(self_):
        shown.append(self_)
        down = self_.down
        qtbot.waitUntil(lambda: down.result is not None, timeout=10000)
        qtbot.waitUntil(lambda: self_.up.result is not None, timeout=10000)

    original = DependenciesDialog.exec
    DependenciesDialog.exec = capture
    try:
        window.details.findChild(QPushButton, "dependencies").click()
    finally:
        DependenciesDialog.exec = original
    (dialog,) = shown
    assert dialog.tabs.currentWidget() is dialog.down  # a publish version: who uses it
    tree = dialog.down.tree
    rows = {
        tree.topLevelItem(i).text(0): tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
    }
    assert set(rows) == {"anim_Animation_main (Animation)", "anim_Layout_main (Layout)"}
    layout = rows["anim_Layout_main (Layout)"]
    assert layout.text(2) == "v001" and layout.text(3) == "v002"
    assert layout.text(4).startswith("behind (in publish v001)")
    assert rows["anim_Animation_main (Animation)"].text(4).startswith("up to date")
    assert "2 works use it; 1 in the tree is on an older version." in dialog.down.summary.text()
    dialog.down.only_behind.setChecked(True)
    assert rows["anim_Animation_main (Animation)"].isHidden() and not layout.isHidden()

    # Double-click goes to the layout work.
    dialog._activated(layout)
    window.settle()
    assert window.works_panel.selected_work()["id"] == info["layout_work_id"]


def test_all_dependencies_list_every_version_and_copy_their_files(window, project, qtbot):
    """TM5-175: the closure tab lists every dependency once; Copy file list puts every
    file the version and its dependencies need on the clipboard."""
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QPushButton

    from tik_manager5_hub.views.dependencies_dialog import DependenciesDialog

    root, info = project
    assert window.open_project(str(root))
    window.settle()
    window.reveal(info["layout_category_id"], info["layout_work_id"], tab=WorksPanel.PUBLISH)
    window.settle()
    shown = []

    def capture(self_):
        shown.append(self_)
        qtbot.waitUntil(lambda: self_.all.result is not None, timeout=10000)

    original = DependenciesDialog.exec
    DependenciesDialog.exec = capture
    try:
        window.details.findChild(QPushButton, "dependencies").click()
    finally:
        DependenciesDialog.exec = original
    (dialog,) = shown
    assert dialog.tabs.tabText(2) == "All dependencies"
    tab = dialog.all
    assert tab.tree.topLevelItemCount() == 1
    model = tab.tree.topLevelItem(0)
    assert model.text(0) == "model_Model_main (Model)" and model.text(2) == "v001"
    assert model.text(3) == "2" and model.text(4) == "behind v002"
    assert [model.child(i).text(0) for i in range(model.childCount())] == ["cache", "preview"]
    assert tab.summary.text().startswith("Depends on 1 version in all, 2 files")
    assert tab.copy.isEnabled() and not tab.problems.isVisible()
    tab.copy.click()
    lines = QGuiApplication.clipboard().text().splitlines()
    assert len(lines) == 5  # the layout's source, preview and review, the model's two
    assert all(line.startswith(str(root)) for line in lines)
    assert lines[-2].replace("\\", "/").endswith("hero.abc")
    assert tab.summary.text() == "Copied 5 file paths to the clipboard."


def test_play_preview_offers_each_camera_video_first(window, project, opened_outside):
    from PySide6.QtWidgets import QPushButton

    root, info = project
    assert window.open_project(str(root))
    window.settle()
    window.reveal(info["layout_category_id"], info["layout_work_id"], tab=WorksPanel.PUBLISH)
    window.settle()
    play = window.details.findChild(QPushButton, "play_preview")
    assert play.parent() is window.details._preview_label
    labels = [a.text() for a in play.menu().actions()]
    assert labels == [
        "persp (review)",
        "shotCam (review)",
        "persp.####.jpg (preview, images)",
        "shotCam.####.jpg (preview, images)",
    ]
    played = []
    window.details.view_requested.connect(played.append)
    play.menu().actions()[1].trigger()
    assert played[0].replace("\\", "/").endswith("layout_review/shotCam.mp4")

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    play = window.details.findChild(QPushButton, "play_preview")
    assert play.menu() is None
    play.click()
    assert played[-1].endswith("hero_preview.mov")
    assert opened_outside == played  # the hub hands each one to the viewer


def test_dropped_files_and_folders_become_works_and_publish(window, project, dialogs, tmp_path):
    # TM5-107: drop a delivery on the works; each item becomes a work and a snapshot.
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"])
    window.settle()
    plate = tmp_path / "SH010 plate"
    plate.mkdir()
    for frame in (1001, 1002):
        (plate / f"plate.{frame}.exr").write_bytes(b"exr")
    brief = tmp_path / "client brief.pdf"
    brief.write_bytes(b"%PDF")
    dialogs.answers = [{"vendor": "ACME Scans", "notes": "Turnover 1", "publish": True}]
    window.works_panel.paths_dropped.emit([str(plate), str(brief)])
    window.settle()
    (dialog,) = dialogs.seen
    assert dialog.windowTitle() == "New Works from 2 Files"
    assert "SH010 plate  →  SH010_plate" in dialog.value("files")
    assert window.status_text.text() == "Published 2 works from the dropped files."
    published = window.works_panel.selected_version()
    assert published["kind"] == "publish_version"
    labels = [w["label"] for w in _items(window.works_panel.works)]
    assert {"anim_Animation_SH010_plate", "anim_Animation_client_brief"} <= set(labels)


def test_publish_snapshot_from_the_details(window, project, dialogs):
    from PySide6.QtGui import QAction

    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    _drop_deleted()
    version = window.works_panel.selected_version()
    dialogs.answers = [{"notes": ""}, {"notes": "Animation as it is"}]
    window.details.findChild(QAction, "publish_snapshot").trigger()  # no notes: refused
    assert not dialogs.seen[0].ok_button.isEnabled()
    window.details.findChild(QAction, "publish_snapshot").trigger()
    window.settle()
    published = window.works_panel.selected_version()
    assert window.works_panel.tab == WorksPanel.PUBLISH
    assert published["kind"] == "publish_version"
    assert (
        published["record"]["body"]["snapshot"]["source"] == version["record"]["body"]["scene_path"]
    )
    assert window.status_text.text().endswith(f"as a snapshot of v{version['number']:03d}.")


def test_moving_live_is_always_make_live():
    from tik_manager5_hub.views.access_gate import action_for, live_action_text

    older = {"number": 3, "number_text": "v003", "live_number": 5}
    newer = {"number": 6, "number_text": "v006", "live_number": 5}
    assert live_action_text(older) == "Make v003 live"
    assert live_action_text(newer) == "Make v006 live"
    assert action_for("Roll back to v003") is None
    assert action_for("Make v006 live") == "set_live_publish_version"


def test_publish_menu_says_create_work_from(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["layout_category_id"], info["layout_work_id"], tab=WorksPanel.PUBLISH)
    window.settle()
    window.can_work_from_publish = lambda _v: True
    texts = [
        a.text() for a in window.build_version_menu(window.works_panel.selected_version()).actions()
    ]
    assert "Create Work From..." in texts and "Work from Publish..." not in texts


def test_opening_a_project_never_shows_the_start_page(window, project, tmp_path):
    root, _info = project
    window.show_opening(str(root))  # as the hub starts: straight into the last project
    assert window.stack.currentWidget() is window.opening_page
    assert window.open_project(str(root))
    assert window.stack.currentWidget() is window.opening_page
    assert window.opening_page.label.text() == f"Opening {root.name}..."
    window.settle()
    assert window.stack.currentIndex() == 1
    window.close_project()
    assert window.stack.currentWidget() is window.start_page


def test_a_last_project_that_cannot_be_opened_shows_the_start_page(window, tmp_path):
    gone = str(tmp_path / "gone")
    window.show_opening(gone)
    assert not window.open_project(gone)
    assert window.stack.currentWidget() is window.start_page
    assert "Cannot reach" in window.start_page.problem.text()


def test_a_failed_read_shows_the_start_page_with_why(window, project, monkeypatch):
    from tik_manager5_hub.api import HubError

    root, _info = project

    raw = window.api.raw

    def broken(method, **params):
        if method == "project.open":
            raise HubError("the project's events cannot be read", "Corrupt")
        return raw(method, **params)

    monkeypatch.setattr(window.api, "raw", broken)
    monkeypatch.setattr(window, "fail", lambda *a, **k: None)
    window.show_opening(str(root))
    assert window.open_project(str(root))
    window.settle()
    assert window.stack.currentWidget() is window.start_page
    assert "cannot be read" in window.start_page.problem.text()


def test_a_slow_open_finishing_after_a_later_one_does_not_take_the_api(
    window, project, tmp_path, monkeypatch
):
    """Found: opening A (slow), then B from the Projects menu, and B finishing first left
    the window showing B while A's late open closed B's handle and put the api on A."""
    import shutil

    root_a, _info = project
    root_b = tmp_path / "other" / "demo"
    shutil.copytree(root_a, root_b)
    jobs = []
    monkeypatch.setattr(
        window.background, "run", lambda fn, done=None, failed=None: jobs.append((fn, done, failed))
    )
    closed = []
    raw = window.api.raw

    def spying(method, **params):
        if method == "project.close":
            closed.append(params["handle"])
        return raw(method, **params)

    monkeypatch.setattr(window.api, "raw", spying)
    assert window.open_project(str(root_a))
    assert window.open_project(str(root_b))
    (work_a, done_a, _), (work_b, done_b, _) = jobs
    done_b(work_b())
    handle_b = window.api.handle
    assert window.api.project_root == str(root_b)
    result_a = work_a()
    done_a(result_a)
    while len(jobs) > 2:  # the close of A's unadopted handle
        jobs.pop()[0]()
    assert window.api.project_root == str(root_b)
    assert window.api.handle == handle_b
    assert closed == [result_a[0]["handle"]]
    assert window.stack.currentIndex() == 1


def _spy_handles(api, monkeypatch):
    """The handles ``api`` was called with, and the ones it closed."""
    seen, closed = [], []
    raw = api.raw

    def spying(method, **params):
        if "handle" in params:
            seen.append(params["handle"])
        if method == "project.close":
            closed.append(params["handle"])
        return raw(method, **params)

    monkeypatch.setattr(api, "raw", spying)
    return seen, closed


def _swap_while_opening(window, project, monkeypatch, swap):
    """Open the project, swap the window's api with ``swap`` while the open's reads are
    done but not yet adopted, then let everything finish."""
    root, _info = project
    jobs = []
    monkeypatch.setattr(
        window.background, "run", lambda fn, done=None, failed=None: jobs.append((fn, done, failed))
    )
    assert window.open_project(str(root))
    work, done, _failed = jobs[0]
    result = work()
    swap()
    assert len(jobs) == 2  # it opens again, through the new api
    done(result)  # dropped: its handle is the old sidecar's
    jobs.pop()[0]()  # ... which closes it there
    work, done, _failed = jobs[1]
    done(work())
    return root, result[0]["handle"]


def test_a_dcc_attaching_while_a_project_opens_reopens_it_through_the_dcc(
    window, project, monkeypatch
):
    """Found: Maya launched from the hub attaching while a slow project opened. The open's
    handle (the hub's own sidecar's) went into Maya's api, and every call failed with an
    unknown handle."""
    from tik_manager5_hub.api import local_api

    own = window.api
    dcc = local_api(read_max_age=0.0)  # a sidecar of its own, its own handles
    dcc.hello()
    own_seen, own_closed = _spy_handles(own, monkeypatch)
    dcc_seen, _ = _spy_handles(dcc, monkeypatch)
    try:
        root, handle = _swap_while_opening(
            window, project, monkeypatch, lambda: window.adopt_launched_dcc(dcc)
        )
        assert window.api is dcc and dcc.project_root == str(root)
        assert handle in own_closed and handle not in dcc_seen
        assert dcc.handle not in own_seen
        assert window.stack.currentIndex() == 1
    finally:
        dcc.close_project()


def test_a_launched_dcc_exiting_while_a_project_opens_reopens_it_on_the_hubs_own(
    window, project, monkeypatch
):
    """The mirror: the launched DCC closing while a project opened through it."""
    from tik_manager5_hub.api import local_api

    dcc = window.api
    own = local_api(read_max_age=0.0)
    own.hello()
    window._own_api = own
    dcc_seen, dcc_closed = _spy_handles(dcc, monkeypatch)
    own_seen, _ = _spy_handles(own, monkeypatch)
    try:
        root, handle = _swap_while_opening(window, project, monkeypatch, window.detach_launched_dcc)
        assert window.api is own and own.project_root == str(root)
        assert handle in dcc_closed and handle not in own_seen
        assert own.handle not in dcc_seen
    finally:
        own.close_project()


def test_a_late_background_tree_read_does_not_undo_a_newer_reload(window, project):
    """A live update reads the tree on a worker; an action's reload meanwhile reads it on
    the window's thread. The older answer arriving last is dropped, and a Refresh it
    overtook does not stay "Refreshing..."."""
    root, _info = project
    window.open_project(str(root))
    window.settle()
    held = []
    real = window.background
    window.background = type("Held", (), {"run": lambda _s, *job: held.append(job)})()
    window.refresh()
    window.refresh(quiet=True)
    window.background = real
    assert window.status_text.text() == "Refreshing..."
    window.reload()
    nodes = window.nodes
    assert nodes
    for _fetch, done, _failed in held:
        done({"nodes": []})
    assert window.nodes is nodes and window.tree_panel.nodes
    assert window.status_text.text() == "" and window.refresh_action.isEnabled()
