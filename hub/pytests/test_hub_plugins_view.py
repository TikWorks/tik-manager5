"""The Plugins view (TM5-110): every plugin with its scope, version, DCCs and load errors,
and New Plugin writing a template into a plugin folder."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

CHECK = '''
from tik_manager5.plugins import ValidationResult, Validator


class Naming(Validator):
    """Node names follow the studio's convention."""

    name = "naming"
    label = "Naming"
    dcc = "maya"
    version = "3"
    fast = True

    def check(self, context):
        return ValidationResult.ok()
'''


@pytest.fixture
def studio(tmp_path, monkeypatch):
    folder = tmp_path / "commons" / "plugins"
    (folder / "maya").mkdir(parents=True)
    (folder / "maya" / "naming.py").write_text(CHECK)
    (folder / "broken.py").write_text("import nothing_like_this\n")
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "commons"))
    return folder


def _open(window, qtbot):
    from tik_manager5_hub.views.plugins_dialog import PluginsDialog

    dialog = PluginsDialog(window.api, window.background, parent=window)
    qtbot.addWidget(dialog)
    dialog.load()
    qtbot.waitUntil(lambda: dialog.table.rowCount() > 0, timeout=30000)
    return dialog


def _rows(dialog):
    return [
        [dialog.table.item(r, c).text() for c in range(dialog.table.columnCount())]
        for r in range(dialog.table.rowCount())
    ]


def test_the_plugins_view_lists_scope_version_dccs_and_errors(window, studio, qtbot):
    window._fill_projects_menu()
    assert "Plugins..." in [a.text() for a in window.projects_menu.actions()]
    dialog = _open(window, qtbot)
    rows = _rows(dialog)
    naming = next(r for r in rows if r[1] == "Naming")
    assert naming[:5] == ["Validator", "Naming", "Studio", "3", "maya"]
    assert "runs after every save" in naming[5]
    assert any(r[2] == "Tik Manager" for r in rows)  # the built-in ones too
    assert "did not load" in dialog.header.text()
    errors = [dialog.errors.item(r, 1).text() for r in range(dialog.errors.rowCount())]
    assert any(Path(e).name == "broken.py" for e in errors)
    assert dialog.errors_label.text().startswith("Load errors (")

    dialog.kind.setCurrentIndex(dialog.kind.findData("hook"))
    assert all(r[0] == "Hook" for r in _rows(dialog))
    dialog.kind.setCurrentIndex(0)
    dialog.filter.setText("naming")
    assert [r[1] for r in _rows(dialog)] == ["Naming"]
    dialog.table.selectRow(0)
    text = dialog.detail.toPlainText()
    assert "Node names follow the studio's convention." in text and "sha256: " in text
    assert "tik plugins test naming" in text


def test_new_plugin_writes_a_template_and_lists_it(window, studio, qtbot, monkeypatch):
    from tik_manager5_hub.views.plugins_dialog import NewPluginDialog

    def answer(dialog):
        dialog.kind.setCurrentIndex(dialog.kind.findData("hook"))
        dialog.name.setText("farm_notify")
        dialog.scope.setCurrentIndex(dialog.scope.findData("studio"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(NewPluginDialog, "exec", answer)
    dialog = _open(window, qtbot)
    dialog.new_plugin()
    qtbot.waitUntil(lambda: (studio / "farm_notify.py").is_file(), timeout=30000)
    qtbot.waitUntil(lambda: any(r[1].startswith("Farm notify") for r in _rows(dialog)))
    # The reload keeps where the template went and how to try it above the folders line.
    text = dialog.message.text()
    assert "Wrote " in text and "tik plugins test farm_notify" in text and "Folders:" in text


def test_the_menu_opens_the_view(window, studio, qtbot, monkeypatch):
    from tik_manager5_hub.views import plugins_dialog

    shown = []
    monkeypatch.setattr(plugins_dialog.PluginsDialog, "exec", lambda d: shown.append(d) or 0)
    window.show_plugins()
    assert shown and shown[0].windowTitle() == "Plugins"
