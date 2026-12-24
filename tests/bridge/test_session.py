from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from tests.bridge.conftest import FakeHandler
from tik_bridge import session as session_mod
from tik_bridge.session import (
    EngineUnavailable,
    RemoteEngine,
    Session,
    find_project_root,
    open_engine,
)

WORK = "anim_Animation_main"


def start(session, project, name="main", notes="first"):
    result = session.new_work(project["category"].id, name, notes)
    assert result.ok, result.message
    return result


def test_untitled_scene_has_no_context(session):
    assert session.context() is None
    assert session.context_label() == "Untitled scene"
    result = session.save()
    assert not result.ok
    assert "Save New Work" in result.message


def test_new_work_then_context(session, project, handler):
    result = start(session, project)
    work_version = result.work_version
    assert result.message == f"Saved {WORK} v001."
    assert work_version.body["number"] == 1
    assert work_version.body["notes"] == "first"
    assert work_version.body["thumbnail"].endswith(f"maya/thumbnails/{WORK}_v001_thumbnail.jpg")
    assert (project["root"] / work_version.body["scene_path"]).read_text() == "scene"
    assert Path(handler.scene).as_posix().endswith(f"Animation/maya/{WORK}/{WORK}_v001.ma")

    ctx = session.context()
    assert ctx.work_version_id == work_version.id
    assert ctx.category_id == project["category"].id and ctx.task_id == project["task"].id
    assert ctx.mine and not ctx.frozen
    assert ctx.label == "anim / Animation / v001, yours"
    assert ctx.long_label == f"SEQ01 / SH010 / anim / Animation / {WORK} / v001"


def test_new_work_reuses_existing_work(session, project):
    first = start(session, project)
    second = start(session, project, name="MAIN", notes="again")
    assert second.work_version.parent_id == first.work_version.parent_id
    assert second.work_version.body["number"] == 2
    assert second.work_version.body["derived_from"] == first.work_version.id


def test_export_selection_as_work_keeps_the_open_scene(session, project, handler):
    first = start(session, project)
    open_scene = handler.scene
    handler.modified = True
    refused = session.save_selection_as_work(project["category"].id, "props")
    assert not refused.ok and "Nothing is selected" in refused.message
    assert project["engine"].children(project["category"].id, "work")[-1].body["name"] == WORK
    handler.picked = ["lamp", "chair"]
    result = session.save_selection_as_work(project["category"].id, "props", "just the props")
    assert result.ok, result.message
    assert result.message == (
        "Exported the selection as anim_Animation_props v001. The open scene stays as it was."
    )
    body = result.work_version.body
    assert body["scope"] == "selection" and body["number"] == 1
    assert body["derived_from"] == first.work_version.id
    assert (project["root"] / body["scene_path"]).read_text() == "selection: lamp, chair"
    # The open scene is still the first work, unsaved changes and all.
    assert handler.scene == open_scene and handler.modified
    assert session.context().work_version_id == first.work_version.id
    again = session.save_selection_as_work(project["category"].id, "props")
    assert again.work_version.body["number"] == 2


def test_export_selection_is_refused_where_the_dcc_cannot(project):
    from tik_bridge.handlers.base import DccHandler

    class Plain(DccHandler):
        name = "maya"
        formats = [".ma"]

    plain = Session(
        project["engine"], Plain(), launcher=lambda args, env: None, hub_finder=lambda: None
    )
    assert not Plain().can_save_selection
    result = plain.save_selection_as_work(project["category"].id, "props")
    assert not result.ok and result.message == "maya cannot export the selection as a work."


def test_save_overwrites_own_work_version(session, project, handler):
    start(session, project)
    handler.modified = True
    result = session.save("ignored")
    assert result.ok and not result.fell_back
    assert result.message == "Saved v001."
    assert handler.saves[-1][0] == "save"
    assert session.context().number == 1


def test_increment_version_with_notes_keeps_format(session, project, handler):
    start(session, project)
    # Pretend the artist saved the scene as .mb by hand; New Version keeps .mb.
    mb = Path(handler.scene).with_suffix(".mb")
    mb.write_text("binary")
    handler.scene = str(mb)
    # Not a work version any more -> no context.
    assert session.increment_version().ok is False

    handler.scene = str(mb.with_suffix(".ma"))
    result = session.increment_version("blocking pass")
    assert result.ok and result.action == "increment_version"
    assert result.work_version.body["number"] == 2
    assert result.work_version.body["notes"] == "blocking pass"
    assert result.work_version.body["file_format"] == ".ma"
    assert session.context().number == 2


def test_save_on_a_published_work_version_saves_over_it(session, project, handler):
    # Arda (14 Dec 2026): a Save after a publish made a new version every time. The
    # publish holds its own source, so Save stays on the version (decision 0018).
    start(session, project)
    assert session.publish("first publish").ok
    assert session.context().label.endswith("v001, yours, published")
    for _round in range(2):
        handler.modified = True
        result = session.save("tweak")
        assert result.ok and not result.fell_back, result.message
        assert session.context().number == 1
    assert session.context().label.endswith("v001, yours")  # changed since the publish


def test_save_over_the_only_copy_of_a_publish_becomes_increment_version(session, project, handler):
    start(session, project)
    engine = project["engine"]

    def extract(folder):
        (folder / "mesh.abc").write_bytes(b"mesh")
        return [("model", folder / "mesh.abc")]

    engine.publish(session.context().work_version_id, extract, "model")
    assert session.context().frozen
    assert session.context().label.endswith("v001, yours, published")
    assert session.publish_plan()["saves_over"] is False

    handler.modified = True
    result = session.save("tweak")
    assert result.ok
    assert result.fell_back
    assert "published" in result.increment_reason
    assert result.message.startswith("Save became New Version:")
    assert result.message.endswith("Saved v002.")
    assert result.work_version.body["notes"] == "tweak"
    assert session.context().number == 2


def test_save_on_someone_elses_work_version_becomes_increment_version(session, project, handler):
    start(session, project)
    adam_engine = open_engine(str(project["root"]), user="adam")
    adam = Session(adam_engine, FakeHandler(content="adam"))
    adam.handler.open(handler.scene)
    ctx = adam.context()
    # Arda's new_work left a presence note: Adam sees who else has it open.
    assert ctx.label.startswith("anim / Animation / v001, by arda, also open by arda since ")
    assert [o.user for o in ctx.open_by] == ["arda"]
    assert not ctx.mine

    result = adam.save()
    assert result.fell_back
    assert "arda" in result.increment_reason
    assert result.work_version.body["author"] == "adam"
    assert result.work_version.body["derived_from"] == ctx.work_version_id


def test_publish_scene_copy(session, project, handler):
    start(session, project)
    handler.stamps["refNode"] = ("pub-upstream", 3)
    session.increment_version("with input")
    result = session.publish("to lighting")
    assert result.ok, result.message
    publish_version = result.publish_version
    assert publish_version.body["entry"] == "scene"
    assert publish_version.body["notes"] == "to lighting"
    assert publish_version.body["inputs"] == ["pub-upstream"]
    element = publish_version.body["elements"][0]
    assert element["path"].endswith(f"maya/publish/{WORK}/v001/{WORK}_v002.ma")
    assert project["engine"].verify_publish_version(publish_version.id) == []
    assert result.message == f"Published {WORK} v001 from work version v002."
    publish = project["engine"].get(publish_version.parent_id)
    assert publish.parent_id == session.context().work_id


def test_publish_saves_unsaved_changes_over_the_work_version_it_publishes(
    session, project, handler
):
    # Decision 0012, amended 2026-12-13: publishing says "this is the version I approve",
    # so unsaved changes are saved over the open work version (its author's, unpublished)
    # and the publish comes from it; no work version is made on top.
    from tik_manager5.engine.publishing import recorded_scene_sha256

    first = start(session, project).work_version
    handler.modified = True
    plan = session.publish_plan()  # what the publish window says beforehand
    assert plan["modified"] and plan["saves_over"] is True
    result = session.publish("lighting fixes")
    assert result.ok
    assert result.details == [
        "The scene had unsaved changes; saved the scene over v001 to publish from."
    ]
    assert result.message.endswith("from work version v001. v001 holds the unsaved changes.")
    sealed = session.context()
    assert sealed.number == 1 and sealed.work_version_id == first.id
    engine = project["engine"]
    engine.refresh()
    assert [v.body["number"] for v in engine.index.work_versions(sealed.work_id)] == [1]
    assert not engine.scene_changed(sealed.work_version_id)
    body = result.publish_version.body
    assert body["work_version_id"] == first.id
    assert body["work_version_sha256"] == recorded_scene_sha256(engine.ctx, engine.get(first.id))


def test_publish_with_unsaved_changes_on_a_published_version_publishes_it_again(
    session, project, handler
):
    # Its publish holds its own source: saved over, and published again (decision 0018).
    start(session, project)
    assert session.publish().ok
    handler.modified = True
    result = session.publish("lighting fixes")
    assert result.ok, result.message
    assert result.details == [
        "The scene had unsaved changes; saved the scene over v001 to publish from."
    ]
    sealed = session.context()
    assert sealed.number == 1 and sealed.published
    assert result.publish_version.body["number"] == 2
    assert result.publish_version.body["work_version_id"] == sealed.work_version_id


def test_publish_from_a_scene_changed_on_disk_saves_over_it(session, project, handler):
    start(session, project)
    ctx = session.context()
    scene = Path(project["engine"].project_root) / ctx.scene_path
    scene.write_text("saved by the DCC's own Save, behind Tik Manager's back")
    result = session.publish()
    assert result.ok, result.message
    assert result.details[0] == (
        "The file of v001 changed after it was saved; saved the scene over v001 to publish from."
    )
    assert result.publish_version.body["work_version_id"] == ctx.work_version_id
    assert session.context().number == 1


def test_a_save_over_keeps_the_work_version_sealed(session, project, handler):
    start(session, project)
    handler.modified = True
    assert session.save().ok  # in place: v001 is unpublished and its own
    assert not project["engine"].scene_changed(session.context().work_version_id)
    result = session.publish()
    assert result.ok and result.details == []  # no extra work version
    assert session.context().number == 1


def test_publish_without_context(session):
    assert not session.publish().ok


@dataclasses.dataclass(frozen=True)
class _Ctx:
    category: str = ""
    name: str = ""
    publish_version: int | None = None
    output_dir: object = None
    elements: tuple = ()
    metadata: dict = dataclasses.field(default_factory=dict)
    preview: dict = dataclasses.field(default_factory=dict)
    metadata_from: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class _Report:
    passed: bool
    results: list


@dataclasses.dataclass
class _Element:
    role: str
    path: Path


@dataclasses.dataclass
class _Outcome:
    plugin: str
    state: str
    elements: list
    message: str = ""


