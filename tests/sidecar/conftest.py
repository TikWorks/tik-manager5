from __future__ import annotations

import pytest

from tik.engine import Principal
from tik.sidecar.api import Dispatcher, SidecarApi
from tik.store.memory import MemoryBackend, MemoryStore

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
    """An opened project with project / SEQ01 / SH010 / anim task / maya work "main"."""
    handle = rpc.call("project.open", {"project_root": str(tmp_path)})["handle"]

    def c(method, **params):
        return rpc.call(method, {"handle": handle, **params})

    project = c("create.project", name="Demo")
    seq = c("create.folder", parent_id=project["id"], name="SEQ01", folder_type="sequence")
    shot = c("create.folder", parent_id=seq["id"], name="SH010", folder_type="shot")
    task = c("create.task", parent_id=shot["id"], name="anim", step="animation")
    work = c("create.work", task_id=task["id"], name="main", dcc="maya")
    return {
        "handle": handle,
        "call": c,
        "project": project,
        "seq": seq,
        "shot": shot,
        "task": task,
        "work": work,
    }
