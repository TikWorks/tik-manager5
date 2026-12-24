"""Tik Manager's built-in Maya extractors against a fake ``maya`` package.

The fake writes a small file wherever Maya would write an export, so the runner's checks
(written, inside the publish version folder) run for real. Real-scene tests live in
``tests/mayapy/test_maya_extracts.py``.
"""

from __future__ import annotations

import re
import shlex
import sys
import types
from pathlib import Path

import pytest

from tik_bridge.plugins import builtin_folders
from tik_manager5.plugins import (
    PluginContext,
    PluginRegistry,
    PluginSkipped,
    PublishRunner,
    load_plugin_folders,
)
from tik_manager5.plugins.runner import extract_with

EXTRACT_DIR = (
    Path(__file__).resolve().parents[2] / "bridge" / "tik_bridge" / "plugins" / "maya" / "extract"
)

EXPECTED = {
    # name: (role, extensions, top-level setting keys)
    "source": ("source", (".mb",), set()),
    "alembic": ("alembic", (".abc",), {"Animation", "Fx", "Layout", "Lighting"}),
    "fbx": ("fbx", (".fbx",), {"Animation", "Layout", "Fx", "Lighting"}),
    "usd": ("usd", (".usd",), {"Animation", "Layout", "Fx", "Lighting"}),
    "stl": ("stl", (".stl",), set()),
    "preview": (
        "preview",
        (".jpg", ".png", ".iff", ".tga"),
        {
            "cameras",
            "start_frame",
            "end_frame",
            "resolution",
            "file_format",
            "display_huds",
            "convert",
        },
    ),
}


