"""The pre-flight in the DCC (TM5-153): what a save checks, what a ``block`` refuses before
a number is claimed, and the Fix that sets the scene from the project."""

from __future__ import annotations

from tik_bridge.dcc_host import DccHost
from tik_bridge.handlers.base import FrameRanges
from tik_bridge.session import Session
from tik_manager5.sidecar.client import SidecarClient

from .conftest import FakeHandler


class TimedHandler(FakeHandler):
    """A DCC with a timeline: 24 fps, 1-100."""

    def __init__(self):
        super().__init__()
        self.fps = 24.0
        self.ranges = FrameRanges(1, 1, 100, 100)

    def get_fps(self):
        return self.fps

    def set_fps(self, fps):
        self.fps = float(fps)

    def get_ranges(self):
        return self.ranges

    def set_ranges(self, ranges):
        self.ranges = FrameRanges(*ranges)


def _session(project, handler):
    return Session(
        project["engine"], handler, launcher=lambda args, env: None, hub_finder=lambda: None
    )


def _shot_metadata(project, **policies):
    engine = project["engine"]
    engine.set_metadata(project["shot"].id, "fps", 25)
    engine.set_metadata(project["shot"].id, "start_frame", 1001)
    engine.set_metadata(project["shot"].id, "end_frame", 1100)
    engine.set_metadata(project["shot"].id, "pre_handle", 5)
    engine.set_metadata(project["shot"].id, "pre_roll", 10)
    for key, value in policies.items():
        engine.set_setting("checks", key, value)


def test_findings_warn_and_the_save_goes_on(project):
    handler = TimedHandler()
    session = _session(project, handler)
    saved = session.new_work(project["category"].id, "main", apply_metadata=False)
    assert saved.ok
    _shot_metadata(project)
    found = session.check("save")
    assert [(f["key"], f["fixable"], f["blocking"]) for f in found] == [
        ("fps", True, False),
        ("frame_range", True, False),
    ]
    assert found[1]["expected"] == [986, 996, 1100, 1100]
    assert session.save().ok


def test_block_refuses_before_a_number_is_claimed(project):
    handler = TimedHandler()
    session = _session(project, handler)
    assert session.new_work(project["category"].id, "main", apply_metadata=False).ok
    _shot_metadata(project, fps="block")
    engine = project["engine"]
    (work,) = engine.children(project["category"].id, "work")
    for result in (
        session.save(),
        session.increment_version(),
        session.ingest_version(work.id),
    ):
        assert not result.ok
        assert result.message.startswith("The project blocks this until the scene matches")
        assert "24 fps" in result.message and len(result.details) == 2
    assert [v.body["number"] for v in engine.index.work_versions(work.id)] == [1]

    refused = session.new_work(project["category"].id, "other", apply_metadata=False)
    assert not refused.ok
    assert [w.body["name"] for w in engine.children(project["category"].id, "work")] == [
        work.body["name"]
    ]  # no empty work left behind

    fixed = session.apply_project_settings(keys=["fps"])
    assert fixed.ok and fixed.details == ["Set fps 25"] and handler.fps == 25.0
    assert [f["key"] for f in session.check()] == ["frame_range"]
    assert session.save().ok  # the range only warns

    done = session.apply_project_settings()
    assert handler.ranges == FrameRanges(986, 996, 1100, 1100)
    assert "Set frame range 996-1100 (animation 986-1100)" in done.details
    assert session.check() == []


def test_new_work_applies_the_project_first_so_it_passes(project):
    handler = TimedHandler()
    _shot_metadata(project, fps="block", frame_range="block")
    saved = _session(project, handler).new_work(project["category"].id, "main")
    assert saved.ok, saved.message
    assert handler.fps == 25.0


def test_a_pinned_version_blocks_opening(project):
    handler = TimedHandler()
    session = _session(project, handler)
    saved = session.new_work(project["category"].id, "main", apply_metadata=False)
    engine = project["engine"]
    engine.set_metadata(project["shot"].id, "dcc_versions", {"maya": ">=2026"})
    engine.set_setting("checks", "dcc_version", "block")
    opened = session.open_work_version(saved.work_version.id)
    assert not opened.ok and "the project pins Maya >=2026" in opened.message
    engine.set_setting("checks", "dcc_version", "warn")
    assert session.open_work_version(saved.work_version.id).ok


def test_without_a_work_there_is_nothing_to_check(project):
    session = _session(project, TimedHandler())
    assert session.check() == []
    assert not session.apply_project_settings().ok


def test_the_hub_checks_and_fixes_through_the_dcc(tmp_path, project):
    handler = TimedHandler()
    host = DccHost(
        handler,
        lambda fn: fn(),
        runtime_dir=str(tmp_path / "rt"),
        session_factory=lambda engine, h: Session(
            engine, h, launcher=lambda a, e: None, hub_finder=lambda: None
        ),
    ).start()
    try:
        client = SidecarClient.from_discovery(host.discovery, timeout=10)
        handle = client.call("project.open", project_root=str(project["root"]))["handle"]
        assert client.call("dcc.check", handle=handle) == {"findings": []}
        client.call(
            "dcc.save_new_work",
            handle=handle,
            category_id=project["category"].id,
            name="main",
        )
        _shot_metadata(project)
        client.call("project.refresh", handle=handle)
        found = client.call("dcc.check", handle=handle, action="increment")["findings"]
        assert [f["key"] for f in found] == ["fps", "frame_range"]
        category = client.call(
            "dcc.check", handle=handle, action="new_work", record_id=project["category"].id
        )
        assert len(category["findings"]) == 2
        done = client.call("dcc.apply_project_settings", handle=handle, keys=["frame_range"])
        assert done["ok"] and handler.fps == 24.0
        assert [f["key"] for f in client.call("dcc.check", handle=handle)["findings"]] == ["fps"]
    finally:
        host.stop()
