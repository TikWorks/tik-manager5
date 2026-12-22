"""The hub's Tools menu for the attached DCC (TM5-154): extension plugins from Tik Manager,
the studio and the project, run in the DCC through dcc.* with no Qt there."""

from __future__ import annotations

import sys
import types

import pytest

from tik_bridge import extensions
from tik_bridge.dcc_host import DccHost
from tik_bridge.handlers.base import FrameRanges
from tik_bridge.session import ActionResult, Session
from tik_manager5.plugins import Extension, ExtensionContext, PluginRegistry
from tik_manager5.plugins.folders import load_plugin_folders, plugin_folders
from tik_manager5.sidecar.client import SidecarClient

from .conftest import FakeHandler

STUDIO_TOOL = '''
from tik_manager5.plugins import Extension, PluginFailure, Setting


class CountNodes(Extension):
    """Count the scene's nodes, as the studio's rigging team likes it."""

    name = "count_nodes"
    label = "Count Nodes"
    dcc = "maya"
    menu = "Rigging/Checks"
    order = 5
    settings = {"suffix": Setting("nodes", label="Suffix")}

    def run(self, context):
        return "12 %s in %s" % (context.settings["suffix"], context.scene["work_name"])


class Explodes(Extension):
    name = "explodes"
    label = "Explodes"
    confirm = "Really?"

    def run(self, context):
        raise PluginFailure("The rig is locked.")
'''

TM4_TOOL = """
from tik_manager4.dcc.extension_core import ExtensionCore


class SetFps(ExtensionCore):
    def execute(self):
        pass
"""


class ToolHandler(FakeHandler):
    """A DCC with a timeline and inputs it can reload."""

    def __init__(self):
        super().__init__()
        self.fps = 24.0
        self.ranges = FrameRanges(1, 1, 100, 100)
        self.reloaded: list[str] = []

    def get_fps(self):
        return self.fps

    def set_fps(self, fps):
        self.fps = float(fps)

    def get_ranges(self):
        return self.ranges

    def set_ranges(self, ranges):
        self.ranges = FrameRanges(*ranges)

    def reload_input(self, node) -> bool:
        self.reloaded.append(str(node))
        return True


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A studio folder with a tool for Maya and a TM4 extension that cannot load."""
    folder = tmp_path / "studio"
    tools = folder / "plugins" / "maya" / "extension"
    tools.mkdir(parents=True)
    (tools / "rigging.py").write_text(STUDIO_TOOL)
    (tools / "set_fps.py").write_text(TM4_TOOL)
    monkeypatch.setenv("TIK_STUDIO", str(folder))
    return folder


def _session(project, handler):
    return Session(
        project["engine"], handler, launcher=lambda args, env: None, hub_finder=lambda: None
    )


def _shot(project):
    engine = project["engine"]
    engine.set_metadata(project["shot"].id, "fps", 25)
    engine.set_metadata(project["shot"].id, "start_frame", 1001)
    engine.set_metadata(project["shot"].id, "end_frame", 1100)
    engine.set_metadata(project["shot"].id, "pre_handle", 5)
    engine.set_metadata(project["shot"].id, "post_handle", 5)
    engine.set_metadata(project["shot"].id, "pre_roll", 10)


def test_extension_is_a_plugin_kind_with_menu_order_and_needs():
    class Tool(Extension):
        """Does a thing."""

        menu = "Scene"
        needs_work = True

        def run(self, context):
            return "done"

    registry = PluginRegistry()
    info = registry.register(Tool)
    assert info.kind == "extension" and info.name == "tool" and info.dcc == "*"
    assert Tool().available(ExtensionContext()) == "Open or save a work version first."
    assert Tool().available(ExtensionContext(scene={"work_id": "w"})) == ""
    assert not Tool().previews
    assert Extension.is_abstract()


def test_studio_tools_load_from_the_extension_folder_and_tm4_ones_are_skipped(studio):
    registry = PluginRegistry()
    load_plugin_folders(registry, plugin_folders(studio=studio, extra=[]), "maya")
    names = [(i.name, i.scope) for i in registry.plugins("extension", "maya")]
    assert names == [("count_nodes", "studio"), ("explodes", "studio")]
    assert not registry.errors
    (skipped,) = registry.skipped
    assert skipped.source.endswith("set_fps.py") and "Tik Manager 4 extension" in skipped.message


def test_the_tools_menu_lists_builtin_and_studio_tools_for_this_dcc(project, studio):
    handler = ToolHandler()
    session = _session(project, handler)
    listed = extensions.list_extensions(session)
    rows = {e["name"]: e for e in listed["extensions"]}
    assert [e["name"] for e in listed["extensions"]] == [
        "explodes",
        "update_all_inputs",
        "reload_inputs",
        "count_nodes",
        "apply_project_settings",
        "set_fps",
        "set_ranges",
    ]
    assert rows["count_nodes"]["menu"] == "Rigging/Checks"
    assert rows["count_nodes"]["scope"] == "studio"
    assert rows["count_nodes"]["description"].startswith("Count the scene's nodes")
    assert rows["apply_project_settings"]["scope"] == "builtin"
    # Not a work version yet: the scene tools are there but disabled, with why.
    assert not rows["set_fps"]["enabled"]
    assert rows["set_fps"]["reason"] == "Open or save a work version first."
    assert rows["set_fps"]["previews"] and rows["explodes"]["confirm"] == "Really?"
    assert listed["skipped"][0]["source"].endswith("set_fps.py")

    # A DCC with no timeline and no reload is not offered those tools at all.
    plain = extensions.list_extensions(_session(project, FakeHandler()), refresh=True)
    assert {e["name"] for e in plain["extensions"]} == {
        "update_all_inputs",
        "count_nodes",
        "explodes",
        "apply_project_settings",
    }
    assert not {e["name"]: e for e in plain["extensions"]}["apply_project_settings"]["enabled"]


TOUCHY_TOOLS = """
from tik_manager5.plugins import Extension


