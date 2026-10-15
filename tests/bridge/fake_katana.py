"""A stand-in for Katana's ``Katana`` package: ``KatanaFile``, ``NodegraphAPI`` (nodes with
parameters and ports, the Importomatic, selection, timeline ranges) and ``Callbacks``,
enough for the Katana handler, plugins and shelf."""

from __future__ import annotations

import json
import os
import types
from pathlib import Path


class Param:
    def __init__(self, value=""):
        self.value = value

    def getValue(self, time):  # noqa: N802
        return self.value

    def setValue(self, value, time):  # noqa: N802
        self.value = value


class Group:
    def __init__(self, node):
        self.node = node

    def createChildString(self, name, value):  # noqa: N802
        self.node.params[name] = Param(value)
        return self.node.params[name]

    def createChildGroup(self, name):  # noqa: N802
        self.node.params[name] = Param({})
        return self.node.params[name]


class Port:
    def __init__(self, node, name):
        self.node, self.name, self.links = node, name, []

    def connect(self, other):
        self.links.append(other)


class Node:
    def __init__(self, graph, kind, parent):
        self.graph = graph
        self.kind = kind
        self.type_ = kind
        self.name = graph.unique(kind)
        self.params = {"abcAsset": Param()} if kind == "Alembic_In" else {}
        if kind == "UsdIn":
            self.params["fileName"] = Param()
        self.parent = parent
        self.merged = []
        graph.nodes.append(self)

    def getName(self):  # noqa: N802
        return self.name

    def setName(self, name):  # noqa: N802
        self.name = self.graph.unique(name)

    def getType(self):  # noqa: N802
        return self.type_

    def setType(self, kind):  # noqa: N802
        self.type_ = kind

    def getParameter(self, name):  # noqa: N802
        return self.params.get(name)

    def getParameters(self):  # noqa: N802
        return Group(self)

    def getParent(self):  # noqa: N802
        return self.parent

    def setParent(self, parent):  # noqa: N802
        self.parent = parent

    def addOutputPort(self, name):  # noqa: N802
        return Port(self, name)

    def getOutputPort(self, name):  # noqa: N802
        return Port(self, name)

    def getReturnPort(self, name):  # noqa: N802
        return Port(self, name)

    def insertNodeIntoOutputMerge(self, node, output):  # noqa: N802
        self.merged.append((node.getName(), output))

    def delete(self):
        for node in list(self.graph.nodes):
            if node is self or node.parent is self:
                if node.parent is self:
                    node.delete()
        if self in self.graph.nodes:
            self.graph.nodes.remove(self)


class Graph:
    def __init__(self):
        self.nodes = []
        self.root = None
        self.project = ".katana"
        self.dirty = False
        self.times = {"in": 1.0, "working_in": 1.0, "working_out": 100.0, "out": 100.0}
        self.current = 12.0
        self.selected = []
        self.loads = []
        self.callbacks = []

    def unique(self, name):
        taken = {n.name for n in self.nodes if hasattr(n, "name")}
        candidate, count = name, 1
        while candidate in taken:
            candidate = f"{name}{count}"
            count += 1
        return candidate

    def state(self):
        return [
            {
                "name": n.name,
                "type": n.type_,
                "params": {k: p.value for k, p in n.params.items()},
                "parent": n.parent.name if n.parent and n.parent is not self.root else None,
            }
            for n in self.nodes
            if n is not self.root
        ]

    def restore(self, nodes, parent_default=None):
        made = {}
        for data in nodes:
            node = Node(self, data["type"], self.root)
            node.name = data["name"]
            node.params = {k: Param(v) for k, v in data["params"].items()}
            made[data["name"]] = (node, data["parent"])
        for node, parent in made.values():
            node.parent = made[parent][0] if parent in made else (parent_default or self.root)
        return [n for n, parent in made.values() if parent is None]


def make_katana(version=(7, 0, 4)):
    graph = Graph()
    graph.root = Node(graph, "Group", None)
    graph.root.name = "rootNode"

    api = types.ModuleType("Katana.NodegraphAPI")
    api.GetProjectFile = lambda: graph.project
    api.GetRootNode = lambda: graph.root
    api.GetAllNodes = lambda: list(graph.nodes)
    api.GetNode = lambda name: next((n for n in graph.nodes if n.name == name), None)
    api.CreateNode = lambda kind, parent: Node(graph, kind, parent)
    api.GetAllSelectedNodes = lambda: list(graph.selected)
    api.ClearSelection = lambda: graph.selected.clear()
    api.SetNodeSelected = lambda node, on: graph.selected.append(node)
    api.GetInTime = lambda: graph.times["in"]
    api.GetOutTime = lambda: graph.times["out"]
    api.GetWorkingInTime = lambda: graph.times["working_in"]
    api.GetWorkingOutTime = lambda: graph.times["working_out"]
    api.SetInTime = lambda v: graph.times.__setitem__("in", v)
    api.SetOutTime = lambda v: graph.times.__setitem__("out", v)
    api.SetWorkingInTime = lambda v: graph.times.__setitem__("working_in", v)
    api.SetWorkingOutTime = lambda v: graph.times.__setitem__("working_out", v)
    api.GetCurrentTime = lambda: graph.current
    api.BuildNodegraphXmlIO = lambda opaqueParams=None: graph.state()  # noqa: N803

    def write_katana_file(path, element):
        if "readonly" in str(path):
            raise RuntimeError("cannot write " + str(path))
        Path(path).write_text(json.dumps(element))

    api.WriteKatanaFile = write_katana_file

    kfile = types.ModuleType("Katana.KatanaFile")

    def save(path):
        write_katana_file(path, graph.state())
        graph.project, graph.dirty = path, False

    def load(path):
        if not os.path.exists(path):
            raise RuntimeError("no such file " + path)
        graph.loads.append(path)
        graph.nodes = [graph.root]
        graph.restore(json.loads(Path(path).read_text()))
        graph.project, graph.dirty = path, False

    def import_file(path):
        return graph.restore(json.loads(Path(path).read_text()))

    def export(path, nodes):
        Path(path).write_text(json.dumps([n.name for n in nodes]))

    kfile.Save = save
    kfile.Load = load
    kfile.Import = import_file
    kfile.Export = export
    kfile.IsFileDirty = lambda: graph.dirty

    callbacks = types.ModuleType("Katana.Callbacks")
    callbacks.Type = types.SimpleNamespace(
        onSceneLoad="onSceneLoad", onSceneSave="onSceneSave", onNewScene="onNewScene"
    )
    callbacks.addCallback = lambda kind, fn: graph.callbacks.append((kind, fn))

    package = types.ModuleType("Katana")
    package.__path__ = []
    package.version = version
    package.NodegraphAPI = api
    package.KatanaFile = kfile
    package.Callbacks = callbacks
    package.graph = graph
    return package


def install(monkeypatch, version=(7, 0, 4)):
    import sys

    package = make_katana(version)
    monkeypatch.setitem(sys.modules, "Katana", package)
    for name in ("NodegraphAPI", "KatanaFile", "Callbacks"):
        monkeypatch.setitem(sys.modules, "Katana." + name, getattr(package, name))
    return package.graph