class FakeCmds:
    def __init__(self):
        self.calls: list[tuple[str, tuple, dict]] = []
        self.scene = "/work/hero_v003.ma"
        self.scene_type = "mayaAscii"
        self.modified = True
        self.batch = False
        self.time = 1042.0
        self.ranges = {
            "animationStartTime": 1.0,
            "minTime": 1001.0,
            "maxTime": 1100.0,
            "animationEndTime": 1120.0,
        }
        self.available_plugins = {"AbcExport", "fbxmaya", "mayaUsdPlugin", "stlTranslator"}
        self.loaded_plugins: set[str] = set()
        self.selection: list[str] = ["|keep_me"]
        self.attrs: dict[str, object] = {"|shot|renderCam.displayResolution": True}
        self.huds = {"HUDCurrentFrame": False, "HUDFrameRate": True}
        # shape -> (parent transform, intermediate)
        self.meshes = {
            "|geo|bodyShape": ("|geo|body", False),
            "|geo|bodyShapeOrig": ("|geo|body", True),
            "|props|body|bodyShape": ("|props|body", False),
        }
        # camera shape -> (transform, startup)
        self.cameras = {
            "|persp|perspShape": ("|persp", True),
            "|top|topShape": ("|top", True),
            "|shot|renderCam|renderCamShape": ("|shot|renderCam", False),
        }
        self.windows: set[str] = set()
        self.panels: set[str] = set()

    def _log(self, name, args=(), kwargs=None):
        self.calls.append((name, args, kwargs or {}))

    def named(self, name):
        return [c for c in self.calls if c[0] == name]

    # -- plugins -------------------------------------------------------------
    def pluginInfo(self, name, query=False, loaded=False):  # noqa: N802
        return name in self.loaded_plugins

    def loadPlugin(self, name, quiet=False):  # noqa: N802
        if name not in self.available_plugins:
            raise RuntimeError(f"Plug-in, {name}, was not found on MAYA_PLUG_IN_PATH.")
        self.loaded_plugins.add(name)

    # -- time ----------------------------------------------------------------
    def playbackOptions(self, **kwargs):  # noqa: N802
        if kwargs.pop("query", False):
            (key,) = kwargs
            return self.ranges[key]
        self._log("playbackOptions", (), kwargs)
        self.ranges.update(kwargs)

    def currentTime(self, *args, **kwargs):  # noqa: N802
        if kwargs.get("query"):
            return self.time
        self._log("currentTime", args, kwargs)
        self.time = args[0]

    def about(self, **kwargs):
        if kwargs.get("batch"):
            return self.batch
        raise AssertionError(kwargs)

    # -- exporters ---------------------------------------------------------------
    def AbcExport(self, j):  # noqa: N802
        self._log("AbcExport", (), {"j": j})
        tokens = shlex.split(j)
        Path(tokens[tokens.index("-file") + 1]).write_bytes(b"abc")
        self.modified = True  # Maya's AbcExport marks the scene modified

    def mayaUSDExport(self, **kwargs):  # noqa: N802
        self._log("mayaUSDExport", (), kwargs)
        Path(kwargs["file"]).write_text("#usda 1.0")

    def file(self, *args, **kwargs):
        self._log("file", args, kwargs)
        if kwargs.get("query"):
            if kwargs.get("sceneName"):
                return self.scene
            if kwargs.get("modified"):
                return self.modified
            if kwargs.get("type"):
                return [self.scene_type]
            raise AssertionError(kwargs)
        if "rename" in kwargs:
            self.scene = kwargs["rename"]
            return self.scene
        if kwargs.get("save"):
            Path(self.scene).write_text("//Maya " + kwargs["type"])
            self.scene_type = kwargs["type"]
            self.modified = False
            return self.scene
        if kwargs.get("exportAll"):
            Path(args[0]).write_text("//Maya export " + kwargs["type"])
            return args[0]
        if kwargs.get("exportSelected"):
            assert kwargs["type"] == "STLExport"
            Path(args[0]).write_text("solid " + ",".join(self.selection))
            return args[0]
        if "modified" in kwargs:
            self.modified = kwargs["modified"]
            return None
        if "type" in kwargs:
            self.scene_type = kwargs["type"]
            return None
        raise AssertionError(f"unexpected file call {args} {kwargs}")

    # -- scene -------------------------------------------------------------------
    def ls(self, *args, **kwargs):
        if kwargs.get("selection"):
            return list(self.selection)
        if kwargs.get("type") == "mesh":
            if kwargs.get("noIntermediate"):
                return [m for m, (_, middle) in self.meshes.items() if not middle]
            return list(self.meshes)
        if kwargs.get("type") == "camera":
            return list(self.cameras)
        raise AssertionError((args, kwargs))

    def listRelatives(self, node, **kwargs):  # noqa: N802
        assert kwargs.get("parent")
        if node in self.meshes:
            return [self.meshes[node][0]]
        return [self.cameras[node][0]]

    def getAttr(self, plug):  # noqa: N802
        node, attr = plug.split(".")
        if attr == "intermediateObject":
            return self.meshes[node][1]
        return self.attrs.get(plug, False)

    def setAttr(self, plug, value):  # noqa: N802
        self._log("setAttr", (plug, value))
        self.attrs[plug] = value

    def headsUpDisplay(  # noqa: N802
        self,
        name=None,
        exists=False,
        query=False,
        edit=False,
        remove=False,
        nextFreeBlock=None,  # noqa: N803
        visible=True,
        **kwargs,
    ):
        if nextFreeBlock is not None:
            return 3
        if exists:
            return name in self.huds
        if remove:
            del self.huds[name]
            return None
        if not query and not edit:
            if name in self.huds:
                raise RuntimeError(f"HUD {name} exists")
            self._log("newHud", (name,), kwargs)
            self.huds[name] = visible
            return 1
        if query:
            return self.huds[name]
        self._log("headsUpDisplay", (name,), {"visible": visible})
        self.huds[name] = visible

    def objExists(self, node):  # noqa: N802
        return node in {t for t, _ in self.cameras.values()} or node in self.selection

    def camera(self, shape, query=False, startupCamera=False):
        return self.cameras[shape][1]

    def select(self, *args, **kwargs):
        if kwargs.get("clear"):
            self.selection = []
        else:
            nodes = args[0]
            self.selection = list(nodes) if isinstance(nodes, list) else [nodes]

    def selectMode(self, **kwargs):  # noqa: N802
        if kwargs.get("query"):
            return bool(kwargs.get("object"))
        return None

    # -- ui ----------------------------------------------------------------------
    def window(self, *args, **kwargs):
        if kwargs.get("exists"):
            return args[0] in self.windows
        self.windows.add("tikPreviewWindow")
        return "tikPreviewWindow"

    def paneLayout(self, *args, **kwargs):  # noqa: N802
        return "paneLayout1"

    def modelPanel(self, *args, **kwargs):  # noqa: N802
        if kwargs.get("exists"):
            return args[0] in self.panels
        self.panels.add("modelPanel9")
        self._log("modelPanel", args, kwargs)
        return "modelPanel9"

    def modelEditor(self, *args, **kwargs):  # noqa: N802
        self._log("modelEditor", args, kwargs)

    def showWindow(self, window):  # noqa: N802
        pass

    def deleteUI(self, name, **kwargs):  # noqa: N802
        self._log("deleteUI", (name,), kwargs)
        self.windows.discard(name)
        self.panels.discard(name)

    def playblast(self, **kwargs):
        self._log("playblast", (), kwargs)
        assert kwargs["editorPanelName"] in self.panels
        assert self.selection == []
        for frame in range(int(kwargs["startTime"]), int(kwargs["endTime"]) + 1):
            Path(f"{kwargs['filename']}.{frame:04d}.{kwargs['compression']}").write_bytes(b"img")
        self.time = kwargs["endTime"]  # playblast leaves the time moved here


class FakeMel:
    def __init__(self):
        self.evals: list[str] = []
        self.fail_export = False

    def eval(self, text):
        self.evals.append(text)
        if text == "currentTimeUnitToFPS":
            return 24.0
        if text.startswith("FBXExport"):
            if self.fail_export:
                raise RuntimeError("FBX export failed: disk full")
            path = re.search(r'-f "([^"]+)"', text).group(1)
            Path(path).write_bytes(b"fbx")
        return None


@pytest.fixture
def maya(monkeypatch):
    cmds, mel = FakeCmds(), FakeMel()
    package = types.ModuleType("maya")
    package.cmds = cmds
    package.mel = mel
    monkeypatch.setitem(sys.modules, "maya", package)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    monkeypatch.setitem(sys.modules, "maya.mel", mel)
    return cmds, mel


