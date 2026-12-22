"""TM4 plugins that import TM4's own DCC helpers (``tik_manager4.dcc.<dcc>.utils``) load and
run inside each DCC without TM4 installed (TM5-184), and one that needs another TM4 module
says which. Maya's verbatim TM4 plugins run in ``tests/plugins/test_tm4_adapter.py``."""

from __future__ import annotations

import importlib
import inspect
import sys
import textwrap
import types

import pytest

from tests.plugins.conftest import FakeMaya
from tik_bridge import tm4_helpers
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
from tik_manager5.plugins import (
    PluginFolder,
    PluginRegistry,
    PublishRunner,
    load_plugin_folders,
    tm4_adapter,
)
from tik_manager5.plugins.overview import plugin_overview

from .fake_bpy import make_bpy
from .fake_hou import make_hou

FPS_CHECK = """
from tik_manager4.dcc.validate_core import ValidateCore
from tik_manager4.dcc.<dcc> import utils

class StudioFps(ValidateCore):
    nice_name = "Studio FPS"

    def __init__(self):
        super().__init__()
        self.autofixable = True

    def validate(self):
        found = utils.get_scene_fps()
        if found == 25:
            self.passed()
        else:
            self.failed(msg="Expected 25 fps, found %s" % found)

    def fix(self):
        utils.set_scene_fps(25)
"""

RANGE_EXTRACT = """
from pathlib import Path
from tik_manager4.dcc.extract_core import ExtractCore
from tik_manager4.dcc.<dcc> import utils

class Range(ExtractCore):
    nice_name = "Range"
    color = (255, 255, 255)

    def __init__(self):
        super().__init__(
            {"Animation": {"start_frame": {"type": "integer", "value": utils.get_ranges()[0]}}}
        )
        self._extension = ".txt"
        self.category_functions = {"Animation": self._write}

    def _write(self):
        start = self.settings["Animation"].get("start_frame")
        kept = utils.get_ranges()
        utils.set_ranges([start, start, 1010, 1010])
        Path(self.resolve_output()).write_text("%s %s" % (start, utils.get_ranges()))
        utils.set_ranges(kept)
"""

#: ``maya/fbx.py`` of TM4 imports this helper, which TM5 does not have.
NEEDS_FBX_UTILITY = """
from tik_manager4.dcc.extract_core import ExtractCore
<line>

class Fbx(ExtractCore):
    nice_name = "FBX"
"""

DCC_MODULE = {"maya": "maya", "houdini": "hou", "blender": "bpy"}


@pytest.fixture(autouse=True)
def compat():
    tm4_adapter.remove_compat_modules()
    yield
    tm4_adapter.remove_compat_modules()


def _run_inside(dcc, monkeypatch):
    """Put the fake Python module of ``dcc`` in place and return it."""
    if dcc == "houdini":
        fake = make_hou()
        fake.playbar.frame_range = (1001.0, 1100.0)
        monkeypatch.setitem(sys.modules, "hou", fake)
    elif dcc == "blender":
        fake = make_bpy()
        fake.context.scene.frame_start, fake.context.scene.frame_end = 1001, 1100
        monkeypatch.setitem(sys.modules, "bpy", fake)
    else:
        fake = FakeMaya()
        cmds, mel = types.ModuleType("maya.cmds"), types.ModuleType("maya.mel")
        for name in ("ls", "objExists", "playbackOptions", "select", "selectMode"):
            setattr(cmds, name, getattr(fake, name))
        mel.eval = fake.eval
        package = types.ModuleType("maya")
        package.cmds, package.mel = cmds, mel
        for name, module in (("maya", package), ("maya.cmds", cmds), ("maya.mel", mel)):
            monkeypatch.setitem(sys.modules, name, module)
    return fake


@pytest.fixture(params=sorted(DCC_MODULE))
def dcc(request, monkeypatch):
    _run_inside(request.param, monkeypatch)
    return request.param