class FakeRunner:
    """Duck-types tik_manager5.plugins.PublishRunner: context / validate / extract."""

    def __init__(self, scene_ok=True, package_ok=True):
        self.scene_ok = scene_ok
        self.package_ok = package_ok
        self.calls = []

    def context(self, **kwargs):
        return _Ctx(**kwargs)

    def validate(self, context, target="scene", ignore=()):
        self.calls.append(("validate", target, context))
        ok = self.scene_ok if target == "scene" else self.package_ok
        return _Report(ok, [])

    def extract(self, output_dir, context):
        self.calls.append(("extract", output_dir, context))
        path = Path(output_dir) / "cache.abc"
        path.write_text("abc")
        return [_Outcome("alembic", "ok", [_Element("alembic", path)])]


def test_publish_through_runner(project, handler):
    runner = FakeRunner()
    session = Session(project["engine"], handler, runner=runner)
    start(session, project)
    result = session.publish("abc")
    assert result.ok, result.message
    assert result.publish_version.body["entry"] == "alembic"
    ctx = runner.calls[0][2]
    # Validation runs before a number is claimed; extraction knows the publish version.
    assert (ctx.category, ctx.name, ctx.publish_version) == ("Animation", WORK, None)
    assert runner.calls[1][2].publish_version == 1
    assert [c[:2] for c in runner.calls] == [
        ("validate", "scene"),
        ("extract", runner.calls[1][1]),
        ("validate", "package"),
    ]
    assert runner.calls[2][2].elements


def test_failed_validation_claims_nothing(project, handler):
    session = Session(project["engine"], handler, runner=FakeRunner(scene_ok=False))
    start(session, project)
    result = session.publish()
    assert not result.ok
    assert "Validation failed" in result.message
    assert not project["engine"].index.records("publish")