@pytest.fixture
def registry(maya):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("maya"), "maya")
    assert not found.errors, [e.message for e in found.errors]
    return found


def make(registry, name, tmp_path, **fields):
    """``(plugin, context, output_dir)`` with the plugin's default settings, as the runner.
    Previews are not converted to mp4 unless the test asks (``preview=...``)."""
    plugin = registry.get("extractor", name, "maya").plugin()
    fields.setdefault("preview", {"post_conversion": False})
    settings = fields.pop("settings", None)
    fields.setdefault("name", "hero")
    context = PluginContext(**fields).with_settings(settings or plugin.default_settings())
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return plugin, context, out


# -- loading -------------------------------------------------------------------------


def test_every_extractor_loads_from_the_builtin_folder(registry):
    names = {i.name for i in registry.plugins("extractor", "maya")}
    assert set(EXPECTED) <= names
    for name, (role, extensions, keys) in EXPECTED.items():
        info = registry.get("extractor", name, "maya")
        plugin = info.plugin
        assert info.scope == "builtin"
        assert plugin.name == name == Path(plugin.source_path()).stem
        assert plugin.dcc == "maya"
        assert plugin.role == role
        assert plugin.extensions == extensions
        assert plugin.label
        assert plugin.uses_publish_version is False
        assert set(plugin().settings_schema()) == keys


def test_extract_files_import_without_maya(monkeypatch):
    monkeypatch.setitem(sys.modules, "maya", None)  # ``import maya`` raises ImportError
    assert builtin_folders("maya") == []
    found = PluginRegistry()
    found.load_directory(EXTRACT_DIR, scope="builtin")
    assert not found.errors, [e.message for e in found.errors]
    alembic = found.get("extractor", "alembic").plugin()
    # Outside Maya the frame range is left to the timeline at extract time.
    assert alembic.default_settings()["Animation"] == {
        "start_frame": None,
        "end_frame": None,
        "sub_steps": 1,
    }
    assert found.get("extractor", "preview").plugin().default_settings()["cameras"] == []


def test_defaults_follow_the_timeline_like_tm4(registry, maya):
    cmds, _ = maya
    for name in ("alembic", "fbx", "usd"):
        defaults = registry.get("extractor", name, "maya").plugin().default_settings()
        for group in defaults.values():
            assert (group["start_frame"], group["end_frame"]) == (1.0, 1120.0)
    preview = registry.get("extractor", "preview", "maya").plugin().default_settings()
    assert preview["cameras"] == ["|shot|renderCam"]
    assert (preview["start_frame"], preview["end_frame"]) == (1.0, 1120.0)
    assert preview["resolution"] == [1920, 1080]
    assert preview["file_format"] == "jpg"
    fbx = registry.get("extractor", "fbx", "maya").plugin().default_settings()
    assert fbx["Animation"]["bake_animation"] is False
    assert fbx["Fx"]["geometry_cache_set"] == " "
    cmds.ranges["animationStartTime"] = 990.0
    assert registry.get("extractor", "alembic", "maya").plugin().default_settings()["Fx"][
        "start_frame"
    ] == (990.0)


# -- alembic -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        ("Model", "-frameRange 1042 1042 -uvWrite"),
        ("Rig", "-frameRange 1042 1042 -uvWrite"),
        ("Temp", "-frameRange 1042 1042 -uvWrite"),
        ("", "-frameRange 1042 1042 -uvWrite"),
        ("Animation", "-frameRange 1 1120 -step 1 -uvWrite"),
        ("Fx", "-frameRange 1 1120 -step 1 -uvWrite"),
        ("Layout", "-frameRange 1 1120 -step 1 -uvWrite"),
        ("Lighting", "-frameRange 1 1120 -step 1 -uvWrite"),
    ],
)
def test_alembic_frame_range_per_category(registry, maya, tmp_path, category, expected):
    cmds, _ = maya
    plugin, context, out = make(registry, "alembic", tmp_path, category=category)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    (element,) = outcome.elements
    assert element.role == "alembic"
    assert element.path == out / "hero.abc"
    assert element.path.read_bytes() == b"abc"
    (call,) = cmds.named("AbcExport")
    job = call[2]["j"]
    assert job.startswith(expected)
    assert "-dataFormat ogawa" in job
    assert job.endswith(f'-file "{(out / "hero.abc").as_posix()}"')


def test_alembic_sub_steps_and_metadata(registry, maya, tmp_path):
    cmds, _ = maya
    plugin = registry.get("extractor", "alembic", "maya").plugin()
    settings = plugin.default_settings()
    settings["Animation"]["sub_steps"] = 4
    settings["Animation"]["end_frame"] = 1050  # the artist's choice beats metadata
    plugin, context, out = make(
        registry,
        "alembic",
        tmp_path,
        category="Animation",
        settings=settings,
        metadata={"start_frame": 1001, "end_frame": 1100},
    )
    assert extract_with(plugin, out, context).state == "ok"
    assert cmds.named("AbcExport")[0][2]["j"].startswith("-frameRange 1001 1050 -step 0.25 ")


