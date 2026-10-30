"""Save and publish hooks (TM5-170): pre hooks veto before a number is claimed, post hooks
get the write-once record, a failing post hook never undoes it."""

from __future__ import annotations

import pytest

from tik_manager5.plugins import Hook, HookEvent, PluginRegistry, Veto

from .conftest import FakeSceneHandler

SEEN: list[HookEvent] = []


class NoFridays(Hook):
    """Refuses publishes whose notes say 'friday'; records every post event."""

    label = "No Friday publishes"
    records = ("publish_version",)

    def pre(self, event):
        SEEN.append(event)
        if "friday" in str(event.info.get("notes", "")).lower():
            self.veto("nothing ships on a Friday")

    def post(self, event):
        SEEN.append(event)
        return f"told the farm about v{event.record.body['number']:03d}"


class SaveLog(Hook):
    records = ("work_version",)

    def post(self, event):
        SEEN.append(event)


class Broken(Hook):
    label = "Broken hook"
    records = ("work_version",)

    def post(self, event):
        raise RuntimeError("the database is down")


class Crashing(Hook):
    label = "Crashing check"
    records = ("work_version",)
    actions = ("new_work_version",)

    def pre(self, event):
        raise KeyError("oops")


@pytest.fixture(autouse=True)
def _clear():
    SEEN.clear()


def _use(engine, *hooks):
    registry = PluginRegistry()
    for hook in hooks:
        registry.register(hook)
    engine.hooks.use(registry)


def test_post_save_hooks_get_the_record_and_are_recorded_on_it(engine, shot):
    _use(engine, SaveLog)
    record = engine.new_work_version(shot["work"].id, FakeSceneHandler(), "first")
    (event,) = SEEN
    assert event.phase == "post" and event.action == "new_work_version"
    assert event.record.id == record.id and event.record_kind == "work_version"
    assert event.info["work"] == "anim_Animation_main" and event.info["category"] == "Animation"
    assert event.dcc == "maya" and event.principal == "arda"
    ran = engine.index.value(record.id, "hooks")
    assert ran["action"] == "new_work_version"
    (entry,) = ran["ran"]
    assert entry["hook"] == "savelog" and entry["state"] == "ok" and entry["sha256"]

    engine.save(record.id, FakeSceneHandler())
    assert [e.action for e in SEEN] == ["new_work_version", "save"]


def test_a_pre_hook_vetoes_before_the_number_is_claimed(engine, shot):
    _use(engine, NoFridays)
    work_version = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    with pytest.raises(Veto) as caught:
        engine.publish_snapshot(work_version.id, "Friday fixes")
    assert str(caught.value) == "No Friday publishes stopped the publish: nothing ships on a Friday"
    assert caught.value.hook == "nofridays" and caught.value.reason == "nothing ships on a Friday"
    assert engine.publish_of(shot["work"].id) is None
    assert engine.expected_publish_number(work_version.id) == 1

    record = engine.publish_snapshot(work_version.id, "monday")
    assert record.body["number"] == 1
    assert engine.publish_messages[0] == "told the farm about v001"
    assert SEEN[-1].phase == "post" and SEEN[-1].record.id == record.id
    assert engine.index.value(record.id, "hooks")["ran"][0]["state"] == "ok"


def test_prepare_publish_runs_pre_hooks_unless_a_workflow_did(engine, shot):
    _use(engine, NoFridays)
    work_version = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    engine.prepare_publish(work_version.id)
    assert [e.phase for e in SEEN] == ["pre"]
    assert SEEN[0].target_id == work_version.id and SEEN[0].info["number"] == 1
    engine.prepare_publish(work_version.id, hooks=False)
    assert len(SEEN) == 1


def test_a_failing_post_hook_is_shown_and_keeps_the_record(engine, shot):
    _use(engine, Broken, SaveLog)
    record = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert engine.get(record.id).id == record.id
    assert engine.hook_messages == ["Broken hook failed after the save: the database is down"]
    states = [e["state"] for e in engine.index.value(record.id, "hooks")["ran"]]
    assert states == ["failed", "ok"]
    assert len(SEEN) == 1  # the next hook still ran


