"""A scripted fake ``nuke`` for the Nuke handler, setup and plugin tests.

It keeps the script's nodes (class, name, knobs, inputs), the root knobs and the
callbacks. Write nodes render a small file per frame where Nuke would, so the publish
runner's checks run for real; ``nuke.fail_execute`` makes the next render raise.
"""

from __future__ import annotations

import types
from pathlib import Path

from tik_bridge.handlers.nuke import STAMP_ID_KNOB, STAMP_NUMBER_KNOB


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

    def evaluate(self):
        return self._value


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

    def name(self):
        return self._name.rsplit(".", 1)[-1]

    def Class(self):  # noqa: N802
        return self.node_class

    def setSelected(self, on):  # noqa: N802
        self.selected = on


class Root:
    def __init__(self):
        self.knobs = {
            "name": Knob("name", value=""),
            "first_frame": Knob("first_frame", value=1001),
            "last_frame": Knob("last_frame", value=1100),
            "fps": Knob("fps", value=24.0),
            "project_directory": Knob("project_directory", value=""),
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
    nuke.rendered = []
    nuke.fail_execute = ""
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
        if nuke.fail_execute:
            message, nuke.fail_execute = nuke.fail_execute, ""
            raise RuntimeError(message)
        target = node["file"].value()
        if "####" not in target:  # the thumbnail's single frame
            assert node.input(0).node_class == "Reformat"
            Path(target).write_bytes(b"jpg")
            return
        nuke.rendered.append(
            {k: node[k].value() for k in ("file", "file_type", "colorspace")} | {"node": node}
        )
        for frame in range(int(first), int(last) + 1):
            Path(target.replace("####", f"{frame:04d}")).write_bytes(b"img")

    def save_to_temp(path):
        nuke.calls.append(("scriptSaveToTemp", path))
        Path(path).write_text("#! temp copy of " + nuke.root_node["name"].value())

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
    nuke.scriptSaveToTemp = save_to_temp
    nuke.delete = delete
    nuke.nodePaste = node_paste
    nuke.selectedNodes = lambda: [n for n in nuke.all_nodes if n.selected]

    def all_nodes(filter=None, recurseGroups=False):  # noqa: A002, N803
        return [n for n in nuke.all_nodes if filter is None or n.node_class == filter]

    nuke.allNodes = all_nodes
    nuke.toNode = lambda name: next((n for n in nuke.all_nodes if n.fullName() == name), None)
    nuke.callbacks = {"load": [], "save": [], "close": []}
    nuke.addOnScriptLoad = nuke.callbacks["load"].append
    nuke.addOnScriptSave = nuke.callbacks["save"].append
    nuke.addOnScriptClose = nuke.callbacks["close"].append
    nuke.executeInMainThreadWithResult = lambda fn: nuke.calls.append(("main",)) or fn()
    nuke.messages = []
    nuke.message = nuke.messages.append
    nuke.tprint = lambda text: nuke.calls.append(("tprint", text))
    nuke.input_reply = ""
    nuke.getInput = lambda prompt, default="": nuke.input_reply

    def factory(node_class):
        def create(**knobs):
            nuke.calls.append(("create", node_class, knobs))
            return Node(nuke, node_class, **knobs)

        return create

    nuke.nodes = types.SimpleNamespace(
        **{c: factory(c) for c in ("Reformat", "Write", "Precomp", "ReadGeo2", "Read")}
    )
    return nuke


def write_node(nuke, name, file="", file_type="exr", colorspace="scene_linear", disable=False):
    """A Write node as an artist left it."""
    return Node(
        nuke,
        "Write",
        name,
        file=file,
        file_type=file_type,
        colorspace=colorspace,
        disable=disable,
    )
