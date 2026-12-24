"""MayaHandler against a fake ``maya.cmds`` injected into ``sys.modules``."""

from __future__ import annotations

import fnmatch
import sys
import types
from pathlib import Path

import pytest

from tik_bridge.handlers import handler_for
from tik_bridge.handlers.maya import DEFAULT_DAG_NODES, MayaHandler
from tik_bridge.session import Session


class FakeCmds:
    def __init__(self):
        self.calls: list[tuple[str, tuple, dict]] = []
        self.scene = ""
        self.modified = False
        self.batch = False
        self.dag = list(DEFAULT_DAG_NODES)
        self.render_globals = {
            "defaultRenderGlobals.imageFormat": 32,
            "defaultResolution.width": 960,
            "defaultResolution.height": 540,
            "defaultResolution.deviceAspectRatio": 960 / 540,
        }
        # node -> {"type": str, "referenced": bool, "attrs": {name: [value, locked]}}
        self.nodes: dict[str, dict] = {}
        self.references: list[str] = []
        self.ranges = {
            "animationStartTime": 1.0,
            "minTime": 1001.0,
            "maxTime": 1100.0,
            "animationEndTime": 1120.0,
        }

    def _log(self, name, args, kwargs):
        self.calls.append((name, args, kwargs))

    # -- project -------------------------------------------------------------
    workspace_root = ""

    def workspace(self, *args, **kwargs):
        self._log("workspace", args, kwargs)
        if kwargs.get("query"):
            return self.workspace_root
        self.workspace_root = args[0] + "/"
        return None

    def dirmap(self, **kwargs):
        self._log("dirmap", (), kwargs)

    def add_node(self, name, node_type="transform", referenced=False):
        # As Maya: a reference node is created locked.
        self.nodes[name] = {
            "type": node_type,
            "referenced": referenced,
            "attrs": {},
            "locked": node_type == "reference",
        }

    # -- file --------------------------------------------------------------
    def file(self, *args, **kwargs):
        self._log("file", args, kwargs)
        if kwargs.get("query"):
            if kwargs.get("reference"):
                return list(self.references)
            if kwargs.get("sceneName"):
                return self.scene
            if kwargs.get("modified"):
                return self.modified
        if "rename" in kwargs:
            self.scene = kwargs["rename"]
            return self.scene
        if kwargs.get("save"):
            Path(self.scene).write_text("//Maya " + kwargs.get("type", ""))
            self.modified = False
            return self.scene
        if kwargs.get("open"):
            self.scene = args[0]
            return self.scene
        if kwargs.get("reference"):
            ns = kwargs["namespace"]
            self.add_node(ns + "RN", "reference")
            self.add_node(ns + ":geo", referenced=True)
            return [ns + ":geo"]
        if kwargs.get("loadReference") or kwargs.get("removeReference"):
            return None
        if "modified" in kwargs:
            self.modified = kwargs["modified"]
            return None
        if kwargs.get("exportSelected"):
            Path(args[0]).write_text("//Maya selection")
            return args[0]
        if kwargs.get("i"):
            self.add_node("|imported_grp")
            self.add_node("|imported_grp|child")
            return ["|imported_grp", "|imported_grp|child"]
        raise AssertionError(f"unexpected file call {args} {kwargs}")

    def referenceQuery(self, target, **kwargs):  # noqa: N802
        if kwargs.get("nodes"):
            prefix = target[: -len("RN")] + ":"
            return [n for n in self.nodes if n.startswith(prefix)]
        if kwargs.get("filename"):
            return "/pub/" + target[: -len("RN")] + ".ma"
        if kwargs.get("referenceNode"):
            return target.split(":")[0] + "RN"
        if kwargs.get("isNodeReferenced"):
            return self.nodes[target]["referenced"]
        raise AssertionError(kwargs)

    def about(self, **kwargs):
        if kwargs.get("batch"):
            return self.batch
        if kwargs.get("majorVersion"):
            return 2025
        raise AssertionError(kwargs)

    def currentTime(self, **kwargs):  # noqa: N802
        return 1042.0

    def playbackOptions(self, **kwargs):  # noqa: N802
        if kwargs.pop("query", False):
            (key,) = kwargs
            return self.ranges[key]
        self.ranges.update(kwargs)

    # -- attributes ----------------------------------------------------------
    def getAttr(self, plug):  # noqa: N802
        if plug in self.render_globals:
            return self.render_globals[plug]
        node, attr = plug.split(".")
        return self.nodes[node]["attrs"][attr][0]

    def setAttr(self, plug, *value, **kwargs):  # noqa: N802
        self._log("setAttr", (plug, *value), kwargs)
        if plug in self.render_globals:
            # As Maya: any setAttr dirties the scene, even with the value it had.
            self.render_globals[plug] = value[0]
            self.modified = True
            return
        node, attr = plug.split(".")
        slot = self.nodes[node]["attrs"][attr]
        if "lock" in kwargs:
            slot[1] = kwargs["lock"]
            return
        if slot[1]:
            raise RuntimeError(f"{plug} is locked")
        assert kwargs.get("type") == "string"
        slot[0] = value[0]

    def addAttr(self, node, longName, dataType):  # noqa: N802, N803
        assert dataType == "string"
        if self.nodes[node].get("locked"):
            raise RuntimeError(f"'{node}' is locked so attributes may not be added to it.")
        self.nodes[node]["attrs"][longName] = [None, False]

    def lockNode(self, node, query=False, lock=None):  # noqa: N802
        if query:
            return [self.nodes[node].get("locked", False)]
        self.nodes[node]["locked"] = lock

    def attributeQuery(self, attr, node, exists):  # noqa: N802
        return attr in self.nodes[node]["attrs"]

    def nodeType(self, node):  # noqa: N802
        return self.nodes[node]["type"]

    def allNodeTypes(self, includeAbstract=False):  # noqa: N802, N803 - Maya's names
        return ["shape (abstract)", *(node["type"] for node in self.nodes.values())]

    def ls(self, *args, **kwargs):
        if kwargs.get("dag"):
            return list(self.dag)
        if kwargs.get("type"):
            return [n for n, data in self.nodes.items() if data["type"] == kwargs["type"]]
        if kwargs.get("assemblies"):
            return [n for n in self.nodes if n.count("|") == 1]
        if args and isinstance(args[0], list):
            return [n for n in args[0] if n in self.nodes]
        if args and "." in args[0]:
            pattern, attr = args[0].split(".")
            return [
                n
                for n, data in self.nodes.items()
                if attr in data["attrs"] and fnmatch.fnmatch(n.split(":")[-1], pattern)
            ]
        raise AssertionError((args, kwargs))

    def listRelatives(self, node, **kwargs):  # noqa: N802
        kind = kwargs.get("type")
        return [
            n
            for n, data in self.nodes.items()
            if n.startswith(node + "|") and (kind is None or data["type"] == kind)
        ]

    def select(self, nodes, **kwargs):
        self._log("select", (list(nodes),), kwargs)

    def delete(self, node):
        self._log("delete", (node,), {})
        self.nodes.pop(node)

    def playblast(self, **kwargs):
        self._log("playblast", (), kwargs)
        assert self.render_globals["defaultRenderGlobals.imageFormat"] == 8
        Path(kwargs["completeFilename"]).write_bytes(b"jpg")
        return kwargs["completeFilename"]


