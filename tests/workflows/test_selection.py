"""select_workflow and workflow_users: who publishes with which workflow."""

from __future__ import annotations

import pytest

from tik_manager5.engine import Engine, Principal
from tik_manager5.engine.errors import PermissionDenied, WrongKind
from tik_manager5.store.memory import MemoryBackend, MemoryStore
from tik_manager5.workflows import WORKFLOW_KEY
from tik_manager5.workflows.selection import select_workflow, workflow_users


@pytest.fixture
def show(tmp_path):
    engine = Engine(
        MemoryStore("john", MemoryBackend()), tmp_path, Principal("john", "John Smith"), host="ws1"
    )
    project = engine.create_project("Demo").id
    assets = engine.create_subproject(project, "Assets", "asset").id
    task = engine.create_task(assets, "body", categories=["Model"]).id
    return engine, project, assets, task


def _own(engine, record_id):
    item = engine.metadata(record_id).item(WORKFLOW_KEY)
    return item.value if item is not None and item.overridden else None


def test_select_for_every_category(show):
    engine, project, _assets, task = show
    assert select_workflow(engine, project, "anim") == "anim"
    assert _own(engine, project) == "anim"
    assert engine.metadata(task).get(WORKFLOW_KEY) == "anim"


def test_select_for_a_category_keeps_the_inherited_others(show):
    engine, project, assets, task = show
    select_workflow(engine, project, "rig", ["Rig"])
    value = select_workflow(engine, task, "model", ["Model"])
    assert value == {"Rig": "rig", "Model": "model"} == _own(engine, task)
    assert _own(engine, project) == {"Rig": "rig"}
    # A plain name inherited is the one for every other category.
    select_workflow(engine, project, "all")
    value = select_workflow(engine, assets, "model", ("Model", "Fx"))
    assert value == {"*": "all", "Model": "model", "Fx": "model"}


def test_select_replaces_other_spellings_of_the_category(show):
    engine, project, _assets, _task = show
    held = {"model": "old", "MODEL": "older", "Rig": "rig", "*": "all"}
    engine.set_metadata(project, WORKFLOW_KEY, held)
    value = select_workflow(engine, project, "new", ["Model"])
    assert value == {"Model": "new", "Rig": "rig", "*": "all"} == _own(engine, project)


def test_remove_a_category(show):
    engine, project, _assets, task = show
    select_workflow(engine, project, "m", ["Model"])
    select_workflow(engine, project, "r", ["Rig"])
    # Nothing of its own to drop: what it inherits is not copied down.
    assert select_workflow(engine, task, None, ["Model"]) is None
    assert _own(engine, task) is None
    # Categories match whatever their case, as when a publish looks its workflow up.
    assert select_workflow(engine, project, None, ["model"]) == {"Rig": "r"}
    assert _own(engine, project) == {"Rig": "r"}
    assert select_workflow(engine, project, None, ["Rig"]) is None
    assert engine.metadata(project).item(WORKFLOW_KEY) is None


def test_remove_every_category(show):
    engine, project, _assets, task = show
    select_workflow(engine, project, "all")
    select_workflow(engine, task, "mine")
    # A plain name has no entry for one category.
    assert select_workflow(engine, task, None, ["Model"]) == "mine"
    assert select_workflow(engine, task, None) is None
    assert engine.metadata(task).get(WORKFLOW_KEY) == "all"
    assert select_workflow(engine, task, None) is None
    assert select_workflow(engine, project, None, ["*"]) is None
    assert engine.metadata(project).item(WORKFLOW_KEY) is None


def test_only_a_project_subproject_or_task(show):
    engine, _project, _assets, task = show
    (category,) = engine.children(task, "category")
    for name in ("model", None):
        with pytest.raises(WrongKind):
            select_workflow(engine, category.id, name)


def test_users(show):
    engine, project, assets, task = show
    assert workflow_users(engine) == []
    select_workflow(engine, task, "model", ["Model"])
    select_workflow(engine, task, "rig", ["Rig"])
    select_workflow(engine, project, "model")

    def row(record_id, kind, label, path, category, name):
        return {
            "record_id": record_id,
            "kind": kind,
            "label": label,
            "path": path,
            "category": category,
            "name": name,
        }

    everywhere = row(project, "project", "Demo", "", "*", "model")
    model = row(task, "task", "body", "Assets/body", "Model", "model")
    rig = row(task, "task", "body", "Assets/body", "Rig", "rig")
    assert workflow_users(engine) == [everywhere, model, rig]
    assert workflow_users(engine, "model") == [everywhere, model]
    assert workflow_users(engine, "other") == []
    # A deleted subproject and what is in it publish nothing.
    engine.delete(assets)
    assert workflow_users(engine) == [everywhere]


def test_users_a_person_may_not_read(show):
    engine, project, assets, task = show
    select_workflow(engine, task, "model", ["Rig", "Model"])
    select_workflow(engine, project, "model")
    select_workflow(engine, assets, "gone")
    allowed = engine.authorize

    def authorize(action, target_id):
        if action == "read" and target_id in (assets, task):
            raise PermissionDenied("no")
        return allowed(action, target_id)

    engine.authorize = authorize
    (everywhere,) = workflow_users(engine, "model")
    assert everywhere["record_id"] == project
    # Counted, and nothing that tells which place it is; last.
    assert workflow_users(engine, "model", hidden=True) == [
        everywhere,
        {"hidden": True, "kind": "task", "category": "Model", "name": "model"},
        {"hidden": True, "kind": "task", "category": "Rig", "name": "model"},
    ]
    assert len(workflow_users(engine, hidden=True)) == 4
    engine.delete(assets)
    assert workflow_users(engine, hidden=True) == [everywhere]