@pytest.fixture
def studio(tmp_path):
    """``write(relative, source)`` into a studio plugin folder; ``.folders``: that folder."""

    class Studio:
        root = tmp_path / "commons" / "plugins"
        folders = [PluginFolder("studio", root)]

        def write(self, relative, source, **values):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            text = textwrap.dedent(source)
            for name, value in values.items():
                text = text.replace(f"<{name}>", value)
            path.write_text(text, encoding="utf-8")
            return path

    return Studio()


def _load(dcc, studio):
    """The plugins of ``dcc`` as a publish inside it loads them."""
    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders(dcc) + studio.folders, dcc)
    return registry


def _utils(dcc):
    """``tik_manager4.dcc.<dcc>.utils`` as a TM4 plugin gets it inside ``dcc``."""
    tm4_helpers.provide(dcc)
    tm4_adapter.install_compat_modules()
    return importlib.import_module(f"tik_manager4.dcc.{dcc}.utils")


def test_a_tm4_plugin_with_utils_loads_and_runs(dcc, studio, tmp_path):
    studio.write(f"{dcc}/validation/studio_fps.py", FPS_CHECK, dcc=dcc)
    studio.write(f"{dcc}/extract/range.py", RANGE_EXTRACT, dcc=dcc)
    registry = _load(dcc, studio)
    assert registry.errors == []

    runner = PublishRunner(registry, dcc)
    utils = sys.modules[f"tik_manager4.dcc.{dcc}.utils"]
    utils.set_scene_fps(24)
    (result,) = runner.validate(validators=["studio_fps"]).results
    assert "Expected 25 fps, found 24" in result.message
    assert result.fix().state.value == "ok"

    before = utils.get_ranges()
    assert [before[0], before[3]] == [1001, 1100]
    context = runner.context(category="Animation", name="hero", publish_version=1)
    done = runner.run(tmp_path / "out", context, validators=[], extractors=["range"])
    assert done.ok, done.extractions
    ((role, path),) = done.elements
    assert role == "range"
    start, _, inside = path.read_text().partition(" ")
    assert float(start) == 1001
    assert [float(v) for v in inside.strip("[]").split(",")] == [1001, 1001, 1010, 1010]
    assert utils.get_ranges() == before


def test_helpers_are_imported_only_for_a_tm4_plugin_that_asks(dcc, studio):
    assert _load(dcc, studio).errors == []
    assert not [n for n in sys.modules if n in tm4_adapter.TM4_HELPERS]


def test_the_engine_knows_the_helpers_the_bridge_has():
    found = {
        f"tik_manager4.dcc.{path.parent.name}.{path.stem}": path.parent.name
        for path in tm4_helpers.HELPERS_FOLDER.glob("*/*.py")
    }
    assert found == tm4_adapter.TM4_HELPERS


def test_a_real_tik_manager4_keeps_its_own_helpers(dcc, studio, monkeypatch, tmp_path):
    real = tmp_path / "real"
    package = real / "tik_manager4" / "dcc" / dcc
    package.mkdir(parents=True)
    for folder in (package, package.parent, package.parent.parent):
        (folder / "__init__.py").write_text("")
    (package / "utils.py").write_text("REAL = True\n")
    monkeypatch.syspath_prepend(str(real))
    studio.write(
        f"{dcc}/validation/any.py",
        "from tik_manager4.dcc.<dcc> import utils\nassert utils.REAL\n",
        dcc=dcc,
    )
    try:
        assert _load(dcc, studio).errors == []
    finally:
        for name in [n for n in sys.modules if n.partition(".")[0] == "tik_manager4"]:
            del sys.modules[name]


# -- a TM4 module nobody supplies -----------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "missing"),
    [
        (
            "from tik_manager4.dcc.maya import fbx_utility as fbxu",
            "tik_manager4.dcc.maya.fbx_utility",
        ),
        ("import tik_manager4.dcc.maya.fbx_utility", "tik_manager4.dcc.maya.fbx_utility"),
        ("from tik_manager4.dcc.maya.utils import nothing", "tik_manager4.dcc.maya.utils.nothing"),
        (
            "from tik_manager4.external.fileseq import filesequence",
            "tik_manager4.external.fileseq",
        ),
    ],
)
def test_the_load_error_names_the_missing_tm4_module(studio, monkeypatch, line, missing):
    _run_inside("maya", monkeypatch)
    path = studio.write("maya/extract/fbx.py", NEEDS_FBX_UTILITY, line=line)
    (error,) = _load("maya", studio).errors
    assert error.source == str(path.resolve())
    assert f"it imports {missing} from Tik Manager 4" in error.message
    assert "port" in error.message
    assert "ImportError" in error.traceback or "ModuleNotFoundError" in error.traceback


