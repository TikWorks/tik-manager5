"""HoudiniHandler against a fake ``hou`` injected into ``sys.modules``."""

from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tik_bridge.handlers import handler_for
from tik_bridge.handlers.houdini import (
    STAMP_ID_PARM,
    STAMP_NUMBER_PARM,
    HoudiniHandler,
    job_relative,
    node_name_for,
)
from tik_bridge.session import Session

from .fake_hou import Node, Parm, make_hou


@pytest.fixture
def hou(monkeypatch):
    module = make_hou()
    monkeypatch.setitem(sys.modules, "hou", module)
    return module


def test_module_imports_without_houdini():
    handler = handler_for("Houdini")
    assert isinstance(handler, HoudiniHandler)
    assert handler.file_formats == [".hip", ".hiplc", ".hipnc"]


@pytest.mark.parametrize(
    ("license_category", "requested", "written", "formats"),
    [
        ("Commercial", ".hip", ".hip", [".hip", ".hiplc", ".hipnc"]),
        ("Commercial", ".hiplc", ".hiplc", [".hip", ".hiplc", ".hipnc"]),
        ("Indie", ".hip", ".hiplc", [".hiplc", ".hipnc", ".hip"]),
        ("Apprentice", ".hip", ".hipnc", [".hipnc", ".hip", ".hiplc"]),
        ("Education", ".hiplc", ".hipnc", [".hipnc", ".hip", ".hiplc"]),
    ],
)
def test_save_as_follows_license(hou, tmp_path, license_category, requested, written, formats):
    hou.license = license_category
    handler = HoudiniHandler()
    assert handler.file_formats == formats
    target = tmp_path / "shot" / ("main_v001" + requested)
    result = handler.save_as(str(target))
    assert result == str(target.with_suffix(written))
    assert ("save", result) in hou.calls
    assert Path(result).read_text() == "hip " + written
    assert handler.current_scene() == result


def test_save_as_rejects_other_formats(hou, tmp_path):
    with pytest.raises(ValueError, match=r"\.ma"):
        HoudiniHandler().save_as(str(tmp_path / "x.ma"))


def test_scene_state_open_and_plain_save(hou, tmp_path):
    handler = HoudiniHandler()
    assert handler.current_scene() is None  # untitled.hip
    hou.hipFile.dirty = True
    assert handler.is_modified()
    target = tmp_path / "a.hip"
    handler.save_as(str(target))
    hou.calls.clear()
    handler.save(str(target))
    assert hou.calls == [("save", None)]
    handler.open(str(tmp_path / "b.hip"), force=False)
    assert hou.calls[-1] == ("load", str(tmp_path / "b.hip"), False)


def test_hython_tells_changes_without_has_unsaved_changes(hou, tmp_path):
    """hython keeps ``hasUnsavedChanges()`` true even right after a save; the handler
    compares the scene with what it saved or opened, so a headless publish saves no
    needless work versions."""
    hou.ui_available = False
    handler = HoudiniHandler()
    target = handler.save_as(str(tmp_path / "main_v001.hip"))
    hou.hipFile.dirty = True  # what hython reports
    assert not handler.is_modified()

    hou.node("/obj").createNode("geo", "ball")
    assert handler.is_modified()
    handler.save(target)
    assert not handler.is_modified()

    hou.setFps(25)  # a validator's fix
    assert handler.is_modified()
    handler.open(target)
    assert not handler.is_modified()

    hou.hipFile.load(str(tmp_path / "other.hip"))  # opened without Tik Manager
    hou.hipFile.dirty = True
    assert handler.is_modified()

    hou.ui_available = True  # Houdini's own answer in the UI
    hou.hipFile.dirty = False
    assert not handler.is_modified()


def test_thumbnail_flipbooks_current_frame(hou, tmp_path):
    path = tmp_path / "thumbs" / "main_v001.jpg"
    assert HoudiniHandler().capture_thumbnail(str(path), 220, 124)
    ((name, settings, _camera),) = [c for c in hou.calls if c[0] == "flipbook"]
    assert settings["frameRange"] == (1042.0, 1042.0)
    assert settings["output"] == str(path).replace("\\", "/")
    assert settings["resolution"] == (220, 124)
    assert settings["useResolution"] is True
    assert settings["outputToMPlay"] is False
    assert path.read_bytes() == b"jpg"


def test_thumbnail_skipped_without_ui(hou, tmp_path):
    hou.ui_available = False
    assert HoudiniHandler().capture_thumbnail(str(tmp_path / "t.jpg"), 10, 10) is False


def test_ranges_fps_version_and_main_window(hou):
    handler = HoudiniHandler()
    assert handler.get_ranges().to_list() == [1.0, 1001.0, 1100.0, 120.0]
    handler.set_ranges([0, 5, 50, 60])
    assert hou.playbar.frame_range == (0, 60)
    assert hou.playbar.playback_range == (5, 50)
    assert handler.get_fps() == 24.0
    handler.set_fps(25)
    assert hou.current_fps == 25
    assert handler.get_ranges().to_list() == [0, 5, 50, 60]  # put back after setFps
    assert handler.dcc_version == "20.5"
    assert handler.main_window() == "houdini-main-window"
    assert handler.get_current_frame() == 1042.0


