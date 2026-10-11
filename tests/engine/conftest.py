from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tik_manager5.cache import LocalCache
from tik_manager5.engine import Engine, Principal, actor_for
from tik_manager5.store.memory import MemoryBackend, MemoryStore

ARDA = Principal("arda", "Arda", "user")
ANIL = Principal("anil", "Anil", "user")


@dataclass
class FakeSceneHandler:
    """Writes a small text file where a DCC would write a scene."""

    name: str = "maya"
    dcc_version: str = "2025"
    formats: list[str] = field(default_factory=lambda: [".ma", ".mb"])
    content: str = "scene"
    stamps: list[str] = field(default_factory=list)
    fail: bool = False
    thumbnail_ok: bool = True
    redirect_ext: str | None = None
    saved: list[str] = field(default_factory=list)

    def save_as(self, abs_path: str) -> str:
        if self.fail:
            raise RuntimeError("Maya crashed")
        path = Path(abs_path)
        if self.redirect_ext:
            path = path.with_suffix(self.redirect_ext)
        path.write_text(self.content)
        self.saved.append(str(path))
        return str(path)

    def version(self) -> str:
        return self.dcc_version

    def save(self, abs_path: str | None = None) -> None:
        Path(abs_path).write_text(self.content + " (saved)")
        self.saved.append(abs_path)

    def thumbnail(self, abs_path: str, width: int, height: int) -> str | None:
        if not self.thumbnail_ok:
            return None
        Path(abs_path).write_bytes(b"jpg")
        return abs_path

    def read_input_stamps(self) -> list[str]:
        return list(self.stamps)


@pytest.fixture
def backend():
    return MemoryBackend()


@pytest.fixture(params=["memory", "cache"])
def index_kind(request):
    """Every engine test runs against both ``IndexPort`` implementations."""
    return request.param


@pytest.fixture
def make_engine(backend, tmp_path, tmp_path_factory, index_kind):
    caches = tmp_path_factory.mktemp("caches")
    count = iter(range(1000))

    def make(principal=ARDA, actor=None, policy=None):
        store = MemoryStore(actor or actor_for(principal, "ws"), backend)
        index = None
        if index_kind == "cache":
            index = LocalCache(caches / f"{next(count)}.sqlite", store)
        return Engine(store, tmp_path, principal, policy, index=index)

    return make


@pytest.fixture
def engine(make_engine):
    return make_engine()


@pytest.fixture
def shot(engine):
    """project / SEQ01 / SH010 / anim task / Animation category / maya work "main".

    The work is named as TM4 names it: ``anim_Animation_main``.
    """
    project = engine.create_project("Demo")
    seq = engine.create_subproject(project.id, "SEQ01", "sequence")
    sh = engine.create_subproject(seq.id, "SH010", "shot")
    task = engine.create_task(sh.id, "anim", ["Animation"])
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    return {
        "project": project,
        "seq": seq,
        "shot": sh,
        "task": task,
        "category": category,
        "work": work,
    }


@pytest.fixture
def handler():
    return FakeSceneHandler()
