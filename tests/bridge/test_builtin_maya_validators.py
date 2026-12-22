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
        self.intermediate = set()  # long names of intermediate (deformer input) shapes
        self.referenced = set()  # long names of nodes that come from a reference
        self.selected = []
        self.deleted = []

    def allNodeTypes(self, includeAbstract=False):  # noqa: N802, N803 - Maya's names
        return ["shape (abstract)", "unknown", *self.types.values()]

    def add(self, path, kind="transform"):
        self.types[path] = kind

    def ls(self, *args, **kwargs):
        if kwargs.get("referencedNodes"):
            if args and args[0] == []:
                raise AssertionError("ls([]) with flags lists the whole scene")
            if not args:  # every node of every reference
                return sorted(self.referenced)
            wanted = args[0] if isinstance(args[0], list) else [args[0]]
            return [n for n in wanted if n in self.referenced]
        if kwargs.get("defaultNodes") or kwargs.get("selection"):
            return []
        kind = kwargs.get("type") or kwargs.get("exactType")  # the fake's types are exact
        names = list(self.types)
        if args:
            wanted = args[0] if isinstance(args[0], list) else [args[0]]
            names = [n for n in names if n in wanted or n.rsplit("|", 1)[-1] in wanted]
        if kind:
            kinds = kind if isinstance(kind, list) else [kind]
            names = [n for n in names if self.types[n] in kinds]
        if kwargs.get("shapes"):
            names = [n for n in names if self.types[n] not in ("transform", "joint")]
        if kwargs.get("noIntermediate"):
            names = [n for n in names if n not in self.intermediate]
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


def test_empty_groups_list_plain_transforms_without_a_node_type_call_each(registry, maya):
    maya.add("|grp")
    maya.add("|grp|inner")
    maya.add("|rig")
    maya.add("|rig|joint1", "joint")
    seen = []
    maya.ls = lambda *args, ls=maya.ls, **kwargs: seen.append(kwargs) or ls(*args, **kwargs)

    def no_node_type(node):  # noqa: N802
        raise AssertionError("nodeType per transform: ls(exactType=) already filters")

    maya.nodeType = no_node_type
    _plugin, _ctx, result = _run(registry, "empty_groups")
    assert list(result.items) == ["|grp|inner"]
    assert {"exactType": "transform", "long": True} in seen


def test_empty_groups_read_the_dag_in_one_call_and_count_instanced_children(registry, maya):
    maya.add("|grp")
    maya.add("|grp|inner")
    maya.add("|A")
    maya.add("|B")
    maya.add("|A|C", "mesh")  # C is instanced under |A and |B: only allPaths lists |B|C
    seen = []
    ls = maya.ls

    def all_paths_ls(*args, **kwargs):
        seen.append(kwargs)
        found = ls(*args, **kwargs)
        return found + ["|B|C"] if kwargs.get("dag") and kwargs.get("allPaths") else found

    def no_list_relatives(node, **kwargs):  # noqa: N802
        raise AssertionError("listRelatives per group: one ls(dag=) already holds it")

    maya.ls, maya.listRelatives = all_paths_ls, no_list_relatives
    _plugin, _ctx, result = _run(registry, "empty_groups")
    assert list(result.items) == ["|grp|inner"]
    assert {"dag": True, "long": True, "allPaths": True} in seen


def test_fast_checks_leave_referenced_nodes_out_without_listing_every_reference(registry, maya):
    maya.add("|grp")  # empty, the artist's
    maya.add("|rig:grp")  # empty, referenced
    maya.add("|rig:body")
    maya.add("|rig:body|wrongShape", "mesh")  # badly named, referenced
    maya.add("|a")
    maya.add("|a|dup")
    maya.add("|rig:b")
    maya.add("|rig:b|dup")  # clashes, referenced
    maya.referenced = {"|rig:grp", "|rig:body", "|rig:body|wrongShape", "|rig:b", "|rig:b|dup"}
    seen = []
    maya.ls = lambda *args, ls=maya.ls, **kwargs: seen.append((args, kwargs)) or ls(*args, **kwargs)
    assert list(_run(registry, "empty_groups")[2].items) == ["|grp", "|a|dup"]
    assert _run(registry, "shape_names")[2].passed
    assert list(_run(registry, "unique_names")[2].items) == ["|a|dup"]
    referenced_calls = [args for args, kwargs in seen if kwargs.get("referencedNodes")]
    assert referenced_calls and all(referenced_calls), "ls(referencedNodes=True) of everything"


