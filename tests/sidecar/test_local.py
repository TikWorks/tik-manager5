"""``local.*`` sidecar methods (decision 0014)."""

from __future__ import annotations

import pytest

from tik_manager5.core.records import Record
from tik_manager5.sidecar.errors import InvalidParams


def _local_version(api, opened, host="ws2"):
    """A work version saved on another machine and never sent."""
    engine = api.project(opened["handle"]).engine
    body = {
        "number": 7,
        "author": "anil",
        "scene_path": "SEQ01/SH010/anim/Animation/maya/main/main_v007.ma",
        "storage": "local",
    }
    record = Record.new("work_version", opened["work"]["id"], "anil", body, host=host)
    engine.store.put_record(record)
    engine.store.append_event("record.created", record.id, {"kind": record.kind})
    engine.refresh()
    return record


def test_locate_and_storage_state(api, opened):
    record = _local_version(api, opened)
    found = opened["call"]("local.locate", record_id=record.id)
    assert found["where"] == "elsewhere" and found["host"] == "ws2" and found["path"] is None
    assert found["badge"] == "On ws2 (not sent)"
    states = opened["call"]("local.storage_state", record_ids=[record.id])["states"]
    assert states[record.id]["unsent"] is True
    details = opened["call"]("work_versions.details", work_id=opened["work"]["id"])
    assert details["work_versions"][0]["storage"]["where"] == "elsewhere"


def test_ask_to_send_and_mark_lost(api, opened):
    record = _local_version(api, opened)
    opened["call"]("local.request_send", record_id=record.id, note="for comp")
    asked = opened["call"]("local.requests", mine=False)["requests"]
    assert [(r["record_id"], r["note"]) for r in asked] == [(record.id, "for comp")]
    assert opened["call"]("local.requests")["requests"] == []  # not arda's version
    opened["call"]("local.mark_host_lost", host="ws2", reason="disk died")
    assert opened["call"]("local.locate", record_id=record.id)["where"] == "lost"
    with pytest.raises(InvalidParams, match="needs no send"):
        opened["call"]("local.request_send", record_id=record.id)


def test_send_and_send_all(api, opened, monkeypatch, tmp_path):
    from tests.engine.conftest import FakeSceneHandler

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path.parent / (tmp_path.name + "-local")))
    opened["call"](
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "required"}
        ],
    )
    engine = api.project(opened["handle"]).engine
    engine.local.forget_settings()
    work_id = opened["work"]["id"]
    one = engine.new_work_version(work_id, FakeSceneHandler(content="one"))
    two = engine.new_work_version(work_id, FakeSceneHandler(content="two"))
    assert one.body["storage"] == "local"
    with pytest.raises(InvalidParams, match="name the versions"):
        opened["call"]("local.send")
    (result,) = opened["call"]("local.send", record_ids=[one.id])["results"]
    assert result["ok"] and result["outcome"] == "sent" and result["annotation_id"]
    results = opened["call"]("local.send", all=True)["results"]
    assert [r["record_id"] for r in results] == [two.id] and results[0]["ok"]
    assert opened["call"]("local.send", all=True)["results"] == []
    assert opened["call"]("local.locate", record_id=two.id)["where"] == "origin"


def test_overview_heartbeat_and_latest_reachable(api, opened):
    record = _local_version(api, opened)
    seen = opened["call"]("local.overview")
    assert seen["counts"][opened["work"]["id"]] == 1 and seen["mine_here"] == []
    assert seen["hubs"] == {}
    opened["call"]("local.hub_heartbeat")
    hubs = opened["call"]("local.overview")["hubs"]
    assert list(hubs.values()) == [["arda"]]
    opened["call"]("local.hub_heartbeat", open=False)
    assert opened["call"]("local.overview")["hubs"] == {}
    found = opened["call"]("local.latest_reachable", work_id=opened["work"]["id"])
    assert [(n["number"], n["where"]) for n in found["newer"]] == [(7, "elsewhere")]
    assert found["record"] is None or found["record"]["id"] != record.id


def test_local_files_pull_clean_verify(api, opened, monkeypatch, tmp_path):
    from tests.engine.conftest import FakeSceneHandler

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path.parent / (tmp_path.name + "-files")))
    engine = api.project(opened["handle"]).engine
    work_id = opened["work"]["id"]
    studio = engine.new_work_version(work_id, FakeSceneHandler(content="studio"))
    opened["call"](
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "required"}
        ],
    )
    with pytest.raises(InvalidParams, match="name what"):
        opened["call"]("local.pull", record_ids=[])
    (pulled,) = opened["call"]("local.pull", record_ids=[work_id])["results"]
    assert pulled["ok"] and pulled["outcome"] == "pulled"
    files = opened["call"]("local.files")
    assert [(f["record_id"], f["state"], f["exists"]) for f in files["files"]] == [
        (studio.id, "pulled", True)
    ]
    assert opened["call"]("local.verify")["problems"] == []
    plan = opened["call"]("local.clean")["items"]
    assert [(i["record_id"], i["action"]) for i in plan] == [(studio.id, "remove")]
    assert opened["call"]("local.files")["files"][0]["exists"]  # a plan removes nothing
    removed = opened["call"]("local.clean", dry_run=False, paths=[plan[0]["path"]])["items"]
    assert [i["record_id"] for i in removed] == [studio.id]
    assert opened["call"]("local.relink")["found"] == 0
    assert opened["call"]("local.report")["groups"] == []


