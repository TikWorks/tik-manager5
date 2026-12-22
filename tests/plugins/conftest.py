"""Shared fixtures: plugin files on disk, a fake Maya, and the TM4 compat modules."""

from __future__ import annotations

import sys
import textwrap
import types
from pathlib import Path

import pytest

from tik_bridge import tm4_helpers
from tik_manager5.plugins import tm4_adapter

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "tm4_plugins"


@pytest.fixture
def write_plugin(tmp_path):
    """Write a dedented plugin source file and return its path."""

    def _write(name: str, source: str, folder: Path | None = None) -> Path:
        folder = folder or tmp_path / "plugins"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    return _write


class FakeMaya:
    """Just enough of maya.cmds, maya.mel and OpenMaya for the fixture plugins and TM4's
    maya utils."""

    def __init__(self) -> None:
        self.meshes: dict[str, int] = {}  # mesh shape -> ngon count
        self.selection: list[str] = []
        self.fps = 25.0
        self.ranges = [1001.0, 1001.0, 1100.0, 1100.0]
        self.calls: list[tuple[str, object]] = []
        self.info: list[str] = []

    # maya.cmds -----------------------------------------------------------------
    def ls(self, *args, type=None, selection=False, **kwargs):
        if type == "mesh":
            return list(self.meshes)
        if selection:
            return list(self.selection)
        return list(self.meshes)

    def select(self, items=None, clear=False, **kwargs):
        if items is None or clear:
            self.selection = []
        elif isinstance(items, str):
            self.selection = [items]
        else:
            self.selection = list(items)
        self.calls.append(("select", list(self.selection)))

    def selectType(self, **kwargs):
        pass

    def selectMode(self, **kwargs):
        return False

    def polySelectConstraint(self, **kwargs):
        pass

    def polyEvaluate(self, mesh, faceComponent=False):
        return self.meshes.get(mesh, 0)

    def pluginInfo(self, *args, **kwargs):
        return True

    def loadPlugin(self, *args, **kwargs):
        pass

    def listRelatives(self, nodes, parent=False, fullPath=False, **kwargs):
        return [f"|{n[: -len('Shape')] if n.endswith('Shape') else n}" for n in nodes]

    def AbcExport(self, j=""):
        self.calls.append(("AbcExport", j))
        path = j.split("-file ", 1)[1].strip()
        Path(path).write_text("abc " + j, encoding="utf-8")

    def AbcImport(self, path, **kwargs):
        self.calls.append(("AbcImport", (path, kwargs)))

    def file(self, path=None, **kwargs):
        self.calls.append(("file", (path, kwargs)))
        if kwargs.get("exportSelected"):
            Path(path).write_text(f"stl {self.selection}", encoding="utf-8")

    # OpenMaya.MGlobal ------------------------------------------------------------
    def displayInfo(self, message):
        self.info.append(message)

    # timeline: maya.cmds and maya.mel ------------------------------------------------
    RANGES = ("animationStartTime", "minTime", "maxTime", "animationEndTime")

    def playbackOptions(self, query=False, **kwargs):
        if query:
            (name,) = kwargs
            return self.ranges[self.RANGES.index(name)]
        for name, value in kwargs.items():
            self.ranges[self.RANGES.index(name)] = value

    def objExists(self, name):
        return name in self.meshes

    def eval(self, command):
        if command == "currentTimeUnitToFPS":
            return self.fps
        self.fps = float(command.split("-time ")[1].split("fps")[0])


@pytest.fixture
def fake_maya(monkeypatch):
    fake = FakeMaya()
    cmds = types.ModuleType("maya.cmds")
    for name in (
        "ls select selectType selectMode polySelectConstraint polyEvaluate pluginInfo "
        "loadPlugin listRelatives AbcExport AbcImport file playbackOptions objExists"
    ).split():
        setattr(cmds, name, getattr(fake, name))
    om = types.ModuleType("maya.OpenMaya")
    om.MGlobal = types.SimpleNamespace(displayInfo=fake.displayInfo)
    maya = types.ModuleType("maya")
    maya.__path__ = []
    maya.cmds = cmds
    maya.OpenMaya = om
    maya.mel = types.ModuleType("maya.mel")
    maya.mel.eval = fake.eval
    monkeypatch.setitem(sys.modules, "maya.mel", maya.mel)
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    monkeypatch.setitem(sys.modules, "maya.OpenMaya", om)
    yield fake


@pytest.fixture
def tm4_compat(fake_maya):
    """TM4's stand-ins and the bridge's Maya helpers, as inside Maya; removed afterwards."""
    tm4_helpers.provide("maya")
    tm4_adapter.install_compat_modules()
    yield fake_maya
    tm4_adapter.remove_compat_modules()