def test_stamps_round_trip_and_ingest(hou, tmp_path):
    handler = HoudiniHandler()
    hou.env["JOB"] = str(tmp_path)
    abc = tmp_path / "publish" / "ALEMBIC_bob_v003.abc"
    (sop_path,) = handler.ingest(str(abc), "pub-abc", 3, mode="import")
    sop = hou.nodes[sop_path]
    assert sop.type_name == "alembic"
    assert sop_path == "/obj/ALEMBIC_bob_v003/ALEMBIC_bob_v003"
    assert sop.parm("fileName").unexpandedString() == "$JOB/publish/ALEMBIC_bob_v003.abc"
    # TM4 empties the new geo container of Houdini's default nodes.
    assert [n.name() for n in hou.nodes["/obj/ALEMBIC_bob_v003"].children()] == ["ALEMBIC_bob_v003"]
    assert sop.parm(STAMP_ID_PARM).eval() == "pub-abc"
    assert sop.parm(STAMP_NUMBER_PARM).eval() == "3"
    assert sop.parm(STAMP_ID_PARM).locked

    (usd_path,) = handler.ingest("/elsewhere/set.v2.usd", "pub-usd", 2, mode="reference")
    assert usd_path == "/stage/set_v2"
    assert hou.nodes[usd_path].type_name == "reference"
    assert hou.nodes[usd_path].parm("filepath1").eval() == "/elsewhere/set.v2.usd"
    (layer_path,) = handler.ingest("/elsewhere/lighting.usda", "pub-lgt", 1, mode="sublayer")
    assert hou.nodes[layer_path].type_name == "sublayer"

    (file_path,) = handler.ingest(str(tmp_path / "rock.bgeo.sc"), "pub-rock", 5)
    assert hou.nodes[file_path].type_name == "file"
    assert file_path.endswith("/rock")

    merged = handler.ingest(str(tmp_path / "SOURCE_fx_v001.hip"), "pub-fx", 1, mode="reference")
    assert merged == ["/obj/merged_geo"]
    assert hou.calls[-1][0] == "merge"

    # A stamp inside a locked HDA belongs to the asset definition: skipped.
    hda = Node(hou, "/obj/asset1", "tik_asset", locked=True)
    inner = Node(hou, "/obj/asset1/inner", "file")
    inner.parms[STAMP_ID_PARM] = Parm("pub-hda")
    assert hda.path() == "/obj/asset1"

    assert sorted(handler.read_input_stamps()) == [
        "pub-abc",
        "pub-fx",
        "pub-lgt",
        "pub-rock",
        "pub-upstream",
        "pub-usd",
    ]
    stamps = {node: (pid, num) for pid, num, node in handler.iter_input_stamps()}
    assert stamps["/obj/merged_geo/abc"] == ("pub-upstream", 7)

    # Re-stamping a locked parm unlocks, sets and locks it again.
    handler.write_input_stamp(sop_path, "pub-abc", 4)
    assert sop.parm(STAMP_NUMBER_PARM).eval() == "4"
    assert sop.parm(STAMP_NUMBER_PARM).locked
    assert len(sop.spare) == 2  # no duplicate spare parms

    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(abc), "x", 1, mode="bogus")
    with pytest.raises(ValueError, match=r"\.psd"):
        handler.ingest("/x/y.psd", "x", 1)


def test_name_and_path_helpers(hou):
    assert node_name_for("/a/b/001_rock.v2.bgeo.sc") == "_001_rock_v2"
    hou.env["JOB"] = "C:\\proj"
    assert job_relative("C:/proj/a/b.abc") == "$JOB/a/b.abc"
    assert job_relative("D:/other/b.abc") == "D:/other/b.abc"


def test_session_over_houdini_handler(hou, project, tmp_path):
    hou.license = "Indie"
    handler = HoudiniHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "main", "from houdini")
    assert result.ok, result.message
    work_version = result.work_version
    assert work_version.body["file_format"] == ".hiplc"
    assert work_version.body["dcc_version"] == "20.5"
    assert work_version.body["thumbnail"]
    assert Path(hou.hipFile.path()).name == "anim_Animation_main_v001.hiplc"
    assert session.context().label == "anim / Animation / v001, yours"

    rock = tmp_path / "lib" / "ALEMBIC_rock_v002.abc"
    rock.parent.mkdir()
    rock.write_bytes(b"abc")
    handler.ingest(str(rock), "pub-rock", 2)
    hou.hipFile.dirty = True
    up = session.increment_version("with a rock")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-rock"]
    assert up.work_version.body["file_format"] == ".hiplc"
    published = session.publish("first")
    assert published.ok, published.message


