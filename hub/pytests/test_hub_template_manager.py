"""Structure templates shared through the studio (TM5-164): Save as Template for Me or the
Studio, keeping tasks and settings, and the template manager under Settings."""

from __future__ import annotations

import json
from pathlib import Path


def _settings(window, page):
    from tik_manager5_hub.views.settings_dialog import SettingsDialog

    dialog = SettingsDialog(window.api, window.settings, parent=window, page=page)
    return dialog, dialog.pages[page]


def test_save_for_the_studio_then_rename_duplicate_and_delete(
    window, project, dialogs, tmp_path, monkeypatch
):
    studio = tmp_path / "studio"
    monkeypatch.setenv("TIK_STUDIO", str(studio))
    studio.mkdir()
    window.api.raw("studio.init", folder=str(studio), name="Studio")  # TM5-121
    window.open_project(str(project[0]))
    window.settle()
    dialogs.answers = [{"name": "Studio Show", "scope": "studio"}]
    window.save_as_template()
    assert "Saved the template Studio Show for the studio" in window.status_text.text()
    saved = studio / "templates" / "studio_show.json"
    data = json.loads(saved.read_text())
    assert '"categories"' in json.dumps(data["subprojects"])  # the tasks are kept

    dialog, page = _settings(window, "studio/templates")
    assert [t["name"] for t in page.templates] == ["Studio Show"]
    assert page.where.text() == f"Saved in {studio / 'templates'}"
    assert page.tree.topLevelItemCount() > 0
    assert page.rename_button.isEnabled() and page.delete_button.isEnabled()

    assert page.rename("Show Template", "Our usual")
    assert [t["name"] for t in page.templates] == ["Show Template"]
    assert not saved.exists() and (studio / "templates" / "show_template.json").exists()

    assert page.duplicate("Mine", "user")
    _dialog2, mine = _settings(window, "user/templates")
    names = [t["name"] for t in mine.templates]
    assert names[:5] == [
        "Empty Project",
        "Simple Project",
        "Asset Project",
        "Asset-Shot Project",
        "Asset-Sequence Project",
    ]
    assert "Mine" in names
    mine.table.selectRow(0)  # a built-in one: duplicate only
    assert not mine.rename_button.isEnabled() and mine.duplicate_button.isEnabled()

    dialogs.answers = [{}]
    assert page.delete()
    assert page.templates == [] and "moved to" in page.message.text()
    assert list(Path(studio / "templates" / ".trash").iterdir())


def test_save_for_me_only_without_a_studio(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    dialogs.answers = [{"name": "Just Mine", "keep_tasks": False}]
    window.save_as_template()
    seen = dialogs.seen[-1]
    assert not seen.fields["scope"].isEnabled()  # no studio folder: Me only
    assert "Saved the template Just Mine to" in window.status_text.text()
    dialog, page = _settings(window, "user/templates")
    row = next(t for t in page.templates if t["name"] == "Just Mine")
    assert row["settings"] == {} and row["summary"].endswith("1 task, 11 categories")
    assert "studio/templates" not in dialog.pages
