"""Pointing a DCC at the project, and mapping other mounts of the projects root
(decision 0014, item 9): ``DccHandler.set_project_context`` and ``Session.set_project``."""

from __future__ import annotations

import os
import sys
import types

import pytest

from tik_bridge.handlers.base import PROJECT_ENV, DccHandler, remap_path

from .fake_bpy import Library, make_bpy
from .fake_hou import make_hou
from .fake_nuke import make_nuke
from .fake_pymxs import make_pymxs

REMAP = {"P:/Projects": "/mnt/projects", "//server/projects": "/mnt/projects"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(PROJECT_ENV, raising=False)


def test_remap_path():
    assert remap_path("p:\\projects\\show\\a.ma", REMAP) == "/mnt/projects/show/a.ma"
    assert remap_path("//SERVER/projects/show", REMAP) == "/mnt/projects/show"
    assert remap_path("P:/ProjectsOld/a.ma", REMAP) == "P:/ProjectsOld/a.ma"
    assert remap_path("/mnt/x/a.ma", {"/mnt/X": "/y"}) == "/mnt/x/a.ma"  # POSIX keeps case
    assert remap_path("/opt/a.ma", {}) == "/opt/a.ma"


def test_base_sets_the_environment_only():
    class Plain(DccHandler):
        name = "plain"

    assert Plain().set_project_context("/mnt/projects/show/", REMAP) == []
    assert os.environ[PROJECT_ENV] == "/mnt/projects/show"


def test_a_failing_dcc_reports_and_carries_on():
    class Broken(DccHandler):
        name = "broken"

        def _set_project_context(self, root, remap, done):
            raise RuntimeError("no workspace")

    done = Broken().set_project_context("/p")
    assert done == ["Could not set the broken project: no workspace"]


def test_maya_sets_the_workspace_and_dirmap(monkeypatch):
    from tik_bridge.handlers.maya import MayaHandler

    calls = []
    state = {"root": "/old/"}

    def workspace(*args, **kwargs):
        calls.append(("workspace", args, kwargs))
        if kwargs.get("query"):
            return state["root"]
        state["root"] = args[0] + "/"

    cmds = types.SimpleNamespace(
        workspace=workspace, dirmap=lambda **kw: calls.append(("dirmap", (), kw))
    )
    maya = types.ModuleType("maya")
    maya.cmds = cmds
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    handler = MayaHandler()
    assert handler.set_project_context("/mnt/projects/show", REMAP) == [
        "Set the Maya project to /mnt/projects/show"
    ]
    assert ("workspace", ("/mnt/projects/show",), {"openWorkspace": True}) in calls
    maps = [c[2]["mapDirectory"] for c in calls if "mapDirectory" in c[2]]
    assert maps == [("//server/projects", "/mnt/projects"), ("P:/Projects", "/mnt/projects")]
    assert handler.set_project_context("/mnt/projects/show") == []  # already there


def test_houdini_sets_job_and_pathmap(monkeypatch):
    from tik_bridge.handlers.houdini import HoudiniHandler

    hou = make_hou()
    hou.env = {}
    monkeypatch.setitem(sys.modules, "hou", hou)
    handler = HoudiniHandler()
    assert handler.set_project_context("/mnt/projects/show", REMAP) == [
        "Set $JOB to /mnt/projects/show"
    ]
    assert hou.env["JOB"] == "/mnt/projects/show"
    assert '"P:/Projects": "/mnt/projects"' in hou.env["HOUDINI_PATHMAP"]
    assert handler.set_project_context("/mnt/projects/show", REMAP) == []


def test_nuke_sets_the_project_directory_and_a_filename_filter(monkeypatch):
    from tik_bridge.handlers import nuke as nuke_handler

    nuke = make_nuke()
    filters = []
    nuke.addFilenameFilter = filters.append
    monkeypatch.setitem(sys.modules, "nuke", nuke)
    monkeypatch.setattr(nuke_handler, "_REMAP_FILTER", [])
    handler = nuke_handler.NukeHandler()
    done = handler.set_project_context("/mnt/projects/show", REMAP)
    assert done == ["Set the project directory to /mnt/projects/show"]
    assert nuke.root()["project_directory"].value() == "/mnt/projects/show"
    handler.set_project_context("/mnt/projects/show", REMAP)
    (remap,) = filters
    assert remap("P:/Projects/show/plate.####.exr") == "/mnt/projects/show/plate.####.exr"
    assert remap("/elsewhere/a.exr") == "/elsewhere/a.exr"


def test_nuke_project_directory_keeps_the_modified_flag(monkeypatch):
    # Setting the knob dirties a real script; a clean one must stay clean (no save prompt
    # when the next open closes it), and a modified one stays modified.
    from tik_bridge.handlers import nuke as nuke_handler

    from .fake_nuke import Knob

    nuke = make_nuke()
    nuke.addFilenameFilter = lambda _fn: None
    monkeypatch.setitem(sys.modules, "nuke", nuke)
    monkeypatch.setattr(nuke_handler, "_REMAP_FILTER", [])

    class DirtyingKnob(Knob):
        def setValue(self, value):  # noqa: N802
            super().setValue(value)
            nuke.root_node.modified = True

    for was_modified in (False, True):
        nuke.root_node.knobs["project_directory"] = DirtyingKnob("project_directory")
        nuke.root_node.modified = was_modified
        done = nuke_handler.NukeHandler().set_project_context("/mnt/projects/show", {})
        assert done == ["Set the project directory to /mnt/projects/show"]
        assert nuke.root()["project_directory"].value() == "/mnt/projects/show"
        assert nuke.modified() is was_modified


def test_blender_remaps_file_paths_now_and_after_each_load(monkeypatch):
    from tik_bridge.handlers import blender as blender_handler

    bpy = make_bpy()
    bpy.app.handlers = types.SimpleNamespace(load_post=[])
    image = types.SimpleNamespace(filepath="P:\\Projects\\show\\tex.png")
    bpy.data.images.append(image)
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    done = blender_handler.BlenderHandler().set_project_context("/mnt/projects/show", REMAP)
    assert done == ["Remapped 1 file path to this machine"]
    # Blender gets native separators (here: those of the OS the tests run on).
    assert image.filepath == blender_handler._native("/mnt/projects/show/tex.png")
    (after_load,) = bpy.app.handlers.load_post
    bpy.data.images.append(types.SimpleNamespace(filepath="//server/projects/b.png"))
    assert after_load(None) == 1


def test_blender_remap_reloads_libraries(monkeypatch):
    from tik_bridge.handlers import blender as blender_handler

    bpy = make_bpy()
    bpy.app.handlers = types.SimpleNamespace(load_post=[])
    rig = Library("rig.blend", "P:\\Projects\\show\\rig.blend")
    broken = Library("set.blend", "P:/Projects/show/set.blend")

    def fail():
        raise RuntimeError("cannot read set.blend")

    broken.reload = fail
    bpy.data.libraries.extend([broken, rig])
    image = types.SimpleNamespace(filepath="P:/Projects/show/tex.png")
    bpy.data.images.append(image)
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    done = blender_handler.BlenderHandler().set_project_context("/mnt/projects/show", REMAP)
    # The linked data is read again from the new path; one unreadable library stops nothing.
    assert done == ["Remapped 3 file paths to this machine"]
    assert rig.filepath == blender_handler._native("/mnt/projects/show/rig.blend")
    assert rig.reloads == 1
    assert image.filepath == blender_handler._native("/mnt/projects/show/tex.png")


def test_max_sets_the_project_folder(monkeypatch):
    from tik_bridge.handlers.max import MaxHandler

    pymxs = make_pymxs()
    folder = {"path": "C:/Users/me/Documents/3ds Max 2025"}
    pymxs.runtime.pathConfig = types.SimpleNamespace(
        getCurrentProjectFolder=lambda: folder["path"],
        setCurrentProjectFolder=lambda path: folder.update(path=path),
    )
    monkeypatch.setitem(sys.modules, "pymxs", pymxs)
    handler = MaxHandler()
    assert handler.set_project_context("P:/Projects/show") == [
        "Set the 3ds Max project to P:/Projects/show"
    ]
    assert handler.set_project_context("p:\\projects\\show") == []


def test_session_sets_the_project_with_the_path_roots(session, project, handler):
    seen = []

    def set_project_context(root, remap=None):
        seen.append((root, dict(remap or {})))
        return ["Set the project"]

    handler.set_project_context = set_project_context
    engine = project["engine"]
    engine.set_setting("paths", "linux", f"{project['root'].parent};/mnt/elsewhere")
    engine.set_setting("paths", "windows", "P:/Projects")
    result = session.new_work(project["category"].id, "main")
    assert result.ok and result.details[0] == "Set the project"
    local = str(project["root"].parent).replace("\\", "/")
    root, remap = seen[0]
    assert root == str(engine.project_root)
    if sys.platform.startswith("linux"):
        assert remap == {"/mnt/elsewhere": local, "P:/Projects": local}
    saved = session.save()
    assert saved.ok and saved.details[:1] == ["Set the project"]
    opened = session.open_work_version(result.work_version.id)
    assert opened.ok and opened.details == ["Set the project"]
    assert len(seen) == 3
