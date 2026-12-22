"""The Settings window: user, project and studio pages, where each value comes from, and
what applying changes does (decision 0011)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel

from tik_manager5.engine.settings import UserSettings
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.views.settings_dialog import SettingsDialog


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window


def _dialog(qtbot, window, page=""):
    dialog = SettingsDialog(window.api, window.settings, parent=window, page=page)
    qtbot.addWidget(dialog)
    return dialog


def _nav(dialog):
    out = {}
    for i in range(dialog.nav.topLevelItemCount()):
        group = dialog.nav.topLevelItem(i)
        out[group.text(0)] = [group.child(j).text(0) for j in range(group.childCount())]
    return out


def _item(window, section, key):
    resolved = window.api.raw("settings.get", handle=window.api.handle)
    return next(i for i in resolved["items"] if i["section"] == section and i["key"] == key)


def test_without_a_project_only_user_pages_open(qtbot, window):
    dialog = _dialog(qtbot, window)
    nav = _nav(dialog)
    assert nav["User"] == [
        "General",
        "DCC Applications",
        "Viewers",
        "Localization",
        "Templates",
        "Updates",
        "Help and Support",
    ]
    assert nav["Project"] == ["Open a project to change its settings."]
    assert nav["Studio"][0].startswith("Pick a studio folder")
    assert dialog.current_page() == "user/general"
    assert not dialog.apply_button.isEnabled()


def test_a_project_value_is_set_here_and_reset_inherits(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/preview")
    assert "Project  ·  Demo Show" in _nav(dialog)
    page = dialog.pages["project/preview"]
    editor, badge, reset, _item_ = page.rows["codec"]
    assert badge.text() == "Default" and not reset.isVisible()

    editor.widgets[0].setCurrentIndex(editor.widgets[0].findData("prores"))
    assert badge.text() == "Changed"
    assert dialog.apply_button.isEnabled()
    assert dialog.summary.text() == "1 unsaved change"
    assert dialog.apply()
    assert _item(opened, "preview", "codec")["source"] == "project"
    editor, badge, reset, _item_ = dialog.pages["project/preview"].rows["codec"]
    assert badge.text() == "Set here" and not reset.isHidden()

    reset.click()
    assert dialog.apply()
    assert _item(opened, "preview", "codec")["source"] == "default"


def test_preview_keys_say_which_dcc_uses_them(qtbot, opened, monkeypatch):
    page = _dialog(qtbot, opened, "project/preview").pages["project/preview"]
    labels = {
        w.text() for w in page.findChildren(QLabel) if w.text().startswith(("Film gate", "CRF"))
    }
    assert labels == {"Film gate  ·  Maya only", "CRF value"}
    monkeypatch.setattr(opened.api, "dcc", {"name": "houdini"})
    page = _dialog(qtbot, opened, "project/preview").pages["project/preview"]
    gate = next(w for w in page.findChildren(QLabel) if w.text().startswith("Film gate"))
    assert gate.property("role") == "muted"
    assert gate.toolTip().startswith("Houdini does not use this; only Maya does.")
    assert page.rows["display_film_gate"][0].isEnabled()  # still set for Maya users


def test_cancel_writes_nothing(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/preview")
    box = dialog.pages["project/preview"].rows["show_grid"][0].widgets[0]
    box.setChecked(True)
    assert dialog.pending
    dialog.reject()
    assert _item(opened, "preview", "show_grid")["source"] == "default"


def test_studio_folder_brings_studio_pages_and_categories(qtbot, opened, tmp_path, dialogs):
    studio = tmp_path / "studio"
    studio.mkdir()
    dialog = _dialog(qtbot, opened)
    general = dialog.pages["user/general"]
    editor = general.rows["studio_folder"][0]
    editor.widgets[0].setText(str(studio))
    editor.changed.emit()
    assert dialog.apply()
    assert UserSettings.load().get("general", "studio_folder") == str(studio)
    # Picking a folder makes no studio (TM5-121): only Create studio here does.
    assert _nav(dialog)["Studio  ·  studio"] == ["Studio"]
    assert not (studio / ".tik-studio").exists()
    page = dialog.pages["studio/studio"]
    assert not page.create()  # no name
    page.name_edit.setText("Studio X")
    assert page.create()
    assert _nav(dialog)["Studio  ·  Studio X"] == [
        "Studio",
        "People",
        "Plugin approval",
        "Preview",
        "Scene Checks",
        "Publishing",
        "Categories",
        "Metadata",
        "Plugin Settings",
        "Launch Profiles",
        "Localization Policy",
        "Updates",
        "Help and Support",
        "Projects",
        "Viewers",
        "Templates",
    ]

    # A studio category for asset tasks, and the project archives Temp.
    categories = dialog.pages["studio/categories"]
    categories.new_name.setText("Groom")
    categories._add()
    row = categories._row_of("Groom")
    kind = categories.table.cellWidget(row, 1)
    kind.setCurrentIndex(kind.findData("asset"))
    project_categories = dialog.pages["project/categories"]
    row = project_categories._row_of("Temp")
    project_categories.table.cellWidget(row, 3).findChild(QCheckBox).setChecked(True)
    assert len(dialog.pending) == 2
    assert dialog.apply()
    groom = _item(opened, "categories", "Groom")
    assert groom["value"] == {"type": "asset", "archived": False}
    assert groom["source"] == "studio"
    temp = _item(opened, "categories", "Temp")
    assert temp["source"] == "project"
    assert temp["value"]["archived"] and temp["value"]["extracts"] == ["source"]  # kept
    assert (studio / ".tik-studio").is_dir()

    # New Task offers them: Groom ticked for an asset subproject, Temp gone.
    assets = next(n for n in opened.nodes if n["kind"] == "subproject" and n["label"] == "Assets")
    dialogs.answers = [{"name": "fur"}]
    opened.new_task(assets)
    opened.settle()
    task = next(n for n in opened.nodes if n["kind"] == "task" and n["label"] == "fur")
    made = {n["label"] for n in opened.nodes if n["parent_id"] == task["id"]}
    assert made == {"Model", "Assembly", "LookDev", "Rig", "Groom"}


def test_settings_say_which_categories_new_task_ticks(qtbot, opened, dialogs):
    """TM5-194: a category unticked in Settings is offered by New Task, unticked."""
    dialog = _dialog(qtbot, opened, "project/categories")

    def box(name, column):
        page = dialog.pages["project/categories"]  # Apply builds the pages again
        return page.table.cellWidget(page._row_of(name), column).findChild(QCheckBox)

    assert box("Assembly", 2).isChecked()  # as TM4: every category of the type
    box("Assembly", 2).setChecked(False)
    assert [key for _scope, _section, key in dialog.pending] == ["Assembly"]
    box("Temp", 3).setChecked(True)
    assert box("Temp", 2).isHidden()  # archived: New Task does not offer it
    assert dialog.apply()
    stored = _item(opened, "categories", "Assembly")["value"]
    assert stored["ticked"] is False and stored["extracts"] == ["source"]  # the rest is kept
    assert not box("Assembly", 2).isChecked()

    assets = next(n for n in opened.nodes if n["kind"] == "subproject" and n["label"] == "Assets")
    dialogs.answers = [{"name": "fur"}]
    opened.new_task(assets)
    opened.settle()
    task = next(n for n in opened.nodes if n["kind"] == "task" and n["label"] == "fur")
    made = {n["label"] for n in opened.nodes if n["parent_id"] == task["id"]}
    assert made == {"Model", "LookDev", "Rig"}

    # Ticked again: stored as before the setting existed.
    box("Assembly", 2).setChecked(True)
    assert dialog.apply()
    assert "ticked" not in _item(opened, "categories", "Assembly")["value"]


def test_thumbnail_size_is_set_in_settings_and_kept(qtbot, opened):
    """TM5-195: the versions list's thumbnails, sized by the person."""
    delegate = opened.works_panel.versions.itemDelegate()
    assert (delegate.thumb_w, delegate.thumb_h) == (114, 64)  # 16:9
    dialog = _dialog(qtbot, opened, "user/general")
    dialog.on_hub_applied = opened.show_thumbnail_size
    combo = dialog.pages["user/general"].thumbnails
    assert combo.currentText() == "Automatic"

    def pick(name):
        combo.setCurrentIndex(combo.findData(name))
        assert dialog.apply()

    pick("large")
    assert (delegate.thumb_w, delegate.thumb_h) == (171, 96) and not delegate.compact
    opened.set_density("compact", save=False)
    assert delegate.thumb_h == 96  # the person's size, whatever the density
    opened.set_density("comfortable", save=False)
    pick("small")
    assert delegate.thumb_h == 40 and delegate.compact  # two lines of text fit beside it
    assert not opened.works_panel.works.itemDelegate().compact
    assert HubSettings.load(opened.settings.path).thumbnails == "small"
    pick("auto")
    assert delegate.thumb_h == 64 and not delegate.compact
    opened.set_density("compact", save=False)
    assert delegate.thumb_h == 40


