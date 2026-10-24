"""Tik Manager's own Maya validators (TM5-33), against a fake ``maya`` package: they load
as built-in plugins, declare TM4's flags, and their scene logic holds. Real scenes:
tests/mayapy/test_maya_validators.py."""

from __future__ import annotations

import sys
import types

import pytest

from tik_bridge.plugins import builtin_folders
from tik_manager5.core.iters import zip_equal
from tik_manager5.plugins import PluginContext, PluginRegistry, load_plugin_folders

VALIDATORS = {
    # name: (ignorable, fixable, selectable), as TM4 had them unless noted
    "empty_groups": (True, True, True),
    "forbidden_nodes": (True, True, True),
    "fps": (True, True, False),  # TM4 offered a Select with nothing to select
    "locked_normals": (False, True, True),
    "mesh_transforms": (False, True, True),
    "missing_uv": (True, False, True),
    "ngons": (True, False, True),
    "non_centered_pivots": (True, True, True),
    "overlapping_uvs": (True, False, True),
    "shape_names": (False, True, True),
    "turtle": (True, True, True),
    "udim_crossing_uvs": (False, False, True),
    "unique_names": (True, True, True),
}


class FakeCmds(types.ModuleType):
    """Just enough of ``maya.cmds`` for the checks' own logic: a DAG of long names."""

    def __init__(self):
        super().__init__("maya.cmds")
        self.types = {}  # long name -> node type
        self.selected = []
        self.deleted = []

    def add(self, path, kind="transform"):
        self.types[path] = kind

    def ls(self, *args, **kwargs):
        if kwargs.get("referencedNodes") or kwargs.get("defaultNodes") or kwargs.get("selection"):
            return []
        kind = kwargs.get("type")
        names = list(self.types)
        if args:
            wanted = args[0] if isinstance(args[0], list) else [args[0]]
            names = [n for n in names if n in wanted or n.rsplit("|", 1)[-1] in wanted]
        if kind:
            kinds = kind if isinstance(kind, list) else [kind]
            names = [n for n in names if self.types[n] in kinds]
        if kwargs.get("long"):
            return names
        shorts = [n.rsplit("|", 1)[-1] for n in names]
        return [n if shorts.count(s) > 1 else s for n, s in zip_equal(names, shorts)]

    def nodeType(self, node):  # noqa: N802
        return self.types[node]

    def listRelatives(self, node, **kwargs):  # noqa: N802
        if kwargs.get("parent"):
            parent = node.rsplit("|", 1)[0]
            return [parent] if parent else None
        return [n for n in self.types if n.rsplit("|", 1)[0] == node] or None

    def objExists(self, node):  # noqa: N802
        return node in self.types or any(n.rsplit("|", 1)[-1] == node for n in self.types)

    def lockNode(self, node, **kwargs):  # noqa: N802
        return [False]

    def delete(self, node):
        self.deleted.append(node)
        for name in [n for n in self.types if n == node or n.startswith(node + "|")]:
            del self.types[name]

    def rename(self, node, new):
        parent = node.rsplit("|", 1)[0]
        for name in [n for n in self.types if n == node or n.startswith(node + "|")]:
            self.types[parent + "|" + new + name[len(node) :]] = self.types.pop(name)
        return new

    def select(self, items=None, **kwargs):
        self.selected = [] if kwargs.get("clear") else list(items)


@pytest.fixture
def maya(monkeypatch):
    package = types.ModuleType("maya")
    cmds = FakeCmds()
    mel = types.ModuleType("maya.mel")
    mel.fps = 24.0
    mel.eval = lambda text: (
        mel.fps
        if text == "currentTimeUnitToFPS"
        else setattr(mel, "fps", float(text.split()[2][:-4]))
    )
    package.cmds, package.mel = cmds, mel
    for name, module in (("maya", package), ("maya.cmds", cmds), ("maya.mel", mel)):
        monkeypatch.setitem(sys.modules, name, module)
    return cmds


@pytest.fixture
def registry(maya):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("maya"), "maya")
    assert not found.errors, [(e.source, e.message) for e in found.errors]
    return found


def _run(registry, name, **context):
    plugin = registry.get("validator", name, "maya").plugin()
    ctx = PluginContext(**context).with_settings(plugin.default_settings())
    return plugin, ctx, plugin.run(ctx)


