"""A scripted fake ``hou`` for the Houdini handler, setup and plugin tests.

It keeps a tiny node graph (paths, types, parameters, inputs, flags), the hip file, the
playbar and the environment. ROPs write a small file where Houdini would write their
output, so the publish runner's checks (written, inside the publish version folder) run
for real. ``hou.fail_render`` makes the next ROP raise, as a failed cook does.
"""

from __future__ import annotations

import os
import types
from pathlib import Path


class LicenseType:
    Commercial = "Commercial"
    Indie = "Indie"
    Apprentice = "Apprentice"
    ApprenticeHD = "ApprenticeHD"
    Education = "Education"


class OperationFailed(Exception):
    pass


class ParmTemplate:
    def __init__(self, tags=None):
        self._tags = dict(tags or {})

    def tags(self):
        return dict(self._tags)


class Parm:
    def __init__(self, value="", node=None, name="", tags=None):
        self.value = value
        self.locked = False
        self._node, self._name = node, name
        self.template = ParmTemplate(tags)
        self.keyframes_deleted = False

    def set(self, value, **_kwargs):
        if self.locked:
            raise RuntimeError("parm is locked")
        self.value = value

    def eval(self):
        value = self.value
        if isinstance(value, str) and self._node is not None:
            for name, env in self._node.hou.env.items():
                value = value.replace("$" + name, env)
        return value

    def evalAsString(self):  # noqa: N802
        return str(self.eval())

    def unexpandedString(self):  # noqa: N802
        return str(self.value)

    def lock(self, on):
        self.locked = on

    def node(self):
        return self._node

    def name(self):
        return self._name

    def parmTemplate(self):  # noqa: N802
        return self.template

    def deleteAllKeyframes(self):  # noqa: N802
        self.keyframes_deleted = True

    def setExpression(self, expression):  # noqa: N802
        self.expression = expression

    def pressButton(self):  # noqa: N802
        self._node.cook_rop()


class _Template:
    kind = ""

    def __init__(self, name, label, num_components=1, **kwargs):
        assert num_components == 1
        self._name, self.label, self.kwargs = name, label, kwargs
        self.conditionals = {}
        self.hidden = False

    def name(self):
        return self._name

    def setConditional(self, kind, expression):  # noqa: N802
        self.conditionals[kind] = expression

    def hide(self, on):
        self.hidden = on


class StringParmTemplate(_Template):
    kind = "string"


class IntParmTemplate(_Template):
    kind = "int"


class ButtonParmTemplate(_Template):
    kind = "button"

    def __init__(self, name, label, **kwargs):
        super().__init__(name, label, 1, **kwargs)


class Definition:
    """An asset definition: its parameters, sections and options."""

    def __init__(self, hou, type_name, path):
        self.hou, self.type_name, self.path = hou, type_name, path
        self.group = ParmTemplateGroup([])
        self.sections, self.options, self.icon = {}, {}, ""

    def nodeTypeName(self):  # noqa: N802
        return self.type_name

    def parmTemplateGroup(self):  # noqa: N802
        return ParmTemplateGroup(self.group.templates)

    def setParmTemplateGroup(self, group):  # noqa: N802
        self.group = group

    def setIcon(self, icon):  # noqa: N802
        self.icon = icon

    def addSection(self, name, text):  # noqa: N802
        self.sections[name] = text

    def setExtraFileOption(self, name, value):  # noqa: N802
        self.options[name] = value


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
    "usdimport": ["filepath1"],
    "lopnet": ["rendergallerysource"],
}
#: File parameters the scene reads, per type (what ``hou.fileReferences`` reports).
READ_PARMS = {
    "alembic": "fileName",
    "file": "file",
    "reference": "filepath1",
    "lopnet": "rendergallerysource",  # /stage in every new scene
}
#: ROP type -> the parameter naming the file it writes.
ROP_OUTPUTS = {"rop_alembic": "filename", "usdexport": "lopoutput", "rop_geometry": "sopoutput"}
#: ROP types that are SOPs (``hou.SopNode``): they run through their Execute button.
SOP_ROPS = ("usdexport",)
#: Types whose parameters spring up when first asked for.
OPEN_PARMS = (
    "object_merge",
    "rop_alembic",
    "usdexport",
    "rop_geometry",
    "switch",
)


class NodeTypeCategory:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class NodeType:
    def __init__(self, name, definition=None, category="Object"):
        self._name, self._definition, self._category = name, definition, category

    def name(self):
        return self._name

    def definition(self):
        return self._definition

    def category(self):
        return NodeTypeCategory(self._category)