def test_houdini_package_and_menu_files(tmp_path):
    from tik_bridge import houdini_setup, icons
    from tik_bridge.houdini_setup import menu

    data = houdini_setup.package_data("C:\\tik\\bridge", "C:\\tik\\src", "C:\\tik\\houdini")
    assert data["env"] == [
        {"PYTHONPATH": {"value": ["C:/tik/bridge", "C:/tik/src"], "method": "append"}},
        {"TIK_ICONS": "C:/tik/bridge/tik_bridge/icons"},
    ]
    assert data["path"] == "C:/tik/houdini"
    written = houdini_setup.install_package(str(tmp_path / "packages"))
    installed = json.loads(Path(written).read_text())
    assert installed["path"].endswith("houdini_setup/houdini")
    assert Path(installed["path"]).is_dir()

    # The committed menu and shelf are what ``menu`` generates, and parse as XML.
    here = Path(houdini_setup.HOUDINI_DIR)
    assert (here / menu.MENU_XML).read_text() == menu.menu_xml()
    assert (here / menu.SHELF_FILE).read_text() == menu.shelf_xml()
    tree = ET.fromstring(menu.menu_xml())
    items = tree.findall(".//scriptItem")
    assert [i.findtext("label") for i in items] == [label for _n, label, _i, _c in menu.ITEMS]
    for item in items:
        compile(item.findtext("scriptCode"), "<menu>", "exec")
    shelf = ET.fromstring(menu.shelf_xml())
    assert len(shelf.findall("tool")) == len(menu.ITEMS)
    # The shelf reads the one icon folder through the package's variable, no copies.
    icon_dir = Path(installed["env"][1]["TIK_ICONS"])
    assert icon_dir == Path(icons.FOLDER)
    for tool in shelf.findall("tool"):
        name = tool.get("icon")
        assert name.startswith("$TIK_ICONS/") and (icon_dir / name.split("/", 1)[1]).is_file()
    assert not (here / "config" / "Icons").exists()


def test_houdini_package_dir_from_env(monkeypatch, tmp_path):
    from tik_bridge import houdini_setup

    monkeypatch.setenv("HOUDINI_USER_PREF_DIR", str(tmp_path))
    assert houdini_setup.user_packages_dir() == str(tmp_path / "packages")


def test_apply_metadata_sets_fps_and_range_and_skips_resolution(hou):
    handler = HoudiniHandler()
    done = handler.apply_metadata(
        {"fps": 25, "start_frame": 1001, "end_frame": 1050, "resolution": [1920, 1080]}
    )
    # Houdini has no scene-wide resolution: TM4 never set one either.
    assert done == ["Set fps 25", "Set frame range 1001-1050"]
    assert hou.current_fps == 25
    assert hou.playbar.frame_range == (1001.0, 1050.0)
    assert hou.playbar.playback_range == (1001.0, 1050.0)
    assert handler.metadata_mismatches({"fps": 25, "start_frame": 1001, "end_frame": 1050}) == []
    assert handler.metadata_mismatches({"fps": 24}) == [
        "The scene runs at 25 fps; the project says 24 fps."
    ]


def test_export_selection_builds_a_hip_through_hython(hou, tmp_path, monkeypatch):
    hou.selectedItems = lambda: tuple(n for n in hou.nodes.values() if n.selected)
    saved = []
    monkeypatch.setattr(
        Node,
        "saveItemsToFile",
        lambda self, items, path: (
            saved.append((self.path(), [i.path() for i in items], path))
            or Path(path).write_text("cpio")
        ),
        raising=False,
    )
    hou.env["HFS"] = "/opt/hfs20.5"
    handler = HoudiniHandler()
    runs = []

    def run(args):
        spec = json.loads(Path(args[2]).read_text())
        runs.append((args[0], Path(args[1]).read_text(), spec))
        Path(spec["target"]).write_text("hip")

    monkeypatch.setattr(handler, "_run_hython", run)
    target = tmp_path / "fx" / "smoke_v001.hip"
    with pytest.raises(RuntimeError, match="Nothing is selected"):
        handler.save_selection(str(target))
    geo = Node(hou, "/obj/geo1", "geo")
    for name in ("scatter1", "null1"):
        Node(hou, "/obj/geo1/" + name, "scatter").selected = True
    open_scene = hou.hipFile.path()
    assert handler.save_selection(str(target)) == str(target)
    assert saved[0][:2] == ("/obj/geo1", ["/obj/geo1/scatter1", "/obj/geo1/null1"])
    hython, script, spec = runs[0]
    exe = "hython.exe" if sys.platform == "win32" else "hython"
    assert hython == os.path.join("/opt/hfs20.5", "bin", exe) and "loadItemsFromFile" in script
    assert spec["chain"] == [["/obj/geo1", "geo"]] and spec["parent"] == "/obj/geo1"
    assert spec["fps"] == 24.0 and spec["target"] == str(target).replace("\\", "/")
    assert not Path(saved[0][2]).exists()  # the temporary items file is gone
    assert hou.hipFile.path() == open_scene
    geo.selected = True  # items from two networks cannot go in one file
    with pytest.raises(RuntimeError, match="one network"):
        handler.save_selection(str(target))