class FakeMel:
    def __init__(self):
        self.evals: list[str] = []
        self.fps = 25.0

    def eval(self, text):
        self.evals.append(text)
        if text == "currentTimeUnitToFPS":
            return self.fps
        if text.startswith("currentUnit -time "):
            value = text.split()[-1].rstrip(";").replace("fps", "")
            if value == "13":
                raise RuntimeError("bad unit")
            self.fps = float(value)
            return None
        raise AssertionError(text)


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


def test_module_imports_without_maya():
    handler = handler_for("Maya")
    assert isinstance(handler, MayaHandler)
    assert handler.file_formats == [".mb", ".ma"]


@pytest.mark.parametrize(("ext", "maya_type"), [(".ma", "mayaAscii"), (".mb", "mayaBinary")])
def test_save_as_uses_file_type(maya, tmp_path, ext, maya_type):
    cmds, _ = maya
    target = tmp_path / "shot" / ("main_v001" + ext)
    written = MayaHandler().save_as(str(target))
    assert written == str(target)
    assert ("file", (), {"rename": str(target)}) in cmds.calls
    assert ("file", (), {"save": True, "type": maya_type}) in cmds.calls
    assert target.read_text() == "//Maya " + maya_type


def test_save_as_rejects_other_formats(maya, tmp_path):
    with pytest.raises(ValueError, match=r"\.obj"):
        MayaHandler().save_as(str(tmp_path / "x.obj"))


