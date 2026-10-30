"""A stand-in for Gaffer's ``Gaffer``, ``GafferUI``, ``GafferScene`` and ``GafferImage``:
scripts with plugs, child nodes, user plugs, selection, saving and loading, the
application's scripts, the script window menu and playback, enough for the Gaffer
handler, plugins and menu."""

from __future__ import annotations

import json
import os
import re
import sys
import types
from pathlib import Path


class Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot, scoped=True):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class Plug:
    class Flags:
        Default = 1
        Dynamic = 2

    def __init__(self, name="", defaultValue="", flags=1, owner=None):  # noqa: N803
        self.name = name
        self.value = defaultValue
        self.children = {}
        self.owner = owner

    def getName(self):  # noqa: N802
        return self.name

    def getValue(self):  # noqa: N802
        return self.value

    def setValue(self, value):  # noqa: N802
        self.value = value
        script = self.owner
        while script is not None and not isinstance(script, ScriptNode):
            script = script.parent_
        if script is not None:
            script.plug_set.emit(self)
            if self.name != "unsavedChanges":
                script["unsavedChanges"].value = True

    def __getitem__(self, name):
        return self.children[name]

    def __setitem__(self, name, plug):
        plug.name, plug.owner = name, self.owner
        self.children[name] = plug

    def __contains__(self, name):
        return name in self.children


StringPlug = Plug


class Node:
    def __init__(self, name=None):
        self.name = name or type(self).__name__
        self.parent_ = None
        self.plugs = {"user": Plug("user", owner=self)}
        self.kids = []

    def getName(self):  # noqa: N802
        return self.name

    def setName(self, name):  # noqa: N802 - like Gaffer: ASCII letters, digits, underscores
        if not re.match(r"[A-Za-z_][A-Za-z0-9_]*\Z", name):
            raise ValueError("Invalid name")
        self.name = name

    def parent(self):
        return self.parent_

    def __getitem__(self, name):
        return self.plugs[name]

    def addChild(self, node):  # noqa: N802
        taken = {k.name for k in self.kids}
        base, count = node.name, 1
        while node.name in taken:
            node.name = f"{base}{count}"
            count += 1
        node.parent_ = self
        self.kids.append(node)

    def removeChild(self, node):  # noqa: N802
        self.kids.remove(node)

    def children(self, kind=None):
        return [k for k in self.kids if kind is None or isinstance(k, kind)]


class Box(Node):
    pass


class SceneReader(Node):
    def __init__(self, name=None):
        super().__init__(name)
        self.plugs["fileName"] = Plug("fileName", owner=self)


class ImageReader(SceneReader):
    pass


class Selection:
    def __init__(self):
        self.items = []

    def clear(self):
        self.items.clear()

    def add(self, node):
        self.items.append(node)


class Substitutions:
    """IECore.StringAlgo.Substitutions: bit flags."""

    NoSubstitutions = 0
    FrameSubstitutions = 1
    VariableSubstitutions = 2
    EscapeSubstitutions = 4
    TildeSubstitutions = 8
    AllSubstitutions = 15


class Context:
    """A script's context: ``with`` scopes it, ``substitute`` expands ``${name}`` and, like
    Gaffer, a ``#`` run into the padded frame unless FrameSubstitutions is masked out."""

    def __init__(self):
        self.variables = {}
        self.depth = 0
        self.frame = 1

    def __enter__(self):
        self.depth += 1
        return self

    def __exit__(self, *exc):
        self.depth -= 1

    def substitute(self, text, substitutions=Substitutions.AllSubstitutions):
        if substitutions & Substitutions.VariableSubstitutions:
            text = re.sub(r"\$\{([^}]*)\}", lambda m: str(self.variables.get(m.group(1), "")), text)
        if substitutions & Substitutions.FrameSubstitutions:
            text = re.sub(r"#+", lambda m: str(int(self.frame)).zfill(len(m.group(0))), text)
        return text