def test_real_plugin_runner_when_installed(project, handler):
    plugins = pytest.importorskip("tik_manager5.plugins")
    registry = plugins.PluginRegistry()

    class SceneCopy(plugins.Extractor):
        name = "scene_copy_test"
        dcc = "maya"

        def extract(self, output_dir, context):
            path = Path(output_dir) / "scene.ma"
            path.write_text(Path(context.dcc.current_scene()).read_text())
            return [self.element(path, role="scene")]

    registry.register(SceneCopy)
    runner = plugins.PublishRunner(registry, "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    start(session, project)
    result = session.publish()
    assert result.ok, (result.message, result.details)
    # A PublishRunner runs as the built-in default workflow, recorded on the publish version.
    workflow = result.publish_version.body["workflow"]
    assert (workflow["name"], workflow["builtin"]) == ("default", True)
    assert [s["plugin"] for s in workflow["steps"]] == ["scene_copy_test"]


def test_open_hub(session, project):
    launched = []
    session._launcher = lambda args, env: launched.append((args, env))
    session.hub_command = None
    session._hub_finder = lambda: None
    assert not session.open_hub().ok
    session._hub_finder = lambda: ["/opt/tik/python/bin/python3", "/opt/tik/hub/run_hub.py"]
    assert session.open_hub().ok
    assert launched.pop()[0] == ["/opt/tik/python/bin/python3", "/opt/tik/hub/run_hub.py"]
    session.hub_command = "tik hub --dock"
    start(session, project)
    assert session.open_hub().ok
    args, env = launched[0]
    assert args == ["tik", "hub", "--dock"]
    assert env["TIK_FOCUS_ID"] == session.context().work_version_id
    assert env["TIK_PROJECT_ROOT"] == str(project["root"])


def test_find_hub_command(tmp_path, monkeypatch):
    monkeypatch.setattr(session_mod, "_can_run_hub", lambda: True)
    monkeypatch.setattr(session_mod, "_python_runs_hub", lambda python: True)
    monkeypatch.setattr(session_mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(session_mod.sys, "executable", str(tmp_path / "maya" / "maya.exe"))
    monkeypatch.delenv("TIK_HUB_PYTHON", raising=False)
    assert session_mod.find_hub_command(str(tmp_path)) is None
    script = tmp_path / "hub" / "run_hub.py"
    script.parent.mkdir()
    script.write_text("")
    assert session_mod.find_hub_command(str(tmp_path)) is None  # no Python for it
    monkeypatch.setattr(session_mod.shutil, "which", lambda name: "/usr/bin/" + name)
    assert session_mod.find_hub_command(str(tmp_path)) == ["/usr/bin/python3", str(script)]
    # Inside Maya: mayapy beside maya.exe (it ships PySide6).
    mayapy = (
        tmp_path
        / "maya"
        / ("mayapy.exe" if session_mod.sys.platform.startswith("win") else "mayapy")
    )
    mayapy.parent.mkdir()
    mayapy.write_text("")
    assert session_mod.find_hub_command(str(tmp_path)) == [str(mayapy), str(script)]
    # Tik Manager's bundled Python wins over the DCC's.
    bundled = tmp_path / "python" / "python.exe"
    bundled.parent.mkdir()
    bundled.write_text("")
    assert session_mod.find_hub_command(str(tmp_path))[0] == str(bundled)
    chosen = tmp_path / "venv-python"
    chosen.write_text("")
    monkeypatch.setenv("TIK_HUB_PYTHON", str(chosen))
    assert session_mod.find_hub_command(str(tmp_path))[0] == str(chosen)


def test_maya_2024_runs_the_hub_on_the_bundled_python(tmp_path, monkeypatch):
    """mayapy 2024 is Python 3.10 with PySide2: it cannot run the hub, so it is skipped."""
    monkeypatch.setattr(session_mod, "_python", lambda: (3, 10))
    monkeypatch.setattr(session_mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(session_mod.sys, "executable", str(tmp_path / "maya" / "maya.exe"))
    monkeypatch.delenv("TIK_HUB_PYTHON", raising=False)
    script = tmp_path / "hub" / "run_hub.py"
    script.parent.mkdir()
    script.write_text("")
    mayapy = tmp_path / "maya" / "mayapy.exe"
    mayapy.parent.mkdir()
    mayapy.write_text("")
    (tmp_path / "maya" / "mayapy").write_text("")
    assert session_mod.find_hub_command(str(tmp_path)) is None
    bundled = tmp_path / "python" / "python.exe"
    bundled.parent.mkdir()
    bundled.write_text("")
    assert session_mod.find_hub_command(str(tmp_path)) == [str(bundled), str(script)]


def test_open_work_version(session, project, handler):
    first = start(session, project).work_version
    session.increment_version()
    result = session.open_work_version(first.id)
    assert result.ok
    assert session.context().work_version_id == first.id


def test_categories_listing(session, project):
    project["engine"].create_category(project["task"].id, "Layout")
    categories = session.categories()
    assert [c.label for c in categories] == [
        "SEQ01 / SH010 / anim / Animation",
        "SEQ01 / SH010 / anim / Layout",
    ]
    assert categories[0].category_id == project["category"].id


def test_categories_skip_a_deleted_subproject(session, project):
    engine = project["engine"]
    seq_id = project["shot"].parent_id
    engine.delete(seq_id)  # SEQ01: the shot, task and category under it go with it
    assert session.categories() == []
    engine.restore(seq_id)
    assert [c.label for c in session.categories()] == ["SEQ01 / SH010 / anim / Animation"]
    engine.delete(project["shot"].id)
    assert session.categories() == []


def test_errors_become_results(session, project):
    result = session.new_work(project["task"].id, "main")  # a task is not a category
    assert not result.ok
    assert result.error is not None


def test_find_project_root(tmp_path):
    (tmp_path / ".tik" / "records").mkdir(parents=True)
    deep = tmp_path / "a" / "b"
    deep.mkdir(parents=True)
    scene = deep / "x.ma"
    scene.write_text("")
    assert find_project_root(str(scene)) == str(tmp_path)
    assert find_project_root(None) is None


def test_find_project_root_skips_a_tik_with_no_store(tmp_path):
    """A ~/.tik/run left by an older sidecar does not make the home folder the project."""
    (tmp_path / ".tik" / "run").mkdir(parents=True)
    scene = tmp_path / "loose" / "x.ma"
    scene.parent.mkdir()
    scene.write_text("")
    assert find_project_root(str(scene)) is None


def test_find_project_root_stats_once_per_level_without_a_tik(tmp_path, monkeypatch):
    """A level with no ``.tik`` costs one stat, not one per store folder: Houdini and
    Nuke run this walk on the main thread on every save, often over a share."""
    (tmp_path / ".tik" / "records").mkdir(parents=True)
    deep = tmp_path.joinpath(*"abcdefgh")
    deep.mkdir(parents=True)
    calls = []
    real_isdir = session_mod.os.path.isdir

    def counting_isdir(path):
        calls.append(path)
        return real_isdir(path)

    monkeypatch.setattr(session_mod.os.path, "isdir", counting_isdir)
    assert find_project_root(str(deep)) == str(tmp_path)
    # The start check, one per level below the root, then .tik and records at the root.
    assert len(calls) == 1 + 8 + 2


def test_remote_engine_explains(monkeypatch):
    """TM5-156: Python 3.9 DCCs run the engine in process; older ones are told why not."""
    with pytest.raises(EngineUnavailable, match="needs Python 3.9"):
        RemoteEngine()
    monkeypatch.setattr(session_mod, "_python", lambda: (3, 7))
    with pytest.raises(EngineUnavailable, match="runs Python 3.7"):
        open_engine("/nowhere")
    monkeypatch.setattr(session_mod, "_python", lambda: (3, 9))
    assert open_engine("/nowhere").project_root is not None  # in process


class _NamespaceHandler:
    def __init__(self):
        self.calls = []

    def ingest(self, abs_path, publish_version_id, number, mode="reference", namespace=""):
        self.calls.append({"mode": mode, "namespace": namespace})


class _PlainHandler:
    def __init__(self):
        self.calls = []

    def ingest(self, abs_path, publish_version_id, number, mode="reference"):
        self.calls.append({"mode": mode})


@pytest.mark.parametrize(
    "handler, expected",
    [
        (_NamespaceHandler(), [{"mode": "reference", "namespace": "hero"}]),
        (_PlainHandler(), [{"mode": "reference"}]),
    ],
)
def test_handler_ingest_passes_the_namespace_where_it_is_taken(handler, expected):
    """With no ingestor plugins the handler brings the scene in: the artist's namespace
    reaches a handler that takes one (Maya's) and is left out for the others."""
    stand_in = dataclasses.make_dataclass("S", ["handler"])(handler)
    stand_in._stamped = lambda pv_id: []
    result = Session._handler_ingest(stand_in, "/x/model.ma", "pv1", 1, "reference", "hero")
    assert result.ok, result.message
    assert handler.calls == expected


def test_handler_reference_fallback_passes_the_namespace():
    class Handler:
        def __init__(self):
            self.calls = []

        def reference_scene(self, abs_path, namespace=""):
            self.calls.append(namespace)

    handler = Handler()
    stand_in = dataclasses.make_dataclass("S", ["handler"])(handler)
    stand_in._stamped = lambda pv_id: []
    assert Session._handler_ingest(stand_in, "/x/m.ma", "pv1", 1, "reference", "hero").ok
    assert Session._handler_ingest(stand_in, "/x/m.ma", "pv1", 1, "reference", "").ok
    assert handler.calls == ["hero", ""]


def test_standalone_handler_session(project, tmp_path):
    from tik_bridge.handlers.standalone import StandaloneHandler

    source = tmp_path / "comp.nk"
    source.write_text("nuke script")
    handler = StandaloneHandler(source_path=str(source), launch=False)
    assert handler.file_formats == [".nk"]
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "comp")
    assert result.ok, result.message
    saved = project["root"] / result.work_version.body["scene_path"]
    assert saved.read_text() == "nuke script"
    assert result.work_version.body["thumbnail"] is None
    handler.write_input_stamp("read1", "pub-plate", 7)
    assert handler.read_input_stamps() == ["pub-plate"]
    handler.open(str(saved))
    assert session.context().work_name == "anim_Animation_comp"


# Presence ------------------------------------------------------------------------------


def _adam(project, handler):
    adam = Session(open_engine(str(project["root"]), user="adam"), FakeHandler(content="adam"))
    adam.handler.open(handler.scene)
    return adam


def test_presence_written_on_new_work_and_shown_to_others(session, project, handler):
    start(session, project)
    ctx = session.context()
    assert session.presence_work == ctx.work_id
    assert ctx.open_by == ()  # one's own note is not "also open"

    adam = _adam(project, handler)
    adam_ctx = adam.context()
    (arda,) = adam_ctx.open_by
    assert (arda.user, arda.name, arda.state) == ("arda", "arda", "assumed")
    assert re.fullmatch(r"\d\d:\d\d", arda.since)
    assert adam_ctx.label.endswith(f", by arda, also open by arda since {arda.since}")
    assert "work_version_id" in adam.engine.who_has_open(ctx.work_id)[0].presence.info

    # Adam opened it through the DCC menu: following the scene says so.
    assert adam.presence_work is None
    adam.heartbeat()  # nothing held: nothing to refresh
    assert adam.presence_work is None
    adam.follow(adam_ctx)
    assert adam.presence_work == ctx.work_id
    assert [o.user for o in session.context().open_by] == ["adam"]

    # Arda's heartbeat moves the beat: Adam now sees her as live, not merely assumed.
    session.heartbeat()
    assert [o.state for o in adam.context().open_by] == ["live"]

    # Closing clears the note; the label drops the "also open".
    session.close()
    session.close()  # harmless twice
    assert adam.context().open_by == ()
    assert adam.context().label == "anim / Animation / v001, by arda"


def test_presence_follows_the_open_scene(session, project, handler):
    first = start(session, project).work_version
    engine = project["engine"]
    other = session.new_work(project["category"].id, "other").work_version
    assert session.presence_work == other.parent_id
    assert engine.store.read_presence(first.parent_id) == []
    assert [p.user for p in engine.store.read_presence(other.parent_id)] == ["arda"]

    session.open_work_version(first.id)
    assert session.presence_work == first.parent_id
    assert engine.store.read_presence(other.parent_id) == []

    session.increment_version("next")
    (note,) = engine.store.read_presence(first.parent_id)
    assert note.beat == 2  # same work: a heartbeat, "since" kept
    assert note.info["work_version_id"] == session.context().work_version_id

    handler.scene = None  # File > New in the DCC
    session.follow(session.context())
    assert session.presence_work is None
    assert engine.store.read_presence(first.parent_id) == []


def test_presence_failure_never_fails_an_action(session, project, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("share went away")

    monkeypatch.setattr(project["engine"], "open_presence", broken)
    monkeypatch.setattr(project["engine"], "who_has_open", broken)
    result = start(session, project)
    assert result.ok
    assert session.presence_work is None
    assert session.context().open_by == ()


def test_session_uses_indexed_scene_lookup(session, project, handler, monkeypatch):
    start(session, project)
    calls = []
    real = project["engine"].context_for_path
    monkeypatch.setattr(
        project["engine"],
        "context_for_path",
        lambda p, **kw: calls.append((p, kw)) or real(p, **kw),
    )
    monkeypatch.setattr(
        project["engine"].index,
        "records",
        lambda *a, **k: pytest.fail("the session must not scan records to find the scene"),
    )
    assert session.context().number == 1
    # The session refreshed just before: the lookup does not refresh again on a miss.
    assert calls == [(handler.scene, {"refresh": False})]


class FailingRunner(FakeRunner):
    def __init__(self, mode):
        super().__init__(package_ok=mode != "package")
        self.mode = mode

    def extract(self, output_dir, context):
        if self.mode == "raise":
            raise RuntimeError("extractor crashed")
        if self.mode == "failed":
            return [_Outcome("alembic", "failed", [], "no geometry")]
        return super().extract(output_dir, context)


@pytest.mark.parametrize("mode", ["failed", "package", "raise"])
def test_failed_extraction_releases_the_publish(project, handler, mode):
    session = Session(project["engine"], handler, runner=FailingRunner(mode))
    start(session, project)
    result = session.publish()
    assert not result.ok
    engine = project["engine"]
    (publish,) = engine.index.records("publish")
    (claim,) = engine.store.list_claims(publish.id)
    assert claim.state == "abandoned"
    assert claim.extra["abandon_reason"]
    if mode != "raise":
        assert result.message.endswith(f"publish version v001 of {WORK} was released unpublished.")
    else:
        assert "extractor crashed" in result.message
    # The next publish takes the next number; v001 is never reused.
    session._runner = FakeRunner()
    again = session.publish()
    assert again.ok and again.publish_version.body["number"] == 2


# The one handler protocol ------------------------------------------------------------------


def test_bridge_handlers_satisfy_the_shared_protocol(handler):
    from tik_bridge.handlers.maya import MayaHandler
    from tik_bridge.handlers.standalone import StandaloneHandler
    from tik_manager5.core.dcc import SceneHandler
    from tik_manager5.plugins import DccHandler as PluginDccHandler

    for h in (handler, MayaHandler(), StandaloneHandler(launch=False)):
        assert isinstance(h, SceneHandler)
        assert isinstance(h, PluginDccHandler)
    assert (handler.name, handler.formats, handler.version()) == ("maya", [".ma", ".mb"], "2025")


def test_old_handler_spellings_still_work(tmp_path):
    from tik_bridge.handlers.base import DccHandler

    class Legacy(DccHandler):
        dcc_name = "houdini"
        file_formats = [".hip", ".hiplc"]
        dcc_version = "20.5"
        thumbnails_enabled = True

        def _save_as(self, abs_path):
            Path(abs_path).write_text("hip")
            return abs_path

        def _capture_thumbnail(self, abs_path, width, height):
            Path(abs_path).write_bytes(b"jpg")
            return True

    legacy = Legacy()
    assert (legacy.name, legacy.formats, legacy.version()) == (
        "houdini",
        [".hip", ".hiplc"],
        "20.5",
    )
    assert (legacy.dcc_name, legacy.file_formats, legacy.dcc_version) == (
        "houdini",
        [".hip", ".hiplc"],
        "20.5",
    )
    assert legacy.save_as(tmp_path / "a.hip") == str(tmp_path / "a.hip")
    assert legacy.thumbnail(tmp_path / "t.jpg", 4, 4) == str(tmp_path / "t.jpg")
    assert legacy.capture_thumbnail(str(tmp_path / "u.jpg"), 4, 4) is True
    assert DccHandler().name == "standalone"  # the base is untouched

    from tik_bridge.handlers.standalone import StandaloneHandler

    old = StandaloneHandler(file_formats=[".nk"], dcc_name="nuke", launch=False)
    assert (old.name, old.formats) == ("nuke", [".nk"])
    old.dcc_name = "nukex"
    assert old.name == "nukex"


def test_computed_old_file_formats_property_becomes_formats(tmp_path):
    from tik_bridge.handlers.base import DccHandler

    class Computed(DccHandler):
        @property
        def file_formats(self):
            return [".hipnc"]

    handler = Computed()
    assert handler.formats == handler.file_formats == [".hipnc"]
    with pytest.raises(ValueError):
        handler.save_as(tmp_path / "a.ma")


def test_publish_hands_the_resolved_metadata_to_the_plugins(project, handler):
    engine = project["engine"]
    engine.set_metadata(engine.index.records("project")[0].id, "fps", 25)
    engine.set_metadata(project["task"].id, "look", "night")
    engine.set_setting("preview", "crf_value", 18)
    runner = FakeRunner()
    session = Session(engine, handler, runner=runner)
    start(session, project)
    assert session.publish("abc").ok
    assert all(call[2].metadata == {"fps": 25, "look": "night"} for call in runner.calls)
    # And the project's preview settings, for preview extractors (TM5-105).
    assert all(call[2].preview["crf_value"] == 18 for call in runner.calls)


def test_metadata_never_blocks_an_action(project, handler):
    """A handler with no timeline (the fake) skips what it cannot set; the save goes on."""
    engine = project["engine"]
    engine.set_metadata(engine.index.records("project")[0].id, "fps", 25)
    session = Session(engine, handler)
    result = start(session, project)
    assert result.details == []  # FakeHandler has no fps, range or resolution to set
    assert session.metadata(project["category"].id) == {"fps": 25}
    assert session.metadata("not-an-id") == {}


# Publish workflows -------------------------------------------------------------------------

WF_CALLS: list = []
WF_STATE: dict = {}


def _workflow_plugins():
    from tik_manager5 import plugins

    class Ngons(plugins.Validator):
        name = "ngons_wf"

        def check(self, context):
            WF_CALLS.append("ngons")
            if WF_STATE.get("ngons_fix"):  # a fix changed the open scene
                context.dcc.content = "triangulated"
                context.dcc.modified = True
            if WF_STATE.get("ngons_fail"):
                return plugins.ValidationResult.failed("Two meshes have ngons.", items=["a"])
            return plugins.ValidationResult.ok("No ngons.")

    class Scene(plugins.Extractor):
        name = "scene_wf"
        role = "scene"
        uses_publish_version = False

        def extract(self, output_dir, context):
            WF_CALLS.append("scene")
            path = Path(output_dir) / "scene.ma"
            path.write_text(Path(context.dcc.current_scene()).read_text())
            return [self.element(path)]

    class Cache(plugins.Extractor):
        name = "cache_wf"
        role = "alembic"
        settings = {
            "Animation": {
                "start_frame": plugins.Setting(None, type="float", from_metadata="start_frame"),
                "sub_steps": plugins.Setting(1, type="int"),
            },
            # Not bound: a "resolution" metadata key must never reach it (TM5-169).
            "resolution": plugins.Setting("", type="str"),
        }

        def extract(self, output_dir, context):
            WF_CALLS.append("cache")
            WF_STATE["cache_settings"] = dict(context.settings)
            if WF_STATE.get("cache_fail"):
                raise plugins.PluginFailure("Alembic export failed.")
            path = Path(output_dir) / f"cache_v{context.publish_version:03d}.abc"
            path.write_text("abc")
            return [self.element(path)]

    registry = plugins.PluginRegistry()
    for plugin in (Ngons, Scene, Cache):
        registry.register(plugin)
    return registry


@pytest.fixture
def wf_session(project, handler):
    from tik_manager5.workflows import WorkflowRunner

    WF_CALLS.clear()
    WF_STATE.clear()
    runner = WorkflowRunner(_workflow_plugins(), "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    start(session, project)
    return session


def test_publish_uses_the_selected_workflow(wf_session, project):
    from tik_manager5.workflows import Step, Workflow, library_for

    engine = project["engine"]
    library = library_for(engine)
    assert library.directory == project["root"] / ".tik" / "workflows"
    library.write(
        Workflow(
            name="anim",
            version=4,
            steps=(Step("scene", "scene_wf"), Step("check", "ngons_wf", after=())),
        )
    )
    engine.set_metadata(project["shot"].id, "publish_workflow", {"Animation": "anim"})
    result = wf_session.publish()
    assert result.ok, (result.message, result.details)
    assert WF_CALLS == ["scene", "ngons"]  # the workflow's order; cache_wf is not in it
    workflow = result.publish_version.body["workflow"]
    assert (workflow["name"], workflow["version"]) == ("anim", 4)
    assert workflow["hash"] == library.load("anim").hash
    assert [(s["id"], s["state"]) for s in workflow["steps"]] == [
        ("scene", "ok"),
        ("check", "ok"),
    ]
    assert [e["role"] for e in result.publish_version.body["elements"]] == ["scene"]


def test_the_publish_plan_resolves_workflow_steps_as_the_publish_does(wf_session, project):
    """A step without a kind is an extractor when one is loaded, and an extractor this DCC
    does not have is a line in the details, not an error that keeps the window shut."""
    from tik_manager5.workflows import Step, Workflow, library_for

    library_for(project["engine"]).write(
        Workflow(
            name="anim",
            version=1,
            steps=(
                Step("scene", "scene_wf"),
                Step("check", "ngons_wf"),
                Step("abc", "alembic", kind="extractor"),
            ),
        )
    )
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", {"Animation": "anim"})
    plan = wf_session.publish_plan()
    assert plan["ok"]
    assert [e["plugin"] for e in plan["extracts"]] == ["scene_wf"]
    assert "alembic is not available in maya." in plan["details"]


def _select_a_workflow_with_no_extract_here(project):
    from tik_manager5.workflows import Step, Workflow, library_for

    library_for(project["engine"]).write(
        Workflow(
            name="anim",
            version=1,
            steps=(Step("check", "ngons_wf"), Step("abc", "alembic", kind="extractor")),
        )
    )
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", {"Animation": "anim"})


def _load_a_scene_extractor(wf_session):
    from tik_manager5 import plugins

    class Source(plugins.Extractor):
        name = "source"
        role = "source"

        def extract(self, output_dir, context):
            path = Path(output_dir) / "source.ma"
            path.write_text(Path(context.dcc.current_scene()).read_text())
            return [self.element(path)]

    wf_session._plugin_runner().registry.register(Source)


def test_a_workflow_file_with_no_extract_here_publishes_the_scene(wf_session, project):
    _load_a_scene_extractor(wf_session)
    _select_a_workflow_with_no_extract_here(project)
    note = "None of this workflow's extracts is available in maya: the scene file is published."
    plan = wf_session.publish_plan()
    assert [e["plugin"] for e in plan["extracts"]] == ["source"]
    assert note in plan["details"]
    result = wf_session.publish()
    assert result.ok, (result.message, result.details)
    assert note in result.details
    body = result.publish_version.body
    assert [e["role"] for e in body["elements"]] == ["source"]
    assert [(s["id"], s["state"]) for s in body["workflow"]["steps"]] == [
        ("check", "ok"),
        ("abc", "unavailable"),
        ("source", "ok"),
    ]


def test_a_workflow_file_that_lists_no_extract_publishes_the_scene(wf_session, project):
    from tik_manager5.workflows import Step, Workflow, library_for

    _load_a_scene_extractor(wf_session)
    library_for(project["engine"]).write(
        Workflow(name="anim", version=1, steps=(Step("check", "ngons_wf", kind="validator"),))
    )
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", {"Animation": "anim"})
    note = "This workflow lists no extract: the scene file is published."
    plan = wf_session.publish_plan()
    assert [e["plugin"] for e in plan["extracts"]] == ["source"]
    assert note in plan["details"]
    result = wf_session.publish()
    assert result.ok, (result.message, result.details)
    assert note in result.details
    body = result.publish_version.body
    assert [e["role"] for e in body["elements"]] == ["source"]
    assert [(s["id"], s["state"]) for s in body["workflow"]["steps"]] == [
        ("check", "ok"),
        ("source", "ok"),
    ]


def test_a_workflow_file_with_no_extract_and_no_scene_extractor_publishes_nothing(
    wf_session, project
):
    _select_a_workflow_with_no_extract_here(project)
    result = wf_session.publish()
    assert not result.ok
    assert result.message == "Nothing to publish: no step of the workflow wrote files."
    assert not project["engine"].index.records("publish")


def test_publish_with_a_missing_workflow_says_so(wf_session, project):
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", "nope")
    result = wf_session.publish()
    assert not result.ok
    assert "'nope' is selected" in result.message
    assert not project["engine"].index.records("publish")


def test_failed_scene_check_claims_nothing_and_shows_the_plugin_message(wf_session, project):
    WF_STATE["ngons_fail"] = True
    result = wf_session.publish()
    assert not result.ok and result.message == "Validation failed; nothing was published."
    assert "ngons_wf: Two meshes have ngons." in result.details
    assert not project["engine"].index.records("publish")


def test_failed_extraction_resumes_on_the_next_publish(wf_session, project):
    WF_STATE["cache_fail"] = True
    result = wf_session.publish()
    assert not result.ok
    assert result.message.startswith("Extraction failed; publish version v001")
    assert "cache_wf failed: Alembic export failed." in result.details

    WF_CALLS.clear()
    WF_STATE.clear()
    result = wf_session.publish()
    assert result.ok, (result.message, result.details)
    # The scene check and the scene extractor were reused; the failed step ran again.
    assert WF_CALLS == ["cache"]
    body = result.publish_version.body
    assert body["number"] == 2
    assert sorted(Path(e["path"]).name for e in body["elements"]) == ["cache_v002.abc", "scene.ma"]
    states = {s["id"]: s.get("cached", False) for s in body["workflow"]["steps"]}
    assert states == {"ngons_wf": True, "scene_wf": True, "cache_wf": False}
    assert project["engine"].verify_publish_version(result.publish_version.id) == []


# A workflow file and the artist's choices (TM5-199) ----------------------------------------


@pytest.fixture
def file_session(project, handler):
    """The open work's category publishes with the workflow file ``anim``. Its checks and
    settings differ from the category's own, and ``registry`` holds the plugins."""
    from tik_manager5 import plugins
    from tik_manager5.workflows import Step, Workflow, WorkflowRunner, library_for

    class Strict(plugins.Validator):
        name = "strict"

        def check(self, context):
            return plugins.ValidationResult.ok("Strict.")

    class Ngons(Strict):
        name = "ngons"
        fast = True

    class Names(Strict):
        name = "names"

    class Source(plugins.Extractor):
        name = "source"
        role = "source"

        def extract(self, output_dir, context):
            path = Path(output_dir) / "source.ma"
            path.write_text("source")
            return [self.element(path)]

    class Alembic(plugins.Extractor):
        name = "alembic"
        role = "alembic"
        optional = True
        settings = {
            "sub_steps": plugins.Setting(1, type="int"),
            "suffix": plugins.Setting("", type="str"),
        }

        def extract(self, output_dir, context):
            path = Path(output_dir) / f"cache{context.settings['suffix']}.abc"
            path.write_text(str(context.settings["sub_steps"]))
            return [self.element(path)]

    class AbcCheck(plugins.Validator):
        name = "abc_check"
        target = "package"
        requires = ("alembic",)
        enabled_by_default = False

        def check(self, context):
            return plugins.ValidationResult.ok("Cache reads back.")

    registry = plugins.PluginRegistry()
    for plugin in (Strict, Ngons, Names, Source, Alembic, AbcCheck):
        registry.register(plugin)
    engine = project["engine"]
    engine.set_setting(
        "categories",
        "Animation",
        {
            "type": "shot",
            "validations": ["ngons"],
            "extracts": ["source", "alembic"],
            "settings": {"alembic": {"sub_steps": 9}},
        },
    )
    library_for(engine).write(
        Workflow(
            name="anim",
            steps=(
                # Listed first, run last of the scene checks.
                Step("mesh", "ngons", kind="validator", after=("strict",)),
                Step("strict", "strict", after=()),
                Step("strict_again", "strict", after=("mesh",)),
                Step("source", "source", kind="extractor"),
                Step("abc", "alembic", kind="extractor", after=("source",)),
                Step("abc_check", "abc_check", after=("abc",)),
            ),
        )
    )
    engine.set_metadata(project["shot"].id, "publish_workflow", {"Animation": "anim"})
    runner = WorkflowRunner(registry, "maya", dcc_handler=handler)
    session = Session(engine, handler, runner=runner)
    start(session, project)
    return session


def _rewrite_workflow(project, change):
    """The file ``anim`` with its steps passed through ``change``."""
    from tik_manager5.workflows import library_for

    library = library_for(project["engine"])
    workflow = library.load("anim")
    steps = tuple(change(list(workflow.steps)))
    library.write(dataclasses.replace(workflow, steps=steps), overwrite=True)


def _recorded_steps(result):
    assert result.ok, (result.message, result.details)
    return {s["id"]: s for s in result.publish_version.body["workflow"]["steps"]}


def test_the_publish_window_follows_the_workflow_file(file_session):
    plan = file_session.publish_plan()
    assert plan["ok"], plan["message"]
    # The file's run order, a row per step, no package check and none of the category's.
    assert [(v["step"], v["plugin"]) for v in plan["validations"]] == [
        ("strict", "strict"),
        ("mesh", "ngons"),
        ("strict_again", "strict"),
    ]
    assert [(e["plugin"], e["step"]) for e in plan["extracts"]] == [
        ("source", "source"),
        ("alembic", "abc"),
    ]
    # The category's alembic settings are not the file's.
    assert plan["extracts"][1]["values"] == {"sub_steps": 1, "suffix": ""}
    assert file_session.quick_validators() == ["ngons"]


def test_the_publish_window_shows_a_workflow_check_this_dcc_does_not_have(file_session, project):
    from tik_manager5.workflows import Step

    _rewrite_workflow(
        project,
        lambda steps: [
            Step("gone", "gone_check", kind="validator"),
            Step("unknown", "gone_plugin"),  # no kind: nobody can say it is a check
            *steps,
        ],
    )
    checks = file_session.publish_plan()["validations"]
    assert [(c["plugin"], c["state"]) for c in checks] == [
        ("gone_check", "unavailable"),
        ("strict", "idle"),
        ("ngons", "idle"),
        ("strict", "idle"),
    ]


def test_a_category_publish_plan_names_its_steps_and_keeps_its_settings(file_session, project):
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", "default")
    plan = file_session.publish_plan()
    assert [v["plugin"] for v in plan["validations"]] == ["ngons"]
    assert [(e["plugin"], e["step"]) for e in plan["extracts"]] == [
        ("source", "source"),
        ("alembic", "alembic"),
    ]
    assert plan["extracts"][1]["values"]["sub_steps"] == 9


def test_the_workflow_named_for_one_publish_is_the_selected_file(file_session, project):
    from tik_manager5.workflows import Step, Workflow, library_for

    library_for(project["engine"]).write(
        Workflow(
            name="slim",
            steps=(Step("names", "names"), Step("ngons", "ngons"), Step("source", "source")),
        )
    )
    ctx = file_session.context()
    assert file_session._selected_file(ctx).name == "anim"
    result = file_session.publish(notes="n", workflow="slim")
    assert list(_recorded_steps(result)) == ["names", "ngons", "source"]
    file_session._publish_options["workflow"] = "slim"
    assert file_session._selected_file(ctx).name == "slim"
    assert file_session.validator_names(ctx) == ["names", "ngons"]
    file_session._publish_options["workflow"] = "default"
    assert file_session._selected_file(ctx) is None
    file_session._publish_options["workflow"] = None
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", "default")
    assert file_session._selected_file(ctx) is None


def _category_validations(project, *names):
    engine = project["engine"]
    definition = dict(engine.settings().section("categories")["Animation"])
    engine.set_setting("categories", "Animation", dict(definition, validations=list(names)))


def test_removing_a_check_in_the_workflow_does_not_refuse_the_publish(file_session, project):
    _category_validations(project, "ngons", "strict", "names")  # the file has no names step
    result = file_session.publish(notes="n")
    assert result.ok, (result.message, result.details)
    recorded = result.publish_version.body["validations"]
    assert "names" not in [v["plugin"] for v in recorded]


def test_naming_another_workflow_for_one_run_cannot_drop_a_required_check(file_session, project):
    from tik_manager5.workflows import Step, Workflow, library_for

    _rewrite_workflow(
        project,
        lambda steps: [
            dataclasses.replace(s, kind="validator") if s.plugin == "strict" else s for s in steps
        ],
    )
    library_for(project["engine"]).write(
        Workflow(name="slim", steps=(Step("ngons", "ngons"), Step("source", "source")))
    )
    result = file_session.publish(notes="n", workflow="slim")
    assert not result.ok
    assert "Strict is required by the publish workflow and did not run" in result.message


def test_two_steps_of_one_validator_record_the_worst_result(file_session, project):
    from tik_manager5 import plugins
    from tik_manager5.workflows import Condition, Step

    class Limit(plugins.Validator):
        name = "limit"
        ignorable = True
        settings = {"most": plugins.Setting(10, type="int")}

        def check(self, context):
            if context.settings["most"] < 5:
                return plugins.ValidationResult.failed("Over the limit.")
            return plugins.ValidationResult.ok("Under the limit.")

    file_session._plugin_runner().registry.register(Limit)
    never = Condition("metadata", "no_such_key", "equals", "x")
    _rewrite_workflow(
        project,
        lambda steps: [
            Step("limit_a", "limit", kind="validator"),
            Step("limit_b", "limit", kind="validator", settings={"most": 1}),
            Step("limit_c", "limit", kind="validator", when=never),
            *steps,
        ],
    )
    result = file_session.publish(notes="n", ignore={"limit": "agreed with the lead"})
    assert result.ok, (result.message, result.details)
    entries = [v for v in result.publish_version.body["validations"] if v["plugin"] == "limit"]
    assert [(v["state"], v["ignored"], v["reason"]) for v in entries] == [
        ("failed", True, "agreed with the lead")
    ]
    assert entries[0]["message"] == "Over the limit."


def test_a_workflow_check_this_dcc_does_not_have_is_recorded_unavailable(file_session, project):
    from tik_manager5.workflows import Step

    _rewrite_workflow(project, lambda steps: [Step("gone", "gone_check", kind="validator"), *steps])
    result = file_session.publish(notes="n")
    assert result.ok, (result.message, result.details)
    states = {v["plugin"]: v["state"] for v in result.publish_version.body["validations"]}
    assert states["gone_check"] == "unavailable"


@pytest.mark.parametrize("name", ["abc", "alembic"])  # the step's id, or its plugin
def test_an_optional_extract_of_a_workflow_file_can_be_switched_off(file_session, name):
    result = file_session.publish(notes="n", skip=[name])
    steps = {i: s["state"] for i, s in _recorded_steps(result).items()}
    assert steps["abc"] == "skipped" and steps["abc_check"] == "skipped"
    assert steps["source"] == "ok"
    assert [e["role"] for e in result.publish_version.body["elements"]] == ["source"]
    assert "alembic skipped: Switched off for this publish." in result.details
    assert _recorded_steps(result)["abc"]["message"] == "Switched off for this publish."


def test_a_plugin_name_switches_off_every_step_of_it_and_an_id_only_one(file_session, project):
    from tik_manager5.workflows import Step

    second = Step(
        "abc_two",
        "alembic",
        kind="extractor",
        after=("abc",),
        produces=("alembic_two",),
        settings={"suffix": "_two"},
    )
    _rewrite_workflow(project, lambda steps: [*steps, second])
    steps = _recorded_steps(file_session.publish(notes="n", skip=["abc_two"]))
    assert (steps["abc"]["state"], steps["abc_two"]["state"]) == ("ok", "skipped")
    steps = _recorded_steps(file_session.publish(notes="n", skip=["alembic"]))
    assert (steps["abc"]["state"], steps["abc_two"]["state"]) == ("skipped", "skipped")


def test_a_step_named_after_its_plugin_is_still_one_step(file_session, project):
    """The graph names the first step of a plugin after it (``alembic``, ``alembic-2``), so a
    choice that is a step's id is never read as every step of that plugin."""
    from tik_manager5.workflows import Step

    def two(steps):
        first = dataclasses.replace(steps[4], id="alembic")
        check = dataclasses.replace(steps[5], after=("alembic",))
        second = Step(
            "alembic-2",
            "alembic",
            kind="extractor",
            produces=("alembic_two",),
            settings={"suffix": "_two"},
        )
        return [*steps[:4], first, check, second]

    _rewrite_workflow(project, two)
    steps = _recorded_steps(file_session.publish(notes="n", skip=["alembic"]))
    assert (steps["alembic"]["state"], steps["alembic-2"]["state"]) == ("skipped", "ok")
    result = file_session.publish(notes="n", settings={"alembic": {"sub_steps": 4}})
    steps = _recorded_steps(result)
    assert steps["alembic"]["settings"]["sub_steps"] == {"value": 4, "source": "artist"}
    assert "sub_steps" not in steps["alembic-2"]["settings"]


def test_a_categorys_extract_can_be_named_by_its_step(file_session, project):
    """Without a workflow file the window sends the steps the plan gave it too."""
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", "default")

    class Abc(file_session._runner.registry.get("extractor", "alembic", "maya").plugin):
        name = "AbcExport"

    file_session._runner.registry.register(Abc)
    project["engine"].set_setting(
        "categories", "Animation", {"validations": ["ngons"], "extracts": ["source", "AbcExport"]}
    )
    extracts = file_session.publish_plan()["extracts"]
    assert [(e["step"], e["plugin"]) for e in extracts][1] == ("abcexport", "AbcExport")
    result = file_session.publish(notes="n", settings={"abcexport": {"sub_steps": 4}})
    recorded = _recorded_steps(result)["abcexport"]
    assert recorded["settings"]["sub_steps"] == {"value": 4, "source": "artist"}
    assert "abcexport" not in _recorded_steps(file_session.publish(notes="n", skip=["abcexport"]))


def _failing_strict(file_session):
    """``strict`` fails in every step that runs it, and may be ignored."""
    from tik_manager5 import plugins

    registry = file_session._runner.registry
    strict, ngons = (registry.get("validator", n, "maya").plugin for n in ("strict", "ngons"))
    ngons.check = strict.check  # the other checks are made from Strict
    strict.check = lambda self, context: plugins.ValidationResult.failed("Not strict.")


def test_ignoring_a_step_ignores_no_other_step_of_its_plugin(file_session):
    _failing_strict(file_session)
    result = file_session.publish(notes="n", ignore={"strict": "Known"})
    assert not result.ok and result.message == "Validation failed; nothing was published."
    states = {e["step"]: e.get("ignored") for e in file_session.progress if "ignored" in e}
    assert states["strict"] is True and states["strict_again"] is False


def test_an_ignored_step_keeps_its_reason_on_the_publish_version(file_session):
    _failing_strict(file_session)
    result = file_session.publish(
        notes="n", ignore={"strict": "Known", "strict_again": "Fixed on the farm"}
    )
    assert result.ok, (result.message, result.details)
    (strict,) = [
        v for v in result.publish_version.body["validations"] if v["plugin"] == "strict"
    ]  # one result per validator, with what was said about each of its steps
    assert strict["ignored"] and strict["reason"] == "Known; Fixed on the farm"


def _condition_on_strict(project, **when):
    """The step ``strict_again`` runs only when ``when`` holds."""
    from tik_manager5.workflows.model import Condition

    condition = Condition(**when)
    _rewrite_workflow(
        project,
        lambda steps: [
            dataclasses.replace(s, when=condition) if s.id == "strict_again" else s for s in steps
        ],
    )


@pytest.mark.parametrize(
    "when",
    [
        {"source": "metadata", "key": "mode", "op": "equals", "value": "final"},
        {"source": "context", "key": "dcc", "op": "equals", "value": "houdini"},
        {"source": "context", "key": "category", "op": "not_equals", "value": "Animation"},
        {"source": "setting", "key": "nothing", "op": "equals", "value": True},
    ],
)
def test_a_check_whose_condition_does_not_hold_is_skipped_as_the_publish_skips_it(
    file_session, project, when
):
    _condition_on_strict(project, **when)
    _failing_strict(file_session)
    planned = {v["step"]: v for v in file_session.publish_plan()["validations"]}
    assert (planned["strict"]["state"], planned["strict_again"]["state"]) == ("idle", "skipped")
    assert planned["strict_again"]["message"].startswith("Skipped: ")

    checked = file_session.validate()
    states = {c["step"]: c["state"] for c in checked.checks}
    assert states == {"strict": "failed", "mesh": "ok", "strict_again": "skipped"}
    assert checked.message == "1 of 2 checks failed: Strict (strict). 1 was skipped."

    alone = file_session.validate("strict_again")
    assert alone.ok and alone.message == "No check ran: 1 was skipped."
    fixed = file_session.fix("strict_again")  # nothing to fix, and nothing ran
    assert not fixed.ok and "Skipped: " in fixed.message

    result = file_session.publish(notes="n", ignore={"strict": "Known"})
    assert result.ok, (result.message, result.details)
    said = {e["step"]: e for e in file_session.progress if e["kind"] == "validator"}
    assert said["strict_again"]["state"] == "skipped"
    assert said["strict_again"]["message"] == planned["strict_again"]["message"]


def _condition_on_abc(project, **when):
    """The extract ``abc`` runs only when ``when`` holds; ``abc_check`` needs its file."""
    from tik_manager5.workflows.model import Condition

    condition = Condition(**when)
    _rewrite_workflow(
        project,
        lambda steps: [
            dataclasses.replace(s, when=condition) if s.id == "abc" else s for s in steps
        ],
    )


@pytest.mark.parametrize(
    ("when", "why"),
    [
        (
            {"source": "context", "key": "dcc", "op": "equals", "value": "houdini"},
            'context dcc is "maya".',
        ),
        (
            {"source": "setting", "key": "sub_steps", "op": "not_equals", "value": 1},
            "setting sub_steps is 1.",
        ),
    ],
)
def test_an_extract_whose_condition_does_not_hold_says_why_before_and_after_the_publish(
    file_session, project, when, why
):
    _condition_on_abc(project, **when)
    planned = {e["step"]: e for e in file_session.publish_plan()["extracts"]}
    assert (planned["source"]["state"], planned["source"]["message"]) == ("idle", "")
    assert (planned["abc"]["state"], planned["abc"]["message"]) == ("skipped", f"Skipped: {why}")

    result = file_session.publish(notes="n")
    steps = _recorded_steps(result)
    assert (steps["abc"]["state"], steps["abc"]["message"]) == ("skipped", f"Skipped: {why}")
    assert steps["abc_check"]["state"] == "skipped"
    assert steps["abc_check"]["message"].endswith(" did not run.")
    assert "message" not in steps["source"]
    said = [e for e in file_session.progress if e["step"] == "abc"][-1]
    assert said["message"] == planned["abc"]["message"]
    # What ``tik publish`` prints too.
    assert f"alembic skipped: {why}" in result.details


def test_an_extract_whose_condition_holds_is_planned_to_run(file_session, project):
    _condition_on_abc(project, source="context", key="dcc", op="equals", value="maya")
    planned = {e["step"]: e["state"] for e in file_session.publish_plan()["extracts"]}
    assert planned == {"source": "idle", "abc": "idle"}
    assert _recorded_steps(file_session.publish(notes="n"))["abc"]["state"] == "ok"


def test_a_check_whose_condition_holds_still_runs(file_session, project):
    _condition_on_strict(project, source="context", key="dcc", op="equals", value="maya")
    _failing_strict(file_session)
    planned = {v["step"]: v["state"] for v in file_session.publish_plan()["validations"]}
    assert set(planned.values()) == {"idle"}
    states = {c["step"]: c["state"] for c in file_session.validate().checks}
    assert states["strict_again"] == "failed"


def test_a_condition_on_a_plugins_setting_reads_the_steps_own_value(file_session, project):
    from tik_manager5 import plugins

    strict = file_session._runner.registry.get("validator", "strict", "maya").plugin
    strict.settings = {"deep": plugins.Setting(False, type="bool")}
    _condition_on_strict(project, source="setting", key="deep", op="equals", value=True)
    states = {c["step"]: c["state"] for c in file_session.validate().checks}
    assert states["strict_again"] == "skipped"
    _rewrite_workflow(
        project,
        lambda steps: [
            dataclasses.replace(s, settings={"deep": True}) if s.id == "strict_again" else s
            for s in steps
        ],
    )
    states = {c["step"]: c["state"] for c in file_session.validate().checks}
    assert states["strict_again"] == "ok"


def test_the_checks_after_a_save_skip_what_the_publish_skips(file_session, project, handler):
    from tik_manager5.workflows.model import Condition

    when = Condition("context", "dcc", "equals", "houdini")
    _rewrite_workflow(
        project,
        lambda steps: [
            dataclasses.replace(s, when=when) if s.plugin == "ngons" else s for s in steps
        ],
    )
    handler.modified = True
    saved = file_session.save()
    assert saved.ok and [c["state"] for c in saved.checks] == ["skipped"]


def test_a_required_extract_of_a_workflow_file_cannot_be_switched_off(file_session):
    result = file_session.publish(notes="n", skip=["source"])
    assert _recorded_steps(result)["source"]["state"] == "ok"
    assert "source cannot be switched off; it ran." in result.details


def test_the_artists_settings_reach_a_workflow_files_steps(file_session):
    result = file_session.publish(notes="n", settings={"alembic": {"sub_steps": 4}})
    recorded = _recorded_steps(result)["abc"]
    assert recorded["settings"] == {"sub_steps": {"value": 4, "source": "artist"}}
    result = file_session.publish(
        notes="n", settings={"alembic": {"sub_steps": 4, "suffix": "_a"}, "abc": {"sub_steps": 5}}
    )
    recorded = _recorded_steps(result)["abc"]
    assert recorded["settings"] == {
        "sub_steps": {"value": 5, "source": "artist"},  # the step's own wins
        "suffix": {"value": "_a", "source": "artist"},
    }
    # Without a choice the category's settings (sub_steps 9) stay out of the file's publish.
    assert "settings" not in _recorded_steps(file_session.publish(notes="n"))["abc"]


@pytest.mark.parametrize("unavailable", [False, True])
@pytest.mark.parametrize("workflow", ["anim", "default"])
def test_switching_every_extract_off_reads_the_same_as_in_a_category(
    file_session, project, workflow, unavailable
):
    from tik_manager5.workflows import Step

    registry = file_session._plugin_runner().registry
    registry.get("extractor", "source", "maya").plugin.optional = True
    if unavailable:  # an extract this DCC does not have writes nothing either
        _rewrite_workflow(project, lambda steps: [*steps, Step("fbx", "fbx", kind="extractor")])
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", workflow)
    result = file_session.publish(notes="n", skip=["source", "alembic"])
    assert not result.ok
    assert result.message == "Every extract is switched off; switch one on to publish."
    assert not project["engine"].index.records("publish")


def test_only_a_setting_that_was_not_used_reads_as_one(file_session, project):
    from tik_manager5.plugins.settings import SettingsWarning
    from tik_manager5.workflows import Step

    _rewrite_workflow(project, lambda steps: [Step("gone", "gone_check", kind="validator"), *steps])
    with pytest.warns(SettingsWarning, match="nope"):
        result = file_session.publish(notes="n", settings={"alembic": {"nope": 1}})
    assert result.ok, (result.message, result.details)
    assert not [d for d in result.details if "gone" in d]  # the window shows the check
    assert [d for d in result.details if d.startswith("Setting not used: ")] == [
        "Setting not used: alembic: artist: unknown setting 'nope' ignored"
    ]


@pytest.mark.parametrize("why", ["nothing", "skipped"])
def test_a_category_publish_is_refused_when_an_extract_did_not_write_its_checks_file(
    file_session, project, monkeypatch, why
):
    """No workflow file: the extract runs and writes nothing, or says that it cannot run.
    The category's check of its file fails, as before workflow files could skip steps."""
    from tik_manager5 import plugins

    def extract(self, output_dir, context):
        if why == "skipped":
            raise plugins.PluginSkipped("No Alembic licence.")
        return []

    engine = project["engine"]
    engine.set_setting(
        "categories",
        "Animation",
        {
            "type": "shot",
            "validations": ["ngons", "abc_check"],
            "extracts": ["source", "alembic"],
        },
    )
    engine.set_metadata(project["shot"].id, "publish_workflow", "default")
    alembic = file_session._plugin_runner().registry.get("extractor", "alembic", "maya").plugin
    monkeypatch.setattr(alembic, "extract", extract)
    result = file_session.publish(notes="n")
    assert not result.ok
    assert result.message.startswith("The published files failed validation;")
    assert not engine.index.records("publish_version")


def test_a_converted_category_tells_the_artist_what_the_category_did(file_session, project):
    """In a DCC without one listed check, one listed extract and another DCC's extract."""
    from tik_bridge.plugins import shipped_for
    from tik_manager5.workflows import library_for, workflow_from_category

    assert "maya" in shipped_for("extract", "fbx")
    assert shipped_for("extract", "rig_extras") == ["trigger3"]
    definition = {
        "type": "shot",
        "validations": ["ngons", "gone_check"],
        "extracts": ["source", "fbx", "rig_extras"],
    }
    engine = project["engine"]
    engine.set_setting("categories", "Animation", definition)
    library_for(engine).write(workflow_from_category("converted", "Animation", definition, []))

    def told(workflow):
        engine.set_metadata(project["shot"].id, "publish_workflow", workflow)
        plan = file_session.publish_plan()
        result = file_session.publish(notes="n")
        assert result.ok, (result.message, result.details)
        checks = [(c["plugin"], c["state"], c["message"]) for c in plan["validations"]]
        recorded = [
            (v["plugin"], v["state"], v["message"])
            for v in result.publish_version.body["validations"]
        ]
        return plan["details"], result.details, checks, recorded

    by_category = told("default")
    assert told("converted") == by_category
    for details in by_category[:2]:
        assert [d for d in details if "available" in d] == ["fbx is not available in maya."]


def test_a_left_out_step_that_is_not_a_check_is_named_once(file_session, project):
    from tik_manager5.workflows import Step

    more = [
        Step("freeze", "gone_hook", kind="action"),
        Step("fbx", "fbx", kind="extractor"),
        Step("fbx_two", "fbx", kind="extractor"),
        Step("unsaid", "gone_too"),
    ]
    _rewrite_workflow(project, lambda steps: [*steps, *more])
    expected = [f"{name} is not available in maya." for name in ("gone_hook", "fbx", "gone_too")]
    plan = file_session.publish_plan()
    assert [d for d in plan["details"] if "available" in d or "installed" in d] == expected
    result = file_session.publish(notes="n")
    assert result.ok, (result.message, result.details)
    assert [d for d in result.details if "available" in d or "installed" in d] == expected


def test_the_hub_starts_without_a_console_window(monkeypatch, tmp_path):
    from tik_bridge import session

    started = []

    class Running:
        def wait(self, timeout):
            raise session.subprocess.TimeoutExpired("hub", timeout)

    def popen(args, **kw):
        started.append((args, kw))
        return Running()

    monkeypatch.setattr(session.subprocess, "Popen", popen)
    monkeypatch.setattr(session.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(session.sys, "platform", "win32")
    session._spawn(["python.exe", "run_hub.py"], {})
    args, kw = started[0]
    assert kw["creationflags"] == session._NO_WINDOW
    assert kw["stdin"] is session.subprocess.DEVNULL
    assert kw["stderr"] is session.subprocess.STDOUT
    assert session.hub_log_path() == str(tmp_path / "tik_manager5_hub.log")

    monkeypatch.setattr(session.sys, "platform", "linux")
    session._spawn(["python3", "run_hub.py"], {})
    assert "creationflags" not in started[1][1]


def test_a_path_python_must_be_able_to_run_the_hub(tmp_path, monkeypatch):
    """The Store alias and a Python without PySide6 start nothing, so they are not picked."""
    from tik_bridge import session

    monkeypatch.setattr(session, "_can_run_hub", lambda: False)
    monkeypatch.delenv("TIK_HUB_PYTHON", raising=False)
    alias = r"C:\Users\a\AppData\Local\Microsoft\WindowsApps\python3.exe"
    paths = {"python3": alias, "python": "/opt/py311/python"}
    monkeypatch.setattr(session.shutil, "which", lambda name: paths.get(name))
    asked = []
    monkeypatch.setattr(session, "_python_runs_hub", lambda python: asked.append(python) or False)
    assert session.find_hub_python(str(tmp_path)) is None
    assert asked == ["/opt/py311/python"]  # the alias is never even run
    monkeypatch.setattr(session, "_python_runs_hub", lambda python: True)
    assert session.find_hub_python(str(tmp_path)) == "/opt/py311/python"


def test_a_quoted_hub_command_loses_its_quotes_on_windows(monkeypatch):
    """Windows paths with spaces are quoted in TIK_HUB_COMMAND: the quotes must not reach
    the hub's arguments, and the backslashes must stay."""
    from tik_bridge import session

    launched = []
    monkeypatch.setattr(session.sys, "platform", "win32")
    command = r'"C:\Program Files\Py\python.exe" "C:\tik hub\run_hub.py" C:\tik\x'
    result = session.launch_hub(hub_command=command, launcher=lambda a, e: launched.append(a))
    assert result.ok
    assert launched == [[r"C:\Program Files\Py\python.exe", r"C:\tik hub\run_hub.py", r"C:\tik\x"]]
    monkeypatch.setattr(session.sys, "platform", "linux")
    assert session.split_command("'/opt/my py/python' -m hub") == ["/opt/my py/python", "-m", "hub"]


def test_a_hub_that_fails_to_start_says_why(tmp_path, monkeypatch):
    import os
    import sys

    from tik_bridge import session

    monkeypatch.setattr(session.tempfile, "gettempdir", lambda: str(tmp_path))
    (tmp_path / "tik_manager5_hub.log").write_text("an older run\n")
    script = "import sys; print('ModuleNotFoundError: No module named PySide6'); sys.exit(1)"
    with pytest.raises(RuntimeError, match="No module named PySide6") as raised:
        session.spawn_hub([sys.executable, "-c", script], dict(os.environ))
    assert "older run" not in str(raised.value)
    result = session.launch_hub(hub_command="", hub_finder=lambda: [sys.executable, "-c", script])
    assert not result.ok and "did not start" in result.message


def test_a_dcc_menu_never_waits_for_the_hub_to_start(tmp_path, monkeypatch):
    """With ``on_failure`` the start-up watch runs on a thread: the DCC's main thread gets
    the process back at once, and a hub that fails still says why."""
    import os
    import sys
    import threading
    import time

    from tik_bridge import session

    monkeypatch.setattr(session.tempfile, "gettempdir", lambda: str(tmp_path))
    said = []
    heard = threading.Event()

    def failed(message):
        said.append(message)
        heard.set()

    slow = "import time, sys; time.sleep(0.3); print('No module named PySide6'); sys.exit(1)"
    started = time.monotonic()
    process = session.spawn_hub([sys.executable, "-c", slow], dict(os.environ), on_failure=failed)
    assert time.monotonic() - started < session._START_GRACE_S / 2
    assert heard.wait(30)
    assert "No module named PySide6" in said[0] and process.poll() == 1

    said.clear()
    fine = "import time; time.sleep(1.5)"
    process = session.spawn_hub([sys.executable, "-c", fine], dict(os.environ), on_failure=failed)
    process.wait(30)
    time.sleep(0.2)
    assert said == []


def test_the_hub_does_not_inherit_the_dccs_python(tmp_path, monkeypatch):
    """Houdini sets PYTHONHOME to its own Python: a hub started with it loads Houdini's
    standard library and dies ("SRE module mismatch"). The hub, and the check of a Python
    that might run it, get the environment without the DCC's Python and Qt settings."""
    import os
    import sys

    from tik_bridge import session

    monkeypatch.setattr(session.tempfile, "gettempdir", lambda: str(tmp_path))
    dcc_env = dict(os.environ)
    dcc_env.update(
        PYTHONHOME=str(tmp_path / "houdini" / "python311"),  # breaks any other Python
        PYTHONPATH=str(tmp_path / "houdini" / "lib"),
        QT_PLUGIN_PATH=str(tmp_path / "houdini" / "qt"),
        TIK_PROJECT_ROOT=str(tmp_path / "project"),
    )
    out = tmp_path / "env.txt"
    script = (
        "import os, sys; open(sys.argv[1], 'w').write(repr(sorted("
        "k for k in ('PYTHONHOME', 'PYTHONPATH', 'QT_PLUGIN_PATH', 'TIK_PROJECT_ROOT') "
        "if k in os.environ)))"
    )
    process = session.spawn_hub([sys.executable, "-c", script, str(out)], dcc_env)
    process.wait(timeout=30)
    assert out.read_text() == "['TIK_PROJECT_ROOT']"

    monkeypatch.setenv("PYTHONHOME", str(tmp_path / "houdini" / "python311"))
    seen = []
    done = session.subprocess.CompletedProcess([], 0)
    monkeypatch.setattr(session.subprocess, "run", lambda a, **kw: seen.append(kw["env"]) or done)
    session._CHECKED.clear()
    session._python_runs_hub("/opt/py311/python")
    assert "PYTHONHOME" not in seen[0]


def test_extracted_elements_name_their_extractor_and_keep_colliding_roles(tmp_path):
    from tik_manager5.plugins import ExtractedElement

    a = ExtractedElement("preview", tmp_path / "a.mp4")
    b = ExtractedElement("preview", tmp_path / "b.usd", {"bundled": False})
    out = session_mod._as_elements([(a, "playblast"), (b, "usd"), ("scene", tmp_path / "s.ma")])
    assert [role for role, _path in out] == ["preview", "usd.preview", "scene"]
    assert out[0].meta == {"extractor": "playblast"}
    assert out[1].meta == {"bundled": False, "extractor": "usd"}


def test_a_validator_fix_is_saved_before_extracting(wf_session, project):
    # TM5-106 and decision 0012 (amended 2026-12-13): the fix is saved over the open work
    # version and the publish points at it.
    WF_STATE["ngons_fix"] = True
    result = wf_session.publish("fixed ngons")
    assert result.ok, (result.message, result.details)
    assert (
        "The validators' fixes changed the scene; saved the scene over v001 to publish from."
        in result.details
    )
    assert result.message.endswith("from work version v001. v001 holds the validators' fixes.")
    sealed = project["engine"].get(result.publish_version.body["work_version_id"])
    assert sealed.body["number"] == 1
    # The scene extractor saw the fixed scene.
    root = Path(project["engine"].project_root)
    (scene,) = [e for e in result.publish_version.body["elements"] if e["role"] == "scene"]
    # The scene extractor saw the fixed scene (the fake's in-place save marks it).
    assert (root / scene["path"]).read_text() == "triangulated (saved)"


def _preview_registry(seen):
    from tik_manager5 import plugins
    from tik_manager5.plugins.settings import Setting

    class Preview(plugins.Extractor):
        name = "preview"
        dcc = "maya"
        role = "preview"
        uses_publish_version = False
        settings = {
            "cameras": Setting([], type="list"),
            "start_frame": Setting(None, type="float"),
            "end_frame": Setting(None, type="float"),
            "resolution": Setting([1920, 1080], type="vector2Int"),
        }

        def default_settings(self):
            values = super().default_settings()
            values["cameras"] = ["shotCam", "witness"]
            return values

        def extract(self, output_dir, context):
            seen.append(dict(context.settings))
            if context.settings.get("fail"):
                raise plugins.PluginFailure("Playblast failed.")
            frames = Path(output_dir) / "main_preview"
            frames.mkdir()
            for frame in (1001, 1002):
                (frames / f"shotCam.{frame}.jpg").write_text("jpg")
            movie = Path(output_dir) / "main_review.mp4"
            movie.write_text("mp4")
            return [
                self.element(frames, bundled=True),
                self.element(movie, role="review", preview=True),
            ]

    registry = plugins.PluginRegistry()
    registry.register(Preview)
    return registry


def test_create_a_preview_of_the_open_work_version(project, handler):
    from tik_bridge.dcc_host import result_dict
    from tik_manager5 import plugins

    seen = []
    runner = plugins.PublishRunner(_preview_registry(seen), "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    assert not session.preview_options()["ok"]  # untitled
    version = start(session, project).work_version
    options = session.preview_options()
    assert options["ok"], options["message"]
    assert options["cameras"] == ["shotCam", "witness"]
    assert options["selected"] == options["cameras"]
    assert options["label"] == "anim_Animation_main v001" and options["resolution"] == [1920, 1080]

    handler.modified = True
    result = session.create_preview(
        cameras=["shotCam"], start_frame=1001, end_frame=1002, label="blocking"
    )
    assert result.ok, (result.message, result.details)
    assert "Made a preview of anim_Animation_main v001 (a movie)" in result.message
    assert "unsaved changes" in result.message
    assert seen[-1]["cameras"] == ["shotCam"] and seen[-1]["start_frame"] == 1001
    (preview,) = project["engine"].previews_of(version.id)
    assert preview["label"] == "blocking" and preview["modified"] is True
    assert preview["movies"][0].endswith("/main_review.mp4")
    assert preview["sequences"][0]["name"] == "shotCam"
    assert preview["settings"]["cameras"] == ["shotCam"]
    sent = result_dict(result)  # which preview it was, for the hub to send to review
    assert sent["version_id"] == version.id and sent["preview_id"] == preview["annotation_id"]
    assert not {"version_id", "preview_id"} & set(result_dict(session.save()))


def test_a_preview_without_its_movie_says_why(project, handler):
    import logging

    from tik_manager5 import plugins

    seen = []
    registry = _preview_registry(seen)
    extractor = type(registry.get("extractor", "preview", "maya").plugin())
    original = extractor.extract

    def images_only(self, output_dir, context):
        elements = original(self, output_dir, context)
        logging.getLogger("tik_bridge.plugins._preview").warning("No video preview: no ffmpeg.")
        (Path(output_dir) / "main_review.mp4").unlink()
        return elements[:1]

    extractor.extract = images_only
    runner = plugins.PublishRunner(registry, "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    start(session, project)
    result = session.create_preview()
    assert result.ok, (result.message, result.details)
    assert "(the images)" in result.message
    assert result.message.endswith("No video preview: no ffmpeg.")


def test_a_failed_preview_records_nothing(project, handler):
    from tik_manager5 import plugins

    runner = plugins.PublishRunner(_preview_registry([]), "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    version = start(session, project).work_version
    session._preview_values = lambda *a: {"fail": True}
    result = session.create_preview()
    assert not result.ok and "Playblast failed" in result.message
    assert project["engine"].previews_of(version.id) == []


def test_no_preview_without_a_preview_extractor(session, project):
    start(session, project)
    options = session.preview_options()
    assert not options["ok"]
    assert not session.create_preview().ok


def test_the_context_knows_the_latest_version_and_ingest_records_its_source(
    project, handler, tmp_path
):
    """TM5-155: the open scene's work says its newest version; Ingest Version records
    the scene it took in (path, host, sha256)."""
    session = Session(
        project["engine"], handler, launcher=lambda args, env: None, hub_finder=lambda: None
    )
    first = session.new_work(project["category"].id, "main").work_version
    second = session.increment_version().work_version
    session.open_work_version(first.id)
    ctx = session.context()
    assert ctx.number == 1 and ctx.latest_number == 2 and not ctx.is_latest
    assert ctx.latest_text == "latest is v002 by arda" and ctx.latest_id == second.id
    assert "latest is v002 by arda" in ctx.label

    outside = tmp_path / "elsewhere" / "scene.ma"
    outside.parent.mkdir()
    outside.write_text("outside")
    handler.scene = str(outside)
    ingested = session.ingest_version(first.parent_id).work_version
    source = ingested.body["ingested_from"]
    assert source["path"] == str(outside) and len(source["sha256"]) == 64 and source["host"]


def test_the_context_reads_only_the_newest_live_version(project, handler):
    """The context asks the index for the newest live work version instead of listing
    every version of the work (it runs on every heartbeat); a deleted one is skipped."""
    engine = project["engine"]
    session = Session(engine, handler, launcher=lambda args, env: None, hub_finder=lambda: None)
    first = session.new_work(project["category"].id, "main").work_version
    second = session.increment_version().work_version
    third = session.increment_version().work_version
    engine.delete_version(third.id)
    session.open_work_version(first.id)
    asked = []
    latest = engine.index.latest_work_version
    engine.index.latest_work_version = lambda work_id: asked.append(work_id) or latest(work_id)
    ctx = session.context()
    assert first.parent_id in asked
    assert ctx.latest_number == 2 and ctx.latest_id == second.id
    assert ctx.latest_author == second.body["author"] and not ctx.is_latest


def test_plugin_settings_stack_with_their_sources_in_the_provenance(wf_session, project):
    """TM5-169: the project's plugins settings, metadata bound by declaration, and the
    artist's edit for this publish, each recorded with where it came from."""
    engine = project["engine"]
    engine.set_setting("plugins", "cache_wf", {"Animation": {"sub_steps": 2}, "nope": 1})
    engine.set_metadata(project["shot"].id, "start_frame", 1001)
    engine.set_metadata(project["shot"].id, "resolution", [1920, 1080])
    plan = wf_session.publish_plan()
    cache = next(e for e in plan["extracts"] if e["plugin"] == "cache_wf")
    assert cache["values"]["Animation"] == {"start_frame": 1001, "sub_steps": 2}
    assert cache["sources"]["Animation.start_frame"] == {
        "source": "metadata",
        "key": "start_frame",
        "from": "SH010",
    }
    assert cache["sources"]["Animation.sub_steps"] == {"source": "project"}

    result = wf_session.publish("abc", settings={"cache_wf": {"Animation": {"sub_steps": 4}}})
    assert result.ok, (result.message, result.details)
    used = WF_STATE["cache_settings"]
    assert used["Animation"] == {"start_frame": 1001, "sub_steps": 4}
    assert used["resolution"] == ""  # same name as the metadata key, but not bound
    assert "Setting not used: cache_wf: project: unknown setting 'nope' ignored" in result.details
    steps = {s["id"]: s for s in result.publish_version.body["workflow"]["steps"]}
    assert steps["cache_wf"]["settings"] == {
        "Animation.start_frame": {
            "value": 1001,
            "source": "metadata",
            "key": "start_frame",
            "from": "SH010",
        },
        "Animation.sub_steps": {"value": 4, "source": "artist"},
    }
    assert "settings" not in steps["ngons_wf"]  # nothing set: the plugin's defaults


def _go_local(project, monkeypatch, tmp_path):
    """Localization required for the project, the Local Cache Folder in tmp (TM5-133)."""
    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path.parent / (tmp_path.name + "-local")))
    engine = project["engine"]
    engine.set_setting("localization", "policy", "required")
    engine.local.forget_settings()
    return engine


def test_a_local_save_says_it_is_on_this_machine_and_sends(
    session, project, handler, monkeypatch, tmp_path
):
    engine = _go_local(project, monkeypatch, tmp_path)
    result = start(session, project)
    assert result.message == f"Saved {WORK} v001 on this machine (not sent to the studio)."
    record = result.work_version
    assert not (project["root"] / record.body["scene_path"]).exists()
    assert engine.storage_state([record.id])[record.id]["where"] == "local"
    assert engine.storage_state([record.id])[record.id]["unsent"] is True
    handler.modified = True
    saved = session.save()
    assert saved.message == "Saved v001 on this machine (not sent to the studio)."
    (sent,) = engine.send([record.id])
    assert sent.ok and sent.message == "Sent v001 to the studio."
    assert (project["root"] / record.body["scene_path"]).read_text() == "scene (saved)"
    assert engine.storage_state([record.id])[record.id]["where"] == "origin"
    assert engine.unsent_versions() == []


def test_a_closing_dcc_sends_what_it_saved(session, project, handler, monkeypatch, tmp_path):
    """send_on_close (TM5-137): at exit every session queues this artist's unsent versions
    and sends them within the budget; what is left stays queued."""
    from tik_bridge import session as session_module

    engine = _go_local(project, monkeypatch, tmp_path)
    assert session.send_on_exit() is None  # nothing saved here yet
    record = start(session, project).work_version
    assert session in session_module._EXIT_SESSIONS
    assert session.send_on_exit(budget=0.0).endswith("1 left in the queue; the hub sends them.")
    session_module._send_all_on_exit()
    assert (project["root"] / record.body["scene_path"]).exists()
    assert engine.unsent_versions() == []
    assert [j.state for j in engine.transfer_jobs()] == ["done"]
    engine.set_setting("localization", "send_on_close", False)
    engine.local.forget_settings()
    increment = session.increment_version("more")
    assert increment.ok and session.send_on_exit() is None
    assert engine.unsent_versions() != []


def test_publishes_from_local_work(session, project, handler, monkeypatch, tmp_path):
    """TM5-134: staged by default; with Cache Publish Files the DCC says it stayed here."""
    from tik_manager5.engine.settings import UserSettings

    engine = _go_local(project, monkeypatch, tmp_path)
    start(session, project)
    staged = session.publish("first")
    assert staged.ok, staged.message
    assert "on this machine" not in staged.message
    element = staged.publish_version.body["elements"][0]["path"]
    assert (project["root"] / element).is_file()
    engine.set_setting("localization", "cache_publishes", True)
    UserSettings.load().set("local_cache", "cache_publishes", True)
    engine.local.forget_settings()
    handler.modified = True
    cached = session.publish("second")
    assert cached.ok, cached.message
    assert cached.message.endswith("It is on this machine (not sent to the studio).")
    assert any("wait until it is sent" in d for d in cached.details)
    element = cached.publish_version.body["elements"][0]["path"]
    assert not (project["root"] / element).exists()


def test_a_publish_notices_its_preview_has_no_movie():
    """Create Preview says why there is no movie; a publish's preview extract did not."""
    from types import SimpleNamespace

    from tik_bridge.session import _preview_without_movie

    def step(*roles, state="ok"):
        elements = [SimpleNamespace(role=r) for r in roles]
        return SimpleNamespace(kind="extractor", state=state, elements=elements)

    assert _preview_without_movie([step("source"), step("preview")])
    assert not _preview_without_movie([step("preview", "review")])
    assert not _preview_without_movie([step("source"), step("preview", state="failed")])
    assert not _preview_without_movie([step("source", "alembic")])


def test_the_no_movie_note_names_the_fix(session, project, monkeypatch):
    from tik_manager5 import media

    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: None)
    assert "ffmpeg was not found" in session.no_movie_note()
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: "C:/ffmpeg.exe")
    assert "could not convert" in session.no_movie_note()
    project["engine"].set_setting("preview", "format", "image")
    assert session.no_movie_note() == ""


def test_houdini_and_nuke_find_the_python_tik_dcc_install_recorded(tmp_path, monkeypatch):
    """Houdini and Nuke bring no PySide6: the hub runs with the Python ``tik dcc install``
    recorded, else a source checkout's .venv, once it proves it can run the hub."""
    import os

    from tik_bridge import session
    from tik_manager5.integrations.install import record_hub_python

    monkeypatch.setattr(session, "_can_run_hub", lambda: False)
    monkeypatch.delenv("TIK_HUB_PYTHON", raising=False)
    monkeypatch.setattr(session.shutil, "which", lambda name: None)
    runs = {}
    monkeypatch.setattr(session, "_python_runs_hub", lambda python: runs.get(python, False))
    assert session.find_hub_python(str(tmp_path)) is None

    venv = tmp_path / ".venv" / "bin" / "python"
    venv.parent.mkdir(parents=True)
    venv.write_text("")
    assert session.find_hub_python(str(tmp_path)) is None  # no PySide6 in it
    runs[str(venv)] = True
    assert session.find_hub_python(str(tmp_path)) == os.path.normpath(str(venv))

    recorded = tmp_path / "py311" / "python.exe"
    recorded.parent.mkdir()
    recorded.write_text("")
    assert record_hub_python(str(recorded)) == str(recorded)
    assert session.recorded_hub_python() == str(recorded)
    runs[str(recorded)] = True
    assert session.find_hub_python(str(tmp_path)) == os.path.normpath(str(recorded))


def test_a_path_import_the_dcc_cannot_do_says_so(project):
    from tik_bridge.session import Session

    class NoPathImport:
        name = "3dsmax"

    session = Session(project["engine"], NoPathImport(), launcher=lambda a, e: None)
    result = session.ingest_file("/tmp/x.max", "import")
    assert not result.ok
    assert result.message.startswith("3dsmax cannot import a file by its path")