def test_the_transfer_queue_runs_on_its_own_engine(api, opened, monkeypatch, tmp_path):
    """TM5-137: local.queue, local.run_queue, local.jobs, retry and cancel."""
    from tests.engine.conftest import FakeSceneHandler

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path.parent / (tmp_path.name + "-local")))
    opened["call"](
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "required"},
            {
                "scope": "project",
                "section": "localization",
                "key": "auto_send_latest",
                "value": True,
            },
        ],
    )
    engine = api.project(opened["handle"]).engine
    engine.local.forget_settings()
    first = engine.new_work_version(opened["work"]["id"], FakeSceneHandler(content="one"))
    # Auto-send latest queued it at the save; the worker thread sends it.
    jobs = opened["call"]("local.jobs")
    assert [j["record_id"] for j in jobs["jobs"]] == [first.id]
    assert jobs["summary"]["count"] == 1
    ran = opened["call"]("local.run_queue", wait=True)
    assert ran["started"] and ran["results"][-1]["state"] == "done"
    assert opened["call"]("local.locate", record_id=first.id)["where"] == "origin"
    # The worker has its own engine: the project's engine never waited on the copy.
    assert api.local_transfers[opened["handle"]].engine() is not engine
    second = engine.new_work_version(opened["work"]["id"], FakeSceneHandler(content="two"))
    (job,) = opened["call"]("local.queue", record_ids=[second.id])["jobs"]
    api.local_transfers[opened["handle"]].thread.join()
    state = {j["id"]: j for j in opened["call"]("local.jobs")["jobs"]}
    assert state[job["id"]]["state"] == "done"
    assert opened["call"]("local.cancel_jobs", job_ids=[job["id"]])["cancelled"] == 0
    assert opened["call"]("local.retry_jobs", job_ids=[job["id"]])["retried"] == 0
    with pytest.raises(InvalidParams, match="send or pull"):
        opened["call"]("local.queue", record_ids=[second.id], kind="move")
    summary = opened["call"]("local.overview")["summary"]
    assert summary["count"] == 0 and summary["level"] == "none"


def test_the_transfer_worker_indexes_in_the_local_cache(backend, monkeypatch, tmp_path):
    """With cache_dir, the worker's engine opens the project's local cache instead of
    reading every record on the share again, still sees what others wrote, and closes its
    connections after each run; closing the project forgets the worker."""
    from tests.engine.conftest import FakeSceneHandler
    from tik_manager5.engine.cache_index import CacheIndex
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi
    from tik_manager5.store.memory import MemoryStore

    from .conftest import ARDA

    stores = []

    class CountingStore(MemoryStore):
        scans = 0

        def iter_records(self, *a, **k):
            self.scans += 1
            return super().iter_records(*a, **k)

    def factory(root, actor):
        stores.append(CountingStore(actor, backend))
        return stores[-1]

    root = tmp_path / "show"
    root.mkdir()
    api = SidecarApi(ARDA, store_factory=factory, host="ws1", cache_dir=tmp_path / "caches")
    rpc = Dispatcher(api)
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]

    def c(method, **params):
        return rpc.call(method, {"handle": handle, **params})

    project = c("create.project", name="Demo")
    task = c("create.task", parent_id=project["id"], name="anim", categories=["Animation"])
    (category,) = c("records.children", parent_id=task["id"], kind="category")["records"]
    work = c("create.work", category_id=category["id"], name="main", dcc="maya")
    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path / "local"))
    c(
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "required"}
        ],
    )
    engine = api.project(handle).engine
    engine.local.forget_settings()
    version = engine.new_work_version(work["id"], FakeSceneHandler(content="one"))
    # Written by someone else after the project opened: the worker must still see it.
    other = MemoryStore("anil@ws2", backend)
    note = Record.new("work_version", work["id"], "anil", {"number": 9}, host="ws2")
    other.put_record(note)
    other.append_event("record.created", note.id, {"kind": note.kind})

    c("local.queue", record_ids=[version.id])
    worker = api.local_transfers[handle]
    worker.thread.join()
    assert worker._cache._conns == []  # the run closed its connections
    assert c("local.locate", record_id=version.id)["where"] == "origin"
    mine = worker.engine()
    assert isinstance(mine.ctx.index, CacheIndex)
    assert mine.store.scans == 0  # nothing re-read every record on the share
    # Asked of the cache itself: CacheIndex.find would fetch a missed record from the store.
    assert worker._cache.get(note.id) is not None
    assert worker._cache.get(version.id) is not None
    assert worker._cache.marks().get("anil@ws2", 0) >= 1
    worker._cache.close()
    assert rpc.call("project.close", {"handle": handle})
    assert handle not in api.local_transfers


