"""``tik studio init | show | rename`` (TM5-121)."""

from __future__ import annotations

import json

from tik_manager5.cli import main
from tik_manager5.engine.settings import UserSettings


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_init_show_and_rename(tmp_path, capsys):
    folder = tmp_path / "studio"
    code, _, err = _run(capsys, "studio", "init", folder, "--name", "Studio X")
    assert code == 1 and "does not exist" in err and not folder.exists()
    folder.mkdir()
    code, out, _ = _run(capsys, "studio", "init", folder, "--name", "Studio X")
    assert code == 0 and "Studio:   Studio X (" in out
    code, out, _ = _run(capsys, "studio", "show", folder, "--json")
    shown = json.loads(out)
    assert shown["exists"] and shown["name"] == "Studio X" and shown["uid"]
    _run(capsys, "studio", "rename", folder, "Studio Ex")
    code, out, _ = _run(capsys, "studio", "show", folder, "--json")
    assert json.loads(out)["name"] == "Studio Ex" and json.loads(out)["uid"] == shown["uid"]


def test_show_without_a_studio(tmp_path, capsys):
    code, _, err = _run(capsys, "studio", "show")
    assert code == 1 and "no studio folder" in err
    UserSettings.load().set("general", "studio_folder", str(tmp_path))
    code, out, _ = _run(capsys, "studio", "show")
    assert code == 0 and "not a studio yet" in out


def test_init_binds_and_show_says_why(tmp_path, capsys):
    studio = tmp_path / "x_common"
    studio.mkdir()
    _run(capsys, "studio", "init", studio, "--name", "Studio X")
    UserSettings.load().set("general", "studio_folder", str(studio))
    code, out, _ = _run(capsys, "init", tmp_path / "show", "--name", "Show")
    assert code == 0 and "studio: Studio X (bound" in out
    code, out, _ = _run(capsys, "studio", "show", "--project", tmp_path / "show")
    assert "Studio:   Studio X" in out and "accepted this project" in out
    code, out, _ = _run(capsys, "init", tmp_path / "mine", "--name", "Mine", "--personal")
    assert "studio:" not in out
    code, out, _ = _run(capsys, "studio", "show", "--project", tmp_path / "mine")
    assert "your default studio" in out
    code, out, _ = _run(capsys, "studio", "known")
    assert out.startswith("Studio X (")
    code, _, err = _run(capsys, "studio", "locate", tmp_path / "show", tmp_path / "mine")
    assert code == 1 and "not a studio" in err
