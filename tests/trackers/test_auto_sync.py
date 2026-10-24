"""Automatic sync: pull only when the tracker changed, one machine at a time, offline as a
state, and findings a person resolves (hide, restore)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tik_manager5.engine import Engine
from tik_manager5.store.port import ClaimState
from tik_manager5.trackers import open_tracker, require_link
from tik_manager5.trackers.auto import auto_sync, last_sync, sync_stream
from tik_manager5.trackers.findings import hide, restore
from tik_manager5.trackers.links import record_link
from tik_manager5.trackers.port import TrackerError

from .conftest import ARDA


def actionable(status) -> list[dict]:
    """Findings a person can act on (the fixture's cancelled, never-synced "Old Tree" has
    none)."""
    return [f for f in status.findings if f["action"]]


def find(engine: Engine, name: str):
    engine.refresh()
    return next(r for r in engine.index.records() if engine.label(r.id) == name)


def test_not_linked(engine):
    status = auto_sync(engine)
    assert status.state == "not_linked"


def test_first_sync_then_nothing_new(linked, logged_in):
    first = auto_sync(linked)
    assert first.state == "synced"
    assert first.counts["create"] > 0
    assert first.last["number"] == 1 and first.last["cursor"]
    assert first.statuses

    again = auto_sync(linked)
    assert again.state == "up_to_date"
    assert "Nothing new" in again.message
    assert len(linked.store.list_claims(sync_stream("kitsu"))) == 1  # nothing pulled


def test_a_change_on_the_tracker_is_pulled(linked, logged_in):
    auto_sync(linked)
    logged_in.add_shot("SH0040", "SQ020")
    status = auto_sync(linked)
    assert status.state == "synced"
    assert status.counts["create"] >= 1
    assert status.last["number"] == 2
    assert find(linked, "SH0040") is not None


def test_force_pulls_even_without_change(linked, logged_in):
    auto_sync(linked)
    status = auto_sync(linked, force=True)
    assert status.state == "up_to_date"
    assert "already match" in status.message
    assert status.last["number"] == 2


def test_another_machine_syncing_is_busy_until_stale(linked, logged_in):
    auto_sync(linked)
    logged_in.add_shot("SH0040", "SQ020")
    store = linked.store
    stream = sync_stream("kitsu")
    store.claim(stream, 2, "other", {"user": "mira", "host": "ws9"})

    status = auto_sync(linked)
    assert status.state == "busy"
    assert "mira on ws9" in status.message

    later = datetime.now(timezone.utc) + timedelta(hours=1)
    status = auto_sync(linked, now=later)
    assert status.state == "synced"
    assert status.last["number"] == 3


def test_offline_keeps_the_last_statuses(linked, logged_in):
    first = auto_sync(linked)
    logged_in.fail_with(503)
    status = auto_sync(linked)
    assert status.state == "offline"
    assert status.statuses == first.statuses
    assert status.offline_since
    since = status.offline_since
    assert auto_sync(linked).offline_since == since  # the first time it was seen down

    logged_in.fail_with(None)
    assert auto_sync(linked).state == "up_to_date"
    logged_in.fail_with(503)
    assert auto_sync(linked).offline_since >= since


def test_a_failed_sync_abandons_its_claim(linked, logged_in, monkeypatch):
    from tik_manager5.trackers import sync as sync_module

    def broken(self, plan):
        raise ValueError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(sync_module.Sync, "apply", broken)
        status = auto_sync(linked)
    assert status.state == "failed" and "disk full" in status.message
    assert last_sync(linked.store, "kitsu") is None
    assert auto_sync(linked).state == "synced"  # the next number, not blocked


@pytest.mark.parametrize(
    "error", [OSError(28, "No space left on device"), KeyError("id")], ids=["oserror", "bug"]
)
def test_any_failure_abandons_the_claim(linked, logged_in, monkeypatch, error):
    from tik_manager5.trackers import sync as sync_module

    def broken(self, plan):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(sync_module.Sync, "apply", broken)
        status = auto_sync(linked)
    assert status.state == "failed" and status.message
    assert last_sync(linked.store, "kitsu") is None
    assert all(
        c.state == ClaimState.ABANDONED for c in linked.store.list_claims(sync_stream("kitsu"))
    )
    assert auto_sync(linked).state == "synced"  # not "busy"


def test_a_failed_abandon_still_gives_a_state(linked, logged_in, monkeypatch):
    from tik_manager5.trackers import sync as sync_module

    def gone(*args, **kwargs):
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as patch:
        patch.setattr(sync_module.Sync, "apply", gone)
        patch.setattr(type(linked.store), "abandon_claim", gone)
        status = auto_sync(linked)
    assert status.state == "failed" and "Input/output" in status.message


@pytest.mark.parametrize("cursor", ["", None], ids=["no-event-yet", "cannot-say"])
def test_an_empty_cursor_compares_but_none_never(linked, logged_in, monkeypatch, cursor):
    from tik_manager5.trackers.kitsu import KitsuTracker

    monkeypatch.setattr(KitsuTracker, "change_cursor", lambda self, project_id: cursor)
    assert auto_sync(linked).state == "synced"
    again = auto_sync(linked)
    claims = linked.store.list_claims(sync_stream("kitsu"))
    if cursor == "":
        assert again.state == "up_to_date" and "Nothing new" in again.message
        assert len(claims) == 1  # nothing pulled, no claim written
    else:
        assert len(claims) == 2  # the tracker cannot say: every call pulls
    assert auto_sync(linked, force=True).last["number"] == len(claims) + 1


def test_a_sync_without_a_cursor_never_matches_an_empty_one(linked, logged_in, monkeypatch):
    from tik_manager5.trackers.kitsu import KitsuTracker

    cursors = iter([None, ""])
    monkeypatch.setattr(KitsuTracker, "change_cursor", lambda self, project_id: next(cursors))
    assert auto_sync(linked).state == "synced"  # the tracker could not say
    again = auto_sync(linked)  # no event yet: still pulls, nothing recorded to compare
    assert "Nothing new" not in again.message
    assert len(linked.store.list_claims(sync_stream("kitsu"))) == 2


def test_another_engine_sees_the_last_sync(linked, logged_in, root):
    auto_sync(linked)
    other = Engine.open(root, ARDA, host="ws2")
    status = auto_sync(other)
    assert status.state == "up_to_date"
    assert status.last["host"] == "ws1"


def test_hide_a_cancelled_record_then_restore_it_when_back(linked, logged_in):
    auto_sync(linked)
    sword = logged_in.find("Sword")
    logged_in.cancel(sword["id"])
    status = auto_sync(linked)
    (finding,) = actionable(status)
    assert finding["action"] == "hide" and finding["path"] == "Assets/Prop/Sword"

    hide(linked, "kitsu", finding["record_id"], "canceled")
    linked.refresh()
    assert linked.index.is_deleted(finding["record_id"])
    assert record_link(linked.index, linked.index.get(finding["record_id"]), "kitsu").hidden == {
        "by_sync": True,
        "reason": "canceled",
        "by": "arda",
    }

    logged_in.rename(logged_in.find("Hero")["id"], "Hero")  # an unrelated change
    quiet = auto_sync(linked)
    assert not actionable(quiet)

    logged_in.cancel(sword["id"], canceled=False)
    back = auto_sync(linked)
    (finding,) = actionable(back)
    assert finding["code"] == "back" and finding["action"] == "restore"
    restore(linked, "kitsu", finding["record_id"])
    linked.refresh()
    assert not linked.index.is_deleted(finding["record_id"])
    assert record_link(linked.index, linked.index.get(finding["record_id"]), "kitsu").hidden is None
    assert not actionable(auto_sync(linked, force=True))


def test_hide_a_missing_record(linked, logged_in):
    auto_sync(linked)
    logged_in.delete(logged_in.find("Scales")["id"])
    status = auto_sync(linked)
    (finding,) = actionable(status)
    assert finding["code"] == "missing" and finding["action"] == "hide"
    hide(linked, "kitsu", finding["record_id"], "missing")
    assert not actionable(auto_sync(linked, force=True))


def test_hide_refuses_unlinked_records_and_bad_reasons(linked, logged_in):
    auto_sync(linked)
    hero = find(linked, "Hero")
    with pytest.raises(ValueError):
        hide(linked, "kitsu", hero.id, "bored")
    project = linked.index.records("project")[0]
    local = linked.create_subproject(project.id, "Local", "asset")
    with pytest.raises(TrackerError):
        hide(linked, "kitsu", local.id, "missing")


def test_adapter_change_cursor_moves_with_changes(linked, logged_in):
    link = require_link(linked, "kitsu")
    port = open_tracker("kitsu", link.url)
    port.connect()
    before = port.change_cursor(link.project_id)
    assert before
    logged_in.rename(logged_in.find("Sword")["id"], "Blade")
    assert port.change_cursor(link.project_id) != before