class ScriptNode(Node):
    def __init__(self, name="ScriptNode"):
        super().__init__(name)
        self.plug_set = Signal()
        for plug, value in (("fileName", ""), ("unsavedChanges", False), ("frame", 7)):
            self.plugs[plug] = Plug(plug, value, owner=self)
        self.plugs["framesPerSecond"] = Plug("framesPerSecond", 24.0, owner=self)
        frame_range = Plug("frameRange", owner=self)
        frame_range["start"] = Plug(defaultValue=1)
        frame_range["end"] = Plug(defaultValue=100)
        self.plugs["frameRange"] = frame_range
        self._selection = Selection()
        self.context_ = Context()

    def plugSetSignal(self):  # noqa: N802
        return self.plug_set

    def selection(self):
        return self._selection

    def context(self):
        return self.context_

    def state(self):
        def node(n):
            return {
                "type": type(n).__name__,
                "name": n.name,
                "file": n.plugs["fileName"].value if "fileName" in n.plugs else None,
                "user": {k: p.value for k, p in n["user"].children.items()},
                "kids": [node(k) for k in n.kids],
            }

        return [node(k) for k in self.kids]

    def serialiseToFile(self, path):  # noqa: N802
        if "readonly" in path:
            raise RuntimeError("cannot write " + path)
        Path(path).write_text(json.dumps(self.state()))

    def save(self):
        self.serialiseToFile(self["fileName"].value)
        self["unsavedChanges"].value = False

    def _build(self, data, parent):
        kinds = {"Box": Box, "SceneReader": SceneReader, "ImageReader": ImageReader, "Node": Node}
        for item in data:
            made = kinds[item["type"]](item["name"])
            parent.addChild(made)
            if item["file"] is not None:
                made.plugs["fileName"].value = item["file"]
            for key, value in item["user"].items():
                made["user"][key] = Plug(defaultValue=value)
            self._build(item["kids"], made)

    def load(self):
        path = self["fileName"].value
        if not os.path.exists(path):
            raise RuntimeError("no such file " + path)
        self.kids = []
        self._build(json.loads(Path(path).read_text()), self)
        self["unsavedChanges"].value = False

    def importFile(self, path, parent=None):  # noqa: N802
        self._build(json.loads(Path(path).read_text()), parent or self)


class ScriptContainer:
    def __init__(self):
        self.scripts = []
        self.added = Signal()

    def children(self):
        return list(self.scripts)

    def childAddedSignal(self):  # noqa: N802
        return self.added

    def add(self, script):
        self.scripts.append(script)
        self.added.emit(self, script)


class Application:
    def __init__(self):
        self.container = ScriptContainer()
        self.recent = []

    def root(self):
        return {"scripts": self.container}


class MenuDefinition:
    def __init__(self):
        self.items = []

    def append(self, path, item):
        self.items.append((path, item))


class ScriptWindow:
    definitions = {}

    def __init__(self, script):
        self.script = script

    def scriptNode(self):  # noqa: N802
        return self.script

    @classmethod
    def acquire(cls, script, createIfNecessary=True):  # noqa: N803
        return None

    @classmethod
    def menuDefinition(cls, application):  # noqa: N802
        return cls.definitions.setdefault(id(application), MenuDefinition())


class Playback:
    ranges = {}

    def __init__(self, context):
        self.context = context

    @classmethod
    def acquire(cls, context):
        return cls(context)

    def getFrameRange(self):  # noqa: N802
        return Playback.ranges.get(id(self.context), (1, 100))

    def setFrameRange(self, low, high):  # noqa: N802
        Playback.ranges[id(self.context)] = (low, high)


def install(monkeypatch, version="1.4.10.0"):
    gaffer = types.ModuleType("Gaffer")
    gaffer.About = types.SimpleNamespace(versionString=lambda: version)
    gaffer.Node, gaffer.Box, gaffer.ScriptNode = Node, Box, ScriptNode
    gaffer.StringPlug, gaffer.Plug = StringPlug, Plug
    ui = types.ModuleType("GafferUI")
    ui.ScriptWindow, ui.Playback = ScriptWindow, Playback
    ui.FileMenu = types.SimpleNamespace(addRecentFile=lambda app, path: app.recent.append(path))
    scene = types.ModuleType("GafferScene")
    scene.SceneReader = SceneReader
    image = types.ModuleType("GafferImage")
    image.ImageReader = ImageReader
    iecore = types.ModuleType("IECore")
    iecore.StringAlgo = types.SimpleNamespace(Substitutions=Substitutions)
    for name, module in (
        ("IECore", iecore),
        ("Gaffer", gaffer),
        ("GafferUI", ui),
        ("GafferScene", scene),
        ("GafferImage", image),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    ScriptWindow.definitions = {}
    Playback.ranges = {}
    application = Application()
    application.container.add(ScriptNode())
    return application
