"""What teammates see of local work (TM5-135, decision 0014)."""

from __future__ import annotations

import pytest

from tik_manager5.engine import Engine, actor_for
from tik_manager5.store.memory import MemoryStore

from .conftest import ADAM, ARDA, FakeSceneHandler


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
    adam = make(ADAM, "ADAM-PC")
    adam.refresh()
    v2 = adam.new_work_version(work.id, FakeSceneHandler(content="on adam's disk"))
    arda.refresh()
    return {
        "arda": arda,
        "adam": adam,
        "work": work,
        "task": task,
        "category": category,
        "v1": v1,
        "v2": v2,
    }


def test_open_and_increment_start_from_the_newest_reachable(world):
    arda, adam, work = world["arda"], world["adam"], world["work"]
    assert arda.latest_work_version(work.id).id == world["v2"].id
    assert arda.latest_work_version(work.id, reachable=True).id == world["v1"].id
    record, newer = arda.local.latest_reachable(work.id)
    assert record.id == world["v1"].id and [r.id for r in newer] == [world["v2"].id]
    assert adam.latest_work_version(work.id, reachable=True).id == world["v2"].id


def test_the_owner_hub_being_open_is_shown(world):
    arda, adam, v2 = world["arda"], world["adam"], world["v2"]
    state = arda.storage_state([v2.id])[v2.id]
    assert state["where"] == "elsewhere" and not state["hub_open"]
    assert state["badge"] == "On ADAM-PC (not sent)"
    adam.local.hub_heartbeat()
    state = arda.storage_state([v2.id])[v2.id]
    assert state["hub_open"] and "adam's hub is open on ADAM-PC now" in state["tooltip"]
    assert arda.local.hubs_open() == {"ADAM-PC": ["adam"]}
    adam.local.hub_heartbeat(False)
    assert not arda.storage_state([v2.id])[v2.id]["hub_open"]


def test_overview_counts_unsent_on_every_level(world):
    arda, adam, work, v2 = world["arda"], world["adam"], world["work"], world["v2"]
    seen = arda.local.overview()
    for node in (work.id, world["category"].id, world["task"].id):
        assert seen["counts"][node] == 1
    assert seen["mine_here"] == [] and seen["requests"] == []
    assert seen["effective"]["enabled"] is True
    arda.request_send(v2.id, "for lighting")
    mine = adam.local.overview()
    assert mine["mine_here"] == [v2.id]
    assert [(r["record_id"], r["by"], r["note"]) for r in mine["requests"]] == [
        (v2.id, "arda", "for lighting")
    ]
    adam.send([v2.id])
    arda.refresh()
    assert arda.local.overview()["counts"] == {}


def test_overview_reads_the_share_once(world, monkeypatch):
    """The unsent counts and the Ask to Send requests come from one refresh; is_deleted
    is asked only of unsent versions, and a deleted one stays out."""
    arda, adam, work, v2 = world["arda"], world["adam"], world["work"], world["v2"]
    arda.request_send(v2.id, "for lighting")
    v3 = adam.new_work_version(work.id, FakeSceneHandler(content="gone"))
    adam.delete_version(v3.id, "a mistake")
    refreshes, asked = [], []
    real_refresh, real_deleted = adam.index.refresh, adam.index.is_deleted

    def counting_refresh(*args, **kwargs):
        refreshes.append(1)
        return real_refresh(*args, **kwargs)

    def counting_deleted(record_id):
        asked.append(record_id)
        return real_deleted(record_id)

    monkeypatch.setattr(adam.index, "refresh", counting_refresh)
    monkeypatch.setattr(adam.index, "is_deleted", counting_deleted)
    seen = adam.local.overview()
    assert len(refreshes) == 1
    assert world["v1"].id not in asked  # at the studio: never unsent, never asked
    assert seen["mine_here"] == [v2.id]
    assert seen["counts"][work.id] == 1
    assert [(r["record_id"], r["note"]) for r in seen["requests"]] == [(v2.id, "for lighting")]
