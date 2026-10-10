"""HoudiniHandler against a fake ``hou`` injected into ``sys.modules``."""

from __future__ import annotations

import json
import sys
import types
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


class LicenseType:
    Commercial = "Commercial"
    Indie = "Indie"
    Apprentice = "Apprentice"
    ApprenticeHD = "ApprenticeHD"
    Education = "Education"


class Parm:
    def __init__(self, value=""):
        self.value = value
        self.locked = False

    def set(self, value, **_kwargs):
        if self.locked:
            raise RuntimeError("parm is locked")
        self.value = value

    def eval(self):
        return self.value

    def lock(self, on):
        self.locked = on


class StringParmTemplate:
    def __init__(self, name, label, num_components):
        assert num_components == 1
        self.name, self.label = name, label


class ParmTemplateGroup:
    def __init__(self, templates):
        self.templates = list(templates)

    def append(self, template):
        self.templates.append(template)


#: Parameters each fake node type starts with.
TYPE_PARMS = {
    "alembic": ["fileName"],
    "file": ["file"],
    "reference": ["filepath1"],
    "sublayer": ["filepath1"],
}


class Node:
    def __init__(self, hou, path, node_type, locked=False):
        self.hou, self._path, self.type, self.locked_hda = hou, path, node_type, locked
        self.parms = {name: Parm() for name in TYPE_PARMS.get(node_type, [])}
        self.spare = []
        hou.nodes[path] = self

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[-1]

    def children(self):
        prefix = self._path.rstrip("/") + "/"
        return [
            n
            for p, n in self.hou.nodes.items()
            if p != self._path and p.startswith(prefix) and "/" not in p[len(prefix) :]
        ]

    def allSubChildren(self, recurse_in_locked_nodes=True):  # noqa: N802
        out = []
        for child in self.children():
            out.append(child)
            if recurse_in_locked_nodes or not child.locked_hda:
                out.extend(child.allSubChildren(recurse_in_locked_nodes))
        return out

    def createNode(self, node_type, node_name=None):  # noqa: N802
        base = node_name or node_type + "1"
        name, i = base, 1
        parent = self._path.rstrip("/")
        while f"{parent}/{name}" in self.hou.nodes:
            name, i = f"{base}{i}", i + 1
        node = Node(self.hou, f"{parent}/{name}", node_type)
        if node_type == "geo":
            Node(self.hou, node.path() + "/file1", "file")  # old Houdinis add one
        return node

    def setName(self, name, unique_name=False):  # noqa: N802
        del self.hou.nodes[self._path]
        self._path = self._path.rsplit("/", 1)[0] + "/" + name
        self.hou.nodes[self._path] = self

    def destroy(self):
        del self.hou.nodes[self._path]

    def moveToGoodPosition(self):  # noqa: N802
        pass

    def parm(self, name):
        return self.parms.get(name)

    def parmTemplateGroup(self):  # noqa: N802
        return ParmTemplateGroup(self.spare)

    def setParmTemplateGroup(self, group):  # noqa: N802
        for template in group.templates:
            if template.name not in self.parms:
                self.parms[template.name] = Parm()
        self.spare = list(group.templates)


class FlipbookSettings:
    def __init__(self, log):
        self.log = log

    def stash(self):
        return self

    def __getattr__(self, name):
        def record(*args):
            self.log[name] = args[0] if len(args) == 1 else args

        return record


class SceneViewer:
    def __init__(self, hou):
        self.hou = hou
        self.settings = {}

    def flipbookSettings(self):  # noqa: N802
        return FlipbookSettings(self.settings)

    def curViewport(self):  # noqa: N802
        return "viewport"

    def flipbook(self, viewport, settings):
        assert viewport == "viewport"
        self.hou.calls.append(("flipbook", dict(self.settings)))
        Path(self.settings["output"]).write_bytes(b"jpg")


class HipFile:
    def __init__(self, hou):
        self.hou = hou
        self._path = "/home/artist/untitled.hip"
        self.new = True
        self.dirty = False

    def path(self):
        return self._path

    def isNewFile(self):  # noqa: N802
        return self.new

    def hasUnsavedChanges(self):  # noqa: N802
        return self.dirty

    def save(self, file_name=None, **_kwargs):
        self.hou.calls.append(("save", file_name))
        if file_name:
            self._path = file_name
        Path(self._path).write_text("hip " + Path(self._path).suffix)
        self.new = self.dirty = False

    def load(self, path, suppress_save_prompt=False, ignore_load_warnings=False):
        self.hou.calls.append(("load", path, suppress_save_prompt))
        self._path, self.new, self.dirty = path, False, False

    def merge(self, path, node_pattern="*", overwrite_on_conflict=False, **_kwargs):
        self.hou.calls.append(("merge", path, node_pattern, overwrite_on_conflict))
        geo = Node(self.hou, "/obj/merged_geo", "geo")
        upstream = Node(self.hou, "/obj/merged_geo/abc", "alembic")
        upstream.parms[STAMP_ID_PARM] = Parm("pub-upstream")
        upstream.parms[STAMP_NUMBER_PARM] = Parm("7")
        return geo