def test_the_publish_says_what_to_port(project, handler, studio, monkeypatch):
    _run_inside("maya", monkeypatch)
    line = "from tik_manager4.dcc.maya import fbx_utility"
    studio.write("maya/extract/fbx.py", NEEDS_FBX_UTILITY, line=line)
    monkeypatch.setenv("TIK_STUDIO", str(studio.root.parent))
    session = Session(project["engine"], handler, hub_finder=lambda: None)
    session._plugin_runner()
    (line,) = session.plugin_errors
    assert "fbx.py did not load: it imports tik_manager4.dcc.maya.fbx_utility" in line


def test_outside_the_dcc_a_plugin_with_utils_is_not_a_problem(studio, monkeypatch):
    for module in DCC_MODULE.values():
        monkeypatch.setitem(sys.modules, module, None)
    for name in DCC_MODULE:
        studio.write(f"{name}/validation/studio_fps.py", FPS_CHECK, dcc=name)
    found = plugin_overview(dccs=sorted(DCC_MODULE), folders=studio.folders, entry_points=False)
    assert {e["dcc_only"] for e in found["errors"]} == set(DCC_MODULE)


# -- the helpers ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "signatures"),
    [
        (
            "maya",
            {
                "get_ranges": "()",
                "set_ranges": "(range_list)",
                "get_scene_fps": "()",
                "set_scene_fps": "(fps_value)",
                "keepselection": "(func)",
                "unique_name": "(name, return_counter=False, suffix=None)",
            },
        ),
        (
            "houdini",
            {
                "get_ranges": "()",
                "set_ranges": "(range_list)",
                "get_scene_fps": "()",
                "set_scene_fps": "(fps_value)",
                "set_environment_variable": "(var, value)",
                "resolve_extension": "()",
            },
        ),
        (
            "blender",
            {
                "get_ranges": "()",
                "set_ranges": "(range_list)",
                "get_scene_fps": "()",
                "set_scene_fps": "(fps_value)",
                "keep_scene_settings": "(func)",
                "get_override_context": "(context=None)",
                "get_usd_export_kwargs": "(file_path, animation=False, uvmaps=True, hair=True, "
                "materials=True, mesh_colors=True, textures=True, export_textures_mode='NEW', "
                "convert_orientation=True, global_up_selection='Y')",
            },
        ),
    ],
)
def test_signatures_are_tik_manager_4s(name, signatures):
    utils = _utils(name)  # imports without the DCC
    assert {n: str(inspect.signature(getattr(utils, n))) for n in utils.__all__} == signatures


def test_maya_utils(monkeypatch):
    fake = _run_inside("maya", monkeypatch)
    utils = _utils("maya")
    utils.set_ranges([1, 2, 3, 4])
    assert utils.get_ranges() == [1, 2, 3, 4]

    fake.meshes = {"hero": 0, "hero1": 0, "hero_GEO": 0, "hero1_GEO": 0}
    assert utils.unique_name("free") == "free"
    assert utils.unique_name("free", return_counter=True) == 0
    assert utils.unique_name("hero") == "hero2"
    assert utils.unique_name("hero", return_counter=True) == 2
    assert utils.unique_name("hero_GEO", suffix="_GEO") == "hero2_GEO"
    fake.selection = ["hero"]

    @utils.keepselection
    def work(value):
        """Docs."""
        fake.select("other")
        if value is None:
            raise ValueError("no value")
        return value * 2

    assert work(4) == 8 and fake.selection == ["hero"]
    with pytest.raises(ValueError, match="no value"):
        work(None)
    assert fake.selection == ["hero"] and work.__doc__ == "Docs."

    def refuse(_command):
        raise RuntimeError("Invalid time unit")

    sys.modules["maya.mel"].eval = refuse
    with pytest.raises(RuntimeError):  # TM4 plugins catch a RuntimeError
        utils.set_scene_fps(17)


