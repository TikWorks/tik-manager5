"""Engine.refresh_for_read: reads that follow each other share one refresh."""

from __future__ import annotations

from tik_manager5.engine import Engine
from tik_manager5.engine.auth import Principal


def _engine(tmp_path, who, host):
    return Engine.open(tmp_path, Principal(who, who.title()), host=host)


def test_reads_reuse_a_young_refresh(tmp_path, monkeypatch):
    arda = _engine(tmp_path, "arda", "ws1")
    project = arda.create_project("Demo")
    adam = _engine(tmp_path, "adam", "ws2")
    refreshes = []
    real = adam.index.refresh
    monkeypatch.setattr(adam.index, "refresh", lambda: refreshes.append(1) or real())

    adam.refresh_for_read()  # read_max_age 0: every read refreshes
    adam.refresh_for_read()
    assert len(refreshes) == 2

    adam.read_max_age = 60.0
    adam.refresh_for_read()  # the last refresh is young: reused
    assert len(refreshes) == 2
    shot = arda.create_subproject(project.id, "SH010", "shot")
    adam.refresh_for_read()
    assert shot.id not in _ids(adam)  # another machine's change, not read yet
    adam.refresh()  # Refresh always reads
    assert shot.id in _ids(adam)

    clock = [1000.0]
    monkeypatch.setattr("tik_manager5.engine.time.monotonic", lambda: clock[0])
    adam.refresh()
    clock[0] += 61.0
    adam.refresh_for_read()  # older than read_max_age: read again
    assert len(refreshes) == 5


def _ids(engine):
    return {r.id for r in engine.index.records("subproject")}
