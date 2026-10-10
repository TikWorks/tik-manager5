"""NukeHandler against a fake ``nuke`` injected into ``sys.modules``."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from tik_bridge.handlers import handler_for
from tik_bridge.handlers.nuke import (
    STAMP_ID_KNOB,
    STAMP_NUMBER_KNOB,
    STAMP_TAB_KNOB,
    THUMBNAIL_WRITE,
    NukeHandler,
)
from tik_bridge.session import Session


class Knob:
    def __init__(self, name, label="", value=""):
        self._name, self.label, self._value = name, label, value
        self.enabled = True

    def name(self):
        return self._name

    def value(self):
        return self._value

    def setValue(self, value):  # noqa: N802
        if not self.enabled:
            raise RuntimeError("knob is disabled")
        self._value = value

    def fromUserText(self, text):  # noqa: N802
        self._value = text

    def setEnabled(self, on):  # noqa: N802
        self.enabled = on


class Node:
    def __init__(self, nuke, node_class, name=None, **knobs):
        self.nuke = nuke
        self.node_class = node_class
        self._name = name or f"{node_class}{len(nuke.all_nodes) + 1}"
        self.knobs = {k: Knob(k, value=v) for k, v in knobs.items()}
        self.inputs = {}
        self.selected = False
        nuke.all_nodes.append(self)

    def __getitem__(self, name):
        return self.knobs.setdefault(name, Knob(name))

    def knob(self, name):
        return self.knobs.get(name)

    def addKnob(self, knob):  # noqa: N802
        assert knob.name() not in self.knobs
        self.knobs[knob.name()] = knob

    def setInput(self, index, node):  # noqa: N802
        self.inputs[index] = node

    def input(self, index):
        return self.inputs.get(index)

    def setName(self, name):  # noqa: N802
        self._name = name

    def fullName(self):  # noqa: N802
        return self._name

    def setSelected(self, on):  # noqa: N802
        self.selected = on


class Root:
    def __init__(self):
        self.knobs = {
            "name": Knob("name", value=""),
            "first_frame": Knob("first_frame", value=1001),
            "last_frame": Knob("last_frame", value=1100),
            "fps": Knob("fps", value=24.0),
        }
        self.modified = False

    def __getitem__(self, name):
        return self.knobs[name]

    def knob(self, name):
        return self.knobs.get(name)

    def setModified(self, on):  # noqa: N802
        self.modified = on


class Format:
    def __init__(self, width, height, name):
        self._width, self._height, self._name = width, height, name

    def width(self):
        return self._width

    def height(self):
        return self._height

    def name(self):
        return self._name


class FormatKnob(Knob):
    """Nuke's root format knob: set by format name, reads back a format object."""

    def __init__(self, nuke):
        super().__init__("format", value=nuke.format_list[0])
        self.nuke = nuke

    def setValue(self, value):  # noqa: N802
        self._value = next(f for f in self.nuke.format_list if f.name() == value)


class Viewer:
    def __init__(self, source):
        self.viewer_node = types.SimpleNamespace(input=lambda i: source if i == 1 else None)

    def activeInput(self):  # noqa: N802
        return 1

    def node(self):
        return self.viewer_node


