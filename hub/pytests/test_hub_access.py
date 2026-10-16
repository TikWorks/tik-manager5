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
