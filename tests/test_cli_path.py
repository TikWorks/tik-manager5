"""``tik path``: where a record is on disk, by path, id or tik:// link (TM5-159)."""

from __future__ import annotations

import json

from tik_manager5.cli import main


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out.strip(), err


def test_path_by_label_id_and_link_survives_a_rename(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Assets/Hero", "--type", "asset")
    _run(capsys, "create", "task", root, "Assets/Hero/model", "--categories", "Model,Rig")
    code, out, _ = _run(capsys, "path", root, "Assets/Hero/model/Rig")
    assert code == 0 and out == str(root / "Assets" / "Hero" / "model" / "Rig")
    assert _run(capsys, "path", root, "Assets/Hero/model", "--relative")[1] == "Assets/Hero/model"
    assert _run(capsys, "path", root)[1] == str(root)
    assert _run(capsys, "rename", root, "Assets/Hero", "Heroine")[0] == 0
    code, out, _ = _run(capsys, "path", root, "Assets/Heroine/model", "--json")
    found = json.loads(out)
    assert code == 0 and found["folder"] == "Assets/Hero/model" and found["kind"] == "task"
    assert _run(capsys, "path", root, found["id"], "--relative")[1] == "Assets/Hero/model"
    assert _run(capsys, "path", root, found["link"], "--id")[1] == found["id"]
    assert _run(capsys, "path", root, found["id"], "--link")[1] == found["link"]
    code, _, err = _run(capsys, "path", root, "Assets/Heroine/model", "--file")
    assert code == 1 and "has no file" in err
    code, _, err = _run(capsys, "path", root, "Assets/Heroine/model", "--version", "1")
    assert code == 1 and "needs a work" in err
    code, _, err = _run(capsys, "path", root, "Nope")
    assert code == 1 and "nothing named 'Nope'" in err


def test_path_of_a_work_version_file(tmp_path, capsys):
    from tik_manager5.engine import Engine, Principal

    from .engine.conftest import FakeSceneHandler

    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "task", root, "model", "--categories", "Model")
    engine = Engine.open(root, Principal("adam"), host="ws")
    project = engine.index.records("project")[0]
    (task,) = engine.children(project.id, "task")
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    wv = engine.new_work_version(work.id, FakeSceneHandler(), "first")
    code, out, _ = _run(capsys, "path", root, "model/Model/model_Model_main", "--version", "1")
    assert code == 0 and out == str(root / "model" / "Model" / "maya" / "model_Model_main")
    code, out, _ = _run(capsys, "path", root, work.id, "--version", "1", "--file")
    assert code == 0 and out == str(root / wv.body["scene_path"])
    code, _, err = _run(capsys, "path", root, work.id, "--version", "9")
    assert code == 1 and "no work version 9" in err