def test_alembic_puts_time_back(registry, maya, tmp_path):
    cmds, _ = maya

    def moving_export(j):
        cmds.time = 5.0
        cmds.ranges["minTime"] = 5.0
        FakeCmds.AbcExport(cmds, j)

    cmds.AbcExport = moving_export
    plugin, context, out = make(registry, "alembic", tmp_path, category="Animation")
    assert extract_with(plugin, out, context).state == "ok"
    assert cmds.time == 1042.0
    assert cmds.ranges["minTime"] == 1001.0


@pytest.mark.parametrize("was_modified", [False, True])
def test_alembic_keeps_the_modified_flag(registry, maya, tmp_path, was_modified):
    """AbcExport dirties the scene; publishing a saved work version must leave it saved."""
    cmds, _ = maya
    cmds.modified = was_modified
    plugin, context, out = make(registry, "alembic", tmp_path)
    assert extract_with(plugin, out, context).state == "ok"
    assert cmds.modified is was_modified


@pytest.mark.parametrize(
    ("group_values", "message"),
    [
        ({"start_frame": 1100, "end_frame": 1001}, "after the end frame"),
        ({"sub_steps": 0}, "Sub Steps must be 1 or more"),
    ],
)
def test_alembic_bad_settings_fail_clearly(registry, maya, tmp_path, group_values, message):
    cmds, _ = maya
    plugin = registry.get("extractor", "alembic", "maya").plugin()
    settings = plugin.default_settings()
    settings["Fx"].update(group_values)
    plugin, context, out = make(registry, "alembic", tmp_path, category="Fx", settings=settings)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "failed"
    assert message in outcome.message
    assert not cmds.named("AbcExport")


@pytest.mark.parametrize(
    ("name", "maya_plugin"),
    [
        ("alembic", "AbcExport"),
        ("fbx", "fbxmaya"),
        ("usd", "mayaUsdPlugin"),
        ("stl", "stlTranslator"),
    ],
)
def test_missing_maya_plugin_skips(registry, maya, tmp_path, name, maya_plugin):
    cmds, _ = maya
    cmds.available_plugins.discard(maya_plugin)
    plugin, context, out = make(registry, name, tmp_path, category="Animation")
    with pytest.raises(PluginSkipped, match=maya_plugin):
        plugin.extract(out, context)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "skipped"
    assert maya_plugin in outcome.message
    assert list(out.iterdir()) == []


def test_loaded_maya_plugin_is_not_reloaded(registry, maya, tmp_path):
    cmds, _ = maya
    cmds.loaded_plugins.add("AbcExport")
    cmds.available_plugins.clear()
    plugin, context, out = make(registry, "alembic", tmp_path)
    assert extract_with(plugin, out, context).state == "ok"


def test_publish_version_in_name_only_when_used(registry, maya, tmp_path):
    from tik_bridge.plugins import _frames
    from tik_bridge.plugins.maya import _extract

    plugin, context, out = make(registry, "alembic", tmp_path, publish_version=3)
    assert _extract.output_file(plugin, out, context, ".abc").name == "hero.abc"
    plugin.uses_publish_version = True
    assert _extract.output_file(plugin, out, context, ".abc").name == "hero_v003.abc"
    nameless = PluginContext()
    assert _frames.base_name(plugin, nameless) == "alembic"


# -- fbx -----------------------------------------------------------------------------


def _fbx_props(mel):
    props = {}
    for line in mel.evals:
        if line.startswith("FBXProperty "):
            _, path, _, value = line.rstrip(";").split(" ", 3)
            props[path.rsplit("|", 1)[-1]] = value
    return props


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        ("Model", {"Animation": "false", "Skins": "false", "Shape": "false", "Camera": "false"}),
        ("Rig", {"Animation": "false", "Skins": "true", "Shape": "true", "Light": "false"}),
        ("Animation", {"Animation": "true", "BakeComplexAnimation": "false", "Audio": "true"}),
        (
            "Layout",
            {"Animation": "true", "Camera": "true", "Light": "true", "BakeFrameEnd": "1120"},
        ),
        ("Lighting", {"Camera": "true", "BakeComplexAnimation": "false", "BakeFrameStep": "1"}),
        (
            "Fx",
            {"BakeComplexAnimation": "true", "ResampleAnimationCurves": "true", "Audio": "false"},
        ),
        ("Temp", {"Animation": "true", "BakeFrameStart": "0", "BakeFrameEnd": "200"}),
    ],
)
def test_fbx_options_per_category(registry, maya, tmp_path, category, expected):
    _, mel = maya
    plugin, context, out = make(registry, "fbx", tmp_path, category=category)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    assert outcome.elements[0].path == out / "hero.fbx"
    props = _fbx_props(mel)
    for key, value in expected.items():
        assert props[key] == value, key
    assert "None" not in "".join(mel.evals)
    # The artist's own FBX options come back after the export.
    assert mel.evals[0] == "FBXPushSettings;"
    assert mel.evals[1] == "FBXResetExport;"
    assert mel.evals[-2] == f'FBXExport -f "{(out / "hero.fbx").as_posix()}";'
    assert mel.evals[-1] == "FBXPopSettings;"