def touch(context):
    seen = "touched" in context.metadata or context.metadata["look"]["seen"]
    context.metadata["touched"] = True
    context.metadata["look"]["seen"] = True
    return "saw another tool's change" if seen else ""


class TouchyOne(Extension):
    name = "touchy_one"
    label = "Touchy One"
    dcc = "maya"
    available = staticmethod(touch)

    def run(self, context):
        return "ok"


class TouchyTwo(TouchyOne):
    name = "touchy_two"
    label = "Touchy Two"
"""


def test_the_tools_menu_reads_the_scene_metadata_and_settings_once(project, studio, monkeypatch):
    """One listing reads the open work's metadata and the plugin settings once for all of
    its tools, and each tool still gets a metadata of its own to change."""
    (studio / "plugins" / "maya" / "extension" / "touchy.py").write_text(TOUCHY_TOOLS)
    session = _session(project, ToolHandler())
    assert session.new_work(project["category"].id, "main").ok
    project["engine"].set_metadata(project["shot"].id, "look", {"grade": "warm", "seen": False})
    project["engine"].set_setting("plugins", "count_nodes", {"suffix": "joints"})
    calls = {"metadata": 0, "plugin_layers": 0}
    for name in calls:
        real = getattr(session, name)

        def counted(*args, _name=name, _real=real):
            calls[_name] += 1
            return _real(*args)

        monkeypatch.setattr(session, name, counted)
    listed = extensions.list_extensions(session)
    rows = {e["name"]: e for e in listed["extensions"]}
    assert len(rows) > 3 and calls == {"metadata": 1, "plugin_layers": 1}
    assert rows["touchy_one"]["enabled"] and rows["touchy_two"]["enabled"]
    assert rows["set_fps"]["enabled"] and rows["count_nodes"]["enabled"]


def test_apply_project_settings_previews_then_sets_handles_and_rolls(project):
    handler = ToolHandler()
    session = _session(project, handler)
    assert session.new_work(project["category"].id, "main", apply_metadata=False).ok
    _shot(project)

    preview = extensions.run_extension(session, "set_ranges", dry_run=True)
    assert preview.ok and len(preview.details) == 1
    assert preview.details[0].startswith("The scene's frame range is")
    assert handler.ranges == FrameRanges(1, 1, 100, 100)  # a dry run changes nothing

    both = extensions.run_extension(session, "apply_project_settings", dry_run=True)
    assert [d.split(" ")[3] for d in both.details] == ["at", "range"]

    done = extensions.run_extension(session, "set_fps")
    assert done.ok and "fps 25" in done.message and handler.ranges.start == 1
    done = extensions.run_extension(session, "set_ranges")
    assert done.ok, done.message
    # start - pre_roll - pre_handle, start - pre_handle, end + post_handle, end + post...
    assert tuple(handler.ranges) == (986, 996, 1105, 1105)
    again = extensions.run_extension(session, "apply_project_settings", dry_run=True)
    assert again.ok and again.details == [] and again.message == "Nothing to change."


def test_a_studio_tool_gets_its_settings_and_the_open_work(project, studio):
    session = _session(project, ToolHandler())
    assert session.new_work(project["category"].id, "main").ok
    project["engine"].set_setting("plugins", "count_nodes", {"suffix": "joints"})
    result = extensions.run_extension(session, "count_nodes")
    assert result.ok and result.message == "12 joints in anim_Animation_main"
    failed = extensions.run_extension(session, "explodes")
    assert not failed.ok and failed.message == "The rig is locked."
    missing = extensions.run_extension(session, "nope")
    assert not missing.ok and "There is no tool nope" in missing.message


def test_a_crashing_tool_reports_its_traceback(project, monkeypatch):
    session = _session(project, ToolHandler())
    assert session.new_work(project["category"].id, "main").ok
    monkeypatch.setattr(extensions.SetFps, "run", lambda self, ctx: 1 / 0)
    result = extensions.run_extension(session, "set_fps")
    assert not result.ok and result.message.startswith("Set FPS failed: division by zero")
    assert "ZeroDivisionError" in result.details[0]


def test_reload_one_input_and_all_inputs(project):
    handler = ToolHandler()
    session = _session(project, handler)
    handler.stamps = {"heroRN": ("pv1", 1), "camRN": ("pv2", 3)}
    one = extensions.reload_input(session, "pv2")
    assert one.ok and handler.reloaded == ["camRN"]
    assert not extensions.reload_input(session, "pv9").ok
    every = extensions.run_extension(session, "reload_inputs")
    assert every.ok and every.message == "Reloaded 2 inputs."
    cannot = extensions.reload_input(_session(project, FakeHandler()), "pv1")
    assert not cannot.ok and "cannot reload" in cannot.message


def test_update_all_inputs_is_disabled_when_everything_is_live(project):
    session = _session(project, ToolHandler())
    rows = {e["name"]: e for e in extensions.list_extensions(session)["extensions"]}
    assert rows["update_all_inputs"]["reason"] == "Every input is up to date."
    refused = extensions.run_extension(session, "update_all_inputs")
    assert not refused.ok and "up to date" in refused.message


def test_mayas_reload_all_references_skips_unloaded_ones(monkeypatch):
    calls = []
    cmds = types.SimpleNamespace(
        ls=lambda type=None: {"reference": ["heroRN", "camRN", "sharedReferenceNode"]}.get(
            type, ["cacheShape"] if type == "gpuCache" else []
        ),
        referenceQuery=lambda node, isLoaded=False, isNodeReferenced=False: (
            False if isNodeReferenced else node != "camRN"
        ),
        file=lambda loadReference=None: calls.append(("load", loadReference)),
        allNodeTypes=lambda includeAbstract=False: ["reference", "gpuCache"],
        gpuCache=lambda nodes, edit=True, refresh=True: calls.append(("gpu", tuple(nodes))),
    )
    maya = types.ModuleType("maya")
    maya.cmds = cmds
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    from tik_bridge.plugins import builtin_folders

    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders("maya"), "maya")
    info = registry.get("extension", "reload_references", "maya")
    tool = info.plugin()
    assert tool.available(ExtensionContext()) == ""
    assert tool.run(ExtensionContext()) == "Reloaded 1 reference and 1 GPU cache."
    assert calls == [("gpu", ("cacheShape",)), ("load", "heroRN")]


def test_mayas_reload_all_references_without_the_gpucache_plugin(monkeypatch):
    calls = []
    references = []

    def ls(type=None):  # as Maya: a warning while the plug-in is not loaded
        assert type != "gpuCache", "Warning: Unknown object type: gpuCache"
        return list(references) if type == "reference" else []

    cmds = types.SimpleNamespace(
        ls=ls,
        referenceQuery=lambda node, isLoaded=False, isNodeReferenced=False: not isNodeReferenced,
        file=lambda loadReference=None: calls.append(("load", loadReference)),
        allNodeTypes=lambda includeAbstract=False: ["reference"],
    )
    maya = types.ModuleType("maya")
    maya.cmds = cmds
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    from tik_bridge.plugins import builtin_folders

    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders("maya"), "maya")
    tool = registry.get("extension", "reload_references", "maya").plugin()
    assert tool.available(ExtensionContext()) == "The scene has no references or GPU caches."
    references.append("heroRN")
    assert tool.available(ExtensionContext()) == ""
    assert tool.run(ExtensionContext()) == "Reloaded 1 reference."
    assert calls == [("load", "heroRN")]


def test_mayas_reload_all_references_leaves_nested_ones_to_their_parent(monkeypatch):
    calls = []
    nested = {"hero:modelRN"}

    def reference_query(node, isLoaded=False, isNodeReferenced=False):
        return node in nested if isNodeReferenced else True

    cmds = types.SimpleNamespace(
        ls=lambda type=None: {
            "reference": ["heroRN", "hero:modelRN", "sharedReferenceNode"],
            "gpuCache": ["cacheShape"],
        }.get(type, []),
        referenceQuery=reference_query,
        file=lambda loadReference=None: calls.append(("load", loadReference)),
        allNodeTypes=lambda includeAbstract=False: ["reference", "gpuCache"],
        gpuCache=lambda nodes, edit=True, refresh=True: calls.append(("gpu", tuple(nodes))),
    )
    maya = types.ModuleType("maya")
    maya.cmds = cmds
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    from tik_bridge.plugins import builtin_folders

    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders("maya"), "maya")
    tool = registry.get("extension", "reload_references", "maya").plugin()
    # Reloading heroRN reloads the model inside it: it is not read a second time.
    assert tool.run(ExtensionContext()) == "Reloaded 1 reference and 1 GPU cache."
    assert calls == [("gpu", ("cacheShape",)), ("load", "heroRN")]


def test_the_hub_lists_and_runs_tools_through_the_dcc(tmp_path, project, studio):
    handler = ToolHandler()

    def make_session(engine, h):
        return Session(engine, h, launcher=lambda a, e: None, hub_finder=lambda: None)

    host = DccHost(handler, runtime_dir=str(tmp_path / "rt"), session_factory=make_session)
    host.start()
    try:
        client = SidecarClient.from_discovery(host.discovery, timeout=10)
        assert "dcc.run_extension" in client.call("engine.hello")["capabilities"]["methods"]
        handle = client.call("project.open", project_root=str(project["root"]))["handle"]
        listed = client.call("dcc.extensions", handle=handle)
        assert "count_nodes" in [e["name"] for e in listed["extensions"]]
        saved = client.call(
            "dcc.save_new_work", handle=handle, category_id=project["category"].id, name="m"
        )
        assert saved["ok"]
        _shot(project)
        dry = client.call("dcc.run_extension", handle=handle, name="set_fps", dry_run=True)
        assert dry["ok"]
        assert dry["details"] == ["The scene runs at 24 fps; the project says 25 fps."]
        ran = client.call("dcc.run_extension", handle=handle, name="set_fps")
        assert ran["ok"] and handler.fps == 25.0
        pv = "01900000-0000-7000-8000-0000000000aa"
        handler.stamps = {"heroRN": (pv, 1)}
        reloaded = client.call("dcc.reload_input", handle=handle, publish_version_id=pv)
        assert reloaded["ok"] and handler.reloaded == ["heroRN"]
    finally:
        host.stop()


def test_update_all_inputs_leaves_out_inputs_the_scene_no_longer_stamps(project, monkeypatch):
    """A tracked input whose stamp is gone (merged or deleted, TM5-175) has nothing to
    update: the tool neither offers nor tries it."""
    session = _session(project, ToolHandler())
    entries = [
        {
            "publish_version_id": "pv1",
            "number": 1,
            "live_number": 2,
            "label": "model",
            "out_of_date": True,
            "in_scene": False,
        },
    ]
    monkeypatch.setattr(session, "inventory", lambda: list(entries))
    tried = []

    def update_input(pv_id):
        tried.append(pv_id)
        return ActionResult("update", True, "Updated.")

    monkeypatch.setattr(session, "update_input", update_input)
    rows = {e["name"]: e for e in extensions.list_extensions(session)["extensions"]}
    assert rows["update_all_inputs"]["reason"] == "Every input is up to date."
    entries.append(
        {
            "publish_version_id": "pv2",
            "number": 3,
            "live_number": 5,
            "label": "rig",
            "out_of_date": True,
            "in_scene": True,
        }
    )
    done = extensions.run_extension(session, "update_all_inputs")
    assert done.ok and done.message == "Updated 1 input."
    assert tried == ["pv2"]