def test_plain_save_renames_only_when_needed(maya, tmp_path):
    cmds, _ = maya
    handler = MayaHandler()
    target = tmp_path / "a.ma"
    handler.save_as(str(target))
    cmds.calls.clear()
    handler.save(str(target))
    assert [c for c in cmds.calls if "rename" in c[2]] == []
    other = tmp_path / "b.mb"
    handler.save(str(other))
    assert ("file", (), {"rename": str(other)}) in cmds.calls


def test_thumbnail_playblasts_current_frame(maya, tmp_path):
    cmds, _ = maya
    path = tmp_path / "thumbs" / "main_v001.jpg"
    assert MayaHandler().capture_thumbnail(str(path), 220, 124)
    (call,) = [c for c in cmds.calls if c[0] == "playblast"]
    kwargs = call[2]
    assert kwargs["completeFilename"] == str(path)
    assert kwargs["frame"] == [1042.0]
    assert (kwargs["width"], kwargs["height"]) == (220, 124)
    assert kwargs["format"] == "image"
    assert kwargs["viewer"] is False and kwargs["showOrnaments"] is False
    # The render globals image format is put back.
    assert cmds.render_globals["defaultRenderGlobals.imageFormat"] == 32


def test_thumbnail_keeps_a_saved_scene_unmodified(maya, tmp_path):
    """The thumbnail is taken right after a save: setting the render globals' image
    format (and putting it back) must not leave the just-saved scene dirty."""
    cmds, _ = maya
    cmds.modified = False
    assert MayaHandler().capture_thumbnail(str(tmp_path / "t.jpg"), 220, 124)
    assert cmds.modified is False


def test_thumbnail_keeps_unsaved_changes_flagged(maya, tmp_path):
    cmds, _ = maya
    cmds.modified = True
    assert MayaHandler().capture_thumbnail(str(tmp_path / "t.jpg"), 220, 124)
    assert cmds.modified is True


def test_thumbnail_skipped_in_batch(maya, tmp_path):
    cmds, _ = maya
    cmds.batch = True
    assert MayaHandler().capture_thumbnail(str(tmp_path / "t.jpg"), 10, 10) is False


def test_stamps_round_trip(maya, tmp_path):
    cmds, _ = maya
    handler = MayaHandler()
    (ref_node,) = handler.ingest(str(tmp_path / "rig.ma"), "pub-rig", 4, mode="reference")
    assert ref_node == "rigRN"
    tops = handler.ingest(str(tmp_path / "set.ma"), "pub-set", 2, mode="import")
    assert tops == ["|imported_grp"]
    # A stamp inside a referenced file belongs to the upstream publish: ignored.
    cmds.add_node("rig:upstream", referenced=True)
    cmds.nodes["rig:upstream"]["attrs"]["tikPublishVersionId"] = ["pub-model", True]
    # So does one on a reference node nested in the rig (the rig's own model input).
    cmds.add_node("rig:modelRN", "reference", referenced=True)
    cmds.nodes["rig:modelRN"]["attrs"]["tikPublishVersionId"] = ["pub-model", True]

    assert cmds.nodes["rigRN"]["attrs"]["tikPublishVersionId"] == ["pub-rig", True]
    assert cmds.nodes["rigRN"]["attrs"]["tikPublishVersionNumber"] == ["4", True]
    # Maya's reference node is locked; the stamp goes on and the node is locked again.
    assert cmds.nodes["rigRN"]["locked"] is True
    assert handler.read_input_stamps() == ["pub-rig", "pub-set"]
    assert sorted(handler.iter_input_stamps()) == [
        ("pub-rig", 4, "rigRN"),
        ("pub-set", 2, "|imported_grp"),
    ]

    # Re-stamping a locked attribute unlocks, sets and locks again.
    handler.write_input_stamp("rigRN", "pub-rig", 5)
    assert cmds.nodes["rigRN"]["attrs"]["tikPublishVersionNumber"] == ["5", True]