def test_jobs_compute_the_summary_again_only_when_a_job_moves(api, opened, monkeypatch, tmp_path):
    """local.jobs is polled every second while transfers run: the unsent summary (a full
    refresh and a scan of every version) is computed again only when a job's state
    changed, and on every call once the worker is idle."""
    from tests.engine.conftest import FakeSceneHandler
    from tik_manager5.sidecar.local import _transfers

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path.parent / (tmp_path.name + "-local")))
    opened["call"](
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "required"}
        ],
    )
    project = api.project(opened["handle"])
    engine = project.engine
    engine.local.forget_settings()
    version = engine.new_work_version(opened["work"]["id"], FakeSceneHandler(content="one"))
    (job,) = engine.queue_transfers("send", [version.id])
    worker = _transfers(api, project)
    monkeypatch.setattr(worker, "running", lambda: True)
    computed = []
    real = engine.unsent_summary
    monkeypatch.setattr(engine, "unsent_summary", lambda: computed.append(1) or real())

    first = opened["call"]("local.jobs")
    second = opened["call"]("local.jobs")
    assert len(computed) == 1
    assert first["summary"] == second["summary"] and first["summary"]["count"] == 1
    engine.local.queue().cancel([job.id])
    assert opened["call"]("local.jobs")["jobs"][0]["state"] == "cancelled"
    assert len(computed) == 2

    monkeypatch.setattr(worker, "running", lambda: False)
    idle = opened["call"]("local.jobs")
    opened["call"]("local.jobs")
    assert len(computed) == 4
    assert idle["summary"] == real() and idle["running"] is False


def test_latest_reachable_locates_each_version_once(api, opened, monkeypatch):
    record = _local_version(api, opened)
    engine = api.project(opened["handle"]).engine
    located = []
    real = engine.local.locate
    monkeypatch.setattr(
        engine.local, "locate", lambda rid, role=None: located.append(rid) or real(rid, role)
    )
    found = opened["call"]("local.latest_reachable", work_id=opened["work"]["id"])
    assert [(n["number"], n["where"], n["host"]) for n in found["newer"]] == [
        (7, "elsewhere", "ws2")
    ]
    assert located == [record.id]


def test_the_transfer_worker_writes_as_the_resolved_identity(backend, monkeypatch, tmp_path):
    """The worker's records carry meta.identity as the project's do (decision 0013), and
    its AccessPolicy reads its own engine, not the project's."""
    from tests.engine.conftest import FakeSceneHandler
    from tik_manager5.engine import identity as identity_module
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi
    from tik_manager5.sidecar.local import _transfers
    from tik_manager5.store.memory import MemoryStore

    monkeypatch.setattr(identity_module, "os_login", lambda: "arda")
    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path.parent / (tmp_path.name + "-local")))
    api = SidecarApi(
        store_factory=lambda root, actor: MemoryStore(actor, backend), host="ws1", requested="anil"
    )
    rpc = Dispatcher(api)
    handle = rpc.call("project.open", {"project_root": str(tmp_path)})["handle"]
    project = api.project(handle)
    engine = project.engine
    assert engine.identity.source == "requested"  # no studio, open mode: honoured
    project_id = rpc.call("create.project", {"handle": handle, "name": "Demo"})["id"]
    task = rpc.call(
        "create.task",
        {"handle": handle, "parent_id": project_id, "name": "anim", "categories": ["Animation"]},
    )
    (category,) = rpc.call(
        "records.children", {"handle": handle, "parent_id": task["id"], "kind": "category"}
    )["records"]
    work = rpc.call(
        "create.work",
        {"handle": handle, "category_id": category["id"], "name": "main", "dcc": "maya"},
    )
    rpc.call(
        "settings.apply",
        {
            "handle": handle,
            "changes": [
                {
                    "scope": "project",
                    "section": "localization",
                    "key": "policy",
                    "value": "required",
                }
            ],
        },
    )
    engine.local.forget_settings()
    version = engine.new_work_version(work["id"], FakeSceneHandler(content="one"))
    (job,) = rpc.call("local.queue", {"handle": handle, "record_ids": [version.id]})["jobs"]
    worker = _transfers(api, project)
    worker.thread.join()
    state = {j["id"]: j for j in rpc.call("local.jobs", {"handle": handle})["jobs"]}
    assert state[job["id"]]["state"] == "done"
    reader = MemoryStore("reader@ws1", backend)
    (storage,) = [
        r
        for r in reader.iter_records("annotation")
        if r.parent_id == version.id and r.body.get("field") == "storage"
    ]
    assert storage.meta["identity"] == engine.identity.meta()
    own = worker.engine()
    assert own.ctx.policy is not engine.ctx.policy and own.ctx.policy.engine is own
