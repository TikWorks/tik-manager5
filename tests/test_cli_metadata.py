"""``tik metadata show | set | unset`` by path."""

from __future__ import annotations

import json

from tik_manager5.cli import main


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _show(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Shots/SQ010/SH0010", "--type", "shot")
    _run(capsys, "create", "task", root, "Shots/SQ010/SH0010/anim", "--categories", "Animation")
    return root


def test_set_show_and_unset_by_path(tmp_path, capsys):
    root = _show(tmp_path, capsys)
    code, out, _ = _run(capsys, "metadata", "set", root, "/", "fps", "25")
    assert code == 0 and out.strip() == "Set fps = 25 on project 'Show'"
    _run(capsys, "metadata", "set", root, "/", "start_frame", "1001")
    _run(capsys, "metadata", "set", root, "/", "end_frame", "1100")
    _run(capsys, "metadata", "set", root, "/", "resolution", "1920x1080")
    code, out, _ = _run(capsys, "metadata", "set", root, "Shots/SQ010/SH0010", "end_frame", "1050")
    assert code == 0 and "SH0010" in out

    code, out, _ = _run(capsys, "metadata", "show", root, "Shots/SQ010/SH0010/anim")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "Metadata of Show / Shots / SQ010 / SH0010 / anim (task)"
    assert any(
        line.split()[:2] == ["fps", "25"] and "from Show (project)" in line for line in lines
    )
    assert any(
        line.split()[:2] == ["end_frame", "1050"] and "from SH0010 (subproject)" in line
        for line in lines
    )

    code, out, _ = _run(capsys, "metadata", "show", root, "Shots/SQ010/SH0010")
    assert "set here (overrides 1100 from Show)" in out

    code, out, _ = _run(capsys, "metadata", "show", root, "Shots/SQ010/SH0010/anim", "--json")
    data = json.loads(out)
    assert data["values"]["end_frame"] == 1050 and data["values"]["resolution"] == [1920, 1080]

    code, out, _ = _run(capsys, "metadata", "unset", root, "Shots/SQ010/SH0010", "end_frame")
    assert code == 0 and "it now inherits 1100 from Show" in out
    code, out, _ = _run(capsys, "metadata", "show", root, "Shots/SQ010/SH0010/anim/Animation")
    assert any(line.split()[:2] == ["end_frame", "1100"] for line in out.splitlines())


def test_refusals(tmp_path, capsys):
    root = _show(tmp_path, capsys)
    code, _, err = _run(capsys, "metadata", "set", root, "/", "start_frame", "soon")
    assert code == 1 and "start_frame must be a whole number" in err
    code, _, err = _run(capsys, "metadata", "unset", root, "/", "fps")
    assert code == 1 and "already inherits" in err
    code, _, err = _run(
        capsys, "metadata", "set", root, "Shots/SQ010/SH0010/anim/Animation", "fps", "24"
    )
    assert code == 1 and "project, subproject or task" in err
    code, _, err = _run(capsys, "metadata", "show", root, "Nope")
    assert code == 1 and "nothing named 'Nope'" in err
    code, out, _ = _run(capsys, "metadata", "show", root)
    assert code == 0 and "(none set here or above)" in out