def test_inventory_hooks(maya, tmp_path):
    cmds, _ = maya
    handler = MayaHandler()
    (ref_node,) = handler.ingest(str(tmp_path / "rig.ma"), "pub-rig", 4, mode="reference")
    handler.write_ingest_info(ref_node, {"role": "source", "mode": "reference"})
    assert handler.ingest_info(ref_node) == {"role": "source", "mode": "reference"}
    assert handler.ingest_info("rig:geo") == {}

    handler.select_nodes([ref_node])
    assert cmds.calls[-1] == ("select", (["rig:geo"],), {"replace": True})

    assert handler.replace_input(ref_node, str(tmp_path / "rig_v005.mb"))
    path = str(tmp_path / "rig_v005.mb").replace("\\", "/")
    assert ("file", (path,), {"loadReference": "rigRN", "type": "mayaBinary"}) in cmds.calls

    cmds.add_node("|hero")
    cmds.add_node("|hero|heroCacheShape", "gpuCache")
    cmds.nodes["|hero|heroCacheShape"]["attrs"]["cacheFileName"] = ["old.abc", False]
    assert handler.replace_input("|hero", "/pub/hero_v002.abc")
    assert cmds.nodes["|hero|heroCacheShape"]["attrs"]["cacheFileName"][0] == "/pub/hero_v002.abc"
    (top,) = handler.ingest(str(tmp_path / "set.ma"), "pub-set", 2, mode="import")
    assert not handler.replace_input(top, "/pub/set_v003.ma")  # an import cannot repath

    handler.remove_input(ref_node)
    assert ("file", ("/pub/rig.ma",), {"removeReference": True}) in cmds.calls
    handler.remove_input("|hero")
    assert "|hero" not in cmds.nodes


def test_read_input_paths(maya):
    cmds, _ = maya
    cmds.references = ["/pub/rig.ma", "/pub/rig.ma{1}"]
    cmds.add_node("|hero|heroShape", "gpuCache")
    cmds.nodes["|hero|heroShape"]["attrs"]["cacheFileName"] = ["/pub/hero.abc", True]
    cmds.add_node("rig:cache", "gpuCache", referenced=True)  # the rig's own input
    cmds.add_node("crowd_abc", "AlembicNode")
    cmds.nodes["crowd_abc"]["attrs"]["abc_File"] = ["/pub/crowd.abc", True]
    assert MayaHandler().read_input_paths() == [
        "/pub/rig.ma",
        "/pub/rig.ma",
        "/pub/hero.abc",
        "/pub/crowd.abc",
    ]


def test_read_input_paths_never_asks_for_a_type_whose_plugin_is_not_loaded(maya):
    cmds, _ = maya
    cmds.references = ["/pub/rig.ma"]
    cmds.add_node("|hero|heroShape", "gpuCache")
    cmds.nodes["|hero|heroShape"]["attrs"]["cacheFileName"] = ["/pub/hero.abc", True]
    ls = cmds.ls

    def strict_ls(*args, **kwargs):  # Maya prints a warning the artist sees, raising nothing
        assert kwargs.get("type") != "AlembicNode", "Warning: Unknown object type: AlembicNode"
        return ls(*args, **kwargs)

    cmds.allNodeTypes = lambda includeAbstract=False: ["shape (abstract)", "gpuCache"]

    cmds.ls = strict_ls
    assert MayaHandler().read_input_paths() == ["/pub/rig.ma", "/pub/hero.abc"]


def test_modified_scene_detection(maya):
    cmds, _ = maya
    handler = MayaHandler()
    cmds.modified = True
    assert handler.is_modified() is False  # untitled and empty, as TM4
    cmds.dag.append("pCube1")
    assert handler.is_modified() is True
    assert handler.current_scene() is None


def test_ranges_and_fps(maya):
    cmds, mel = maya
    handler = MayaHandler()
    ranges = handler.get_ranges()
    assert ranges.to_list() == [1.0, 1001.0, 1100.0, 1120.0]
    handler.set_ranges([0, 1, 50, 60])
    assert cmds.ranges["maxTime"] == 50
    assert handler.get_fps() == 25.0
    handler.set_fps(24.0)
    assert mel.evals[-1] == "currentUnit -time 24fps;"
    handler.set_fps(29.97)
    assert mel.evals[-1] == "currentUnit -time 29.97fps;"
    with pytest.raises(ValueError):
        handler.set_fps(13)
    assert handler.dcc_version == "2025"
    assert handler.version() == "2025"


