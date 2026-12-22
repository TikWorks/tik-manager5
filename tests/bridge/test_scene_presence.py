"""Who has this open, kept current while a hub follows the DCC (TM5-187)."""

from __future__ import annotations

import threading
import time

import pytest

from tik_bridge.dcc_host import DccHost
from tik_bridge.scene_presence import CHECK_S, ScenePresence
from tik_bridge.session import Session
from tik_manager5.sidecar.client import SidecarClient


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class World:
    """A session with two works, a hub that is there or not, and the presence writes."""

    def __init__(self, session, project, handler, monkeypatch):
        self.session, self.handler = session, handler
        self.engine = project["engine"]
        self.store = self.engine.store
        category = project["category"].id
        self.first = session.new_work(category, "main").work_version
        self.other = session.new_work(category, "other").work_version
        session.close()
        self.clock = session.clock = Clock()
        self.attached = True
        self.presence = ScenePresence(lambda: [session], lambda: self.attached, self.clock)
        self.writes = []
        write, clear = self.store.write_presence, self.store.clear_presence
        monkeypatch.setattr(
            self.store, "write_presence", lambda w, i: (self.writes.append("write"), write(w, i))
        )
        monkeypatch.setattr(
            self.store, "clear_presence", lambda w: (self.writes.append("clear"), clear(w))
        )

    def open(self, record):
        """The DCC's own File > Open, then the hub's ``dcc.state``."""
        self.handler.scene = str(self.engine.ctx.abs_path(record.body["scene_path"]))
        self.read()

    def read(self, handle="p"):
        scene = self.handler.scene
        ctx = self.session.context()
        self.presence.saw(handle, scene or "", self.session, ctx)

    def notes(self, record):
        return [n.info["work_version_id"] for n in self.store.read_presence(record.parent_id)]

    def beat(self, record):
        (note,) = self.store.read_presence(record.parent_id)
        return note.beat


@pytest.fixture
def world(session, project, handler, monkeypatch):
    return World(session, project, handler, monkeypatch)


def test_a_scene_opened_in_the_dcc_is_marked_and_kept_fresh(world, monkeypatch):
    world.open(world.first)
    assert world.notes(world.first) == []  # reading the state never writes to the share
    assert world.presence.step() == CHECK_S
    assert world.notes(world.first) == [world.first.id]

    # One write each interval, not one each check, and nothing asked of the DCC.
    def asked(*_args):
        raise AssertionError("a heartbeat asked the DCC")

    monkeypatch.setattr(world.handler, "current_scene", asked)
    monkeypatch.setattr(world.session, "context", asked)
    world.writes.clear()
    for _ in range(3 * 60):
        world.clock.now += 1
        world.presence.step()
    assert world.writes == ["write"] * 3
    assert world.beat(world.first) == 4


def test_the_note_follows_the_scene(world):
    world.open(world.first)
    world.presence.step()
    world.open(world.other)
    world.presence.step()
    assert (world.notes(world.first), world.notes(world.other)) == ([], [world.other.id])
    world.writes.clear()
    world.read()  # the same scene read again: no write
    world.presence.step()
    assert world.writes == []

    world.handler.scene = None  # File > New
    world.read()
    assert world.presence.step() is None  # nothing held: it sleeps until woken
    assert world.notes(world.other) == []

    world.open(world.first)
    world.presence.step()
    world.handler.scene = "/elsewhere/test.ma"  # a scene of no project
    world.read()
    world.presence.step()
    assert world.notes(world.first) == []


def test_an_actions_own_note_counts_as_the_heartbeat(world):
    """Save, New Version and Load write the note themselves: no second write after them."""
    world.session.open_work_version(world.first.id)
    world.writes.clear()
    world.read()
    world.clock.now += 59
    world.presence.step()
    assert world.writes == []
    world.clock.now += 1
    world.presence.step()
    assert world.writes == ["write"]


def test_a_long_publish_keeps_the_note_without_moving_it_back(world):
    """No state is read while a publish runs; the version it opened meanwhile stays."""
    world.open(world.first)
    world.presence.step()
    newer = world.session.increment_version("more").work_version  # (the publish did this)
    world.clock.now += 60
    world.writes.clear()
    world.handler.scene = None
    world.presence.step()
    assert world.writes == ["write"]
    assert world.notes(world.first) == [newer.id]


def test_the_note_goes_with_the_hub_and_comes_back(world):
    world.open(world.first)
    world.presence.step()
    world.attached = False
    assert world.presence.step() is None
    assert world.notes(world.first) == []
    world.clock.now += 600
    world.writes.clear()
    assert world.presence.step() is None
    assert world.writes == []
    world.attached = True
    world.presence.step()
    assert world.notes(world.first) == [world.first.id]


