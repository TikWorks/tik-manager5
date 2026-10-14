"""The hub's pieces that need no window: settings, DCC lookup, scene text, smoke run."""

from __future__ import annotations

import json

from tik_manager5_hub.dccs import DccResolver, normalise_dcc, pick_version
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.views.dcc_bar import scene_text


def test_settings_round_trip_keeps_unknown_keys(tmp_path):
    path = tmp_path / "hub.json"
    path.write_text(json.dumps({"python": "C:/py/python.exe", "theme": "light"}))
    settings = HubSettings.load(path)
    assert settings.theme == "light"
    settings.remember_project("D:/jobs/a")
    settings.remember_project("D:/jobs/b")
    settings.remember_project("D:/jobs/a")
    settings.save()
    data = json.loads(path.read_text())
    assert data["recent_projects"] == ["D:/jobs/a", "D:/jobs/b"]
    assert data["python"] == "C:/py/python.exe"


def test_unreadable_settings_give_defaults(tmp_path):
    path = tmp_path / "hub.json"
    path.write_text("{ not json")
    assert HubSettings.load(path).theme == "system"


def test_pick_version_matches_the_scene_or_refuses():
    found = [
        r"D:\Program Files\Maya2026\bin\maya.exe",
        r"D:\Program Files\Maya2027\bin\maya.exe",
    ]
    assert pick_version(found, "2027").endswith(r"Maya2027\bin\maya.exe")
    assert pick_version(found, None).endswith(r"Maya2027\bin\maya.exe")
    assert pick_version(found, "2024") is None


def test_maya_on_another_drive_is_found():
    present = {r"D:\Program Files\Maya2027\bin\maya.exe"}

    def globber(pattern):
        import fnmatch

        return [p for p in present if fnmatch.fnmatch(p.lower(), pattern.lower())]

    resolver = DccResolver(
        platform="win32",
        env=lambda name: r"C:\Program Files" if name == "ProgramFiles" else None,
        drives=["C:", "D:"],
        exists=lambda p: p in present,
        globber=globber,
    )
    found = resolver.resolve("maya", "2027")
    assert found is not None and found.path == r"D:\Program Files\Maya2027\bin\maya.exe"
    assert found.source == "install folder"


def test_settings_path_wins(tmp_path):
    exe = tmp_path / "maya.exe"
    exe.write_text("")
    resolver = DccResolver({"maya": str(exe)}, platform="linux", env=lambda _n: None)
    assert resolver.resolve("maya").source == "settings"


def test_normalise_dcc():
    assert normalise_dcc("Maya") == "maya"
    assert normalise_dcc("houdini_fx") == "houdini"
    assert normalise_dcc("", "/x/shot.blend") == "blender"


def test_scene_text():
    assert scene_text({"scene": "", "modified": False, "context": None})[0] == "Untitled scene"
    title, detail = scene_text(
        {
            "scene": "/p/a.ma",
            "modified": True,
            "context": {
                "work_name": "anim_Layout_main",
                "number": 3,
                "path": ["Seq", "SH01", "anim"],
                "category": "Layout",
            },
        }
    )
    assert title == "anim_Layout_main v003 (unsaved changes)"
    assert detail == "Seq / SH01 / anim / Layout"


def test_smoke_opens_the_project(project, capsys):
    from tik_manager5_hub.app import main

    assert main(["--smoke", str(project[0])]) == 0
    out = capsys.readouterr().out
    assert "records in the tree" in out and "smoke ok" in out


def test_subproject_icons_follow_tm4(qtbot):
    from tik_manager5_hub.views.icons import icon_kind, subproject_pixmap

    assert [icon_kind(t) for t in ("asset", "prop", "sequence", "season", "shot")] == [
        "asset",
        "asset",
        "sequence",
        "episode",
        "shot",
    ]
    assert icon_kind("global") == icon_kind("") == icon_kind(None) == icon_kind("build")
    assert icon_kind("Shot") == "shot"
    live = subproject_pixmap("shot", 16, ratio=2.0)
    assert (live.width(), live.devicePixelRatio()) == (32, 2.0)
    ghost = subproject_pixmap("shot", 16, deleted=True, ratio=2.0)
    assert live.toImage() != ghost.toImage()
    # The cut-outs are transparent: the reel's top hole shows the panel behind it.
    image = live.toImage()
    assert image.pixelColor(15, 5).alpha() == 0 and image.pixelColor(15, 12).alpha() == 255