class Node:
    def __init__(self, hou, path, node_type, locked=False):
        self.hou, self._path, self.type_name, self.locked_hda = hou, path, node_type, locked
        self.parms = {name: Parm(node=self, name=name) for name in TYPE_PARMS.get(node_type, [])}
        for name in ROP_OUTPUTS.values():
            if node_type in ROP_OUTPUTS and ROP_OUTPUTS[node_type] == name:
                self.parms[name] = Parm(node=self, name=name, tags={"filechooser_mode": "write"})
        self.spare = []
        self.inputs = {}
        self.display = True
        self.selected = False
        self.rendered = 0
        self.user_data = {}
        hou.nodes[path] = self

    # -- identity --------------------------------------------------------------
    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[-1]

    def type(self):
        return NodeType(self.type_name, self.hou.definitions.get(self.type_name), self._category())

    def _category(self):
        """As Houdini: what sits under /obj, or in a subnet there, is an object; what
        sits inside any other object (a geo's SOPs) is not."""
        head, _sep, _name = self._path.rpartition("/")
        if not head.startswith("/obj"):
            return "Object" if head == "" else "Other"
        if head == "/obj":
            return "Object"
        parent = self.hou.nodes.get(head)
        if parent is not None and parent.type_name == "subnet" and parent._category() == "Object":
            return "Object"
        return "Sop"

    def createDigitalAsset(self, name, hda_file_name, description="", **kwargs):  # noqa: N802
        definition = Definition(self.hou, name, hda_file_name)
        definition.description, definition.kwargs = description, kwargs
        definition.contents = {n.path()[len(self._path) + 1 :]: n for n in self.allSubChildren()}
        self.hou.definitions[name] = definition
        Path(hda_file_name).write_text("hda")
        self.type_name = name
        return self

    def indirectInputs(self):  # noqa: N802
        return ("subnet-input-0",)

    def layoutChildren(self):  # noqa: N802
        pass

    def parent(self):
        if self._path == "/":
            return None
        return self.hou.nodes.get(self._path.rsplit("/", 1)[0] or "/")

    def node(self, relative):
        return self.hou.nodes.get(self._path.rstrip("/") + "/" + relative)

    def isInsideLockedHDA(self):  # noqa: N802
        parent = self.parent()
        while parent is not None:
            if parent.locked_hda:
                return True
            parent = parent.parent()
        return False

    # -- graph -----------------------------------------------------------------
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
        self.hou.created.append(node.path())
        if node_type == "geo":
            Node(self.hou, node.path() + "/file1", "file")  # old Houdinis add one
        return node

    def setName(self, name, unique_name=False):  # noqa: N802
        for path in [p for p in self.hou.nodes if p.startswith(self._path + "/")]:
            del self.hou.nodes[path]
        del self.hou.nodes[self._path]
        parent, base, i = self._path.rsplit("/", 1)[0], name, 1
        while unique_name and f"{parent}/{name}" in self.hou.nodes:
            name, i = f"{base}{i}", i + 1
        self._path = f"{parent}/{name}"
        self.hou.nodes[self._path] = self

    def destroy(self):
        for path in [p for p in self.hou.nodes if p.startswith(self._path + "/")]:
            node = self.hou.nodes.pop(path)
            self.hou.last_parms[path] = {k: v.value for k, v in node.parms.items()}
        del self.hou.nodes[self._path]
        self.hou.destroyed.append(self._path)

    def moveToGoodPosition(self):  # noqa: N802
        pass

    def setInput(self, index, node):  # noqa: N802
        self.inputs[index] = node

    def isDisplayFlagSet(self):  # noqa: N802
        return self.display

    def setSelected(self, on, clear_all_selected=False):  # noqa: N802
        self.selected = on

    def setUserData(self, key, value):  # noqa: N802
        self.user_data[key] = value

    def userData(self, key):  # noqa: N802
        return self.user_data.get(key)

    # -- parameters --------------------------------------------------------------
    def parm(self, name):
        if name not in self.parms and self.type_name in OPEN_PARMS:
            self.parms[name] = Parm(node=self, name=name)
        return self.parms.get(name)

    def parmTemplateGroup(self):  # noqa: N802
        return ParmTemplateGroup(self.spare)

    def setParmTemplateGroup(self, group):  # noqa: N802
        for template in group.templates:
            if template.name() not in self.parms:
                self.parms[template.name()] = Parm(node=self, name=template.name())
        self.spare = list(group.templates)

    # -- cooking -------------------------------------------------------------------
    def __getattribute__(self, name):
        # A SOP-level ROP (usdexport) is a hou.SopNode: no render(), only its Execute button.
        if name == "render" and object.__getattribute__(self, "type_name") in SOP_ROPS:
            raise AttributeError("'SopNode' object has no attribute 'render'")
        return object.__getattribute__(self, name)

    def render(self):
        self.cook_rop()

    def cook_rop(self):
        self.rendered += 1
        self.hou.calls.append(("render", self._path, self.type_name))
        if self.hou.fail_render:
            message, self.hou.fail_render = self.hou.fail_render, ""
            raise OperationFailed(message)
        output = self.parms.get(ROP_OUTPUTS.get(self.type_name, ""))
        if output is not None and output.eval():
            Path(output.eval()).parent.mkdir(parents=True, exist_ok=True)
            Path(output.eval()).write_bytes(self.type_name.encode())

    def errors(self):
        return ()