def make_nuke():
    nuke = types.ModuleType("nuke")
    nuke.calls = []
    nuke.all_nodes = []
    nuke.env = {}
    nuke.GUI = True
    nuke.NUKE_VERSION_STRING = "15.1v2"
    nuke.root_node = Root()
    nuke.format_list = [Format(1920, 1080, "HD_1080")]
    nuke.root_node.knobs["format"] = FormatKnob(nuke)
    nuke.formats = lambda: list(nuke.format_list)

    def add_format(text):
        width, height, _aspect, name = text.split()
        nuke.format_list.append(Format(int(width), int(height), name))

    nuke.addFormat = add_format
    nuke.root = lambda: nuke.root_node
    nuke.modified = lambda: nuke.root_node.modified
    nuke.frame = lambda: 1042
    nuke.viewer = None
    nuke.activeViewer = lambda: nuke.viewer
    nuke.Tab_Knob = lambda name, label: Knob(name, label)
    nuke.String_Knob = lambda name, label: Knob(name, label)

    def script_save_as(path, overwrite=-1):
        nuke.calls.append(("scriptSaveAs", path, overwrite))
        Path(path).write_text("#! nuke " + Path(path).suffix)
        nuke.root_node.knobs["name"]._value = path
        nuke.root_node.modified = False

    def script_save():
        nuke.calls.append(("scriptSave",))
        nuke.root_node.modified = False

    def script_close(ignoreUnsavedChanges=False):  # noqa: N803
        nuke.calls.append(("scriptClose", ignoreUnsavedChanges))

    def script_open(path):
        nuke.calls.append(("scriptOpen", path))
        nuke.root_node.knobs["name"]._value = path

    def execute(node, first, last):
        nuke.calls.append(("execute", node, first, last))
        assert node.input(0).node_class == "Reformat"
        Path(node["file"].value()).write_bytes(b"jpg")

    def delete(node):
        nuke.calls.append(("delete", node.node_class))
        nuke.all_nodes.remove(node)
        nuke.root_node.modified = True  # deleting marks the script modified

    def node_paste(path):
        nuke.calls.append(("nodePaste", path))
        upstream = Node(nuke, "Read", "Read_upstream")
        upstream.knobs[STAMP_ID_KNOB] = Knob(STAMP_ID_KNOB, value="pub-plate")
        upstream.knobs[STAMP_NUMBER_KNOB] = Knob(STAMP_NUMBER_KNOB, value="9")
        blur = Node(nuke, "Blur", "Blur_pasted")
        for node in (upstream, blur):
            node.selected = True

    nuke.scriptSaveAs = script_save_as
    nuke.scriptSave = script_save
    nuke.scriptClose = script_close
    nuke.scriptOpen = script_open
    nuke.execute = execute
    nuke.delete = delete
    nuke.nodePaste = node_paste
    nuke.selectedNodes = lambda: [n for n in nuke.all_nodes if n.selected]
    nuke.allNodes = lambda recurseGroups=False: list(nuke.all_nodes)  # noqa: N803
    nuke.toNode = lambda name: next(n for n in nuke.all_nodes if n.fullName() == name)

    def factory(node_class):
        def create(**knobs):
            nuke.calls.append(("create", node_class, knobs))
            return Node(nuke, node_class, **knobs)

        return create

    nuke.nodes = types.SimpleNamespace(
        **{c: factory(c) for c in ("Reformat", "Write", "Precomp", "ReadGeo2", "Read")}
    )
    return nuke


@pytest.fixture
def nuke(monkeypatch):
    module = make_nuke()
    monkeypatch.setitem(sys.modules, "nuke", module)
    return module


def test_module_imports_without_nuke():
    handler = handler_for("nuke")
    assert isinstance(handler, NukeHandler)
    assert handler.file_formats == [".nk", ".nknc", ".nkind"]


@pytest.mark.parametrize(
    ("env", "written"), [({}, ".nk"), ({"nc": True}, ".nknc"), ({"indie": True}, ".nkind")]
)
def test_save_as_follows_license(nuke, tmp_path, env, written):
    nuke.env.update(env)
    handler = NukeHandler()
    assert handler.file_formats[0] == written
    target = tmp_path / "comp" / "main_v001.nk"
    result = handler.save_as(str(target))
    assert result == str(target.with_suffix(written))
    assert nuke.calls[-1] == ("scriptSaveAs", result.replace("\\", "/"), 1)
    assert handler.current_scene() == result