def test_fbx_animation_settings_reach_the_exporter(registry, maya, tmp_path):
    _, mel = maya
    plugin = registry.get("extractor", "fbx", "maya").plugin()
    settings = plugin.default_settings()
    settings["Animation"].update(
        bake_animation=True, start_frame=1001, end_frame=1010, bake_step=2, animation_only=True
    )
    plugin, context, out = make(registry, "fbx", tmp_path, category="Animation", settings=settings)
    assert extract_with(plugin, out, context).state == "ok"
    props = _fbx_props(mel)
    assert props["BakeComplexAnimation"] == "true"
    assert (props["BakeFrameStart"], props["BakeFrameEnd"], props["BakeFrameStep"]) == (
        "1001",
        "1010",
        "2",
    )
    assert props["AnimationOnly"] == "true"
    assert props["SelectionSetNameAsPointCache"] == '" "'


def test_fbx_failure_still_pops_settings(registry, maya, tmp_path):
    _, mel = maya
    mel.fail_export = True
    plugin, context, out = make(registry, "fbx", tmp_path, category="Model")
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "failed"
    assert "FBX export failed" in outcome.message
    assert "disk full" in outcome.message
    assert mel.evals[-1] == "FBXPopSettings;"


# -- usd -----------------------------------------------------------------------------


@pytest.mark.parametrize("category", ["Model", "LookDev", "Assembly"])
def test_usd_static_categories(registry, maya, tmp_path, category):
    cmds, _ = maya
    plugin, context, out = make(registry, "usd", tmp_path, category=category)
    assert extract_with(plugin, out, context).state == "ok"
    (call,) = cmds.named("mayaUSDExport")
    flags = call[2]
    assert flags["file"] == (out / "hero.usd").as_posix()
    assert flags["renderableOnly"] is True
    assert flags["exportSkels"] == flags["exportSkin"] == "none"
    assert "frameRange" not in flags


def test_usd_animated_category_reads_its_own_group(registry, maya, tmp_path):
    cmds, _ = maya
    plugin = registry.get("extractor", "usd", "maya").plugin()
    settings = plugin.default_settings()
    settings["Layout"].update(start_frame=1001, end_frame=1100, sub_steps=2, euler_filter=True)
    plugin, context, out = make(registry, "usd", tmp_path, category="Layout", settings=settings)
    assert extract_with(plugin, out, context).state == "ok"
    flags = cmds.named("mayaUSDExport")[0][2]
    assert flags["frameRange"] == (1001.0, 1100.0)
    assert flags["frameStride"] == 0.5
    assert flags["eulerFilter"] is True
    assert flags["renderableOnly"] is False


def test_usd_unknown_category_uses_maya_usd_defaults(registry, maya, tmp_path):
    cmds, _ = maya
    plugin, context, out = make(registry, "usd", tmp_path, category="Temp")
    assert extract_with(plugin, out, context).state == "ok"
    assert cmds.named("mayaUSDExport")[0][2] == {"file": (out / "hero.usd").as_posix()}


# -- source --------------------------------------------------------------------------


def test_source_publishes_an_ma_work_as_mb_and_restores_the_scene(registry, maya, tmp_path):
    cmds, _ = maya
    plugin, context, out = make(registry, "source", tmp_path, category="Model")
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    target = out / "hero.mb"
    assert outcome.elements[0].path == target
    assert target.read_text() == "//Maya mayaBinary"
    # The artist's .ma scene keeps its name, its type and its unsaved changes.
    assert cmds.scene == "/work/hero_v003.ma"
    assert cmds.scene_type == "mayaAscii"
    assert cmds.modified is True


def test_source_ignores_an_old_ma_file_type_setting(registry, maya, tmp_path):
    plugin, context, out = make(
        registry, "source", tmp_path, category="Model", settings={"file_type": ".ma"}
    )
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    assert [e.path for e in outcome.elements] == [out / "hero.mb"]
    assert not (out / "hero.ma").exists()


def test_source_of_an_untitled_scene_exports(registry, maya, tmp_path):
    cmds, _ = maya
    cmds.scene = ""
    cmds.modified = False
    plugin, context, out = make(registry, "source", tmp_path)
    assert extract_with(plugin, out, context).state == "ok"
    assert (out / "hero.mb").read_text() == "//Maya export mayaBinary"
    assert cmds.scene == ""
    assert not [c for c in cmds.named("file") if "rename" in c[2]]


# -- stl -----------------------------------------------------------------------------


def test_stl_writes_one_file_per_mesh(registry, maya, tmp_path):
    cmds, _ = maya
    plugin, context, out = make(registry, "stl", tmp_path, category="Model")
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    (element,) = outcome.elements
    assert element.path == out / "hero_stl"
    assert element.meta["bundled"] is True
    assert sorted(p.name for p in element.path.iterdir()) == ["body.stl", "body_1.stl"]
    assert (element.path / "body.stl").read_text() == "solid |geo|body"
    assert (element.path / "body_1.stl").read_text() == "solid |props|body"
    assert element.meta["bundle_info"]["body_1"] == {
        "extension": ".stl",
        "path": "body_1.stl",
        "sequential": False,
    }
    assert cmds.selection == ["|keep_me"]


