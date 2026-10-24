"""``tik deps``: the closure of a version, its inputs, and recording ingests (TM5-175)."""

from __future__ import annotations

import json

from tik_manager5.cli import main
from tik_manager5.engine.protect import unprotect


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out.strip(), err


def test_deps_records_ingests_and_lists_the_closure(tmp_path, capsys):
    from tik_manager5.engine import Engine, Principal

    from .engine.conftest import FakeSceneHandler

    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "task", root, "model", "--categories", "Model")
    _run(capsys, "create", "task", root, "anim", "--categories", "Animation")
    engine = Engine.open(root, Principal("anil"), host="ws")
    project = engine.index.records("project")[0]
    model_task, anim_task = engine.children(project.id, "task")
    (model_cat,) = engine.children(model_task.id, "category")
    (anim_cat,) = engine.children(anim_task.id, "category")
    model = engine.create_work(model_cat.id, "main", "maya")
    model_wv = engine.new_work_version(model.id, FakeSceneHandler())

    def extract(directory):
        (directory / "model.abc").write_text("abc")
        return [("cache", directory / "model.abc")]

    pv = engine.publish(model_wv.id, extract, "cache")
    anim = engine.create_work(anim_cat.id, "main", "maya")
    anim_wv = engine.new_work_version(anim.id, FakeSceneHandler())

    code, out, _ = _run(capsys, "deps", "ingest", root, anim_wv.id, pv.id, "--mode", "import")
    assert code == 0 and out == "Recorded."
    assert _run(capsys, "deps", "ingest", root, anim_wv.id, pv.id)[1] == "Already recorded."
    code, out, _ = _run(capsys, "deps", "inputs", root, anim_wv.id, "--json")
    (item,) = json.loads(out)
    assert item["id"] == pv.id and item["sources"] == ["ingest"]
    code, out, _ = _run(capsys, "deps", "inputs", root, anim_wv.id)
    assert pv.id in out and "ingest" in out

    code, out, _ = _run(capsys, "deps", "closure", root, anim_wv.id, "--json", "--files")
    found = json.loads(out)
    assert code == 0 and [n["id"] for n in found["records"]] == [pv.id]
    assert found["files"][0]["abs_path"] == str(root / pv.body["elements"][0]["path"])
    code, out, _ = _run(capsys, "deps", "closure", root, anim_wv.id, "--files")
    assert "1 dependencies" in out and str(root / pv.body["elements"][0]["path"]) in out
    code, out, _ = _run(capsys, "deps", "closure", root, anim_wv.id, "--verify")
    assert code == 0 and "ok " in out
    unprotect(
        root / pv.body["elements"][0]["path"]
    )  # read-only (TM5-125); Windows will not delete it otherwise
    (root / pv.body["elements"][0]["path"]).unlink()
    code, out, _ = _run(capsys, "deps", "closure", root, anim_wv.id, "--verify")
    assert code == 1 and "PROBLEM missing on disk" in out

    code, out, _ = _run(capsys, "deps", "remove", root, anim_wv.id, pv.id)
    assert out == "Recorded."
    assert _run(capsys, "deps", "remove", root, anim_wv.id, pv.id)[1].startswith("That work")
    assert _run(capsys, "deps", "inputs", root, anim_wv.id)[1] == "No inputs recorded."
    code, _, err = _run(capsys, "deps", "closure", root, anim.id)
    assert code == 1 and "no inputs" in err
    code, _, err = _run(capsys, "deps", "ingest", root, anim_wv.id, anim.id)
    assert code == 1 and "not a publish version" in err


def test_ingest_and_remove_do_not_take_json(tmp_path, capsys):
    """Only closure and inputs print JSON: ingest and remove reject --json, not ignore it."""
    import pytest

    for command in ("ingest", "remove"):
        with pytest.raises(SystemExit) as exc:
            main(["deps", command, str(tmp_path), "wv", "pv", "--json"])
        assert exc.value.code == 2
        assert "--json" in capsys.readouterr().err
