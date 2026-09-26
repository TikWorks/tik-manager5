from __future__ import annotations

import dataclasses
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


def start(session, project, name="main", notes="first"):
    result = session.new_work(project["task"].id, name, notes)
    assert result.ok, result.message
    return result


def test_untitled_scene_has_no_context(session):
    assert session.context() is None
    assert session.context_label() == "Untitled scene"
    result = session.save()
    assert not result.ok
    assert "New Work" in result.message


def test_new_work_then_context(session, project, handler):
    result = start(session, project)
    version = result.version
    assert version.body["number"] == 1
    assert version.body["notes"] == "first"
    assert version.body["thumbnail"].endswith("main_v001.jpg")
    assert (project["root"] / version.body["scene_path"]).read_text() == "scene"
    assert handler.scene.endswith("main_v001.ma")

    ctx = session.context()
    assert ctx.version_id == version.id
    assert ctx.mine and not ctx.frozen
    assert ctx.label == "SH010 / animation / v001, yours"
    assert ctx.long_label == "SEQ01 / SH010 / anim / main / v001"


def test_new_work_reuses_existing_work(session, project):
    first = start(session, project)
    second = start(session, project, name="MAIN", notes="again")
    assert second.version.parent_id == first.version.parent_id
    assert second.version.body["number"] == 2
    assert second.version.body["derived_from"] == first.version.id


def test_save_overwrites_own_version(session, project, handler):
    start(session, project)
    handler.modified = True
    result = session.save("ignored")
    assert result.ok and not result.fell_back
    assert result.message == "Saved v001."
    assert handler.saves[-1][0] == "save"
    assert session.context().number == 1


def test_version_up_with_notes_keeps_format(session, project, handler):
    start(session, project)
    # Pretend the artist saved the scene as .mb by hand; version up keeps .mb.
    mb = Path(handler.scene).with_suffix(".mb")
    mb.write_text("binary")
    handler.scene = str(mb)
    # Not a version any more -> no context.
    assert session.version_up().ok is False

    handler.scene = str(mb.with_suffix(".ma"))
    result = session.version_up("blocking pass")
    assert result.ok
    assert result.version.body["number"] == 2
    assert result.version.body["notes"] == "blocking pass"
    assert result.version.body["file_format"] == ".ma"
    assert session.context().number == 2


def test_save_on_published_version_becomes_version_up(session, project, handler):
    start(session, project)
    published = session.publish("first publish")
    assert published.ok, published.message
    assert session.context().frozen
    assert session.context().label.endswith("v001, yours, published")

    handler.modified = True
    result = session.save("tweak")
    assert result.ok
    assert result.fell_back
    assert "published" in result.version_up_reason
    assert result.message.startswith("Save became Version Up:")
    assert result.message.endswith("Saved v002.")
    assert result.version.body["notes"] == "tweak"
    assert session.context().number == 2


def test_save_on_someone_elses_version_becomes_version_up(session, project, handler):
    start(session, project)
    anil_engine = open_engine(str(project["root"]), user="anil")
    anil = Session(anil_engine, FakeHandler(content="anil"))
    anil.handler.open(handler.scene)
    ctx = anil.context()
    assert ctx.label == "SH010 / animation / v001, by arda"
    assert not ctx.mine

    result = anil.save()
    assert result.fell_back
    assert "arda" in result.version_up_reason
    assert result.version.body["author"] == "anil"
    assert result.version.body["derived_from"] == ctx.version_id


def test_publish_scene_copy(session, project, handler):
    start(session, project)
    handler.stamps["refNode"] = ("pub-upstream", 3)
    session.version_up("with input")
    result = session.publish("to lighting")
    assert result.ok, result.message
    publish = result.publish
    assert publish.body["entry"] == "scene"
    assert publish.body["notes"] == "to lighting"
    assert publish.body["inputs"] == ["pub-upstream"]
    element = publish.body["elements"][0]
    assert element["path"].endswith("publish/main/v001/main_v002.ma")
    assert project["engine"].verify_publish(publish.id) == []
    assert result.message == "Published main v001 from v002."