def test_metadata_definitions_type_values(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/metadata")
    page = dialog.pages["project/metadata"]
    page.new_name.setText("look")
    page._add()
    row = page._row_of("look")
    kind, default, choices = (page.table.cellWidget(row, c) for c in (1, 2, 3))
    choices.setText("day, night")
    kind.setCurrentIndex(kind.findData("combo"))
    default.setText("dusk")
    default.editingFinished.emit()
    assert "day, night" in page.problem.text()
    default.setText("night")
    default.editingFinished.emit()
    assert dialog.apply()
    look = _item(opened, "metadata", "look")
    assert look["value"] == {"type": "combo", "default": "night", "enum": ["day", "night"]}
    project_id = opened.api.call("project.tree")["nodes"][0]["id"]
    with pytest.raises(Exception, match="day, night"):
        opened.api.call("metadata.set", record_id=project_id, key="look", value="dusk")


def test_dcc_applications_detect_and_save_per_version(qtbot, window, settings):
    from tik_manager5_hub.dccs import DccResolver

    found = {
        "maya": ["C:/Program Files/Autodesk/Maya2026/bin/maya.exe"],
        "blender": ["C:/Program Files/Blender Foundation/Blender 4.2/blender.exe"],
    }

    class Fake(DccResolver):
        def installed(self, dcc):
            return found.get(dcc, [])

    settings.dcc_executables = {"maya@2027": "D:/Program Files/Maya2027/bin/maya.exe"}
    dialog = _dialog(qtbot, window, "user/dccs")
    page = dialog.dcc_page
    assert page.table.rowCount() == 1
    assert page.detect(Fake()) == 2
    assert page.detect(Fake()) == 0  # already listed
    assert dialog.apply()
    assert settings.dcc_executables == {
        "maya@2027": "D:/Program Files/Maya2027/bin/maya.exe",
        "maya@2026": "C:/Program Files/Autodesk/Maya2026/bin/maya.exe",
        "blender@4.2": "C:/Program Files/Blender Foundation/Blender 4.2/blender.exe",
    }


def test_theme_and_projects_root_go_to_hub_json(qtbot, window, settings, tmp_path):
    applied = []
    dialog = SettingsDialog(
        window.api, settings, parent=window, on_hub_applied=lambda: applied.append(True)
    )
    qtbot.addWidget(dialog)
    general = dialog.pages["user/general"]
    general.theme.setCurrentIndex(general.theme.findData("light"))
    general.projects_root.widgets[0].setText(str(tmp_path))
    general.projects_root.changed.emit()
    assert dialog.apply()
    assert (settings.theme, settings.projects_root) == ("light", str(tmp_path))
    assert applied == [True]
    assert isinstance(general.theme, QComboBox)


def test_a_rebuild_keeps_unsaved_hub_settings(qtbot, window, settings, tmp_path):
    """People, Access and Studio actions rebuild the pages: what Apply has not saved yet
    stays on them, and Apply still saves it."""
    settings.theme = "dark"
    dialog = _dialog(qtbot, window)
    general = dialog.pages["user/general"]
    general.theme.setCurrentIndex(general.theme.findData("light"))
    general.plugin_dirs.setPlainText(str(tmp_path))
    dialog.dcc_page._add_row("maya", "2024", "/x/maya")
    dialog.dcc_page._add_row("blender", "4.2", "")  # no program picked yet
    dialog.dccs_changed()
    dialog.reload("studio/people")
    general = dialog.pages["user/general"]
    assert general.theme.currentData() == "light"
    assert general.plugin_dirs_value() == [str(tmp_path)]
    assert dialog.dcc_page.executables() == {"maya@2024": "/x/maya"}
    assert dialog.dcc_page.rows() == [("maya", "2024", "/x/maya"), ("blender", "4.2", "")]
    assert dialog.summary.text() == "Unsaved changes"
    assert dialog.apply()
    assert (settings.theme, settings.plugin_dirs) == ("light", [str(tmp_path)])
    assert settings.dcc_executables == {"maya@2024": "/x/maya"}


def test_plugin_folders_reach_the_dccs_the_hub_starts(
    qtbot, window, settings, tmp_path, monkeypatch
):
    import os

    from tik_manager5_hub.dccs import DccExecutable, launch_dcc

    dialog = SettingsDialog(window.api, settings, parent=window)
    qtbot.addWidget(dialog)
    general = dialog.pages["user/general"]
    general.plugin_dirs.setPlainText(f"{tmp_path / 'a'}\n\n  {tmp_path / 'b'}  \n")
    assert dialog.apply_button.isEnabled()
    assert dialog.apply()
    assert settings.plugin_dirs == [str(tmp_path / "a"), str(tmp_path / "b")]

    started = []
    maya = DccExecutable("maya", "/apps/maya", "test")
    monkeypatch.setenv("TIK_PLUGIN_PATH", "/farm")
    launch_dcc(
        maya,
        "/show",
        plugin_dirs=settings.plugin_dirs,
        popen=lambda a, **kw: started.append(kw["env"]),
    )
    monkeypatch.delenv("TIK_PLUGIN_PATH")
    launch_dcc(maya, "/show", plugin_dirs=[], popen=lambda a, **kw: started.append(kw["env"]))
    env, bare = started
    assert env["TIK_PROJECT_ROOT"] == "/show"
    assert env["TIK_PLUGIN_PATH"].split(os.pathsep) == [
        str(tmp_path / "a"),
        str(tmp_path / "b"),
        "/farm",
    ]
    assert "TIK_PLUGIN_PATH" not in bare


def test_viewers_open_published_files(qtbot, window, monkeypatch, tmp_path):
    from tik_manager5_hub import actions

    opened = []
    monkeypatch.setattr(
        actions, "open_with_viewer", lambda path, viewers: opened.append((path, dict(viewers)))
    )
    UserSettings.load().set("viewers", "usd_viewer", "/opt/usd/usdview")
    published = tmp_path / "asset.usd"
    published.write_text("#usda 1.0")
    window.view_file(str(published))
    ((path, viewers),) = opened
    assert path == str(published) and viewers["usd_viewer"] == "/opt/usd/usdview"
    assert viewers["video_player"] == ""  # every type, the user's, else the studio's
    window.view_file(str(tmp_path / "gone.usd"))
    assert "missing" in window.status_text.text()


def test_settings_button_opens_the_window(qtbot, window, monkeypatch):
    seen = []
    monkeypatch.setattr(SettingsDialog, "exec", lambda self: seen.append(self) or 0)
    window.settings_action.trigger()
    assert seen and seen[0].current_page() == "user/general"


def test_a_categorys_publish_is_edited_here(qtbot, opened):
    from tik_manager5_hub.views.category_publish import preview_lines

    dialog = _dialog(qtbot, opened, "project/categories")
    page = dialog.pages["project/categories"]
    row = page._row_of("Rig")
    assert page.table.cellWidget(row, 4).text() == "2 validations · 3 extracts"
    editor = page.edit_publish("Rig", exec_dialog=False)
    qtbot.addWidget(editor)
    assert editor.validations.names() == ["forbidden_nodes", "turtle"]
    # Every Maya validator is offered, with the DCCs that have it.
    offered = [
        editor.validations.choice.itemData(i) for i in range(editor.validations.choice.count())
    ]
    assert "ngons" in offered and "turtle" not in offered
    assert "Maya" in editor.validations.list.item(0).text()

    editor.validations.list.setCurrentRow(1)
    editor.validations.remove_current()
    editor.validations.add_choice("ngons")
    editor.validations.add_choice("unique_names")
    editor.validations.list.setCurrentRow(2)
    editor.validations.move(-1)
    editor.extracts.add_choice("alembic")
    editor.label.setText("Rigging")
    assert "Rig in Maya runs 3 validators and produces source (.mb), alembic (.abc)" in (
        editor.preview.text()
    )
    value = editor.value()
    assert value["validations"] == ["forbidden_nodes", "unique_names", "ngons"]
    assert value["extracts"] == ["source", "rig", "rig_extras", "alembic"]
    assert value["label"] == "Rigging" and value["type"] == "asset"

    page.publish_edited("Rig", value)
    assert dialog.apply()
    rig = _item(opened, "categories", "Rig")
    assert rig["source"] == "project"
    assert rig["value"]["validations"] == ["forbidden_nodes", "unique_names", "ngons"]

    lines = preview_lines("Rig", rig["value"], dialog.catalog())
    houdini = next(line for line in lines if "Houdini" in line)
    assert houdini == (
        "Rig in Houdini runs 0 validators and produces source (.hip, .hiplc, .hipnc), "
        "alembic (.abc); not in Houdini: forbidden_nodes, unique_names, ngons, rig, rig_extras."
    )


def test_category_settings_for_one_plugin(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/categories")
    page = dialog.pages["project/categories"]
    editor = page.edit_publish("Animation", exec_dialog=False)
    qtbot.addWidget(editor)
    alembic = next(
        i
        for i in range(editor.extracts.list.count())
        if editor.extracts.list.item(i).data(Qt.ItemDataRole.UserRole) == "alembic"
    )
    editor.extracts.list.setCurrentRow(alembic)
    fields = {path: widget for path, (widget, _spec) in editor.form.editors.items()}
    assert ("Animation", "sub_steps") in fields
    fields[("Animation", "sub_steps")].setText("4")
    fields[("Animation", "start_frame")].setText("1001")
    value = editor.value()
    assert value["settings"] == {"alembic": {"Animation": {"sub_steps": 4, "start_frame": 1001.0}}}


def test_plugin_settings_page_sets_a_plugin_for_the_project(qtbot, opened):
    """TM5-169: Project > Plugin Settings, one plugin at a time; a bound setting says
    which metadata it follows."""
    dialog = _dialog(qtbot, opened, "project/plugins")
    assert "Plugin Settings" in _nav(dialog)["Project  ·  Demo Show"]
    page = dialog.pages["project/plugins"]
    page.select("alembic")
    fields = {path: widget for path, (widget, _spec) in page.form.editors.items()}
    assert ("Fx", "sub_steps") in fields and ("Animation", "sub_steps") in fields
    sources = [label.text() for label in page.form.findChildren(QLabel, "source")]
    assert "follows start_frame metadata" in sources
    fields[("Animation", "sub_steps")].setText("3")
    fields[("Animation", "sub_steps")].editingFinished.emit()
    assert dialog.apply()
    item = _item(opened, "plugins", "alembic")
    assert item["scopes"] == {"project": {"Animation": {"sub_steps": 3}}}


# Searching (TM5-178) -------------------------------------------------------------------------


def _shown_rows(page):
    return {key for key, (_text, widgets) in page.search_rows.items() if not widgets[0].isHidden()}


def _row_hidden(page, key):
    return page.search_rows[key][1][0].isHidden()


def test_search_narrows_the_pages_and_their_rows(qtbot, opened):
    dialog = _dialog(qtbot, opened)
    found = dialog.search_settings("codec")
    assert found["project/preview"] == 1
    assert "user/general" not in found
    page = dialog.pages["project/preview"]
    assert not _row_hidden(page, "codec")
    assert _row_hidden(page, "crf_value") and _row_hidden(page, "resolution")
    assert dialog.current_page() == "project/preview"  # the first match is picked
    assert dialog.search.property("role") == "filter-active"
    nav = _nav(dialog)
    assert "Preview  (1)" in nav["Project  ·  Demo Show"]
    general = dialog.nav.topLevelItem(0).child(0)
    assert general.isHidden()


def test_search_matches_help_words_in_any_order_and_case(qtbot, opened):
    dialog = _dialog(qtbot, opened)
    assert "project/preview" in dialog.search_settings("editorial")  # only in the help
    assert "project/preview" in dialog.search_settings("CODEC video")
    assert not dialog.search_settings("codec banana")
    assert dialog.no_match.isVisibleTo(dialog)
    assert dialog.stack.isHidden() and dialog.nav.isHidden()  # no stale page beside it
    dialog.search_settings("codec")
    assert not dialog.stack.isHidden() and not dialog.nav.isHidden()


def test_clearing_the_search_shows_everything_and_keeps_the_page(qtbot, opened):
    dialog = _dialog(qtbot, opened)
    dialog.search.setText("codec")
    assert dialog.current_page() == "project/preview"
    dialog.search.clear()
    page = dialog.pages["project/preview"]
    assert not _row_hidden(page, "crf_value") and not _row_hidden(page, "resolution")
    assert dialog.current_page() == "project/preview"
    assert "Preview" in _nav(dialog)["Project  ·  Demo Show"]
    assert not dialog.nav.topLevelItem(0).child(0).isHidden()
    assert dialog.search.property("role") == "filter"
    assert not dialog.no_match.isVisibleTo(dialog)


def test_a_page_named_by_the_search_shows_whole(qtbot, window):
    dialog = _dialog(qtbot, window)
    found = dialog.search_settings("dcc applications")
    assert "user/dccs" in found
    found = dialog.search_settings("viewers")
    viewers = dialog.pages["user/viewers"]
    assert found["user/viewers"] == len(viewers.search_rows)
    assert _shown_rows(viewers) == set(viewers.search_rows)


def test_the_hubs_own_settings_are_found(qtbot, window):
    dialog = _dialog(qtbot, window)
    found = dialog.search_settings("theme")
    assert found["user/general"] == 1
    general = dialog.pages["user/general"]
    assert _shown_rows(general) == {"hub_theme"}
    assert general.projects_root.isHidden()
    assert "user/general" in dialog.search_settings("plugin folders")
    assert _shown_rows(general) == {"hub_plugin_dirs"}


def test_a_key_its_rules_hide_stays_hidden_while_searching(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/preview")
    page = dialog.pages["project/preview"]
    page.rows["format"][0].widgets[0].setCurrentIndex(
        page.rows["format"][0].widgets[0].findData("image")
    )
    assert "project/preview" not in dialog.search_settings("crf")
    dialog.search_settings("")
    assert _row_hidden(page, "crf_value")  # still hidden by the format


def test_search_keeps_pending_changes_and_survives_apply(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/preview")
    editor = dialog.pages["project/preview"].rows["codec"][0]
    editor.widgets[0].setCurrentIndex(editor.widgets[0].findData("prores"))
    dialog.search.setText("codec")
    dialog.search.setText("resolution")
    assert dialog.pending == {("project", "preview", "codec"): "prores"}
    dialog.search.setText("codec")
    assert dialog.apply()
    page = dialog.pages["project/preview"]  # rebuilt by the apply
    assert not _row_hidden(page, "codec") and _row_hidden(page, "resolution")


def test_escape_and_enter_in_the_search_neither_close_nor_apply(qtbot, opened):
    dialog = _dialog(qtbot, opened)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.search.setFocus()
    qtbot.keyClicks(dialog.search, "codec")
    qtbot.keyClick(dialog.search, Qt.Key.Key_Return)
    assert dialog.isVisible() and dialog.result() == 0
    dialog.search.setFocus()
    qtbot.keyClick(dialog.search, Qt.Key.Key_Escape)
    assert dialog.isVisible()
    assert dialog.search.text() == ""


def test_search_narrows_a_definitions_table_to_its_matching_rows(qtbot, opened):
    dialog = _dialog(qtbot, opened)
    page = dialog.pages["project/metadata"]
    names = [page.table.item(r, 0).text() for r in range(page.table.rowCount())]
    target = next(n for n in names if "_" in n)
    found = dialog.search_settings(target.replace("_", " "))
    shown = [
        page.table.item(r, 0).text()
        for r in range(page.table.rowCount())
        if not page.table.isRowHidden(r)
    ]
    assert target in shown and len(shown) < len(names)
    assert found["project/metadata"] == len(shown)
    dialog.search_settings("")
    assert not any(page.table.isRowHidden(r) for r in range(page.table.rowCount()))