def test_scene_state_open_and_plain_save(nuke, tmp_path):
    handler = NukeHandler()
    assert handler.current_scene() is None
    nuke.root_node.modified = True
    assert handler.is_modified()
    target = tmp_path / "a.nk"
    handler.save_as(str(target))
    nuke.calls.clear()
    handler.save(str(target))
    assert nuke.calls == [("scriptSave",)]
    other = str(tmp_path / "b.nk")
    handler.open(other, force=True)
    assert nuke.calls[-2:] == [("scriptClose", True), ("scriptOpen", other.replace("\\", "/"))]


def test_thumbnail_renders_viewer_input_through_write(nuke, tmp_path):
    handler = NukeHandler()
    assert handler.capture_thumbnail(str(tmp_path / "t.jpg"), 10, 10) is False  # no viewer
    source = Node(nuke, "Grade", "Grade1")
    nuke.viewer = Viewer(source)
    path = tmp_path / "thumbs" / "main_v001.jpg"
    assert handler.capture_thumbnail(str(path), 220, 124)
    (execute,) = [c for c in nuke.calls if c[0] == "execute"]
    write = execute[1]
    assert execute[2:] == (1042, 1042)
    assert write.fullName() == THUMBNAIL_WRITE
    assert write["file"].value() == str(path).replace("\\", "/")
    assert write["file_type"].value() == "jpeg"
    reformat = write.input(0)
    assert reformat.input(0) is source
    assert (reformat["box_width"].value(), reformat["box_height"].value()) == (220, 124)
    # Both temporary nodes are gone and the script is not left modified.
    assert [n.fullName() for n in nuke.all_nodes] == ["Grade1"]
    assert not nuke.modified()
    assert path.read_bytes() == b"jpg"


def test_thumbnail_skipped_without_gui(nuke, tmp_path):
    nuke.GUI = False
    nuke.viewer = Viewer(Node(nuke, "Grade"))
    assert NukeHandler().capture_thumbnail(str(tmp_path / "t.jpg"), 10, 10) is False


def test_ranges_fps_and_version(nuke):
    handler = NukeHandler()
    assert handler.get_ranges().to_list() == [1001.0, 1001.0, 1100.0, 1100.0]
    handler.set_ranges([1, 5, 50, 60])
    assert nuke.root_node["first_frame"].value() == 1
    assert nuke.root_node["last_frame"].value() == 60
    assert handler.get_fps() == 24.0
    handler.set_fps(25)
    assert handler.get_fps() == 25.0
    assert handler.dcc_version == "15.1v2"
    assert handler.get_current_frame() == 1042.0


def test_stamps_round_trip_and_ingest(nuke, tmp_path):
    handler = NukeHandler()
    (read,) = handler.ingest("/pub/plate.####.exr", "pub-bg", 3)
    node = nuke.toNode(read)
    assert node.node_class == "Read"
    assert node["file"].value() == "/pub/plate.####.exr"
    assert node.knob(STAMP_TAB_KNOB).label == "Tik"
    assert node.knob(STAMP_ID_KNOB).value() == "pub-bg"
    assert node.knob(STAMP_NUMBER_KNOB).value() == "3"
    assert not node.knob(STAMP_ID_KNOB).enabled

    (geo,) = handler.ingest("/pub/rock.abc", "pub-rock", 2)
    assert nuke.toNode(geo).node_class == "ReadGeo2"

    (precomp,) = handler.ingest("/pub/SOURCE_fg_v004.nk", "pub-fg", 4, mode="reference")
    precomp_node = nuke.toNode(precomp)
    assert precomp_node.node_class == "Precomp"
    assert precomp_node["file"].value() == "/pub/SOURCE_fg_v004.nk"

    pasted = handler.ingest("/pub/SOURCE_bg_v001.nk", "pub-bgcomp", 1, mode="import")
    # The pasted Read keeps its upstream stamp; the rest gets this publish's.
    assert pasted == ["Blur_pasted"]
    assert nuke.toNode("Read_upstream").knob(STAMP_ID_KNOB).value() == "pub-plate"

    assert handler.read_input_stamps() == [
        "pub-bg",
        "pub-rock",
        "pub-fg",
        "pub-plate",
        "pub-bgcomp",
    ]
    stamps = {name: (pid, num) for pid, num, name in handler.iter_input_stamps()}
    assert stamps["Read_upstream"] == ("pub-plate", 9)

    handler.write_input_stamp(read, "pub-bg", 4)
    assert node.knob(STAMP_NUMBER_KNOB).value() == "4"
    assert not node.knob(STAMP_NUMBER_KNOB).enabled

    with pytest.raises(ValueError, match="mode"):
        handler.ingest("/pub/a.nk", "x", 1, mode="sublayer")


