"""Hub browsing support in the engine (TM5-157): one task under many subprojects as one
checked batch, and TM4's task type (asset, shot, global) worked out from the tree."""

from __future__ import annotations

import pytest

from tik_manager5.engine.errors import BatchRefused
from tik_manager5.engine.task_kinds import task_kinds


def test_one_task_under_many_subprojects_is_one_checked_batch(engine):
    project = engine.create_project("Demo")
    a = engine.create_subproject(project.id, "SH010", "shot")
    b = engine.create_subproject(project.id, "SH020", "shot")
    c = engine.create_subproject(project.id, "SH030", "shot")
    engine.create_task(b.id, "anim")
    with pytest.raises(BatchRefused) as refused:
        engine.create_tasks([a.id, b.id, c.id], "anim", ["Animation"])
    assert [i for i, _why in refused.value.problems] == [b.id]
    assert "nothing was created" in str(refused.value)
    # Nothing written under a or c, unlike TM4's stop-halfway.
    assert not engine.index.children(a.id) and not engine.index.children(c.id)

    made = engine.create_tasks([a.id, c.id, a.id], "light", ["Lighting"])
    assert [t.parent_id for t in made] == [a.id, c.id]
    for task in made:
        categories = engine.index.children(task.id)
        assert [r.body["name"] for r in categories] == ["Lighting"]


def test_a_task_can_live_at_the_project_root(engine):
    project = engine.create_project("Demo")
    (task,) = engine.create_tasks([project.id], "main")
    assert task.parent_id == project.id
    with pytest.raises(ValueError, match="at least one"):
        engine.create_tasks([], "main")


def test_task_kinds_come_from_mode_metadata_or_the_nearest_typed_subproject(engine):
    project = engine.create_project("Demo")
    assets = engine.create_subproject(project.id, "Assets", "global")
    engine.set_metadata(assets.id, "mode", "asset")
    chars = engine.create_subproject(assets.id, "Characters", "global")
    hero = engine.create_subproject(chars.id, "hero", "global")
    seq = engine.create_subproject(project.id, "SEQ01", "sequence")
    sh = engine.create_subproject(seq.id, "SH010", "shot")
    misc = engine.create_subproject(project.id, "Misc", "global")
    tasks = {
        "root": engine.create_task(project.id, "main"),
        "hero": engine.create_task(hero.id, "model"),
        "shot": engine.create_task(sh.id, "anim"),
        "seq": engine.create_task(seq.id, "layout"),
        "misc": engine.create_task(misc.id, "notes"),
    }
    engine.set_metadata(tasks["misc"].id, "mode", "shot")  # a task's own mode wins
    kinds = task_kinds(engine.index)
    assert {k: kinds[t.id] for k, t in tasks.items()} == {
        "root": "global",
        "hero": "asset",
        "shot": "shot",
        "seq": "shot",
        "misc": "shot",
    }
