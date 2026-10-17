"""``tik move`` and ``tik duplicate`` (TM5-171)."""

from __future__ import annotations

from tik_manager5.cli import main


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out.strip(), err


def test_move_and_duplicate_by_path(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Assets/Hero", "--type", "asset")
    _run(capsys, "create", "subproject", root, "Assets/Lantern", "--type", "asset")
    _run(capsys, "create", "task", root, "Assets/Hero/rig", "--categories", "Rig")
    code, out, _ = _run(capsys, "move", root, "Assets/Hero/rig", "Assets/Lantern")
    assert code == 0 and "files stay where they are" in out
    assert _run(capsys, "path", root, "Assets/Lantern/rig", "--relative")[1] == "Assets/Hero/rig"
    code, _, err = _run(capsys, "move", root, "Assets", "Assets/Lantern")
    assert code == 1 and "into itself" in err
    assert _run(capsys, "move", root, "Assets/Lantern/rig", "/")[0] == 0
    code, out, _ = _run(capsys, "duplicate", root, "Assets/Hero", "Assets", "Villain")
    assert code == 0 and "as 'Villain'" in out
    assert _run(capsys, "path", root, "Assets/Villain", "--relative")[1] == "Assets/Villain"