def test_session_over_nuke_handler(nuke, project):
    handler = NukeHandler()
    nuke.viewer = Viewer(Node(nuke, "Grade", "Grade1"))
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "comp", "from nuke")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".nk"
    assert result.work_version.body["dcc_version"] == "15.1v2"
    assert result.work_version.body["thumbnail"]
    assert Path(nuke.root_node["name"].value()).name == "anim_Animation_comp_v001.nk"
    assert session.context().label == "anim / Animation / v001, yours"

    handler.ingest("/pub/plate.####.exr", "pub-plate", 3)
    up = session.increment_version("with the plate")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-plate"]
    assert session.publish("first").ok


def test_nuke_setup_blocks(tmp_path):
    from tik_bridge import nuke_setup
    from tik_bridge.nuke_setup import menu

    nuke_dir = tmp_path / ".nuke"
    nuke_dir.mkdir()
    (nuke_dir / "menu.py").write_text("# Tik Manager 4 [Start]\nold = 1\n# Tik Manager 4 [End]\n")
    init_path, menu_path = nuke_setup.install(str(nuke_dir))
    first = Path(menu_path).read_text()
    assert "# Tik Manager 4 [Start]" in first  # TM4's own block is left alone
    assert first.count(nuke_setup.START_MARKER) == 1
    nuke_setup.install(str(nuke_dir))  # idempotent
    assert Path(menu_path).read_text() == first
    init_text = Path(init_path).read_text()
    assert init_text.count(nuke_setup.START_MARKER) == 1
    compile(init_text, "init.py", "exec")
    compile(first, "menu.py", "exec")
    namespace: dict = {}
    exec(init_text, namespace)  # puts the bridge on sys.path, which it already is
    for _label, command in menu.ITEMS:
        compile(command, "<menu>", "exec")


def test_nuke_menu_install(nuke):
    from tik_bridge.nuke_setup import menu

    added = []

    class Menu:
        def addMenu(self, label):  # noqa: N802
            added.append(("menu", label))
            return self

        def addCommand(self, label, command):  # noqa: N802
            added.append(("command", label))

    nuke.menu = lambda name: Menu() if name in ("Nuke", "Nodes") else None
    assert len(menu.install()) == 2
    assert added.count(("menu", "Tik Manager")) == 2
    assert ("command", "Publish Scene") in added


def test_apply_metadata_sets_fps_range_and_format(nuke):
    handler = NukeHandler()
    done = handler.apply_metadata(
        {"fps": 25, "start_frame": 1001, "end_frame": 1050, "resolution": [2048, 858]}
    )
    assert done == ["Set fps 25", "Set frame range 1001-1050", "Set resolution 2048x858"]
    root = nuke.root()
    assert root["fps"].value() == 25.0
    assert (root["first_frame"].value(), root["last_frame"].value()) == (1001.0, 1050.0)
    assert root["format"].value().name() == "tik_2048x858"
    assert handler.get_resolution() == (2048, 858)
    handler.set_resolution(2048, 858)  # the format is added once
    assert [f.name() for f in nuke.format_list] == ["HD_1080", "tik_2048x858"]
