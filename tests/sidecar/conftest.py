from __future__ import annotations

import pytest

from tik_manager5.engine import Principal
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.store.memory import MemoryBackend, MemoryStore

ARDA = Principal("arda", "Arda", "user")


@pytest.fixture
def backend():
    return MemoryBackend()


@pytest.fixture
def api(backend):
    return SidecarApi(
        ARDA, store_factory=lambda root, actor: MemoryStore(actor, backend), host="ws1"
    )


@pytest.fixture
def rpc(api):
    return Dispatcher(api)


@pytest.fixture
def opened(rpc, tmp_path):
    """An opened project: project / SEQ01 / SH010 / anim task / Animation category /
    maya work "anim_Animation_main"."""
    handle = rpc.call("project.open", {"project_root": str(tmp_path)})["handle"]

    def c(method, **params):
        return rpc.call(method, {"handle": handle, **params})

    project = c("create.project", name="Demo")
    seq = c("create.subproject", parent_id=project["id"], name="SEQ01", subproject_type="sequence")
    shot = c("create.subproject", parent_id=seq["id"], name="SH010", subproject_type="shot")
    task = c("create.task", parent_id=shot["id"], name="anim", categories=["Animation"])
    (category,) = c("records.children", parent_id=task["id"], kind="category")["records"]
    work = c("create.work", category_id=category["id"], name="main", dcc="maya")
    return {
        "handle": handle,
        "call": c,
        "project": project,
        "seq": seq,
        "shot": shot,
        "task": task,
        "category": category,
        "work": work,
    }