def test_builtin_folders_load_only_inside_maya(monkeypatch):
    monkeypatch.setitem(sys.modules, "maya", None)  # import maya raises ImportError
    assert builtin_folders("maya") == []
    assert builtin_folders("zbrush") == []  # ships no plugins


def test_every_tm4_validator_is_there_with_its_flags(registry):
    found = {i.name: i for i in registry.plugins("validator", "maya")}
    assert set(VALIDATORS) <= set(found)
    for name, (ignorable, fixable, selectable) in VALIDATORS.items():
        plugin = found[name].plugin()
        assert found[name].scope == "builtin"
        assert (plugin.ignorable, plugin.fixable, plugin.selectable) == (
            ignorable,
            fixable,
            selectable,
        ), name
        assert found[name].label


def test_empty_groups_leave_joints_alone_and_fix_until_clean(registry, maya):
    maya.add("|grp")
    maya.add("|grp|inner")
    maya.add("|rig")
    maya.add("|rig|joint1", "joint")
    _plugin, _ctx, result = _run(registry, "empty_groups")
    assert result.state.value == "failed"
    assert list(result.items) == ["|grp|inner"]
    fixed = result.fix()
    assert fixed.passed and "|grp" not in maya.types and "|rig|joint1" in maya.types


def test_fps_against_the_metadata(registry, maya):
    _p, _c, result = _run(registry, "fps")
    assert result.passed and "No fps metadata" in result.message
    _p, _c, result = _run(registry, "fps", metadata={"fps": 25})
    assert result.message == "The scene runs at 24 fps; the metadata says 25."
    assert result.fix().passed
    assert sys.modules["maya.mel"].fps == 25.0


def test_unique_names_renames_deepest_first(registry, maya):
    for path in ("|a", "|a|geo", "|b", "|b|geo"):
        maya.add(path)
    _p, _c, result = _run(registry, "unique_names")
    assert result.state.value == "failed"
    assert set(result.items) == {"|a|geo", "|b|geo"}
    assert "1 name is used more than once: geo." == result.message
    result.select()
    assert maya.selected == list(result.items)
    assert result.fix().passed


def test_forbidden_nodes_skip_a_type_whose_plugin_is_not_loaded(registry, maya):
    ls = maya.ls

    def strict_ls(*args, **kwargs):  # as Maya: an unregistered type raises
        kinds = kwargs.get("type") or []
        if "tikVendorNode" in (kinds if isinstance(kinds, list) else [kinds]):
            raise RuntimeError("Unknown object type: tikVendorNode")
        return ls(*args, **kwargs)

    maya.ls = strict_ls
    plugin = registry.get("validator", "forbidden_nodes", "maya").plugin()
    ctx = PluginContext().with_settings({"node_types": ["unknown", "tikVendorNode"]})
    assert plugin.run(ctx).message == "No forbidden nodes."
    maya.add("|stray", "unknown")
    result = plugin.run(ctx)
    assert result.state.value == "failed" and list(result.items) == ["|stray"]


def test_non_centered_pivots_fix_passes_on_a_rotated_mesh(registry, maya):
    # The triangle (0,0) (2,0) (0,2) rotated 45 degrees: its world box centre is not
    # where Center Pivot puts the pivot (the object-space box centre, (1,1,0)).
    maya.add("|tri")
    maya.add("|tri|triShape", "mesh")
    maya.getAttr = lambda plug: False
    pivot = [0.0, 0.0, 0.0]

    def xform(node, query=False, centerPivots=False, **kwargs):
        if centerPivots:
            pivot[:] = [1.0, 1.0, 0.0]
            return None
        if kwargs.get("boundingBox") and kwargs.get("objectSpace"):
            return [0.0, 0.0, 0.0, 2.0, 2.0, 0.0]
        if kwargs.get("rotatePivot") and kwargs.get("objectSpace"):
            return list(pivot)
        raise AssertionError(kwargs)

    maya.xform = xform
    # The rotated world box: its centre (0, 0.707) never matches the centred pivot.
    maya.exactWorldBoundingBox = lambda node: [-1.414, 0.0, 0.0, 1.414, 1.414, 0.0]
    _p, _c, result = _run(registry, "non_centered_pivots")
    assert result.state.value == "failed" and list(result.items) == ["|tri"]
    assert result.fix().passed
