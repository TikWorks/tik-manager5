"""``tik rename``, ``tik delete`` and ``tik restore`` by path."""

from __future__ import annotations

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _labels(root, *path):
    engine = Engine.open(root, Principal("reader"), host="ws")
    parent = engine.index.records("project")[0]
    for name in path:
        parent = next(r for r in engine.children(parent.id) if engine.label(r.id) == name)
    return [engine.label(r.id) for r in engine.children(parent.id)]


def _show(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Assets/Hero", "--type", "asset")
    _run(capsys, "create", "task", root, "Assets/Hero/model", "--categories", "Model,Rig")
    return root


def test_rename_by_path(tmp_path, capsys):
    root = _show(tmp_path, capsys)
    code, out, _ = _run(capsys, "rename", root, "assets/hero", "Heroine")
    assert code == 0 and "folders on disk keep their names" in out
    code, _, _ = _run(capsys, "rename", root, "Assets/Heroine/model/Rig", "Rigging")
    assert code == 0
    assert _labels(root, "Assets") == ["Heroine"]
    assert _labels(root, "Assets", "Heroine", "model") == ["Model", "Rigging"]
    code, _, err = _run(capsys, "rename", root, "Assets/Heroine/model/Model", "rigging")
    assert code == 1 and "already a category named 'Rigging'" in err
    code, _, err = _run(capsys, "rename", root, "Assets/Heroine", "a/b")
    assert code == 1 and "cannot contain /" in err
    code, _, err = _run(capsys, "rename", root, "Assets/Nope", "x")
    assert code == 1 and "nothing named 'Assets/Nope'" in err


def test_delete_and_restore_by_path(tmp_path, capsys):
    root = _show(tmp_path, capsys)
    code, out, _ = _run(capsys, "delete", root, "Assets/Hero")
    assert code == 0 and "no files were removed" in out
    assert _labels(root, "Assets") == []
    code, _, err = _run(capsys, "delete", root, "Assets/Hero")
    assert code == 1 and "already deleted" in err
    code, _, err = _run(capsys, "restore", root, "Assets")
    assert code == 1 and "is not deleted" in err
    code, out, _ = _run(capsys, "restore", root, "Assets/Hero")
    assert code == 0 and "Restored subproject 'Hero'" in out
    assert _labels(root, "Assets", "Hero") == ["model"]
    # A category, and a restore refused while its task is deleted.
    assert _run(capsys, "delete", root, "Assets/Hero/model/Rig")[0] == 0
    assert _run(capsys, "delete", root, "Assets/Hero/model")[0] == 0
    code, _, err = _run(capsys, "restore", root, "Assets/Hero/model/Rig")
    assert code == 1 and "restore that first" in err
    assert _run(capsys, "restore", root, "Assets/Hero/model")[0] == 0
    assert _run(capsys, "restore", root, "Assets/Hero/model/Rig")[0] == 0
    assert _labels(root, "Assets", "Hero", "model") == ["Model", "Rig"]


def test_omit_and_revive_by_path(tmp_path, capsys):
    root = _show(tmp_path, capsys)
    engine = Engine.open(root, Principal("arda"), host="ws")
    task = next(r for r in engine.index.records("task"))
    (category, _rig) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    code, out, _ = _run(capsys, "omit", root, "Assets/Hero/model", "--reason", "cut")
    assert code == 0 and "Omitted task 'model'" in out
    code, out, _ = _run(capsys, "omit", root, f"Assets/Hero/model/Model/{work.body['name']}")
    assert code == 0 and "Omitted work 'model_Model_main'" in out
    code, _, err = _run(
        capsys, "omit", root, "Assets/Hero/model/Model/model_Model_main", "--publish"
    )
    assert code == 1 and "has no publish yet" in err
    code, out, _ = _run(capsys, "revive", root, "Assets/Hero/model")
    assert code == 0 and "Revived task 'model'" in out
    code, _, err = _run(capsys, "revive", root, "Assets/Hero/model")
    assert code == 1 and "is not omitted" in err
    engine.refresh()
    assert engine.omitted(task.id) is None and engine.omitted(work.id)["by"]


def test_delete_with_a_reason_restore_with_parents_and_purge(tmp_path, capsys):
    root = _show(tmp_path, capsys)
    engine = Engine.open(root, Principal("arda"), host="ws")
    task = next(r for r in engine.index.records("task"))
    (category, _rig) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    scene = root / "scene.ma"
    scene.write_text("maya")
    _w, version, _c = engine.create_work_from_file(category.id, "main", scene, "maya")
    assert _w.id == work.id
    assert _run(capsys, "delete", root, "Assets/Hero", "--reason", "redesign")[0] == 0
    assert _run(capsys, "delete", root, "Assets/Hero/model")[0] == 0
    code, out, _ = _run(capsys, "restore", root, "Assets/Hero/model", "--with-parents")
    assert code == 0 and _labels(root, "Assets") == ["Hero"]

    assert _run(capsys, "delete", root, "Assets/Hero")[0] == 0
    code, out, _ = _run(capsys, "purge", root, "--dry-run")
    assert code == 0 and "subproject Assets/Hero: 1 file, 4 B" in out and "Dry run" in out
    assert (root / version.body["scene_path"]).is_file()
    code, _, err = _run(capsys, "purge", root)
    assert code == 1 and "add --yes" in err
    code, out, _ = _run(capsys, "purge", root, "Assets", "--yes")
    assert code == 0 and "Purged 1 record: 4 B freed" in out
    assert not (root / version.body["scene_path"]).exists()
    code, out, _ = _run(capsys, "purge", root, "--yes")
    assert "Nothing deleted to purge." in out
    code, _, err = _run(capsys, "restore", root, "Assets/Hero")
    assert code == 1 and "purged from disk" in err


def test_delete_permanently_by_link_frees_the_name(tmp_path, capsys):
    root = _show(tmp_path, capsys)
    engine = Engine.open(root, Principal("arda"), host="ws")
    task = next(r for r in engine.index.records("task"))
    (category, _rig) = engine.children(task.id, "category")
    scene = root / "scene.ma"
    scene.write_text("maya")
    work, version, _c = engine.create_work_from_file(category.id, "main", scene, "maya")
    engine.delete_work(work.id)
    project_id = engine.index.records("project")[0].id
    link = f"tik://{project_id}/{work.id}"
    code, out, _ = _run(capsys, "delete-permanently", root, link, "--dry-run")
    assert code == 0 and "(deleted): 1 file, 4 B" in out and "Dry run" in out
    code, _, err = _run(capsys, "delete-permanently", root, link)
    assert code == 1 and "add --yes" in err
    code, out, _ = _run(capsys, "delete-permanently", root, link, "--yes")
    assert code == 0 and "Deleted permanently 1 record: 4 B freed" in out
    assert not (root / version.body["scene_path"]).exists()
    code, _, err = _run(capsys, "delete-permanently", root, work.id, "--yes")
    assert code == 1 and "already deleted permanently" in err
    engine = Engine.open(root, Principal("arda"), host="ws")
    again, again_version, created = engine.create_work_from_file(category.id, "main", scene, "maya")
    assert created and again.id != work.id and again_version.body["number"] == 1