def test_own_of_nothing_asks_maya_nothing(maya):
    from tik_bridge.plugins.maya import _checks

    maya.ls = lambda *args, **kwargs: pytest.fail("ls called for no candidates")
    assert _checks.own([]) == []


def test_shape_names_skip_intermediate_shapes_without_a_call_per_shape(registry, maya):
    for path in ("|body", "|prop"):
        maya.add(path)
    maya.add("|body|bodyShape1", "mesh")
    maya.add("|body|bodyShapeOrig", "mesh")
    maya.intermediate.add("|body|bodyShapeOrig")
    maya.add("|prop|wrong", "mesh")

    def no_call(*args, **kwargs):
        raise AssertionError("a call per shape: the long name and ls flags hold the answer")

    maya.getAttr = maya.listRelatives = no_call
    _plugin, _ctx, result = _run(registry, "shape_names")
    assert list(result.items) == ["|prop|wrong"]


def test_forbidden_nodes_once_each_in_first_seen_order(registry, maya):
    maya.add("|a", "unknown")
    maya.add("|b", "polyBlindData")
    maya.add("|c", "unknown")
    maya.nodeType = lambda node: maya.types[node]
    plugin = registry.get("validator", "forbidden_nodes", "maya").plugin()
    ctx = PluginContext().with_settings({"node_types": ["unknown", "unknown", "polyBlindData"]})
    result = plugin.run(ctx)
    assert list(result.items) == ["|a", "|c", "|b"]
    assert result.message.startswith("3 forbidden nodes")


def test_locked_normals_query_each_mesh_once_in_bulk(registry, maya):
    for path in ("|clean", "|locked", "|empty"):
        maya.add(path)
        maya.add(path + "|" + path[1:] + "Shape", "mesh")
    frozen = {"|clean|cleanShape": [False] * 8, "|locked|lockedShape": [False, True]}
    calls = []

    def poly_normal_per_vertex(component, **kwargs):
        calls.append((component, kwargs))
        mesh = component.split(".", 1)[0]
        if mesh not in frozen:  # as Maya, for a mesh without faces
            raise RuntimeError("No valid objects supplied")
        return frozen[mesh]

    maya.polyNormalPerVertex = poly_normal_per_vertex
    _plugin, _ctx, result = _run(registry, "locked_normals")
    assert list(result.items) == ["|locked|lockedShape"]
    assert len(calls) == 3
    assert all(c.endswith(".vtxFace[*][*]") for c, _k in calls)
    assert all(k == {"query": True, "freezeNormal": True} for _c, k in calls)


@pytest.mark.parametrize(
    "transform, shape, well_named",
    [
        ("body", "bodyShape", True),
        ("body", "bodyShape1", True),
        ("body", "bodyShape12", True),
        ("body", "bodyShape\u0661", True),  # a decimal digit, as \d matched it
        ("body", "bodyShapeX", False),
        ("body", "bodyShape1a", False),
        ("body", "bodyShape\u00b2", False),  # a superscript is not a decimal digit
        ("body", "bodyShapeOrig", False),
        ("body", "body", False),
        ("body", "xbodyShape", False),
        ("a.b", "a.bShape", True),  # the transform name is not a pattern
        ("a.b", "aXbShape", False),
    ],
)
def test_shape_names_match_the_transform_plus_digits(registry, transform, shape, well_named):
    module = sys.modules[type(registry.get("validator", "shape_names", "maya").plugin()).__module__]
    assert module._well_named(f"|grp|{transform}|{shape}") is well_named


def _parents(maya, shapes):
    """Mesh shapes (in this order) with their transforms; fake transforms read as frozen
    and centred."""
    for shape in shapes:
        maya.add(shape.rsplit("|", 1)[0])
    for shape in shapes:
        maya.add(shape, "mesh")
    maya.getAttr = lambda plug: False if plug.endswith(".intermediateObject") else [(5, 0, 0)]
    maya.xform = lambda node, **kwargs: (
        [0.0, 0.0, 0.0, 2.0, 2.0, 2.0] if kwargs.get("boundingBox") else [0.0, 0.0, 0.0]
    )


