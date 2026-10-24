"""Presence: who has a work open, judged without comparing clocks across machines."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tik_manager5.engine import Engine, Principal, actor_for
from tik_manager5.engine.presence import ASSUMED, LIVE, STALE, PresenceTracker
from tik_manager5.store.fs import FileStore
from tik_manager5.store.fs.names import encode_component
from tik_manager5.store.port import Presence

from .conftest import ANIL, ARDA

NOW = datetime(2026, 9, 26, 10, 7, tzinfo=timezone.utc)


def note(beat=1, heartbeat_at="2026-09-26T10:06:00.000Z", actor="anil@ws2", **info):
    return Presence(
        scope_id="w1",
        actor=actor,
        user=actor.split("@")[0],
        host=actor.split("@")[1],
        pid=1,
        since="2026-09-26T10:02:00.000Z",
        heartbeat_at=heartbeat_at,
        beat=beat,
        info=info,
    )


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def tracker(clock):
    return PresenceTracker(live_for=180, clock=clock, wall=lambda: NOW)


def states(tracker, *notes):
    return [o.state for o in tracker.observe("w1", notes)]


def test_first_sight_is_assumed_then_live_when_the_beat_moves(tracker, clock):
    assert states(tracker, note(beat=1)) == [ASSUMED]
    clock.now += 60
    assert states(tracker, note(beat=2)) == [LIVE]
    clock.now += 179
    assert states(tracker, note(beat=2)) == [LIVE]  # within live_for of the last change
    clock.now += 2
    assert states(tracker, note(beat=2)) == [STALE]  # stopped beating while we watched
    clock.now += 500
    assert states(tracker, note(beat=3)) == [LIVE]  # beating again


def test_a_note_never_seen_to_move_turns_stale_after_one_window(tracker, clock):
    assert states(tracker, note()) == [ASSUMED]
    clock.now += 181
    assert states(tracker, note()) == [STALE]


def test_wall_clock_is_only_a_generous_first_sight_fallback(clock):
    # The writer's clock runs 5 minutes behind ours: still believed.
    skewed = PresenceTracker(live_for=180, clock=clock, wall=lambda: NOW)
    assert states(skewed, note(heartbeat_at="2026-09-26T10:01:00.000Z")) == [ASSUMED]
    # A note left by a crash an hour ago is not shown, even at first sight.
    crashed = PresenceTracker(live_for=180, clock=clock, wall=lambda: NOW)
    assert states(crashed, note(heartbeat_at="2026-09-26T09:00:00.000Z")) == [STALE]
    garbled = PresenceTracker(live_for=180, clock=clock, wall=lambda: NOW)
    assert states(garbled, note(heartbeat_at="not a time")) == [STALE]
    # But once a note is seen to move, its wall clock no longer matters at all.
    clock.now += 30
    assert states(crashed, note(beat=2, heartbeat_at="1999-01-01T00:00:00Z")) == [LIVE]


def test_writer_interval_stretches_the_window(tracker, clock):
    slow = note(interval=300)
    assert states(tracker, slow) == [ASSUMED]
    clock.now += 600
    assert states(tracker, slow) == [ASSUMED]  # 3 x 300 s is the window here
    clock.now += 301
    assert states(tracker, slow) == [STALE]


def test_forgets_notes_that_disappear(tracker, clock):
    states(tracker, note(beat=1))
    clock.now += 500
    tracker.observe("w1", [])
    assert states(tracker, note(beat=1)) == [ASSUMED]  # a fresh first sight


def test_open_by_fields(tracker):
    (seen,) = tracker.observe("w1", [note(name="Anil")])
    assert seen.live and seen.name == "Anil" and seen.user == "anil"
    assert seen.since == datetime(2026, 9, 26, 10, 2, tzinfo=timezone.utc)
    (bare,) = tracker.observe("w1", [note()])
    assert bare.name == "anil"


# Engine -------------------------------------------------------------------------------


def test_engine_presence_round_trip(engine, make_engine, shot):
    work = shot["work"].id
    anil = make_engine(ANIL)
    assert anil.who_has_open(work) == []

    engine.open_presence(work, work_version_id="v-1", dcc="maya")
    (arda,) = anil.who_has_open(work)
    assert arda.state == ASSUMED and arda.name == "Arda" and arda.user == "arda"
    assert arda.presence.info["work_version_id"] == "v-1"
    assert arda.presence.info["dcc"] == "maya"
    assert arda.presence.info["interval"] == engine.heartbeat_interval
    # One's own note is left out unless asked for.
    assert engine.who_has_open(work) == []
    assert [o.user for o in engine.who_has_open(work, include_self=True)] == ["arda"]

    engine.heartbeat(work, work_version_id="v-2")
    (arda,) = anil.who_has_open(work)
    assert arda.state == LIVE and arda.presence.beat == 2
    assert arda.presence.info["work_version_id"] == "v-2"
    assert list(engine._presence_notes) == [work]

    engine.close_presence(work)
    assert anil.who_has_open(work, include_stale=True) == []
    assert list(engine._presence_notes) == []


def test_reopen_restarts_since_and_heartbeat_all(engine, make_engine, shot, backend):
    work = shot["work"].id
    engine.open_presence(work)
    engine.heartbeat()
    key = (work, engine.store.actor)
    assert backend.presence[key]["beat"] == 2
    backend.presence[key]["since"] = "2026-01-01T00:00:00.000Z"  # an old, crashed session
    engine.open_presence(work)
    assert backend.presence[key]["beat"] == 1
    assert backend.presence[key]["since"] != "2026-01-01T00:00:00.000Z"
    engine.heartbeat(shot["work"].id)
    engine.close_presence()
    assert key not in backend.presence


def test_heartbeat_opens_an_unopened_work(engine, shot):
    engine.heartbeat(shot["work"].id)
    assert list(engine._presence_notes) == [shot["work"].id]


def test_presence_needs_a_work(engine, shot):
    from tik_manager5.engine.errors import WrongKind

    with pytest.raises(WrongKind):
        engine.open_presence(shot["task"].id)


def test_presence_on_file_store(tmp_path):
    """Two machines on one share: notes are files, and liveness never reads their clocks."""
    root = tmp_path / "proj"
    arda = Engine.open(root, ARDA, host="ws1")
    project = arda.create_project("Demo")
    task = arda.create_task(project.id, "anim", ["Animation"])
    (category,) = arda.children(task.id, "category")
    work = arda.create_work(category.id, "main", "maya").id
    anil = Engine.open(root, Principal("anil", "Anil"), host="ws2")

    arda.open_presence(work)
    anil.open_presence(work)
    notes = sorted(p.name for p in (root / ".tik" / "presence").rglob("*.json"))
    actors = [actor_for(ARDA, "ws1"), actor_for(ANIL, "ws2")]
    assert notes == sorted(f"{encode_component(a)}.json" for a in actors)
    assert [o.user for o in arda.who_has_open(work)] == ["anil"]
    assert [o.user for o in anil.who_has_open(work)] == ["arda"]
    arda.close_presence(work)
    assert anil.who_has_open(work) == []
    assert isinstance(anil.store, FileStore)


def test_liveness_ignores_a_writer_clock_far_in_the_future(engine, make_engine, shot, backend):
    work = shot["work"].id
    engine.open_presence(work)
    key = (work, engine.store.actor)
    backend.presence[key]["heartbeat_at"] = (NOW + timedelta(days=365)).isoformat()
    anil = make_engine(ANIL)
    clock = Clock()
    anil.presence = PresenceTracker(live_for=180, clock=clock)
    assert [o.state for o in anil.who_has_open(work)] == [ASSUMED]
    clock.now += 200
    # The note claims a heartbeat a year from now, but it never moved: stale.
    assert anil.who_has_open(work) == []
    assert [o.state for o in anil.who_has_open(work, include_stale=True)] == [STALE]