def test_publish_saves_unsaved_changes_first(session, project, handler):
    start(session, project)
    handler.modified = True
    result = session.publish()
    assert result.ok
    assert result.details == ["Saved v001."]


def test_publish_without_context(session):
    assert not session.publish().ok


@dataclasses.dataclass(frozen=True)
class _Ctx:
    step: str = ""
    name: str = ""
    version: int = 0
    output_dir: object = None
    elements: tuple = ()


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
    """Duck-types tik.plugins.PublishRunner: context / validate / extract."""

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
        self.calls.append(("extract", output_dir))
        path = Path(output_dir) / "cache.abc"
        path.write_text("abc")
        return [_Outcome("alembic", "ok", [_Element("alembic", path)])]


def test_publish_through_runner(project, handler):
    runner = FakeRunner()
    session = Session(project["engine"], handler, runner=runner)
    start(session, project)
    result = session.publish("abc")
    assert result.ok, result.message
    assert result.publish.body["entry"] == "alembic"
    ctx = runner.calls[0][2]
    assert (ctx.step, ctx.name, ctx.version) == ("animation", "main", 1)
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
    assert not project["engine"].index.records("product")


def test_real_plugin_runner_when_installed(project, handler):
    plugins = pytest.importorskip("tik.plugins")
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


def test_open_hub(session, project):
    launched = []
    session._launcher = lambda args, env: launched.append((args, env))
    session.hub_command = None
    assert not session.open_hub().ok
    session.hub_command = "tik hub --dock"
    start(session, project)
    assert session.open_hub().ok
    args, env = launched[0]
    assert args == ["tik", "hub", "--dock"]
    assert env["TIK_FOCUS_ID"] == session.context().version_id
    assert env["TIK_PROJECT_ROOT"] == str(project["root"])


def test_open_version(session, project, handler):
    first = start(session, project).version
    session.version_up()
    result = session.open_version(first.id)
    assert result.ok
    assert session.context().version_id == first.id


def test_tasks_listing(session):
    tasks = session.tasks()
    assert [t.label for t in tasks] == ["SEQ01 / SH010 / anim"]


def test_errors_become_results(session, project):
    result = session.new_work(project["task"].id, "")
    assert not result.ok
    assert result.error is not None


def test_find_project_root(tmp_path):
    (tmp_path / ".tik").mkdir()
    deep = tmp_path / "a" / "b"
    deep.mkdir(parents=True)
    scene = deep / "x.ma"
    scene.write_text("")
    assert find_project_root(str(scene)) == str(tmp_path)
    assert find_project_root(None) is None


def test_remote_engine_explains(monkeypatch):
    with pytest.raises(EngineUnavailable, match="Python 3.11"):
        RemoteEngine()
    monkeypatch.setattr(session_mod, "_python", lambda: (3, 9))
    with pytest.raises(EngineUnavailable, match="runs Python 3.9"):
        open_engine("/nowhere")


def test_standalone_handler_session(project, tmp_path):
    from tik_bridge.handlers.standalone import StandaloneHandler

    source = tmp_path / "comp.nk"
    source.write_text("nuke script")
    handler = StandaloneHandler(source_path=str(source), launch=False)
    assert handler.file_formats == [".nk"]
    session = Session(project["engine"], handler)
    result = session.new_work(project["task"].id, "comp")
    assert result.ok, result.message
    saved = project["root"] / result.version.body["scene_path"]
    assert saved.read_text() == "nuke script"
    assert result.version.body["thumbnail"] is None
    handler.write_input_stamp("read1", "pub-plate", 7)
    assert handler.read_input_stamps() == ["pub-plate"]
    handler.open(str(saved))
    assert session.context().work_name == "comp"