def test_stl_collects_each_transform_once_in_order(registry, maya):
    cmds, _ = maya
    cmds.meshes = {
        "|props|body|bodyShape": ("|props|body", False),
        "|geo|bodyShape": ("|geo|body", False),
        "|props|body|bodyShape1": ("|props|body", False),
        "|geo|bodyShapeOrig": ("|geo|body", True),
        "|cup|cupShape": ("|cup", False),
    }
    stl = registry.get("extractor", "stl", "maya").plugin()
    assert stl.collect() == ["|props|body", "|geo|body", "|cup"]


def test_stl_names_differing_only_by_case_get_their_own_files(registry, maya, tmp_path):
    cmds, _ = maya
    cmds.meshes = {
        "|a|BodyShape": ("|a|Body", False),
        "|b|bodyShape": ("|b|body", False),
    }
    plugin, context, out = make(registry, "stl", tmp_path)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    (element,) = outcome.elements
    assert sorted(element.meta["bundle_info"]) == ["Body", "body_1"]
    assert sorted(p.name.lower() for p in element.path.iterdir()) == ["body.stl", "body_1.stl"]
    assert (element.path / "body_1.stl").read_text() == "solid |b|body"


def test_stl_file_stem_ignores_case():
    from tik_bridge.plugins.maya.extract.stl import file_stem

    assert file_stem("|x|body", {"Body": {}}) == "body_1"
    assert file_stem("|a|X", {"x": {}, "X_1": {}}) == "X_2"
    assert file_stem("|a|ns:Body", {}) == "ns_Body"


def test_stl_file_stem_with_kept_casefolded_set_names_the_same():
    from tik_bridge.plugins.maya.extract.stl import file_stem

    nodes = ["|a|Body", "|b|body", "|c|BODY_1", "|d|body_1", "|e|BODY"]
    old, new, lowered = {}, {}, set()
    for node in nodes:
        old[file_stem(node, old)] = {}
        stem = file_stem(node, new, lowered)
        new[stem] = {}
        lowered.add(stem.casefold())
    assert list(new) == list(old) == ["Body", "body_1", "BODY_1_1", "body_1_2", "BODY_2"]


def test_stl_without_meshes_skips(registry, maya, tmp_path):
    cmds, _ = maya
    cmds.meshes.clear()
    plugin, context, out = make(registry, "stl", tmp_path)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "skipped"
    assert "no polygon meshes" in outcome.message


# -- preview -------------------------------------------------------------------------


def test_preview_skips_in_batch_mode(registry, maya, tmp_path):
    cmds, _ = maya
    cmds.batch = True
    plugin, context, out = make(registry, "preview", tmp_path)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "skipped"
    assert "batch" in outcome.message
    assert not cmds.named("playblast")


def test_preview_playblasts_every_camera(registry, maya, tmp_path):
    cmds, _ = maya
    plugin = registry.get("extractor", "preview", "maya").plugin()
    settings = plugin.default_settings()
    settings.update(start_frame=1001, end_frame=1003, resolution=[640, 360], display_huds=True)
    plugin, context, out = make(registry, "preview", tmp_path, settings=settings)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    (element,) = outcome.elements
    assert element.path == out / "hero_preview"
    assert element.meta["bundle_info"] == {
        "renderCam": {"extension": ".jpg", "path": "renderCam.1001-1003#.jpg", "sequential": True}
    }
    (call,) = cmds.named("playblast")
    assert call[2]["widthHeight"] == (640, 360)
    assert call[2]["filename"] == (element.path / "renderCam").as_posix()
    assert cmds.named("modelEditor")[0][2]["headsUpDisplay"] is True
    # The temporary window and panel are gone; selection, time and modified flag are back.
    assert not cmds.windows and not cmds.panels
    assert cmds.selection == ["|keep_me"]
    assert cmds.time == 1042.0
    assert cmds.modified is True


def test_preview_follows_the_project_preview_settings(registry, maya, tmp_path):
    cmds, _ = maya
    project = {
        "resolution": [1280, 720],
        "resolution_percentage": 50,
        "show_frame_number": True,
        "show_fps": False,
        "display_safe_action": True,
        "display_appearance": "wireframe",
        "show_grid": True,
        "post_conversion": False,
    }
    plugin, context, out = make(registry, "preview", tmp_path, preview=project)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    (call,) = cmds.named("playblast")
    assert call[2]["widthHeight"] == (640, 360)  # the project's size at 50%
    editor = cmds.named("modelEditor")[0][2]
    assert editor["displayAppearance"] == "wireframe" and editor["grid"] is True
    assert editor["headsUpDisplay"] is True  # a HUD is on in the project settings
    # HUDs and gates were switched for the playblast and are back as the artist had them.
    shown = {c[1][0]: c[2]["visible"] for c in cmds.named("headsUpDisplay")}
    assert shown["HUDCurrentFrame"] is False and shown["HUDFrameRate"] is True
    assert cmds.huds == {"HUDCurrentFrame": False, "HUDFrameRate": True}
    plugs = [c[1] for c in cmds.named("setAttr")]
    assert ("|shot|renderCam.displaySafeAction", True) in plugs
    assert ("|shot|renderCam.displayResolution", False) in plugs
    assert cmds.attrs["|shot|renderCam.displaySafeAction"] is False
    assert cmds.attrs["|shot|renderCam.displayResolution"] is True


