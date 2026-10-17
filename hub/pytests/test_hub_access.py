"""The studio chip and Settings > Studio (TM5-121)."""

from __future__ import annotations

from tik_manager5.engine import Principal
from tik_manager5.engine.settings import Studio, UserSettings


def test_studio_chip_names_the_studio(window, tmp_path):
    chip = window.studio_chip
    assert chip.text() == "No studio"
    folder = tmp_path / "studio"
    folder.mkdir()
    UserSettings.load().set("general", "studio_folder", str(folder))
    chip.load(window.api)
    assert chip.text() == "No studio" and "Not a studio yet" in chip.toolTip()
    studio = Studio.init(folder, "Studio X", Principal("arda"))
    chip.load(window.api)
    assert chip.text() == f"Studio X · {studio.uid.replace('-', '')[-6:]}"
    assert studio.uid in chip.toolTip()
    UserSettings.load().set("general", "studio_folder", str(tmp_path / "gone"))
    chip.load(window.api)
    assert chip.text() == "Studio offline"


def test_new_project_is_bound_and_an_unknown_studio_shows_the_lock(
    qtbot, window, tmp_path, monkeypatch
):
    import shutil

    from tik_manager5_hub.views.new_project import NewProjectDialog

    folder = tmp_path / "x_common"
    folder.mkdir()
    uid = Studio.init(folder, "Studio X", Principal("arda"), mode="open").uid
    UserSettings.load().set("general", "studio_folder", str(folder))
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    dialog = NewProjectDialog(window.api, str(jobs), parent=window)
    qtbot.addWidget(dialog)
    assert dialog.studio_bind.isChecked() and "Studio X" in dialog.studio_bind.text()
    dialog.name.setText("Show")
    dialog.create()
    root = dialog.created["project_root"]
    assert window.open_project(root)
    window.settle()
    assert window.studio_chip.text().startswith("Studio X")
    assert "accepted this project" in window.studio_chip.toolTip()
    assert not window.studio_banner.isVisible()

    personal = NewProjectDialog(window.api, str(jobs), parent=window)
    qtbot.addWidget(personal)
    personal.name.setText("Mine")
    personal.studio_bind.setChecked(False)
    personal.create()
    assert window.open_project(personal.created["project_root"])
    window.settle()
    assert "default studio" in window.studio_chip.toolTip()

    # Another machine: the studio is mounted elsewhere and unknown here.
    moved = tmp_path / "Z" / "x_common"
    moved.parent.mkdir()
    shutil.move(str(folder), str(moved))
    monkeypatch.setenv("TIK_USER_SETTINGS", str(tmp_path / "other" / "settings.json"))
    assert window.open_project(root)
    window.settle()
    assert window.studio_banner.isVisible()
    assert "bound to Studio X" in window.studio_banner.text.text()
    assert window.studio_chip.text().endswith("not found")
    assert not window.studio_banner.locate(str(jobs))  # not that studio
    assert "not a studio" in window.studio_banner.text.text()
    assert window.studio_banner.locate(str(moved))
    assert not window.studio_banner.isVisible()
    assert window.studio_chip.text() == f"Studio X · {uid.replace('-', '')[-6:]}"
