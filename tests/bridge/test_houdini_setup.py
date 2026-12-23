"""Houdini attached to the hub (TM5-46): the handler's scene-inventory methods, ``$JOB``,
the startup callbacks, the launcher and the Tik Import loader nodes, against the fake
``hou`` in ``fake_hou`` and a real FileStore project."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from tik_bridge.handlers.houdini import (
    STAMP_ID_PARM,
    STAMP_NUMBER_PARM,
    HoudiniHandler,
    set_job,
)
from tik_bridge.houdini_setup import launch, loaders, menu, startup
from tik_bridge.session import Session
from tik_manager5.plugins import ExtractedElement

from .fake_hou import Node, Parm, geo_object, make_hou


@pytest.fixture
def hou(monkeypatch):
    module = make_hou()
    monkeypatch.setitem(sys.modules, "hou", module)
    monkeypatch.delenv("JOB", raising=False)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    loaders._ENGINES.clear()
    loaders._MENU_MISSES.clear()
    return module


@pytest.fixture
def deferred(monkeypatch):
    """A fake ``hdefereval`` that runs at once and records what ran."""
    module = types.ModuleType("hdefereval")
    module.ran = []

    def run(fn):
        module.ran.append(fn.__name__)
        return fn()

    module.executeDeferred = run
    module.executeInMainThreadWithResult = run
    monkeypatch.setitem(sys.modules, "hdefereval", module)
    return module


# -- the handler's scene inventory ------------------------------------------------------


def test_inventory_methods_on_loader_nodes(hou, tmp_path):
    handler = HoudiniHandler()
    hou.env["JOB"] = str(tmp_path)
    abc = tmp_path / "hero_v001.abc"
    (sop,) = handler.ingest(str(abc), "pv-1", 1)
    handler.write_ingest_info(sop, {"role": "alembic", "mode": "import", "ingestor": "alembic"})
    assert handler.ingest_info(sop) == {"role": "alembic", "mode": "import", "ingestor": "alembic"}
    assert handler.ingest_info("/obj") == {}
    assert handler.read_input_paths() == [str(abc)]

    v2 = tmp_path / "hero_v002.abc"
    assert handler.replace_input(sop, str(v2)) is True
    assert hou.nodes[sop].parm("fileName").unexpandedString() == "$JOB/hero_v002.abc"
    # A bundle's folder or a TM4 range is not one file: the session brings it in again.
    assert handler.replace_input(sop, str(tmp_path)) is False
    assert handler.replace_input(sop, str(tmp_path / "cam.1001-1100#.bgeo.sc")) is False
    assert hou.nodes[sop].parm("fileName").unexpandedString() == "$JOB/hero_v002.abc"
    merged = handler.ingest(str(tmp_path / "fx.hip"), "pv-2", 1)
    assert handler.replace_input(merged[0], str(v2)) is False

    handler.select_nodes([sop])
    assert hou.nodes[sop].selected
    handler.remove_input(sop)
    assert sop not in hou.nodes
    assert "/obj/hero_v001" not in hou.nodes  # its geometry object went with it
    with pytest.raises(LookupError):
        handler.remove_input("/obj/nothing")


def test_set_job(hou, monkeypatch, tmp_path):
    assert set_job("") is False
    assert set_job("C:\\proj\\") is True
    assert hou.env["JOB"] == "C:/proj"
    import os

    assert os.environ["JOB"] == "C:/proj"


# -- startup: $JOB, callbacks, loaders ----------------------------------------------------


def test_startup_sets_job_and_follows_scene_events(hou, deferred, monkeypatch, project):
    calls = []
    monkeypatch.setattr(loaders, "ensure_assets", lambda build=True: calls.append("assets"))
    monkeypatch.setattr(loaders, "refresh_scene", lambda: calls.append("refresh") or 0)
    monkeypatch.setattr(launch, "notify", lambda: calls.append("notify"))
    monkeypatch.setattr(launch, "scene_replaced", lambda: calls.append("replaced"))
    monkeypatch.setattr(startup, "_STATE", {"registered": False})
    monkeypatch.setenv("TIK_PROJECT_ROOT", "/studio/fallback")

    startup.run()
    startup.run()  # registers once
    assert len(hou.hipFile.callbacks) == 1
    assert hou.env["JOB"] == "/studio/fallback"  # untitled scene: the environment's
    assert calls == ["assets", "assets"]
    # Each start also serves a hub that launched this Houdini (TM5-174); none did here.
    assert deferred.ran == ["_ensure_assets", "_attach_on_start"] * 2

    calls.clear()
    scene = Path(project["root"]) / "shots" / "a.hip"
    scene.parent.mkdir()
    hou.hipFile.load(str(scene))
    assert hou.env["JOB"] == str(project["root"]).replace("\\", "/")
    assert calls == ["refresh", "replaced", "notify"]
    calls.clear()
    hou.hipFile.fire("AfterSave")  # the same scene: what it holds stays
    hou.hipFile.fire("AfterMerge")  # not an event Tik Manager follows
    assert calls == ["notify"]
    calls.clear()
    hou.hipFile.fire("AfterClear")  # File > New
    assert calls == ["replaced", "notify"]


def test_startup_in_hython_never_builds_loaders(hou, monkeypatch, capsys):
    # Building the asset inside pythonrc.py segfaults hython 20.5: install only.
    hou.ui_available = False
    built = []
    monkeypatch.setattr(loaders, "ensure_assets", lambda build=True: built.append(build))
    monkeypatch.setattr(startup, "_STATE", {"registered": False})
    startup.run()
    assert built == [False]
    assert "built on the first start of Houdini" in capsys.readouterr().out


def test_startup_survives_a_failing_loader_build(hou, monkeypatch, capsys):
    hou.ui_available = False

    def broken(build=True):
        raise RuntimeError("no license")

    monkeypatch.setattr(loaders, "ensure_assets", broken)
    monkeypatch.setattr(startup, "_STATE", {"registered": False})
    startup.run()
    assert "could not install the Tik Import nodes: no license" in capsys.readouterr().out


def test_generated_files_include_pythonrc_for_each_python():
    from tik_bridge import houdini_setup

    here = Path(houdini_setup.HOUDINI_DIR)
    for rel, text in menu.generated_files():
        assert (here / rel).read_text() == text, rel
    rcs = [rel for rel, _t in menu.generated_files() if rel.endswith("pythonrc.py")]
    assert len(rcs) == len(menu.PYTHON_VERSIONS)
    compile(menu.PYTHONRC, "pythonrc.py", "exec")
    from tik_bridge import icons

    for _name, _label, icon, _command in menu.ITEMS:
        # the one icon folder the package points TIK_ICONS at: no copy in houdini/
        assert Path(icons.path(icon)).is_file()
        assert not (here / "config" / "Icons" / icon).exists()
        assert f"$TIK_ICONS/{icon}" in menu.shelf_xml()
    assert [label for _n, label, _i, _c in menu.ITEMS] == [
        "Tik Manager",
        "New Version",
        "Publish Scene",
        "Send to Review",
    ]


# -- the launcher ---------------------------------------------------------------------------


def test_show_hub_starts_the_host_and_attaches_the_hub(hou, deferred, monkeypatch, tmp_path):
    started = []

    class FakeHost:
        runtime_dir = str(tmp_path / "run")

        def __init__(self, handler, call_in_main, runtime_dir=None, window_handle=None):
            started.append((handler.name, call_in_main, window_handle))
            if runtime_dir:
                self.runtime_dir = runtime_dir
            self.raised = 0
            self.notified = 0

        def start(self):
            return self

        def request_raise(self):
            self.raised += 1

        def hub_attached(self):
            return False

        def heard(self, seq):
            return True  # the running hub answers the raise

        def notify(self):
            self.notified += 1

    import tik_bridge.dcc_host as dcc_host
    from tik_bridge import session as session_module

    monkeypatch.setattr(dcc_host, "DccHost", FakeHost)
    monkeypatch.setattr(launch.ATTACH, "started", None)
    monkeypatch.setattr(launch.ATTACH, "hub", None)
    seen = []

    def fake_launch_hub(root, runtime_dir, launcher, focus_id=None):
        seen.append((root, runtime_dir))
        launch.ATTACH.hub = types.SimpleNamespace(poll=lambda: None)
        return types.SimpleNamespace(ok=True, message="")

    monkeypatch.setattr(session_module, "launch_hub", fake_launch_hub)
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(tmp_path))
    statuses = []
    hou.ui.setStatusMessage = statuses.append

    launch.show_hub()
    assert started[0][0] == "houdini"
    assert started[0][1] is launch._call_in_main
    assert seen == [(str(tmp_path), str(tmp_path / "run"))]
    assert statuses == ["Tik Manager: Opening Tik Manager..."]
    launch.show_hub()  # running: raise it
    assert launch.ATTACH.started.raised == 1
    launch.notify()
    assert launch.ATTACH.started.notified == 1
    assert launch._call_in_main(lambda: 42) == 42
    assert deferred.ran == ["<lambda>"]


def test_run_action_outside_a_project_only_warns(hou, monkeypatch):
    messages = []
    hou.ui.displayMessage = lambda message, title="": messages.append(message)
    monkeypatch.setattr(launch.ATTACH, "show_hub", lambda: "hub")
    assert launch.run_action("publish") is None  # the warning only, no hub
    assert "not a Tik Manager work version" in messages[0]
    with pytest.raises(ValueError):
        launch.run_action("explode")


def test_new_version_from_the_shelf(hou, monkeypatch, project, hubs):
    session = Session(project["engine"], HoudiniHandler())
    assert session.new_work(project["category"].id, "main", "first").ok
    hou.hipFile.dirty = True
    hou.ui.readInput = lambda *a, **k: (0, "from the shelf")
    hou.ui.setStatusMessage = lambda message: None
    monkeypatch.setattr(launch.ATTACH, "started", None)
    monkeypatch.setattr(launch.ATTACH, "host", lambda: types.SimpleNamespace(runtime_dir="run"))
    assert launch.run_action("increment_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"] and "run" in hubs.started[0][0]
    no_hub = types.SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.run_action("increment_version")  # no hub: Houdini's prompt still saves
    assert result.ok, result.message
    assert result.work_version.body["notes"] == "from the shelf"
    assert hou.hipFile.path().endswith("_v002.hip")
    hou.ui.readInput = lambda *a, **k: (1, "")
    assert launch.run_action("increment_version") is None  # cancelled


# -- Tik Import loaders --------------------------------------------------------------------


@pytest.fixture
def published(hou, project):
    """hero (Model) with v001 promoted, v002 live; each an Alembic and a USD."""
    engine = project["engine"]
    hou.env["JOB"] = Path(project["root"]).as_posix()  # as the startup sets it
    session = Session(engine, HoudiniHandler())
    made = session.new_work(project["category"].id, "hero", "model")
    assert made.ok, made.message
    versions = []
    for number in (1, 2):

        def extract(directory, number=number):
            abc = directory / "hero.abc"
            abc.write_text(f"abc v{number}")
            usd = directory / "hero.usd"
            usd.write_text(f"usd v{number}")
            return [ExtractedElement("alembic", abc), ExtractedElement("usd", usd)]

        versions.append(engine.publish(made.work_version.id, extract, "alembic"))
    engine.promote_publish_version(versions[0].id)
    return {
        "engine": engine,
        "versions": versions,
        "publish_id": versions[0].parent_id,
        "work_version_id": made.work_version.id,
    }


def loader(hou, path, type_name=loaders.SOP_TYPE, **values):
    node = Node(hou, path, type_name)
    defaults = {
        "tik_project": "$JOB",
        "tik_publish_id": "",
        "tik_label": "",
        "tik_follow": "live",
        "tik_number": 1,
        "tik_element": "",
        "tik_resolved": "",
        "tik_abc_file": "",
        "tik_usd_file": "",
        "tik_geo_file": "",
        "tik_reader": 0,
    }
    defaults.update(values)
    for name, value in defaults.items():
        node.parms[name] = Parm(value, node=node, name=name)
    return node


def test_loader_follows_live_promoted_or_a_pinned_number(hou, published):
    pid = published["publish_id"]
    v1, v2 = published["versions"]
    node = loader(hou, "/obj/geo1/tik_import1", tik_publish_id=pid)
    assert loaders.is_loader(node)
    assert loaders.update(node) == ""
    assert node.parm("tik_abc_file").unexpandedString().startswith("$JOB/")
    assert node.parm("tik_abc_file").eval().endswith("v002/hero.abc")
    assert node.parm("tik_reader").eval() == 0
    assert node.parm("tik_resolved").eval().startswith("v002  ")
    assert node.parm(STAMP_ID_PARM).eval() == v2.id
    assert node.parm(STAMP_NUMBER_PARM).eval() == "2"
    assert HoudiniHandler().ingest_info(node.path()) == {
        "role": "alembic",
        "mode": "reference",
        "ingestor": "tik_sop_import",
        "follows": "live",
    }

    node.parm("tik_follow").set("promoted")
    loaders.on_parm_changed({"node": node})
    assert node.parm("tik_abc_file").eval().endswith("v001/hero.abc")
    assert node.parm(STAMP_ID_PARM).eval() == v1.id

    node.parm("tik_follow").set("pinned")
    node.parm("tik_number").set(2)
    node.parm("tik_element").set("usd")
    loaders.update(node)
    assert node.parm("tik_usd_file").eval().endswith("v002/hero.usd")
    assert node.parm("tik_abc_file").eval() == ""  # one reader at a time
    assert node.parm("tik_reader").eval() == 1


def test_loader_problems_show_on_the_node(hou, published):
    node = loader(hou, "/obj/geo1/tik_import1")
    assert loaders.update(node) == "Pick a publish."
    assert node.parm("tik_resolved").eval() == "(!) Pick a publish."
    node.parm("tik_publish_id").set(published["publish_id"])
    node.parm("tik_follow").set("pinned")
    node.parm("tik_number").set(9)
    assert "v009" in loaders.update(node)
    lop = loader(
        hou, "/stage/tik_import1", loaders.LOP_TYPE, tik_publish_id=published["publish_id"]
    )
    assert "reads USD" in loaders.update(lop)
    lop.parm("tik_element").set("usd")
    assert loaders.update(lop) == ""
    assert lop.parm("tik_usd_file").eval().endswith("v002/hero.usd")


def test_pick_publish_leaves_out_publishes_under_deleted_records(published, project):
    """Deletion does not cascade: a publish under a deleted shot or work is not offered."""
    engine = published["engine"]
    assert loaders.publish_choices(engine)
    engine.delete(project["shot"].id)
    assert loaders.publish_choices(engine) == {}
    engine.restore(project["shot"].id)
    assert list(loaders.publish_choices(engine).values()) == [published["publish_id"]]
    work_id = engine.index.get(published["work_version_id"]).parent_id
    engine.delete_work(work_id)
    assert loaders.publish_choices(engine) == {}


def test_loader_menus_and_picking(hou, published):
    node = loader(hou, "/obj/geo1/tik_import1")
    assert loaders.element_menu(node) == ["", "Entry element"]
    choices = loaders.publish_choices(published["engine"])
    assert list(choices.values()) == [published["publish_id"]]
    (label,) = choices
    assert label == "SEQ01/SH010/anim/Animation/anim_Animation_hero"
    hou.ui.selectFromTree = lambda items, **kwargs: [items[0]]
    assert loaders.pick({"node": node}) == published["publish_id"]
    assert node.parm("tik_label").eval() == label
    assert loaders.element_menu(node) == [
        "",
        "Entry element",
        "alembic",
        "alembic (hero.abc)",
        "usd",
        "usd (hero.usd)",
    ]
    hou.ui.selectFromTree = lambda items, **kwargs: []
    assert loaders.pick({"node": node}) is None


def test_scene_refresh_and_inventory_update(hou, published):
    pid = published["publish_id"]
    v1, v2 = published["versions"]
    geo_object(hou, "geo1")
    live = loader(hou, "/obj/geo1/live", tik_publish_id=pid)
    pinned = loader(hou, "/obj/geo1/pinned", tik_publish_id=pid, tik_follow="pinned")
    assert loaders.refresh_scene() == 1
    assert live.parm(STAMP_ID_PARM).eval() == v2.id
    assert pinned.parm(STAMP_ID_PARM) is None

    # The inventory moves the live loader to v001: it pins it there.
    engine = published["engine"]
    v1_abc = str(engine.ctx.abs_path(v1.body["elements"][0]["path"]))
    assert HoudiniHandler().replace_input(live.path(), v1_abc) is True
    assert live.parm("tik_follow").eval() == "pinned"
    assert live.parm("tik_number").eval() == 1
    assert live.parm(STAMP_ID_PARM).eval() == v1.id
    assert HoudiniHandler().replace_input(live.path(), "/elsewhere/x.abc") is False


def test_inventory_update_keeps_a_loader_following_the_live_folder(hou, published, monkeypatch):
    # With Stable paths on, the inventory hands a LIVE loader the LIVE folder's file: the
    # loader re-resolves in place (no remove, no re-ingest through a plugin it is not).
    from tik_manager5.engine import stable_paths as sp

    engine, pid = published["engine"], published["publish_id"]
    v1, v2 = published["versions"]
    engine.set_setting("publish", "stable_paths", "live")
    engine.publishing.refresh_stable_paths(pid)
    geo_object(hou, "geo1")
    live = loader(hou, "/obj/geo1/live", tik_publish_id=pid)
    assert loaders.update(live) == ""
    held = sp.read_stable(engine.publishing.stable_dir(pid), "live")["elements"]["alembic"]
    in_live = str(Path(engine.publishing.stable_dir(pid)) / "LIVE" / held["path"])
    assert HoudiniHandler().replace_input(live.path(), in_live) is True
    assert live.parm("tik_follow").eval() == "live"
    assert live.parm(STAMP_ID_PARM).eval() == v2.id

    # The same through the session, from a stale v001 stamp.
    handler = HoudiniHandler()
    handler.write_input_stamp(live.path(), v1.id, 1)
    result = Session(engine, handler).update_input(v1.id)
    assert result.ok, result.message
    assert live.path() in hou.nodes
    assert live.parm("tik_follow").eval() == "live"
    assert live.parm(STAMP_ID_PARM).eval() == v2.id

    # A loader that cannot move in place is never removed: no ingestor brings it back.
    monkeypatch.setattr(loaders, "retarget", lambda node, abs_path: False)
    handler.write_input_stamp(live.path(), v1.id, 1)
    result = Session(engine, handler).update_input(v1.id)
    assert not result.ok and "in place" in result.message
    assert live.path() in hou.nodes


def test_loader_reads_this_machines_local_copy(hou, published, tmp_path):
    pid = published["publish_id"]
    v1, v2 = published["versions"]
    engine = loaders.engine_for(str(published["engine"].project_root))
    local = tmp_path / "local"
    engine.ctx.locator = lambda record, rel: local / rel
    geo_object(hou, "geo1")
    node = loader(hou, "/obj/geo1/live", tik_publish_id=pid)
    v2_rel = v2.body["elements"][0]["path"]
    assert loaders.resolve(node)[2] == str(local / v2_rel)
    assert loaders.update(node) == ""
    # Houdini parms get forward slashes on every OS.
    assert node.parm("tik_abc_file").eval() == (local / v2_rel).as_posix()

    # The inventory passes the local copy's path (session._element): it pins v001.
    v1_rel = v1.body["elements"][0]["path"]
    assert HoudiniHandler().replace_input(node.path(), str(local / v1_rel)) is True
    assert node.parm("tik_follow").eval() == "pinned"
    assert node.parm("tik_number").eval() == 1
    # The share's path still names a version too.
    node.parm("tik_follow").set("live")
    assert HoudiniHandler().replace_input(node.path(), str(engine.ctx.abs_path(v1_rel))) is True
    assert node.parm(STAMP_ID_PARM).eval() == v1.id


def count_refreshes(monkeypatch):
    from tik_manager5.engine.index import ProjectIndex

    calls = []
    real = ProjectIndex.refresh

    def counted(self):
        calls.append(self)
        return real(self)

    monkeypatch.setattr(ProjectIndex, "refresh", counted)
    return calls


def test_scene_refresh_reads_the_share_once_per_project(hou, published, monkeypatch):
    pid = published["publish_id"]
    v1, v2 = published["versions"]
    geo_object(hou, "geo1")
    nodes = [loader(hou, f"/obj/geo1/live{n}", tik_publish_id=pid) for n in range(3)]
    loader(hou, "/obj/geo1/pinned", tik_publish_id=pid, tik_follow="pinned")
    promoted = loader(hou, "/obj/geo1/promoted", tik_publish_id=pid, tik_follow="promoted")
    loaders.update(nodes[0])  # opens the loaders' engine
    calls = count_refreshes(monkeypatch)
    assert loaders.refresh_scene() == 4
    assert len(calls) == 1
    assert [n.parm(STAMP_ID_PARM).eval() for n in nodes] == [v2.id] * 3
    assert promoted.parm(STAMP_ID_PARM).eval() == v1.id

    # The inventory's Update resolves once, then repaths without a second refresh.
    del calls[:]
    v1_abc = str(published["engine"].ctx.abs_path(v1.body["elements"][0]["path"]))
    assert HoudiniHandler().replace_input(nodes[0].path(), v1_abc) is True
    assert len(calls) == 1
    assert nodes[0].parm("tik_follow").eval() == "pinned"
    assert nodes[0].parm(STAMP_ID_PARM).eval() == v1.id


def test_element_menu_does_not_refresh_once_resolved(hou, published, monkeypatch):
    node = loader(hou, "/obj/geo1/tik_import1", tik_publish_id=published["publish_id"])
    assert loaders.update(node) == ""
    calls = count_refreshes(monkeypatch)
    roles = ["", "Entry element", "alembic", "alembic (hero.abc)", "usd", "usd (hero.usd)"]
    assert loaders.element_menu(node) == roles
    assert loaders.element_menu(node) == roles
    assert calls == []

    # An index that does not hold the version yet refreshes once for the menu.
    def extract(directory):
        abc = directory / "hero.abc"
        abc.write_text("abc v3")
        return [ExtractedElement("alembic", abc)]

    v3 = published["engine"].publish(published["work_version_id"], extract, "alembic")
    del calls[:]  # the publishing engine's own refreshes
    node.parm("tik_follow").set("pinned")
    node.parm("tik_number").set(v3.body["number"])
    assert loaders.element_menu(node) == ["", "Entry element", "alembic", "alembic (hero.abc)"]
    assert len(calls) == 1


def test_element_menu_that_cannot_resolve_refreshes_at_most_once_per_window(
    hou, published, monkeypatch
):
    clock = [1000.0]
    monkeypatch.setattr(loaders, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))
    node = loader(
        hou,
        "/obj/geo1/tik_import1",
        tik_publish_id=published["publish_id"],
        tik_follow="pinned",
        tik_number=3,
    )
    assert "v003" in loaders.update(node)
    calls = count_refreshes(monkeypatch)
    for _ in range(5):  # Houdini redraws: one read of the share, not five
        assert loaders.element_menu(node) == ["", "Entry element"]
    assert len(calls) == 1

    # Another machine publishes v003: the menu shows it once the window has passed.
    def extract(directory):
        abc = directory / "hero.abc"
        abc.write_text("abc v3")
        return [ExtractedElement("alembic", abc)]

    published["engine"].publish(published["work_version_id"], extract, "alembic")
    del calls[:]
    assert loaders.element_menu(node) == ["", "Entry element"]
    assert calls == []
    clock[0] += loaders.MENU_RETRY_SECONDS
    assert loaders.element_menu(node) == ["", "Entry element", "alembic", "alembic (hero.abc)"]
    assert len(calls) == 1

    # Changing a parameter retries at once; a resolved menu forgets the miss.
    node.parm("tik_number").set(9)
    assert loaders.element_menu(node) == ["", "Entry element"]
    node.parm("tik_number").set(3)
    assert loaders.element_menu(node) == ["", "Entry element", "alembic", "alembic (hero.abc)"]
    assert len(calls) == 2
    assert loaders._MENU_MISSES == {}


def test_inventory_update_skips_versions_without_the_element(hou, project):
    # v001 has no USD; a USD loader on v002 still moves to v003 instead of being replaced.
    engine = project["engine"]
    hou.env["JOB"] = Path(project["root"]).as_posix()  # as the startup sets it
    session = Session(engine, HoudiniHandler())
    made = session.new_work(project["category"].id, "hero", "model")
    assert made.ok, made.message
    versions = []
    for number in (1, 2, 3):

        def extract(directory, number=number):
            abc = directory / "hero.abc"
            abc.write_text(f"abc v{number}")
            elements = [ExtractedElement("alembic", abc)]
            if number > 1:
                usd = directory / "hero.usd"
                usd.write_text(f"usd v{number}")
                elements.append(ExtractedElement("usd", usd))
            return elements

        versions.append(engine.publish(made.work_version.id, extract, "alembic"))
    lop = loader(
        hou,
        "/stage/tik_import1",
        loaders.LOP_TYPE,
        tik_publish_id=versions[0].parent_id,
        tik_follow="pinned",
        tik_number=2,
        tik_element="usd",
    )
    assert loaders.update(lop) == ""
    v3_usd = str(engine.ctx.abs_path(versions[2].body["elements"][1]["path"]))
    assert HoudiniHandler().replace_input(lop.path(), v3_usd) is True
    assert lop.parm("tik_follow").eval() == "pinned"
    assert lop.parm("tik_number").eval() == 3
    assert lop.parm(STAMP_ID_PARM).eval() == versions[2].id


def test_scene_refresh_leaves_an_unchanged_loader_alone(hou, published, monkeypatch):
    # Re-resolving to the same version on scene open sets nothing: no unsaved changes.
    geo_object(hou, "geo1")
    live = loader(hou, "/obj/geo1/live", tik_publish_id=published["publish_id"])
    assert loaders.refresh_scene() == 1
    touched = []
    real_set, real_lock = Parm.set, Parm.lock

    def record_set(self, value, **kwargs):
        touched.append(("set", self.name()))
        return real_set(self, value, **kwargs)

    def record_lock(self, on):
        touched.append(("lock", self.name()))
        return real_lock(self, on)

    monkeypatch.setattr(Parm, "set", record_set)
    monkeypatch.setattr(Parm, "lock", record_lock)
    assert loaders.refresh_scene() == 1
    assert touched == []
    assert live.parm("tik_abc_file").unexpandedString().startswith("$JOB/")


def test_build_assets_defines_both_loaders(hou, tmp_path):
    path = loaders.build_assets(str(tmp_path / "otls"))
    assert path.endswith("otls/tik_manager5_loaders.hda")
    assert hou.installed == [path]
    sop = hou.definitions[loaders.SOP_TYPE]
    lop = hou.definitions[loaders.LOP_TYPE]
    names = [t.name() for t in sop.group.templates]
    assert names[:9] == [
        "tik_project",
        "tik_pick",
        "tik_label",
        "tik_publish_id",
        "tik_follow",
        "tik_number",
        "tik_element",
        "tik_resolved",
        "tik_reload",
    ]
    hidden = {t.name() for t in sop.group.templates if t.hidden}
    assert hidden == {"tik_abc_file", "tik_usd_file", "tik_geo_file", "tik_reader"}
    assert {t.name() for t in lop.group.templates if t.hidden} == {"tik_usd_file"}
    callback = sop.group.templates[0].kwargs["script_callback"]
    assert "tik_bridge.houdini_setup.loaders" in callback
    # The readers inside read the asset's own parameters.
    contents = sop.contents
    assert contents["ALEMBIC"].parm("fileName").value == '`chs("../tik_abc_file")`'
    assert contents["element_switch"].parm("input").expression == 'ch("../tik_reader")'
    assert lop.contents["REFERENCE"].parm("filepath1").value == '`chs("../tik_usd_file")`'
    assert not [p for p in hou.nodes if "__tik_build" in p]

    # Installed and current: nothing is rebuilt.
    hou.installed.clear()
    assert loaders.ensure_assets(str(tmp_path / "otls")) == path
    assert hou.installed == [path]
    # Missing and not to be built (hython): nothing happens.
    assert loaders.ensure_assets(str(tmp_path / "elsewhere"), build=False) == ""
    assert not (tmp_path / "elsewhere").exists()


def test_geo_object_helper(hou):
    assert geo_object(hou, "x").type_name == "geo"