class FlipbookSettings:
    def __init__(self, log):
        self.log = log

    def stash(self):
        return self

    def __getattr__(self, name):
        def record(*args):
            self.log[name] = args[0] if len(args) == 1 else args

        return record


class Viewport:
    """The Scene Viewer's viewport: the camera it looks through (None: its own view)."""

    def __init__(self):
        self.looking_through = None
        self.view = "perspective view"

    def camera(self):
        return self.looking_through

    def setCamera(self, camera):  # noqa: N802
        self.looking_through = camera

    def defaultCamera(self):  # noqa: N802
        return types.SimpleNamespace(stash=lambda: self.view)

    def setDefaultCamera(self, view):  # noqa: N802
        self.looking_through, self.view = None, view


class SceneViewer:
    def __init__(self, hou):
        self.hou = hou
        self.settings = {}
        self.viewport = Viewport()

    def flipbookSettings(self):  # noqa: N802
        return FlipbookSettings(self.settings)

    def curViewport(self):  # noqa: N802
        return self.viewport

    def flipbook(self, viewport, settings):
        assert viewport is self.viewport
        camera = viewport.camera().path() if viewport.camera() is not None else None
        self.hou.calls.append(("flipbook", dict(self.settings), camera))
        if self.hou.fail_render:
            message, self.hou.fail_render = self.hou.fail_render, ""
            raise OperationFailed(message)
        output = self.settings["output"]
        if "$F4" not in output:
            Path(output).write_bytes(b"jpg")
            return
        start, end = self.settings["frameRange"]
        for frame in range(int(start), int(end) + 1):
            Path(output.replace("$F4", f"{frame:04d}")).write_bytes(b"img")


class HipFile:
    def __init__(self, hou):
        self.hou = hou
        self._path = "/home/artist/untitled.hip"
        self.new = True
        self.dirty = False
        self.callbacks = []
        self.backup_dir = None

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

    def saveAsBackup(self):  # noqa: N802
        """Writes ``<name>_bak1<ext>`` beside the scene (or in ``backup_dir``); the scene
        keeps its name and its unsaved changes."""
        folder = self.backup_dir or os.path.dirname(self._path)
        stem, ext = os.path.splitext(os.path.basename(self._path))
        target = os.path.join(folder, f"{stem}_bak1{ext}")
        Path(target).write_text("backup of " + self._path)
        self.hou.calls.append(("saveAsBackup", target))
        return target

    def load(self, path, suppress_save_prompt=False, ignore_load_warnings=False):
        self.hou.calls.append(("load", path, suppress_save_prompt))
        self._path, self.new, self.dirty = path, False, False
        self.fire("AfterLoad")

    def clear(self, suppress_save_prompt=False):
        self._path, self.new, self.dirty = "/home/artist/untitled.hip", True, False
        self.fire("AfterClear")

    def merge(self, path, node_pattern="*", overwrite_on_conflict=False, **_kwargs):
        self.hou.calls.append(("merge", path, node_pattern, overwrite_on_conflict))
        geo = Node(self.hou, "/obj/merged_geo", "geo")
        upstream = Node(self.hou, "/obj/merged_geo/abc", "alembic")
        from tik_bridge.handlers.houdini import STAMP_ID_PARM, STAMP_NUMBER_PARM

        upstream.parms[STAMP_ID_PARM] = Parm("pub-upstream", node=upstream)
        upstream.parms[STAMP_NUMBER_PARM] = Parm("7", node=upstream)
        return geo

    def addEventCallback(self, callback):  # noqa: N802
        self.callbacks.append(callback)

    def removeEventCallback(self, callback):  # noqa: N802
        self.callbacks.remove(callback)

    def eventCallbacks(self):  # noqa: N802
        return tuple(self.callbacks)

    def fire(self, event):
        for callback in list(self.callbacks):
            callback(getattr(self.hou.hipFileEventType, event))