class Playbar:
    def __init__(self):
        self.frame_range = (1.0, 120.0)
        self.playback_range = (1001.0, 1100.0)

    def frameRange(self):  # noqa: N802
        return self.frame_range

    def playbackRange(self):  # noqa: N802
        return self.playback_range

    def setFrameRange(self, start, end):  # noqa: N802
        self.frame_range = (start, end)

    def setPlaybackRange(self, start, end):  # noqa: N802
        self.playback_range = (start, end)


def make_hou(license_category="Commercial"):
    hou = types.ModuleType("hou")
    hou.calls = []
    hou.nodes = {}
    hou.env = {}
    hou.ui_available = True
    hou.license = license_category
    hou.licenseCategoryType = LicenseType
    hou.licenseCategory = lambda: hou.license
    hou.isApprentice = lambda: hou.license == "Apprentice"
    hou.applicationVersion = lambda: (20, 5, 370)
    hou.isUIAvailable = lambda: hou.ui_available
    hou.hipFile = HipFile(hou)
    hou.playbar = Playbar()
    hou.current_fps = 24.0

    def set_fps(value):
        hou.current_fps = value
        hou.playbar.frame_range = (0.0, 0.0)  # Houdini rescales the playbar

    hou.fps = lambda: hou.current_fps
    hou.setFps = set_fps
    hou.frame = lambda: 1042.0
    hou.getenv = lambda name, default=None: hou.env.get(name, default)
    hou.StringParmTemplate = StringParmTemplate
    viewer = SceneViewer(hou)
    hou.viewer = viewer
    hou.paneTabType = types.SimpleNamespace(SceneViewer="SceneViewer")
    desktop = types.SimpleNamespace(paneTabOfType=lambda kind: viewer)
    hou.ui = types.SimpleNamespace(curDesktop=lambda: desktop)
    hou.qt = types.SimpleNamespace(mainWindow=lambda: "houdini-main-window")
    for path in ("/", "/obj", "/out"):
        Node(hou, path, "root")
    hou.node = lambda path: hou.nodes.get(path)
    return hou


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


def test_thumbnail_flipbooks_current_frame(hou, tmp_path):
    path = tmp_path / "thumbs" / "main_v001.jpg"
    assert HoudiniHandler().capture_thumbnail(str(path), 220, 124)
    ((name, settings),) = [c for c in hou.calls if c[0] == "flipbook"]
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
    assert sop.type == "alembic"
    assert sop_path == "/obj/ALEMBIC_bob_v003/ALEMBIC_bob_v003"
    assert sop.parm("fileName").eval() == "$JOB/publish/ALEMBIC_bob_v003.abc"
    # TM4 empties the new geo container of Houdini's default nodes.
    assert [n.name() for n in hou.nodes["/obj/ALEMBIC_bob_v003"].children()] == ["ALEMBIC_bob_v003"]
    assert sop.parm(STAMP_ID_PARM).eval() == "pub-abc"
    assert sop.parm(STAMP_NUMBER_PARM).eval() == "3"
    assert sop.parm(STAMP_ID_PARM).locked

    (usd_path,) = handler.ingest("/elsewhere/set.v2.usd", "pub-usd", 2, mode="reference")
    assert usd_path == "/stage/set_v2"
    assert hou.nodes[usd_path].type == "reference"
    assert hou.nodes[usd_path].parm("filepath1").eval() == "/elsewhere/set.v2.usd"
    (layer_path,) = handler.ingest("/elsewhere/lighting.usda", "pub-lgt", 1, mode="sublayer")
    assert hou.nodes[layer_path].type == "sublayer"

    (file_path,) = handler.ingest(str(tmp_path / "rock.bgeo.sc"), "pub-rock", 5)
    assert hou.nodes[file_path].type == "file"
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


def test_session_over_houdini_handler(hou, project):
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

    handler.ingest("/lib/ALEMBIC_rock_v002.abc", "pub-rock", 2)
    hou.hipFile.dirty = True
    up = session.increment_version("with a rock")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-rock"]
    assert up.work_version.body["file_format"] == ".hiplc"
    published = session.publish("first")
    assert published.ok, published.message


def test_houdini_package_and_menu_files(tmp_path):
    from tik_bridge import houdini_setup
    from tik_bridge.houdini_setup import menu

    data = houdini_setup.package_data("C:\\tik\\bridge", "C:\\tik\\src", "C:\\tik\\houdini")
    assert data["env"] == [
        {"PYTHONPATH": {"value": ["C:/tik/bridge", "C:/tik/src"], "method": "append"}}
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
