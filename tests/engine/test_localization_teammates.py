"""What teammates see of local work (TM5-135, decision 0014)."""

from __future__ import annotations

import pytest

from tik_manager5.engine import Engine, actor_for
from tik_manager5.store.memory import MemoryStore

from .conftest import ANIL, ARDA, FakeSceneHandler


@pytest.fixture
def world(backend, tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    def make(principal=ARDA, host="ARDA-PC"):
        store = MemoryStore(actor_for(principal, host), backend)
        return Engine(store, root, principal, studio=None, local_files=tmp_path / f"c-{host}")

    arda = make()
    project = arda.create_project("Show")
    task = arda.create_task(project.id, "hero", ["Model"])
    (category,) = arda.children(task.id, "category")
    work = arda.create_work(category.id, "main", "maya")
    v1 = arda.new_work_version(work.id, FakeSceneHandler(content="at the studio"))
    arda.set_setting("localization", "policy", "required")
    anil = make(ANIL, "ANIL-PC")
    anil.refresh()
    v2 = anil.new_work_version(work.id, FakeSceneHandler(content="on anil's disk"))
    arda.refresh()
    return {
        "arda": arda,
        "anil": anil,
        "work": work,
        "task": task,
        "category": category,
        "v1": v1,
        "v2": v2,
    }


def test_open_and_increment_start_from_the_newest_reachable(world):
    arda, anil, work = world["arda"], world["anil"], world["work"]
    assert arda.latest_work_version(work.id).id == world["v2"].id
    assert arda.latest_work_version(work.id, reachable=True).id == world["v1"].id
    record, newer = arda.local.latest_reachable(work.id)
    assert record.id == world["v1"].id and [r.id for r in newer] == [world["v2"].id]
    assert anil.latest_work_version(work.id, reachable=True).id == world["v2"].id


def test_the_owner_hub_being_open_is_shown(world):
    arda, anil, v2 = world["arda"], world["anil"], world["v2"]
    state = arda.storage_state([v2.id])[v2.id]
    assert state["where"] == "elsewhere" and not state["hub_open"]
    assert state["badge"] == "On ANIL-PC (not sent)"
    anil.local.hub_heartbeat()
    state = arda.storage_state([v2.id])[v2.id]
    assert state["hub_open"] and "anil's hub is open on ANIL-PC now" in state["tooltip"]
    assert arda.local.hubs_open() == {"ANIL-PC": ["anil"]}
    anil.local.hub_heartbeat(False)
    assert not arda.storage_state([v2.id])[v2.id]["hub_open"]


def test_overview_counts_unsent_on_every_level(world):
    arda, anil, work, v2 = world["arda"], world["anil"], world["work"], world["v2"]
    seen = arda.local.overview()
    for node in (work.id, world["category"].id, world["task"].id):
        assert seen["counts"][node] == 1
    assert seen["mine_here"] == [] and seen["requests"] == []
    assert seen["effective"]["enabled"] is True
    arda.request_send(v2.id, "for lighting")
    mine = anil.local.overview()
    assert mine["mine_here"] == [v2.id]
    assert [(r["record_id"], r["by"], r["note"]) for r in mine["requests"]] == [
        (v2.id, "arda", "for lighting")
    ]
    anil.send([v2.id])
    arda.refresh()
    assert arda.local.overview()["counts"] == {}


def test_overview_reads_the_share_once(world, monkeypatch):
    """The unsent counts and the Ask to Send requests come from one refresh; is_deleted
    is asked only of unsent versions, and a deleted one stays out."""
    arda, anil, work, v2 = world["arda"], world["anil"], world["work"], world["v2"]
    arda.request_send(v2.id, "for lighting")
    v3 = anil.new_work_version(work.id, FakeSceneHandler(content="gone"))
    anil.delete_version(v3.id, "a mistake")
    refreshes, asked = [], []
    real_refresh, real_deleted = anil.index.refresh, anil.index.is_deleted

    def counting_refresh(*args, **kwargs):
        refreshes.append(1)
        return real_refresh(*args, **kwargs)

    def counting_deleted(record_id):
        asked.append(record_id)
        return real_deleted(record_id)

    monkeypatch.setattr(anil.index, "refresh", counting_refresh)
    monkeypatch.setattr(anil.index, "is_deleted", counting_deleted)
    seen = anil.local.overview()
    assert len(refreshes) == 1
    assert world["v1"].id not in asked  # at the studio: never unsent, never asked
    assert seen["mine_here"] == [v2.id]
    assert seen["counts"][work.id] == 1
    assert [(r["record_id"], r["note"]) for r in seen["requests"]] == [(v2.id, "for lighting")]