class Vector2(tuple):
    """``hou.Vector2``: indexes by int only; a slice raises as Houdini's does."""

    def __getitem__(self, index):
        if not isinstance(index, int):
            raise TypeError("in method 'Vector2___getitem__', argument 2 of type 'int'")
        return tuple.__getitem__(self, index)


class Playbar:
    def __init__(self):
        self.frame_range = (1.0, 120.0)
        self.playback_range = (1001.0, 1100.0)

    def frameRange(self):  # noqa: N802
        return Vector2(self.frame_range)

    def playbackRange(self):  # noqa: N802
        return Vector2(self.playback_range)

    def setFrameRange(self, start, end):  # noqa: N802
        self.frame_range = (start, end)

    def setPlaybackRange(self, start, end):  # noqa: N802
        self.playback_range = (start, end)


def make_hou(license_category="Commercial"):
    hou = types.ModuleType("hou")
    hou.calls = []
    hou.nodes = {}
    hou.created = []
    hou.destroyed = []
    #: Path -> parameter values of a node when it was destroyed.
    hou.last_parms = {}
    hou.env = {}
    hou.fail_render = ""
    hou.ui_available = True
    hou.license = license_category
    hou.licenseCategoryType = LicenseType
    hou.licenseCategory = lambda: hou.license
    hou.isApprentice = lambda: hou.license == "Apprentice"
    hou.applicationVersion = lambda: (20, 5, 370)
    hou.isUIAvailable = lambda: hou.ui_available
    hou.OperationFailed = OperationFailed
    hou.hipFileEventType = types.SimpleNamespace(
        AfterLoad="AfterLoad",
        AfterSave="AfterSave",
        AfterClear="AfterClear",
        AfterMerge="AfterMerge",
    )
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
    hou.putenv = lambda name, value: hou.env.__setitem__(name, value)
    hou.StringParmTemplate = StringParmTemplate
    hou.IntParmTemplate = IntParmTemplate
    hou.ButtonParmTemplate = ButtonParmTemplate
    hou.scriptLanguage = types.SimpleNamespace(Python="Python", Hscript="Hscript")
    hou.stringParmType = types.SimpleNamespace(FileReference="FileReference", Regular="Regular")
    hou.fileType = types.SimpleNamespace(Directory="Directory", Any="Any")
    hou.menuType = types.SimpleNamespace(Normal="Normal")
    hou.parmCondType = types.SimpleNamespace(DisableWhen="DisableWhen", HideWhen="HideWhen")
    hou.definitions = {}
    hou.installed = []

    def install_file(path):
        hou.installed.append(path)

    def definitions_in_file(path):
        return [d for d in hou.definitions.values() if d.path == path]

    hou.hda = types.SimpleNamespace(installFile=install_file, definitionsInFile=definitions_in_file)
    viewer = SceneViewer(hou)
    hou.viewer = viewer
    hou.paneTabType = types.SimpleNamespace(SceneViewer="SceneViewer")
    desktop = types.SimpleNamespace(paneTabOfType=lambda kind: viewer)
    hou.ui = types.SimpleNamespace(curDesktop=lambda: desktop)
    hou.qt = types.SimpleNamespace(mainWindow=lambda: "houdini-main-window")
    for path in ("/", "/obj", "/out", "/stage"):
        Node(hou, path, "root")
    hou.node = lambda path: hou.nodes.get(path)

    def clear_all_selected():
        for node in hou.nodes.values():
            node.selected = False

    hou.clearAllSelected = clear_all_selected

    def file_references():
        found = []
        for node in hou.nodes.values():
            for name, parm in node.parms.items():
                is_file = name == READ_PARMS.get(node.type_name) or name == ROP_OUTPUTS.get(
                    node.type_name
                )
                if is_file and parm.value:
                    found.append((parm, parm.value))
        return tuple(found)

    hou.fileReferences = file_references
    return hou


def geo_object(hou, name, display=True):
    """A geometry object under ``/obj``."""
    node = Node(hou, "/obj/" + name, "geo")
    node.display = display
    return node