@pytest.mark.parametrize(
    "node, asks_maya",
    [
        ("|grp|body|bodyShape", False),
        ("bodyShape", True),  # a short name holds no parent
        ("grp|bodyShape", True),  # a partial path holds only the parent's short name
        ("|top", True),  # a world node: its path has no parent part
        ("|grp|body|bodyShape->|under", True),  # an underworld node
    ],
)
def test_parent_path_asks_maya_only_when_the_path_does_not_hold_the_parent(maya, node, asks_maya):
    from tik_bridge.plugins.maya import _checks

    asked = []
    maya.listRelatives = lambda n, **kwargs: asked.append(n) or ["|from_maya"]
    parent = _checks.parent_path(node)
    assert asked == ([node] if asks_maya else [])
    assert parent == ("|from_maya" if asks_maya else "|grp|body")


@pytest.mark.parametrize("name", ["mesh_transforms", "non_centered_pivots"])
def test_mesh_checks_report_each_transform_once_in_order(registry, maya, name):
    _parents(maya, ["|b|bShape", "|a|aShape", "|b|bShape1", "|c|cShape", "|a|aShape1"])
    _p, _c, result = _run(registry, name)
    assert result.state.value == "failed"
    assert list(result.items) == ["|b", "|a", "|c"]


class FakeOpenMaya(types.ModuleType):
    """``maya.api.OpenMaya``'s bulk mesh calls, for meshes given as face lists: each face
    is a list of (u, v) corners, empty for a face without UVs."""

    def __init__(self, meshes):
        super().__init__("maya.api.OpenMaya")
        api = self

        class MSelectionList:
            def __init__(self):
                self.items = []

            def add(self, item):
                self.items.append(item)

            def getDagPath(self, index):  # noqa: N802
                return self.items[index]

        class MFnMesh:
            def __init__(self, path):
                self.faces = api.meshes[path]

            def getVertices(self):  # noqa: N802
                counts = [len(f) for f in self.faces]
                return counts, list(range(sum(counts)))

            def getUVs(self):  # noqa: N802
                corners = [c for f in self.faces for c in f]
                return [u for u, _v in corners], [v for _u, v in corners]

            def getAssignedUVs(self):  # noqa: N802
                counts = [len(f) for f in self.faces]
                return counts, list(range(sum(counts)))

        self.meshes = meshes
        self.MSelectionList = MSelectionList
        self.MFnMesh = MFnMesh


@pytest.fixture
def open_maya(monkeypatch, maya):
    api = types.ModuleType("maya.api")
    api.OpenMaya = FakeOpenMaya({})
    monkeypatch.setitem(sys.modules, "maya.api", api)
    monkeypatch.setitem(sys.modules, "maya.api.OpenMaya", api.OpenMaya)
    sys.modules["maya"].api = api
    return api.OpenMaya


def test_ngons_and_udim_crossing_faces_by_face_index(registry, maya, open_maya):
    tile = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]  # touches the 1001 edges
    across_u = [(0.5, 0.0), (1.5, 0.0), (1.5, 1.0), (0.5, 1.0)]
    across_v = [(0.1, 0.5), (0.2, 0.5), (0.2, 1.5)]
    pent = [(1.1, 0.1), (1.2, 0.1), (1.3, 0.2), (1.2, 0.3), (1.1, 0.2)]  # inside 1002
    open_maya.meshes["|geo|geoShape"] = [tile, [], across_u, pent, [], across_v, pent * 2]
    maya.add("|geo")
    maya.add("|geo|geoShape", "mesh")
    maya.getAttr = lambda plug: False
    module = sys.modules[type(registry.get("validator", "ngons", "maya").plugin()).__module__]
    assert module.ngon_faces("|geo|geoShape") == [3, 6]
    udim = registry.get("validator", "udim_crossing_uvs", "maya").plugin()
    module = sys.modules[type(udim).__module__]
    assert module.crossing_faces("|geo|geoShape") == [2, 5]
    _p, _c, result = _run(registry, "ngons")
    assert result.message == "2 n-gons on 1 mesh."
    result.select()
    assert maya.selected == ["|geo|geoShape.f[3]", "|geo|geoShape.f[6]"]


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

    def strict_ls(*args, **kwargs):  # Maya prints a warning after every save
        kinds = kwargs.get("type") or []
        asked = kinds if isinstance(kinds, list) else [kinds]
        assert not {"tikVendorNode", "ilrUIOptionsNode"} & set(asked), "Unknown object type"
        return ls(*args, **kwargs)

    maya.ls = strict_ls
    turtle = registry.get("validator", "turtle", "maya").plugin()
    assert turtle.run(PluginContext()).message == "No Turtle nodes."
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
