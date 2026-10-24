"""``tik create``: subprojects, tasks and categories by path."""

from __future__ import annotations

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _engine(root):
    return Engine.open(root, Principal("reader"), host="ws")


def test_create_structure_by_path(tmp_path, capsys):
    root = tmp_path / "show"
    assert _run(capsys, "init", root, "--name", "Show")[0] == 0
    code, out, _ = _run(capsys, "create", "subproject", root, "Seq/SEQ010/SH010", "--type", "shot")
    assert code == 0 and "Seq (global)" in out and "Seq/SEQ010/SH010 (shot)" in out
    code, out, _ = _run(
        capsys, "create", "task", root, "Seq/SEQ010/SH010/anim", "--categories", "Layout, Animation"
    )
    assert code == 0
    assert _run(capsys, "create", "category", root, "Seq/SEQ010/SH010/anim", "Blocking")[0] == 0
    assert _run(capsys, "create", "task", root, "rnd", "--categories", "Tests")[0] == 0

    engine = _engine(root)
    project = engine.index.records("project")[0]
    (seq,) = engine.children(project.id, "subproject")
    (sq,) = engine.children(seq.id, "subproject")
    (shot,) = engine.children(sq.id, "subproject")
    assert shot.body["subproject_type"] == "shot" and seq.body["subproject_type"] == "global"
    (task,) = engine.children(shot.id, "task")
    names = [engine.label(c.id) for c in engine.children(task.id, "category")]
    assert names == ["Layout", "Animation", "Blocking"]
    assert [engine.label(t.id) for t in engine.children(project.id, "task")] == ["rnd"]


def test_create_refuses_duplicates_and_missing_parents(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    assert _run(capsys, "create", "subproject", root, "Assets")[0] == 0
    code, _, err = _run(capsys, "create", "subproject", root, "Assets")
    assert code == 1 and "already exists" in err
    code, _, err = _run(capsys, "create", "task", root, "Nope/model", "--categories", "Model")
    assert code == 1 and "no subproject 'Nope'" in err
    code, _, err = _run(capsys, "create", "category", root, "Assets/model", "Rig")
    assert code == 1 and "no task" in err
    code, _, err = _run(capsys, "create", "task", tmp_path / "missing", "a", "--categories", "B")
    assert code == 1 and "tik init" in err


def test_names_the_engine_refuses_are_errors_not_tracebacks(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    assert _run(capsys, "create", "subproject", root, "Assets/Hero")[0] == 0
    code, _, err = _run(capsys, "create", "subproject", root, "Assets/hero")
    assert code == 1 and err.startswith("tik: error:") and "taken" in err
    code, _, err = _run(capsys, "create", "task", root, "Assets/Hero/mo:del", "--categories", "M")
    assert code == 1 and err.startswith("tik: error:") and "cannot contain" in err
    _run(capsys, "create", "task", root, "Assets/Hero/model", "--categories", "Model")
    code, _, err = _run(capsys, "create", "category", root, "Assets/Hero/model", "Lo:ok")
    assert code == 1 and err.startswith("tik: error:") and "cannot contain" in err