@pytest.mark.parametrize(
    ("license_category", "extension"),
    [
        ("Commercial", ".hip"),
        ("Indie", ".hiplc"),
        ("Apprentice", ".hipnc"),
        ("Education", ".hipnc"),
    ],
)
def test_houdini_extension_follows_the_license(monkeypatch, license_category, extension):
    monkeypatch.setitem(sys.modules, "hou", make_hou(license_category))
    assert _utils("houdini").resolve_extension() == extension


def test_houdini_utils(monkeypatch):
    hou = _run_inside("houdini", monkeypatch)
    ran = []
    hou.allowEnvironmentToOverwriteVariable = lambda var, on: ran.append((var, on))
    hou.hscript = ran.append
    utils = _utils("houdini")
    utils.set_ranges([1, 10, 20, 30])
    assert utils.get_ranges() == [1, 10, 20, 30]
    assert all(type(frame) is int for frame in utils.get_ranges())
    utils.set_scene_fps(30)  # the fake drops the playbar's range, as Houdini rescales it
    assert utils.get_scene_fps() == 30 and utils.get_ranges() == [1, 10, 20, 30]
    utils.set_environment_variable("SHOW", "P:\\Demo")
    assert hou.env["SHOW"] == "P:\\Demo"
    assert ran == [("SHOW", True), "set -g SHOW = 'P:/Demo'"]


def test_blender_utils(monkeypatch):
    bpy = _run_inside("blender", monkeypatch)
    utils = _utils("blender")
    utils.set_ranges([5, 9.0])  # TM4's own extension passes two values
    assert utils.get_ranges() == [5, 5, 9, 9]
    assert all(type(frame) is int for frame in utils.get_ranges())
    assert utils.get_scene_fps() == 24 and type(utils.get_scene_fps()) is int
    utils.set_scene_fps(29.97)
    assert utils.get_scene_fps() == pytest.approx(29.97)
    assert utils.get_override_context()["area"] is bpy.area


def test_blender_keep_scene_settings(monkeypatch):
    bpy = _run_inside("blender", monkeypatch)
    scene, render = bpy.context.scene, bpy.context.scene.render
    render.use_stamp, render.use_stamp_date = False, True
    render.ffmpeg = types.SimpleNamespace(format="MPEG4", codec="H264")
    scene.view_settings = types.SimpleNamespace(view_transform="AgX", look="None")
    image = render.image_settings

    @_utils("blender").keep_scene_settings
    def preview(fail=False):
        render.resolution_x, render.filepath, render.fps_base = 10, "/tmp/x", 1.001
        render.use_stamp, render.ffmpeg.codec = True, "AV1"
        scene.frame_start, scene.view_settings.view_transform = 7, "Standard"
        image.media_type, image.file_format = "IMAGE", "PNG"
        if fail:
            raise RuntimeError("render failed")
        return "done"

    def state():
        return (
            render.resolution_x,
            render.filepath,
            render.fps_base,
            render.use_stamp,
            render.ffmpeg.codec,
            scene.frame_start,
            scene.view_settings.view_transform,
            image.media_type,
            image.file_format,
        )

    before = state()
    assert preview() == "done" and state() == before
    with pytest.raises(RuntimeError, match="render failed"):
        preview(fail=True)
    assert state() == before


@pytest.mark.parametrize("version", [(4, 1, 0), (4, 2, 1), (5, 0, 0)])
def test_blender_usd_options_are_ones_this_version_takes(monkeypatch, version):
    bpy = make_bpy(version)
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    options = _utils("blender").get_usd_export_kwargs("/x/hero.usd", animation=True)
    assert options["filepath"] == "/x/hero.usd" and options["export_animation"] is True
    known = set(bpy.ops.wm.usd_export.get_rna_type().properties.keys())
    assert set(options) <= known