def huds_during_playblast(cmds, monkeypatch, fail=False):
    """The HUDs as they are while Maya draws the playblast's frames."""
    seen = []
    real = cmds.playblast

    def playblast(**kwargs):
        seen.append(dict(cmds.huds))
        if fail:
            raise RuntimeError("no viewport")
        return real(**kwargs)

    monkeypatch.setattr(cmds, "playblast", playblast)
    return seen


@pytest.mark.parametrize(
    ("rate", "text"), [(24.0, "24 fps"), (23.976, "23.976 fps"), (29.97, "29.97 fps")]
)
def test_preview_stamps_the_scenes_fps_not_the_drawing_speed(
    registry, maya, tmp_path, monkeypatch, rate, text
):
    cmds, mel = maya
    real = mel.eval
    monkeypatch.setattr(
        mel, "eval", lambda t: rate if t == "currentTimeUnitToFPS" else real(t), raising=True
    )
    seen = huds_during_playblast(cmds, monkeypatch)
    plugin, context, out = make(registry, "preview", tmp_path, preview={"show_fps": True})
    assert extract_with(plugin, out, context).state == "ok"
    # Maya's own frame rate HUD is the viewport's speed: 0 during a playblast.
    assert seen == [{"HUDCurrentFrame": False, "HUDFrameRate": False, "tikPreviewFps": True}]
    stamp = cmds.named("newHud")[0][2]
    assert stamp["label"] == text
    # As Maya draws its own frame rate; the defaults are small and to the left.
    assert (stamp["blockAlignment"], stamp["labelFontSize"]) == ("right", "large")
    assert cmds.huds == {"HUDCurrentFrame": False, "HUDFrameRate": True}  # as the artist had them


def test_preview_without_show_fps_stamps_no_fps(registry, maya, tmp_path, monkeypatch):
    cmds, _ = maya
    seen = huds_during_playblast(cmds, monkeypatch)
    project = {"show_fps": False, "show_frame_number": True}
    plugin, context, out = make(registry, "preview", tmp_path, preview=project)
    assert extract_with(plugin, out, context).state == "ok"
    assert seen == [{"HUDCurrentFrame": True, "HUDFrameRate": False}]


def test_preview_takes_its_fps_stamp_away_when_the_playblast_fails(
    registry, maya, tmp_path, monkeypatch
):
    cmds, _ = maya
    cmds.huds["tikPreviewFps"] = True  # left by a Maya that was interrupted
    seen = huds_during_playblast(cmds, monkeypatch, fail=True)
    plugin, context, out = make(registry, "preview", tmp_path, preview={"show_fps": True})
    assert extract_with(plugin, out, context).state == "failed"
    assert seen[0]["tikPreviewFps"] is True
    assert cmds.huds == {"HUDCurrentFrame": False, "HUDFrameRate": True}


def test_preview_metadata_resolution_wins_over_the_project(registry, maya, tmp_path):
    cmds, _ = maya
    plugin, context, out = make(
        registry,
        "preview",
        tmp_path,
        preview={"resolution": [1280, 720], "post_conversion": False},
        metadata={"resolution": [2048, 858]},
    )
    assert extract_with(plugin, out, context).state == "ok"
    assert cmds.named("playblast")[0][2]["widthHeight"] == (2048, 858)


def test_preview_converts_each_camera_to_mp4(registry, maya, tmp_path, monkeypatch):
    from tik_manager5 import media

    cmds, _ = maya
    cmds.cameras["|shot|closeShape"] = ("|shot|close", False)
    converted = []

    def fake_convert(sequence, folder, output, **kwargs):
        converted.append((sequence["pattern"], kwargs["fps"], kwargs["crf"]))
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_bytes(b"mp4")
        return Path(output)

    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: "/bin/ffmpeg")
    monkeypatch.setattr(media, "sequence_to_video", fake_convert)
    plugin, context, out = make(
        registry, "preview", tmp_path, preview={"crf_value": 18}, metadata={"fps": 25}
    )
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    images, review = outcome.elements
    assert (images.role, review.role) == ("preview", "review")
    assert review.path == out / "hero_review" and review.meta["preview"] is True
    assert sorted(review.meta["bundle_info"]) == ["close", "renderCam"]
    assert sorted(p.name for p in review.path.iterdir()) == ["close.mp4", "renderCam.mp4"]
    assert sorted(converted) == [("close.####.jpg", 25.0, 18), ("renderCam.####.jpg", 25.0, 18)]


def test_preview_without_ffmpeg_keeps_the_images(registry, maya, tmp_path, monkeypatch):
    from tik_manager5 import media

    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: None)
    plugin, context, out = make(registry, "preview", tmp_path, preview={})
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok"
    assert [e.role for e in outcome.elements] == ["preview"]


