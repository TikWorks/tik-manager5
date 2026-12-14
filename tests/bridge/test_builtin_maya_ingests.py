"""Tik Manager's built-in Maya ingestors (TM5-33) against a scripted fake ``maya`` package.

The fake keeps a tiny scene: nodes (with parent, type, referenced flag and attributes),
namespaces, the current namespace, the selection and the loaded plug-ins. Importers add
nodes in the current namespace (or the ``namespace=`` flag) and select them, as Maya does,
so the tests can check where things land, what is stamped, and that the selection is kept.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from tik_bridge.handlers.maya import MayaHandler
from tik_bridge.plugins import builtin_folders
from tik_manager5.plugins import (
    IngestRequest,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    PluginSkipped,
    load_plugin_folders,
    run_ingest,
)

INGEST_FOLDER = Path(__file__).resolve().parents[2] / "bridge" / "tik_bridge" / "plugins" / "maya"


def _key(node):
    return str(node).lstrip("|").split("|")[-1]


class FakeCmds:
    def __init__(self):
        self.calls: list[tuple[str, tuple, dict]] = []
        # name -> {"type", "parent", "referenced", "attrs": {attr: [value, locked]}}
        self.nodes: dict[str, dict] = {}
        self.namespaces: set[str] = set()
        self.current = ":"
        self.selection: list[str] = ["keepMe"]
        self.available = {"AbcImport", "gpuCache", "fbxmaya", "mayaUsdPlugin", "stlTranslator"}
        self.loaded: set[str] = set()
        self.undo_depth = 0
        self.fail_with: str = ""
        self.add_node("keepMe")

    # -- scene -------------------------------------------------------------
    def add_node(self, name, node_type="transform", parent=None, referenced=False):
        self.nodes[name] = {
            "type": node_type,
            "parent": parent,
            "referenced": referenced,
            "attrs": {},
            # As Maya: a reference node is created locked.
            "locked": node_type == "reference",
        }
        return name

    def _in_current(self, name):
        return name if self.current == ":" else "{}:{}".format(self.current.lstrip(":"), name)

    def _log(self, name, args, kwargs):
        self.calls.append((name, args, kwargs))

    def _calls(self, name):
        return [c for c in self.calls if c[0] == name]

    # -- plug-ins ------------------------------------------------------------
    def pluginInfo(self, name, query, loaded):  # noqa: N802
        return name in self.loaded

    def loadPlugin(self, name, quiet=False):  # noqa: N802
        self._log("loadPlugin", (name,), {})
        if name not in self.available:
            raise RuntimeError(f"Plug-in, {name!r}, was not found on MAYA_PLUG_IN_PATH.")
        self.loaded.add(name)

    # -- namespaces ------------------------------------------------------------
    def namespace(self, **kwargs):
        if "exists" in kwargs:
            return kwargs["exists"].lstrip(":") in self.namespaces
        if "addNamespace" in kwargs:
            assert kwargs.get("parent") == ":"
            self.namespaces.add(kwargs["addNamespace"])
            return kwargs["addNamespace"]
        if "setNamespace" in kwargs:
            target = kwargs["setNamespace"]
            assert target == ":" or target.lstrip(":") in self.namespaces, target
            self.current = target if target.startswith(":") else ":" + target
            return None
        raise AssertionError(kwargs)

    def namespaceInfo(self, currentNamespace, absoluteName):  # noqa: N802, N803
        return self.current

    def objExists(self, name):  # noqa: N802
        return _key(name) in self.nodes

    def undoInfo(self, **kwargs):  # noqa: N802
        if kwargs.get("openChunk"):
            self.undo_depth += 1
        elif kwargs.get("closeChunk"):
            self.undo_depth -= 1

    # -- selection ----------------------------------------------------------
    def selectMode(self, **kwargs):  # noqa: N802
        if kwargs.get("query"):
            return bool(kwargs.get("object"))
        return None

    def select(self, *args, **kwargs):
        if kwargs.get("clear"):
            self.selection = []
        else:
            self.selection = list(args[0]) if isinstance(args[0], list) else list(args)

    def ls(self, *args, **kwargs):
        if kwargs.get("selection"):
            return list(self.selection)
        if kwargs.get("assemblies"):
            return [
                "|" + n
                for n, d in self.nodes.items()
                if d["parent"] is None and d["type"] in ("transform",)
            ]
        if kwargs.get("type") == "reference":
            return [n for n, d in self.nodes.items() if d["type"] == "reference"]
        if args and str(args[0]).startswith("*."):
            attr = args[0][2:]
            return [n for n, d in self.nodes.items() if attr in d["attrs"]]
        raise AssertionError((args, kwargs))

    def referenceQuery(self, node, isNodeReferenced):  # noqa: N802, N803
        return self.nodes[_key(node)]["referenced"]

    def nodeType(self, node):  # noqa: N802
        return self.nodes[_key(node)]["type"]

    def listConnections(self, plug):  # noqa: N802
        return []

    # -- importers ------------------------------------------------------------
    def _bring(self, name, namespace=None):
        if self.fail_with:
            raise RuntimeError(self.fail_with)
        full = f"{namespace}:{name}" if namespace else self._in_current(name)
        self.add_node(full)
        self.add_node(full + "Shape", "mesh", parent=full)
        self.selection = [full]
        return full

    def file(self, *args, **kwargs):
        self._log("file", args, kwargs)
        stem = Path(args[0]).stem
        if kwargs.get("i"):
            if kwargs.get("namespace"):
                self.namespaces.add(kwargs["namespace"])
            self._bring(stem + "_geo", kwargs.get("namespace"))
            return args[0]
        if kwargs.get("reference"):
            if self.fail_with:
                raise RuntimeError(self.fail_with)
            ns = kwargs["namespace"]
            self.namespaces.add(ns)
            self.add_node(ns + "RN", "reference")
            self.add_node(ns + ":geo", referenced=True)
            self.selection = [ns + ":geo"]
            return args[0] + "{1}"
        raise AssertionError((args, kwargs))

    def AbcImport(self, path, **kwargs):  # noqa: N802
        self._log("AbcImport", (path,), kwargs)
        self._bring("abc_geo")

    def mayaUSDImport(self, **kwargs):  # noqa: N802
        self._log("mayaUSDImport", (), kwargs)
        self._bring("usd_geo")

    def createNode(self, node_type, name, parent=None):  # noqa: N802
        self._log("createNode", (node_type,), {"name": name, "parent": parent})
        full = self._in_current(name)
        self.add_node(full, node_type, parent=parent)
        self.selection = [full]
        return full

    def imagePlane(self, name, camera=None):  # noqa: N802
        self._log("imagePlane", (), {"name": name, "camera": camera})
        transform = self._in_current(name)
        self.add_node(transform, parent=camera)
        self.add_node(transform + "Shape", "imagePlane", parent=transform)
        self.selection = [transform]
        return [transform, transform + "Shape"]

    def expression(self, string):
        self._log("expression", (string,), {})

    # -- attributes ----------------------------------------------------------
    def getAttr(self, plug):  # noqa: N802
        node, attr = plug.rsplit(".", 1)
        return self.nodes[_key(node)]["attrs"][attr][0]

    def setAttr(self, plug, *value, **kwargs):  # noqa: N802
        self._log("setAttr", (plug, *value), kwargs)
        node, attr = plug.rsplit(".", 1)
        attrs = self.nodes[_key(node)]["attrs"]
        slot = attrs.setdefault(attr, [None, False])
        if "lock" in kwargs:
            slot[1] = kwargs["lock"]
            return
        if slot[1]:
            raise RuntimeError(f"{plug} is locked")
        slot[0] = value[0]

    def addAttr(self, node, longName, dataType):  # noqa: N802, N803
        if self.nodes[_key(node)].get("locked"):
            raise RuntimeError(f"'{node}' is locked so attributes may not be added to it.")
        self.nodes[_key(node)]["attrs"][longName] = [None, False]

    def lockNode(self, node, query=False, lock=None):  # noqa: N802
        if query:
            return [self.nodes[_key(node)].get("locked", False)]
        self.nodes[_key(node)]["locked"] = lock

    def attributeQuery(self, attr, node, exists):  # noqa: N802
        return attr in self.nodes[_key(node)]["attrs"]


class FakeMel:
    def __init__(self, cmds):
        self.cmds = cmds
        self.evals: list[str] = []

    def eval(self, text):
        self.evals.append(text)
        if text.startswith("FBXImport "):
            self.cmds._bring("fbx_geo")


class StampHandler:
    """The bits of a DCC handler an ingestor uses."""

    def __init__(self):
        self.stamps: dict[str, tuple[str, int]] = {}

    def write_input_stamp(self, node, publish_version_id, number):
        self.stamps[str(node)] = (publish_version_id, int(number))


@pytest.fixture
def maya(monkeypatch):
    cmds = FakeCmds()
    mel = FakeMel(cmds)
    package = types.ModuleType("maya")
    package.cmds = cmds
    package.mel = mel
    monkeypatch.setitem(sys.modules, "maya", package)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    monkeypatch.setitem(sys.modules, "maya.mel", mel)
    return cmds


@pytest.fixture
def registry(maya):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("maya"), "maya")
    ingest_errors = [e for e in found.errors if "ingest" in e.source]
    assert not ingest_errors, [e.message for e in ingest_errors]
    return found


@pytest.fixture
def handler():
    return StampHandler()


def _ingestor(registry, name):
    return registry.get("ingestor", name, "maya").plugin()


def _file(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"data")
    return path


def _request(path, role, mode="import", namespace="", **kwargs):
    return IngestRequest("pv-1", 3, role, Path(path), mode=mode, namespace=namespace, **kwargs)


def _ingest(registry, name, request, handler, category="", settings=None):
    context = PluginContext(dcc=handler, category=category)
    return run_ingest(_ingestor(registry, name), request, context, settings=settings)


EXPECTED = {
    "source": (("source",), (".ma", ".mb"), ("import", "reference")),
    "alembic": (("alembic",), (".abc",), ("import", "reference")),
    "fbx": (("fbx",), (".fbx",), ("import", "reference")),
    "usd": (("usd",), (".usd", ".usda", ".usdc"), ("import", "reference")),
    "stl": (("stl",), (".stl",), ("import",)),
    "image_plane": (
        ("image", "preview", "render", "snapshot"),
        (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".exr", ".tga"),
        ("import",),
    ),
}


# -- loading -----------------------------------------------------------------------


def test_every_ingestor_loads_as_a_tm5_plugin(registry):
    loaded = {i.name: i for i in registry.plugins("ingestor", "maya") if "ingest" in i.source}
    assert set(EXPECTED) <= set(loaded)
    for name, (roles, extensions, modes) in EXPECTED.items():
        info = loaded[name]
        assert info.dcc == "maya" and info.origin == "file"
        assert Path(info.source).parent.name == "ingest"
        assert Path(info.source).stem == name
        cls = info.plugin
        assert not hasattr(cls, "tm4_class"), "built-ins are plugin API v1, not adapted TM4"
        assert (cls.roles, cls.extensions, cls.modes) == (roles, extensions, modes)
        assert cls.label


def test_builtin_folder_needs_maya(monkeypatch):
    monkeypatch.setitem(sys.modules, "maya", None)
    monkeypatch.setitem(sys.modules, "maya.cmds", None)
    assert builtin_folders("maya") == []


@pytest.mark.parametrize(
    ("name", "role", "path", "mode", "accepted"),
    [
        ("source", "source", "a.ma", "reference", True),
        ("source", "source", "a.MB", "import", True),
        # A Trigger rig (role "rig") is a Maya scene: reference or import it (TM4 did).
        ("source", "rig", "a.mb", "reference", True),
        ("source", "rig", "a.mb", "import", True),
        ("source", "alembic", "a.ma", "import", True),
        ("source", "source", "a.abc", "import", False),
        ("alembic", "alembic", "a.abc", "reference", True),
        ("fbx", "fbx", "a.fbx", "reference", True),
        ("usd", "usd", "a.usdc", "import", True),
        ("usd", "usd", "a.fbx", "import", False),
        ("stl", "stl", "a.stl", "import", True),
        ("stl", "stl", "a.stl", "reference", False),
        ("image_plane", "preview", "a.png", "import", True),
        ("image_plane", "render", "plate.####.exr", "import", True),
        ("image_plane", "image", "a.png", "reference", False),
        ("image_plane", "image", "a.mov", "import", False),
    ],
)
def test_accepts(registry, name, role, path, mode, accepted):
    assert _ingestor(registry, name).accepts(role, path, mode) is accepted


def test_settings_carry_tm4_category_defaults(registry):
    alembic = _ingestor(registry, "alembic").default_settings()
    assert alembic["fit_time_range"] is False
    assert alembic["Model"] == {"fit_time_range": False, "set_to_start_frame": False}
    for category in ("Animation", "Fx", "Layout", "Lighting"):
        assert alembic[category] == {"fit_time_range": True, "set_to_start_frame": True}
    fbx = _ingestor(registry, "fbx").default_settings()
    assert (fbx["merge_mode"], fbx["animation"]) == ("merge", True)
    assert fbx["Model"] == {"merge_mode": "add", "animation": False}
    usd = _ingestor(registry, "usd").default_settings()
    assert usd["Model"] == {"read_anim_data": False, "use_as_animation_cache": False}
    assert usd["Animation"] == {"read_anim_data": True, "use_as_animation_cache": True}
    plane = _ingestor(registry, "image_plane").default_settings()
    assert plane == {"width": 12.0, "camera": ""}


# -- source --------------------------------------------------------------------------


def test_source_import_lands_in_a_namespace_and_stamps_the_top_nodes(
    registry, maya, handler, tmp_path
):
    path = _file(tmp_path, "hero_v003.ma")
    stamp = _ingest(registry, "source", _request(path, "source"), handler)
    assert (stamp.publish_version_id, stamp.number) == ("pv-1", 3)
    (call,) = maya._calls("file")
    assert call[2]["i"] is True and call[2]["type"] == "mayaAscii"
    assert call[2]["namespace"] == "hero_v003"
    assert handler.stamps == {"|hero_v003:hero_v003_geo": ("pv-1", 3)}
    # Selection and current namespace are left as they were; the undo chunk is closed.
    assert maya.selection == ["keepMe"]
    assert maya.current == ":"
    assert maya.undo_depth == 0


def test_source_namespace_is_unique(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "hero.mb")
    maya.namespaces.add("char")
    maya.add_node("char1")  # a node of that name blocks the namespace too
    _ingest(registry, "source", _request(path, "source", namespace="char"), handler)
    _ingest(registry, "source", _request(path, "source", namespace="char"), handler)
    used = [c[2]["namespace"] for c in maya._calls("file")]
    assert used == ["char2", "char3"]
    assert maya._calls("file")[0][2]["type"] == "mayaBinary"


def test_source_reference_stamps_the_reference_node(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "rig_v002.ma")
    _ingest(registry, "source", _request(path, "source", mode="reference"), handler)
    (call,) = maya._calls("file")
    assert call[2]["reference"] is True and call[2]["namespace"] == "rig_v002"
    assert call[2]["mergeNamespacesOnClash"] is False
    assert handler.stamps == {"rig_v002RN": ("pv-1", 3)}
    assert maya.selection == ["keepMe"]


def test_stamp_falls_back_to_the_maya_handler(registry, maya, tmp_path):
    path = _file(tmp_path, "rig.ma")
    run_ingest(_ingestor(registry, "source"), _request(path, "source", mode="reference"))
    assert maya.nodes["rigRN"]["attrs"]["tikPublishVersionId"] == ["pv-1", True]
    assert maya.nodes["rigRN"]["attrs"]["tikPublishVersionNumber"] == ["3", True]
    assert maya.nodes["rigRN"]["locked"] is True  # locked again, as Maya made it
    # The handler reads back what the fallback wrote.
    assert list(MayaHandler().iter_input_stamps()) == [("pv-1", 3, "rigRN")]


def test_missing_file_is_an_artist_failure(registry, maya, handler, tmp_path):
    with pytest.raises(PluginFailure, match="cannot find gone.ma"):
        _ingest(registry, "source", _request(tmp_path / "gone.ma", "source"), handler)
    assert handler.stamps == {}


def test_maya_error_is_an_artist_failure_and_cleans_up(registry, maya, handler, tmp_path):
    maya.fail_with = "File read failed"
    path = _file(tmp_path, "broken.ma")
    with pytest.raises(PluginFailure, match="could not bring in broken.ma: File read failed"):
        _ingest(registry, "source", _request(path, "source"), handler)
    assert maya.selection == ["keepMe"] and maya.undo_depth == 0
    assert handler.stamps == {}


# -- alembic ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("category", "animated"),
    [("Model", False), ("Animation", True), ("fx", True), ("Rig", False), ("", False)],
)
def test_alembic_import_follows_the_category(registry, maya, handler, tmp_path, category, animated):
    path = _file(tmp_path, "shot_cache.abc")
    _ingest(registry, "alembic", _request(path, "alembic"), handler, category=category)
    (call,) = maya._calls("AbcImport")
    assert call[2] == {
        "mode": "import",
        "fitTimeRange": animated,
        "setToStartFrame": animated,
    }
    assert handler.stamps == {"|shot_cache:abc_geo": ("pv-1", 3)}
    assert maya.current == ":"


def test_alembic_studio_override(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "a.abc")
    _ingest(
        registry,
        "alembic",
        _request(path, "alembic"),
        handler,
        category="Model",
        settings={"Model": {"fit_time_range": True}},
    )
    (call,) = maya._calls("AbcImport")
    assert call[2]["fitTimeRange"] is True and call[2]["setToStartFrame"] is False


def test_alembic_reference_makes_a_gpu_cache(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "crowd.abc")
    _ingest(registry, "alembic", _request(path, "alembic", mode="reference"), handler)
    types_made = [c[1][0] for c in maya._calls("createNode")]
    assert types_made == ["transform", "gpuCache"]
    # Maya takes forward slashes on every platform.
    assert maya.nodes["crowd:crowdCacheShape"]["attrs"]["cacheFileName"][0] == path.as_posix()
    assert maya.nodes["crowd:crowdCacheShape"]["parent"] == "crowd:crowd"
    assert handler.stamps == {"|crowd:crowd": ("pv-1", 3)}
    assert "AbcImport" not in maya.loaded and "gpuCache" in maya.loaded
    assert maya.selection == ["keepMe"]


@pytest.mark.parametrize(
    ("name", "role", "file_name", "mode", "plugin"),
    [
        ("alembic", "alembic", "a.abc", "import", "AbcImport"),
        ("alembic", "alembic", "a.abc", "reference", "gpuCache"),
        ("fbx", "fbx", "a.fbx", "import", "fbxmaya"),
        ("usd", "usd", "a.usd", "reference", "mayaUsdPlugin"),
        ("stl", "stl", "a.stl", "import", "stlTranslator"),
    ],
)
def test_missing_maya_plugin_skips(
    registry, maya, handler, tmp_path, name, role, file_name, mode, plugin
):
    maya.available.discard(plugin)
    path = _file(tmp_path, file_name)
    with pytest.raises(PluginSkipped, match=plugin):
        _ingest(registry, name, _request(path, role, mode=mode), handler)
    assert handler.stamps == {}
    assert maya._calls("file") == [] and maya.namespaces == set()


# -- fbx ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("category", "merge_mode", "animation"),
    [("Model", "add", "false"), ("Animation", "merge", "true"), ("Rig", "merge", "true")],
)
def test_fbx_import_sets_options_per_category(
    registry, maya, handler, tmp_path, category, merge_mode, animation
):
    path = _file(tmp_path, "prop.fbx")
    mel = sys.modules["maya.mel"]
    _ingest(registry, "fbx", _request(path, "fbx"), handler, category=category)
    assert mel.evals[0] == "FBXResetImport"
    assert f"FBXImportMode -v {merge_mode}" in mel.evals
    assert f"FBXProperty Import|IncludeGrp|Animation -v {animation}" in mel.evals
    assert "FBXProperty Import|AdvOptGrp|UI|ShowWarningsManager -v false" in mel.evals
    assert mel.evals[-1] == 'FBXImport -f "{}" -t -1'.format(str(path).replace("\\", "/"))
    assert handler.stamps == {"|prop:fbx_geo": ("pv-1", 3)}
    assert maya.current == ":"


def test_fbx_reference(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "prop.fbx")
    _ingest(registry, "fbx", _request(path, "fbx", mode="reference", namespace="p"), handler)
    (call,) = maya._calls("file")
    assert call[2]["type"] == "FBX" and call[2]["namespace"] == "p"
    assert handler.stamps == {"pRN": ("pv-1", 3)}


# -- usd ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("category", "anim", "cache"),
    [("Model", False, False), ("LookDev", False, False), ("Layout", True, True), ("", True, False)],
)
def test_usd_import_follows_the_category(registry, maya, handler, tmp_path, category, anim, cache):
    path = _file(tmp_path, "set.usda")
    _ingest(registry, "usd", _request(path, "usd"), handler, category=category)
    (call,) = maya._calls("mayaUSDImport")
    assert call[2] == {
        "file": str(path).replace("\\", "/"),
        "primPath": "/",
        "readAnimData": anim,
        "useAsAnimationCache": cache,
    }
    assert handler.stamps == {"|set:usd_geo": ("pv-1", 3)}


def test_usd_reference(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "set.usd")
    _ingest(registry, "usd", _request(path, "usd", mode="reference"), handler)
    assert handler.stamps == {"setRN": ("pv-1", 3)}


# -- stl ---------------------------------------------------------------------------------


def test_stl_import(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "part.stl")
    _ingest(registry, "stl", _request(path, "stl"), handler)
    (call,) = maya._calls("file")
    assert call[2]["type"] == "STLImport" and call[2]["namespace"] == "part"
    assert handler.stamps == {"|part:part_geo": ("pv-1", 3)}


def test_stl_cannot_reference(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "part.stl")
    with pytest.raises(PluginFailure, match="cannot reference"):
        _ingest(registry, "stl", _request(path, "stl", mode="reference"), handler)


# -- image plane -----------------------------------------------------------------------------


def _attrs(maya, node):
    return {k: v[0] for k, v in maya.nodes[node]["attrs"].items()}


def test_image_plane_single_still_has_no_frame_extension(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "ref_board.png")
    _ingest(registry, "image_plane", _request(path, "image"), handler)
    attrs = _attrs(maya, "ref_board:ref_boardShape")
    assert attrs["imageName"] == str(path).replace("\\", "/")
    assert attrs["useFrameExtension"] is False
    assert attrs["width"] == 12.0
    assert maya._calls("expression") == []
    assert handler.stamps == {"ref_board:ref_board": ("pv-1", 3)}
    assert maya.selection == ["keepMe"] and maya.current == ":"


def test_image_plane_sequence_from_a_pattern(registry, maya, handler, tmp_path):
    for frame in (1003, 1001, 1002):
        _file(tmp_path, f"plate.{frame:04d}.exr")
    pattern = tmp_path / "plate.####.exr"
    _ingest(
        registry,
        "image_plane",
        _request(pattern, "render", sequential=True),
        handler,
        settings={"width": 20.0},
    )
    attrs = _attrs(maya, "plate:plateShape")
    assert attrs["imageName"] == str(tmp_path / "plate.1001.exr").replace("\\", "/")
    assert attrs["useFrameExtension"] is True and attrs["width"] == 20.0
    (expression,) = maya._calls("expression")
    assert expression[1][0] == "plate:plateShape.frameExtension = frame;"


def test_image_plane_on_a_camera(registry, maya, handler, tmp_path):
    maya.add_node("shotCam")
    path = _file(tmp_path, "bg.jpg")
    _ingest(
        registry,
        "image_plane",
        _request(path, "image"),
        handler,
        settings={"camera": "shotCam"},
    )
    (call,) = maya._calls("imagePlane")
    assert call[2]["camera"] == "shotCam"
    with pytest.raises(PluginFailure, match="cannot find the camera nope"):
        _ingest(
            registry, "image_plane", _request(path, "image"), handler, settings={"camera": "nope"}
        )


def test_image_plane_missing_frames(registry, maya, handler, tmp_path):
    with pytest.raises(PluginFailure, match="cannot find plate.%04d.exr"):
        _ingest(
            registry,
            "image_plane",
            _request(tmp_path / "plate.%04d.exr", "render", sequential=True),
            handler,
        )


def test_image_plane_helpers(maya, tmp_path):
    sys.path.insert(0, str(INGEST_FOLDER / "ingest"))
    try:
        import image_plane
    finally:
        sys.path.remove(str(INGEST_FOLDER / "ingest"))
        sys.modules.pop("image_plane", None)
    for frame in (12, 9, 10):
        _file(tmp_path, f"s_{frame}.png")
    assert image_plane.first_frame(str(tmp_path / "s_%d.png")) == str(tmp_path / "s_9.png")
    assert image_plane.first_frame(str(tmp_path / "s_@.png")) == str(tmp_path / "s_9.png")
    assert image_plane.first_frame(str(tmp_path / "none.####.png")) is None
    assert image_plane.plane_name("/x/plate.1001.exr") == "plate"
    assert image_plane.plane_name("/x/plate.####.exr") == "plate"
    assert image_plane.plane_name("/x/hero_v003.png") == "hero_v003"
    assert image_plane.plane_name("/x/9 lives.png") == "_9_lives"


def test_image_plane_first_frame_does_not_stat_every_frame(maya, tmp_path, monkeypatch):
    sys.path.insert(0, str(INGEST_FOLDER / "ingest"))
    try:
        import image_plane
    finally:
        sys.path.remove(str(INGEST_FOLDER / "ingest"))
        sys.modules.pop("image_plane", None)
    for frame in range(1001, 1051):
        _file(tmp_path, f"plate.{frame:04d}.png")
    (tmp_path / "plate.0999.png").mkdir()  # matches the pattern but is not a frame
    if sys.platform != "win32":
        (tmp_path / "plate.0998.png").symlink_to(tmp_path / "missing.png")  # dangling
        (tmp_path / "plate.1000.png").symlink_to(tmp_path / "plate.1050.png")
    stats = []
    isfile = image_plane.os.path.isfile
    monkeypatch.setattr(image_plane.os.path, "isfile", lambda p: stats.append(p) or isfile(p))
    first = "plate.1000.png" if sys.platform != "win32" else "plate.1001.png"
    assert image_plane.first_frame(str(tmp_path / "plate.####.png")) == str(tmp_path / first)
    assert len(stats) <= 1  # the pattern itself, not one per frame on the NAS


def test_image_plane_takes_the_recorded_colorspace(registry, maya, handler, tmp_path):
    path = _file(tmp_path, "plate.1001.exr")
    frames = {"first": 1001, "last": 1001, "padding": 4, "pattern": "plate.####.exr"}
    request = _request(path, "render", sequential=True, frames=frames, colorspace="ACEScg")
    _ingest(registry, "image_plane", request, handler)
    assert _attrs(maya, "plate:plateShape")["colorSpace"] == "ACEScg"
