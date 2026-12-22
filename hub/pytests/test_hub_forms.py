"""Settings that do what they say (TM5-165): ranges, placeholders, visible_if, list and dict
editors, the wheel guard, and the thumbnail resolution and display ratio taking effect."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from tik_manager5_hub.views.category_publish import _SettingsForm
from tik_manager5_hub.views.form_fields import DictEditor, ListEditor
from tik_manager5_hub.views.settings_dialog import SettingsDialog, _Editor
from tik_manager5_hub.views.thumbnail_tools import prepare_image, save_jpeg
from tik_manager5_hub.wheel_guard import install_wheel_guard


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window


def _dialog(qtbot, window, page=""):
    dialog = SettingsDialog(window.api, window.settings, parent=window, page=page)
    qtbot.addWidget(dialog)
    return dialog


def _item(window, section, key):
    resolved = window.api.raw("settings.get", handle=window.api.handle)
    return next(i for i in resolved["items"] if i["section"] == section and i["key"] == key)


def _wheel(widget, up=True):
    event = QWheelEvent(
        QPointF(5, 5),
        QPointF(widget.mapToGlobal(QPoint(5, 5))),
        QPoint(0, 0),
        QPoint(0, 120 if up else -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_the_wheel_never_changes_an_unfocused_combo_or_spin_box(qtbot):
    install_wheel_guard()
    area = QScrollArea()
    body = QWidget()
    layout = QVBoxLayout(body)
    combo = QComboBox()
    combo.addItems(["one", "two", "three"])
    spin = QSpinBox()
    spin.setRange(0, 10)
    spin.setValue(5)
    layout.addWidget(combo)
    layout.addWidget(spin)
    area.setWidget(body)
    qtbot.addWidget(area)
    area.show()
    assert spin.focusPolicy() == Qt.FocusPolicy.StrongFocus  # never focused by the wheel
    _wheel(combo, up=False)
    _wheel(spin)
    assert combo.currentIndex() == 0 and spin.value() == 5
    guard = install_wheel_guard()
    assert guard is install_wheel_guard()  # installed once
    # Picked (focused), the wheel changes it as usual.
    spin.setFocus()
    if spin.hasFocus():  # offscreen platforms may not give focus
        _wheel(spin)
        assert spin.value() == 6


def test_preview_page_keeps_numbers_in_range_and_hides_what_does_not_apply(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/preview")
    page = dialog.pages["project/preview"]
    dialog.show()
    crf = page.rows["crf_value"][0].widgets[0]
    assert (crf.minimum(), crf.maximum()) == (0, 51)
    width = page.rows["thumbnail_resolution"][0].widgets[0]
    assert (width.minimum(), width.maximum()) == (16, 4096)
    ffmpeg = page.rows["ffmpeg_path"][0]
    assert ffmpeg.widgets[0].placeholderText().startswith("Empty: TIK_FFMPEG")
    assert any(b.text() == "Browse..." for b in ffmpeg.findChildren(type(dialog.apply_button)))
    assert page.labels["crf_value"].isVisible() and page.labels["codec"].isVisible()

    # Images only: no codec or CRF (TM4's "disables").
    fmt = page.rows["format"][0].widgets[0]
    fmt.setCurrentIndex(fmt.findData("image"))
    assert not page.labels["crf_value"].isVisible()
    assert not page.rows["codec"][0].isVisible()
    # The artist's own viewport: the viewport options go; HUDs stay.
    page.rows["viewport_as_it_is"][0].widgets[0].setChecked(True)
    assert not page.labels["show_grid"].isVisible()
    assert page.labels["show_fps"].isVisible()
    page.rows["huds_as_it_is"][0].widgets[0].setChecked(True)
    assert not page.labels["show_fps"].isVisible()
    assert dialog.apply()
    assert _item(opened, "preview", "format")["value"] == "image"


def test_list_and_dict_values_get_their_own_editors(qtbot):
    listed = _Editor({"key": "names", "type": "list", "default": []})
    qtbot.addWidget(listed)
    assert isinstance(listed.widgets[0], ListEditor)
    listed.set_value(["a", "b"])
    seen = []
    listed.changed.connect(lambda: seen.append(1))
    listed.widgets[0].add("c")
    listed.widgets[0].list.setCurrentRow(0)
    listed.widgets[0].move(1)
    assert listed.value() == ["b", "a", "c"] and seen
    listed.widgets[0].list.setCurrentRow(2)
    listed.widgets[0].remove()
    assert listed.value() == ["b", "a"]

    table = _Editor({"key": "dcc_versions", "type": "dict", "default": {}})
    qtbot.addWidget(table)
    editor = table.widgets[0]
    assert isinstance(editor, DictEditor)
    table.set_value({"maya": "2025", "frames": 24})
    editor.add("houdini", ">=20.5,<21")
    editor.table.item(1, 1).setText("25")
    assert table.value() == {"maya": "2025", "frames": 25, "houdini": ">=20.5,<21"}


def test_plugin_options_follow_their_rules(qtbot):
    form = _SettingsForm()
    qtbot.addWidget(form)
    plugin = {
        "label": "Preview",
        "settings": {
            "format": {"type": "str", "default": "video", "choices": ["video", "image"]},
            "crf": {
                "type": "int",
                "default": 23,
                "min": 0,
                "max": 51,
                "visible_if": [{"key": "format", "equals": "video"}],
            },
            "folder": {"type": "str", "default": "", "placeholder": "Empty: next to the scene"},
            "tags": {"type": "dict", "default": {"a": "1"}},
        },
    }
    form.show_plugin(plugin, None, {})
    form.show()
    fields = {path[-1]: widget for path, (widget, _spec) in form.editors.items()}
    assert fields["folder"].placeholderText() == "Empty: next to the scene"
    assert isinstance(fields["tags"], DictEditor)
    fields["crf"].setText("80")
    assert form.values() == {} and form.problems() == ["crf: 80 must be at most 51."]
    fields["crf"].setText("18")
    assert form.values() == {"crf": 18}
    assert form.form.isRowVisible(form.fields[("crf",)])
    fields["format"].setCurrentIndex(fields["format"].findData("image"))
    assert not form.form.isRowVisible(form.fields[("crf",)])
    fields["crf"].setText("80")
    assert form.problems() == []  # hidden, so it stops nothing
    fields["tags"].add("b", "2")
    assert form.values()["tags"] == {"a": "1", "b": "2"}


def test_an_infinite_number_keeps_the_default(qtbot):
    form = _SettingsForm()
    qtbot.addWidget(form)
    plugin = {
        "label": "Alembic",
        "settings": {
            "step": {"type": "int", "default": 1},
            "size": {"type": "vectorInt", "default": [1, 1]},
        },
    }
    form.show_plugin(plugin, None, {})
    fields = {path[-1]: widget for path, (widget, _spec) in form.editors.items()}
    fields["step"].setText("1e999")
    fields["size"].setText("1, inf")
    assert form.values() == {}  # no OverflowError: the defaults stay
    assert form.problems() == [
        "step: 1e999 is not a number.",
        "size: 1, inf is not a list of numbers.",
    ]
    form.update_visibility()


def test_a_refused_value_is_marked_and_kept_for_when_the_plugin_comes_back(qtbot):
    form = _SettingsForm()
    qtbot.addWidget(form)
    crf = {"crf": {"type": "int", "default": 23, "min": 0, "max": 51, "label": "Quality"}}
    preview = {"name": "preview", "label": "Preview", "settings": crf}
    form.show_plugin(preview, None, {})
    editor = form.editors[("crf",)][0]
    editor.setText("80")
    editor.editingFinished.emit()
    assert editor.property("role") == "invalid"
    assert not form.problem.isHidden()
    assert form.problem.text() == "Quality: 80 must be at most 51."

    form.show_plugin({"name": "usd", "label": "USD", "settings": {}}, None, {})
    assert form.problem.isHidden()
    assert form.problems() == ["Preview: 80 is not a value it takes."]
    assert form.problems({"usd"}) == []  # a plugin that does not run stops nothing

    form.show_plugin(preview, None, {})
    editor = form.editors[("crf",)][0]
    assert editor.text() == "80" and not form.problem.isHidden()
    editor.setText("18")
    editor.editingFinished.emit()
    assert form.problem.isHidden() and not editor.property("role") and form.problems() == []


def test_metadata_definitions_take_a_range(qtbot, opened):
    dialog = _dialog(qtbot, opened, "project/metadata")
    page = dialog.pages["project/metadata"]
    page.new_name.setText("takes")
    page._add()
    row = page._row_of("takes")
    kind, default, limits = (page.table.cellWidget(row, c) for c in (1, 2, 4))
    kind.setCurrentIndex(kind.findData("integer"))
    limits.setText("1..")
    default.setText("0")
    default.editingFinished.emit()
    assert "at least 1" in page.problem.text()
    default.setText("3")
    default.editingFinished.emit()
    assert dialog.apply()
    takes = _item(opened, "metadata", "takes")
    assert takes["value"] == {"type": "integer", "default": 3, "min": 1}
    project_id = opened.api.call("project.tree")["nodes"][0]["id"]
    with pytest.raises(Exception, match="at least 1"):
        opened.api.call("metadata.set", record_id=project_id, key="takes", value=0)


def test_thumbnail_resolution_and_display_ratio_take_effect(qtbot, opened, tmp_path):
    big = QImage(1000, 500, QImage.Format.Format_RGB888)
    big.fill(Qt.GlobalColor.darkCyan)
    source = str(tmp_path / "big.png")
    assert big.save(source)
    path, made = prepare_image(source, (220, 124))
    assert made and QImage(path).size().toTuple() == (220, 110)  # whole, fitted in
    assert QImage(save_jpeg(big)).width() == 1000  # no size: kept up to the cap

    opened.api.call(
        "settings.set",
        scope="project",
        section="preview",
        key="thumbnail_resolution",
        value=[320, 180],
    )
    opened.api.call(
        "settings.set",
        scope="project",
        section="preview",
        key="thumbnail_display_ratio",
        value="1:1",
    )
    opened.load_display_ratio()
    assert opened.thumbnail_size == (320, 180)
    delegate = opened.works_panel.versions.itemDelegate()
    assert delegate.thumb_w == 64  # square frames in the versions list too
    opened.works_panel.set_display_ratio(None)
    assert delegate.thumb_w == 112