def test_a_crashing_pre_hook_stops_the_save(engine, shot):
    _use(engine, Crashing)
    with pytest.raises(Veto, match="Crashing check stopped the save: it could not run"):
        engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert engine.latest_work_version(shot["work"].id) is None


def test_hooks_for_another_dcc_do_not_run(engine, shot):
    class HoudiniOnly(Hook):
        dcc = "houdini"
        records = ("work_version",)

        def post(self, event):
            SEEN.append(event)

    _use(engine, HoudiniOnly)
    engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert SEEN == []


def test_listeners_hear_every_post_event(engine, shot):
    _use(engine)
    heard = []
    engine.hooks.listen(heard.append)
    record = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert [e.record.id for e in heard] == [record.id]
    assert engine.index.value(record.id, "hooks") is None  # a listener is not a hook


def test_hooks_load_from_the_project_plugin_folder(engine, shot, tmp_path):
    folder = tmp_path / ".tik" / "plugins"
    folder.mkdir(parents=True)
    (folder / "stamp.py").write_text(
        "from tik_manager5.plugins import Hook\n"
        "class Stamp(Hook):\n"
        "    records = ('work_version',)\n"
        "    def post(self, event):\n"
        "        return 'stamped'\n"
    )
    record = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert engine.hook_messages == ["stamped"]
    (entry,) = engine.index.value(record.id, "hooks")["ran"]
    assert entry["scope"] == "project"


class NoCopies(Hook):
    records = ("work_version",)
    actions = ("new_work_version",)

    def pre(self, event):
        SEEN.append(event)
        if "copy" in str(event.info.get("notes", "")):
            self.veto("no copies")


def test_copied_in_and_continued_versions_run_the_hooks(engine, shot, tmp_path):
    _use(engine, SaveLog)
    source = tmp_path / "brief.txt"
    source.write_text("brief")
    _work, copied, _ = engine.create_work_from_file(shot["category"].id, "brief", source)
    continued = engine.continue_from(copied.id, "again")
    assert [(e.phase, e.record.id) for e in SEEN] == [("post", copied.id), ("post", continued.id)]
    for record in (copied, continued):
        assert engine.index.value(record.id, "hooks")["action"] == "new_work_version"


def test_a_pre_hook_vetoes_continue_from_before_the_number_is_claimed(engine, shot):
    first = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    _use(engine, NoCopies)
    with pytest.raises(Veto, match="no copies"):
        engine.continue_from(first.id, "a copy")
    assert len(engine.children(shot["work"].id, "work_version")) == 1
    assert SEEN[0].phase == "pre" and SEEN[0].info["work_id"] == shot["work"].id


class HoudiniOnly(Hook):
    records = ("work_version",)
    actions = ("new_work_version",)
    dcc = "houdini"

    def pre(self, event):
        SEEN.append(event)
        self.veto("houdini only")


def test_a_pre_hook_for_another_dcc_skips_a_file_copied_in(engine, shot, tmp_path):
    _use(engine, HoudiniOnly, NoCopies)
    source = tmp_path / "layout.ma"
    source.write_text("maya")
    work, first, created = engine.create_work_from_file(shot["category"].id, "layout", source)
    assert created and work.body["dcc"] == "maya"
    assert [(e.phase, e.dcc, e.info["work"]) for e in SEEN] == [("pre", "maya", "layout")]
    SEEN.clear()
    with pytest.raises(Veto, match="no copies"):
        engine.create_work_from_file(shot["category"].id, "layout", source, notes="a copy")
    (event,) = SEEN
    assert event.target_id == work.id and event.info["work_id"] == work.id
    assert event.dcc == "maya" and event.info["category"]
    assert len(engine.children(work.id, "work_version")) == 1


def test_a_vetoed_copy_in_creates_no_work(engine, shot, tmp_path):
    _use(engine, NoCopies)
    source = tmp_path / "brief.txt"
    source.write_text("brief")
    before = engine.children(shot["category"].id, "work")
    with pytest.raises(Veto, match="no copies"):
        engine.create_work_from_file(shot["category"].id, "brief", source, notes="a copy")
    assert engine.children(shot["category"].id, "work") == before