def test_session_over_maya_handler(maya, project):
    cmds, _ = maya
    handler = MayaHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "main", "from maya")
    assert result.ok, result.message
    work_version = result.work_version
    assert work_version.body["dcc_version"] == "2025"
    assert work_version.body["thumbnail"]
    assert Path(cmds.scene).name == "anim_Animation_main_v001.mb"
    assert session.context().label == "anim / Animation / v001, yours"


def test_an_ma_work_keeps_saving_as_ma(maya, project):
    cmds, _ = maya
    session = Session(project["engine"], MayaHandler())
    result = session.new_work(project["category"].id, "main", "ascii", file_format=".ma")
    assert result.ok, result.message
    assert Path(cmds.scene).name == "anim_Animation_main_v001.ma"
    result = session.increment_version("next")
    assert result.ok, result.message
    assert Path(cmds.scene).name == "anim_Animation_main_v002.ma"
    assert result.work_version.body["file_format"] == ".ma"


def test_new_work_takes_the_project_metadata_and_saves_check_it(maya, project):
    """TM4's metadata on a Maya scene: Save New Work applies the fps, frame range and
    resolution the task inherits; New Version only reports what differs."""
    cmds, mel = maya
    engine = project["engine"]
    proj = engine.index.records("project")[0]
    engine.set_metadata(proj.id, "fps", 24)
    engine.set_metadata(proj.id, "resolution", [2048, 858])
    engine.set_metadata(proj.id, "start_frame", 1001)
    engine.set_metadata(proj.id, "end_frame", 1100)
    engine.set_metadata(project["shot"].id, "end_frame", 1050)  # the shot is shorter
    session = Session(engine, MayaHandler())

    result = session.new_work(project["category"].id, "main", "from maya")
    assert result.ok, result.message
    # The quick checks' line (TM5-108) depends on what the fake cmds can answer.
    assert [d for d in result.details if " issue" not in d] == [
        "Set the Maya project to " + str(engine.project_root).replace("\\", "/"),
        "Set fps 24",
        "Set frame range 1001-1050",
        "Set resolution 2048x858",
    ]
    assert cmds.workspace_root.rstrip("/") == str(engine.project_root).replace("\\", "/")
    assert mel.fps == 24.0 and "currentUnit -time 24fps;" in mel.evals
    assert cmds.ranges == {
        "animationStartTime": 1001.0,
        "minTime": 1001.0,
        "maxTime": 1050.0,
        "animationEndTime": 1050.0,
    }
    assert (
        cmds.render_globals["defaultResolution.width"],
        cmds.render_globals["defaultResolution.height"],
    ) == (2048, 858)

    # The artist changes the scene; the next version warns, as TM4's pre-check does.
    mel.fps = 30.0
    cmds.ranges["animationEndTime"] = 1080.0
    result = session.increment_version("longer")
    assert result.ok, result.message
    assert [d for d in result.details if " issue" not in d] == [
        "The scene runs at 30 fps; the project says 24 fps.",
        "The scene's frame range is 1001-1050 (animation 1001-1080); the project says "
        "1001-1050 (animation 1001-1050).",
    ]
    assert mel.fps == 30.0  # nothing was changed behind the artist's back

    # Opting out leaves the scene as it is.
    result = session.new_work(project["category"].id, "keep", apply_metadata=False)
    assert result.ok and mel.fps == 30.0
    assert [d for d in result.details if " issue" not in d] == []