def test_preview_cleans_up_when_the_playblast_fails(registry, maya, tmp_path):
    cmds, _ = maya

    def broken(**kwargs):
        raise RuntimeError("viewport lost")

    cmds.playblast = broken
    plugin, context, out = make(registry, "preview", tmp_path)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "failed"
    assert "viewport lost" in outcome.message
    assert not cmds.windows and not cmds.panels
    assert cmds.selection == ["|keep_me"]


def test_preview_without_cameras_skips(registry, maya, tmp_path):
    cmds, _ = maya
    cmds.cameras = {k: v for k, v in cmds.cameras.items() if v[1]}
    plugin, context, out = make(registry, "preview", tmp_path)
    assert extract_with(plugin, out, context).state == "skipped"


def test_preview_empty_cameras_setting_means_every_camera(registry, maya, tmp_path):
    cmds, _ = maya
    plugin = registry.get("extractor", "preview", "maya").plugin()
    settings = dict(plugin.default_settings(), cameras=[])
    plugin, context, out = make(registry, "preview", tmp_path, settings=settings)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    assert len(cmds.named("playblast")) == 1
    assert sorted(outcome.elements[0].meta["bundle_info"]) == ["renderCam"]


def test_preview_camera_names_differing_only_by_case_get_their_own_frames(registry, maya, tmp_path):
    cmds, _ = maya
    cmds.cameras["|shot|RenderCam|RenderCamShape"] = ("|shot|RenderCam", False)
    plugin = registry.get("extractor", "preview", "maya").plugin()
    settings = dict(plugin.default_settings(), cameras=[])
    plugin, context, out = make(registry, "preview", tmp_path, settings=settings)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    assert sorted(outcome.elements[0].meta["bundle_info"]) == ["RenderCam_1", "renderCam"]
    filenames = [call[2]["filename"].rsplit("/", 1)[-1] for call in cmds.named("playblast")]
    assert sorted(filenames) == ["RenderCam_1", "renderCam"]


def test_preview_unique_ignores_case():
    from tik_bridge.plugins import _preview

    assert _preview.unique("ShotCam", {"shotCam": {}}) == "ShotCam_1"
    assert _preview.unique("cam", {"cam": {}, "CAM_1": {}}) == "cam_2"
    assert _preview.unique("Cam", {}) == "Cam"


def test_preview_unknown_camera_fails(registry, maya, tmp_path):
    plugin = registry.get("extractor", "preview", "maya").plugin()
    settings = dict(plugin.default_settings(), cameras=["|nope"])
    plugin, context, out = make(registry, "preview", tmp_path, settings=settings)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "failed"
    assert "|nope" in outcome.message


# -- through the runner ----------------------------------------------------------------


def test_runner_extracts_all_formats_into_one_folder(registry, maya, tmp_path):
    studio = {
        "alembic": {"Animation": {"sub_steps": 2}},
        "preview": {"start_frame": 1, "end_frame": 2},
    }
    runner = PublishRunner(registry, "maya", studio_settings=studio)
    outcomes = runner.extract(
        tmp_path / "v003",
        runner.context(category="Animation", name="hero", publish_version=3),
        extractors=["source", "alembic", "fbx", "usd", "stl", "preview"],
    )
    states = {o.plugin: o.state for o in outcomes}
    assert states == dict.fromkeys(EXPECTED, "ok"), [o.message for o in outcomes]
    assert sorted(p.name for p in (tmp_path / "v003").iterdir()) == [
        "hero.abc",
        "hero.fbx",
        "hero.mb",
        "hero.usd",
        "hero_preview",
        "hero_stl",
    ]
    (abc_call,) = maya[0].named("AbcExport")
    assert "-step 0.5 " in abc_call[2]["j"]


def test_preview_follows_the_codec_format_and_huds_settings(registry, maya, tmp_path, monkeypatch):
    from tik_manager5 import media

    cmds, _ = maya
    made = []

    def fake_convert(sequence, folder, output, **kwargs):
        made.append((Path(output).name, kwargs["codec"]))
        Path(output).write_bytes(b"mov")
        return Path(output)

    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: "/bin/ffmpeg")
    monkeypatch.setattr(media, "sequence_to_video", fake_convert)
    preview = {"codec": "prores", "huds_as_it_is": True, "show_fps": False}
    plugin, context, out = make(registry, "preview", tmp_path, preview=preview)
    outcome = extract_with(plugin, out, context)
    assert outcome.state == "ok", outcome.message
    assert made == [("hero_review.mov", "prores")]
    assert outcome.elements[1].path == out / "hero_review.mov"
    assert not cmds.named("headsUpDisplay")  # the artist's HUDs, untouched
    assert cmds.named("modelEditor")[0][2]["headsUpDisplay"] is True

    made.clear()
    (tmp_path / "b").mkdir()
    plugin, context, out = make(registry, "preview", tmp_path / "b", preview={"format": "image"})
    assert [e.role for e in extract_with(plugin, out, context).elements] == ["preview"]
    assert made == []