def test_another_project_in_the_hub_keeps_the_open_scenes_note(world):
    """The hub shows another project while the scene is the same: it is still open."""
    world.open(world.first)
    world.presence.step()
    world.presence.saw("q", world.handler.scene, None, None)
    world.presence.step()
    assert world.notes(world.first) == [world.first.id]
    world.presence.saw("q", "/other/project/scene.ma", None, None)
    world.presence.step()
    assert world.notes(world.first) == []


def test_a_share_that_is_away_is_tried_once_an_interval(world, monkeypatch):
    tries = []

    def away(*_args, **_kwargs):
        tries.append(1)
        raise OSError("share went away")

    with monkeypatch.context() as broken:
        broken.setattr(world.engine, "open_presence", away)
        world.open(world.first)
        for _ in range(61):
            world.presence.step()
            world.clock.now += 1
        assert len(tries) == 2
    world.clock.now += 60
    world.presence.step()
    assert world.notes(world.first) == [world.first.id]


def test_stopping_clears_and_ends_it(world):
    world.open(world.first)
    world.presence.step()
    world.presence.stop()
    assert world.notes(world.first) == []
    world.read()
    assert world.presence.step() is None  # a late turn never marks it again
    assert world.notes(world.first) == []


def test_stopping_never_waits_long_for_a_share_that_hangs(world, monkeypatch):
    world.open(world.first)
    going, release = threading.Event(), threading.Event()

    def hung(*_args, **_kwargs):
        going.set()
        release.wait(10)

    monkeypatch.setattr(world.engine, "open_presence", hung)
    monkeypatch.setattr("tik_bridge.scene_presence.STOP_S", 0.1)
    world.presence.start()
    assert going.wait(5)
    start = time.monotonic()
    world.presence.stop()
    assert time.monotonic() - start < 5
    release.set()


# -- over the sidecar --------------------------------------------------------------------


def _wait_for(check, most=10.0):
    end = time.monotonic() + most
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def _host(tmp_path, handler, **kwargs):
    main = threading.Lock()  # in a real DCC, its busy main thread

    def in_main(fn):
        with main:
            return fn()

    def make_session(engine, h):
        engine.heartbeat_interval = 0.2
        return Session(engine, h, launcher=lambda a, e: None, hub_finder=lambda: None)

    host = DccHost(
        handler, in_main, runtime_dir=str(tmp_path / "rt"), session_factory=make_session, **kwargs
    ).start()
    host.main = main
    return host


def _follow(host, handle):
    """A hub following the DCC: ``dcc.state``, then a held ``dcc.wait``."""
    client = SidecarClient.from_discovery(host.discovery, timeout=10)
    client.call("dcc.state", handle=handle)
    held = threading.Thread(
        target=lambda: SidecarClient.from_discovery(host.discovery, timeout=20).call(
            "dcc.wait", since=host._seq, timeout_ms=15000
        ),
        daemon=True,
    )
    held.start()
    assert _wait_for(host.hub_attached)


def test_a_hub_following_the_dcc_keeps_the_note(tmp_path, session, project, handler):
    record = session.new_work(project["category"].id, "main").work_version
    session.close()
    store = project["engine"].store

    def notes():
        return store.read_presence(record.parent_id)

    host = _host(tmp_path, handler)
    try:
        client = SidecarClient.from_discovery(host.discovery, timeout=10)
        handle = client.call("project.open", project_root=str(project["root"]))["handle"]
        client.call("dcc.state", handle=handle)
        time.sleep(0.3)
        assert notes() == []  # a question alone (a publish dialog) is no hub following it
        _follow(host, handle)
        with host.main:  # the DCC is busy: the heartbeats go on without it
            assert _wait_for(lambda: notes() and notes()[0].beat >= 3)
        assert notes()[0].info["work_version_id"] == record.id
        client.call("dcc.hub_closed")
        assert _wait_for(lambda: notes() == [])
        _follow(host, handle)
        assert _wait_for(notes)
    finally:
        host.stop()
    assert notes() == []


def test_zbrush_has_no_heartbeat(tmp_path, session, project, handler):
    """A DCC the hub must wake for each request runs no Python in between: a heartbeat
    would stall it (``wake_hotkey``)."""
    record = session.new_work(project["category"].id, "main").work_version
    session.close()
    store = project["engine"].store
    host = _host(tmp_path, handler, wake_hotkey="ALT+k")
    try:
        client = SidecarClient.from_discovery(host.discovery, timeout=10)
        handle = client.call("project.open", project_root=str(project["root"]))["handle"]
        _follow(host, handle)
        assert not [t for t in threading.enumerate() if t is host.presence.thread]
        assert client.call("dcc.load", handle=handle, work_version_id=record.id)["ok"]
        time.sleep(0.5)
        (note,) = store.read_presence(record.parent_id)
        assert note.beat == 1  # Load's own note, and nothing after it
    finally:
        host.stop()
    assert store.read_presence(record.parent_id) == []