def test_export_selection_keeps_the_open_scene(maya, tmp_path, monkeypatch):
    cmds, _ = maya
    cmds.scene = str(tmp_path / "open.ma")
    picked: list[str] = []
    monkeypatch.setattr(
        cmds, "ls", lambda *a, **k: list(picked) if k.get("selection") else [], raising=False
    )
    handler = MayaHandler()
    assert handler.can_save_selection
    target = tmp_path / "props" / "props_v001.mb"
    with pytest.raises(RuntimeError, match="Nothing is selected"):
        handler.save_selection(str(target))
    picked.append("|lamp")
    assert handler.save_selection(str(target)) == str(target)
    call = cmds.calls[-1]
    assert call[1] == (str(target),) and call[2]["exportSelected"] is True
    assert call[2]["type"] == "mayaBinary" and call[2]["preserveReferences"] is True
    assert cmds.scene == str(tmp_path / "open.ma")  # not renamed


def test_shelf_new_version_and_publish_open_the_hubs_dialog(maya, project, monkeypatch, hubs):
    """The shelf's New Version and Publish Scene open only the hub's dialog in front of
    Maya; batch Maya, or notes given, runs them here."""
    from tik_bridge.maya_setup import launch

    cmds, _ = maya
    monkeypatch.setitem(launch._STATE, "dialog", None)
    monkeypatch.setattr(launch, "host", lambda: types.SimpleNamespace(runtime_dir="rt"))
    monkeypatch.setattr(launch, "_flash", lambda message: None)
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    session = Session(project["engine"], MayaHandler())
    assert session.new_work(project["category"].id, "main", "first").ok
    assert launch.run_action("publish").ok
    assert hubs.started[-1][0][-4:] == ["--runtime-dir", "rt", "--dialog", "publish"]
    assert launch.run_action("increment_version") is None  # one dialog at a time
    hubs.running = False
    assert launch.run_action("increment_version").ok
    assert hubs.dialogs() == ["publish", "increment"]
    result = launch.run_action("increment_version", "scripted")
    assert result.ok and result.work_version.body["notes"] == "scripted"
    cmds.batch = True
    result = launch.run_action("increment_version")  # batch: no dialog, empty notes
    assert result.ok and len(hubs.started) == 2


def test_shelf_send_to_review_opens_the_hubs_dialog(maya, project, monkeypatch, hubs):
    from tik_bridge.maya_setup import launch

    cmds, _ = maya
    told = []
    monkeypatch.setitem(launch._STATE, "dialog", None)
    monkeypatch.setattr(launch, "host", lambda: types.SimpleNamespace(runtime_dir="rt"))
    monkeypatch.setattr(launch, "_flash", lambda message: None)
    monkeypatch.setattr(launch, "_tell", told.append)
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    assert launch.run_action("send_to_review") is None
    assert told == ["Save the scene as a work first."] and hubs.started == []
    session = Session(project["engine"], MayaHandler())
    assert session.new_work(project["category"].id, "main", "first").ok
    assert launch.run_action("send_to_review").ok
    assert hubs.started[-1][0][-4:] == ["--runtime-dir", "rt", "--dialog", "review"]
    assert not MayaHandler().current_scene().endswith("_v002.ma")
    cmds.batch = True
    assert not launch.run_action("send_to_review").ok  # no window, no dialog: says so
    assert len(told) == 2 and len(hubs.started) == 1


def test_a_new_or_opened_scene_drops_the_held_inputs(maya, monkeypatch):
    """File > New and File > Open replace the scene the held ingests went into; a save
    keeps it (TM5-175)."""
    from tik_bridge.maya_setup import launch

    callbacks = {}

    def add_callback(kind, fn):
        callbacks[kind] = fn
        return len(callbacks)

    scene_message = types.SimpleNamespace(
        kAfterOpen="open", kAfterSave="save", kAfterNew="new", addCallback=add_callback
    )
    open_maya = types.ModuleType("maya.OpenMaya")
    open_maya.MSceneMessage = scene_message
    sys.modules["maya"].OpenMaya = open_maya
    monkeypatch.setitem(sys.modules, "maya.OpenMaya", open_maya)
    monkeypatch.setitem(launch._STATE, "callbacks", [])
    calls = []
    started = types.SimpleNamespace(
        scene_replaced=lambda: calls.append("replaced"), notify=lambda: calls.append("notify")
    )
    launch._watch_scene(started)
    assert sorted(callbacks) == ["new", "open", "save"]
    callbacks["save"]()
    assert calls == ["notify"]
    calls.clear()
    callbacks["new"](None)
    callbacks["open"](None)
    assert calls == ["replaced", "notify", "replaced", "notify"]
